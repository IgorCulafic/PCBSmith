"""Rules 7.33-7.37: parts that are each right and still do not work together.

They come from the engineering discussion of 2026-12-21
(``docs/reference/tacit-knowledge/panel-discussion-2026-12-21.md``): three independent
reviewers named the faults, then tried to break the proposed triggers. A rule here fires
only where its known exceptions can be recognised from the netlist or a component card.
"""

from __future__ import annotations

import re
from collections import defaultdict

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.dc_network import PUSH_PULL
from pcbsmith.netlist_rules import (
    NetlistPart,
    _buck_stages,
    _finding,
    _i2c_line,
    _Member,
    _Netlist,
    _roles,
    _series_link,
    capacitor_facts,
)
from pcbsmith.schematic_autolayout import component_quantity

PRACTICE_RULES = tuple(f"7.{n}" for n in range(33, 38))

_TTL_LEVELS = re.compile(r"74A?HCT|74ACT", re.IGNORECASE)  # the value names the fitted part
# Input families whose HIGH threshold is 0.7 x their own supply. HCT, AHCT and ACT have a
# fixed 2.0 V threshold; LVC changes its threshold with the supply. None of those is here.
_RATIOMETRIC = re.compile(
    r"\b(?:SN|CD|MC|MM|TC)?(?:74(?:V?HC|AHC|AC)(?!T)\w*|4[05]\d\d(?:U?B\w*)?)\b"
    r"|\b(?:WS281[1235]|SK6812)", re.IGNORECASE)
INPUT_HIGH_FRACTION = 0.7
_ADDRESS_PIN = re.compile(r"^(A\d|ADD?R?\d?|ADDR_?SEL|AD\d|SA\d|SDO|ASEL|CAD\d|ADDRESS)$",
                          re.IGNORECASE)
_SELECT_PIN = re.compile(r"^~?\{?(N?CSB?|CS_?N|SS)\}?$", re.IGNORECASE)
_SHUTDOWN_PIN = re.compile(r"XSHUT|SHDN|SHUTDOWN|\bEN\b|ENABLE", re.IGNORECASE)
# ST time-of-flight sensors: always the same address at power-up, and firmware moves it.
_MOVES_ADDRESS = re.compile(r"VL53|VL6180", re.IGNORECASE)
FOLLOWER_LOAD_F = 1e-9
AMPLIFIER_LOAD_F = 10e-9
HOT_PLUG_V = 9.0
BULK_RATIO = 3.0  # damping needs a lossy capacitor of 3-4 times the ceramic value
VBUS_ADVICE_F = 22e-6
_SUPPLY_ENTRY = re.compile(r"\b(power|supply|dc|battery|mains)[ _-]*(in|input|inlet|jack)\b",
                           re.IGNORECASE)


def _joined(netlist: _Netlist, net: str) -> set[str]:
    """The net and everything a fuse, bead or 0 Ohm link ties to it."""
    found, queue = {net}, [net]
    while queue:
        for m in netlist.members[queue.pop()]:
            other = m.part.other_net(m.pin) if _series_link(m.part) else None
            if other is not None and other not in found:
                found.add(other)
                queue.append(other)
    return found


def _on(netlist: _Netlist, nets: set[str]) -> list[_Member]:
    return [m for net in sorted(nets) for m in netlist.members[net]]


def check_logic_levels(netlist: _Netlist) -> list[ReviewFinding]:
    """7.33: an output reaches the HIGH level of a CMOS input on a higher supply."""
    findings = []
    for net, members in sorted(netlist.members.items()):
        if netlist.is_ground(net) or netlist.is_rail(net):
            continue
        pulls = [v for m in netlist.pulls_to(net, "rail")
                 if (v := netlist.voltage(m.part.other_net(m.pin))) is not None]
        for m in members:
            if m.pin.electrical_type != "input" or not (
                _RATIOMETRIC.search(m.part.value) or (
                    _RATIOMETRIC.search(m.part.name) and not _TTL_LEVELS.search(m.part.value))
            ):
                continue
            netlist.assess("7.33", net)
            supply = netlist.supply_voltage(m.part)
            if supply is None:
                netlist.assess("7.33", net, f"{m.part.reference} supply unknown")
                continue
            needed = m.part.limit("input_high_min_v") or supply * (
                m.part.limit("input_high_min_supply_ratio") or INPUT_HIGH_FRACTION)
            lifted = any(v >= needed for v in pulls)
            weak = [
                (v, d) for d in members
                if d.part is not m.part and d.part.family == "other"
                and d.pin.electrical_type in PUSH_PULL
                # Firmware may use an I/O pin as open drain; the pull-up then sets the level.
                and not (lifted and d.pin.electrical_type == "bidirectional")
                and (v := netlist.supply_voltage(d.part)) is not None and v < needed
            ]
            if not weak:
                continue
            volts, driver = min(weak, key=lambda item: item[0])
            findings.append(_finding(
                "7.33", "warning", f"{m.part.reference} {m.pin.name} on {net}",
                f"{driver.part.reference} runs from {volts:g} V and drives {m.part.reference} "
                f"{m.pin.name}, which at {supply:g} V needs {needed:.2f} V to be sure of a "
                "HIGH. It often works on the bench and fails when warm or with another batch.",
                f"Use the HCT/AHCT type of {m.part.reference}, supply it from "
                f"{volts:g} V, or add a level shifter.",
                refs=[driver.part.reference, m.part.reference], nets=[net],
                pins=[f"{x.part.reference}.{x.pin.number}" for x in (driver, m)],
            ))
    return findings


