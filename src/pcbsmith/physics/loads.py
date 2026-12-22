"""Heat and current per part, derived from the netlist and the parts' cards.

Resistors, diodes, LEDs and closed transistor switches are solved as a DC network over
the logic output states; each part keeps its worst case.
Everything the netlist cannot tell is listed in ``unknown`` instead of being counted
as zero in silence.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field

from pcbsmith.dc_network import dc_branches, worst_currents
from pcbsmith.netlist_rules import NetlistPart, NetlistPin, _buck_stages, _Netlist, _series_link
from pcbsmith.physics.network import PadKey


@dataclass(frozen=True)
class PartHeat:
    reference: str
    power_w: float
    basis: str


@dataclass
class LoadModel:
    heat: dict[str, PartHeat] = field(default_factory=dict)
    # Current drawn from (rail) or returned into (ground) a net at each pad.
    net_loads: dict[str, dict[PadKey, float]] = field(default_factory=dict)
    sources: dict[str, PadKey] = field(default_factory=dict)
    voltages: dict[str, float] = field(default_factory=dict)
    unknown: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _supply_pads(netlist: _Netlist, part: NetlistPart) -> list[NetlistPin]:
    return [
        p for p in part.pins
        if p.net and p.electrical_type == "power_in" and not netlist.is_ground(p.net)
        and netlist.voltage(p.net)
    ]


def derive_loads(netlist: _Netlist, declared_power_w: Mapping[str, float] | None = None
                 ) -> LoadModel:
    model = LoadModel(voltages=dict(netlist.voltages))
    declared_power = dict(declared_power_w or {})
    absent = set(declared_power) - {p.reference for p in netlist.parts}
    if absent:
        raise ValueError(f"Declared power names absent or unfitted parts: {sorted(absent)}")
    known_nets = set(netlist.members) | set(netlist.omitted)
    absent = (set(netlist.currents) | set(netlist.declared)) - known_nets
    if absent:
        raise ValueError(f"Declared nets are not in the design: {sorted(absent)}")
    branches = dc_branches(netlist, model.unknown)
    heat: dict[str, float] = defaultdict(float)
    basis: dict[str, str] = {}
    pad_current: dict[str, dict[PadKey, float]] = defaultdict(lambda: defaultdict(float))
    if branches:
        for b, worst in zip(branches, worst_currents(netlist, branches), strict=True):
            ref = b.part.reference
            if worst <= 1e-9:
                continue
            transistor = b.part.library.startswith("Transistor")
            if transistor and b.part.library == "Transistor_FET" and (
                b.part.limit("rds_on_ohm") is None
            ):
                model.unknown[ref] = f"on-resistance unknown; would carry {worst:.3g} A"
            elif not _series_link(b.part) and not (
                b.part.family == "inductor" and b.part.limit("dcr_ohm") is None
            ):
                heat[ref] += b.drop_v * worst if b.diode else worst**2 * b.ohm
                basis[ref] = f"{worst * 1e3:.3g} mA at the worst output state"
            for pin in (b.a, b.b):
                pad_current[str(pin.net)][ref, pin.number] += worst
    for part in netlist.parts:
        supply = next(
            (part.limit(k) for k in ("icc_max_a", "icc_typ_a") if part.limit(k) is not None), None
        )
        pads = _supply_pads(netlist, part)
        if part.family != "other" or not pads or part.library.startswith("Regulator"):
            continue
        if supply is None:
            model.unknown.setdefault(part.reference, "supply current not on file")
            continue
        for pin in pads:
            pad_current[str(pin.net)][part.reference, pin.number] += supply / len(pads)
        watts = supply * (netlist.supply_voltage(part) or 0.0)
        heat[part.reference] += watts
        basis[part.reference] = f"supply current {supply * 1e3:.3g} mA from its card"
        grounds = [p for p in part.pins if netlist.is_ground(p.net)]
        for pin in grounds:
            pad_current[str(pin.net)][part.reference, pin.number] += supply / len(grounds)
    _converters(netlist, model, heat, basis, pad_current)
    _switches(netlist, model, heat, basis, pad_current)
    for ref, watts in declared_power.items():
        heat[ref], basis[ref] = watts, "declared"
        model.unknown.pop(ref, None)
    model.heat = {
        ref: PartHeat(ref, watts, basis[ref]) for ref, watts in sorted(heat.items()) if watts > 0
    }
    _sources(netlist, model, pad_current)
    _undeclared(netlist, model)
    return model


def _undeclared(netlist: _Netlist, model: LoadModel) -> None:
    """Name every power path that leaves the board without a stated current."""
    for net in sorted(set(netlist.members) | set(netlist.omitted)):
        if net in netlist.currents or net in model.unknown or netlist.is_ground(net):
            continue
        everyone = [*netlist.members.get(net, []), *netlist.omitted.get(net, [])]
        outside = sorted({m.part.reference for m in everyone if m.part.family == "connector"})
        fed = net in model.sources and model.sources[net][0] in outside
        switched = any(
            m.part.library == "Transistor_FET" and m.pin.name == "D" for m in everyone
        )
        supply = netlist.is_rail(net) or any(
            m.part.library == "Transistor_FET" and m.pin.name == "S" for m in everyone
        )
        if (supply and len(outside) > (1 if fed else 0)) or (switched and outside):
            model.unknown[net] = f"current through {', '.join(outside)} is not declared"


def _total(netlist: _Netlist, net: str, loads: Mapping[PadKey, float], supplier: set[str],
           notes: list[str]) -> float:
    counted = sum(a for (ref, _), a in loads.items() if ref not in supplier)
    declared = netlist.currents.get(net)
    if declared is not None and declared < counted:
        notes.append(f"{net}: parts draw {counted:.3g} A, above the declared {declared:.3g} A")
    return max(counted, declared or 0.0)


def _converters(
    netlist: _Netlist, model: LoadModel, heat: dict[str, float], basis: dict[str, str],
    pads: dict[str, dict[PadKey, float]],
) -> None:
    """Regulators in order from the loads back to the input."""
    bucks = {ctl.reference: (ctl, sw, coil, out) for ctl, sw, coil, out in _buck_stages(netlist)}
    pending = [p for p in netlist.parts if p.library.startswith("Regulator")]
    # A regulator is ready once no other pending regulator draws from its output.
    while pending:
        def output(part: NetlistPart) -> str | None:
            if part.reference in bucks:
                return bucks[part.reference][3]
            return next((p.net for p in part.pins if p.electrical_type == "power_out"
                         and p.net), None)

        fed = {p.net for r in pending for p in _supply_pads(netlist, r)}
        ready = next((r for r in pending if output(r) not in fed), pending[0])
        pending.remove(ready)
        ref, net = ready.reference, output(ready)
        v_in = netlist.supply_voltage(ready)
        v_out = netlist.voltage(net) if net else None
        if v_out is None:
            v_out = ready.limit("vout_v")
        if net is None or v_in is None or v_out is None:
            model.unknown[ref] = "input or output voltage unknown"
            continue
        coil = bucks[ref][2].reference if ref in bucks else ref
        amps = _total(netlist, net, pads.get(net, {}), {ref, coil}, model.notes)
        if amps <= 0:
            model.unknown[ref] = f"no load current known on {net}"
            continue
        inputs = _supply_pads(netlist, ready)
        if ref in bucks:
            controller, switch, inductor, _ = bucks[ref]
            diode = next(
                (m.part for m in netlist.members[switch]
                 if {"A", "K"} <= {p.name for p in m.part.pins}), None)
            v_sat, v_f = controller.limit("vsat_v"), diode.limit("vf_v") if diode else None
            if v_sat is None or not 0 < v_out < v_in:
                model.unknown[ref] = "switch drop unknown"
                continue
            duty = min(1.0, (v_out + (v_f or 0.5)) / (v_in - v_sat + (v_f or 0.5)))
            losses = {ref: v_sat * amps * duty + v_in * (controller.limit("icc_max_a") or 0.0)}
            if diode is not None:
                losses[diode.reference] = (v_f or 0.5) * amps * (1 - duty)
            dcr = inductor.limit("dcr_ohm")
            if dcr is None:
                model.unknown[inductor.reference] = f"winding resistance unknown at {amps:.3g} A"
            else:
                losses[inductor.reference] = amps**2 * dcr
            for name, watts in losses.items():
                heat[name], basis[name] = watts, f"buck conduction loss at {amps:.3g} A"
            model.notes.append(f"{ref}: switching loss is not included")
            i_in = (v_out * amps + sum(losses.values())) / v_in
            _buck_loops(netlist, model, ready, switch, inductor, diode, net, amps, duty, pads)
            pads[net][coil, next(p.number for p in inductor.pins if p.net == net)] = amps
        else:
            heat[ref] = max(0.0, v_in - v_out) * amps
            basis[ref] = f"linear drop {v_in:g} V to {v_out:g} V at {amps:.3g} A"
            i_in = amps
        for pin in inputs:
            pads[str(pin.net)][ref, pin.number] = i_in / len(inputs)


def _buck_loops(
    netlist: _Netlist, model: LoadModel, controller: NetlistPart, switch: str,
    coil: NetlistPart, diode: NetlistPart | None, net: str, amps: float, duty: float,
    pads: dict[str, dict[PadKey, float]],
) -> None:
    """Average currents of the switch node and the diode's share of the ground return."""
    entries = {
        (controller.reference, p.number): duty * amps
        for p in controller.pins if p.net == switch and p.electrical_type in {
            "output", "power_out"}
    }
    if diode is not None:
        for pin in diode.pins:
            if pin.net == switch:
                entries[diode.reference, pin.number] = (1 - duty) * amps
            elif netlist.is_ground(pin.net):
                pads[str(pin.net)][diode.reference, pin.number] = -(1 - duty) * amps
    if entries:
        model.sources[switch] = (
            coil.reference, next(p.number for p in coil.pins if p.net == switch))
        model.net_loads[switch] = entries


