"""Research bench: build one trial board end to end and show it, to find faults in our tools.

Not a production path. It uses the same project writer, router bridge, KiCad checks and
board rules as production, but skips job limits and review evidence, so nothing it makes
is a deliverable. Usage: python tools/trial_board.py TRIAL.json OUTPUT_DIR
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import shapely
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon

import pcbsmith.board_job as board_job
from pcbsmith.assisted_layout import LANE_MM, LayoutPart, place_labels, place_parts, turn_advice
from pcbsmith.finish_connections import finish_connections
from pcbsmith.ground_stitching import heat_pad_vias, stitch_ground
from pcbsmith.kicad.board import (
    BoardCutoutPolygon,
    export_kicad_netlist_xml,
    parse_board_netlist,
    render_board_from_layout,
)
from pcbsmith.kicad.board_geometry_rules import board_geometry_report
from pcbsmith.kicad.cli import find_kicad_cli
from pcbsmith.kicad.layout_input import ReviewedLayoutInput
from pcbsmith.kicad.library import _atom, _children, load_footprint
from pcbsmith.kicad.pour_connections import join_chip_pads_solid
from pcbsmith.kicad.virtual_drc import run_virtual_drc
from pcbsmith.native_project import (
    NativeProjectSpec,
    prepare_native_project,
    resolve_symbol,
    symbol_pins,
)
from pcbsmith.rule_profiles import DEFAULT_PCB_RULE_PROFILE
from pcbsmith.track_widening import widen_tracks

ROOT = Path(__file__).resolve().parents[1]
SYMBOLS = Path("C:/Program Files/KiCad/10.0/share/kicad/symbols")
PASSIVE = {"R": "Device:R", "C": "Device:C", "L": "Device:L", "D": "Device:LED"}


def kicad(*args: Any) -> None:
    cli = str(find_kicad_cli().path)  # type: ignore[union-attr]
    subprocess.run([cli, *map(str, args)], capture_output=True, text=True, check=False)


def profile_for(trial: dict[str, Any]) -> Any:
    """Common pooled-fab limits: 0.15 mm tracks and gaps, 0.3 mm holes, unless told otherwise."""
    fab = {"track": 0.2, "min_track": 0.15, "gap": 0.15, "via": 0.6, "drill": 0.3, "edge": 0.3,
           "power": 0.5, **trial.get("fab", {})}
    base = DEFAULT_PCB_RULE_PROFILE
    return base.model_copy(update={
        "profile_id": "trial-pooled-fab-v1",
        "geometry": type(base.geometry).model_validate({
            **base.geometry.model_dump(), "profile_id": "trial-geometry",
            "minimum_trace_width_mm": fab["min_track"],
            "default_signal_trace_width_mm": fab["track"],
            "default_power_trace_width_mm": fab["power"], "routing_via_diameter_mm": fab["via"],
            "routing_via_drill_mm": fab["drill"], "copper_layer_count": trial.get("layers", 2),
            "inner_copper_thickness_um": 17.5 if trial.get("layers", 2) > 2 else None,
            "minimum_finished_hole_mm": min(0.2, fab["drill"]), "minimum_annular_ring_mm": 0.1,
            "minimum_hole_to_hole_web_mm": 0.25,
            "solder_mask_process": "photoimageable", "silkscreen_process": "printed",
            "plated_through_vias_available": True, "via_process": "plated_through_hole",
            "assembly_process": "reflow"}),
        "fab_spacing": type(base.fab_spacing).model_validate({
            **base.fab_spacing.model_dump(), "profile_id": "trial-spacing",
            "minimum_copper_clearance_mm": fab["gap"], "minimum_copper_to_edge_mm": fab["edge"],
            "minimum_hole_to_copper_mm": 0.2}),
    })


def pins_of(entry: dict[str, Any], symbol: str) -> dict[str, str | None]:
    """Nets by pin number, pin name, or (two-pin parts) a plain list."""
    pins = symbol_pins(resolve_symbol(symbol, SYMBOLS)[0])
    names = {n: _atom(_children(p, "name")[0][1]) for n, p in pins.items()}
    nets = entry.get("nets", {})
    if isinstance(nets, list):
        nets = {str(i + 1): n for i, n in enumerate(nets)}
    result: dict[str, str | None] = dict.fromkeys(pins)
    for key, net in nets.items():
        hits = [key] if key in pins else [n for n, name in names.items() if name == key]
        if not hits:
            raise ValueError(f"no pin {key!r} in {symbol}: {names}")
        for hit in hits:
            result[hit] = net
    return result


def build(trial_file: Path, out: Path) -> dict[str, Any]:
    trial = json.loads(trial_file.read_text(encoding="utf-8"))
    # Research only: the production entry points keep their job supervision.
    board_job.require_library_worker = lambda: None
    profile = profile_for(trial)
    report: dict[str, Any] = {"trial": trial["id"], "seconds": {}}
    clock = time.monotonic()

    def lap(name: str) -> None:
        nonlocal clock
        report["seconds"][name] = round(time.monotonic() - clock, 1)
        clock = time.monotonic()

    board = Polygon(trial["outline"]) if "outline" in trial else shapely.box(0, 0, *trial["size"])
    width, height = board.bounds[2], board.bounds[3]
    cutouts = [Polygon(c) for c in trial.get("cutouts", [])]
    region = board.difference(shapely.unary_union(cutouts)) if cutouts else board
    layout_parts, project_parts = [], []
    for index, (ref, entry) in enumerate(trial["parts"].items()):
        symbol = entry.get("sym") or PASSIVE[ref.rstrip("0123456789")]
        nets = pins_of(entry, symbol)
        near = tuple((own, *target.split(".")) for own, target in entry.get("near", {}).items())
        pose = tuple(entry["at"]) if "at" in entry else None
        layout_parts.append(LayoutPart(
            ref, load_footprint(entry["fp"]).spec, nets, back=entry.get("back", False), pose=pose,
            near=near, gap_mm=entry.get("gap", trial.get("gap", 0.2)),
            rotations=tuple(entry.get("turns", (0.0, 90.0, 180.0, 270.0))),
            lane_mm=entry.get("lane", LANE_MM)))
        project_parts.append({
            "reference": ref, "symbol": symbol, "value": entry.get("val", ref),
            "footprint": entry["fp"], "mpn": entry.get("mpn", "trial"),
            "role": entry.get("role", "trial part"), "pins": nets,
            "schematic_at": [25.4 + 50.8 * (index % 7), 25.4 + 50.8 * (index // 7)],
            "board_at": [0, 0, 0],
            # Test pads and holes are drawn but never bought.
            "populated": "exclude_from_bom" not in load_footprint(
                entry["fp"]).source_file.read_text(encoding="utf-8"),
            "side": "back" if entry.get("back") else "front"})
    keep = [(Polygon(k["area"]), k.get("back")) for k in trial.get("keep_free", [])]
    supplies = trial.get("supplies", [])
    result = place_parts(layout_parts, region, supply_nets=supplies,
                         edge_mm=trial.get("part_edge", 0.5), keep_free=keep)
    for item in project_parts:
        item["board_at"] = result.poses[item["reference"]]
    report["near_mm"] = result.near_mm
    report["turned_away"] = [
        f"{a.reference}: at {a.rotation:g} degrees {a.then_mm} instead of {a.now_mm}"
        for a in turn_advice(layout_parts, result.poses, trial.get("widths", {}))]
    lap("placement")

    spec = NativeProjectSpec.model_validate({
        "project_id": trial["id"], "title": trial.get("title", trial["id"]),
        "user_request": "Trial board to test the tools; not a deliverable",
        "width_mm": width, "height_mm": height, "outline": trial.get("outline"),
        "profile": profile, "parts": project_parts,
        "driven_power_nets": trial.get("driven", []),
        "net_voltages": trial.get("voltages", {})})
    project = out / "project"
    schematic = prepare_native_project(spec, project, SYMBOLS)
    report["schematic_style"] = json.loads((project / "schematic-layout.json").read_text())["style"]
    report["circuit_findings"] = [
        f"{f['severity']} {f['rule']} {f['where']}"
        for f in json.loads((project / "netlist-rules.json").read_text(encoding="utf-8"))]
    lap("schematic")

    erc = out / "erc.json"
    kicad("sch", "erc", "--format", "json", "--severity-all", "-o", erc, schematic)
    report["erc"] = dict(Counter(
        f"{v['severity']} {v['type']}"
        for sheet in json.loads(erc.read_text(encoding="utf-8"))["sheets"]
        for v in sheet["violations"]))
    netlist = parse_board_netlist(export_kicad_netlist_xml(schematic).read_text(encoding="utf-8"))
    layout = ReviewedLayoutInput.model_validate({
        "width_mm": width, "height_mm": height, "placements": result.poses,
        "outline": trial.get("outline"),
        "part_flip": [p.reference for p in layout_parts if p.back],
        "labels": trial.get("labels", [])}).bind(netlist)
    layout = replace(layout, cutouts=tuple(
        BoardCutoutPolygon(tuple((x, y) for x, y, *_ in c.exterior.coords[:-1]))
        for c in cutouts))
    pcb = project / (trial["id"] + ".kicad_pcb")
    pcb.write_text(render_board_from_layout(netlist, layout, profile=profile), encoding="utf-8")
    report["virtual_before"] = dict(Counter(
        f.check for f in run_virtual_drc(layout, netlist, profile)
        if f.check != "pad_connectivity"))
    lap("board file")

    (out / "unrouted.kicad_pcb").write_bytes(pcb.read_bytes())
    routed = route(trial, pcb, layout, netlist, profile, out, report)
    lap("routing")
    ground = next((n.name for n in netlist.nets if n.name.split("/")[-1] == "GND"), None)
    if ground and "GND" in trial.get("pours", {"F.Cu": "GND"}).values():
        gap = profile.fab_spacing.minimum_copper_clearance_mm
        routed, report["heat_pad_vias"] = heat_pad_vias(
            routed, netlist, ground, via_mm=profile.geometry.routing_via_diameter_mm,
            drill_mm=profile.geometry.routing_via_drill_mm, clearance_mm=gap,
            hole_to_copper_mm=profile.fab_spacing.minimum_hole_to_copper_mm)
        stitched = stitch_ground(
            routed, netlist, ground, via_mm=profile.geometry.routing_via_diameter_mm,
            drill_mm=profile.geometry.routing_via_drill_mm, clearance_mm=gap,
            pour_gap_mm=max(0.2, gap), edge_mm=profile.fab_spacing.minimum_copper_to_edge_mm,
            hole_to_copper_mm=profile.fab_spacing.minimum_hole_to_copper_mm)
        routed = stitched.layout
        report["ground_vias_added"] = stitched.added
        report["empty_pockets"] = stitched.unreached
    # Labels come last: only now is it known where the vias are.
    spoken = [shapely.box(x - 0.45 * m * len(t), y - 0.75 * m, x + 0.45 * m * len(t), y + 0.75 * m)
              for t, (x, y), m in ((b["text"], b["at_mm"], b.get("size_mm", 1))
                                   for b in trial.get("labels", []))]
    holes = [ShapelyPoint(v.x, v.y).buffer(v.drill_mm / 2 + 0.1) for v in routed.vias]
    labels = place_labels(layout_parts, result.poses, region, extra_obstacles=[
        *((b, False) for b in spoken), *((h, back) for h in holes for back in (False, True))])
    report["hidden_labels"] = labels.hidden
    routed = replace(routed, hide_references=labels.hidden,
                     part_reference_at=tuple(labels.positions.items()))
    # Router names carry the sheet path ("/GND"); pour each ground area on every layer asked for.
    text = render_board_from_layout(netlist, routed, profile=profile)
    names = {n.name.split("/")[-1]: n.name for n in netlist.nets}
    asked_pours = trial.get("pours", {"F.Cu": "GND", "B.Cu": "GND"})
    pours = {layer: net for layer, net in asked_pours.items() if net in names}
    text, report["solid_ground_pads"] = join_chip_pads_solid(
        text, {names[n] for n in pours.values()})
    text = text.rstrip()[:-1] + "\n".join(
        zone(names[net], layer, width, height, profile) for layer, net in pours.items()) + "\n)\n"
    pcb.write_text(text, encoding="utf-8")
    drc = out / "drc.json"
    kicad("pcb", "drc", "--refill-zones", "--save-board", "--format", "json", "-o", drc, pcb)
    kicad("pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "-o", drc, pcb)
    found = json.loads(drc.read_text(encoding="utf-8"))
    report["drc"] = dict(Counter(f"{v['severity']} {v['type']}" for v in found["violations"]))
    report["unconnected"] = len(found["unconnected_items"])
    report["parity"] = dict(Counter(v["type"] for v in found["schematic_parity"]))
    report["our_rules"] = dict(Counter(
        f"{f['severity']} {f['rule']}"
        for f in board_geometry_report(pcb, project / "design-spec.json")["findings"]))
    lap("checks")
    (out / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    pictures(pcb, schematic, out, trial)
    return report


def zone(net: str, layer: str, width: float, height: float, profile: Any) -> str:
    gap = max(0.2, profile.fab_spacing.minimum_copper_clearance_mm)
    points = " ".join(f"(xy {x + 20:g} {y + 20:g})" for x, y in
                      ((0, 0), (width, 0), (width, height), (0, height)))
    return (f'  (zone (net "{net}") (layer "{layer}") (hatch edge 0.5) '
            f"(connect_pads (clearance {gap:g})) (min_thickness 0.2) "
            f"(fill yes (thermal_gap {gap:g}) (thermal_bridge_width 0.25)) "
            f"(polygon (pts {points})))")


def route(trial: dict[str, Any], pcb: Path, layout: Any, netlist: Any, profile: Any, out: Path,
          report: dict[str, Any]) -> Any:
    from pcbsmith.kicad.freerouting_production import (
        FreeroutingProductionConfig,
        required_clearance_mm,
        route_freerouting_production,
    )
    from pcbsmith.kicad.project_dependencies import native_project_hashes
    from pcbsmith.kicad.routing_candidate_transaction import (
        apply_declared_route_deltas,
        freeze_native_routing_inputs,
    )
    from pcbsmith.production_routing import _request
    from pcbsmith.routing_ir import RouteNetLayerConstraint

    config = FreeroutingProductionConfig.model_validate_json(
        (ROOT / ".pcbsmith/freerouting.json").read_bytes())
    payloads = {"design/" + n: (pcb.parent / n).read_bytes() for n in native_project_hashes(pcb)}
    roles: Any = {n: "board" if n.endswith(".kicad_pcb") else "schematic"
                  if n.endswith(".kicad_sch") else "evidence" for n in payloads}
    snapshot = freeze_native_routing_inputs(
        payloads=payloads, roles=roles, board_relative_path="design/" + pcb.name,
        schematic_relative_paths=tuple(n for n in payloads if n.endswith(".kicad_sch")),
        layout=layout, netlist=netlist, profile=profile)
    entry: Any = SimpleNamespace(saved_board_sha256=snapshot.identity.board_sha256,
                                 budget_profile_name="standard")
    names = {n.name.split("/")[-1]: n.name for n in netlist.nets}
    widths = {names[n]: w for n, w in trial.get("widths", {}).items()}
    # Inner layers are planes: tracks stay outside, vias may pass through.
    outer = () if trial.get("layers", 2) == 2 else (RouteNetLayerConstraint(
        constraint_id="outer-tracks",
        net_names=tuple(n.name for n in netlist.nets if len(n.nodes) > 1),
        allowed_layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), allow_vias=True,
        allowed_trace_layers=("F.Cu", "B.Cu")),)

    setup: dict[str, tuple[dict[str, float], bool]] = {}
    thin = profile.geometry.default_signal_trace_width_mm
    gap = required_clearance_mm(pcb.read_text(encoding="utf-8"), profile)
    poured = {names[n] for n in trial.get("pours", {"F.Cu": "GND", "B.Cu": "GND"}).values()
              if n in names}

    def attempt(name: str, changes: dict[str, float], escapes: bool) -> tuple[int, str, Any, Any]:
        """One router run: connections still open, name, the routed layout, the result."""
        setup[name] = changes, escapes
        request = _request(snapshot, layout, netlist, profile, entry, net_layer_constraints=outer,
                           net_widths={**widths, **changes})
        try:
            candidate = route_freerouting_production(
                board=pcb, layout=layout, request=request, profile=profile, work=out / name,
                config=config.model_copy(update={"pin_escapes": escapes}))
        except ValueError as refused:
            # For example a track below the factory's minimum. The other attempts still count.
            report.setdefault("refused", {})[name] = str(refused)
            return 9999, name, layout, None
        # Count with KiCad: with pin escapes on, the router reported "0 unrouted" while two
        # whole nets were missing from its output (t8-motor, 2026-12-22).
        seen = out / name / "import-drc.json"
        # Nets with a ground or supply area are joined by it afterwards.
        left = sum(not any(f"[{n}]" in item["items"][0]["description"] for n in poured)
                   for item in json.loads(seen.read_text(encoding="utf-8"))["unconnected_items"]
                   ) if seen.exists() else 9999
        done = apply_declared_route_deltas(
            request=request, candidate=candidate, source_layout=layout)
        if not done.segments:
            return 9999, name, done, candidate
        if 0 < left <= 6:
            ended = finish_connections(
                done, netlist, width_mm=thin, clearance_mm=gap, poured=poured,
                hole_to_copper_mm=profile.fab_spacing.minimum_hole_to_copper_mm,
                edge_mm=profile.fab_spacing.minimum_copper_to_edge_mm,
                via_mm=profile.geometry.routing_via_diameter_mm,
                drill_mm=profile.geometry.routing_via_drill_mm)
            if ended.added_mm:
                report.setdefault("finished", {})[name] = ended.added_mm
            if ended.redrawn:
                report.setdefault("redrawn", {})[name] = ended.redrawn
            done, left = ended.layout, len(ended.still_open)
        return left, name, done, candidate

    tries = [attempt("routing", {}, False)]
    if tries[0][0]:
        # What stayed open is mostly a wide track in front of narrow pins: let those nets
        # through narrow, then widen them again wherever there is room.
        log = (out / "routing/engine/stdout.log").read_text(encoding="utf-8")
        stuck = {n: thin for n in re.findall(r"Net '([^']+)' \(", log) if widths.get(n, 0) > thin}
        everything = {n: thin for n, w in widths.items() if w > thin}
        jobs = [("routing-narrow", stuck, False), ("routing-all-narrow", everything, False),
                ("routing-half", {n: round(max(thin, w / 2), 2) for n, w in widths.items()}, False)]
        if 0.75 * thin >= profile.geometry.minimum_trace_width_mm:
            jobs.append(("routing-escapes", stuck, True))
        with ThreadPoolExecutor(4) as pool:
            tries += pool.map(lambda job: attempt(*job), jobs)
    report["router_open"] = {name: count for count, name, _, _ in tries}
    asked = {n.name: widths.get(n.name, profile.geometry.default_signal_trace_width_mm)
             for n in netlist.nets}
    def judged(result: tuple[int, str, Any, Any]) -> tuple[float, float, Any]:
        """Open connections first, then the length left thinner than asked."""
        wide = widen_tracks(result[2], netlist, asked, clearance_mm=gap,
                            hole_to_copper_mm=profile.fab_spacing.minimum_hole_to_copper_mm,
                            edge_mm=profile.fab_spacing.minimum_copper_to_edge_mm)
        return result[0], sum(n.length_mm for n in wide.narrow), wide

    marks = [judged(t) for t in tries]
    best = min(range(len(tries)), key=lambda i: marks[i][:2])
    # Everything fits, but some power nets stayed thin: give them their width back, first
    # one at a time, then all of those together for which it worked.
    changes, escapes = setup[tries[best][1]]
    thin_mm: Counter[str] = Counter()
    for n in marks[best][2].narrow:
        thin_mm[n.net_name] += n.length_mm
    long = [n for n, mm in thin_mm.most_common(4) if mm > 5 and changes.get(n, 1e9) < asked[n]]
    if long and not tries[best][0]:
        def without(*nets: str) -> dict[str, float]:
            return {n: w for n, w in changes.items() if n not in nets}

        with ThreadPoolExecutor(4) as pool:
            single = list(pool.map(
                lambda k: attempt(f"routing-wide-{k}", without(long[k]), escapes),
                range(len(long))))
        tries += single
        worked = [n for n, t in zip(long, single, strict=True) if not t[0]]
        if len(worked) > 1:
            tries.append(attempt("routing-wide-all", without(*worked), escapes))
        report["router_open"] = {name: count for count, name, _, _ in tries}
        marks += [judged(t) for t in tries[len(marks):]]
        best = min(range(len(tries)), key=lambda i: marks[i][:2])
    _, name, _, candidate = tries[best]
    if candidate is None:
        raise ValueError(f"every routing attempt was refused: {report['refused']}")
    wider = marks[best][2]
    report["routing"] = f"{name}: {candidate.partial_status.value}"
    report["routing_trouble"] = [f"{f.kind.value}: {f.message}"[:300] for f in candidate.failures
                                 if "max_expansions" not in f.message]
    report["narrower_than_asked"] = [
        f"{n.net_name} {n.layer}: {n.length_mm} mm down to {n.narrowest_mm} of {n.asked_mm}"
        for n in wider.narrow]
    least = profile.geometry.minimum_trace_width_mm
    report["below_factory_minimum"] = sorted({
        f"{s.net_name} {s.width_mm}" for s in wider.layout.segments if s.width_mm < least - 1e-6})
    return wider.layout


def pictures(pcb: Path, schematic: Path, out: Path, trial: dict[str, Any]) -> None:
    import resvg_py

    def png(svg: Path, width: int) -> None:
        # resvg rejects sizes in millimetres.
        text = re.sub(r'(width|height)="([0-9.]+)mm"', r'\1="\2"',
                      svg.read_text(encoding="utf-8"), count=2)
        data = resvg_py.svg_to_bytes(svg_string=text, width=width,
                                     background="white")
        svg.with_suffix(".png").write_bytes(bytes(data))

    inner = [] if trial.get("layers", 2) == 2 else ["In1.Cu", "In2.Cu"]
    layers = ["F.Cu", *inner, "B.Cu"]
    for layer in layers:
        svg = out / f"copper-{layer.replace('.', '')}.svg"
        extra = ("F.Mask",) if layer == "F.Cu" else ("B.Mask",) if layer == "B.Cu" else ()
        kicad("pcb", "export", "svg", "--layers", ",".join((layer, *extra, "Edge.Cuts")),
              "--mode-single", "--page-size-mode", "2", "--exclude-drawing-sheet",
              "--drill-shape-opt", "2", "-o", svg, pcb)
        png(svg, 1500)
    for side in ("top", "bottom"):
        kicad("pcb", "render", "--side", side, "--width", 1500, "--height", 1100, "--quality",
              "basic", "--background", "opaque", "-o", out / f"view-{side}.png", pcb)
    kicad("sch", "export", "svg", "-o", out / "schematic", schematic)
    for svg in (out / "schematic").glob("*.svg"):
        png(svg, 2200)


def circle(cx: float, cy: float, radius: float, points: int = 72) -> list[list[float]]:
    shape = ShapelyPoint(cx, cy).buffer(radius, quad_segs=points // 4)
    return [[round(x, 3), round(y, 3)] for x, y in list(shape.exterior.coords)[:-1]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pictures-only", action="store_true")
    args = parser.parse_args()
    if args.pictures_only:
        project = args.output / "project"
        pictures(next(project.glob("*.kicad_pcb")), next(project.glob("*.kicad_sch")), args.output,
                 json.loads(args.trial.read_text(encoding="utf-8")))
        return 0
    args.output.mkdir(parents=True)
    report = build(args.trial, args.output)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
