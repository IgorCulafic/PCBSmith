"""Deterministic checks over a design's pin-level netlist (rulebook 7.8-7.23).

These rules need only parts, symbol pin names and electrical types, values and
the pin-to-net map, so they run before any placement. Each was verified against
video transcripts in docs/reference/videos/corpus-2026-12-13/ and promoted by the
user on 2026-12-14; the rulebook entry names the sources.

The checks are conservative: a blocker means the netlist is wrong whatever the
firmware or the layout does. Anything that depends on facts the netlist cannot
show (an MCU's internal pull-up, an off-board pull-up, an oscillator with internal
load capacitance) is a warning that asks for a declaration or a part.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.schematic_autolayout import component_quantity, ground_named, rail_voltage

Severity = Literal["blocker", "warning", "style"]

USB_C_SINK_RD_OHMS = 5100.0
# Rd tolerance accepted before the value is questioned. The Type-C sink value is
# 5.1 kOhm; parts are normally 1 %. Anything outside +/-10 % is a different value.
USB_C_RD_TOLERANCE = 0.10
I2C_SINK_CURRENT_A = 3e-3  # UM10204: V_OL 0.4 V at 3 mA (Standard and Fast mode)
I2C_V_OL = 0.4
I2C_STANDARD_RISE_S = 1000e-9
I2C_RISE_FACTOR = 1.18  # t_r = 0.8473 R C between 30 % and 70 % of VDD
# Bus capacitance estimate when nothing better is known: 10 pF per device pin
# (UM10204 maximum C_i) plus 10 pF for the routed copper. An assumption, labelled
# as one in every finding that uses it.
I2C_PIN_CAPACITANCE_F = 10e-12
I2C_WIRING_CAPACITANCE_F = 10e-12
CRYSTAL_LOAD_MISMATCH = 0.05
# Stray capacitance of the pins and traces at each crystal terminal: the videos use
# 3-5 pF; one vendor's table implies about 1 pF (corpus review, clocks-crystals).
CRYSTAL_STRAY_MIN_F = 1e-12
CRYSTAL_STRAY_MAX_F = 5e-12
# Ambient assumed for regulator heat when the specification does not declare one.
DEFAULT_AMBIENT_C = 40.0
# A JEDEC theta-JA is measured on a standard test board; real copper changes it,
# so a junction this close to its limit is reported even when it is under it.
JUNCTION_MARGIN_C = 20.0

_SUPPLY_NAME = re.compile(r"^\+?V(CC|DD|BUS|IN|BAT|IO|SYS)\w*$|^V\+$", re.IGNORECASE)
_I2C_NET = re.compile(r"(^|[_\-/.])(I2C\d*[_\-]?)?(SDA|SCL)\d*($|[_\-/.])", re.IGNORECASE)
_RESISTOR = re.compile(r"^R(_Small)?(_US)?$")
_CAPACITOR = re.compile(r"^(C|CP|C_Polarized)(_\w+)?$")
_INDUCTOR = re.compile(r"^L(_\w+)?$")
_DRIVER_TYPES = frozenset({"output", "power_out", "tri_state"})


@dataclass(frozen=True)
class NetlistPin:
    number: str
    name: str
    electrical_type: str
    net: str | None


@dataclass(frozen=True)
class NetlistPart:
    reference: str
    symbol: str
    value: str
    populated: bool
    pins: tuple[NetlistPin, ...]
    role: str = ""
    mpn: str = ""
    # Operating limits from the part's reviewed component card (vcc_max_v, ...).
    limits: tuple[tuple[str, float], ...] = ()
    limits_source: str = ""

    def limit(self, *keys: str) -> float | None:
        values = dict(self.limits)
        return next((values[k] for k in keys if k in values), None)

    @property
    def library(self) -> str:
        return self.symbol.split(":", 1)[0]

    @property
    def name(self) -> str:
        return self.symbol.split(":", 1)[-1]

    @property
    def family(self) -> str:
        if len(self.pins) == 2 and _RESISTOR.match(self.name):
            return "resistor"
        if len(self.pins) == 2 and _CAPACITOR.match(self.name):
            return "capacitor"
        if len(self.pins) == 2 and self.library == "Device" and _INDUCTOR.match(self.name):
            return "inductor"
        if self.library == "Device" and self.name.startswith("Crystal"):
            return "crystal"
        if self.name.startswith("TestPoint"):
            return "testpoint"
        if self.library.startswith("Connector"):
            return "connector"
        if "LED" in self.name.upper():
            return "led"
        if self.library in {"Power_Protection", "Diode"}:
            return "protection"
        return "other"

    def other_net(self, pin: NetlistPin) -> str | None:
        """The net on the far side of a two-terminal part."""
        others = [p.net for p in self.pins if p is not pin]
        return others[0] if len(others) == 1 else None


def _series_link(part: NetlistPart) -> bool:
    """A two-terminal part that joins two nets at (nominally) the same voltage."""
    if len(part.pins) != 2 or not part.populated:
        return False
    if part.library == "Device" and re.match(r"^(Fuse|Polyfuse|FerriteBead|Jumper)", part.name):
        return True
    return part.family == "resistor" and component_quantity(part.value) == 0.0


@dataclass(frozen=True)
class _Member:
    part: NetlistPart
    pin: NetlistPin


class _Netlist:
    def __init__(
        self,
        parts: Iterable[NetlistPart],
        net_voltages: Mapping[str, float] | None = None,
        net_currents: Mapping[str, float] | None = None,
        ambient_max_c: float | None = None,
    ) -> None:
        self.currents = dict(net_currents or {})
        self.subjects: dict[str, set[str]] = defaultdict(set)
        self.missing: dict[str, set[str]] = defaultdict(set)
        self.ambient_max_c = ambient_max_c
        # Electrical connectivity represents the fitted assembly. Keep omitted
        # pins separately for diagnostics (e.g. a deliberately unfitted pull-up).
        candidates = tuple(parts)
        self.parts = tuple(p for p in candidates if p.populated)
        self.members: dict[str, list[_Member]] = defaultdict(list)
        self.omitted: dict[str, list[_Member]] = defaultdict(list)
        for part in candidates:
            index = self.members if part.populated else self.omitted
            for pin in part.pins:
                if pin.net is not None:
                    index[pin.net].append(_Member(part, pin))
        self.declared = dict(net_voltages or {})
        self.voltages, self.voltage_origin = self._rail_voltages()

    def assess(self, rule: str, subject: str, missing: str = "") -> None:
        self.subjects[rule].add(subject)
        if missing:
            self.missing[rule].add(f"{subject}: {missing}")

    def _rail_voltages(self) -> tuple[dict[str, float], dict[str, str]]:
        """Nominal net voltages: grounds, declared nets, names, then through series links.

        A fuse, polyfuse, ferrite bead or 0 Ohm link carries its neighbour's voltage;
        nothing else is propagated (a regulator or resistor changes it).
        """
        volts: dict[str, float] = {}
        origin: dict[str, str] = {}
        for net in self.members:
            if self.is_ground(net):
                volts[net], origin[net] = 0.0, "ground"
            elif net in self.declared:
                volts[net], origin[net] = self.declared[net], "declared"
            elif (named := rail_voltage(net)) is not None:
                volts[net], origin[net] = named, "net name"
        links = [p for p in self.parts if _series_link(p)]
        changed = True
        while changed:
            changed = False
            for part in links:
                a, b = (pin.net for pin in part.pins)
                for src, dst in ((a, b), (b, a)):
                    if src in volts and dst is not None and dst not in volts:
                        volts[dst] = volts[src]
                        origin[dst] = f"{src} through {part.reference}"
                        changed = True
        return volts, origin

    def voltage(self, net: str | None) -> float | None:
        return None if net is None else self.voltages.get(net)

    def supply_voltage(self, part: NetlistPart) -> float | None:
        """Highest known voltage on the part's non-ground power_in pins."""
        known = [
            v
            for pin in part.pins
            if pin.electrical_type == "power_in" and not self.is_ground(pin.net)
            and (v := self.voltage(pin.net)) is not None
        ]
        return max(known) if known else None

    def is_ground(self, net: str | None) -> bool:
        return net is not None and ground_named(net)

    def is_rail(self, net: str | None) -> bool:
        if net is None or self.is_ground(net):
            return False
        if self.voltage(net) or _SUPPLY_NAME.match(net):
            return True
        return any(
            m.pin.electrical_type == "power_out"
            or (m.pin.electrical_type == "power_in" and m.part.family == "other")
            for m in self.members.get(net, ())
        )

    def two_terminal(self, net: str, family: str, *, populated: bool = True) -> list[_Member]:
        return [
            m
            for m in (self.members if populated else self.omitted).get(net, ())
            if m.part.family == family
        ]

    def pulls_to(self, net: str, target: Literal["rail", "ground"]) -> list[_Member]:
        test = self.is_rail if target == "rail" else self.is_ground
        return [m for m in self.two_terminal(net, "resistor") if test(m.part.other_net(m.pin))]


