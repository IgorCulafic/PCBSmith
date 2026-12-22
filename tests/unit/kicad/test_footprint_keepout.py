"""Footprint keepouts in the virtual DRC (rulebook 14.16).

KiCad rejects copper inside a footprint's rule area as ``items_not_allowed``.
The clover board reached live DRC with ground straps and a via under the
MPU-6050 because no pre-filter looked at footprint zones (2026-12-14).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.kicad.test_clover_board import MOTTO
from tests.unit.kicad.test_clover_board import _netlist as clover_netlist

from pcbsmith.kicad.board import (
    BOARD_SHEET_ORIGIN_MM,
    BoardComponent,
    BoardLayout,
    BoardNet,
    BoardNetlist,
    TrackSegment,
    ViaSpec,
    render_board_from_layout,
)
from pcbsmith.kicad.clover_board import compute_clover_board_layout
from pcbsmith.kicad.saved_board import read_saved_board
from pcbsmith.kicad.virtual_drc import placed_footprint_keepouts, run_virtual_drc

ESP32 = "RF_Module:ESP32-C3-WROOM-02"
SENSOR = "Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm"
RESISTOR = "Resistor_SMD:R_0603_1608Metric"
HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"


def _part(reference: str, footprint: str) -> BoardComponent:
    return BoardComponent(
        reference=reference, value=reference, footprint=footprint, uuid_path=reference.lower()
    )


def _one_module_layout(
    footprint: str, rotation: float, flipped: bool, extra: tuple[BoardComponent, ...] = ()
) -> tuple[BoardNetlist, BoardLayout]:
    module = _part("U1", footprint)
    netlist = BoardNetlist(
        components=(module, *extra),
        nets=(BoardNet(name="/A", nodes=tuple((part.reference, "1") for part in extra)),)
        if extra
        else (),
    )
    layout = BoardLayout(
        placements=((module, 40.0), *((part, 40.0) for part in extra)),
        segments=(),
        vias=(),
        width_mm=80.0,
        height_mm=80.0,
        part_y_mm=(("U1", 40.0),),
        part_rotation=(("U1", rotation),) if rotation else (),
        part_flip=("U1",) if flipped else (),
    )
    return netlist, layout


def _keepout_findings(layout: BoardLayout, netlist: BoardNetlist) -> list[str]:
    return [
        finding.message
        for finding in run_virtual_drc(layout, netlist)
        if finding.check == "footprint_keepout"
    ]


@pytest.mark.parametrize("footprint", [ESP32, SENSOR])
@pytest.mark.parametrize("rotation", [0.0, 90.0, 180.0, 270.0])
@pytest.mark.parametrize("flipped", [False, True])
def test_virtual_keepout_sits_where_the_board_file_puts_it(
    footprint: str, rotation: float, flipped: bool, tmp_path: Path
) -> None:
    """The modelled polygon must be the zone KiCad reads from the board file."""
    netlist, layout = _one_module_layout(footprint, rotation, flipped)
    board_file = tmp_path / "module.kicad_pcb"
    board_file.write_text(render_board_from_layout(netlist, layout), encoding="utf-8")
    saved = next(fp for fp in read_saved_board(board_file).footprints if fp.reference == "U1")
    saved_zone = next(zone for zone in saved.zones if zone.is_keepout)
    assert not saved_zone.misplaced

    ((reference, is_flipped, keepout, polygon),) = placed_footprint_keepouts(layout)

    assert reference == "U1"
    assert is_flipped is flipped
    assert len(polygon) == len(saved_zone.outline)
    for (x, y), (saved_x, saved_y) in zip(polygon, saved_zone.outline, strict=True):
        assert x == pytest.approx(saved_x - BOARD_SHEET_ORIGIN_MM, abs=1e-3)
        assert y == pytest.approx(saved_y - BOARD_SHEET_ORIGIN_MM, abs=1e-3)
    # The file names only copper layers this two-layer board has; KiCad drops the others.
    assert set(keepout.placed_layers(flipped)) & {"F.Cu", "B.Cu"} == set(saved_zone.layers)


def test_rerouted_clover_has_no_keepout_finding() -> None:
    netlist = clover_netlist()

    assert _keepout_findings(compute_clover_board_layout(netlist, MOTTO), netlist) == []


def test_the_old_clover_strap_and_centre_via_are_flagged() -> None:
    netlist = clover_netlist()
    layout = compute_clover_board_layout(netlist, MOTTO)
    strap = dict(x1=20.75, y1=14.9, x2=21.75, y2=14.9, net_name="/GND", width_mm=0.2)
    old = replace(
        layout,
        segments=(
            *layout.segments,
            TrackSegment(layer="B.Cu", **strap),  # type: ignore[arg-type]
            # U1 is on the back and its keepout is one layer: the front is free.
            TrackSegment(layer="F.Cu", **strap),  # type: ignore[arg-type]
        ),
        vias=(*layout.vias, ViaSpec(x=21.0, y=15.6, net_name="/GND")),
    )

    assert _keepout_findings(old, netlist) == [
        "track [/GND] on B.Cu is inside the keepout area of U1",
        "via [/GND] is inside the keepout area of U1",
    ]


def test_copper_that_only_grazes_the_keepout_edge_is_left_to_kicad() -> None:
    # Front-side sensor at (40, 40): keepout x 38.625..41.375, y 38.675..41.325.
    netlist, layout = _one_module_layout(SENSOR, 0.0, False)

    def with_track(y: float) -> BoardLayout:
        return replace(
            layout,
            segments=(
                TrackSegment(
                    x1=39.5, y1=y, x2=40.5, y2=y, layer="F.Cu", net_name="/X", width_mm=0.2
                ),
            ),
        )

    # Copper edge 0.01 mm inside the area: float noise, not a finding.
    assert _keepout_findings(with_track(38.675 - 0.1 + 0.01), netlist) == []
    # Copper edge 0.05 mm inside: a real intrusion.
    assert _keepout_findings(with_track(38.675 - 0.1 + 0.05), netlist) == [
        "track [/X] on F.Cu is inside the keepout area of U1"
    ]
    # The same track on the other layer is outside a one-layer keepout.
    other_side = replace(
        layout,
        segments=(
            TrackSegment(
                x1=39.5, y1=40.0, x2=40.5, y2=40.0, layer="B.Cu", net_name="/X", width_mm=0.2
            ),
        ),
    )
    assert _keepout_findings(other_side, netlist) == []


def test_foreign_pads_in_an_antenna_keepout_are_flagged_but_own_pads_are_not() -> None:
    # ESP32 at (40, 40), unrotated: antenna keepout x 26..54, y 21.9..32.9, all layers.
    resistor = _part("R1", RESISTOR)
    header = _part("J1", HEADER)
    netlist, layout = _one_module_layout(ESP32, 0.0, False, extra=(resistor, header))
    inside = replace(
        layout,
        placements=((layout.placements[0][0], 40.0), (resistor, 30.0), (header, 50.0)),
        part_y_mm=(("U1", 40.0), ("R1", 27.0), ("J1", 26.0)),
        part_flip=("R1",),  # an SMD part on the back is still inside an all-layer area
    )
    outside = replace(inside, part_y_mm=(("U1", 40.0), ("R1", 60.0), ("J1", 60.0)))

    messages = _keepout_findings(inside, netlist)

    assert any("pad R1.1" in message for message in messages)
    assert any("pad R1.2" in message for message in messages)
    assert any("pad J1.1" in message for message in messages)
    assert not any("pad U1." in message for message in messages)
    # One finding per physical pad, not one per copper layer of a drilled pad.
    assert len(messages) == len(set(messages))
    assert _keepout_findings(outside, netlist) == []


def test_grid_router_goes_around_an_antenna_keepout() -> None:
    """Nothing but the keepout lies between the two resistors."""
    from pcbsmith.kicad.astar_router import route_net, with_route

    module = _part("U1", ESP32)
    left, right = _part("R1", RESISTOR), _part("R2", RESISTOR)
    netlist = BoardNetlist(
        components=(module, left, right),
        nets=(BoardNet(name="/SIG", nodes=(("R1", "2"), ("R2", "1"))),),
    )
    # ESP32 at (30, 35): antenna keepout x 16..44, y 16.9..27.9, every layer.
    layout = BoardLayout(
        placements=((module, 30.0), (left, 10.0), (right, 50.0)),
        segments=(),
        vias=(),
        width_mm=60.0,
        height_mm=50.0,
        part_y_mm=(("U1", 35.0), ("R1", 22.0), ("R2", 22.0)),
    )
    straight = replace(
        layout,
        segments=(
            TrackSegment(
                x1=10.825, y1=22.0, x2=49.175, y2=22.0,
                layer="F.Cu", net_name="/SIG", width_mm=0.3,
            ),
        ),
    )
    assert _keepout_findings(straight, netlist) == [
        "track [/SIG] on F.Cu is inside the keepout area of U1"
    ]

    result = route_net(layout, netlist, "/SIG")
    routed = with_route(layout, result)

    assert _keepout_findings(routed, netlist) == []
    assert result.length_mm > 41.0  # over the top on diagonals; straight is 38.35
    for segment in routed.segments:
        for y in (segment.y1, segment.y2):
            if 16.0 < min(segment.x1, segment.x2) and max(segment.x1, segment.x2) < 44.0:
                assert y < 16.9 or y > 27.9
