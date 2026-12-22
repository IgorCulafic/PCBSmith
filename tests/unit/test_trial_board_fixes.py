"""Faults found by building and looking at trial boards (2026-12-22), each kept fixed."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from pcbsmith.assisted_layout import (
    LayoutPart,
    board_to_local,
    escape_lanes,
    local_to_board,
    outline_of,
    place_labels,
    place_parts,
)
from pcbsmith.ground_stitching import stitch_ground
from pcbsmith.kicad.board import (
    BoardComponent,
    BoardLayout,
    BoardNet,
    BoardNetlist,
    TrackSegment,
    render_board_from_layout,
)
from pcbsmith.kicad.board_region import BoardCutoutPolygon
from pcbsmith.kicad.freerouting_production import (
    _narrowest_pad_gap,
    _shaped_keepouts,
    required_clearance_mm,
)
from pcbsmith.kicad.library import _atom, _children, load_footprint, parse_sexpr, rotate_offset
from pcbsmith.kicad.placement_readback import extract_kicad_board_readback
from pcbsmith.kicad.pour_connections import join_chip_pads_solid
from pcbsmith.production_routing import native_save_readback_matches
from pcbsmith.rule_profiles import DEFAULT_PCB_RULE_PROFILE
from pcbsmith.track_widening import widen_tracks

CHIP = "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"
SOT = "Package_TO_SOT_SMD:SOT-23"
RES = "Resistor_SMD:R_0603_1608Metric"
LED = "LED_SMD:LED_0805_2012Metric"


def _part(ref: str, footprint: str) -> BoardComponent:
    return BoardComponent(ref, ref, footprint, f"/{ref}")


def _board(
    parts: dict[str, tuple[str, tuple[float, float, float]]],
    nets: dict[str, tuple[tuple[str, str], ...]],
    *,
    back: tuple[str, ...] = (),
    size: tuple[float, float] = (30.0, 20.0),
    segments: tuple[TrackSegment, ...] = (),
) -> tuple[BoardLayout, BoardNetlist]:
    components = {ref: _part(ref, fp) for ref, (fp, _) in parts.items()}
    layout = BoardLayout(
        placements=tuple((components[r], at[0]) for r, (_, at) in parts.items()),
        segments=segments, vias=(), width_mm=size[0], height_mm=size[1],
        part_y_mm=tuple((r, at[1]) for r, (_, at) in parts.items()),
        part_rotation=tuple((r, at[2]) for r, (_, at) in parts.items()),
        part_flip=back)
    return layout, BoardNetlist(
        tuple(components.values()), tuple(BoardNet(n, nodes) for n, nodes in nets.items()))


@pytest.mark.parametrize("angle", [0.0, 30.0, 90.0, 270.0])
@pytest.mark.parametrize("footprint", [SOT, CHIP])
def test_back_side_part_states_the_angle_kicad_and_assembly_machines_use(footprint, angle):
    """Every back part used to claim an angle 180 degrees off; its copper was right."""
    layout, netlist = _board({"U1": (footprint, (15, 10, angle))}, {}, back=("U1",))
    part = _children(parse_sexpr(render_board_from_layout(netlist, layout)), "footprint")[0]
    place = [float(_atom(v)) for v in _children(part, "at")[0][1:]]
    stated = place[2] if len(place) > 2 else 0.0
    assert stated == pytest.approx((angle + 180) % 360)
    spec = load_footprint(footprint).spec
    for pad, node in zip(spec.pads, _children(part, "pad"), strict=True):
        x, y = (float(_atom(v)) for v in _children(node, "at")[0][1:3])
        # KiCad stores a back part mirrored top to bottom.
        assert (x, y) == pytest.approx((pad.x_mm, -pad.y_mm))
        dx, dy = rotate_offset(x, y, stated)
        want = local_to_board((pad.x_mm, pad.y_mm), (15, 10, angle), True)
        assert (place[0] - 20 + dx, place[1] - 20 + dy) == pytest.approx(want, abs=1e-6)


def test_board_and_local_coordinates_are_inverse_on_both_sides():
    for back in (False, True):
        for angle in (0.0, 35.0, 90.0):
            there = local_to_board((1.2, -0.7), (5, 6, angle), back)
            assert board_to_local(there, (5, 6, angle), back) == pytest.approx((1.2, -0.7))


def test_saved_board_may_round_inside_a_part_but_not_move_it():
    layout, netlist = _board({"D1": (LED, (15, 10, 45.0))}, {"/A": (("D1", "1"),)})
    text = render_board_from_layout(netlist, layout)
    before = extract_kicad_board_readback(text)
    assert "(at -0.9375 0 45)" in text
    rounded = text.replace("(at -0.9375 0 45)", "(at -0.937501 0.000001 45)")
    assert native_save_readback_matches(before, extract_kicad_board_readback(rounded))
    pad, part = ("(at -0.9375 0 45)", "(at -0.94 0 45)"), ("(at 35 30 45)", "(at 35.001 30 45)")
    for old, new in (pad, part):
        assert old in text
        moved = extract_kicad_board_readback(text.replace(old, new))
        assert not native_save_readback_matches(before, moved)


def test_router_is_told_every_area_outside_a_shaped_board_and_its_holes():
    outline = ((0, 0), (40, 0), (40, 15), (15, 15), (15, 30), (0, 30))
    hole = BoardCutoutPolygon(((5, 5), (9, 5), (9, 9), (5, 9)))
    layout = BoardLayout((), (), (), 40, 30, outline=outline, cutouts=(hole,))
    areas = []
    for node in _shaped_keepouts(layout, 0.3, 0.15, ("F.Cu",)):
        values = [float(v) / 1000 for v in _children(node, "polygon")[0][3:]]
        area = Polygon([(x - 20, -y - 20) for x, y in zip(values[::2], values[1::2], strict=True)])
        # Inward corners in one polygon made the router give up on easy connections.
        assert area.area == pytest.approx(area.convex_hull.area, rel=1e-3)
        areas.append(area)
    blocked = shapely.unary_union(areas)
    assert blocked.contains(Point(30, 25)) and blocked.contains(Point(7, 7))
    assert not blocked.intersects(Polygon(outline).buffer(-0.5).difference(box(4.5, 4.5, 9.5, 9.5)))


def test_router_gap_covers_holes_but_never_blocks_the_pins_of_a_chip():
    layout, netlist = _board(
        {"U1": (CHIP, (15, 10, 0))}, {f"/N{i}": (("U1", str(i)),) for i in range(1, 15)})
    text = render_board_from_layout(netlist, layout)
    part = _children(parse_sexpr(text), "footprint")[0]
    assert _narrowest_pad_gap(part) == pytest.approx(0.67)
    base = DEFAULT_PCB_RULE_PROFILE

    def gap(hole: float) -> float:
        spacing = base.fab_spacing.model_copy(update={
            "minimum_copper_clearance_mm": 0.15, "minimum_hole_to_copper_mm": hole})
        geometry = base.geometry.model_copy(update={
            "routing_via_diameter_mm": 0.4, "routing_via_drill_mm": 0.2})
        return required_clearance_mm(
            text, base.model_copy(update={"fab_spacing": spacing, "geometry": geometry}))

    assert gap(0.2) == pytest.approx(0.15)
    assert gap(0.4) == pytest.approx(0.3)
    assert 0.66 < gap(2.0) < 0.67


def test_wide_track_gets_its_width_back_and_the_tight_spot_is_reported():
    # A 1 mm track between two pads 1.15 mm apart: thin there, full width elsewhere.
    layout, netlist = _board(
        {"R1": (RES, (15, 8.2, 90)), "R2": (RES, (15, 11.8, 90))},
        {"/A": (("R1", "1"), ("R1", "2")), "/B": (("R2", "1"), ("R2", "2"))},
        segments=(TrackSegment(2, 10, 28, 10, "F.Cu", "/P", 0.2),))
    result = widen_tracks(layout, netlist, {"/P": 1.0}, clearance_mm=0.2,
                          hole_to_copper_mm=0.2, edge_mm=0.3)
    widths = {s.width_mm for s in result.layout.segments}
    assert max(widths) == pytest.approx(1.0) and min(widths) < 1.0
    assert sum(math.hypot(s.x2 - s.x1, s.y2 - s.y1) for s in result.layout.segments) == (
        pytest.approx(26))
    (narrow,) = result.narrow
    assert narrow.net_name == "/P" and 0 < narrow.length_mm < 4
    for segment in result.layout.segments:
        track = LineString([(segment.x1, segment.y1), (segment.x2, segment.y2)]).buffer(
            segment.width_mm / 2)
        for ref, y in (("R1", 8.2), ("R2", 11.8)):
            for pad in load_footprint(RES).spec.pads:
                at = local_to_board((pad.x_mm, pad.y_mm), (15, y, 90), False)
                assert track.distance(box(
                    at[0] - pad.height_mm / 2, at[1] - pad.width_mm / 2,
                    at[0] + pad.height_mm / 2, at[1] + pad.width_mm / 2)) >= 0.2 - 1e-6, ref


def test_two_wide_nets_share_the_gap_between_them():
    layout, netlist = _board({}, {}, segments=(
        TrackSegment(2, 10, 28, 10, "F.Cu", "/P", 0.2),
        TrackSegment(2, 11, 28, 11, "F.Cu", "/Q", 0.2)))
    result = widen_tracks(layout, netlist, {"/P": 1.0, "/Q": 1.0}, clearance_mm=0.2,
                          hole_to_copper_mm=0.2, edge_mm=0.3)
    p, q = ({s.width_mm for s in result.layout.segments if s.net_name == n} for n in ("/P", "/Q"))
    assert (max(p) + max(q)) / 2 <= 0.8 + 1e-6
    assert min(p | q) >= 0.7


def test_ground_pocket_fenced_in_by_a_track_gets_a_via():
    fence = [(8, 5), (20, 5), (20, 15), (8, 15), (8, 5)]
    segments = tuple(TrackSegment(*a, *b, "F.Cu", "/S", 0.2)
                     for a, b in zip(fence, fence[1:], strict=False))
    layout, netlist = _board({}, {}, segments=segments)
    result = stitch_ground(layout, netlist, "/GND", via_mm=0.6, drill_mm=0.3, clearance_mm=0.15,
                           pour_gap_mm=0.2, hole_to_copper_mm=0.2, edge_mm=0.3)
    pocket = box(8, 5, 20, 15)
    assert any(pocket.contains(Point(v.x, v.y)) for v in result.layout.vias)
    assert any(not pocket.contains(Point(v.x, v.y)) for v in result.layout.vias)
    assert result.added == len(result.layout.vias) and not result.unreached
    for via in result.layout.vias:
        assert via.net_name == "/GND"
        assert pocket.boundary.distance(Point(via.x, via.y)) >= 0.1 + 0.15 + 0.3
        assert box(0, 0, 30, 20).boundary.distance(Point(via.x, via.y)) >= 0.6


def test_ground_vias_stay_out_of_pads_and_other_nets():
    layout, netlist = _board(
        {"U1": (CHIP, (15, 10, 0))},
        {"/GND": (("U1", "7"),), **{f"/N{i}": (("U1", str(i)),) for i in range(1, 7)}})
    result = stitch_ground(layout, netlist, "/GND", via_mm=0.6, drill_mm=0.3, clearance_mm=0.15,
                           pour_gap_mm=0.2, hole_to_copper_mm=0.2, edge_mm=0.3, distance_mm=2.0)
    assert result.added > 20
    for pad in load_footprint(CHIP).spec.pads:
        shape = box(15 + pad.x_mm - pad.width_mm / 2, 10 + pad.y_mm - pad.height_mm / 2,
                    15 + pad.x_mm + pad.width_mm / 2, 10 + pad.y_mm + pad.height_mm / 2)
        for via in result.layout.vias:
            assert shape.distance(Point(via.x, via.y)) >= 0.3


def test_only_chip_pads_join_the_ground_area_without_spokes():
    layout, netlist = _board(
        {"U1": (CHIP, (15, 10, 0)), "R1": (RES, (5, 10, 0))},
        {"/GND": (("U1", "7"), ("R1", "2")), "/S": (("U1", "1"), ("R1", "1"))})
    text, count = join_chip_pads_solid(render_board_from_layout(netlist, layout), {"/GND"})
    assert count == 1
    solid = [_atom(p[1]) for f in _children(parse_sexpr(text), "footprint")
             for p in _children(f, "pad") if _children(p, "zone_connect")]
    assert solid == ["7"]


def test_big_part_in_front_of_foreign_chip_pins_moves_out_of_their_way():
    chip = LayoutPart("U1", load_footprint(CHIP).spec, {str(i): f"N{i}" for i in range(1, 15)},
                      pose=(15.0, 12.0, 0.0))
    lanes = escape_lanes(chip, chip.pose)
    assert len(lanes) == 14
    # Left pins leave to the left, right pins to the right.
    assert {n: lane.centroid.x < 15 for n, lane in lanes} == {
        f"N{i}": i <= 7 for i in range(1, 15)}
    sense = LayoutPart("R1", load_footprint(LED).spec, {"1": "N3", "2": "X"},
                       near=(("1", "U1", "3"),), rotations=(90.0,))
    result = place_parts([chip, sense], box(0, 0, 30, 24))
    room = outline_of(sense, result.poses["R1"])
    foreign = [n for n, lane in lanes if n != "N3" and lane.intersects(room)]
    assert len(foreign) <= 1


def test_chip_is_named_before_small_parts_and_holes_need_no_name():
    chip = LayoutPart("U1", load_footprint(CHIP).spec, {"1": "A"}, pose=(15.0, 10.0, 0.0))
    ring = [LayoutPart(f"R{i}", load_footprint(RES).spec, {"1": "A", "2": "B"},
                       pose=(15 + 6.2 * math.cos(i * 0.7), 10 + 7 * math.sin(i * 0.7), 0.0))
            for i in range(9)]
    hole = LayoutPart("H1", load_footprint("MountingHole:MountingHole_3.2mm_M3").spec, {},
                      pose=(3.0, 3.0, 0.0))
    parts = [chip, *ring, hole]
    labels = place_labels(parts, {p.reference: p.pose for p in parts}, box(0, 0, 30, 20))
    assert "U1" in labels.positions
    assert "H1" in labels.hidden


def test_labels_avoid_curved_and_filled_marks():
    """The bar of an LED and the arc of a round part are printed too, not only lines."""
    spec = load_footprint(LED).spec
    arc = ((-1.5, -3.0), (0.0, -3.4), (1.5, -3.0))
    with_arc = replace(spec, silk_shapes=(*spec.silk_shapes, arc))
    for candidate in (spec, with_arc):
        part = LayoutPart("D1", candidate, {"1": "A", "2": "K"}, pose=(10.0, 10.0, 0.0))
        x, y, _ = place_labels([part], {"D1": part.pose}, box(0, 0, 20, 20)).positions["D1"]
        size = candidate.reference_label[2]
        text = box(x - size, y - size * 0.7, x + size, y + size * 0.7)
        for shape in candidate.silk_shapes:
            assert not text.intersects(LineString(shape))


def test_rectangles_are_read_as_printed_lines():
    """They were expanded to four corners first and then never recognised."""
    from pcbsmith.kicad.library import _arc_points, _measure

    drawn = _measure(parse_sexpr(
        '(footprint "X" (fp_rect (start -2 -1) (end 2 1) (layer "F.SilkS"))'
        ' (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))'), "Test:X")
    assert len(drawn.silk_marks) == 4
    assert {(m.x1, m.y1) for m in drawn.silk_marks} == {(-2, -1), (2, -1), (2, 1), (-2, 1)}
    arc = parse_sexpr("(fp_arc (start -1 0) (mid 0 -1) (end 1 0))")
    points = _arc_points(arc)
    assert points[6] == pytest.approx((0, -1)) and points[-1] == pytest.approx((1, 0))
    assert all(math.hypot(x, y) == pytest.approx(1) for x, y in points)


def test_five_pin_regulator_counts_as_a_chip_and_a_transistor_does_not():
    """The cat board's SOT-23-5 regulator had one spoke left on its ground pin."""

    def board(pads: int) -> str:
        body = " ".join(
            f'(pad "{i}" smd rect (at {i} 0) (size 0.5 1) (layers "F.Cu") (net 1 "/GND"))'
            for i in range(1, pads + 1))
        return f'(kicad_pcb (net 1 "/GND") (footprint "X:Y" (layer "F.Cu") (at 0 0) {body}))'

    assert join_chip_pads_solid(board(5), {"/GND"})[1] == 5
    assert join_chip_pads_solid(board(3), {"/GND"})[1] == 0