def _finding(
    rule: str,
    severity: Severity,
    where: str,
    evidence: str,
    action: str,
    *,
    refs: Iterable[str] = (),
    nets: Iterable[str] = (),
    pins: Iterable[str] = (),
) -> ReviewFinding:
    return ReviewFinding(
        rule=rule,
        severity=severity,
        scope="net" if nets else "component",
        where=where,
        evidence=evidence,
        suggested_action=action,
        source="check",
        category="netlist",
        component_refs=tuple(sorted(set(refs))),
        net_refs=tuple(sorted(set(nets))),
        pin_refs=tuple(sorted(set(pins))),
    )


def _ohms(value: float) -> str:
    return f"{value / 1e3:.3g} kOhm" if value >= 1e3 else f"{value:.3g} Ohm"


def check_usb_c_sink(netlist: _Netlist) -> list[ReviewFinding]:
    """7.8: a USB-C sink has its own 5.1 kOhm Rd on CC1 and on CC2; duplicate D+/D- pins tied."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        if part.family != "connector" or "USB_C" not in part.name:
            continue
        netlist.assess("7.8", part.reference)
        by_name: dict[str, list[NetlistPin]] = defaultdict(list)
        for pin in part.pins:
            by_name[pin.name].append(pin)
        ref = part.reference
        for line in ("D+", "D-"):
            pins = by_name.get(line, [])
            nets = {p.net for p in pins}
            if len(pins) == 2 and len(nets) == 2:
                where = f"{ref} " + "/".join(p.number for p in pins)
                findings.append(
                    _finding(
                        "7.8",
                        "blocker",
                        where,
                        f"{ref} has two {line} pins ({where}) on different nets "
                        f"({', '.join(str(n) for n in sorted(nets, key=str))}). A USB-C plug "
                        "can be inserted either way up; one orientation would leave USB "
                        "data disconnected.",
                        f"Tie both {line} pins of {ref} to the same net.",
                        refs=[ref],
                        nets=[n for n in nets if n],
                        pins=[f"{ref}.{p.number}" for p in pins],
                    )
                )
        cc1 = by_name.get("CC1", [])
        cc2 = by_name.get("CC2", [])
        if len(cc1) != 1 or len(cc2) != 1:
            netlist.assess("7.8", ref, "CC1/CC2 pin names unavailable")
            continue
        cc_nets = (cc1[0].net, cc2[0].net)
        if cc_nets == (None, None):
            findings.append(
                _finding(
                    "7.8",
                    "blocker",
                    f"{ref} CC1/CC2",
                    f"{ref} leaves CC1 and CC2 unconnected. A USB-C source only turns "
                    "VBUS on after it sees a sink's Rd on a CC line, so a C-to-C cable "
                    "would deliver no power.",
                    "Give CC1 and CC2 each their own 5.1 kOhm resistor to GND.",
                    refs=[ref],
                    pins=[f"{ref}.{cc1[0].number}", f"{ref}.{cc2[0].number}"],
                )
            )
            continue
        if cc_nets[0] is not None and cc_nets[0] == cc_nets[1]:
            findings.append(
                _finding(
                    "7.8",
                    "blocker",
                    f"{ref} CC1/CC2",
                    f"{ref} ties CC1 and CC2 together on {cc_nets[0]}. Each CC line needs "
                    "its own Rd: a shared resistor presents two Rd in parallel to some "
                    "sources and misidentifies the sink with e-marked cables.",
                    "Split CC1 and CC2 onto separate nets, each with a 5.1 kOhm to GND.",
                    refs=[ref],
                    nets=[cc_nets[0]],
                )
            )
            continue
        for pin in (cc1[0], cc2[0]):
            net = pin.net
            if net is None:
                findings.append(
                    _finding(
                        "7.8",
                        "blocker",
                        f"{ref} {pin.name}",
                        f"{ref} {pin.name} is unconnected; in one plug orientation the "
                        "source sees no sink and keeps VBUS off.",
                        f"Add a 5.1 kOhm resistor from {pin.name} to GND.",
                        refs=[ref],
                        pins=[f"{ref}.{pin.number}"],
                    )
                )
                continue
            others = [m for m in netlist.members[net] if m.part is not part]
            if any(m.part.family == "other" for m in others) or netlist.pulls_to(net, "rail"):
                netlist.assess("7.8", net, "controller or source role requires review")
                continue  # a PD/CC controller or a source/DRP Rp owns this line
            rd = netlist.pulls_to(net, "ground")
            if not rd:
                findings.append(
                    _finding(
                        "7.8",
                        "blocker",
                        f"{ref} {pin.name} ({net})",
                        f"{net} ({ref} {pin.name}) has no resistor to GND. A USB-C sink "
                        "without a controller identifies itself with Rd = 5.1 kOhm on "
                        "each CC line; without it a C-to-C cable delivers no power.",
                        f"Add a 5.1 kOhm (1 %) resistor from {net} to GND.",
                        refs=[ref],
                        nets=[net],
                        pins=[f"{ref}.{pin.number}"],
                    )
                )
                continue
            for member in rd:
                ohms = component_quantity(member.part.value)
                low = USB_C_SINK_RD_OHMS * (1 - USB_C_RD_TOLERANCE)
                high = USB_C_SINK_RD_OHMS * (1 + USB_C_RD_TOLERANCE)
                if ohms is None or not low <= ohms <= high or len(rd) > 1:
                    stated = "unreadable" if ohms is None else _ohms(ohms)
                    findings.append(
                        _finding(
                            "7.8",
                            "warning",
                            f"{member.part.reference} on {net}",
                            f"{net} ({ref} {pin.name}) is pulled to GND by "
                            f"{len(rd)} resistor(s); {member.part.reference} is "
                            f"{member.part.value!r} ({stated}). A sink's Rd is one "
                            "5.1 kOhm per CC line.",
                            "Use exactly one 5.1 kOhm 1 % resistor to GND per CC line.",
                            refs=[ref, member.part.reference],
                            nets=[net],
                        )
                    )
    return findings


def _i2c_line(net: str, netlist: _Netlist) -> str | None:
    match = _I2C_NET.search(net)
    if match:
        return match.group(3).upper()
    for member in netlist.members[net]:
        name = member.pin.name.upper()
        if name in {"SDA", "SCL", "I2C_SDA", "I2C_SCL"}:
            return name[-3:]
    return None


def check_i2c_pullups(netlist: _Netlist) -> list[ReviewFinding]:
    """7.9: every I2C line has a fitted pull-up to a rail, inside the UM10204 window."""
    findings: list[ReviewFinding] = []
    for net in sorted(netlist.members):
        line = _i2c_line(net, netlist)
        if line is None:
            continue
        devices = [m for m in netlist.members[net] if m.part.family == "other"]
        if not devices:
            continue
        netlist.assess("7.9", net)
        pulls = netlist.pulls_to(net, "rail")
        refs = [m.part.reference for m in netlist.members[net]]
        if not pulls:
            fitted_off = [
                m.part.reference
                for m in netlist.two_terminal(net, "resistor", populated=False)
                if not m.part.populated and netlist.is_rail(m.part.other_net(m.pin))
            ]
            off_board = any(m.part.family == "connector" for m in netlist.members[net])
            reason = (
                f"its pull-up {', '.join(fitted_off)} is marked not fitted"
                if fitted_off
                else "no resistor connects it to a supply rail"
            )
            findings.append(
                _finding(
                    "7.9",
                    "warning" if off_board and not fitted_off else "blocker",
                    net,
                    f"I2C {line} net {net} has no fitted pull-up: {reason}. I2C outputs "
                    "only pull low; without a pull-up the line never returns high. "
                    "MCU internal pull-ups (tens of kOhm) are too weak for the bus."
                    + (
                        " The net leaves the board, so the pull-up may be off-board; "
                        "that must be declared, not assumed."
                        if off_board and not fitted_off
                        else ""
                    ),
                    f"Fit a pull-up from {net} to the bus supply (2.2-10 kOhm typical).",
                    refs=refs,
                    nets=[net],
                )
            )
            continue
        values = [component_quantity(m.part.value) for m in pulls]
        if any(v is None or v <= 0 for v in values):
            continue
        r_eq = 1.0 / sum(1.0 / v for v in values if v)
        rails = {m.part.other_net(m.pin) for m in pulls}
        volts = [rail_voltage(r) for r in rails if r]
        if volts and all(v is not None for v in volts):
            vdd = max(v for v in volts if v is not None)
            r_min = (vdd - I2C_V_OL) / I2C_SINK_CURRENT_A
            if r_eq < r_min * 0.98:
                findings.append(
                    _finding(
                        "7.9",
                        "warning",
                        net,
                        f"I2C {line} net {net}: pull-up {_ohms(r_eq)} to {vdd:g} V asks a "
                        f"device to sink {(vdd - I2C_V_OL) / r_eq * 1e3:.2f} mA at "
                        f"V_OL = 0.4 V; the bus limit is 3 mA, so R >= {_ohms(r_min)}.",
                        f"Raise the pull-up on {net} to at least {_ohms(r_min)}.",
                        refs=refs,
                        nets=[net],
                    )
                )
        c_est = I2C_PIN_CAPACITANCE_F * len(devices) + I2C_WIRING_CAPACITANCE_F
        r_max = I2C_RISE_FACTOR * I2C_STANDARD_RISE_S / c_est
        if r_eq > r_max:
            findings.append(
                _finding(
                    "7.9",
                    "warning",
                    net,
                    f"I2C {line} net {net}: pull-up {_ohms(r_eq)} exceeds the Standard-mode "
                    f"(100 kHz, 1000 ns rise) limit of {_ohms(r_max)} for an ESTIMATED "
                    f"{c_est * 1e12:.0f} pF bus ({len(devices)} device pins at 10 pF plus "
                    "10 pF wiring; an assumption, not a measurement).",
                    f"Lower the pull-up on {net}, or declare a measured bus capacitance.",
                    refs=refs,
                    nets=[net],
                )
            )
    return findings


def check_open_drain_pullups(netlist: _Netlist) -> list[ReviewFinding]:
    """7.10: an open-collector/open-drain output net has something that pulls it high."""
    findings: list[ReviewFinding] = []
    for net in sorted(netlist.members):
        members = netlist.members[net]
        open_drain = [m for m in members if m.pin.electrical_type == "open_collector"]
        if not open_drain or len(members) < 2:
            continue
        netlist.assess("7.10", net)
        others = [m for m in members if m.pin.electrical_type != "open_collector"]
        if netlist.pulls_to(net, "rail") or netlist.is_rail(net):
            continue
        if any(m.pin.electrical_type in _DRIVER_TYPES for m in others):
            continue
        if any(m.part.family in {"led", "inductor", "other"}
               and m.pin.electrical_type == "passive"
               for m in others):
            continue  # a load (LED, relay coil, transistor) is what the output sinks
        sources = ", ".join(f"{m.part.reference} {m.pin.name or m.pin.number}"
                            for m in open_drain)
        maybe_internal = any(m.pin.electrical_type == "bidirectional" for m in others)
        off_board = any(m.part.family == "connector" for m in others)
        findings.append(
            _finding(
                "7.10",
                "warning" if maybe_internal or off_board else "blocker",
                net,
                f"{net} is driven only by open-drain output(s) {sources} and nothing pulls "
                "it high, so it can never read as a logic 1."
                + (
                    " A bidirectional pin on the net may have an internal pull-up, but "
                    "the netlist cannot show it."
                    if maybe_internal
                    else ""
                )
                + (" The net leaves the board; a pull-up there must be declared."
                   if off_board else ""),
                f"Add a pull-up from {net} to the I/O rail of the pin reading it "
                "(10 kOhm typical), or declare the internal/off-board pull-up.",
                refs=[m.part.reference for m in members],
                nets=[net],
                pins=[f"{m.part.reference}.{m.pin.number}" for m in open_drain],
            )
        )
    return findings


def check_crystal_load_network(netlist: _Netlist) -> list[ReviewFinding]:
    """7.11: a passive crystal has matched load caps to GND, grounded case pins, no stubs."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        if part.family != "crystal" or not part.populated:
            continue
        netlist.assess("7.11", part.reference,
                       "" if part.limit("load_capacitance_f") else "load capacitance unknown")
        ref = part.reference
        terminals = [p for p in part.pins if p.name != "G"]
        if len(terminals) != 2 or any(p.net is None for p in terminals):
            continue
        loads: list[tuple[NetlistPin, list[_Member]]] = []
        for pin in terminals:
            net = pin.net or ""
            loads.append((pin, [m for m in netlist.two_terminal(net, "capacitor")
                                if netlist.is_ground(m.part.other_net(m.pin))]))
            probes = [m.part.reference for m in netlist.members[net]
                      if m.part.family == "testpoint"]
            if probes:
                findings.append(
                    _finding(
                        "7.11",
                        "warning",
                        net,
                        f"Crystal net {net} carries test point(s) {', '.join(probes)}. "
                        "A probe adds picofarads to a node whose load is only a few "
                        "picofarads and can stop the oscillator.",
                        "Remove the test point; probe the oscillator's buffered output.",
                        refs=[ref, *probes],
                        nets=[net],
                    )
                )
        sided = [bool(caps) for _, caps in loads]
        nets = [p.net for p, _ in loads if p.net]
        if not any(sided):
            findings.append(
                _finding(
                    "7.11",
                    "warning",
                    ref,
                    f"Crystal {ref} has no load capacitor to GND on either terminal. That is "
                    "correct only when the oscillator has internal load capacitance.",
                    f"Add equal load caps, C = 2 (C_L - C_stray), from each {ref} terminal "
                    "to GND, or declare the IC's internal load capacitance.",
                    refs=[ref],
                    nets=nets,
                )
            )
        elif not all(sided):
            findings.append(
                _finding(
                    "7.11",
                    "warning",
                    ref,
                    f"Crystal {ref} has a load capacitor on only one terminal; the "
                    "Pierce oscillator expects one to GND on each side.",
                    f"Add the matching load capacitor on the other {ref} terminal.",
                    refs=[ref],
                    nets=nets,
                )
            )
        else:
            totals = []
            for _, caps in loads:
                values = [component_quantity(m.part.value) for m in caps]
                totals.append(None if None in values else sum(v for v in values if v))
            if None not in totals and totals[0] and totals[1]:
                a, b = (float(t) for t in totals if t is not None)
                if abs(a - b) / max(a, b) > CRYSTAL_LOAD_MISMATCH:
                    findings.append(
                        _finding(
                            "7.11",
                            "warning",
                            ref,
                            f"Crystal {ref} load capacitors differ: {a * 1e12:.3g} pF and "
                            f"{b * 1e12:.3g} pF. C_L = C1 C2 / (C1 + C2) + C_stray assumes "
                            "them equal.",
                            "Use equal load capacitors, C = 2 (C_L - C_stray).",
                            refs=[ref, *(m.part.reference for _, caps in loads for m in caps)],
                            nets=nets,
                        )
                    )
            c_load = part.limit("load_capacitance_f")
            if c_load is not None and None not in totals:
                low = 2 * (c_load - CRYSTAL_STRAY_MAX_F)
                high = 2 * (c_load - CRYSTAL_STRAY_MIN_F)
                outside = [t for t in totals if t is not None and not low * 0.95 <= t
                           <= high * 1.05]
                if outside:
                    shown = " and ".join(f"{t * 1e12:.3g} pF" for t in totals if t is not None)
                    findings.append(
                        _finding(
                            "7.11",
                            "warning",
                            ref,
                            f"Crystal {ref} is specified for C_L = {c_load * 1e12:.3g} pF "
                            f"({part.limits_source}); its load capacitors are {shown}. "
                            f"C = 2 (C_L - C_stray) with C_stray 1-5 pF gives "
                            f"{low * 1e12:.3g}-{high * 1e12:.3g} pF; outside that the "
                            "oscillator runs off frequency or may not start.",
                            f"Use two {2 * (c_load - 3e-12) * 1e12:.3g} pF C0G capacitors "
                            "(C_stray 3 pF), or the MCU datasheet's value for this crystal.",
                            refs=[ref, *(m.part.reference for _, caps in loads for m in caps)],
                            nets=nets,
                        )
                    )
        for pin in part.pins:
            if pin.name != "G":
                continue
            if pin.net is None:
                findings.append(
                    _finding(
                        "7.11",
                        "style",
                        f"{ref}.{pin.number}",
                        f"Crystal {ref} case pin {pin.number} is left unconnected; the "
                        "case is normally grounded as a shield.",
                        f"Connect {ref} pin {pin.number} to GND unless the datasheet says "
                        "otherwise.",
                        refs=[ref],
                        pins=[f"{ref}.{pin.number}"],
                    )
                )
            elif not netlist.is_ground(pin.net):
                findings.append(
                    _finding(
                        "7.11",
                        "warning",
                        f"{ref}.{pin.number}",
                        f"Crystal {ref} case pin {pin.number} is on {pin.net}, not ground.",
                        f"Connect {ref} pin {pin.number} to GND.",
                        refs=[ref],
                        nets=[pin.net],
                        pins=[f"{ref}.{pin.number}"],
                    )
                )
    return findings