def _level(netlist: _Netlist, net: str | None) -> str:
    if net is None:
        return "open"
    return "ground" if netlist.is_ground(net) else "supply" if netlist.is_rail(net) else net


def _pin_nets(part: NetlistPart, pattern: re.Pattern[str]) -> dict[str, str | None]:
    return {p.number: p.net for p in part.pins
            if any(pattern.search(token.strip()) for token in p.name.split("/"))}


def check_i2c_addresses(netlist: _Netlist) -> list[ReviewFinding]:
    """7.34: two equal devices on one I2C bus have different address straps."""
    groups: dict[tuple[str, ...], list[NetlistPart]] = defaultdict(list)
    for part in netlist.parts:
        if part.family != "other" or part.library.startswith(("MCU_", "RF_Module")):
            continue
        data = {p.net for p in part.pins if p.net and "SDA" in _roles(p.name)
                and _i2c_line(p.net, netlist) == "SDA"}
        clock = {p.net for p in part.pins if p.net and "SCL" in _roles(p.name)}
        if len(data) == 1 and len(clock) == 1:
            key = (part.symbol, part.value.upper(), part.mpn.upper(), data.pop(), clock.pop())
            groups[key].append(part)
    findings = []
    for (symbol, _value, _mpn, sda, _scl), parts in sorted(groups.items()):
        if len(parts) < 2:
            continue
        netlist.assess("7.34", sda)
        seen: dict[tuple[tuple[str, str], ...], NetlistPart] = {}
        for part in parts:
            straps = _pin_nets(part, _ADDRESS_PIN)
            chosen = tuple(sorted((n, _level(netlist, net)) for n, net in {
                **straps, **_pin_nets(part, _SELECT_PIN)}.items()))
            if _MOVES_ADDRESS.search(f"{part.name} {part.value}"):
                chosen += tuple((n, str(net)) for n, net in
                                _pin_nets(part, _SHUTDOWN_PIN).items())
            twin = seen.setdefault(chosen, part)
            if twin is part:
                continue
            refs = [twin.reference, part.reference]
            findings.append(_finding(
                "7.34", "warning", sda,
                f"{refs[0]} and {refs[1]} are both {symbol.split(':')[-1]} on the same I2C bus "
                + ("with the same address straps" if straps else "and have no address pin")
                + ". Both answer to one address, so neither can be read reliably.",
                ("Strap one address pin differently" if straps else "Use an I2C multiplexer, a "
                 "second bus or a version with another factory address")
                + ". Accept this only when both are meant to receive the same writes.",
                refs=refs, nets=[sda],
            ))
    return findings


def check_amplifier_load(netlist: _Netlist) -> list[ReviewFinding]:
    """7.35: no large capacitor sits directly on an op-amp output."""
    findings = []
    for part in netlist.parts:
        if part.library != "Amplifier_Operational":
            continue
        for pin in part.pins:
            if pin.electrical_type != "output" or pin.net is None:
                continue
            nets = _joined(netlist, pin.net)
            netlist.assess("7.35", part.reference)
            caps = [
                (value, m.part.reference) for m in _on(netlist, nets)
                if m.part.family == "capacitor"
                and netlist.voltage(m.part.other_net(m.pin)) is not None
                and (value := component_quantity(m.part.value)) is not None
            ]
            total = sum(value for value, _ in caps)
            follower = any(p.name in {"-", "IN-", "-IN"} and p.net in nets for p in part.pins)
            allowed = part.limit("cload_max_f") or (
                FOLLOWER_LOAD_F if follower else AMPLIFIER_LOAD_F)
            if total < allowed:
                continue
            names = ", ".join(sorted(ref for _, ref in caps))
            findings.append(_finding(
                "7.35", "warning" if follower else "style", part.reference,
                f"{names} put {total * 1e9:.3g} nF straight on {part.reference}'s output"
                + (", which is wired as a follower, the least stable case" if follower else "")
                + ". Many op-amps ring or oscillate into much less.",
                f"Put 10-100 Ohm between the output and {names} and check the datasheet's "
                "capacitive-load figure, or record it on the card as cload_max_f.",
                refs=[part.reference, *(ref for _, ref in caps)], nets=[pin.net],
            ))
    return findings


