"""Rulebook section 15: findings from the calculated drop, current and temperature.

Voltage drop follows exactly from the copper, so a load below its rated minimum blocks.
Temperatures are estimates that err high for a small hot part on little copper, so they
only warn. Anything the netlist or cards cannot tell is reported as missing, not passed.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from pcbsmith.calculators.electronics import solve_trace_current_capacity
from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.netlist_rules import _finding, capacitor_facts
from pcbsmith.physics.board import PLATING_MM, BoardPhysics

LAMINATE_WARN_C = 105.0  # ordinary FR-4 relative thermal index is 130 C; leave margin
JUNCTION_MARGIN_K = 20.0
DROP_WARN_FRACTION = 0.03
SENSOR_RISE_WARN_K = 1.0
ELECTROLYTIC_WARN_C = 85.0
VIA_RISE_C = 20.0
COPPER_IMBALANCE = 0.4
_SUPPLY_MINIMUM = ("vcc_min_v", "vdd_min_v", "vin_min_v")
RULES = ("15.1", "15.2", "15.3", "15.4", "15.5", "15.6")


def via_capacity_a(drill_mm: float) -> float:
    result = solve_trace_current_capacity(
        trace_width_m=math.pi * drill_mm * 1e-3, copper_thickness_m=PLATING_MM * 1e-3,
        temperature_rise_c=VIA_RISE_C,
    )
    return float(result["outputs"]["capacity_a"])


def physics_findings(
    result: BoardPhysics, *, coverage: dict[str, dict[str, object]] | None = None
) -> tuple[ReviewFinding, ...]:
    found: list[ReviewFinding] = []
    subjects: dict[str, set[str]] = defaultdict(set)
    missing: dict[str, set[str]] = defaultdict(set)
    netlist, ambient = result.netlist, result.field.ambient_c
    parts = {p.reference: p for p in netlist.parts}
    unknown = {f"{k}: {v}" for k, v in result.unknown.items()}
    missing["15.1"] |= unknown
    missing["15.5"] |= unknown
    if netlist.ambient_max_c is None:
        missing["15.1"].add(f"highest ambient not declared; {ambient:g} C assumed")

    subjects["15.1"].add("board")
    if result.hottest_c > LAMINATE_WARN_C:
        near = max(result.part_board_c.items(), key=lambda item: item[1], default=("", 0.0))[0]
        found.append(_finding(
            "15.1", "warning", "board",
            f"The hottest copper is estimated at {result.hottest_c:.0f} C at {ambient:g} C "
            f"ambient, above {LAMINATE_WARN_C:g} C; the hottest part is {near}.",
            "Spread the heat: more copper joined to the hot pads, vias to the other side, or "
            "less power.", refs=[near] if near else [],
        ))
    for ref, celsius in sorted(result.part_board_c.items()):
        limit = parts[ref].limit("tj_max_c")
        if limit is None or ref not in result.loads.heat:
            continue
        subjects["15.1"].add(ref)
        if celsius > limit - JUNCTION_MARGIN_K:
            found.append(_finding(
                "15.1", "warning", ref,
                f"The copper under {ref} is estimated at {celsius:.0f} C with "
                f"{result.loads.heat[ref].power_w:.2f} W in the part. Its junction is hotter "
                f"still, and may not pass {limit:g} C.",
                f"Give {ref} more copper, thermal vias or airflow, or reduce its loss.",
                refs=[ref],
            ))

    ground_drop: dict[str, float] = defaultdict(float)
    for net, flow in result.flows.items():
        if netlist.is_ground(net):
            for (ref, _), volts in flow.drop_v.items():
                ground_drop[ref] = max(ground_drop[ref], volts)
    for net, reason in result.unknown.items():
        if net in netlist.members or net == "copper pours":
            missing["15.2"].add(f"{net}: {reason}")
            missing["15.3"].add(f"{net}: {reason}")
        elif "supply current" in reason:
            missing["15.2"].add(f"{net}: {reason}")
    for net, flow in result.flows.items():
        for ref, number in flow.unreached:
            found.append(_finding(
                "15.4", "blocker", f"{ref}.{number}",
                f"No copper joins {ref} pin {number} to the source of {net} "
                f"({'.'.join(result.loads.sources[net])}).",
                f"Route {net} to {ref}, or refill the pours.", refs=[ref], nets=[net],
            ))
        subjects["15.4"].add(net)
        subjects["15.3"].add(net)
        nominal = netlist.voltage(net)
        if nominal:
            subjects["15.2"].add(net)
            worst: dict[str, float] = {}
            for ref, number in result.loads.net_loads[net]:
                if (ref, number) in flow.drop_v:
                    total = flow.drop_v[ref, number] + ground_drop[ref]
                    worst[ref] = max(worst.get(ref, 0.0), total)
            for ref, total in sorted(worst.items()):
                minimum = parts[ref].limit(*_SUPPLY_MINIMUM) if ref in parts else None
                if minimum is not None and nominal - total < minimum <= nominal:
                    found.append(_finding(
                        "15.2", "blocker", f"{ref} on {net}",
                        f"{ref} receives {nominal - total:.3f} V: the copper drops "
                        f"{total * 1e3:.0f} mV of {nominal:g} V, below its {minimum:g} V minimum.",
                        f"Widen or shorten the {net} and ground path to {ref}.",
                        refs=[ref], nets=[net],
                    ))
                elif total > DROP_WARN_FRACTION * nominal:
                    found.append(_finding(
                        "15.2", "warning", f"{ref} on {net}",
                        f"The copper between the source and {ref} drops {total * 1e3:.0f} mV, "
                        f"{100 * total / nominal:.1f} % of {nominal:g} V.",
                        f"Widen or shorten the {net} and ground path to {ref}.",
                        refs=[ref], nets=[net],
                    ))
        if result.stack.plated:
            over = [v for v in flow.vias if v.current_a > via_capacity_a(v.drill)]
            if over:
                hot = max(over, key=lambda v: v.current_a / via_capacity_a(v.drill))
                found.append(_finding(
                    "15.3", "warning", net,
                    f"{len(over)} via(s) on {net} carry more than their barrel is good for; the "
                    f"worst, at ({hot.x:.2f}, {hot.y:.2f}) mm with a {hot.drill:g} mm hole, "
                    f"carries {hot.current_a:.2f} A against {via_capacity_a(hot.drill):.2f} A "
                    f"for a {VIA_RISE_C:g} K rise (IPC-2221A fit, {PLATING_MM * 1e3:.0f} um "
                    "plating assumed).",
                    f"Add vias beside it, or keep {net} on one layer.", nets=[net],
                ))

    for ref, part in sorted(parts.items()):
        under = result.part_board_c.get(ref, ambient)
        if _heat_falsifies_reading(part.library):
            subjects["15.5"].add(ref)
            if under - ambient > SENSOR_RISE_WARN_K:
                found.append(_finding(
                    "15.5", "warning", ref,
                    f"The board under {ref} is estimated {under - ambient:.1f} K above the "
                    "air it should measure.",
                    f"Move {ref} away from the warm parts, or cut the copper that joins them.",
                    refs=[ref],
                ))
        elif part.family == "capacitor" and (
            capacitor_facts(part).technology == "electrolytic"
        ):
            subjects["15.5"].add(ref)
            if under > ELECTROLYTIC_WARN_C:
                found.append(_finding(
                    "15.5", "warning", ref,
                    f"Electrolytic {ref} sits on copper estimated at {under:.0f} C. Its life "
                    "roughly halves for every 10 K.",
                    f"Move {ref} away from the heat source.", refs=[ref],
                ))

    share = list(result.raster.coverage_fraction().items())
    for (top, a), (bottom, b) in zip(share, reversed(share), strict=True):
        if top == bottom or share.index((top, a)) >= len(share) // 2:
            break
        subjects["15.6"].add(f"{top}/{bottom}")
        if abs(a - b) > COPPER_IMBALANCE:
            found.append(_finding(
                "15.6", "style", f"{top}/{bottom}",
                f"{top} is {100 * a:.0f} % copper and {bottom} {100 * b:.0f} %. Uneven copper "
                "makes a board bow when it is soldered in an oven.",
                "Add a pour or thieving to the emptier side if the board is reflowed.",
            ))

    if coverage is not None:
        for rule in RULES:
            severities = {f.severity for f in found if f.rule == rule}
            coverage[rule] = {
                "subjects": sorted(subjects[rule]), "missing": sorted(missing[rule]),
                "status": (
                    "failed" if "blocker" in severities else
                    "insufficient_information" if missing[rule] else
                    "warning" if severities else
                    "passed" if subjects[rule] else "not_applicable"
                ),
            }
    return tuple(sorted(found, key=lambda f: (f.rule, f.where, f.evidence)))


def _heat_falsifies_reading(library: str) -> bool:
    """Parts whose reading the board's own heat falsifies."""
    return library in {"Sensor_Temperature", "Sensor_Humidity", "Sensor_Pressure"}


