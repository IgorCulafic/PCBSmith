"""Saved-board reader and rulebook section 14 (board geometry) on synthetic KiCad boards.

Each rule passes a clean board and fires on the mistake it targets.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pcbsmith.kicad.board_geometry_rules import (
    BoardRuleContext,
    check_board_geometry,
    context_for_board,
    exposed_pads,
)
from pcbsmith.kicad.saved_board import read_saved_board, verify_track_landings

REFLOW = BoardRuleContext(assembly_process="reflow", silkscreen_process="printed",
                          via_process="plated_through_hole")


def pad(number: str, kind: str, shape: str, x: float, y: float, w: float, h: float,
        net: str | None = None, *, angle: float = 0, drill: float = 0,
        extra: str = "") -> str:
    drill_text = f"(drill {drill})" if drill else ""
    layers = '"*.Cu" "*.Mask"' if kind == "thru_hole" else '"F.Cu" "F.Paste" "F.Mask"'
    net_text = f'(net "{net}")' if net else ""
    return (f'(pad "{number}" {kind} {shape} (at {x} {y} {angle}) (size {w} {h}) {drill_text} '
            f"(layers {layers}) {net_text} {extra})")


def footprint(lib: str, ref: str, x: float, y: float, angle: float, body: str, *,
              side: str = "F.Cu", attr: str = "smd") -> str:
    return (f'(footprint "{lib}" (layer "{side}") (at {x} {y} {angle}) '
            f'(property "Reference" "{ref}" (at 0 -2 {angle}) (layer "F.SilkS")) '
            f'(property "Value" "V" (at 0 2 {angle}) (layer "F.Fab")) (attr {attr}) {body})')


def board(tmp_path: Path, *items: str, layers: int = 2, name: str = "b.kicad_pcb") -> Path:
    stack = ['(0 "F.Cu" signal)'] + [f'({4 + 2 * i} "In{i + 1}.Cu" signal)'
                                     for i in range(layers - 2)] + ['(2 "B.Cu" signal)']
    outline = " ".join(
        f'(gr_line (start {a}) (end {b}) (layer "Edge.Cuts"))'
        for a, b in (("0 0", "50 0"), ("50 0", "50 40"), ("50 40", "0 40"), ("0 40", "0 0"))
    )
    text = (f'(kicad_pcb (version 20260206) (generator "pcbnew") (layers {" ".join(stack)} '
            f'(5 "F.SilkS" user) (25 "Edge.Cuts" user)) {outline} {" ".join(items)})')
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def rules(path: Path, ctx: BoardRuleContext = REFLOW, only: str | None = None
          ) -> list[tuple[str, str]]:
    found = check_board_geometry(read_saved_board(path), ctx)
    return [(f.rule, f.severity) for f in found if only is None or f.rule == only]


R0603 = (pad("1", "smd", "roundrect", -0.8, 0, 0.9, 0.95, "/A")
         + pad("2", "smd", "roundrect", 0.8, 0, 0.9, 0.95, "/GND"))


# --- reader -----------------------------------------------------------------------


def test_pads_rotate_with_their_footprint_and_tracks_land(tmp_path):
    fp = footprint("Resistor_SMD:R_0603", "R1", 10, 10, 90,
                   pad("1", "smd", "rect", -0.8, 0, 0.9, 0.95, "/A", angle=90)
                   + pad("2", "smd", "rect", 0.8, 0, 0.9, 0.95, "/B", angle=90))
    # Rotation 90 (CCW on screen, y down) puts local (-0.8, 0) at board (10, 10.8).
    track = '(segment (start 10 10.8) (end 10 20) (width 0.25) (layer "F.Cu") (net "/A"))'
    b = read_saved_board(board(tmp_path, fp, track))
    pads = {p.number: (round(p.x, 3), round(p.y, 3)) for p in b.pads()}
    assert pads == {"1": (10.0, 10.8), "2": (10.0, 9.2)}
    assert verify_track_landings(b) == (1, 2)  # the far end is free, the pad end lands


def test_reader_handles_unlocked_at_and_name_only_nets(tmp_path):
    fp = ('(footprint "X:Y" (layer "F.Cu") (at 5 5 unlocked) '
          '(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS")) '
          + pad("1", "smd", "rect", 0, 0, 1, 1, "/GND") + ")")
    b = read_saved_board(board(tmp_path, fp))
    assert b.footprints[0].angle == 0
    assert next(b.pads()).net == "/GND"


# --- 14.1 via in pad ----------------------------------------------------------------


def test_via_beside_a_pad_passes_and_via_in_a_pad_blocks(tmp_path):
    fp = footprint("Resistor_SMD:R_0603", "R1", 10, 10, 0, R0603)
    beside = '(via (at 12 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/GND"))'
    inside = '(via (at 10.8 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/GND"))'
    touching = '(via (at 11.5 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/GND"))'
    assert rules(board(tmp_path, fp, beside), only="14.1") == []
    assert rules(board(tmp_path, fp, inside), only="14.1") == [("14.1", "blocker")]
    assert rules(board(tmp_path, fp, inside), BoardRuleContext(), only="14.1") == [
        ("14.1", "warning")]
    assert rules(board(tmp_path, fp, touching), only="14.1") == [("14.1", "warning")]


# --- 14.2 exposed pad vias ------------------------------------------------------------


def qfn(ep_holes: float) -> str:
    pins = "".join(pad(str(i), "smd", "rect", -2 + i * 0.5, 2.2, 0.25, 0.7, f"/S{i}")
                   for i in range(1, 8))
    ep = pad("9", "smd", "rect", 0, 0, 2.6, 2.6, "/GND")
    holes = "".join(pad("9", "thru_hole", "circle", x, y, 0.6, 0.6, "/GND", drill=ep_holes)
                    for x, y in ((-0.6, -0.6), (0.6, 0.6)))
    return footprint("Package_DFN_QFN:QFN", "U1", 25, 20, 0, pins + ep + holes)


def test_exposed_pad_vias_drill(tmp_path):
    assert [p.number for p in exposed_pads(read_saved_board(
        board(tmp_path, qfn(0.25))).footprints[0])] == ["9"]
    assert rules(board(tmp_path, qfn(0.25)), only="14.2") == []
    assert rules(board(tmp_path, qfn(0.3)), only="14.2") == [("14.2", "style")]
    assert rules(board(tmp_path, qfn(0.4)), only="14.2") == [("14.2", "warning")]
    assert rules(board(tmp_path, qfn(0.4)), BoardRuleContext(), only="14.2") == []
    assert rules(board(tmp_path, qfn(0.4)), only="14.1") == []  # EP holes are not via-in-pad


# --- 14.3 ground pad vias -------------------------------------------------------------


def test_ground_pad_needs_a_nearby_via_when_a_plane_exists(tmp_path):
    cap = footprint("Capacitor_SMD:C_0603", "C1", 10, 10, 0, R0603)
    plane = ('(zone (net "/GND") (layer "B.Cu") (priority 0) (connect_pads (clearance 0.3)) '
             "(polygon (pts (xy 0 0) (xy 50 0) (xy 50 40) (xy 0 40))))")
    via = '(via (at 11.8 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/GND"))'
    assert rules(board(tmp_path, cap, plane), only="14.3") == [("14.3", "style")]
    assert rules(board(tmp_path, cap, plane, via), only="14.3") == []
    assert rules(board(tmp_path, cap), only="14.3") == []  # no plane, no rule
    rivets = BoardRuleContext(via_process="manual_rivet_or_wire")
    assert rules(board(tmp_path, cap, plane), rivets, only="14.3") == []


# --- 14.4 fiducials --------------------------------------------------------------------


def test_fiducials_per_reflowed_side(tmp_path):
    parts = footprint("Resistor_SMD:R_0603", "R1", 10, 10, 0, R0603)
    fids = "".join(footprint("Fiducial:Fiducial_1mm_Mask2mm", f"FID{i}", x, y, 0,
                             pad("1", "smd", "circle", 0, 0, 1, 1))
                   for i, (x, y) in enumerate(((2, 2), (48, 2), (2, 38)), 1))
    assert rules(board(tmp_path, parts), only="14.4") == [("14.4", "warning")]
    assert rules(board(tmp_path, parts, fids), only="14.4") == []
    mixed = BoardRuleContext(assembly_process="mixed_hand_and_reflow")
    assert rules(board(tmp_path, parts), mixed, only="14.4") == [("14.4", "style")]
    assert rules(board(tmp_path, parts), BoardRuleContext(), only="14.4") == []


# --- 14.5 / 14.6 silkscreen -----------------------------------------------------------


def test_silk_directions_and_revision_text(tmp_path):
    def text(t: str, angle: float) -> str:
        return f'(gr_text "{t}" (at 5 5 {angle}) (layer "F.SilkS"))'

    tidy = board(tmp_path, text("PCBSmith Rev A", 0), text("J1", 90), text("GND", 270))
    assert rules(tidy, only="14.5") == [] and rules(tidy, only="14.6") == []
    messy = board(tmp_path, text("A", 0), text("B", 45), text("C", 90), name="m.kicad_pcb")
    assert rules(messy, only="14.5") == [("14.5", "style")]
    assert rules(messy, only="14.6") == [("14.6", "style")]
    assert rules(messy, BoardRuleContext(), only="14.5") == []  # no printed silkscreen


# --- 14.7 / 14.8 / 14.9 zones -----------------------------------------------------------


def header(connect: str = "") -> str:
    return footprint("Connector_PinHeader_2.54mm:PinHeader_1x02", "J1", 10, 10, 0,
                     pad("1", "thru_hole", "rect", 0, 0, 1.7, 1.7, "/GND", drill=1.0,
                         extra=connect)
                     + pad("2", "thru_hole", "oval", 0, 2.54, 1.7, 1.7, "/SIG", drill=1.0),
                     attr="through_hole")


def gnd_zone(mode: str = "", priority: int = 0, net: str = "/GND",
             pts: str = "(xy 0 0) (xy 50 0) (xy 50 40) (xy 0 40)") -> str:
    return (f'(zone (net "{net}") (layer "F.Cu") (priority {priority}) '
            f"(connect_pads {mode} (clearance 0.3)) (polygon (pts {pts})))")


def test_tht_pad_solid_in_a_pour_is_a_warning(tmp_path):
    assert rules(board(tmp_path, header(), gnd_zone()), only="14.7") == []
    assert rules(board(tmp_path, header(), gnd_zone("yes")), only="14.7") == [
        ("14.7", "warning")]
    # A pad override beats the zone setting.
    assert rules(board(tmp_path, header("(zone_connect 1)"), gnd_zone("yes")),
                 only="14.7") == []


def test_overlapping_zones_need_distinct_priorities(tmp_path):
    local = gnd_zone(net="/VBUS", pts="(xy 5 5) (xy 15 5) (xy 15 15) (xy 5 15)")
    assert rules(board(tmp_path, gnd_zone(), local), only="14.8") == [("14.8", "warning")]
    raised = gnd_zone(net="/VBUS", priority=1, pts="(xy 5 5) (xy 15 5) (xy 15 15) (xy 5 15)")
    assert rules(board(tmp_path, gnd_zone(), raised), only="14.8") == []


def test_small_chip_with_one_solid_pour_pad_is_noted(tmp_path):
    chip = footprint("Capacitor_SMD:C_0402_1005Metric", "C1", 10, 10, 0, R0603)
    pour = gnd_zone("yes", pts="(xy 10.5 5) (xy 20 5) (xy 20 15) (xy 10.5 15)")
    assert rules(board(tmp_path, chip, pour), only="14.9") == [("14.9", "style")]
    assert rules(board(tmp_path, chip, gnd_zone(
        pts="(xy 10.5 5) (xy 20 5) (xy 20 15) (xy 10.5 15)")), only="14.9") == []


# --- 14.10 / 14.16 antenna keepouts -----------------------------------------------------


def module(x: float, keepout_pts: str) -> str:
    zone = ('(zone (layers "F.Cu" "B.Cu") (keepout (tracks not_allowed) (vias not_allowed) '
            f"(pads not_allowed) (copperpour not_allowed)) (polygon (pts {keepout_pts})))")
    courtyard = '(fp_rect (start -9 -21) (end 9 2) (layer "F.CrtYd"))'
    return footprint("RF_Module:ESP32-C3-WROOM-02", "U1", x, 20, 0,
                     pad("1", "smd", "rect", -8, 0, 1.5, 0.9, "/3V3")
                     + pad("2", "smd", "rect", 8, 0, 1.5, 0.9, "/GND") + courtyard + zone)


def test_antenna_keepout_at_the_edge_and_free_of_copper(tmp_path):
    # Antenna keepout stored in board coordinates, reaching the top edge (y 0).
    at_edge = module(25, "(xy 17 0) (xy 33 0) (xy 33 8) (xy 17 8)")
    assert rules(board(tmp_path, at_edge), only="14.10") == []
    inside = module(25, "(xy 17 6) (xy 33 6) (xy 33 12) (xy 17 12)")
    assert rules(board(tmp_path, inside), only="14.10") == [("14.10", "warning")]
    track = '(segment (start 20 4) (end 30 4) (width 0.25) (layer "B.Cu") (net "/EN"))'
    assert rules(board(tmp_path, at_edge, track), only="14.10") == [("14.10", "blocker")]


def test_footprint_local_keepout_is_flagged_as_unenforced(tmp_path):
    # The same keepout written with footprint-local points: KiCad would place it near
    # the board origin. The reader recovers the intended polygon and 14.16 blocks.
    local = module(25, "(xy -8 -20) (xy 8 -20) (xy 8 -12) (xy -8 -12)")
    b = read_saved_board(board(tmp_path, local))
    zone = b.footprints[0].zones[0]
    assert zone.misplaced and min(p[1] for p in zone.outline) == 0
    assert rules(board(tmp_path, local), only="14.16") == [("14.16", "blocker")]
    absolute = module(25, "(xy 17 0) (xy 33 0) (xy 33 8) (xy 17 8)")
    assert rules(board(tmp_path, absolute), only="14.16") == []


# --- 14.11 screw heads --------------------------------------------------------------------


def test_screw_head_keepout(tmp_path):
    hole = footprint("MountingHole:MountingHole_3.2mm_M3", "H1", 5, 5, 0,
                     pad("", "np_thru_hole", "circle", 0, 0, 3.2, 3.2, drill=3.2),
                     attr="exclude_from_pos_files")
    near = '(segment (start 0 7.5) (end 10 7.5) (width 0.25) (layer "F.Cu") (net "/S"))'
    far = '(segment (start 0 9) (end 10 9) (width 0.25) (layer "F.Cu") (net "/S"))'
    assert rules(board(tmp_path, hole, near), only="14.11") == [("14.11", "warning")]
    assert rules(board(tmp_path, hole, far), only="14.11") == []


# --- 14.12 switcher, 14.13 crystal, 14.14 two-layer, 14.15 inner pads -----------------------


def test_track_under_a_switcher_on_two_layers(tmp_path):
    reg = footprint("Package_TO_SOT_SMD:SOT-23-6", "U2", 25, 20, 0,
                    pad("1", "smd", "rect", -1, 0, 0.6, 1, "/SW")
                    + '(fp_rect (start -2 -2) (end 2 2) (layer "F.CrtYd"))')
    under = '(segment (start 20 20) (end 30 20) (width 0.25) (layer "B.Cu") (net "/FB"))'
    ctx = BoardRuleContext(switching_refs=frozenset({"U2"}))
    assert rules(board(tmp_path, reg, under), ctx, only="14.12") == [("14.12", "warning")]
    assert rules(board(tmp_path, reg), ctx, only="14.12") == []


def test_crystal_net_branch(tmp_path):
    xtal = footprint("Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "Y1", 25, 20, 0,
                     pad("1", "smd", "rect", -1.1, 0.85, 1.4, 1.2, "/XIN")
                     + pad("3", "smd", "rect", 1.1, -0.85, 1.4, 1.2, "/XOUT"))
    chain = '(segment (start 23.9 20.85) (end 15 20.85) (width 0.2) (layer "F.Cu") (net "/XIN"))'
    t = ('(segment (start 19 20.85) (end 19 25) (width 0.2) (layer "F.Cu") (net "/XIN")) '
         '(segment (start 19 20.85) (end 15 20.85) (width 0.2) (layer "F.Cu") (net "/XIN")) '
         '(segment (start 23.9 20.85) (end 19 20.85) (width 0.2) (layer "F.Cu") (net "/XIN"))')
    assert rules(board(tmp_path, xtal, chain), only="14.13") == []
    assert rules(board(tmp_path, xtal, t), only="14.13") == [("14.13", "warning")]


def test_two_layer_bottom_cuts_are_reported(tmp_path):
    plane = ('(zone (net "/GND") (layer "B.Cu") (priority 0) (connect_pads (clearance 0.3)) '
             "(polygon (pts (xy 0 0) (xy 50 0) (xy 50 40) (xy 0 40))))")
    cut = '(segment (start 5 5) (end 15 5) (width 0.25) (layer "B.Cu") (net "/SIG"))'
    assert rules(board(tmp_path, plane, cut), only="14.14") == [("14.14", "style")]
    assert rules(board(tmp_path, plane), only="14.14") == []


def test_unused_inner_pads_on_four_layers(tmp_path):
    via = '(via (at 5 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/S"))'
    lean = ('(via (at 5 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '
            '(remove_unused_layers yes) (net "/S"))')
    assert rules(board(tmp_path, via, layers=4), only="14.15") == [("14.15", "style")]
    assert rules(board(tmp_path, lean, layers=4), only="14.15") == []
    assert rules(board(tmp_path, via), only="14.15") == []


# --- context -------------------------------------------------------------------------------


def test_context_comes_from_the_design_spec(tmp_path):
    spec = {"profile": {"geometry": {"assembly_process": "reflow",
                                     "silkscreen_process": "printed"}},
            "parts": [{"reference": "U2", "symbol": "Regulator_Switching:LM2596S-ADJ"},
                      {"reference": "Y1", "symbol": "Device:Crystal_GND24"}]}
    import json

    (tmp_path / "design-spec.json").write_text(json.dumps(spec), encoding="utf-8")
    ctx = context_for_board(board(tmp_path))
    assert ctx.reflow and ctx.printed_silk
    assert ctx.switching_refs == {"U2"} and ctx.crystal_refs == {"Y1"}


@pytest.mark.parametrize("missing", [True, False])
def test_context_defaults_without_a_spec(tmp_path, missing):
    if not missing:
        (tmp_path / "design-spec.json").write_text("not json", encoding="utf-8")
    assert context_for_board(board(tmp_path)) == BoardRuleContext()


# --- cases from the independent review (2026-12-14) ------------------------------------


def test_sot223_tab_counts_as_an_exposed_pad(tmp_path):
    body = (pad("1", "smd", "rect", -2.3, 3.15, 1.0, 2.0, "/GND")
            + pad("2", "smd", "rect", 0, 3.15, 1.0, 2.0, "/OUT")
            + pad("3", "smd", "rect", 2.3, 3.15, 1.0, 2.0, "/IN")
            + pad("2", "smd", "rect", 0, -3.15, 3.6, 2.1, "/OUT"))  # tab repeats pin 2
    reg = footprint("Package_TO_SOT_SMD:SOT-223-3_TabPin2", "U3", 25, 20, 0, body)
    heat = '(via (at 25 16.85) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/OUT"))'
    assert rules(board(tmp_path, reg, heat), only="14.1") == []


def test_via_in_a_pad_without_paste_is_not_judged(tmp_path):
    tp = footprint("TestPoint:TestPoint_Pad_D1.0mm", "TP1", 10, 10, 0,
                   '(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask") '
                   '(net "/S"))')
    via = '(via (at 10 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/S"))'
    assert rules(board(tmp_path, tp, via), only="14.1") == []


def test_filled_and_capped_via_in_pad_is_allowed(tmp_path):
    fp = footprint("Resistor_SMD:R_0603", "R1", 10, 10, 0, R0603)
    vippo = ('(via (at 10.8 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") '
             '(filling yes) (capping yes) (net "/GND"))')
    assert rules(board(tmp_path, fp, vippo), only="14.1") == []


def test_absolute_keepout_near_the_board_origin_is_not_misplaced(tmp_path):
    near = module(10, "(xy 2 0) (xy 18 0) (xy 18 6) (xy 2 6)")
    b = read_saved_board(board(tmp_path, near))
    assert not b.footprints[0].zones[0].misplaced
    assert rules(board(tmp_path, near), only="14.16") == []


def test_pour_that_only_abuts_the_keepout_is_not_inside(tmp_path):
    edge = module(25, "(xy 17 0) (xy 33 0) (xy 33 8) (xy 17 8)")
    fill = ('(zone (net "/GND") (layer "B.Cu") (priority 0) (connect_pads (clearance 0.3)) '
            "(polygon (pts (xy 0 8) (xy 50 8) (xy 50 40) (xy 0 40))) "
            '(filled_polygon (layer "B.Cu") (pts (xy 0 8) (xy 50 8) (xy 50 40) (xy 0 40))))')
    assert rules(board(tmp_path, edge, fill), only="14.10") == []


def test_keepout_that_allows_tracks_does_not_flag_them(tmp_path):
    zone = ('(zone (layers "F.Cu" "B.Cu") (keepout (tracks allowed) (vias not_allowed) '
            "(pads not_allowed) (copperpour not_allowed)) "
            "(polygon (pts (xy 17 0) (xy 33 0) (xy 33 8) (xy 17 8))))")
    mod = footprint("RF_Module:X", "U1", 25, 20, 0,
                    pad("1", "smd", "rect", -8, 0, 1.5, 0.9, "/3V3")
                    + pad("2", "smd", "rect", 8, 0, 1.5, 0.9, "/GND")
                    + '(fp_rect (start -9 -21) (end 9 2) (layer "F.CrtYd"))' + zone)
    track = '(segment (start 20 4) (end 30 4) (width 0.25) (layer "B.Cu") (net "/EN"))'
    assert rules(board(tmp_path, mod, track), only="14.10") == []


def test_arc_keepouts_are_tessellated(tmp_path):
    circle = ("(arc (start 20 4) (mid 30 4) (end 20 4))")
    zone = ('(zone (layers "F.Cu" "B.Cu") (keepout (tracks not_allowed) (vias not_allowed) '
            f"(pads allowed) (copperpour not_allowed)) (polygon (pts {circle})))")
    holder = footprint("MountingHole:MountingHole_3.2mm", "H1", 25, 4, 0,
                       pad("", "np_thru_hole", "circle", 0, 0, 3.2, 3.2, drill=3.2) + zone,
                       attr="exclude_from_pos_files")
    outline = read_saved_board(board(tmp_path, holder)).footprints[0].zones[0].outline
    assert len(outline) > 20
    assert max(p[0] for p in outline) == pytest.approx(30, abs=1e-6)


def test_kicad9_numbered_nets_resolve_to_names(tmp_path):
    text = ('(kicad_pcb (version 20241229) (net 0 "") (net 1 "GND") (net 2 "SIG") '
            '(layers (0 "F.Cu" signal) (31 "B.Cu" signal)) '
            '(segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net 2)) '
            '(via (at 1 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1)) '
            '(zone (net 1) (net_name "GND") (layer "B.Cu") (polygon (pts (xy 0 0) (xy 1 0) '
            "(xy 1 1)))))")
    path = tmp_path / "old.kicad_pcb"
    path.write_text(text, encoding="utf-8")
    b = read_saved_board(path)
    assert b.segments[0].net == "SIG" and b.vias[0].net == "GND" and b.zones[0].net == "GND"


def test_rotated_courtyard_rect_uses_all_corners(tmp_path):
    fp = footprint("X:Y", "U9", 25, 20, 45, '(fp_rect (start -2 -1) (end 2 1) (layer "F.CrtYd"))')
    (x0, y0), (x1, y1) = read_saved_board(board(tmp_path, fp)).footprints[0].courtyard
    assert y1 - y0 == pytest.approx(3 * 2 ** 0.5, abs=1e-6)


# --- 14.18 solder paste ------------------------------------------------------------

def paste_board(tmp_path: Path, library: str, body: str, *, angle: float = 0,
                attr: str = "smd") -> list[tuple[str, str]]:
    return rules(board(tmp_path, footprint(library, "U1", 10, 10, angle, body, attr=attr)),
                 only="14.18")


def test_a_soldered_pad_without_paste_is_reported_only_for_reflow(tmp_path):
    bare = R0603.replace('"F.Paste"', "", 1)
    assert bare != R0603
    assert paste_board(tmp_path, "Resistor_SMD:R_0603", R0603) == []
    assert paste_board(tmp_path, "Resistor_SMD:R_0603", bare) == [("14.18", "warning")]
    path = board(tmp_path, footprint("Resistor_SMD:R_0603", "R1", 10, 10, 0, bare))
    assert rules(path, BoardRuleContext(assembly_process="hand"), "14.18") == []


def test_pads_that_are_bare_on_purpose_are_not_judged(tmp_path):
    bare = R0603.replace('"F.Paste"', "", 1)
    for library in ("Jumper:SolderJumper-2", "TestPoint:TestPoint_Pad", "Battery:BatteryHolder",
                    "Connector:Tag-Connect", "RF_Module:ESP32-C3-WROOM-02"):
        assert paste_board(tmp_path, library, bare) == []
    assert paste_board(tmp_path, "Resistor_SMD:R_0603", bare, attr="smd dnp") == []


def paste_qfn(windows: str, *, own_paste: bool = False) -> str:
    leads = "".join(pad(str(n + 1), "smd", "rect", -2.4 if n < 4 else 2.4, (n % 4 - 1.5) * 0.65,
                        0.8, 0.3, f"/N{n}") for n in range(8))
    center = pad("9", "smd", "rect", 0, 0, 3, 3, "/GND")
    return leads + (center if own_paste else center.replace(' "F.Paste"', "")) + windows


def windows(size: float) -> str:
    return "".join(f'(pad "" smd rect (at {x} {y}) (size {size} {size}) (layers "F.Paste"))'
                   for x in (-0.75, 0.75) for y in (-0.75, 0.75))


def test_exposed_pad_paste_is_judged_by_total_coverage(tmp_path):
    library = "Package_DFN_QFN:QFN-8"
    assert paste_board(tmp_path, library, paste_qfn(windows(1.2))) == []  # 64 %
    assert paste_board(tmp_path, library, paste_qfn("")) == [("14.18", "warning")]
    assert paste_board(tmp_path, library, paste_qfn("", own_paste=True)) == [("14.18", "warning")]
    # Four openings, none large, that together cover 93 %.
    assert paste_board(tmp_path, library, paste_qfn(windows(1.45))) == [("14.18", "warning")]


def test_a_footprints_own_paste_reduction_is_left_alone(tmp_path):
    body = paste_qfn("", own_paste=True)
    library = "Package_DFN_QFN:QFN-8"
    assert paste_board(tmp_path, library, "(solder_paste_margin_ratio -0.2)" + body) == []


def test_paste_drawn_as_graphics_is_not_judged(tmp_path):
    # KiCad's own Texas_DSBGA-6 and Texas_REF0038A draw their openings this way.
    drawn = '(fp_rect (start -1 -1) (end 1 1) (fill yes) (layer "F.Paste"))'
    assert paste_board(tmp_path, "Package_BGA:X", R0603.replace(' "F.Paste"', "")) != []
    assert paste_board(tmp_path, "Package_BGA:X", R0603.replace(' "F.Paste"', "") + drawn) == []


def test_paste_follows_a_part_turned_by_an_odd_angle(tmp_path):
    turned = "".join(
        f'(pad "{n}" smd rect (at {x} 0 30) (size 0.4 2) (layers "F.Cu" "F.Mask") (net "/{n}"))'
        f'(pad "" smd rect (at {x} 0 30) (size 0.4 2) (layers "F.Paste"))'
        for n, x in ((1, -1), (2, 1)))
    assert paste_board(tmp_path, "Resistor_SMD:R", turned, angle=30) == []
    crossed = turned.replace('0 30) (size 0.4 2) (layers "F.Paste")',
                             '0 120) (size 0.4 2) (layers "F.Paste")')
    assert paste_board(tmp_path, "Resistor_SMD:R", crossed, angle=30) == [
        ("14.18", "warning")] * 2