def _heat_pad_board():
    pins = {f"/N{i}": (("U1", str(i)),) for i in range(1, 15)}
    return _board({"U1": (CHIP, (15, 10, 30.0))}, {**pins, "/GND": (("U1", "15"),)},
                  segments=(TrackSegment(14.4, 2, 14.4, 18, "B.Cu", "/N1", 0.2),))


def test_heat_pad_gets_vias_that_miss_the_tracks_below(monkeypatch):
    """The motor driver and the RP2040 had none; only the pictures showed it."""
    from pcbsmith import ground_stitching
    from pcbsmith.kicad.library import PadSpec

    spec = load_footprint(CHIP).spec
    padded = replace(spec, pads=(*spec.pads, PadSpec("15", 0.0, 0.0, "smd", 2.7, 2.7)))
    library = {CHIP: padded}
    monkeypatch.setattr(ground_stitching, "FOOTPRINT_LIBRARY", library)
    layout, netlist = _heat_pad_board()
    options = {"via_mm": 0.5, "clearance_mm": 0.15, "hole_to_copper_mm": 0.2}
    result, count = ground_stitching.heat_pad_vias(
        layout, netlist, "/GND", drill_mm=0.3, **options)
    assert count == {"U1.15": len(result.vias)} and 2 <= len(result.vias) < 9
    for via in result.vias:
        x, y = board_to_local((via.x, via.y), (15, 10, 30.0), False)
        assert max(abs(x), abs(y)) + 0.25 <= 1.35 + 1e-3
        assert abs(via.x - 14.4) >= 0.1 + 0.15 + 0.25
    # Bigger holes would drain the solder: better none, and say so.
    assert ground_stitching.heat_pad_vias(
        layout, netlist, "/GND", drill_mm=0.4, **options) == (layout, {"U1.15": 0})