def _switches(
    netlist: _Netlist, model: LoadModel, heat: dict[str, float], basis: dict[str, str],
    pads: dict[str, dict[PadKey, float]],
) -> None:
    """A transistor passes the declared current of the net it switches."""
    for part in netlist.parts:
        pins = {p.name: p for p in part.pins}
        if part.library != "Transistor_FET" or not {"D", "S"} <= set(pins):
            continue
        drain, source = pins["D"], pins["S"]
        declared = [
            netlist.currents[p.net] for p in (drain, source)
            if p.net in netlist.currents and not netlist.is_ground(p.net)
        ]
        if not declared:
            continue
        amps = min(declared)  # a supply rail may feed other loads as well
        for pin in (drain, source):
            if pin.net:
                pads[pin.net][part.reference, pin.number] = max(
                    amps, pads[pin.net].get((part.reference, pin.number), 0.0))
        ohm = part.limit("rds_on_ohm")
        if ohm is None:
            model.unknown[part.reference] = f"on-resistance unknown at {amps:.3g} A"
        else:
            heat[part.reference] = amps**2 * ohm
            basis[part.reference] = f"on-resistance {ohm:g} Ohm at {amps:.3g} A"


def _return_current(
    netlist: _Netlist, reference: str, amps: float, pads: dict[str, dict[PadKey, float]]
) -> None:
    """Current taken from a rail comes back through the same part's ground pins."""
    grounds = [
        (net, m.pin.number) for net, members in netlist.members.items() if netlist.is_ground(net)
        for m in members if m.part.reference == reference
    ]
    for net, number in grounds:
        pads[net][reference, number] += amps / len(grounds)


