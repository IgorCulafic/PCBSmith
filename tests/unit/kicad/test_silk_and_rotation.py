from __future__ import annotations

import re
from uuid import UUID

from tests.unit.kicad.test_led_art_board import _fixture

from pcbsmith.kicad.board import (
    FOOTPRINT_LIBRARY,
    render_board_from_layout,
    rotate_offset,
)
from pcbsmith.kicad.led_art_board import compute_led_art_board_layout
from pcbsmith.kicad.library import (
    SilkLine,
    SilkText,
    load_footprint,
)


def test_rotate_offset_right_angles() -> None:
    # KiCad rotations are CCW on screen with y pointing down. Right angles
    # stay exact; arbitrary angles (tangent-following art placements) use
    # the same convention.
    assert rotate_offset(2.54, 0.0, 0) == (2.54, 0.0)
    assert rotate_offset(2.54, 0.0, 90) == (0.0, -2.54)
    assert rotate_offset(2.54, 0.0, 180) == (-2.54, 0.0)
    assert rotate_offset(2.54, 0.0, 270) == (0.0, 2.54)
    x, y = rotate_offset(1.0, 0.0, 45)
    assert (round(x, 6), round(y, 6)) == (0.707107, -0.707107)


def test_library_specs_come_from_official_footprints() -> None:
    led = FOOTPRINT_LIBRARY["LED_SMD:LED_0603_1608Metric"]
    # Real KiCad pad positions, not the old hand-drawn approximation.
    assert {pad.x_mm for pad in led.pads} == {-0.7875, 0.7875}
    # The official silkscreen closes with a cathode bar: a vertical line at
    # the pad-1 end.
    assert any(
        isinstance(mark, SilkLine) and mark.x1 == mark.x2 and mark.x1 < -1.0
        for mark in led.silk_marks
    )

    header = FOOTPRINT_LIBRARY[
        "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
    ]
    assert header.is_connector
    # The official 1x02 vertical header stacks its pads in y.
    assert [(pad.x_mm, pad.y_mm) for pad in header.pads] == [(0.0, 0.0), (0.0, 2.54)]
    texts = {mark.text for mark in header.silk_marks if isinstance(mark, SilkText)}
    assert texts == {"+", "-"}

    hole = FOOTPRINT_LIBRARY["MountingHole:MountingHole_3.2mm_M3"]
    assert hole.board_only

    to263 = FOOTPRINT_LIBRARY["Package_TO_SOT_SMD:TO-263-5_TabPin3"]
    assert len(to263.pads_named("3")) == 2  # pin 3 and the tab


def test_embedded_footprint_carries_nets_and_parity_path() -> None:
    from pcbsmith.kicad.library import render_embedded_footprint

    text = render_embedded_footprint(
        load_footprint("LED_SMD:LED_0603_1608Metric"),
        reference="D7",
        value="LED",
        x_mm=30.0,
        y_mm=40.0,
        rotation=0.0,
        uuid_path="abcd-1234",
        pad_nets={"1": (3, "/S1_1"), "2": (4, "/S1_2")},
        extra_fields=(("Sim.Device", "D"),),
    )

    assert text.lstrip().startswith('(footprint "LED_SMD:LED_0603_1608Metric"')
    assert '(net "/S1_1")' in text
    assert '(net "/S1_2")' in text
    path_match = re.search(r'\(path "(/[^"/]+)"\)', text)
    assert path_match is not None
    assert UUID(path_match.group(1).strip("/")).version == 5
    assert '"Sim.Device"' in text
    assert "(version" not in text
    assert "(generator" not in text
    # The official silk and 3D model come along verbatim.
    assert '(layer "F.SilkS")' in text
    assert "LED_SMD.3dshapes" in text


def test_art_connector_is_vertical_with_polarity_marks() -> None:
    netlist, plan = _fixture()

    layout = compute_led_art_board_layout(netlist, plan, frozenset({"VIN", "GND"}))

    # The official header is already edge-parallel: both rail drops run at
    # the connector column x.
    vin_drops = [
        segment for segment in layout.segments
        if segment.net_name == "/VIN" and segment.x1 == segment.x2 == 2.0
    ]
    gnd_drops = [
        segment for segment in layout.segments
        if segment.net_name == "/GND" and segment.x1 == segment.x2 == 2.0
    ]
    assert vin_drops and gnd_drops

    board_text = render_board_from_layout(netlist, layout)
    assert '(fp_text user "+"' in board_text
    assert '(fp_text user "-"' in board_text


def test_embedded_footprint_zones_land_in_board_coordinates(tmp_path) -> None:
    """Rulebook 14.16: a module keepout must be stored where KiCad enforces it.

    KiCad keeps footprint zones in BOARD coordinates in board files. Before
    2026-12-14 the embedding copied them local, so the ESP32 antenna keepout landed
    near the board origin and KiCad never checked it.
    """
    from pcbsmith.kicad.library import render_embedded_footprint
    from pcbsmith.kicad.saved_board import read_saved_board

    for rotation, flip in ((0.0, False), (-90.0, False), (90.0, True)):
        text = render_embedded_footprint(
            load_footprint("RF_Module:ESP32-C3-WROOM-02"),
            reference="U1",
            value="ESP32",
            x_mm=60.0,
            y_mm=80.0,
            rotation=rotation,
            uuid_path="abcd-1234",
            pad_nets={},
            flip=flip,
        )
        board = tmp_path / f"esp-{rotation}-{flip}.kicad_pcb"
        board.write_text(
            '(kicad_pcb (version 20260206) (generator "pcbnew") '
            '(layers (0 "F.Cu" signal) (2 "B.Cu" signal)) ' + text + ")",
            encoding="utf-8",
        )
        module = read_saved_board(board).footprints[0]
        keepout = next(z for z in module.zones if z.is_keepout)
        assert not keepout.misplaced
        (x0, y0), (x1, y1) = module.courtyard or ((0, 0), (0, 0))
        assert all(x0 - 0.01 <= x <= x1 + 0.01 and y0 - 0.01 <= y <= y1 + 0.01
                   for x, y in keepout.outline)
        pads_x = [p.x for p in module.pads]
        pads_y = [p.y for p in module.pads]
        # The antenna end is beyond the pad field, never on top of it.
        cx = sum(x for x, _ in keepout.outline) / len(keepout.outline)
        cy = sum(y for _, y in keepout.outline) / len(keepout.outline)
        assert not (min(pads_x) < cx < max(pads_x) and min(pads_y) < cy < max(pads_y))