@pytest.mark.parametrize("vias, legs, other_side, wanted", [
    ("", 8, True, 1), ('(via (at 100 100) (size 0.5) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))',
                       8, True, 0), ("", 8, False, 0), ("", 3, True, 0)])
def test_heat_pad_without_a_via_is_reported(tmp_path, vias, legs, other_side, wanted):
    from pcbsmith.kicad.board_geometry_rules import BoardRuleContext, check_heat_pad_is_joined
    from pcbsmith.kicad.saved_board import read_saved_board

    pads = "".join(
        f'(pad "{i + 1}" smd rect (at {-2.5 if i % 2 else 2.5} {i * 0.5 - 2}) (size 0.8 0.3)'
        f' (layers "F.Cu") (net 2 "/N"))' for i in range(legs))
    side = "B.Cu" if other_side else "F.Cu"
    path = tmp_path / "x.kicad_pcb"
    path.write_text(
        '(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal) (2 "B.Cu" signal))'
        ' (net 0 "") (net 1 "/GND") (net 2 "/N")'
        f' (footprint "X:Y" (layer "F.Cu") (at 100 100) (property "Reference" "U1") {pads}'
        ' (pad "EP" smd rect (at 0 0) (size 3 3) (layers "F.Cu") (net 1 "/GND")))'
        f' {vias} (zone (net 1) (net_name "/GND") (layer "{side}") (polygon (pts (xy 80 80)'
        ' (xy 120 80) (xy 120 120) (xy 80 120)))))', encoding="utf-8")
    found = check_heat_pad_is_joined(read_saved_board(path), BoardRuleContext())
    assert len(found) == wanted


