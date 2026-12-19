from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from uuid import UUID

from pcbsmith.kicad.board import (
    BoardComponent,
    BoardLayout,
    BoardNet,
    BoardNetlist,
    TrackSegment,
    ViaSpec,
    render_board_from_layout,
)
from pcbsmith.kicad.clover_board import (
    BOARD_H,
    BOARD_W,
    clover_outline,
    clover_silk_graphics,
    compute_clover_board_layout,
)
from pcbsmith.kicad.export_clover import U1_PIN_NETS, U2_PIN_NETS
from pcbsmith.kicad.saved_board import read_saved_board

FOOTPRINTS = {
    "P1": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "U1": "Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm",
    "U2": "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm",
    **{f"C{i}": "Capacitor_SMD:C_0603_1608Metric" for i in range(1, 6)},
    **{f"R{i}": "Resistor_SMD:R_0603_1608Metric" for i in range(1, 7)},
    **{f"D{i}": "LED_SMD:LED_0603_1608Metric" for i in range(1, 5)},
}
MOTTO = "Luck be with 'ye"
UUID_PATTERN = re.compile(r'\(uuid\s+"?([0-9a-f-]{36})"?\)')

# (reference, pin-1 net, pin-2 net) for the two-pin parts, mirroring the
# schematic exporter's passives table (LED pin 1 = cathode, rule 8.4).
TWO_PIN_NETS = (
    ("P1", "VDD", "GND"),
    ("C1", "REGOUT", "GND"),
    ("C2", "VDD", "GND"),
    ("C3", "CPOUT", "GND"),
    ("C4", "VDD", "GND"),
    ("C5", "VDD", "GND"),
    ("R1", "VDD", "SDA"),
    ("R2", "VDD", "SCL"),
    ("R3", "LEAF_NE", "LEAF_NE_A"),
    ("R4", "LEAF_NW", "LEAF_NW_A"),
    ("R5", "LEAF_SW", "LEAF_SW_A"),
    ("R6", "LEAF_SE", "LEAF_SE_A"),
    ("D1", "GND", "LEAF_NE_A"),
    ("D2", "GND", "LEAF_NW_A"),
    ("D3", "GND", "LEAF_SW_A"),
    ("D4", "GND", "LEAF_SE_A"),
)


def _netlist() -> BoardNetlist:
    nodes: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for pin, net in U1_PIN_NETS.items():
        nodes[net].append(("U1", str(pin)))
    for pin, net in U2_PIN_NETS.items():
        nodes[net].append(("U2", str(pin)))
    for reference, net_one, net_two in TWO_PIN_NETS:
        nodes[net_one].append((reference, "1"))
        nodes[net_two].append((reference, "2"))
    return BoardNetlist(
        components=tuple(
            BoardComponent(
                reference=reference,
                value=reference,
                footprint=footprint,
                uuid_path=f"uuid-{reference}",
            )
            for reference, footprint in FOOTPRINTS.items()
        ),
        nets=tuple(
            BoardNet(name=f"/{name}", nodes=tuple(pins))
            for name, pins in sorted(nodes.items())
        ),
    )


def _segments_intersect(
    a: tuple[tuple[float, float], tuple[float, float]],
    b: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    (ax1, ay1), (ax2, ay2) = a
    (bx1, by1), (bx2, by2) = b

    def orient(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> float:
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    d1 = orient(bx1, by1, bx2, by2, ax1, ay1)
    d2 = orient(bx1, by1, bx2, by2, ax2, ay2)
    d3 = orient(ax1, ay1, ax2, ay2, bx1, by1)
    d4 = orient(ax1, ay1, ax2, ay2, bx2, by2)
    return d1 * d2 < 0 and d3 * d4 < 0


def test_outline_is_closed_simple_and_inside_the_sheet() -> None:
    points = clover_outline()

    assert len(points) > 100  # smooth arc sampling
    assert len(set(points)) == len(points)  # no duplicate vertices
    for x, y in points:
        assert 0.0 <= x <= BOARD_W
        assert 0.0 <= y <= BOARD_H
    # The polygon must be simple: no two non-adjacent edges intersect.
    edges = [
        (points[i], points[(i + 1) % len(points)]) for i in range(len(points))
    ]
    crossings = [
        (i, j)
        for i in range(len(edges))
        for j in range(i + 2, len(edges))
        if not (i == 0 and j == len(edges) - 1)
        and _segments_intersect(edges[i], edges[j])
    ]
    assert crossings == []


def test_silk_art_has_four_leaves_a_stem_and_the_motto() -> None:
    first = clover_silk_graphics(20.0, MOTTO)
    second = clover_silk_graphics(20.0, MOTTO)

    assert first == second
    polys = [graphic for graphic in first if "gr_poly" in graphic]
    assert len(polys) == 12  # 4 leaves x (2 lobes + 1 wedge)
    assert any("gr_line" in graphic for graphic in first)
    assert any(MOTTO in graphic for graphic in first)
    uuids = [UUID_PATTERN.search(graphic).group(1) for graphic in first]
    assert len(uuids) == len(set(uuids))
    assert all(UUID(value).version == 5 for value in uuids)


def test_layout_places_backside_parts_and_routes_every_leaf() -> None:
    layout = compute_clover_board_layout(_netlist(), MOTTO)

    # Sensor and MCU live on the back with the support passives.
    for reference in ("U1", "U2", "C1", "C2", "C3", "C4", "C5", "R1", "R2"):
        assert reference in layout.part_flip
    # LEDs and their resistors stay on the art face.
    for reference in ("D1", "D2", "D3", "D4", "R3", "R4", "R5", "R6"):
        assert reference not in layout.part_flip
    assert set(layout.hide_references) >= {"D1", "D2", "D3", "D4"}

    routed_nets = {segment.net_name for segment in layout.segments}
    for leaf in ("NE", "NW", "SW", "SE"):
        assert f"/LEAF_{leaf}" in routed_nets
        assert f"/LEAF_{leaf}_A" in routed_nets
    for net in ("/SDA", "/SCL", "/INT", "/REGOUT", "/CPOUT", "/VDD", "/GND"):
        assert net in routed_nets

    zone_nets = [net for net, _layer, _rect in layout.zones]
    assert zone_nets.count("/VDD") == 2
    assert zone_nets.count("/GND") == 1
    assert layout.outline == clover_outline()


def test_complete_clover_board_render_is_repeatable_with_unique_uuids() -> None:
    netlist = _netlist()
    first = render_board_from_layout(
        netlist,
        compute_clover_board_layout(netlist, MOTTO),
    )
    second = render_board_from_layout(
        netlist,
        compute_clover_board_layout(netlist, MOTTO),
    )
    uuids = UUID_PATTERN.findall(first)

    assert first == second
    assert uuids
    assert len(uuids) == len(set(uuids))
    assert all(UUID(value).version == 5 for value in uuids)


def _gap_to_box(box: tuple[float, float, float, float], x: float, y: float) -> float:
    """Distance from a point to an axis-aligned box (0 inside)."""
    x0, y0, x1, y1 = box
    return math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1))


