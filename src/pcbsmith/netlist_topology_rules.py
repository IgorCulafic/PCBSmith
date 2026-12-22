"""Rules 7.24-7.32: a part wired in a way that cannot work, or that destroys something.

The fault-injection study of 2026-12-21 (``tools/fault_injection.py``) broke good circuits
in 166 realistic ways and found most of these silent: a supply pin on ground, an open
enable, two outputs shorted together, an LED without a resistor, a coil without its diode.
All use what a specification already holds: symbol pin names and types, values, net names
and declared voltages. Nothing here needs a component card, except a feedback reference.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.dc_network import (
    LINE_DRIVERS,
    PUSH_PULL,
    Branch,
    dc_branches,
    is_diode,
    worst_currents,
)
from pcbsmith.netlist_rules import (
    _SUPPLY_NAME,
    CAPACITOR_PIN,
    GROUND_PIN,
    NEGATIVE_PIN,
    SELF_BIASED_PIN,
    NetlistPart,
    NetlistPin,
    _buck_stages,
    _finding,
    _Member,
    _Netlist,
    _ohms,
    _series_link,
    is_fet,
    select_nets,
)
from pcbsmith.schematic_autolayout import component_quantity

TOPOLOGY_RULES = tuple(f"7.{n}" for n in range(24, 33))

_CONNECTOR_SUPPLY = re.compile(r"^(VBUS|VCC|VDD|\+\d+V\w*|\+\d+\.\d+V)$", re.IGNORECASE)
# Indicator LEDs are specified at 20 mA and rated near 30 mA; without a card, more is wrong.
LED_MAX_A = 0.030
LED_NO_LIMIT_A = 0.15
LED_RESISTOR_MAX_OHM = 100e3
OUTPUT_PIN_MAX_A = 0.040
# Usual thick-film ratings at 70 C, by imperial size, and by body for axial parts.
_PACKAGE_W = (
    (r"_0201_", 0.05), (r"_0402_", 0.063), (r"_0603_", 0.1), (r"_0805_", 0.125),
    (r"_1206_", 0.25), (r"_1210_", 0.5), (r"_2010_", 0.75), (r"_2512_", 1.0),
    (r"DIN0204", 0.25), (r"DIN0207", 0.25), (r"DIN0309", 0.5), (r"DIN0411", 1.0),
)
_CLAMP = re.compile(r"zener|tvs|suppress", re.IGNORECASE)
_INDUCTIVE = re.compile(r"\b(relay|solenoid|motor|valve|pump)s?\b", re.IGNORECASE)
_STANDOFF = re.compile(r"(\d+(?:\.\d+)?)\s?Vr\b")  # KiCad: "400W unidirectional ..., 5.0Vr"
_CURRENT_SINK = re.compile(r"constant.?current|current (sink|source|driver)", re.IGNORECASE)
_BIASED = re.compile(r"digital|bias|darlington|resistor", re.IGNORECASE)
_TX = re.compile(r"^(US?ART\d*_|U\d+_?)?TXD?\d*$", re.IGNORECASE)
_RX = re.compile(r"^(US?ART\d*_|U\d+_?)?RXD?\d*$", re.IGNORECASE)
_PACKAGE_SUFFIX = re.compile(r"_(TO|SOT|SOIC|SO|TSSOP|MSOP|DIP|DFN|QFN|DDPAK|DPAK)\W?\S*$")
_NAME_VOLTS = re.compile(r"-(\d{1,2}(?:\.\d+)?)V?$")
_CONTROL_PIN = re.compile(
    r"~|RST|RESET|MR|CLR|EN\b|ENABLE|OE|SHDN|SHUTDOWN|SLEEP|STBY|STANDBY|INH|BLANK|BOOT|ON/",
    re.IGNORECASE)


def _named_volts(part: NetlistPart) -> tuple[float, ...]:
    """The output a fixed regulator's name states: -3.3 is 3.3 V, -33 may be 33 V or 3.3 V."""
    match = _NAME_VOLTS.search(_PACKAGE_SUFFIX.sub("", part.value)) or _NAME_VOLTS.search(
        _PACKAGE_SUFFIX.sub("", part.name))  # the value names the fitted part
    if match is None:
        return ()
    volts = float(match[1])
    return (volts,) if "." in match[1] else (volts, volts / 10)


def _pin_ids(*members: _Member) -> list[str]:
    return [f"{m.part.reference}.{m.pin.number}" for m in members]


def _by_name(part: NetlistPart) -> dict[str, NetlistPin]:
    return {p.name.upper(): p for p in part.pins}


_EXPOSED_PAD = re.compile(r"^(EXP|E?-?PAD\d*|EXPOSED\W?PAD|THERMAL\W?PAD|TAB)$", re.IGNORECASE)


