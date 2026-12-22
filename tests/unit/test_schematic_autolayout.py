"""Automatic readable-schematic layout: electrical safety properties, no KiCad needed.

The drawing may never connect two nets or leave a pin unnamed. These tests
rebuild connectivity from the emitted geometry of a 555 astable (hub IC,
pull-up, series resistor, shunt capacitors, rail-to-rail bypass, single-pin
connectors, a no-connect pin) and compare it with the circuit.
"""

from __future__ import annotations

from collections import defaultdict

import pytest

from pcbsmith.schematic_autolayout import (
    CircuitPart,
    FunctionalBlock,
    ReadableSheet,
    SymbolGeometry,
    _components,
    _layout_block,
    _overlaps,
    layout_sheet,
)

TWO_PIN = SymbolGeometry({"1": (0, 3.81, 270), "2": (0, -3.81, 90)}, (-1.0, -3.81, 1.0, 3.81))
LED = SymbolGeometry({"1": (-3.81, 0, 0), "2": (3.81, 0, 180)}, (-3.81, -1.3, 3.81, 1.3))
PAD = SymbolGeometry({"1": (-5.08, 0, 0)}, (-5.08, -1.27, 1.27, 1.27))
TIMER = SymbolGeometry(
    {
        "1": (0, -10.16, 90),
        "8": (2.54, 10.16, 270),
        "2": (-10.16, -5.08, 0),
        "3": (10.16, 0, 180),
        "4": (-10.16, 5.08, 0),
        "5": (0, 10.16, 270),
        "6": (-10.16, -2.54, 0),
        "7": (-10.16, 2.54, 0),
    },
    (-7.62, -7.62, 7.62, 7.62),
)
RAILS = {"+5V": "supply", "GND": "ground"}


def _parts(control: str | None = "CONTROL") -> dict[str, CircuitPart]:
    def part(ref: str, value: str, geometry: SymbolGeometry, **pins: str | None) -> CircuitPart:
        return CircuitPart(ref, value, {k.lstrip("p"): v for k, v in pins.items()}, geometry)

    return {
        "U1": part(
            "U1",
            "NE555",
            TIMER,
            p1="GND",
            p2="TIMING",
            p3="OUT",
            p4="+5V",
            p5=control,
            p6="TIMING",
            p7="DISCH",
            p8="+5V",
        ),
        "R1": part("R1", "10k", TWO_PIN, p1="+5V", p2="DISCH"),
        "R2": part("R2", "10k", TWO_PIN, p1="DISCH", p2="TIMING"),
        "C1": part("C1", "47u", TWO_PIN, p1="TIMING", p2="GND"),
        "C2": part("C2", "10n", TWO_PIN, p1="CONTROL", p2="GND"),
        "C3": part("C3", "100n", TWO_PIN, p1="+5V", p2="GND"),
        "R3": part("R3", "2.2k", TWO_PIN, p1="+5V", p2="LED_A"),
        "D1": part("D1", "RED", LED, p1="OUT", p2="LED_A"),
        "J1": part("J1", "+5V", PAD, p1="+5V"),
        "J2": part("J2", "GND", PAD, p1="GND"),
    }


def _sheet() -> ReadableSheet:
    return ReadableSheet(
        title="Fixture timer",
        supply_nets=("+5V",),
        ground_nets=("GND",),
        blocks=(
            FunctionalBlock(id="power", title="Power", explanation="Input.", members=("J1", "J2")),
            FunctionalBlock(
                id="timer",
                title="Timer",
                explanation="Astable.\nSecond paragraph of the note.",
                members=("U1", "R1", "R2", "C1", "C2", "C3"),
            ),
            FunctionalBlock(id="led", title="LED", explanation="Indicator.", members=("R3", "D1")),
        ),
    )


def _block(block_id: str, parts: dict[str, CircuitPart] | None = None):
    sheet = _sheet()
    block = next(b for b in sheet.blocks if b.id == block_id)
    return _layout_block(block, parts or _parts(), RAILS, set())


@pytest.mark.parametrize("block_id", ["power", "timer", "led"])
def test_drawn_connectivity_equals_the_circuit(block_id: str) -> None:
    layout = _block(block_id)
    # No point of the drawing belongs to two nets, so nothing is shorted.
    owner: dict[tuple[int, int], str] = {}
    for net, edges in layout.edges.items():
        for edge in edges:
            for cell in edge:
                assert owner.setdefault(cell, net) == net, f"{cell} joins {owner[cell]} and {net}"
    # Every pin sits on wiring of its own net, and every connected piece of wiring
    # carries exactly one label naming that net: same-name labels join the pieces.
    label_cells = defaultdict(list)
    for net, cell, _justify in layout.labels:
        label_cells[net].append(cell)
    for placed in layout.parts:
        for pin in placed.pins.values():
            if pin.net is None:
                assert pin.at in layout.no_connects
                continue
            assert owner[pin.at] == pin.net
    for net, edges in layout.edges.items():
        for component in _components(edges):
            assert sum(cell in component for cell in label_cells[net]) == 1, net
    assert layout.unrouted == []