def _sensor_keepout_intrusions(layout: BoardLayout, tmp_path: Path) -> list[str]:
    """Copper that KiCad reports as items_not_allowed in U1's footprint keepout.

    Reads the keepout back from the rendered board, so the test follows the real
    footprint zone at the real pose (rulebook 14.16), not a copied rectangle.
    """
    board_file = tmp_path / "clover.kicad_pcb"
    board_file.write_text(
        render_board_from_layout(_netlist(), layout), encoding="utf-8"
    )
    board = read_saved_board(board_file)
    sensor = next(fp for fp in board.footprints if fp.reference == "U1")
    keepouts = [zone for zone in sensor.zones if zone.is_keepout]
    assert keepouts, "the InvenSense footprint lost its no-copper keepout"

    found: list[str] = []
    for zone in keepouts:
        assert not zone.misplaced
        xs = [x for x, _y in zone.outline]
        ys = [y for _x, y in zone.outline]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        # The part sits at the board centre line; the zone must be under it.
        assert x0 < sensor.x < x1 and y0 < sensor.y < y1

        box = (x0, y0, x1, y1)

        if zone.forbids("tracks"):
            for segment in board.segments:
                if segment.layer not in zone.layers:
                    continue
                steps = max(1, math.ceil(segment.length / 0.02))
                nearest = min(
                    _gap_to_box(
                        box,
                        segment.x1 + (segment.x2 - segment.x1) * step / steps,
                        segment.y1 + (segment.y2 - segment.y1) * step / steps,
                    )
                    for step in range(steps + 1)
                )
                if nearest < segment.width / 2:
                    found.append(f"track {segment.net} on {segment.layer}")
        if zone.forbids("vias"):
            for via in board.vias:
                if _gap_to_box(box, via.x, via.y) < via.size / 2:
                    found.append(f"via {via.net}")
    return found


def test_no_copper_enters_the_sensor_keepout(tmp_path: Path) -> None:
    """The MPU-6050 footprint forbids tracks and vias under the package.

    Live KiCad DRC rejected the first clover routing with six items_not_allowed
    errors once footprint keepouts were embedded at the part (2026-12-14): the
    AD0/FSYNC ground straps ran inside the pad ring to a centre ground via.
    """
    layout = compute_clover_board_layout(_netlist(), MOTTO)

    assert _sensor_keepout_intrusions(layout, tmp_path) == []
    # Both strap pins still reach ground by explicit copper.
    gnd_ends = {
        (segment.x1, segment.y1)
        for segment in layout.segments
        if segment.net_name == "/GND" and segment.layer == "B.Cu"
    } | {
        (segment.x2, segment.y2)
        for segment in layout.segments
        if segment.net_name == "/GND" and segment.layer == "B.Cu"
    }
    assert (20.75, 14.05) in gnd_ends  # AD0, pad 9
    assert (21.75, 14.05) in gnd_ends  # FSYNC, pad 11


def test_sensor_keepout_check_fires_on_the_old_centre_via(tmp_path: Path) -> None:
    layout = compute_clover_board_layout(_netlist(), MOTTO)
    old = replace(
        layout,
        segments=(
            *layout.segments,
            TrackSegment(
                x1=20.75, y1=14.9, x2=21.75, y2=14.9,
                layer="B.Cu", net_name="/GND", width_mm=0.2,
            ),
            # The same strap on the front is allowed: the keepout is back-only.
            TrackSegment(
                x1=20.75, y1=14.9, x2=21.75, y2=14.9,
                layer="F.Cu", net_name="/GND", width_mm=0.2,
            ),
        ),
        vias=(*layout.vias, ViaSpec(x=21.0, y=15.6, net_name="/GND")),
    )

    assert _sensor_keepout_intrusions(old, tmp_path) == [
        "track /GND on B.Cu",
        "via /GND",
    ]