def check_power_pins(netlist: _Netlist) -> list[ReviewFinding]:
    """7.24: every ground pin is on a ground, every supply pin on a supply, none is open."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        array = part.family == "protection" and len(part.pins) > 2
        plug = part.family == "connector" and "USB" not in part.name.upper()
        if part.family not in {"other", "connector"} and not array:
            continue
        ref = part.reference
        outside = part.family != "other"  # its pins are named, not typed as supplies
        grounds = [p for p in part.pins if GROUND_PIN.match(p.name)
                   and p.electrical_type in {"power_in", "passive", "power_out"}]
        supplies = [
            p for p in part.pins if p not in grounds and not NEGATIVE_PIN.match(p.name)
            and p.name not in {"", "~", "ID"}  # unnamed may be either; USB ID may stay open
            and not _EXPOSED_PAD.match(p.name)
            and (_CONNECTOR_SUPPLY.match(p.name) if outside else p.electrical_type == "power_in")
        ]
        negatives = [p for p in part.pins if NEGATIVE_PIN.match(p.name)
                     and p.electrical_type == "power_in" and not outside]
        if grounds or supplies or negatives:
            netlist.assess("7.24", ref)
        reversed_ground = any(_live(netlist, p.net) for p in grounds)
        fed = [p for p in supplies if p.net and not netlist.is_ground(p.net)]
        # A module with its own USB socket or battery gives a supply instead of taking one.
        gives = any(p.electrical_type == "power_out" and p.net and p not in grounds
                    for p in part.pins)
        for pin in (*grounds, *supplies, *negatives):
            kind = "ground" if pin in grounds else "supply"
            if pin.net is None:
                if outside or (kind == "ground" and pin.name.upper() == "EP"):
                    continue
                twins = [p.name for p in (grounds if pin in grounds else (*supplies, *negatives))
                         if p.net is not None]
                if pin.no_connect and twins and pin.name not in twins:
                    continue  # another pin feeds the part and the designer marked this one
                if pin.no_connect and gives and not fed and kind == "supply":
                    continue
                findings.append(_finding(
                    "7.24", "warning" if twins else "blocker", f"{ref} {pin.name}",
                    f"{ref} pin {pin.number} ({pin.name}) is a {kind} pin but is connected to "
                    "nothing" + (
                        ". The part has no working supply." if not twins else
                        ", while its twin pin is connected. Every such pin carries current and "
                        "must be wired." if pin.name in twins else
                        f". {twins[0]} is wired, but each supply pin usually needs its own."),
                    f"Connect pin {pin.number} to its {kind}.",
                    refs=[ref], pins=[f"{ref}.{pin.number}"],
                ))
                continue
            wrong = (_live(netlist, pin.net) if kind == "ground"
                     else netlist.is_ground(pin.net) and pin not in negatives)
            if wrong:
                # Some parts want an unused supply input grounded (a clock chip run from VBAT).
                spare = kind == "supply" and not reversed_ground and bool(fed) and not any(
                    p.name == pin.name for p in fed)
                findings.append(_finding(
                    "7.24", "warning" if spare or plug else "blocker", f"{ref} {pin.name}",
                    f"{ref} pin {pin.number} ({pin.name}) is a {kind} pin but is on {pin.net}. "
                    + ("Either the symbol's pin name or the wiring is wrong: compare both with "
                       "the plug that goes in." if plug else
                       f"{ref} is fed through {fed[0].name}; ground {pin.name} only if the "
                       "datasheet says so." if spare else
                       "A part with supply and ground exchanged is destroyed at power-up."),
                    f"Move pin {pin.number} to the {kind} net.",
                    refs=[ref], nets=[pin.net], pins=[f"{ref}.{pin.number}"],
                ))
            elif (kind == "ground" and netlist.voltage(pin.net) is None and not outside
                  and not re.search(r"GND|VSS|BAT\w*[-_]?(N|-)$|^B-$", pin.net, re.IGNORECASE)):
                findings.append(_finding(
                    "7.24", "warning", f"{ref} {pin.name}",
                    f"{ref}'s ground pin {pin.number} ({pin.name}) is on {pin.net}, which is not "
                    "a ground net.",
                    f"Tie the pin to ground, or record why {ref} floats above it.",
                    refs=[ref], nets=[pin.net], pins=[f"{ref}.{pin.number}"],
                ))
    return findings


def _live(netlist: _Netlist, net: str | None) -> bool:
    """A net that is a positive supply by voltage or by name."""
    return net is not None and not netlist.is_ground(net) and (
        (netlist.voltage(net) or 0.0) > 0 or bool(_SUPPLY_NAME.match(net)))


def _through(netlist: _Netlist, net: str, *, resistors: bool = False) -> set[str]:
    """The nets joined to one through fuses, beads and links, optionally one resistor deep."""
    found, queue = {net}, [net]
    while queue:
        for m in netlist.members.get(queue.pop(), ()):
            if _series_link(m.part) and (far := m.part.other_net(m.pin)) and far not in found:
                found.add(far)
                queue.append(far)
    if resistors:
        for one in tuple(found):
            found |= {far for m in netlist.two_terminal(one, "resistor")
                      if (far := m.part.other_net(m.pin))}
    return found


def _has_level(netlist: _Netlist, net: str) -> bool:
    """False when resistors from a net lead only to capacitors; True if anything else is there."""
    seen, queue, crossed = {net}, [net], False
    while queue:
        here = queue.pop()
        if netlist.voltage(here) is not None or netlist.is_rail(here):
            return True
        for m in netlist.members[here]:
            if m.part.family in {"resistor", "inductor"}:
                crossed = True
                if (far := m.part.other_net(m.pin)) and far not in seen:
                    seen.add(far)
                    queue.append(far)
            elif m.part.family not in {"capacitor", "testpoint"} and (
                m.pin.electrical_type != "input"
            ):
                return True
    return not crossed


def check_open_inputs(netlist: _Netlist) -> list[ReviewFinding]:
    """7.25: every logic, enable and feedback input has something that sets its level."""
    findings: list[ReviewFinding] = []
    remarks: dict[tuple[str, str], list[tuple[NetlistPin, str]]] = defaultdict(list)
    for part in netlist.parts:
        if part.family != "other" or part.library in {"Transistor_FET", "Transistor_BJT"}:
            continue
        for pin in part.pins:
            if (pin.electrical_type != "input" and _direction(netlist, part, pin) != "input") or (
                pin.number in part.optional_pins
            ):
                continue
            if pin.no_connect and _CONTROL_PIN.search(pin.name) is None:
                continue  # an unused input the designer marked as such
            ref, where = part.reference, f"{part.reference} {pin.name or pin.number}"
            netlist.assess("7.25", where)
            if pin.net is None:
                findings.append(_finding(
                    "7.25", "warning", where,
                    f"{ref} pin {pin.number} ({pin.name}) is an input connected to nothing. An "
                    "open enable, reset or strap leaves the part's state to chance, and an open "
                    "CMOS input can oscillate and draw current.",
                    f"Tie {pin.name or pin.number} to the level the datasheet asks for, or cite "
                    "its internal pull.",
                    refs=[ref], pins=[f"{ref}.{pin.number}"],
                ))
                continue
            if netlist.voltage(pin.net) is not None or netlist.is_rail(pin.net):
                continue
            members = netlist.members[pin.net]
            if any(m.part.family == "capacitor" for m in members) and not any(
                m.part.family not in {"capacitor", "testpoint"} and m.pin.electrical_type != "input"
                for m in members
            ):
                continue  # rule 7.17 reports an input reached only through capacitors
            if CAPACITOR_PIN.match(pin.name) and all(
                m.part.family in {"capacitor", "testpoint"} or m.part is part for m in members
            ):
                continue
            if not _has_level(netlist, pin.net):
                if SELF_BIASED_PIN.search(pin.name):
                    netlist.assess("7.25", where, "assumed to bias itself")
                    continue
                findings.append(_finding(
                    "7.25", "warning", where,
                    f"{ref}'s input {pin.name} ({pin.net}) leads only to capacitors, so nothing "
                    "sets its level (an amplifier without its feedback resistor drifts to a "
                    "rail).", "Add the missing feedback, bias or pull resistor.",
                    refs=[ref], nets=[pin.net], pins=[f"{ref}.{pin.number}"],
                ))
                continue
            level = [m for m in members if m.part.family not in {"capacitor", "testpoint"}
                     and m.pin.electrical_type != "input"
                     and _direction(netlist, m.part, m.pin) != "input"]
            # A slot symbol that types a contact as an output says the host always drives it.
            outside = [m for m in level if m.part.library in {"Switch", "Jumper"} or (
                m.part.family == "connector" and m.pin.electrical_type != "output")]
            if level and len(outside) < len(level):
                continue
            if any(_PROGRAMMABLE_PIN.match(m.pin.name) for m in members if m.part is not part) or (
                _PROGRAMMABLE_PIN.match(pin.name)
            ):
                netlist.assess("7.25", where, "pin direction is set by configuration")
                continue
            only = ", ".join(sorted({m.part.reference for m in outside}))
            # A data or clock line from another board is normal; an undefined control pin is not.
            advisory = bool(only) and not any(
                _CONTROL_PIN.search(name) for name in (
                    (pin.name,) if pin.electrical_type == "input" else (pin.name, pin.net)))
            if advisory:
                remarks[ref, only].append((pin, str(pin.net)))
                continue
            findings.append(_finding(
                "7.25", "warning", where,
                f"{ref}'s input {pin.name} ({pin.net}) "
                + (f"gets a level only from {only}. With the cable out or the switch open it "
                   "floats." if only else "is driven by nothing on its net."),
                f"Add a pull resistor from {pin.net} to the safe level.",
                refs=[ref, *(m.part.reference for m in outside)], nets=[pin.net],
                pins=[f"{ref}.{pin.number}"],
            ))
    for (ref, only), pins in remarks.items():  # one remark per cable, however many lines it has
        names = ", ".join(f"{pin.name} ({net})" for pin, net in pins)
        findings.append(_finding(
            "7.25", "style", f"{ref} from {only}",
            f"{ref}'s input{'s' if len(pins) > 1 else ''} {names} get a level only from {only}. "
            "With the cable out or the switch open they float.",
            "Add pull resistors to the safe levels if the board must stay quiet without it.",
            refs=[ref, *only.split(", ")], nets=[net for _, net in pins],
            pins=[f"{ref}.{pin.number}" for pin, _ in pins],
        ))
    return findings


# FPGA and gate-array pins: the symbol's type says nothing about what the design loads.
_PROGRAMMABLE_PIN = re.compile(r"^(I/?O_?\w*|P[TBLR]\d+[A-D])$", re.IGNORECASE)
_DIRECTION_PIN = re.compile(r"^(DIR|A->B|A/~\{B\}|T/~\{R\})$", re.IGNORECASE)


def _direction(netlist: _Netlist, part: NetlistPart, pin: NetlistPin) -> str:
    """"input", "output" or "either" for a data pin of a one-direction-pin bus transceiver.

    '' when the part is not one. DIR high means A to B on every 245 type.
    """
    side = re.fullmatch(r"([AB])\d+", pin.name)
    control = [p for p in part.pins if _DIRECTION_PIN.match(p.name)]
    if side is None or len(control) != 1 or pin.electrical_type not in PUSH_PULL:
        return ""
    volts = netlist.voltage(control[0].net)
    if volts is None:
        return "either"
    return "input" if (side[1] == "A") == (volts > 0) else "output"


def _always_enabled(netlist: _Netlist, part: NetlistPart) -> bool:
    """True when an active-low output enable is tied to ground, so tri-state never applies."""
    return any(re.fullmatch(r"~\{(OE|G|EN|CE)\d*\}", p.name) and netlist.is_ground(p.net)
               for p in part.pins)


# An active-low pin as symbols write it: ~{OE1}, ~{1OE}, /OE, OE#, OE*, nOE, OE_N. An unmarked name
# proves nothing: 74xx symbols leave the bar out, and the EN of an XL1509 or STWD100 is active low.
_MARKED_LOW = re.compile(
    r"~\{(?P<a>\w+)\}|/(?P<b>\w+)|(?P<c>\w+)[#*]|n_?(?P<d>[A-Z]\w*)|(?P<e>\w+)_[Nn]")
_HELD_LOW = re.compile(r"N?(RST|RESET|MR|CLR|SRCLR|SHDN|SHUTDOWN|SLEEP|PD)")
_ENABLE = re.compile(r"OE|CE|EN|ENABLE|G|E")


def _active_low(pin: NetlistPin) -> str:
    """The function of a pin marked active low, without its channel number, or empty."""
    match = _MARKED_LOW.fullmatch(pin.name)
    name = next((g for g in match.groups() if g), "") if match else ""
    return re.sub(r"^\d+|\d+$|(?<=\d)[AB]$", "", name).upper()


def _fixed_level(netlist: _Netlist, net: str) -> tuple[float | None, str]:
    """The voltage a pin always sees, tied directly or through a resistor of its own."""
    if (volts := netlist.voltage(net)) is not None:
        return volts, f"tied to {net}"
    members = netlist.members[net]
    pulls = [m for m in members if m.part.family == "resistor"]
    if len(members) != 2 or len(pulls) != 1:
        return None, ""
    far = pulls[0].part.other_net(pulls[0].pin)
    return netlist.voltage(far), f"held at {far} by {pulls[0].part.reference} and nothing else"


def _switched_off_on_purpose(part: NetlistPart, pin: NetlistPin) -> bool:
    """An unused chip or half of one, or an ideal diode that compares its own output."""
    outputs = [p for p in part.pins if p.electrical_type in {"output", "tri_state"}]
    if any(p.net == pin.net and p.electrical_type in {"output", "power_out"} for p in part.pins):
        return True
    enables = [p for p in part.pins if _ENABLE.fullmatch(_active_low(p))]
    unused = [p for p in outputs if p.net is None]
    return bool(outputs) and bool(unused) and (len(unused) == len(outputs) or len(enables) > 1)


def _disabled_controls(netlist: _Netlist) -> list[ReviewFinding]:
    """An active-low reset on ground, or an active-low enable on a supply."""
    findings = []
    for part in netlist.parts:
        if part.family != "other":
            continue
        for pin in part.pins:
            name = _active_low(pin)
            if not name or pin.electrical_type != "input" or pin.net is None:
                continue
            volts, how = _fixed_level(netlist, pin.net)
            held = volts == 0 and _HELD_LOW.fullmatch(name)
            off = bool(volts) and _ENABLE.fullmatch(name) and not _switched_off_on_purpose(
                part, pin)
            if held or off:
                findings.append(_finding(
                    "7.26", "warning", f"{part.reference} {pin.name}",
                    f"{part.reference}'s active-low pin {pin.name} is {how}, which "
                    f"{'holds the part in that state' if held else 'switches it off'} for ever.",
                    f"Tie {pin.name} to its other level, or drive it.",
                    refs=[part.reference], nets=[pin.net],
                    pins=[f"{part.reference}.{pin.number}"],
                ))
    return findings


# Outputs that are open drain on nearly every part, whatever the symbol says.
_WIRED_AND_PIN = re.compile(
    r"^\W*N?(P(OWER_?|WR_?)?G(OO)?D?|PWR_?OK|FAULT|FLT|OV?C[BP]?|OVCB?|ALE?RT|INT|IRQ|LBO|RE?SE?T)"
    r"(_?[NB]|[AB])?\d*\W*$", re.IGNORECASE)
_SERIAL_OUT = re.compile(r"^(SDO|MISO|SO|DO|DOUT|SOMI|SDOUT)(\W.*)?$", re.IGNORECASE)
_POWER_OUT_NAME = re.compile(r"^V?_?(OUT|O)_?[A-D1-4]?$", re.IGNORECASE)


def _takes_turns(netlist: _Netlist, drivers: Sequence[_Member]) -> bool:
    """Serial data outputs of parts with a chip select each: only the selected one drives."""
    selects = [select_nets(netlist, m.part) for m in drivers]
    return all(_SERIAL_OUT.match(m.pin.name) for m in drivers) and all(selects) and len(
        set(selects)) == len({m.part.reference for m in drivers})


def _is_the_source(netlist: _Netlist, net: str, drivers: Sequence[_Member]) -> bool:
    """A power switch feeding a rail that nothing else on the board feeds."""
    return len({m.part.reference for m in drivers}) == 1 and all(
        _POWER_OUT_NAME.match(m.pin.name)
        and not m.part.library.startswith(("Amplifier", "Comparator", "74xx", "Timer"))
        and (any(p.net != net and netlist.voltage(p.net) == netlist.voltage(net)
                 for p in m.part.pins)
             or sum(p.name == m.pin.name for p in m.part.pins) > 1)  # a regulator's pin and tab
        for m in drivers
    ) and not any(m.pin.electrical_type == "power_out" for m in netlist.members[net])


def _enable_nets(part: NetlistPart) -> frozenset[str | None]:
    return frozenset(p.net for p in part.pins
                     if re.match(r"(~\{)?(OE|G|EN|CE|CS)\d*\}?$", p.name))


def check_driver_conflicts(netlist: _Netlist) -> list[ReviewFinding]:
    """7.26: no two sources fight over a net: outputs, supplies, or an output on a rail."""
    findings: list[ReviewFinding] = []
    for net, members in sorted(netlist.members.items()):
        volts = netlist.voltage(net)
        drivers = [m for m in members if m.part.family == "other"
                   and m.pin.electrical_type in {"output", "tri_state"}
                   and _direction(netlist, m.part, m.pin) in {"", "output"}
                   and not re.fullmatch(r"I/?[O0]_?\d+|P?RTN[A-Z\d]?", m.pin.name,
                                        re.IGNORECASE)]
        if volts is None:  # tri-state outputs may share a net when they are enabled in turn
            enables = [_enable_nets(m.part) for m in drivers]
            drivers = [m for m, own in zip(drivers, enables, strict=True)
                       if m.pin.electrical_type == "output" or _always_enabled(netlist, m.part)
                       or (own and enables.count(own) > 1)]
        sources = [m for m in members if m.pin.electrical_type == "power_out"
                   and m.part.library.startswith("Regulator")]
        if drivers or sources:
            netlist.assess("7.26", net)
        if len(drivers) > 1 and volts is None and _takes_turns(netlist, drivers):
            continue
        if drivers and volts and not sources and _is_the_source(netlist, net, drivers):
            continue
        wired_and = len(drivers) > 1 and volts is None and not sources and all(
            _WIRED_AND_PIN.match(m.pin.name) for m in drivers) and any(
            not netlist.is_ground(m.part.other_net(m.pin))
            for m in netlist.two_terminal(net, "resistor"))
        names = ", ".join(f"{m.part.reference} {m.pin.name}" for m in (*drivers, *sources))
        refs = [m.part.reference for m in (*drivers, *sources)]
        pins = _pin_ids(*drivers, *sources)
        if sources and volts == 0:
            text = f"regulator output(s) {names} are shorted to ground"
        elif drivers and volts is not None:
            text = f"output(s) {names} are tied straight to the {volts:g} V net"
        elif len({m.part.reference for m in sources}) > 1:
            text = (f"regulator outputs {names} are joined. The one set slightly higher carries "
                    "the whole load and feeds the other backwards")
        elif len({(m.part.reference, m.pin.name) for m in drivers}) > 1:
            text = f"outputs {names} are joined. When they disagree they short the supply"
        else:
            text = ""
        same = len(drivers) > 1 and not sources and volts is None and len(
            {m.part.reference for m in drivers}) == 1
        if text and wired_and:
            findings.append(_finding(
                "7.26", "style", net,
                f"{names} share {net} with a pull-up. That works only if every one of them is "
                "open drain; the symbols call them push-pull outputs.",
                "Check the datasheets, and correct the symbols' pin types.",
                refs=refs, nets=[net], pins=pins))
        elif text:
            findings.append(_finding(
                "7.26", "warning" if same else "blocker", net, f"On {net}, {text}.",
                "Give each source its own net, or use a part made for sharing (open drain, a "
                "diode or an ideal-diode controller).",
                refs=refs, nets=[net], pins=pins,
            ))
        for m in members:
            if m.pin.electrical_type != "open_collector" or volts is None:
                continue
            netlist.assess("7.26", net)
            level = "ground" if volts == 0 else f"the {volts:g} V net"
            findings.append(_finding(
                "7.26", "warning" if volts == 0 else "blocker", net,
                f"{m.part.reference}'s open-collector output {m.pin.name} is tied straight to "
                f"{level} {net}" + (", so its load is always on." if volts == 0 else
                                    ". It shorts that supply to ground when it turns on."),
                "Put the load or a pull-up resistor between the output and the supply.",
                refs=[m.part.reference], nets=[net], pins=_pin_ids(m),
            ))
    findings += _disabled_controls(netlist)
    for part in netlist.parts:
        ref = part.reference
        if _series_link(part):
            a, b = (p.net for p in part.pins)
            va, vb = netlist.voltage(a), netlist.voltage(b)
            if a and b and va is not None and vb is not None and abs(va - vb) > 0.05 * max(
                abs(va), abs(vb)
            ):
                findings.append(_finding(
                    "7.26", "blocker", ref,
                    f"{ref} ({part.value}) joins {a} ({va:g} V) to {b} ({vb:g} V) with almost no "
                    "resistance.",
                    f"Remove {ref} or correct the net it is on.", refs=[ref], nets=[a, b],
                ))
        if part.library != "Regulator_Linear":
            continue
        inputs = [p for p in part.pins if p.electrical_type == "power_in" and p.net
                  and not netlist.is_ground(p.net) and not GROUND_PIN.match(p.name)]
        outputs = [p for p in part.pins if p.electrical_type == "power_out" and p.net]
        for out in outputs:
            netlist.assess("7.26", ref)
            stated = _named_volts(part)
            v_out = netlist.voltage(out.net)
            v_in = max((v for p in inputs if (v := netlist.voltage(p.net)) is not None),
                       default=None)
            if any(p.net == out.net for p in inputs):
                text = f"{ref}'s input and output are both on {out.net}, so it regulates nothing"
            elif v_in is not None and v_out and 0 <= v_in <= v_out:
                text = (f"{ref} is a linear regulator, which can only lower a voltage, but its "
                        f"output {out.net} is {v_out:g} V and its input is {v_in:g} V. Input and "
                        "output look exchanged")
            elif stated and v_out and all(abs(v - v_out) > 0.05 * v_out for v in stated):
                text = (f"{ref} is a {stated[-1]:g} V regulator ({part.name}) but its output "
                        f"{out.net} is a {v_out:g} V net")
            else:
                continue
            findings.append(_finding(
                "7.26", "blocker", ref, f"{text}.", f"Correct {ref}'s input and output nets.",
                refs=[ref], nets=[str(out.net)], pins=[f"{ref}.{out.number}"],
            ))
    return findings


def _regulated(netlist: _Netlist, net: str) -> bool:
    return any(_CURRENT_SINK.search(m.part.description) or m.part.library == "Driver_LED"
               for m in netlist.members[net])


def _off_board(netlist: _Netlist, net: str) -> bool:
    """The line ends, through any resistor, at a plug, a switch or a jumper."""
    return netlist.voltage(net) is None and any(
        m.part.family == "connector" or m.part.library in {"Switch", "Jumper"}
        for near in netlist.near(net, LED_RESISTOR_MAX_OHM) for m in netlist.members[near])


def check_dc_currents(netlist: _Netlist) -> list[ReviewFinding]:
    """7.27: no LED, diode, resistor or output pin is asked for more current than it stands."""
    findings: list[ReviewFinding] = []
    unknown: dict[str, str] = {}
    branches = dc_branches(netlist, unknown)
    for ref, reason in unknown.items():
        netlist.assess("7.27", ref, reason)
    currents = worst_currents(netlist, branches) if branches else []
    for k, (branch, amps) in enumerate(zip(branches, currents, strict=True)):
        part, ref = branch.part, branch.part.reference
        nets = [str(branch.a.net), str(branch.b.net)]
        if part.family == "led":
            netlist.assess("7.27", ref)
            if any(_regulated(netlist, n) for n in nets):
                netlist.assess("7.27", ref, "current set by its driver IC")
                continue
            allowed = part.limit("if_max_a", "if_avg_a") or LED_MAX_A
            if amps > max(LED_NO_LIMIT_A, 2 * allowed):
                findings.append(_finding(
                    "7.27", "blocker", ref,
                    f"Nothing limits the current through LED {ref} ({' to '.join(nets)}): there "
                    "is no useful series resistance between its supply and ground. It, or the "
                    "pin that drives it, is destroyed.",
                    f"Put a resistor in series with {ref}: (supply - forward voltage) / current.",
                    refs=[ref], nets=nets,
                ))
            elif amps > allowed:
                findings.append(_finding(
                    "7.27", "warning", ref,
                    f"LED {ref} would carry about {amps * 1e3:.0f} mA; the limit is "
                    f"{allowed * 1e3:.0f} mA" + ("" if part.limit("if_max_a", "if_avg_a") else
                                                " for an ordinary indicator (assumed, no card)")
                    + ".", f"Raise {ref}'s series resistor.", refs=[ref], nets=nets,
                ))
            elif amps < 1e-6 and any(_off_board(netlist, n) for n in nets):
                netlist.assess("7.27", ref, "its circuit closes at a plug or a switch")
            elif amps < 1e-6 and not _lights_when_turned(netlist, branches, k):
                netlist.assess("7.27", ref, "no known supply or driver")
            elif amps < 1e-6:
                findings.append(_finding(
                    "7.27", "blocker", ref,
                    f"LED {ref} is the wrong way round ({nets[0]} on its anode, {nets[1]} on its "
                    "cathode): no output state lights it, and turned over it would light.",
                    f"Swap {ref}'s anode and cathode nets.", refs=[ref], nets=nets,
                ))
        elif branch.diode and is_diode(part):
            netlist.assess("7.27", ref)
            if netlist.voltage(branch.a.net) is None and not any(
                m.pin.electrical_type in {"output", "power_out"}
                for m in netlist.members[nets[0]]
            ):
                continue  # the diode pulls an input low; no source stands behind it
            if amps > max(1.0, 1.5 * (part.limit("if_avg_a") or 0.0)):
                findings.append(_finding(
                    "7.27", "blocker", ref,
                    f"Diode {ref} conducts straight from {nets[0]} to {nets[1]} with nothing to "
                    "limit the current: it shorts the supply.",
                    f"Turn {ref} round, or move it to the net it protects.",
                    refs=[ref], nets=nets,
                ))
        elif part.family == "resistor" and branch.ohm > 0.01:
            rating = part.limit("p_max_w") or next(
                (w for pattern, w in _PACKAGE_W if re.search(pattern, part.footprint)), None)
            watts = amps * amps * branch.ohm
            if rating is None:
                if watts > 0.05:
                    netlist.assess("7.27", ref, "package power rating unknown")
                continue
            netlist.assess("7.27", ref)
            if watts > rating:
                # Between a supply and one chip output the current depends on what that output
                # is: a transmitter or a current-sense pin never holds the full supply voltage.
                source = [m for n in nets if netlist.voltage(n) is None
                          for m in netlist.members[n] if m.part.family == "other"
                          and m.pin.electrical_type in PUSH_PULL]
                assumed = len(source) == 1 and any(netlist.voltage(n) is not None for n in nets)
                findings.append(_finding(
                    "7.27", "blocker" if watts > 2 * rating and not assumed else "warning", ref,
                    f"{ref} ({part.value}) would turn about {watts:.2g} W into heat; its package "
                    f"is usually rated {rating:g} W at 70 C." + (
                        f" That holds if {source[0].part.reference} {source[0].pin.name} stays at "
                        "its full level." if assumed else ""),
                    "Raise the resistance, share the power over several parts, or use a larger "
                    "package.", refs=[ref], nets=nets,
                ))
    findings += _pin_overloads(netlist, branches, currents)
    for part in netlist.parts:  # a clamp is outside the DC network: judge it by itself
        standoff = _STANDOFF.search(part.description)
        if standoff and part.family == "protection" and len(part.pins) == 2:
            volts = [v for p in part.pins if (v := netlist.voltage(p.net)) is not None]
            across = max(volts) - min(volts) if len(volts) == 2 else 0.0
            if across > float(standoff[1]):
                findings.append(_finding(
                    "7.27", "blocker", part.reference,
                    f"Surge clamp {part.reference} ({part.name}) stands off {standoff[1]} V but "
                    f"sits across {across:g} V, so it conducts in normal use and burns.",
                    f"Choose a stand-off voltage above {across:g} V.", refs=[part.reference],
                    nets=[p.net for p in part.pins if p.net],
                ))
        names = _by_name(part)
        if is_diode(part) and _CLAMP.search(part.name + part.description):
            anode, cathode = names["A"].net, names["K"].net
            va, vk = netlist.voltage(anode), netlist.voltage(cathode)
            netlist.assess("7.27", part.reference)
            if anode and cathode and va is not None and vk is not None and va - vk > 0.5:
                findings.append(_finding(
                    "7.27", "blocker", part.reference,
                    f"Clamp diode {part.reference} has its anode on {anode} ({va:g} V) and "
                    f"its cathode on {cathode} ({vk:g} V): it shorts the supply.",
                    f"Turn {part.reference} round.", refs=[part.reference],
                    nets=[anode, cathode],
                ))
    return findings


def _lights_when_turned(netlist: _Netlist, branches: Sequence[Branch], k: int) -> bool:
    turned = list(branches)
    turned[k] = replace(turned[k], a=turned[k].b, b=turned[k].a)
    return worst_currents(netlist, turned)[k] > 1e-4


def _pin_overloads(
    netlist: _Netlist, branches: Sequence[Branch], currents: Sequence[float]
) -> list[ReviewFinding]:
    """Outputs asked for far more current than a logic pin gives, coils included."""
    findings = []
    for net, members in sorted(netlist.members.items()):
        pins = [m for m in members if m.part.family == "other"
                and m.pin.electrical_type in PUSH_PULL
                and m.part.library not in LINE_DRIVERS
                and not m.part.library.startswith(("Regulator", "Amplifier", "Timer", "Driver"))]
        if not pins or netlist.voltage(net) is not None:
            continue
        ohmic = [(b, amps) for b, amps in zip(branches, currents, strict=True)
                 if net in {b.a.net, b.b.net} and b.part.family == "resistor"]
        worst = max((amps for _, amps in ohmic), default=0.0)
        coils = [m.part.reference for m in members if _coil_far(netlist, m) is not None]
        if worst <= OUTPUT_PIN_MAX_A and not coils:
            continue
        who = f"{pins[0].part.reference} {pins[0].pin.name}"
        load = (f"drives {', '.join(coils)} directly" if coils
                else f"would carry about {worst * 1e3:.0f} mA")
        findings.append(_finding(
            "7.27", "warning", net,
            f"{who} {load}. An ordinary logic output gives 5 to 20 mA"
            + (", and the coil's turn-off voltage goes into the pin." if coils else "."),
            "Drive the load through a transistor, or raise the resistance.",
            refs=[pins[0].part.reference, *coils], nets=[net], pins=_pin_ids(pins[0]),
        ))
    return findings


def _coil_far(netlist: _Netlist, member: _Member) -> str | None:
    """The supply or ground at the far end of a relay coil or motor, or None if it is neither."""
    part = member.part
    if part.library not in {"Relay", "Motor"}:
        return None
    fixed = [p.net for p in part.pins if p is not member.pin and p.net != member.pin.net
             and (netlist.is_ground(p.net) or netlist.is_rail(p.net))]
    return fixed[0] if fixed else None


def check_inductive_clamps(netlist: _Netlist) -> list[ReviewFinding]:
    """7.28: a switched coil has a diode or clamp that takes its current at turn-off."""
    findings: list[ReviewFinding] = []
    for net, members in sorted(netlist.members.items()):
        switches = [m for m in members if (is_fet(m.part) and m.pin.name == "D")
                    or (m.part.library == "Transistor_BJT" and m.pin.name == "C")]
        coils = [m for m in members if _coil_far(netlist, m) is not None]
        wired = [m for m in members if m.part.family == "connector" and _INDUCTIVE.search(
            f"{m.part.role} {m.part.value}")]
        if not switches or not (coils or wired):
            continue
        load = ", ".join(m.part.reference for m in (*coils, *wired))
        netlist.assess("7.28", net)
        clamps = [m for m in members if m.part.library in {"Diode", "Device", "Power_Protection"}
                  and len(m.part.pins) == 2 and (is_diode(m.part)
                                                 or _CLAMP.search(m.part.description))
                  and m.part.family != "led"]
        snubbers = [m for m in members if m.part.family == "capacitor"]
        if clamps or "diode" in f"{members[0].part.value}".lower():
            continue  # a clamp the wrong way round is a short: rule 7.27 reports it
        findings.append(_finding(
            "7.28", "warning" if snubbers or not coils else "blocker", net,
            f"{switches[0].part.reference} switches {load} on {net} and no diode or clamp is "
            "there. A coil keeps its current flowing when the switch opens, so the voltage "
            "rises until the transistor breaks down.",
            f"Add a diode across {load}: cathode to the positive end of the coil, anode to the "
            "other end.",
            refs=[switches[0].part.reference, *(m.part.reference for m in (*coils, *wired))],
            nets=[net],
        ))
    for part in netlist.parts:  # arrays such as the ULN2003 hold their clamp diodes inside
        common = next((p for p in part.pins if p.name.upper() == "COM"), None)
        if part.library != "Transistor_Array" or common is None or common.net is not None:
            continue
        loads = sorted({m.part.reference for p in part.pins if p.net
                        and p.electrical_type == "open_collector"
                        for m in netlist.members[p.net]
                        if m.part.library in {"Relay", "Motor"} or (
                            m.part.family == "connector"
                            and _INDUCTIVE.search(f"{m.part.role} {m.part.value}"))})
        if loads:
            netlist.assess("7.28", part.reference)
            findings.append(_finding(
                "7.28", "blocker", part.reference,
                f"{part.reference} switches {', '.join(loads)} but its COM pin is open, so the "
                "clamp diodes inside it do nothing.",
                "Connect COM to the positive supply of the loads.",
                refs=[part.reference, *loads], pins=[f"{part.reference}.{common.number}"]))
    for controller, switch_net, _, _ in _buck_stages(netlist):
        ref = controller.reference
        netlist.assess("7.28", ref)
        diodes = [m for m in netlist.members[switch_net] if is_diode(m.part)]
        right = [m for m in diodes if m.pin.name == "K"
                 and netlist.is_ground(m.part.other_net(m.pin))]
        if right:
            continue
        wrong = [m for m in diodes if m.pin.name == "A"
                 and netlist.is_ground(m.part.other_net(m.pin))]
        if wrong:
            findings.append(_finding(
                "7.28", "blocker", wrong[0].part.reference,
                f"{wrong[0].part.reference} has its anode on {ref}'s switch net {switch_net} and "
                "its cathode on ground, so it shorts the switch each time it turns on.",
                "Turn the catch diode round: cathode on the switch net, anode on ground.",
                refs=[ref, wrong[0].part.reference], nets=[switch_net],
            ))
        elif controller.limit("vsat_v") is not None:
            findings.append(_finding(
                "7.28", "blocker", ref,
                f"{ref} is a buck converter with a single internal switch ({controller.name}) "
                f"and there is no catch diode from ground to {switch_net}. The inductor current "
                "has no path when the switch opens.",
                f"Add a Schottky diode: cathode on {switch_net}, anode on ground.",
                refs=[ref], nets=[switch_net],
            ))
        elif "synchronous" not in controller.description.lower():
            netlist.assess("7.28", ref, "no catch diode; synchronous rectifier not confirmed")
    return findings


def check_transistor_pins(netlist: _Netlist) -> list[ReviewFinding]:
    """7.29: transistors are the right way round and a bipolar base has a resistor."""
    findings: list[ReviewFinding] = []

    def add(severity: str, part: NetlistPart, text: str, action: str, *nets: str | None) -> None:
        findings.append(_finding(
            "7.29", "blocker" if severity == "blocker" else "warning", part.reference, text,
            action, refs=[part.reference], nets=[n for n in nets if n]))

    for part in netlist.parts:
        names, ref = _by_name(part), part.reference
        if is_fet(part) and {"G", "D", "S"} <= set(names):
            _judge_fet(netlist, part, names, add)
        elif part.library == "Transistor_BJT" and {"B", "C", "E"} <= set(names):
            base, collector, emitter = (names[n].net for n in "BCE")
            polarity = part.polarity
            netlist.assess("7.29", ref, "" if polarity else "NPN or PNP not stated by the symbol")
            if None in {base, collector, emitter}:
                open_ = ", ".join(n for n in "BCE" if names[n].net is None)
                add("blocker", part, f"{ref} has nothing on pin(s) {open_}.",
                    "Connect all three pins.")
                continue
            if not polarity or base is None:
                continue
            ve, vc, vb = netlist.voltage(emitter), netlist.voltage(collector), netlist.voltage(base)
            npn = polarity == "N"
            if (npn and ((ve and ve > 0 and vc is None) or (vc == 0 and ve != 0))) or (
                not npn and ((ve == 0 and vc != 0) or (vc and vc > 0 and ve is None))
            ):
                add("blocker", part,
                    f"{ref} is {'an NPN' if npn else 'a PNP'} transistor with its collector on "
                    f"{collector} and its emitter on {emitter}: the supply is on the wrong pin.",
                    "Exchange collector and emitter.", collector, emitter)
            elif vb is not None and (vb == ve or (npn and vb == 0)):
                add("warning", part, f"{ref}'s base sits on {base}, so it never turns on.",
                    "Drive the base through a resistor; check for exchanged pins.", base)
                continue
            if _BIASED.search(part.description) or ve is None:
                continue
            stiff = [m for m in netlist.members[base] if m.part is not part
                     and m.part.family == "other" and m.pin.electrical_type in PUSH_PULL]
            if (vb is not None and vb != ve) or stiff:
                source = base if vb is not None else ", ".join(
                    f"{m.part.reference} {m.pin.name}" for m in stiff)
                add("blocker", part,
                    f"{ref}'s base is driven straight from {source} with no resistor. The "
                    "base-emitter junction is a diode: it holds the pin near 0.7 V and takes all "
                    "the current it can give.",
                    "Add a base resistor (about 1 to 10 kOhm for a small load).", base)
    return findings


def _pulled(netlist: _Netlist, net: str) -> float | None:
    volts = [v for m in netlist.pulls_to(net, "rail")
             if (v := netlist.voltage(m.part.other_net(m.pin))) is not None]
    return max(volts) if volts else None


def _line_level(netlist: _Netlist, net: str) -> float | None:
    """The HIGH level of a signal line: its pull-up, else the supply of the output driving it."""
    pulled = _pulled(netlist, net)
    if pulled is not None:
        return pulled
    driven = [v for m in netlist.members[net]
              if m.part.family == "other" and not is_fet(m.part)
              and m.pin.electrical_type in PUSH_PULL
              and (v := netlist.supply_voltage(m.part)) is not None]
    return max(driven) if driven else None


def _judge_fet(netlist: _Netlist, part: NetlistPart, names: Mapping[str, NetlistPin],
               add: Callable[..., None]) -> None:
    ref, polarity = part.reference, part.polarity
    gate, drain, source = (names[n].net for n in "GDS")
    netlist.assess("7.29", ref, "" if polarity else "N or P channel not stated by the symbol")
    if drain is None or source is None:
        add("blocker", part, f"{ref} has nothing on its {'drain' if drain is None else 'source'}.",
            "Connect all three pins.")
        return
    if not polarity:
        return
    paired = any(is_fet(m.part) and m.part is not part and m.pin.name in {"S", "D"}
                 for n in (drain, source) for m in netlist.members[n]
                 if netlist.voltage(n) is None)
    vd, vs = netlist.voltage(drain), netlist.voltage(source)
    if polarity == "N":
        if vd == 0 and vs != 0:
            add("blocker", part, f"{ref} is an N-channel MOSFET with its drain on ground and its "
                f"source on {source}. Its body diode then connects ground to the load, and the "
                "gate cannot turn it on properly.", "Exchange drain and source.", drain, source)
        elif vs and vs > 0 and (vd is None or vd <= vs) and not paired:
            add("blocker", part, f"{ref} is an N-channel MOSFET with its source on the supply "
                f"{source}. Its body diode and a gate near ground keep it from switching the "
                "load.", "Use a P-channel part here, or put the load between supply and drain.",
                drain, source)
        elif vs is None and vd is None and (vg := netlist.voltage(gate)):
            # A level shifter: gate on the lower supply, source on that side.
            low, high = _line_level(netlist, source), _line_level(netlist, drain)
            if low is not None and high is not None and low != high and (
                low > high or vg > low * 1.05
            ):
                add("blocker", part, f"{ref} shifts between {source} (at {low:g} V when high, at "
                    f"its source) and {drain} (at {high:g} V, at its drain) with its gate "
                    f"at {vg:g} V. The source and the gate belong on the lower-voltage side; "
                    "otherwise the higher voltage reaches the lower side.",
                    "Put the source on the low-voltage line and the gate on the low supply.",
                    drain, source, gate)
        return
    if vs == 0 and vd != 0:
        add("blocker", part, f"{ref} is a P-channel MOSFET with its source on ground: the body "
            "diode conducts from the drain side all the time.",
            "Exchange drain and source.", drain, source)
        return
    if paired or gate is None:
        return
    held_low = netlist.is_ground(gate) or any(
        netlist.pulls_to(n, "ground") for n in _through(netlist, gate, resistors=True)
        if not netlist.is_ground(n) and not netlist.is_rail(n))
    driven = any(m.part.family == "other" and m.part is not part and not is_diode(m.part)
                 for n in _through(
        netlist, gate, resistors=True) if not netlist.is_ground(n) and not netlist.is_rail(n)
        for m in netlist.members[n])
    pulled_to = {m.part.other_net(m.pin) for m in netlist.pulls_to(gate, "rail")}
    if drain in pulled_to and source not in pulled_to:
        add("blocker", part, f"{ref} is a P-channel MOSFET whose gate pull-up goes to its drain "
            f"{drain}, not to its source {source}: drain and source are exchanged, and the body "
            "diode feeds the load all the time.", "Put the source on the supply.", drain, source)
        return
    if held_low and not driven:  # reverse-polarity protection
        def fed(net: str) -> bool:
            return any(m.part.family == "connector" or m.part.name.startswith("Battery")
                       for n in _through(netlist, net) for m in netlist.members[n])
        if fed(source) and not fed(drain):
            add("blocker", part, f"{ref} looks like reverse-polarity protection, but its source "
                f"faces the input {source}. Its body diode then passes a reversed supply to the "
                "circuit.", "Put the drain at the input and the source at the circuit.",
                drain, source)
    elif driven and vd and vd > 0 and (vs is None or vs < vd):
        add("blocker", part, f"{ref} is a P-channel high-side switch with its drain on the "
            f"supply {drain}. Its body diode feeds {source} whether it is on or off.",
            "Put the source on the supply and the drain on the load.", drain, source)


_FEEDBACK_PIN = re.compile(r"^(V?FB\d?|ADJ|VSENSE)(/.*)?$", re.IGNORECASE)


_FIXED_NUMBER = re.compile(r"-(\d{1,2}\.\d)(?!\d)")


def _fixed_with_divider(netlist: _Netlist, part: NetlistPart) -> list[ReviewFinding]:
    """An ordered number for a fixed voltage (XL1509-5.0E1) in a circuit with a divider."""
    fixed = _FIXED_NUMBER.search(f"{part.mpn} {part.value}")
    if part.family != "other" or fixed is None:
        return []
    for pin in part.pins:
        if not _FEEDBACK_PIN.match(pin.name) or pin.net is None:
            continue
        ends = [m.part.other_net(m.pin) for m in netlist.two_terminal(pin.net, "resistor")
                if (component_quantity(m.part.value) or 0.0) > 0]
        if any(netlist.is_ground(e) for e in ends) and any(not netlist.is_ground(e) for e in ends):
            netlist.assess("7.30", part.reference)
            return [_finding(
                "7.30", "blocker", part.reference,
                f"{part.reference} is ordered as {part.mpn or part.value}, a fixed {fixed[1]} V "
                f"part, but its feedback pin {pin.name} sits on a divider ({pin.net}). The fixed "
                "part already divides inside, so the output comes out too high.",
                "Order the adjustable version, or remove the divider.",
                refs=[part.reference], nets=[pin.net], pins=[f"{part.reference}.{pin.number}"],
            )]
    return []


def check_feedback_voltage(netlist: _Netlist) -> list[ReviewFinding]:
    """7.30: an adjustable regulator's divider gives the voltage its output rail states."""
    findings: list[ReviewFinding] = []
    outputs: dict[str, set[str]] = defaultdict(set)
    for controller, _, _, out in _buck_stages(netlist):
        outputs[controller.reference].add(out)
    for part in netlist.parts:
        ref = part.reference
        findings += _fixed_with_divider(netlist, part)
        if not part.library.startswith("Regulator"):
            continue
        outputs[ref] |= {p.net for p in part.pins if p.electrical_type == "power_out" and p.net}
        for pin in part.pins:
            if not _FEEDBACK_PIN.match(pin.name) or pin.net is None:
                continue
            legs: dict[str, list[float | None]] = {"top": [], "bottom": []}
            for m in netlist.two_terminal(pin.net, "resistor"):
                far = m.part.other_net(m.pin)
                side = ("bottom" if netlist.is_ground(far) else
                        "top" if far in outputs[ref] else "")
                if side:
                    legs[side].append(component_quantity(m.part.value))
            netlist.assess("7.30", ref)
            values = [v for side in legs.values() for v in side]
            if not values or any(not v for v in values):
                if pin.net not in outputs[ref]:
                    netlist.assess("7.30", ref, "feedback divider not recognised")
                continue
            if not legs["top"] or not legs["bottom"]:
                lost = "output" if not legs["top"] else "ground"
                if lost == "ground" and part.library == "Regulator_Switching":
                    continue  # a fixed version senses its output through one resistor
                findings.append(_finding(
                    "7.30", "warning", ref,
                    f"{ref}'s feedback net {pin.net} has no resistor to {lost}, so its output "
                    "voltage is not set.", "Complete the feedback divider.",
                    refs=[ref], nets=[pin.net]))
                continue
            top = 1 / sum(1 / v for v in legs["top"] if v)
            bottom = 1 / sum(1 / v for v in legs["bottom"] if v)
            out = sorted(outputs[ref])[0]
            wanted = netlist.voltage(out)
            from_output = part.limit("vref_out_adj_v") is not None
            vref = part.limit("vref_out_adj_v", "vref_v")
            if not wanted:
                netlist.assess("7.30", ref, f"{out} voltage not declared")
                continue
            if vref is None:
                # Real references lie between 0.4 V and 3 V, measured from ground (most
                # parts) or from the output (LM317 style).
                share = wanted / (top + bottom)
                low, high = sorted((share * bottom, share * top))
                netlist.assess("7.30", ref, "reference voltage unknown")
                if not any(0.4 <= v <= 3.0 for v in (low, high)):
                    findings.append(_finding(
                        "7.30", "warning", ref,
                        f"For {out} to be {wanted:g} V with {_ohms(top)} over {_ohms(bottom)}, "
                        f"{ref} would need a reference of {low:.2g} V or {high:.2g} V, which no "
                        "ordinary regulator has.", "Recompute the feedback divider.",
                        refs=[ref], nets=[out, pin.net]))
                continue
            actual = vref * (1 + top / bottom)
            if from_output:
                actual = vref * (1 + bottom / top)
                stray = (part.limit("iadj_max_a") or 0.0) * bottom
                if stray > 0.05 * wanted:
                    findings.append(_finding(
                        "7.30", "warning", ref,
                        f"{ref}'s adjust pin current of up to {part.limit('iadj_max_a'):g} A "
                        f"through {_ohms(bottom)} moves the output by up to {stray:.2g} V "
                        f"({part.limits_source}). The divider is too high in resistance, and it "
                        "no longer supplies the regulator's minimum load.",
                        f"Use about {_ohms(120.0)} between output and adjust pin and rescale "
                        "the other resistor.", refs=[ref], nets=[out, pin.net]))
            error = actual / wanted - 1
            if abs(error) > 0.05:
                findings.append(_finding(
                    "7.30", "blocker" if abs(error) > 0.1 else "warning", ref,
                    f"{ref}'s divider ({_ohms(top)} over {_ohms(bottom)}, reference {vref:g} V) "
                    f"sets {actual:.3g} V, but {out} is a {wanted:g} V rail.",
                    "Recompute the lower resistor." if from_output else
                    f"For {wanted:g} V the upper resistor is {_ohms(bottom * (wanted / vref - 1))} "
                    f"with this lower one.", refs=[ref], nets=[out, pin.net]))
    return findings