def check_hot_plug(netlist: _Netlist) -> list[ReviewFinding]:
    """7.36: advice where a cable and ceramic input capacitors can ring above a rating."""
    findings = []
    for part in netlist.parts:
        limit = part.limit("vin_abs_max_v", "vin_max_v")
        if limit is None:
            continue
        for pin in part.pins:
            volts = netlist.voltage(pin.net)
            if pin.electrical_type != "power_in" or pin.net is None or volts is None or (
                volts < HOT_PLUG_V
            ):
                continue
            here = _on(netlist, _joined(netlist, pin.net))
            if not any(m.part.family == "connector" for m in here):
                continue
            netlist.assess("7.36", part.reference)
            caps = [m.part for m in here if m.part.family == "capacitor"]
            wet = [c for c in caps
                   if capacitor_facts(c).technology in {"electrolytic", "tantalum"}]
            sizes = {c.reference: component_quantity(c.value) for c in caps}
            bulk = sum(sizes[c.reference] or 1.0 for c in wet)  # unreadable: assume enough
            ceramic = sum(sizes[c.reference] or 0.0 for c in caps if c not in wet)
            damped = bulk > BULK_RATIO * ceramic or any(
                m.part.family == "resistor" and (component_quantity(m.part.value) or 99) <= 10
                for m in here)
            clamped = any(m.part.family in {"protection", "other"} and re.search(
                r"tvs|zener|suppress", f"{m.part.name} {m.part.description}", re.IGNORECASE)
                for m in here)
            if not ceramic or damped or clamped or limit >= 2 * volts:
                continue
            findings.append(_finding(
                "7.36", "style", part.reference,
                f"{pin.net} ({volts:g} V) comes from a connector and has mostly ceramic "
                f"capacitors ({', '.join(sorted(c.reference for c in caps))}). Plugging in a "
                f"live cable can ring to twice {volts:g} V or more; {part.reference} is limited "
                f"to {limit:g} V. How far depends on the cable, which is not known here.",
                "Add an electrolytic capacitor of about four times the ceramic value, or a "
                "clamp whose clamping voltage is below the limit.",
                refs=[part.reference, *(c.reference for c in caps)], nets=[pin.net],
            ))
    return findings


def check_usb_supply(netlist: _Netlist) -> list[ReviewFinding]:
    """7.37: nothing on the board feeds current back into the USB host."""
    findings = []
    bucks = {net: part for part, _switch, _coil, net in _buck_stages(netlist)}
    for usb in netlist.parts:
        # A type A receptacle is the host side: there the board is meant to supply VBUS.
        if usb.library != "Connector" or not usb.name.startswith("USB_") or (
            usb.name.startswith("USB_A")
        ):
            continue
        vbus = {p.net for p in usb.pins if p.name.upper() == "VBUS" and p.net}
        cc = {p.net for p in usb.pins if p.name.upper() in {"CC1", "CC2", "CC"} and p.net}
        if not vbus:
            continue
        netlist.assess("7.37", usb.reference)
        if cc and not any(netlist.pulls_to(net, "ground") for net in cc):
            netlist.assess("7.37", usb.reference, "not shown to be a sink by its CC resistors")
            continue
        nets = set().union(*(_joined(netlist, net) for net in vbus))
        here = _on(netlist, nets)
        feeds = {m.part.reference: f"{m.part.reference}'s output" for m in here
                 if m.pin.electrical_type == "power_out"
                 and m.part.library.startswith("Regulator_")}
        feeds |= {p.reference: f"{p.reference}'s output" for n, p in bucks.items() if n in nets}
        feeds |= {
            m.part.reference: f"supply connector {m.part.reference}" for m in here
            if m.part.family == "connector" and m.part is not usb and (
                m.part.name.startswith("Barrel_Jack") or _SUPPLY_ENTRY.search(m.part.role))
        }
        if feeds:
            findings.append(_finding(
                "7.37", "blocker", usb.reference,
                f"{' and '.join(feeds[r] for r in sorted(feeds))} is on the same supply as "
                f"{usb.reference}'s VBUS with nothing that blocks reverse current. With both "
                "connected it pushes current into the computer's USB port.",
                "Separate them with a power multiplexer, an ideal-diode switch or a Schottky "
                "diode from VBUS to the shared supply.",
                refs=[usb.reference, *feeds], nets=sorted(vbus),
            ))
        load = sum(component_quantity(m.part.value) or 0.0 for m in here
                   if m.part.family == "capacitor")
        if load > VBUS_ADVICE_F * 1.001:
            findings.append(_finding(
                "7.37", "style", usb.reference,
                f"{load * 1e6:.3g} uF sits directly on VBUS. USB 2.0 allows a device 10 uF at "
                "plug-in; many hosts accept more, some switch the port off.",
                "Move the bulk capacitance behind a soft-start switch or a regulator.",
                refs=[usb.reference], nets=sorted(vbus),
            ))
    return findings


def check_practice_rules(netlist: _Netlist) -> list[ReviewFinding]:
    return [
        *check_logic_levels(netlist),
        *check_i2c_addresses(netlist),
        *check_amplifier_load(netlist),
        *check_hot_plug(netlist),
        *check_usb_supply(netlist),
    ]