_ROLE_PAIRS = (("SDA", "SCL"), ("D+", "D-"), ("MOSI", "MISO"))
_ROLE_ALIASES = {"DP": "D+", "USB_DP": "D+", "USB_D+": "D+", "DM": "D-", "USB_DM": "D-",
                 "USB_D-": "D-"}


def _roles(pin_name: str) -> set[str]:
    roles = set()
    for raw in pin_name.upper().split("/"):
        token = _ROLE_ALIASES.get(raw.strip(), raw.strip())
        for role in ("SDA", "SCL", "D+", "D-", "MOSI", "MISO"):
            if token == role or re.fullmatch(rf"\w+_{re.escape(role)}\d*", token):
                roles.add(role)
    return roles


def check_bus_pin_roles(netlist: _Netlist) -> list[ReviewFinding]:
    """7.12: no net joins SDA with SCL, D+ with D-, or MOSI with MISO."""
    findings: list[ReviewFinding] = []
    for net in sorted(netlist.members):
        tagged = [(m, _roles(m.pin.name)) for m in netlist.members[net]]
        if any(roles for _, roles in tagged):
            netlist.assess("7.12", net)
        for first, second in _ROLE_PAIRS:
            a = [(m, r) for m, r in tagged if first in r]
            b = [(m, r) for m, r in tagged if second in r]
            if not a or not b or {m.part.reference for m, _ in a} == {
                m.part.reference for m, _ in b
            }:
                continue
            exact = any(len(r) == 1 for _, r in a) and any(len(r) == 1 for _, r in b)
            names = ", ".join(f"{m.part.reference} {m.pin.name}" for m, _ in a + b)
            findings.append(
                _finding(
                    "7.12",
                    "blocker" if exact else "warning",
                    net,
                    f"Net {net} joins {first} and {second} pins ({names}). Data must go to "
                    "data and clock to clock; a swapped pair passes ERC and never works."
                    + ("" if exact else " (Read from multiplexed pin names; check which "
                       "function the firmware uses.)"),
                    f"Reconnect so {first} meets {first} and {second} meets {second}.",
                    refs=[m.part.reference for m, _ in a + b],
                    nets=[net],
                    pins=[f"{m.part.reference}.{m.pin.number}" for m, _ in a + b],
                )
            )
    return findings


