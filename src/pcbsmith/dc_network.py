"""Nominal DC operating points of a netlist: resistors, diodes, LEDs and closed switches.

Diodes are an ideal drop behind 1 Ohm, a transistor is taken as switched on, and an IC
output is a perfect source at its supply or at ground. Good enough to size a resistor or
to notice that an LED has none; not a simulation.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from pcbsmith.netlist_rules import (
    SERIES_DAMPER_OHM,
    NetlistPart,
    NetlistPin,
    _Netlist,
    _series_link,
)
from pcbsmith.schematic_autolayout import component_quantity

DEFAULT_DIODE_DROP_V = 0.6
DEFAULT_LED_DROP_V = 1.8  # a red LED; the low end, so currents err high
PUSH_PULL = {"output", "bidirectional", "tri_state"}
_ON_OHM = 0.02
_OFF_S = 1e-12
_LINK_OHM = 1e-3
_MAX_SINGLE_CASES = 16
# Bus transceivers drive a differential line with their own output stage, not a rail switch.
LINE_DRIVERS = ("Interface_CAN_LIN", "Interface_UART", "Interface_LineDriver")


@dataclass(frozen=True)
class Branch:
    part: NetlistPart
    a: NetlistPin  # anode of a diode
    b: NetlistPin
    ohm: float
    drop_v: float = 0.0
    diode: bool = False


def is_diode(part: NetlistPart) -> bool:
    return len(part.pins) == 2 and {p.name for p in part.pins} == {"A", "K"}


def _switches_a_coil(netlist: _Netlist, fet: NetlistPart) -> bool:
    """The transistor of a converter: it is never on long enough to be a DC path."""
    return any(m.part.family == "inductor" for p in fet.pins if p.name in {"D", "S"} and p.net
               and netlist.voltage(p.net) is None for m in netlist.members[p.net])


def _signals(netlist: _Netlist, driven: Sequence[str]) -> dict[str, str]:
    """Each driven net to the signal it belongs to.

    Pins at both ends of a small series resistor are one signal: only one end drives at a
    time. Two plain outputs joined that way do fight, and stay separate, unless one part
    has both: a gate driver with separate turn-on and turn-off pins.
    """
    signal = {net: net for net in driven}
    for net in driven:
        near = sorted(n for n in netlist.near(net, SERIES_DAMPER_OHM) if n in signal)
        fixed_outputs = {m.part.reference for n in near for m in netlist.members[n]
                         if m.part.family == "other" and m.pin.electrical_type == "output"}
        if len(near) > 1 and len(fixed_outputs) < 2:
            signal[net] = near[0]
    return signal


def dc_branches(netlist: _Netlist, unknown: dict[str, str]) -> list[Branch]:
    found = []
    for part in netlist.parts:
        names = {p.name: p for p in part.pins}
        if len(part.pins) == 2 and all(p.net for p in part.pins):
            a, b = part.pins
            if part.family == "resistor":
                ohm = component_quantity(part.value)
                if ohm is None:
                    unknown[part.reference] = f"resistance {part.value!r} is unreadable"
                else:
                    found.append(Branch(part, a, b, max(ohm, _LINK_OHM)))
            elif _series_link(part):
                found.append(Branch(part, a, b, _LINK_OHM))
            elif part.family == "inductor":
                found.append(Branch(part, a, b, part.limit("dcr_ohm") or _LINK_OHM))
            elif is_diode(part) and not re.search(
                "zener|tvs", part.name + part.description, re.IGNORECASE
            ):
                # A clamp is reverse-biased at nominal rails and carries no DC current.
                default = DEFAULT_LED_DROP_V if part.family == "led" else DEFAULT_DIODE_DROP_V
                found.append(Branch(
                    part, names["A"], names["K"], 1.0, part.limit("vf_v") or default, True))
        elif part.library == "Transistor_FET" and {"D", "S"} <= set(names):
            if names["D"].net and names["S"].net and not _switches_a_coil(netlist, part):
                found.append(Branch(
                    part, names["D"], names["S"], part.limit("rds_on_ohm") or _ON_OHM))
        elif part.library == "Transistor_BJT" and {"C", "E"} <= set(names):
            if names["C"].net and names["E"].net:
                top, bottom = ("E", "C") if part.polarity == "P" else ("C", "E")
                found.append(Branch(part, names[top], names[bottom], 1.0, 0.2, True))
    return found


def operating_point(branches: Sequence[Branch], fixed: Mapping[str, float]) -> list[float]:
    """Branch currents (a to b), by switching the diodes until all agree."""
    nets = sorted({p.net for b in branches for p in (b.a, b.b) if p.net})
    index = {n: i for i, n in enumerate(nets)}
    on = [b.diode for b in branches]
    currents = [0.0] * len(branches)
    for _ in range(60):
        matrix = np.zeros((len(nets), len(nets)))
        right = np.zeros(len(nets))
        for b, conducting in zip(branches, on, strict=True):
            i, j = index[str(b.a.net)], index[str(b.b.net)]
            g = 1 / b.ohm if conducting or not b.diode else _OFF_S
            drop = b.drop_v if b.diode and conducting else 0.0
            matrix[i, i] += g
            matrix[j, j] += g
            matrix[i, j] -= g
            matrix[j, i] -= g
            right[i] += g * drop
            right[j] -= g * drop
        for net, i in index.items():
            matrix[i, i] += _OFF_S
            if net in fixed:
                matrix[i, :] = 0
                matrix[i, i] = 1
                right[i] = fixed[net]
        volts = np.linalg.solve(matrix, right)
        updated = []
        for k, (b, conducting) in enumerate(zip(branches, on, strict=True)):
            across = float(volts[index[str(b.a.net)]] - volts[index[str(b.b.net)]])
            if b.diode:
                updated.append(across > b.drop_v if not conducting else across >= b.drop_v)
                currents[k] = (across - b.drop_v) / b.ohm if conducting else 0.0
            else:
                updated.append(conducting)
                currents[k] = across / b.ohm
        if updated == on:
            break
        on = updated
    return currents


def worst_currents(netlist: _Netlist, branches: Sequence[Branch]) -> list[float]:
    """Largest current of every branch over the output states that matter.

    Networks that share only fixed supply nets are independent, so each is solved alone
    with its outputs all low, all high, and one at a time against the rest.
    """
    fixed = netlist.voltages
    drives: dict[str, tuple[float, bool]] = {}
    for part in netlist.parts:
        supply = netlist.supply_voltage(part)
        if part.family != "other" or not supply or (
            part.library in LINE_DRIVERS or part.library.startswith("Driver_LED")
        ):
            continue
        for pin in part.pins:
            if pin.net is None or pin.net in fixed:
                continue
            if pin.electrical_type in PUSH_PULL:
                drives[pin.net] = (supply, True)
            elif pin.electrical_type == "open_collector":
                drives.setdefault(pin.net, (supply, False))  # it can only pull low
    owner: dict[str, str] = {}

    def find(net: str) -> str:
        while owner.setdefault(net, net) != net:
            net = owner[net]
        return net

    for b in branches:
        ends = [str(p.net) for p in (b.a, b.b) if p.net not in fixed]
        if len(ends) == 2:
            owner[find(ends[0])] = find(ends[1])
    groups: dict[str, list[int]] = defaultdict(list)
    for k, b in enumerate(branches):
        ends = [str(p.net) for p in (b.a, b.b) if p.net not in fixed]
        groups[find(ends[0]) if ends else f"\0{k}"].append(k)
    worst = [0.0] * len(branches)
    for members in groups.values():
        mine = [branches[k] for k in members]
        nets = {str(p.net) for b in mine for p in (b.a, b.b)}
        driven = sorted(nets & set(drives))
        states = [dict.fromkeys(driven, False), dict.fromkeys(driven, True)]
        signal = _signals(netlist, driven)
        separate = sorted(set(signal.values()))
        # One signal has one level, even between chips on different supplies.
        level_of = {one: min(drives[n][0] for n in driven if signal[n] == one)
                    for one in separate}
        if 1 < len(separate) <= _MAX_SINGLE_CASES:
            for one in separate:
                states += [{n: (signal[n] == one) == level for n in driven}
                           for level in (True, False)]
        for state in states if driven else states[:1]:
            sources = {n: v for n, v in fixed.items() if n in nets}
            for net, high in state.items():
                push = drives[net][1]
                if not high:
                    sources[net] = 0.0
                elif push:
                    sources[net] = level_of[signal[net]]
            for k, amps in zip(members, operating_point(mine, sources), strict=True):
                worst[k] = max(worst[k], abs(amps))
    return worst