def check_serial_direction(netlist: _Netlist) -> list[ReviewFinding]:
    """7.31: a UART transmitter faces a receiver, not another transmitter."""
    findings: list[ReviewFinding] = []
    for net, members in sorted(netlist.members.items()):
        tx: dict[str, _Member] = {}
        receives = False
        for m in members:
            names = m.pin.name.split("/")
            is_tx, is_rx = (any(p.match(n.strip()) for n in names) for p in (_TX, _RX))
            if is_tx and not is_rx and m.pin.electrical_type != "input":
                tx[m.part.reference] = m
            receives |= is_rx
        if tx:
            netlist.assess("7.31", net)
        if len(tx) > 1 and not receives:
            names_ = ", ".join(f"{m.part.reference} {m.pin.name}" for m in tx.values())
            findings.append(_finding(
                "7.31", "warning", net,
                f"Net {net} joins only transmitters ({names_}). TX must go to RX: nothing is "
                "received and the two outputs fight.",
                "Cross the pair: each TX to the other side's RX.",
                refs=list(tx), nets=[net], pins=_pin_ids(*tx.values())))
    return findings


def check_source_polarity(netlist: _Netlist) -> list[ReviewFinding]:
    """7.32: a battery, buzzer or other part with + and - pins has them the right way round."""
    findings: list[ReviewFinding] = []
    for part in netlist.parts:
        names = _by_name(part)
        if part.family in {"capacitor", "resistor"} or set(names) != {"+", "-"}:
            continue  # rule 7.13 judges polarised capacitors; a resistor has no polarity
        plus, minus = names["+"].net, names["-"].net
        vp, vm = netlist.voltage(plus), netlist.voltage(minus)
        known = vp is not None and vm is not None
        reversed_ = (known and vp is not None and vm is not None and vp < vm) or (
            netlist.is_ground(plus) and not netlist.is_ground(minus))
        netlist.assess("7.32", part.reference)
        if reversed_ and part.library != "Motor":
            findings.append(_finding(
                "7.32", "blocker", part.reference,
                f"{part.reference}'s + pin is on {plus} and its - pin is on {minus}: it is "
                "connected backwards.", f"Exchange {part.reference}'s two nets.",
                refs=[part.reference], nets=[n for n in (plus, minus) if n]))
    return findings


def check_topology_rules(netlist: _Netlist) -> list[ReviewFinding]:
    return [
        *check_power_pins(netlist),
        *check_open_inputs(netlist),
        *check_driver_conflicts(netlist),
        *check_dc_currents(netlist),
        *check_inductive_clamps(netlist),
        *check_transistor_pins(netlist),
        *check_feedback_voltage(netlist),
        *check_serial_direction(netlist),
        *check_source_polarity(netlist),
    ]