# --- Batch 2 (rulebook 7.13-7.20): rails, ratings and supplies ---------------------

_RATED_V = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?V(?:DC)?(?![\w])", re.IGNORECASE)
_CLASS1 = re.compile(r"C0G|NP0", re.IGNORECASE)
_CLASS2 = re.compile(r"X5R|X6S|X7R|X7S|X7T|X8R|Y5V|Z5U", re.IGNORECASE)
_TIMING_ROLE = re.compile(
    r"timing|filter|low-?pass|high-?pass|oscillat|crystal|load.?cap|audio|coupling",
    re.IGNORECASE,
)
_GROUND_PIN = re.compile(r"^(~\{)?([ADPS]?GND\w*|VSS\w*|GND|EP)(\})?$", re.IGNORECASE)
_FLOATING_EXEMPT = frozenset({"input"})


@dataclass(frozen=True)
class CapacitorFacts:
    rated_v: float | None
    technology: Literal["class1", "class2", "film", "electrolytic", "tantalum", "unknown"]
    source: str


def capacitor_facts(part: NetlistPart) -> CapacitorFacts:
    """Rating and technology as the design states them (value text, then MPN text).

    These are declared facts, not datasheet evidence; findings say so.
    """
    text = f"{part.value} {part.mpn}"
    rated = _RATED_V.search(part.value) or _RATED_V.search(part.mpn)
    technology: Literal["class1", "class2", "film", "electrolytic", "tantalum", "unknown"]
    if re.search(r"tantal", text, re.IGNORECASE):
        technology = "tantalum"
    elif re.search(r"electrolytic|alumin", text, re.IGNORECASE) or part.name.startswith(
        ("CP", "C_Polarized")
    ):
        technology = "electrolytic"
    elif re.search(r"\bfilm\b|\bMKS|\bMKT|\bMKP", text, re.IGNORECASE):
        technology = "film"
    elif _CLASS1.search(text):
        technology = "class1"
    elif _CLASS2.search(text):
        technology = "class2"
    else:
        technology = "unknown"
    return CapacitorFacts(
        float(rated.group(1)) if rated else None, technology, f"value {part.value!r}, MPN "
        f"{part.mpn!r}"
    )