def test_layout_read_back_from_a_board_with_parts_on_the_back():
    """The reader has to undo the half turn that the writer adds."""
    from pcbsmith.kicad.layout_input import synchronize_native_placement

    layout, netlist = _board({"D1": (LED, (15, 10, 90.0)), "D2": (LED, (8, 6, 0.0))},
                             {"/A": (("D1", "1"), ("D2", "2"))}, back=("D1",))
    layout = replace(layout, part_reference_at=(("D1", (0.5, -2.0, 0.0)), ("D2", (0.0, -2.0, 0.0))))
    base = replace(layout, placements=tuple((c, 5.0) for c, _ in layout.placements),
                   part_rotation=(("D1", 0.0), ("D2", 0.0)))
    text = render_board_from_layout(netlist, layout, profile=DEFAULT_PCB_RULE_PROFILE)
    assert synchronize_native_placement(text, base, netlist, DEFAULT_PCB_RULE_PROFILE) == layout


def test_chip_that_looks_away_from_its_plug_is_named():
    from pcbsmith.assisted_layout import turn_advice

    plug = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"

    def advice(turn: float):
        chip = LayoutPart("U1", load_footprint(CHIP).spec, {"2": "OUT1", "4": "OUT2", "7": "GND"},
                          pose=(15.0, 10.0, turn))
        motor = LayoutPart("J1", load_footprint(plug).spec, {"1": "OUT1", "2": "OUT2"},
                           pose=(28.0, 9.0, 0.0))
        return turn_advice([chip, motor], {"U1": chip.pose, "J1": motor.pose},
                           {"OUT1": 0.6, "OUT2": 0.6})

    (found,) = advice(0.0)
    assert (found.reference, found.rotation) == ("U1", 180.0) and found.then_mm < found.now_mm
    assert advice(180.0) == ()