def test_parts_and_their_text_never_overlap() -> None:
    layout = _block("timer")
    for index, placed in enumerate(layout.parts):
        assert not _overlaps(placed, layout.parts[:index], 0.0), placed.part.reference


def test_rails_point_the_conventional_way_and_shunts_hang_from_their_node() -> None:
    layout = _block("timer")
    by_ref = {p.part.reference: p for p in layout.parts}
    for placed in layout.parts:
        if len(placed.pins) != 2:
            continue
        for pin in placed.pins.values():
            if pin.net == "+5V":
                assert pin.out == (0, -1), placed.part.reference
            if pin.net == "GND":
                assert pin.out == (0, 1), placed.part.reference
    # The timing capacitor hangs below the TRIG/THRES lane; the pull-up sits above DISCH.
    assert by_ref["C1"].origin[1] > by_ref["U1"].pins["2"].at[1]
    assert by_ref["R1"].origin[1] < by_ref["U1"].pins["7"].at[1]
    assert len(layout.markers) == sum(
        pin.net in RAILS for placed in layout.parts for pin in placed.pins.values()
    )


def test_unconnected_pin_gets_a_no_connect_and_no_wire() -> None:
    parts = _parts(control=None)
    parts["C2"] = CircuitPart("C2", "10n", {"1": "SPARE", "2": "GND"}, TWO_PIN)
    layout = _block("timer", parts)
    hub = next(p for p in layout.parts if p.part.reference == "U1")
    assert layout.no_connects == [hub.pins["5"].at]
    assert all(hub.pins["5"].at not in edge for edges in layout.edges.values() for edge in edges)


def _render(sheet: ReadableSheet):
    parts = _parts()
    return layout_sheet(
        sheet,
        parts,
        project_id="fixture",
        symbol_ids=dict.fromkeys(parts, "Project:Fixture"),
        footprints=dict.fromkeys(parts, ""),
        properties=dict.fromkeys(parts, ()),
        in_bom=dict.fromkeys(parts, True),
        flag_nets=("+5V", "GND"),
    )


def test_sheet_is_deterministic_packed_and_flags_sit_on_the_supply_connectors() -> None:
    first, second = _render(_sheet()), _render(_sheet())
    assert first.items == second.items
    assert first.paper == "A4"
    assert set(first.placements) == set(_parts())
    boxes = list(first.block_bounds_mm.values())
    for i, a in enumerate(boxes):
        assert a[0] >= 10 and a[1] >= 10 and a[2] <= 287 and a[3] <= 200
        # Nothing sits on KiCad's title block in the bottom-right corner.
        assert a[2] <= 297 - 124 or a[3] <= 210 - 48
        for b in boxes[:i]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    assert set(first.flag_anchors) == {"+5V", "GND"}
    # The timer output reaches the LED block as a drawn wire, named once.
    assert first.joined_nets == ("OUT",)
    assert sum('(label "OUT"' in item for item in first.items) == 1
    for net, ref in (("+5V", "J1"), ("GND", "J2")):
        x, y, *_ = first.placements[ref]
        fx, fy = first.flag_anchors[net]
        assert abs(fx - x) < 12 and abs(fy - y) < 6
    for x, y, *_ in first.placements.values():
        assert abs(x / 1.27 - round(x / 1.27)) < 1e-6 and abs(y / 1.27 - round(y / 1.27)) < 1e-6


def test_blocks_must_cover_exactly_the_circuit() -> None:
    sheet = _sheet()
    missing = sheet.model_copy(update={"blocks": sheet.blocks[1:]})
    with pytest.raises(ValueError, match="cover exactly"):
        _render(missing)
    with pytest.raises(ValueError, match="unique"):
        ReadableSheet(
            title="x",
            blocks=(
                FunctionalBlock(id="a", title="A", explanation="a", members=("R1",)),
                FunctionalBlock(id="b", title="B", explanation="b", members=("R1",)),
            ),
        )
    with pytest.raises(ValueError, match="both a supply and a ground"):
        ReadableSheet(
            title="x",
            supply_nets=("GND",),
            ground_nets=("GND",),
            blocks=(FunctionalBlock(id="a", title="A", explanation="a", members=("R1",)),),
        )


def test_neighbouring_supply_pins_have_readable_names_and_one_mark_per_rail():
    """Trial board 2026-12-22: VINT lay over VM, and GND was written twice on one spot."""
    from pcbsmith.schematic_autolayout import _clear_of_names, _label_cells

    marks = [("VINT", (10, 5), "supply", 4.0)]
    path = _clear_of_names([(12, 5)], "VM", "supply", marks, {})
    assert path[0] == (12, 5) and len(path) > 1
    assert not _label_cells("VM", path[-1], "left") & _label_cells("VINT", (10, 5), "left")
    # Boxed in: the name stays where it was rather than crossing foreign wire.
    assert _clear_of_names([(12, 5)], "VM", "supply", marks, {(12, 4): "SCL"}) == [(12, 5)]
    # A ground mark does not land on the next ground pin.
    assert _clear_of_names([(3, 7)], "GND", "ground", [], {(3, 7): "GND"}) == [(3, 7), (3, 8)]