def check_capacitor_voltage(netlist: _Netlist) -> list[ReviewFinding]:
    """7.13: a capacitor's rating clears the DC across it; a polarised one faces the right way."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        if part.family != "capacitor" or not part.populated:
            continue
        first, second = part.pins
        v1, v2 = netlist.voltage(first.net), netlist.voltage(second.net)
        netlist.assess("7.13", part.reference,
                       "DC voltage unknown" if v1 is None or v2 is None else "")
        if v1 is None or v2 is None:
            continue
        nets = [n for n in (first.net, second.net) if n]
        facts = capacitor_facts(part)
        if facts.rated_v is None:
            netlist.assess("7.13", part.reference, "voltage rating unknown")
        vdc = abs(v1 - v2)
        ref = part.reference
        polarised = part.name.startswith(("CP", "C_Polarized"))
        if polarised and v1 < v2:  # KiCad CP pin 1 is positive (rulebook 8.4)
            findings.append(_finding(
                "7.13", "blocker", ref,
                f"Polarised capacitor {ref} has its positive pin 1 on {first.net} ({v1:g} V) "
                f"and pin 2 on {second.net} ({v2:g} V): it is reverse-biased.",
                f"Swap {ref}'s pins so pin 1 (+) sits on the higher-voltage net.",
                refs=[ref], nets=nets,
            ))
        if facts.rated_v is None or vdc == 0:
            continue
        ratio = facts.rated_v / vdc
        if ratio <= 1.0:
            severity: Severity = "blocker"
            why = "at or below the DC across it"
        elif ratio < 1.5:
            severity, why = "warning", "under the 1.5x floor (williams-cdc C2)"
        elif ratio < 2.0 and facts.technology == "class2":
            severity = "warning"
            why = ("under 2x for a Class 2 ceramic, which loses much of its capacitance "
                   "under DC bias")
        elif ratio < 2.0:
            severity, why = "style", "under the preferred 2x margin"
        else:
            continue
        findings.append(_finding(
            "7.13", severity, ref,
            f"{ref} is rated {facts.rated_v:g} V ({facts.source}, as declared) and sees "
            f"{vdc:g} V DC between {first.net} and {second.net}: {ratio:.2f}x, {why}.",
            f"Choose a {ref} rated at least {2 * vdc:g} V, or confirm the part's DC-bias "
            "curve and lifetime at this voltage.",
            refs=[ref], nets=nets,
        ))
    return findings


def check_capacitor_dielectric(netlist: _Netlist) -> list[ReviewFinding]:
    """7.14: frequency- and time-setting capacitors are not Class 2 ceramics."""
    crystal_loads: set[str] = set()
    for part in netlist.parts:
        if part.family != "crystal":
            continue
        for pin in part.pins:
            if pin.name == "G" or pin.net is None:
                continue
            for m in netlist.two_terminal(pin.net, "capacitor"):
                if netlist.is_ground(m.part.other_net(m.pin)):
                    crystal_loads.add(m.part.reference)
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        if part.family != "capacitor" or not part.populated:
            continue
        timing = part.reference in crystal_loads or bool(_TIMING_ROLE.search(part.role))
        if timing:
            netlist.assess("7.14", part.reference, "dielectric unknown"
                           if capacitor_facts(part).technology == "unknown" else "")
        if not timing or capacitor_facts(part).technology != "class2":
            continue
        use = "crystal load" if part.reference in crystal_loads else f"role {part.role!r}"
        findings.append(_finding(
            "7.14", "warning", part.reference,
            f"{part.reference} ({use}) is a Class 2 ceramic ({part.value!r}, {part.mpn!r}). "
            "Its capacitance moves with DC bias, temperature and age, which shifts the "
            "frequency or time constant it sets.",
            f"Use C0G/NP0 (or film) for {part.reference}; if no C0G exists at this value, "
            "record why Class 2 is acceptable.",
            refs=[part.reference],
        ))
    return findings


def check_supply_decoupling(netlist: _Netlist) -> list[ReviewFinding]:
    """7.15: every IC supply net and regulator output has a capacitor to ground."""
    findings: list[ReviewFinding] = []
    pins_on: dict[str, list[str]] = defaultdict(list)
    for part in netlist.parts:
        if part.family != "other" or not part.populated:
            continue
        for pin in part.pins:
            regulator_out = (pin.electrical_type == "power_out"
                             and part.library.startswith("Regulator"))
            if pin.net is None or netlist.is_ground(pin.net):
                continue
            if pin.electrical_type == "power_in" or regulator_out:
                pins_on[pin.net].append(f"{part.reference}.{pin.number}")
    for net, pins in sorted(pins_on.items()):
        netlist.assess("7.15", net)
        caps = [m for m in netlist.two_terminal(net, "capacitor")
                if netlist.is_ground(m.part.other_net(m.pin))]
        refs = sorted({p.split(".")[0] for p in pins})
        if not caps:
            findings.append(_finding(
                "7.15", "warning", net,
                f"Supply net {net} feeds {', '.join(pins)} but has no capacitor to ground. "
                "An IC draws its switching current from the nearest capacitor; a "
                "regulator output usually needs one to be stable.",
                f"Add a local ceramic (100 nF class) from {net} to ground at each IC, plus "
                "the regulator's datasheet output capacitor.",
                refs=refs, nets=[net], pins=pins,
            ))
        elif len(caps) < len(pins):
            findings.append(_finding(
                "7.15", "style", net,
                f"Supply net {net} has {len(caps)} capacitor(s) to ground for {len(pins)} "
                f"supply pins ({', '.join(pins)}). The usual practice is one per supply pin.",
                "Add a 100 nF ceramic per supply pin, unless the datasheet says otherwise.",
                refs=refs, nets=[net], pins=pins,
            ))
    return findings


def check_fet_gate_defined(netlist: _Netlist) -> list[ReviewFinding]:
    """7.16: a MOSFET gate driven by an IC pin has a pull resistor for reset and boot."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        if part.library != "Transistor_FET" or not part.populated:
            continue
        pins = {p.name: p for p in part.pins}
        gate, source = pins.get("G"), pins.get("S")
        netlist.assess("7.16", part.reference,
                       "" if gate and source else "gate/source pin identity missing")
        if gate is None or gate.net is None:
            continue
        nets = {gate.net}
        for m in netlist.two_terminal(gate.net, "resistor"):
            far = m.part.other_net(m.pin)
            if far is not None and not netlist.is_rail(far) and not netlist.is_ground(far):
                nets.add(far)
        drivers = [m for n in nets for m in netlist.members[n]
                   if m.part.family == "other" and m.part is not part
                   and m.pin.electrical_type in {"output", "bidirectional", "tri_state"}]
        if not drivers:
            continue
        sinks = {source.net if source else None} | {
            n for n in netlist.members if netlist.is_ground(n) or netlist.is_rail(n)}
        pulled = any(netlist.pulls_to(n, "ground") or netlist.pulls_to(n, "rail")
                     or any(m.part.other_net(m.pin) in sinks
                            for m in netlist.two_terminal(n, "resistor"))
                     for n in nets)
        if pulled:
            continue
        names = ", ".join(f"{m.part.reference} {m.pin.name}" for m in drivers)
        findings.append(_finding(
            "7.16", "warning", part.reference,
            f"{part.reference}'s gate ({gate.net}) is driven only by {names}. While that IC "
            "is in reset or booting its pin floats, so the gate, and the load, are "
            "undefined.",
            f"Add a high-value resistor (10-100 kOhm) from {part.reference}'s gate to its "
            "source, on the IC side of any gate resistor.",
            refs=[part.reference, *(m.part.reference for m in drivers)],
            nets=sorted(nets),
        ))
    return findings


def check_dc_floating_inputs(netlist: _Netlist) -> list[ReviewFinding]:
    """7.17: an IC input reached only through capacitors has no DC level."""
    findings: list[ReviewFinding] = []
    for net in sorted(netlist.members):
        members = netlist.members[net]
        inputs = [m for m in members
                  if m.part.family == "other" and m.pin.electrical_type in _FLOATING_EXEMPT]
        if not inputs or len(members) < 2 or netlist.voltage(net) is not None:
            continue
        netlist.assess("7.17", net)
        dc_path = [m for m in members
                   if m.part.family != "capacitor" and m.pin.electrical_type != "input"]
        if dc_path:
            continue
        caps = sorted({m.part.reference for m in members if m.part.family == "capacitor"})
        if not caps:
            continue
        names = ", ".join(f"{m.part.reference} {m.pin.name or m.pin.number}" for m in inputs)
        findings.append(_finding(
            "7.17", "warning", net,
            f"Input(s) {names} on {net} connect only through capacitor(s) "
            f"{', '.join(caps)}: nothing sets the DC level, so the input drifts to a rail "
            "(an AC-coupled op-amp input saturates).",
            f"Add a bias resistor from {net} to the intended DC level (mid-supply for a "
            "single-supply amplifier).",
            refs=[*caps, *(m.part.reference for m in inputs)], nets=[net],
        ))
    return findings