def physics_report(result: BoardPhysics) -> dict[str, Any]:
    """JSON-ready numbers behind the findings."""
    coverage: dict[str, dict[str, object]] = {}
    findings = physics_findings(result, coverage=coverage)
    loads = result.loads
    return {
        "schema": "pcbsmith-board-physics-v1",
        "ambient_c": result.field.ambient_c,
        "hottest_c": round(result.hottest_c, 2),
        "heat_w": round(result.field.power_w, 5),
        "parts": [
            {
                "reference": ref, "board_c": round(celsius, 2),
                "power_w": round(loads.heat[ref].power_w, 5) if ref in loads.heat else None,
                "basis": loads.heat[ref].basis if ref in loads.heat else
                loads.unknown.get(ref, "no heat expected"),
            }
            for ref, celsius in sorted(result.part_board_c.items(), key=lambda i: (-i[1], i[0]))
        ],
        "nets": [
            {
                "net": net, "source": ".".join(loads.sources[net]),
                "current_a": round(sum(loads.net_loads[net].values()), 5),
                "worst_drop_mv": round(1e3 * max(flow.drop_v.values(), default=0.0), 3),
                "copper_loss_w": round(flow.loss_w, 6),
                "largest_via_current_a": round(
                    max((v.current_a for v in flow.vias), default=0.0), 4),
            }
            for net, flow in sorted(result.flows.items())
        ],
        "copper_share": {k: round(v, 4) for k, v in result.raster.coverage_fraction().items()},
        "unknown": dict(sorted(result.unknown.items())),
        "notes": loads.notes,
        "rules": coverage,
        "blockers": [f"{f.rule} {f.where}" for f in findings if f.severity == "blocker"],
        "findings": [f.model_dump(mode="json") for f in findings],
        "scope": "Steady state, still air, horizontal board, no enclosure. Part bodies and "
        "wires carry no heat away, so a hot part on little copper is estimated too hot. "
        "An estimate for review, not a measurement.",
    }