def test_paste_openings_on_a_heat_pad_are_not_foreign_copper(monkeypatch):
    from pcbsmith import track_widening
    from pcbsmith.kicad.library import PadSpec

    spec = load_footprint(CHIP).spec
    layout, netlist = _heat_pad_board()
    window = PadSpec("", 0.6, 0.6, "smd", 0.9, 0.9)

    def free(*pads: PadSpec) -> bool:
        monkeypatch.setattr(track_widening, "FOOTPRINT_LIBRARY",
                            {CHIP: replace(spec, pads=(*spec.pads, *pads))})
        copper = track_widening.foreign_copper(
            layout, netlist, "F.Cu", "/GND", clearance_mm=0.15, hole_mm=0.2)
        return not copper.intersects(Point(local_to_board((0.6, 0.6), (15, 10, 30.0), False)))

    assert free(PadSpec("15", 0.0, 0.0, "smd", 2.7, 2.7), window)
    assert not free(window)  # A nameless pad on its own may well be copper.


def _leftover(*walls: TrackSegment):
    """Two resistors with one open connection and foreign tracks between them."""
    from pcbsmith.finish_connections import finish_connections

    layout, netlist = _board(
        {"R1": (RES, (5, 10, 0.0)), "R2": (RES, (25, 10, 0.0))},
        {"/A": (("R1", "2"), ("R2", "1")), "/W": (("R1", "1"),), "/X": (("R2", "2"),)},
        segments=walls)
    return layout, netlist, finish_connections(
        layout, netlist, width_mm=0.2, clearance_mm=0.15, hole_to_copper_mm=0.2, edge_mm=0.3,
        via_mm=0.6, drill_mm=0.3)