def check_ground_nets(netlist: _Netlist) -> list[ReviewFinding]:
    """7.18: one ground net unless a split is declared; an IC's grounds share it."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        if part.family != "other":
            continue
        grounds: dict[str, list[str]] = defaultdict(list)
        for pin in part.pins:
            if pin.net is not None and _GROUND_PIN.match(pin.name):
                netlist.assess("7.18", part.reference)
                grounds[pin.net].append(pin.name)
        if len(grounds) > 1:
            listing = "; ".join(f"{n}: {', '.join(sorted(set(v)))}"
                                for n, v in sorted(grounds.items()))
            findings.append(_finding(
                "7.18", "warning", part.reference,
                f"{part.reference}'s ground pins sit on {len(grounds)} different nets "
                f"({listing}). Analog and digital grounds of one IC belong on one net in "
                "nearly every design; separate them by placement, not by net.",
                f"Put all of {part.reference}'s ground pins on one ground net, or declare "
                "why this split is needed.",
                refs=[part.reference], nets=sorted(grounds),
            ))
    ground_nets = sorted(n for n in netlist.members if netlist.is_ground(n))
    if len(ground_nets) > 1:
        findings.append(_finding(
            "7.18", "style", "global",
            f"The design has {len(ground_nets)} ground nets ({', '.join(ground_nets)}). "
            "One ground, partitioned by placement, is the default (Ott; corpus videos).",
            "Merge the grounds unless an isolation or measurement reason is declared.",
            nets=ground_nets,
        ))
    return findings


def check_rail_domains(netlist: _Netlist) -> list[ReviewFinding]:
    """7.19: no signal is driven or pulled above the supply of an input it reaches."""
    findings: list[ReviewFinding] = []
    for net in sorted(netlist.members):
        if netlist.is_rail(net) or netlist.is_ground(net):
            continue
        members = netlist.members[net]
        sources: list[tuple[float, str, NetlistPart | None]] = []
        for m in netlist.pulls_to(net, "rail"):
            v = netlist.voltage(m.part.other_net(m.pin))
            if v is not None:
                sources.append((v, f"pull-up {m.part.reference} to "
                                   f"{m.part.other_net(m.pin)}", None))
        for m in members:
            if m.part.family == "other" and m.pin.electrical_type in {
                "output", "bidirectional", "tri_state", "power_out"
            }:
                v = netlist.supply_voltage(m.part)
                if v is not None:
                    sources.append((v, f"{m.part.reference} {m.pin.name}", m.part))
        if not sources:
            continue
        for m in members:
            if m.part.family != "other" or m.pin.electrical_type not in {
                "input", "bidirectional"
            }:
                continue
            vr = netlist.supply_voltage(m.part)
            netlist.assess("7.19", net, "receiver supply unknown" if vr is None else "")
            if vr is None:
                continue
            tolerant = m.part.limit("io_max_v", "input_max_v")
            margin = m.part.limit("io_over_supply_v")
            if tolerant is None and margin is not None:
                tolerant = vr + margin
            ceiling = tolerant if tolerant is not None else vr + 0.3
            worst = max((s for s in sources if s[2] is not m.part), default=None,
                        key=lambda s: s[0])
            if worst is None or worst[0] <= ceiling:
                continue
            findings.append(_finding(
                "7.19", "warning", f"{m.part.reference} {m.pin.name} on {net}",
                f"{worst[1]} takes {net} to {worst[0]:g} V, but {m.part.reference} "
                f"{m.pin.name} runs from {vr:g} V. Its ESD clamp diode would conduct into "
                f"the {vr:g} V rail (limit {ceiling:g} V"
                + ("" if tolerant is None else ", from its component card") + ").",
                f"Pull up to {m.part.reference}'s own rail, add a level shifter or divider, "
                "or record a reviewed tolerant-input limit on its component card.",
                refs=[m.part.reference], nets=[net],
                pins=[f"{m.part.reference}.{m.pin.number}"],
            ))
    return findings


def check_card_operating_limits(netlist: _Netlist) -> list[ReviewFinding]:
    """7.20: supplies, regulator headroom and TVS stand-off within the component card."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        rails = [p for p in part.pins if p.electrical_type == "power_in"
                 and not netlist.is_ground(p.net)]
        if rails or part.limit("vrwm_v") is not None:
            if not part.limits:
                netlist.assess("7.20", part.reference, "no matching operating limits")
            elif part.limit("vcc_max_v", "vdd_max_v", "vin_max_v", "vrwm_v") is None:
                netlist.assess("7.20", part.reference, "no supply ceiling on card")
            else:
                netlist.assess("7.20", part.reference)
            for supply in rails:
                if netlist.voltage(supply.net) is None:
                    netlist.assess("7.20", part.reference, f"voltage unknown on {supply.name}")
        if not part.limits or not part.populated:
            continue
        ref, source = part.reference, part.limits_source or f"card {part.mpn}"
        v_max = part.limit("vcc_max_v", "vdd_max_v", "vin_max_v")
        v_min = part.limit("vcc_min_v", "vdd_min_v", "vin_min_v")
        for pin in part.pins:
            if pin.electrical_type != "power_in" or netlist.is_ground(pin.net):
                continue
            v = netlist.voltage(pin.net)
            if v is None:
                continue
            for bound, broken, text in (
                (v_max, v_max is not None and v > v_max, "above its maximum"),
                (v_min, v_min is not None and v < v_min, "below its minimum"),
            ):
                if broken:
                    findings.append(_finding(
                        "7.20", "blocker", f"{ref} {pin.name}",
                        f"{ref} {pin.name} is on {pin.net} at {v:g} V, {text} supply of "
                        f"{bound:g} V ({source}).",
                        f"Change {ref}'s supply or choose a part rated for {v:g} V.",
                        refs=[ref], nets=[pin.net or ""],
                        pins=[f"{ref}.{pin.number}"],
                    ))
        v_out, dropout = part.limit("vout_v"), part.limit("dropout_v")
        v_in = netlist.supply_voltage(part)
        if v_out is not None and dropout is not None and v_in is not None:
            if v_in < v_out + dropout:
                findings.append(_finding(
                    "7.20", "blocker", ref,
                    f"{ref} needs {v_out:g} V + {dropout:g} V dropout = "
                    f"{v_out + dropout:g} V at its input but its supply is {v_in:g} V "
                    f"({source}).",
                    f"Raise {ref}'s input, choose a lower-dropout part or a boost stage.",
                    refs=[ref],
                ))
        vrwm = part.limit("vrwm_v")
        if vrwm is not None:
            for pin in part.pins:
                v = netlist.voltage(pin.net)
                if v is not None and v > vrwm:
                    findings.append(_finding(
                        "7.20", "blocker", f"{ref} on {pin.net}",
                        f"TVS {ref} stands off {vrwm:g} V ({source}) but {pin.net} runs at "
                        f"{v:g} V; it would conduct in normal operation.",
                        f"Choose a TVS with V_RWM at least {v:g} V.",
                        refs=[ref], nets=[pin.net or ""],
                    ))
        for key, types, label in (("cin_min_f", {"power_in"}, "input"),
                                  ("cout_min_f", {"power_out"}, "output")):
            minimum = part.limit(key)
            if minimum is None:
                continue
            for pin in part.pins:
                if pin.electrical_type not in types or pin.net is None:
                    continue
                if netlist.is_ground(pin.net):
                    continue
                caps = [m for m in netlist.two_terminal(pin.net, "capacitor")
                        if netlist.is_ground(m.part.other_net(m.pin))]
                values = [component_quantity(m.part.value) for m in caps]
                if None in values:
                    netlist.assess("7.20", ref, f"cannot read {label} capacitance")
                    continue
                total = sum(v for v in values if v)
                if total < minimum * 0.999:
                    findings.append(_finding(
                        "7.20", "warning", f"{ref} {pin.name}",
                        f"{ref} {label} {pin.name} ({pin.net}) has {total * 1e6:.3g} uF to "
                        f"ground; the datasheet asks for at least {minimum * 1e6:.3g} uF "
                        f"({source}). Nominal values; Class 2 DC-bias loss is not counted.",
                        f"Add {label} capacitance on {pin.net} to at least "
                        f"{minimum * 1e6:.3g} uF, of the type the datasheet names.",
                        refs=[ref, *(m.part.reference for m in caps)], nets=[pin.net],
                    ))
    return findings