def _sources(netlist: _Netlist, model: LoadModel, pads: dict[str, dict[PadKey, float]]) -> None:
    """Pick where each supply net is fed from, and spread any declared remainder."""
    coils = {out: coil for _, _, coil, out in _buck_stages(netlist)}
    nets = sorted(set(pads) | set(netlist.currents), key=lambda n: (netlist.is_ground(n), n))
    for net in nets:  # grounds last: loads found on the rails return through them
        if netlist.voltage(net) is None and net not in netlist.currents:
            continue  # signal nets carry too little to matter and have no single source
        # A bare copper landing is an unfitted connector in the parts list, yet wires join it.
        members = netlist.members.get(net, []) + [
            m for m in netlist.omitted.get(net, []) if m.part.family == "connector"
        ]
        feeders = [m for m in members if m.part is coils.get(net)] or [
            m for m in members if m.pin.electrical_type == "power_out"
        ] or sorted(
            (m for m in members if m.part.family == "connector"),
            key=lambda m: (m.part.reference, m.pin.number),
        ) or [m for m in members if _series_link(m.part)]
        if not feeders:
            model.unknown[net] = "no supply pin or connector feeds this net"
            continue
        source = (feeders[0].part.reference, feeders[0].pin.number)
        if len({m.part.reference for m in feeders}) > 1:
            model.notes.append(f"{net}: assumed to be fed from {source[0]} pin {source[1]}")
        loads = {k: a for k, a in pads.get(net, {}).items() if k[0] != source[0] and a}
        remainder = netlist.currents.get(net, 0.0) - sum(loads.values())
        if remainder > 1e-9:
            sinks = [
                (m.part.reference, m.pin.number) for m in members
                if m.part.reference in model.unknown and m.pin.electrical_type == "power_in"
            ] or [
                (m.part.reference, m.pin.number) for m in members
                if m.part.family == "connector" and m.part.reference != source[0]
            ] or list(loads)
            if not sinks:
                model.unknown[net] = f"declared {netlist.currents[net]:g} A has no known load pin"
                continue
            for key in sinks:
                loads[key] = loads.get(key, 0.0) + remainder / len(sinks)
                _return_current(netlist, key[0], remainder / len(sinks), pads)
        if loads:
            model.sources[net] = source
            model.net_loads[net] = loads