def test_leftover_connection_is_drawn_straight():
    from pcbsmith.finish_connections import islands

    layout, netlist, result = _leftover()
    assert result.still_open == () and not result.layout.vias
    assert len(result.layout.segments) <= 2 and result.added_mm["/A"] < 19
    assert len(islands(layout, netlist, "/A")) == 2
    assert len(islands(result.layout, netlist, "/A")) == 1


def test_leftover_connection_dives_under_a_wall_and_keeps_its_distance():
    from pcbsmith.track_widening import foreign_copper

    wall = TrackSegment(15, 0.4, 15, 19.6, "F.Cu", "/W", 0.2)
    _, netlist, result = _leftover(wall)
    assert result.still_open == () and len(result.layout.vias) == 2
    assert result.layout.segments[0] == wall
    for layer in ("F.Cu", "B.Cu"):
        foreign = foreign_copper(result.layout, netlist, layer, "/A", clearance_mm=0.15,
                                 hole_mm=0.2)
        for s in result.layout.segments[1:]:
            if s.layer == layer and not foreign.is_empty:
                assert LineString([(s.x1, s.y1), (s.x2, s.y2)]).distance(foreign) >= 0.1 - 1e-6


def test_leftover_connection_without_a_way_stays_open_and_is_named():
    walls = [TrackSegment(15, 0.4, 15, 19.6, layer, "/W", 0.2) for layer in ("F.Cu", "B.Cu")]
    layout, _, result = _leftover(*walls)
    assert result.still_open == ("/A",) and result.layout == layout