def check_regulator_heat(netlist: _Netlist) -> list[ReviewFinding]:
    """7.21: a linear regulator's declared load stays within its card's current and Tj."""
    findings: list[ReviewFinding] = []
    ambient = netlist.ambient_max_c
    ambient_text = (f"declared maximum ambient {ambient:g} C" if ambient is not None
                    else f"ASSUMED ambient {DEFAULT_AMBIENT_C:g} C (none declared)")
    t_a = ambient if ambient is not None else DEFAULT_AMBIENT_C
    for part in netlist.parts:
        v_out, theta = part.limit("vout_v"), part.limit("theta_ja_c_per_w")
        if part.library == "Regulator_Linear" or v_out is not None:
            netlist.assess("7.21", part.reference)
            if None in (v_out, theta, part.limit("iout_max_a"), part.limit("tj_max_c")):
                netlist.assess("7.21", part.reference, "incomplete current or thermal limits")
        if v_out is None or not part.populated:
            continue
        ref, source = part.reference, part.limits_source or f"card {part.mpn}"
        outputs = [p.net for p in part.pins if p.electrical_type == "power_out" and p.net]
        loads = [(n, netlist.currents[n]) for n in outputs if n in netlist.currents]
        v_in = netlist.supply_voltage(part)
        if not loads:
            netlist.assess("7.21", part.reference, "no declared output load")
            continue
        net, current = max(loads, key=lambda item: item[1])
        i_max = part.limit("iout_max_a")
        if i_max is not None and current > i_max:
            findings.append(_finding(
                "7.21", "blocker", ref,
                f"{ref} would supply {current * 1e3:g} mA on {net} (declared); its rated "
                f"output is {i_max * 1e3:g} mA ({source}).",
                f"Choose a regulator rated above {current * 1e3:g} mA or split the load.",
                refs=[ref], nets=[net],
            ))
        if v_in is None or theta is None:
            netlist.assess("7.21", ref, "thermal estimate needs input voltage and theta-JA")
            continue
        power = max(v_in - v_out, 0.0) * current
        t_j = t_a + power * theta
        t_max = part.limit("tj_max_c")
        if t_max is None:
            continue
        if t_j > t_max:
            severity: Severity = "blocker"
        elif t_j > t_max - JUNCTION_MARGIN_C:
            severity = "warning"
        else:
            continue
        findings.append(_finding(
            "7.21", severity, ref,
            f"{ref} drops {v_in:g} V to {v_out:g} V at {current * 1e3:g} mA (declared load on "
            f"{net}): P = {power:.2f} W, T_J = {t_a:g} + {power:.2f} x {theta:g} C/W = "
            f"{t_j:.0f} C against a {t_max:g} C limit ({source}; {ambient_text}). "
            "Theta-JA is the datasheet's test-board figure; board copper changes it.",
            f"Lower {ref}'s input voltage, add a pre-regulator or switch to a buck "
            "converter, or use a package with lower theta-JA and more copper.",
            refs=[ref], nets=[net],
        ))
    return findings


RIPPLE_RATIO_LOW = 0.2
RIPPLE_RATIO_HIGH = 0.4
BUDGET_MARGIN = 1.5


def _buck_stages(netlist: _Netlist) -> list[tuple[NetlistPart, str, NetlistPart, str]]:
    """(controller, switch net, inductor, output net) for each recognisable buck stage."""
    stages = []
    for part in netlist.parts:
        if not part.library.startswith("Regulator_Switching") or not part.populated:
            continue
        for pin in part.pins:
            if pin.net is None or pin.electrical_type in {"power_in", "power_out"}:
                continue
            for m in netlist.two_terminal(pin.net, "inductor"):
                out = m.part.other_net(m.pin)
                if out is not None and not netlist.is_ground(out):
                    stages.append((part, pin.net, m.part, out))
    return stages


def check_buck_magnetics(netlist: _Netlist) -> list[ReviewFinding]:
    """7.22: a buck stage's inductor and catch diode carry the computed peak current."""
    findings: list[ReviewFinding] = []
    for controller, sw, inductor, out in _buck_stages(netlist):
        ref = controller.reference
        netlist.assess("7.22", ref)
        v_in = netlist.supply_voltage(controller)
        v_out = netlist.voltage(out)
        f_sw = controller.limit("fsw_hz")
        if v_in is None or v_out is None or f_sw is None or not 0 < v_out < v_in:
            netlist.assess("7.22", ref, "missing or invalid buck voltages or frequency")
            continue
        declared = netlist.currents.get(out)
        i_out = declared if declared is not None else controller.limit("iout_max_a")
        if i_out is None or i_out <= 0:
            netlist.assess("7.22", ref, "no positive load available")
            continue
        load_text = ("declared load" if declared is not None
                     else f"{ref}'s rated output (no load declared)")
        diode = next(
            (m.part for m in netlist.members[sw]
             if {p.name for p in m.part.pins} >= {"K", "A"}
             and next(p.net for p in m.part.pins if p.name == "K") == sw
             and netlist.is_ground(next(p.net for p in m.part.pins if p.name == "A"))),
            None,
        )
        v_sat = controller.limit("vsat_v") or 0.0
        v_f = diode.limit("vf_v") if diode is not None else None
        v_d = v_f or 0.0
        if diode is None or diode.limit("vrrm_v") is None or diode.limit("if_avg_a") is None:
            netlist.assess("7.22", ref, "catch diode or its ratings unavailable")
        if inductor.limit("isat_a") is None or inductor.limit("irms_a") is None:
            netlist.assess("7.22", ref, "inductor ratings unavailable")
        if v_in - v_sat + v_d <= 0 or f_sw <= 0:
            netlist.assess("7.22", ref, "invalid switching parameters")
            continue
        duty = (v_out + v_d) / (v_in - v_sat + v_d)
        inductance = inductor.limit("inductance_h") or component_quantity(inductor.value)
        if inductance is None or inductance <= 0 or not 0 < duty < 1:
            netlist.assess("7.22", ref, "invalid inductance or duty cycle")
            continue
        tolerance = inductor.limit("inductance_tolerance") or 0.0
        l_min = inductance * (1 - tolerance)
        if l_min <= 0:
            raise ValueError(f"Invalid inductance tolerance for {inductor.reference}")
        ripple = (v_in - v_sat - v_out) * duty / (l_min * f_sw)
        i_peak = i_out + ripple / 2
        basis = (f"V_in {v_in:g} V, V_out {v_out:g} V, {i_out:g} A ({load_text}), "
                 f"f_sw {f_sw / 1e3:g} kHz, L {l_min * 1e6:.3g} uH after tolerance: "
                 f"D = {duty:.2f}, ripple {ripple:.2f} A p-p, I_peak = {i_peak:.2f} A")
        refs = [ref, inductor.reference]
        isat, irms = inductor.limit("isat_a"), inductor.limit("irms_a")
        if isat is not None and isat < i_peak:
            findings.append(_finding(
                "7.22", "blocker", inductor.reference,
                f"{inductor.reference} saturates at {isat:g} A ({inductor.limits_source}) but "
                f"the buck peak is {i_peak:.2f} A ({basis}). A saturated inductor's current "
                "spikes and can destroy the switch.",
                f"Choose an inductor with I_sat above {i_peak * 1.2:.2f} A (20 % margin).",
                refs=refs, nets=[sw, out],
            ))
        if irms is not None and irms < i_out:
            findings.append(_finding(
                "7.22", "warning", inductor.reference,
                f"{inductor.reference}'s rated (heating) current {irms:g} A is below the "
                f"{i_out:g} A load ({inductor.limits_source}).",
                f"Choose an inductor rated above {i_out:g} A RMS.",
                refs=refs, nets=[out],
            ))
        if isat is None:
            findings.append(_finding(
                "7.22", "style", inductor.reference,
                f"{inductor.reference} has no component card with I_sat, so the buck peak "
                f"of {i_peak:.2f} A ({basis}) cannot be checked against it.",
                f"Give {inductor.reference} an exact MPN with a reviewed card.",
                refs=refs, nets=[sw, out],
            ))
        ratio = ripple / i_out
        if not RIPPLE_RATIO_LOW <= ratio <= RIPPLE_RATIO_HIGH:
            findings.append(_finding(
                "7.22", "warning", inductor.reference,
                f"Ripple is {ratio:.0%} of the load ({basis}); the usual design range is "
                f"{RIPPLE_RATIO_LOW:.0%}-{RIPPLE_RATIO_HIGH:.0%} (corpus #113, 4033... short). "
                "Low ripple means a large inductor; high ripple raises peak current and "
                "output ripple. A deliberate choice should be recorded.",
                f"Size L for about 30 % ripple: L = (V_in - V_out) D / (0.3 I f_sw) = "
                f"{(v_in - v_sat - v_out) * duty / (0.3 * i_out * f_sw) * 1e6:.3g} uH.",
                refs=refs, nets=[out],
            ))
        if diode is None:
            continue
        vrrm, i_f = diode.limit("vrrm_v"), diode.limit("if_avg_a")
        drefs = [ref, diode.reference]
        if vrrm is not None and vrrm < v_in:
            findings.append(_finding(
                "7.22", "blocker", diode.reference,
                f"Catch diode {diode.reference} is rated {vrrm:g} V reverse "
                f"({diode.limits_source}) but sees the full {v_in:g} V input when the switch "
                "is on.",
                f"Choose a Schottky rated at least {1.25 * v_in:g} V.",
                refs=drefs, nets=[sw],
            ))
        if i_f is not None:
            average = i_out * (1 - duty)
            if i_f < average:
                severity: Severity = "blocker"
                why = f"below its average current {average:.2f} A = I_out (1 - D)"
            elif i_f < i_out:
                severity = "warning"
                why = (f"above the average {average:.2f} A but below the full load, which it "
                       "carries during start-up and a shorted output")
            else:
                continue
            findings.append(_finding(
                "7.22", severity, diode.reference,
                f"Catch diode {diode.reference} is rated {i_f:g} A average "
                f"({diode.limits_source}), {why} ({basis}).",
                f"Choose a Schottky rated at least {i_out:g} A.",
                refs=drefs, nets=[sw],
            ))
    return findings


