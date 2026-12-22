"""One/two/four-layer Freerouting bridge, any outline; native validation stays mandatory."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from pcbsmith.kicad.board import BOARD_SHEET_ORIGIN_MM, BoardLayout, TrackSegment, ViaSpec, _mm
from pcbsmith.kicad.library import (
    QuotedString,
    SList,
    _atom,
    _children,
    parse_sexpr,
    serialize_sexpr,
)
from pcbsmith.kicad.placement_readback import extract_kicad_board_readback
from pcbsmith.kicad.routing_backend_registry import run_registered_freerouting_candidate
from pcbsmith.kicad.routing_evidence import inspect_kicad_drc_report
from pcbsmith.kicad.routing_external_adapters import (
    ExternalToolBinding,
    verify_external_tool_binding,
)
from pcbsmith.routing_ir import RouteCandidateResult, RouteRequest
from pcbsmith.rule_profiles import PcbRuleProfile
from pcbsmith.semantic_ir import SemanticIrModel

if TYPE_CHECKING:
    from shapely.geometry import Polygon
    from shapely.geometry.base import BaseGeometry


class FreeroutingProductionConfig(SemanticIrModel):
    backend: Literal["router:freerouting-v2.3.0"] = "router:freerouting-v2.3.0"
    binding: ExternalToolBinding
    java_executable: str
    kicad_python: str
    process_seconds: int = Field(gt=0, le=900)
    max_passes: int = Field(gt=0, le=100)
    # Lead every chip pin out to a via first. Helps dense chips, costs extra vias.
    pin_escapes: bool = Field(default=False, exclude_if=lambda value: not value)

    def preflight(self) -> None:
        verify_external_tool_binding(self.binding)
        for path in (self.java_executable, self.kicad_python):
            if not Path(path).is_file():
                raise ValueError("Freerouting native runtime is missing: " + path)


def _dsn_points(points: Iterable[tuple[float, ...]]) -> list[str]:
    o = BOARD_SHEET_ORIGIN_MM
    return [f"{v:.1f}" for x, y, *_ in points for v in ((x + o) * 1000, -(y + o) * 1000)]


def _is_hole(keepout: SList, layout: BoardLayout) -> bool:
    """True for the exported form of a board cutout, false for any other blocked area."""
    from shapely.geometry import Polygon

    for polygon in _children(keepout, "polygon"):
        values = [float(_atom(v)) / 1000 for v in polygon[3:]]
        o = BOARD_SHEET_ORIGIN_MM
        points = [(x - o, -y - o) for x, y in zip(values[::2], values[1::2], strict=True)]
        shape = Polygon(points)
        for cutout in layout.cutouts:
            hole = Polygon(cutout.points)
            if shape.symmetric_difference(hole).area < 0.05 * hole.area:
                return True
    return False


def _convex_pieces(area: BaseGeometry) -> list[Polygon]:
    """Split an area into few convex pieces: triangles, joined while they stay convex.

    Few pieces matter: with 200 triangles Freerouting's optimizer needed five minutes
    for a ring it had routed in twenty seconds.
    """
    import shapely
    from shapely.geometry import Polygon

    pieces = [
        g
        for g in shapely.constrained_delaunay_triangles(area).geoms
        if isinstance(g, Polygon) and g.area > 1e-4
    ]
    joined = True
    while joined:
        joined = False
        for i in range(len(pieces)):
            j = i + 1
            while j < len(pieces):
                both = pieces[i].union(pieces[j])
                if isinstance(both, Polygon) and both.convex_hull.area - both.area < 1e-3:
                    # The hull adds less than 0.001 mm2 and is certainly convex.
                    hull = both.convex_hull
                    assert isinstance(hull, Polygon)
                    pieces[i], joined = hull, True
                    del pieces[j]
                else:
                    j += 1
    return pieces


def _shaped_keepouts(
    layout: BoardLayout, edge_mm: float, clearance_mm: float, layers: tuple[str, ...]
) -> list[SList]:
    """Everything around and inside an odd outline that must stay free, as convex keepouts.

    Freerouting accepts an outline with inward corners but then leaves easy connections
    open (trial boards, 2026-12-22). It copes well with a rectangle and blocked areas.
    The areas start where the router's own clearance adds up to the edge distance.
    """
    import shapely
    from shapely.geometry import Polygon, box

    grow = max(edge_mm - clearance_mm, 0.0) + 0.01
    blocked: list[BaseGeometry] = [
        Polygon(c.points).buffer(grow, join_style="mitre") for c in layout.cutouts
    ]
    if layout.outline is not None:
        allowed = Polygon(layout.outline).buffer(-grow, join_style="mitre")
        if allowed.is_empty or not isinstance(allowed, Polygon):
            raise ValueError(
                "the edge distance cuts this outline into separate routing areas; "
                "widen the narrow place of the board"
            )
        x0, y0, x1, y1 = Polygon(layout.outline).bounds
        blocked.append(box(x0 - 1, y0 - 1, x1 + 1, y1 + 1).difference(allowed))
    # Curves are drawn with many short edges; 5 um keeps them exact enough and fast.
    area = shapely.unary_union(blocked).simplify(0.005)
    pieces = _convex_pieces(area)
    return [
        [
            "keepout",
            QuotedString(f"shape-{index}-{layer}"),
            ["polygon", layer, "0", *_dsn_points(piece.exterior.coords)],
        ]
        for index, piece in enumerate(pieces)
        for layer in layers
    ]


# A wide track may narrow to enter a pad, but only this close to that pad (guide: keep
# neck-downs short). Beyond it a narrow piece would silently replace the wide track.
NECK_REACH_MM = 3.0
# Freerouting draws its pin escapes at three quarters of the net's width, and longer.
ESCAPE_REACH_MM = 6.0
ESCAPE_WIDTH_SHARE = 0.749


def required_clearance_mm(board_text: str, profile: PcbRuleProfile) -> float:
    """The gap the router must keep so KiCad's other distance rules hold as well.

    Freerouting knows one gap between copper. KiCad also checks copper to drilled holes,
    and some library parts ask for a larger gap of their own (trial boards, 2026-12-22).
    """
    geometry, spacing = profile.geometry, profile.fab_spacing
    ring = (geometry.routing_via_diameter_mm - geometry.routing_via_drill_mm) / 2
    parts = _children(parse_sexpr(board_text), "footprint")
    own = [float(_atom(node[1])) for part in parts for node in _children(part, "clearance")]
    wanted = max(spacing.minimum_hole_to_copper_mm - ring, *own, 0.0)
    if wanted <= spacing.minimum_copper_clearance_mm:
        return spacing.minimum_copper_clearance_mm
    # Asking for more than the pins of a chip leave between them blocks every pin.
    # The router's own neck-down is 0.2 um wider than the pad; KiCad forgives 0.5 um.
    narrowest = min((_narrowest_pad_gap(part) for part in parts), default=math.inf) - 0.0004
    return max(spacing.minimum_copper_clearance_mm, round(min(wanted, narrowest), 4))


def _narrowest_pad_gap(part: SList) -> float:
    """Smallest gap between two pads of one part that belong to different nets."""
    from shapely.affinity import rotate, translate
    from shapely.geometry import box

    place = [float(_atom(v)) for v in _children(part, "at")[0][1:]]
    turn = place[2] if len(place) > 2 else 0.0
    shapes: list[tuple[str, BaseGeometry]] = []
    for pad in _children(part, "pad"):
        if _atom(pad[2]) == "np_thru_hole":
            continue
        at = [float(_atom(v)) for v in _children(pad, "at")[0][1:]]
        w, h = (float(_atom(v)) / 2 for v in _children(pad, "size")[0][1:3])
        angle = (at[2] if len(at) > 2 else 0.0) - turn
        shape = translate(rotate(box(-w, -h, w, h), -angle, origin=(0, 0)), at[0], at[1])
        net = _children(pad, "net")
        shapes.append((_atom(net[0][-1]) if net else f"~{len(shapes)}", shape))
    return min(
        (
            a.distance(b)
            for i, (one, a) in enumerate(shapes)
            for two, b in shapes[i + 1 :]
            if one != two and not a.intersects(b)
        ),
        default=math.inf,
    )


def _pads_by_net(tree: SList) -> dict[str, list[tuple[float, float, float]]]:
    """Centre and half diagonal of every component pad, per net, in board coordinates."""
    from pcbsmith.kicad.library import rotate_offset

    result: dict[str, list[tuple[float, float, float]]] = {}
    for part in _children(tree, "footprint"):
        place = [float(_atom(v)) for v in _children(part, "at")[0][1:]]
        for pad in _children(part, "pad"):
            net = _children(pad, "net")
            if not net:
                continue
            at = [float(_atom(v)) for v in _children(pad, "at")[0][1:3]]
            size = [float(_atom(v)) for v in _children(pad, "size")[0][1:3]]
            dx, dy = rotate_offset(at[0], at[1], place[2] if len(place) > 2 else 0.0)
            o = BOARD_SHEET_ORIGIN_MM
            result.setdefault(_atom(net[0][-1]), []).append(
                (place[0] + dx - o, place[1] + dy - o, math.hypot(*size) / 2)
            )
    return result


def constrain_freerouting_dsn(
    payload: str,
    layout: BoardLayout,
    request: RouteRequest,
    edge_mm: float,
    *,
    clearance_mm: float = 0.0,
) -> bytes:
    from pcbsmith.copper_layers import ordered_copper_layers

    copper_layers = ordered_copper_layers(request.allowed_layers)
    single = copper_layers == ("F.Cu",)
    if (single and request.via_technologies) or (
        not single
        and (
            len(request.via_technologies) != 1
            or request.via_technologies[0].start_layer != "F.Cu"
            or request.via_technologies[0].end_layer != "B.Cu"
        )
    ):
        raise ValueError(
            "Freerouting requires no vias for F.Cu and one through-via technology otherwise"
        )
    if layout.zones or layout.segments:
        raise ValueError("production DSN translation requires an unrouted board")
    # SPECCTRA's quote declaration contains a bare quote, unlike KiCad S-expressions.
    tree = parse_sexpr(payload.replace('(string_quote ")', "(string_quote double_quote)"))
    if _atom(_children(tree, "unit")[0][1]) != "um":
        raise ValueError("DSN unit must be micrometres")
    structure = _children(tree, "structure")[0]
    source_layers = tuple(_atom(n[1]) for n in _children(structure, "layer"))
    expected_source = ("F.Cu", "B.Cu") if single else copper_layers
    allowed_source_stacks = (("F.Cu",), expected_source) if single else (expected_source,)
    if source_layers not in allowed_source_stacks:
        raise ValueError("DSN copper layers differ from physical stack order")
    structure[:] = [
        n
        for n in structure
        if not isinstance(n, list)
        or not n
        or _atom(n[0]) != "layer"
        or _atom(n[1]) in request.allowed_layers
    ]
    if {_atom(n[1]) for n in _children(structure, "layer")} != set(request.allowed_layers):
        raise ValueError("DSN requested copper layers missing")
    if tuple(_atom(n[1]) for n in _children(structure, "layer")) != copper_layers:
        raise ValueError("DSN copper layers differ from physical stack order")
    old_vias = {_atom(v) for n in _children(structure, "via") for v in n[1:]}
    structure[:] = [
        n for n in structure if not isinstance(n, list) or not n or _atom(n[0]) != "via"
    ]
    if single:
        # Freerouting 2.3.0 dereferences a net class's via rule even when vias
        # are disabled. Keep an inert, one-layer padstack to initialize that
        # rule; it is not a requested/manufacturable via technology. The DSN
        # has one copper layer, routing explicitly disables vias, and native
        # import still rejects every via or non-front copper object.
        via_name = "PCBSMITH_NoVia_Compatibility"
        library = _children(tree, "library")[0]
        library[:] = [
            n
            for n in library
            if not isinstance(n, list)
            or not n
            or n[0] != "padstack"
            or _atom(n[1]) not in old_vias | {via_name}
        ]
        library.append(
            [
                "padstack",
                QuotedString(via_name),
                ["shape", ["circle", "F.Cu", "600"]],
                ["attach", "off"],
            ]
        )
        structure.append(["via", QuotedString(via_name)])
        settings = _children(structure, "autoroute_settings")
        if len(settings) > 1:
            raise ValueError("DSN has ambiguous autoroute settings")
        if not settings:
            structure.append(["autoroute_settings"])
        settings_node = _children(structure, "autoroute_settings")[0]
        settings_node[:] = [
            n for n in settings_node if not isinstance(n, list) or not n or n[0] != "vias"
        ]
        settings_node.append(["vias", "off"])
    else:
        technology = request.via_technologies[0]
        diameter, drill = technology.diameter_mm * 1000, technology.drill_mm * 1000
        via_name = f"Via[0-{len(copper_layers) - 1}]_{diameter:g}:{drill:g}_um"
        library = _children(tree, "library")[0]
        library[:] = [
            n
            for n in library
            if not isinstance(n, list) or not n or n[0] != "padstack" or _atom(n[1]) not in old_vias
        ]
        via_shapes: list[SList] = [
            ["shape", ["circle", name, str(diameter)]] for name in copper_layers
        ]
        library.append(
            [
                "padstack",
                QuotedString(via_name),
                *via_shapes,
                ["attach", "off"],
            ]
        )
        structure.append(["via", QuotedString(via_name)])

    def via_choices(node: Any) -> None:
        if not isinstance(node, list):
            return
        if node and node[0] == "use_via":
            node[1:] = [QuotedString(via_name)]
        for n in node:
            if isinstance(n, list):
                via_choices(n)

    via_choices(tree)

    widths = {name: c.preferred_width_mm for c in request.width_constraints for name in c.net_names}
    clearance = max(
        clearance_mm, *(c.minimum_clearance_mm for c in request.clearance_constraints)
    )
    # A conservative centreline keep-in includes the largest trace radius.
    inset = (
        edge_mm + max([*widths.values(), *(v.diameter_mm for v in request.via_technologies)]) / 2
    )
    o = BOARD_SHEET_ORIGIN_MM
    boundary = _children(structure, "boundary")[0]
    x0, x1 = (o + inset) * 1000, (o + layout.width_mm - inset) * 1000
    y0, y1 = -(o + inset) * 1000, -(o + layout.height_mm - inset) * 1000
    boundary[:] = ["boundary", ["rect", "pcb", str(x0), str(y1), str(x1), str(y0)]]
    if layout.outline is not None or layout.cutouts:
        # KiCad exports board holes as nameless keepouts at their bare edge; ours replace them.
        structure[:] = [
            n
            for n in structure
            if not (isinstance(n, list) and n and _atom(n[0]) == "keepout" and _is_hole(n, layout))
        ]
        structure.extend(_shaped_keepouts(layout, edge_mm, clearance, copper_layers))

    def gaps(node: Any) -> None:
        if isinstance(node, list):
            if node and _atom(node[0]) == "clearance":
                node[1] = str(clearance * 1000)
            for child in node:
                gaps(child)

    gaps(tree)
    # Pin escapes ignore the net classes and take the board-wide default width.
    for rule in _children(structure, "rule"):
        for width in _children(rule, "width"):
            width[1] = str(min(widths.values()) * 1000)
    # Each exported class must carry exactly the requested width for its nets.
    network = _children(tree, "network")[0]
    restrictions = {n: c for c in request.net_layer_constraints for n in c.net_names}
    if restrictions:
        if _children(network, "class_class"):
            raise ValueError("per-net restrictions cannot split DSN class-pair rules")
        expanded = []
        for cls in _children(network, "class"):
            nets = [_atom(n) for n in cls[2:] if not isinstance(n, list)]
            groups: dict[tuple[Any, ...], list[str]] = {}
            for name in nets:
                restriction = restrictions.get(name)
                key = (
                    widths.get(name),
                    restriction.allowed_layers if restriction else request.allowed_layers,
                    restriction.effective_trace_layers if restriction else request.allowed_layers,
                    restriction.allow_vias if restriction else True,
                )
                groups.setdefault(key, []).append(name)
            if len(groups) <= 1:
                expanded.append(cls)
                continue
            for names in groups.values():
                suffix = hashlib.sha256(json.dumps(sorted(names)).encode()).hexdigest()[:16]
                expanded.append(
                    [
                        "class",
                        QuotedString(_atom(cls[1]) + "__pcbsmith_" + suffix),
                        *(QuotedString(n) for n in names),
                        *(deepcopy(n) for n in cls[2:] if isinstance(n, list)),
                    ]
                )
        network[:] = [n for n in network if not (isinstance(n, list) and n and n[0] == "class")]
        for restriction in restrictions.values():
            if restriction.allow_vias:
                continue
            if len(restriction.effective_trace_layers) != 1:
                raise ValueError("Freerouting no-via nets must select exactly one copper layer")
            layer = restriction.effective_trace_layers[0]
            no_via_name = "PCBSMITH_NoVia_" + layer
            compatibility_stack: list[Any] = [
                "padstack",
                QuotedString(no_via_name),
                ["shape", ["circle", QuotedString(layer), "600"]],
                ["attach", "off"],
            ]
            existing = [n for n in _children(library, "padstack") if _atom(n[1]) == no_via_name]
            if existing and existing != [compatibility_stack]:
                raise ValueError("reserved no-via padstack conflicts with DSN input")
            if not existing:
                # Same inert one-layer compatibility padstack used by the
                # front-only bridge. It cannot span copper faces. Post-import
                # validation still rejects every actual via on this net.
                library.append(compatibility_stack)
            via_node = _children(structure, "via")[0]
            if no_via_name not in {_atom(n) for n in via_node[1:]}:
                via_node.append(QuotedString(no_via_name))
        network.extend(expanded)
    covered: set[str] = set()
    for cls in _children(network, "class"):
        if single:
            circuits = _children(cls, "circuit")
            if not circuits:
                cls.append(["circuit", ["use_via", QuotedString(via_name)]])
            elif not any(_children(circuit, "use_via") for circuit in circuits):
                circuits[0].append(["use_via", QuotedString(via_name)])
        nets = [_atom(n) for n in cls[2:] if not isinstance(n, list)]
        chosen = {widths[n] for n in nets if n in widths}
        if not chosen:
            continue
        if len(chosen) != 1:
            raise ValueError("DSN class mixes distinct requested widths")
        if covered.intersection(n for n in nets if n in widths):
            raise ValueError("DSN assigns a requested net to multiple classes")
        covered.update(n for n in nets if n in widths)
        if restrictions and len(_children(cls, "rule")) != 1:
            raise ValueError("per-net DSN classes require one unambiguous rule scope")
        rule = _children(cls, "rule")[0]
        rule[:] = [
            "rule",
            ["width", str(chosen.pop() * 1000)],
            ["clearance", str(clearance * 1000)],
        ]
        policies = [restrictions[n] for n in nets if n in restrictions]
        if policies:
            policy = policies[0]
            if _children(cls, "layer_rule"):
                raise ValueError("per-net restrictions cannot override DSN layer-specific rules")
            circuits = _children(cls, "circuit")
            if not circuits:
                cls.append(["circuit"])
                circuits = _children(cls, "circuit")
            for circuit in circuits:
                circuit[:] = [
                    n
                    for n in circuit
                    if not (isinstance(n, list) and n and n[0] in {"use_layer", "use_via"})
                ]
            circuits[0].append(
                ["use_layer", *(QuotedString(v) for v in policy.effective_trace_layers)]
            )
            cls[:] = [n for n in cls if not (isinstance(n, list) and n and n[0] == "via_rule")]
            if policy.allow_vias:
                circuits[0].append(["use_via", QuotedString(via_name)])
            else:
                circuits[0].append(
                    ["use_via", QuotedString("PCBSMITH_NoVia_" + policy.effective_trace_layers[0])]
                )
        elif restrictions:
            # An empty named rule must never become the default for other nets.
            circuits = _children(cls, "circuit")
            if not circuits:
                cls.append(["circuit", ["use_via", QuotedString(via_name)]])
            elif not any(_children(c, "use_via") for c in circuits):
                circuits[0].append(["use_via", QuotedString(via_name)])
    if covered != set(widths):
        raise ValueError("DSN classes omit requested nets")
    return (
        serialize_sexpr(tree).replace("(string_quote double_quote)", '(string_quote ")') + "\n"
    ).encode()


def constrain_single_sided_dsn(
    payload: str, layout: BoardLayout, request: RouteRequest, edge_mm: float
) -> bytes:
    """Compatibility entry point retaining the strict front-only contract."""
    if request.allowed_layers != ("F.Cu",) or request.via_technologies:
        raise ValueError("single-sided routing requires F.Cu only and no vias")
    return constrain_freerouting_dsn(payload, layout, request, edge_mm)


def normalize_serialized_route_segments(tracks: list[TrackSegment]) -> tuple[TrackSegment, ...]:
    """Drop collapsed edges only when their serialized copper is exactly redundant.

    The native writer rounds board coordinates to micrometres. A shorter SES edge
    can therefore become a zero-length track. Its circular copper must be fully
    covered by a retained same-net/layer stadium before it can be omitted.
    """

    def point(x: float, y: float) -> tuple[float, float]:
        return (float(_mm(x + BOARD_SHEET_ORIGIN_MM)), float(_mm(y + BOARD_SHEET_ORIGIN_MM)))

    geometry = [(t, point(t.x1, t.y1), point(t.x2, t.y2)) for t in tracks]
    retained = [(t, a, b) for t, a, b in geometry if a != b]
    for track, start, end in geometry:
        if start != end:
            continue
        covered = False
        for other, a, b in retained:
            if other.net_name != track.net_name or other.layer != track.layer:
                continue
            dx, dy = b[0] - a[0], b[1] - a[1]
            fraction = max(
                0.0,
                min(1.0, ((start[0] - a[0]) * dx + (start[1] - a[1]) * dy) / (dx * dx + dy * dy)),
            )
            distance = math.hypot(start[0] - a[0] - fraction * dx, start[1] - a[1] - fraction * dy)
            if distance + float(_mm(track.width_mm)) / 2 <= float(_mm(other.width_mm)) / 2:
                covered = True
                break
        if not covered:
            raise ValueError("SES edge collapses at native precision without redundant copper")
    return tuple(t for t, _, _ in retained)


def read_single_sided_routes(
    board: Path, source: Path, layout: BoardLayout, request: RouteRequest,
    *,
    pin_escapes: bool = False,
) -> BoardLayout:
    from pcbsmith.production_routing import native_save_readback_matches

    if len(request.allowed_layers) == 4:
        from pcbsmith.copper_layers import ordered_copper_layers
        from pcbsmith.kicad.copper_layers import saved_copper_layers

        for path in (source, board):
            if saved_copper_layers(parse_sexpr(path.read_text(encoding="utf-8"))) != (
                ordered_copper_layers(request.allowed_layers)
            ):
                raise ValueError("SES copper stack differs from the routing request")
    old = extract_kicad_board_readback(source.read_text(encoding="utf-8"))
    new = extract_kicad_board_readback(board.read_text(encoding="utf-8"))
    if new.zones or (new.vias and not request.via_technologies):
        raise ValueError("SES import added forbidden vias or zones")
    if not native_save_readback_matches(old, new.model_copy(update={"segments": (), "vias": ()})):
        raise ValueError("SES import changed immutable native placement or dependencies")
    tree = parse_sexpr(board.read_text(encoding="utf-8"))
    nets = {_atom(n[1]): _atom(n[2]) for n in _children(tree, "net") if len(n) > 2}
    widths = {name: c.preferred_width_mm for c in request.width_constraints for name in c.net_names}
    minimums = {name: c.minimum_width_mm for c in request.width_constraints for name in c.net_names}
    pads = _pads_by_net(tree)
    reach = ESCAPE_REACH_MM if pin_escapes else NECK_REACH_MM
    thinnest = ESCAPE_WIDTH_SHARE if pin_escapes else 1.0
    tracks = []
    restrictions = {n: c for c in request.net_layer_constraints for n in c.net_names}

    def enters_pad(net: str, points: Iterable[tuple[float, float]]) -> bool:
        ends = tuple(points)
        return any(
            all(math.hypot(x - px, y - py) <= half + reach for x, y in ends)
            for px, py, half in pads.get(net, ())
        )

    def coordinate(value: Any) -> float:
        return float(Decimal(_atom(value)) - Decimal(str(BOARD_SHEET_ORIGIN_MM)))

    for seg in _children(tree, "segment"):
        start, end = _children(seg, "start")[0], _children(seg, "end")[0]
        net = _atom(_children(seg, "net")[0][1])
        net = nets.get(net, net)
        layer = _atom(_children(seg, "layer")[0][1])
        width = float(_atom(_children(seg, "width")[0][1]))
        ends = tuple((coordinate(p[1]), coordinate(p[2])) for p in (start, end))
        if (
            layer not in request.allowed_layers
            or net not in widths
            or width + 0.000001 < minimums[net] * thinnest
            or (width + 0.000001 < widths[net] and not enters_pad(net, ends))
        ):
            raise ValueError("SES route violates layer or requested minimum width")
        if net in restrictions and layer not in restrictions[net].effective_trace_layers:
            raise ValueError(f"SES route violates per-net layer constraint: {net} on {layer}")
        tracks.append(
            TrackSegment(
                coordinate(start[1]),
                coordinate(start[2]),
                coordinate(end[1]),
                coordinate(end[2]),
                layer,
                net,
                width,
            )
        )
    if not tracks:
        raise ValueError("SES import contains no tracks")
    vias = []
    for via in _children(tree, "via"):
        technology = request.via_technologies[0]
        layers = tuple(_atom(v) for v in _children(via, "layers")[0][1:])
        size = float(_atom(_children(via, "size")[0][1]))
        drill = float(_atom(_children(via, "drill")[0][1]))
        net = _atom(_children(via, "net")[0][1])
        net = nets.get(net, net)
        if (
            layers != ("F.Cu", "B.Cu")
            or net not in widths
            or abs(size - technology.diameter_mm) > 0.000001
            or abs(drill - technology.drill_mm) > 0.000001
        ):
            raise ValueError("SES via violates the declared through-via technology")
        if net in restrictions and (
            not restrictions[net].allow_vias
            or not set(request.allowed_layers).issubset(restrictions[net].allowed_layers)
        ):
            raise ValueError(f"SES via violates per-net layer/via constraint: {net}")
        at = _children(via, "at")[0]
        vias.append(ViaSpec(coordinate(at[1]), coordinate(at[2]), net, size, drill))
    return replace(layout, segments=normalize_serialized_route_segments(tracks), vias=tuple(vias))


def route_freerouting_production(
    *,
    board: Path,
    layout: BoardLayout,
    request: RouteRequest,
    profile: PcbRuleProfile,
    config: FreeroutingProductionConfig,
    work: Path,
) -> RouteCandidateResult:
    from pcbsmith.board_job import require_library_worker
    from pcbsmith.production_generators import generate_nonmutating_kicad_drc

    require_library_worker()
    config.preflight()
    bridge = Path(__file__).resolve().parents[3] / "tools/kicad_dsn_ses_bridge.py"
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    widths = {n: c.preferred_width_mm for c in request.width_constraints for n in c.net_names}
    rules = work / "widths.json"
    rules.write_text(json.dumps(widths))

    def native(args: list[Any], label: str) -> None:
        completed = subprocess.run(
            [config.kicad_python, str(bridge), *map(str, args)],
            capture_output=True,
            timeout=90,
            check=False,
        )
        (work / (label + ".stdout.log")).write_bytes(completed.stdout)
        (work / (label + ".stderr.log")).write_bytes(completed.stderr)
        if completed.returncode:
            raise RuntimeError(label + " failed: " + completed.stderr.decode(errors="replace"))

    raw = work / "export.dsn"
    native(
        [
            "export",
            board.resolve(),
            raw,
            "--width-rules-json",
            rules,
            "--clearance-mm",
            profile.fab_spacing.minimum_copper_clearance_mm,
        ],
        "export",
    )
    dsn = constrain_freerouting_dsn(
        raw.read_text(),
        layout,
        request,
        profile.fab_spacing.minimum_copper_to_edge_mm,
        clearance_mm=required_clearance_mm(board.read_text(encoding="utf-8"), profile),
    )
    checked = False

    def importer(ses: Path) -> BoardLayout:
        nonlocal checked
        imported = work / "imported.kicad_pcb"
        native(["import", board.resolve(), ses, imported], "import")
        # The native checker needs the retained source project's schematic and rules.
        from pcbsmith.kicad.project_dependencies import native_project_hashes

        for relative in native_project_hashes(board):
            if relative == board.name:
                continue
            target = work / relative
            if Path(relative).stem == board.stem:
                target = target.with_name("imported" + target.suffix)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((board.parent / relative).read_bytes())
        # Escapes come back thinner than asked; the caller widens them again
        # (pcbsmith.track_widening) and must refuse what stays below the minimum.
        result = read_single_sided_routes(
            imported, board, layout, request, pin_escapes=config.pin_escapes
        )
        (work / "neck-downs.json").write_text(
            json.dumps(
                {
                    "reach_mm": ESCAPE_REACH_MM if config.pin_escapes else NECK_REACH_MM,
                    "narrower_than_asked": [
                        {
                            "net": s.net_name,
                            "layer": s.layer,
                            "from_mm": [s.x1, s.y1],
                            "to_mm": [s.x2, s.y2],
                            "width_mm": s.width_mm,
                            "asked_mm": widths[s.net_name],
                        }
                        for s in result.segments
                        if s.width_mm + 0.000001 < widths[s.net_name]
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (work / "serialized-segment-normalization.json").write_text(
            json.dumps(
                {
                    "policy": "drop-only-fully-covered-native-collapsed-edges-v1",
                    "imported_board_sha256": hashlib.sha256(imported.read_bytes()).hexdigest(),
                    "imported_segments": len(
                        _children(parse_sexpr(imported.read_text(encoding="utf-8")), "segment")
                    ),
                    "retained_segments": len(result.segments),
                    "native_copper_preserved": True,
                    "native_checks_still_required": True,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        report = work / "import-drc.json"
        generate_nonmutating_kicad_drc(imported, report)
        checked = inspect_kicad_drc_report(report).clean
        return result

    return run_registered_freerouting_candidate(
        registration_id=config.backend,
        request=request,
        source_layout=layout,
        candidate_directory=work,
        binding=config.binding,
        dsn_payload=dsn,
        ses_importer=importer,
        java_executable=config.java_executable,
        completion_verifier=lambda: checked,
        pin_escapes=config.pin_escapes,
    )