def test_fenced_in_pin_gets_out_by_redrawing_one_neighbour():
    """Motor board: the pin for A2 was enclosed by the tracks beside it."""
    from pcbsmith.finish_connections import finish_connections, islands

    ring = [(7.5, 8.5), (7.5, 11.5), (3.0, 11.5), (3.0, 8.5), (7.5, 8.5)]
    fence = tuple(TrackSegment(*a, *b, "F.Cu", "/F", 0.2)
                  for a, b in zip(ring, ring[1:], strict=False)) + (
        TrackSegment(7.5, 8.5, 9.225, 4.0, "F.Cu", "/F", 0.2),
        TrackSegment(7.5, 11.5, 9.225, 16.0, "F.Cu", "/F", 0.2))
    layout, netlist = _board(
        {"R1": (RES, (5.0, 10, 0.0)), "R2": (RES, (25, 10, 0.0)), "R3": (RES, (10, 4, 0.0)),
         "R4": (RES, (10, 16, 0.0))},
        {"/A": (("R1", "2"), ("R2", "1")), "/F": (("R3", "1"), ("R4", "1")),
         "/W": (("R1", "1"),)}, segments=fence)
    options = {"width_mm": 0.2, "clearance_mm": 0.15, "hole_to_copper_mm": 0.2, "edge_mm": 0.3,
               "via_mm": 2.4, "drill_mm": 0.3}  # no room for a via inside the fence
    assert finish_connections(layout, netlist, lift=False, **options).still_open == ("/A",)
    result = finish_connections(layout, netlist, **options)
    assert result.redrawn == ("/F",) and result.still_open == ()
    assert all(len(islands(result.layout, netlist, n)) == 1 for n in ("/A", "/F"))


def test_leftover_connection_ends_on_the_copper_of_a_round_pad():
    """KiCad found two loose ends: the corner of a round pad's rectangle has no copper."""
    from pcbsmith.finish_connections import finish_connections

    pin = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
    layout, netlist = _board({"J1": (pin, (5, 5, 0.0)), "J2": (pin, (15, 12, 0.0))},
                             {"/A": (("J1", "2"), ("J2", "2"))})
    result = finish_connections(layout, netlist, width_mm=0.2, clearance_mm=0.15, edge_mm=0.3,
                                hole_to_copper_mm=0.2, via_mm=0.6, drill_mm=0.3)
    ends = [p for s in result.layout.segments for p in ((s.x1, s.y1), (s.x2, s.y2))]
    for x, y in ((5, 7.54), (15, 14.54)):
        assert min(math.dist((x, y), p) for p in ends) < 0.85