def check_rail_budget(netlist: _Netlist) -> list[ReviewFinding]:
    """7.23: the card supply currents on a regulated rail fit its regulator's rating."""
    findings: list[ReviewFinding] = []
    buck_outputs = _buck_stages(netlist)
    for part in netlist.parts:
        i_max = part.limit("iout_max_a")
        if part.library.startswith("Regulator") and i_max is None:
            netlist.assess("7.23", part.reference, "regulator current rating unknown")
        if i_max is None or not part.populated:
            continue
        outputs = [p.net for p in part.pins if p.electrical_type == "power_out" and p.net]
        outputs += [out for ctl, _, _, out in buck_outputs if ctl is part]
        for net in sorted(set(outputs)):
            netlist.assess("7.23", net)
            declared = netlist.currents.get(net)
            # Linear regulators with a fixed output are covered by 7.21.
            if declared is not None and declared > i_max and part.limit("vout_v") is None:
                findings.append(_finding(
                    "7.23", "blocker", f"{part.reference} {net}",
                    f"Declared load on {net} is {declared:g} A, exceeding "
                    f"{part.reference}'s {i_max:g} A rating ({part.limits_source}).",
                    "Select a regulator rated for the declared load or split the load.",
                    refs=[part.reference], nets=[net],
                ))
            # Peak (a radio burst the regulator must deliver), else the datasheet
            # maximum, else a typical value, which is labelled as such.
            loads: dict[str, tuple[float, str]] = {}
            unknown: list[str] = []
            for m in netlist.members[net]:
                if m.part is part or m.pin.electrical_type != "power_in":
                    continue
                for key, label in (("icc_peak_a", "peak"), ("icc_max_a", "max"),
                                   ("icc_typ_a", "typical only")):
                    if (value := m.part.limit(key)) is not None:
                        loads.setdefault(m.part.reference, (value, label))
                        break
                else:
                    unknown.append(m.part.reference)
                    netlist.assess("7.23", net, f"{m.part.reference} supply current unknown")
            if not loads:
                netlist.assess("7.23", net, "no card loads counted")
                continue
            known = [(r, c) for r, (c, _) in sorted(loads.items())]
            total = sum(c for _, c in known)
            listing = ", ".join(f"{r} {c * 1e3:g} mA {label}"
                                for r, (c, label) in sorted(loads.items()))
            rest = (f"; no supply current on file for {', '.join(sorted(set(unknown)))}, so "
                    "this is a lower bound" if unknown else "")
            severity: Severity | None = None
            if total > i_max:
                severity, why = "blocker", "exceeds"
            elif total * BUDGET_MARGIN > i_max:
                severity, why = "style", f"is within {BUDGET_MARGIN:g}x of"
            if severity is not None:
                findings.append(_finding(
                    "7.23", severity, f"{part.reference} {net}",
                    f"Card supply currents on {net} add to {total * 1e3:g} mA "
                    f"({listing}{rest}), which {why} {part.reference}'s rated "
                    f"{i_max * 1e3:g} mA ({part.limits_source}).",
                    f"Choose a regulator rated at least {total * BUDGET_MARGIN * 1e3:.0f} mA, "
                    "or split the load.",
                    refs=[part.reference, *(r for r, _ in known)], nets=[net],
                ))
            if declared is not None and declared < total:
                findings.append(_finding(
                    "7.23", "warning", net,
                    f"The declared load on {net} is {declared * 1e3:g} mA but its parts' card "
                    f"supply currents add to {total * 1e3:g} mA ({listing}).",
                    f"Raise the declared current on {net} to the worst case.",
                    refs=[r for r, _ in known], nets=[net],
                ))
    return findings


def check_netlist_rules(
    parts: Iterable[NetlistPart],
    net_voltages: Mapping[str, float] | None = None,
    net_currents: Mapping[str, float] | None = None,
    ambient_max_c: float | None = None,
    *,
    coverage: dict[str, dict[str, object]] | None = None,
) -> tuple[ReviewFinding, ...]:
    """Run every netlist rule; findings are ordered by rule, then where."""
    netlist = _Netlist(parts, net_voltages, net_currents, ambient_max_c)
    findings = [
        *check_usb_c_sink(netlist),
        *check_i2c_pullups(netlist),
        *check_open_drain_pullups(netlist),
        *check_crystal_load_network(netlist),
        *check_bus_pin_roles(netlist),
        *check_capacitor_voltage(netlist),
        *check_capacitor_dielectric(netlist),
        *check_supply_decoupling(netlist),
        *check_fet_gate_defined(netlist),
        *check_dc_floating_inputs(netlist),
        *check_ground_nets(netlist),
        *check_rail_domains(netlist),
        *check_card_operating_limits(netlist),
        *check_regulator_heat(netlist),
        *check_buck_magnetics(netlist),
        *check_rail_budget(netlist),
    ]
    if coverage is not None:
        for number in range(8, 24):
            rule = f"7.{number}"
            severities = {f.severity for f in findings if f.rule == rule}
            missing = sorted(netlist.missing[rule])
            subjects = sorted(netlist.subjects[rule])
            coverage[rule] = {
                "subjects": subjects,
                "missing": missing,
                "status": (
                    "failed" if "blocker" in severities else
                    "insufficient_information" if missing else
                    "warning" if severities else
                    "passed" if subjects else "not_applicable"
                ),
            }
    return tuple(sorted(findings, key=lambda f: (f.rule, f.where, f.evidence)))


@dataclass(frozen=True)
class PartIntent:
    """One part as a design states it, before symbol pin facts are attached."""

    reference: str
    symbol: str
    value: str
    populated: bool
    pins: Mapping[str, str | None]
    role: str = ""
    mpn: str = ""
    limits: Mapping[str, float] | None = None
    limits_source: str = ""


def parts_from_pin_facts(
    parts: Iterable[PartIntent],
    pin_facts: Mapping[tuple[str, str], tuple[str, str]],
) -> tuple[NetlistPart, ...]:
    """Attach symbol pin facts to stated parts.

    ``pin_facts`` maps (symbol, pin number) to (pin name, KiCad electrical type).
    """
    return tuple(
        NetlistPart(
            reference=p.reference,
            symbol=p.symbol,
            value=p.value,
            populated=p.populated,
            pins=tuple(
                NetlistPin(number, *pin_facts[p.symbol, number], net)
                for number, net in sorted(p.pins.items())
            ),
            role=p.role,
            mpn=p.mpn,
            limits=tuple(sorted((p.limits or {}).items())),
            limits_source=p.limits_source,
        )
        for p in parts
    )
