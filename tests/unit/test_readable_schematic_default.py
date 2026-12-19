"""The readable schematic as the default native-project schematic.

Offline tests cover automatic block grouping and the cases a 32-part circuit
exposed (a two-pin supply connector that shorted its rails, floating crosses on
undrawn pins). The live test prepares a real project through the normal
preparation step and lets KiCad's own netlist and ERC judge the drawing.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pcbsmith.native_project import NativeProjectSpec
from pcbsmith.schematic_autolayout import (
    CircuitPart,
    FunctionalBlock,
    ReadableSheet,
    SymbolGeometry,
    _bridge,
    _computed_facts,
    _join_blocks,
    _layout_block,
    _listed,
    derive_sheet,
    layout_sheet,
)

FIXTURE = Path(__file__).parents[1] / "fixtures/readable_schematic/clock-driver.json"
TWO_PIN = SymbolGeometry({"1": (0, 3.81, 270), "2": (0, -3.81, 90)}, (-1.0, -3.81, 1.0, 3.81))
HEADER = SymbolGeometry({"1": (-5.08, 0, 0), "2": (-5.08, -2.54, 0)}, (-1.27, -3.81, 1.27, 1.27))
NPN = SymbolGeometry(
    {"1": (2.54, -5.08, 90), "2": (-5.08, 0, 0), "3": (2.54, 5.08, 270)}, (-2.5, -2.5, 3.0, 2.5)
)
CHIP = SymbolGeometry(
    {
        "1": (-7.62, 2.54, 0),
        "2": (7.62, 2.54, 180),
        "3": (7.62, 0, 180),
        "4": (0, 7.62, 270),
        "5": (0, -7.62, 90),
        "6": (-7.62, -2.54, 0),
    },
    (-5.08, -5.08, 5.08, 5.08),
    frozenset({"6"}),
)
RAILS = {"+5V": "supply", "GND": "ground"}


def _circuit() -> dict[str, CircuitPart]:
    def part(ref: str, geometry: SymbolGeometry, *nets: str | None) -> CircuitPart:
        return CircuitPart(ref, ref + "v", {str(i): n for i, n in enumerate(nets, 1)}, geometry)

    return {
        "U1": part("U1", CHIP, "IN", "OUT_A", "OUT_B", "+5V", "GND", None),
        "U2": part("U2", CHIP, "OUT_B", "SPARE1", "SPARE2", "+5V", "GND", None),
        "J1": part("J1", HEADER, "+5V", "GND"),
        "C1": part("C1", TWO_PIN, "+5V", "GND"),
        "C2": part("C2", TWO_PIN, "+5V", "GND"),
        "C3": part("C3", TWO_PIN, "+5V", "GND"),
        "Q1": part("Q1", NPN, "GND", "BASE", "LOAD"),
        "R1": part("R1", TWO_PIN, "OUT_A", "BASE"),
        "R2": part("R2", TWO_PIN, "+5V", "LOAD"),
        "R3": part("R3", TWO_PIN, "IN", "GND"),
    }


def _derived() -> ReadableSheet:
    return derive_sheet(
        "Fixture",
        _circuit(),
        roles={"U1": "input-buffer with spare gates", "Q1": "load switch", "R1": "base limit"},
        board_positions={
            "U1": (10, 10),
            "U2": (40, 10),
            "J1": (0, 30),
            "C1": (12, 12),
            "C2": (41, 12),
            "C3": (1, 29),
        },
        power_nets=("+5V", "GND"),
    )


def test_blocks_are_derived_from_connectivity_roles_and_board_position() -> None:
    sheet = _derived()
    blocks = {b.id: b for b in sheet.blocks}
    # The base resistor sits between a six-pin chip and a transistor: the smaller stage owns it.
    assert blocks["block-q1"].members == ("Q1", "R1", "R2")
    # Each bypass capacitor joins the chip it sits beside; the one at the connector stays there.
    assert blocks["block-u1"].members == ("U1", "C1", "R3")
    assert blocks["block-u2"].members == ("U2", "C2")
    assert blocks["power"].members == ("J1", "C3")
    assert [b.id for b in sheet.blocks] == ["power", "block-u1", "block-u2", "block-q1"]
    assert blocks["block-u1"].title == "Input buffer"
    assert blocks["block-q1"].title == "Load switch"
    assert blocks["block-q1"].explanation == (
        "Q1 (Q1v) is the load switch. R1 (R1v) is the base limit and R2 (R2v) has no "
        'recorded role.\nIt shares OUT_A with "Input buffer".'
    )
    assert (sheet.supply_nets, sheet.ground_nets) == (("+5V",), ("GND",))
    assert _derived() == sheet


def test_circuit_without_any_ic_still_gets_blocks() -> None:
    parts = {
        "J1": CircuitPart("J1", "IN", {"1": "A", "2": "GND"}, HEADER),
        "R1": CircuitPart("R1", "1k", {"1": "A", "2": "B"}, TWO_PIN),
        "R2": CircuitPart("R2", "1k", {"1": "B", "2": "GND"}, TWO_PIN),
    }
    sheet = derive_sheet("Divider", parts, roles={}, board_positions={}, power_nets=("GND",))
    assert len(sheet.blocks) == 1 and set(sheet.blocks[0].members) == set(parts)
    assert sheet.ground_nets == ("GND",) and sheet.supply_nets == ()


def _owners(layout) -> dict[tuple[int, int], str]:
    owner: dict[tuple[int, int], str] = {}
    for net, edges in layout.edges.items():
        for edge in edges:
            for cell in edge:
                assert owner.setdefault(cell, net) == net, f"{cell} joins {owner[cell]} and {net}"
    return owner


def test_two_pin_supply_connector_keeps_its_rails_apart() -> None:
    """Regression: the supply and ground marks of a 1x02 header crossed and shorted the rails."""
    parts = _circuit()
    block = FunctionalBlock(id="power", title="Power", explanation="x", members=("J1", "C3"))
    layout = _layout_block(block, parts, RAILS, set())
    owner = _owners(layout)
    header = next(p for p in layout.parts if p.part.reference == "J1")
    assert header.rotation == 0
    assert {owner[pin.at] for pin in header.pins.values()} == {"+5V", "GND"}


def test_every_derived_block_is_electrically_exact_and_undrawn_pins_get_no_cross() -> None:
    parts = _circuit()
    for block in _derived().blocks:
        layout = _layout_block(block, parts, RAILS, set())
        owner = _owners(layout)
        for placed in layout.parts:
            for number, pin in placed.pins.items():
                if pin.net is None:
                    assert number in placed.part.geometry.undrawn
                    assert pin.at not in layout.no_connects
                else:
                    assert owner[pin.at] == pin.net
        assert layout.unrouted == []


def test_power_flag_sits_on_the_connector_pin_with_room_and_notes_get_a_frame() -> None:
    parts = _circuit()
    sheet = _derived().model_copy(update={"notes": ("First note.", "Second note.")})
    result = layout_sheet(
        sheet,
        parts,
        project_id="fixture",
        symbol_ids=dict.fromkeys(parts, "Project:Fixture"),
        footprints=dict.fromkeys(parts, ""),
        properties=dict.fromkeys(parts, ()),
        in_bom=dict.fromkeys(parts, True),
        flag_nets=("+5V", "GND"),
    )
    assert result.flag_rotations == {"+5V": 0, "GND": 180}
    jx, jy, *_ = result.placements["J1"]
    for x, y in result.flag_anchors.values():
        assert abs(x - jx) < 14 and abs(y - jy) < 5
    assert "design-notes" in result.block_bounds_mm
    assert any("First note." in item for item in result.items)


def test_new_fields_do_not_change_existing_specification_identity() -> None:
    spec = NativeProjectSpec.model_validate_json(FIXTURE.read_bytes())
    dumped = json.loads(spec.model_dump_json())
    assert "readable_sheet" not in dumped and "schematic_style" not in dumped
    assert not spec.hand_placed_schematic
    stubs = spec.model_copy(update={"schematic_style": "labelled-stubs"})
    assert stubs.hand_placed_schematic
    assert json.loads(stubs.model_dump_json())["schematic_style"] == "labelled-stubs"
    positioned = spec.model_copy(update={"power_flag_positions": {"+5V": (12.7, 12.7)}})
    assert positioned.hand_placed_schematic
    data = json.loads(FIXTURE.read_bytes())
    data["readable_sheet"] = {
        "title": "x",
        "blocks": [{"id": "a", "title": "A", "explanation": "a", "members": ["U1"]}],
    }
    with pytest.raises(ValueError, match="cover exactly"):
        NativeProjectSpec.model_validate(data)


def _kicad():
    from pcbsmith.kicad.cli import find_kicad_cli

    install = find_kicad_cli()
    if install is None:
        pytest.skip("Native KiCad is not installed")
    symbols = install.path.parent.parent / "share/kicad/symbols"
    if not (symbols / "Timer.kicad_sym").is_file():
        pytest.skip("Installed native symbol library is unavailable")
    return install, symbols


def test_preparation_draws_a_readable_schematic_by_default(tmp_path, monkeypatch) -> None:
    """Real KiCad: netlist equality is enforced by preparation; ERC must be silent."""
    from pcbsmith.native_project import prepare_native_project

    install, symbols = _kicad()
    monkeypatch.setattr("pcbsmith.board_job.require_library_worker", lambda: None)
    spec = NativeProjectSpec.model_validate_json(FIXTURE.read_bytes())
    schematic = prepare_native_project(spec, tmp_path / "native", symbols)
    record = json.loads((tmp_path / "native/schematic-layout.json").read_text("utf-8"))
    assert record["style"] == "readable" and record["blocks"] == "derived"
    assert record["nets_drawn_with_labels_only"] == []
    assert record["nets_wired_between_blocks"] == ["CLOCK"]
    assert set(record["block_bounds_mm"]) == {"power", "block-u1", "block-q1", "design-notes"}
    closure = json.loads((tmp_path / "native/netlist-vs-intent.json").read_text("utf-8"))
    assert closure["status"] == "passed"
    text = Path(schematic).read_text("utf-8")
    assert "CMOS astable clock" in text and "LED low side driver" in text
    assert text.count("(wire") > 20
    erc = tmp_path / "erc.json"
    subprocess.run(
        [
            str(install.path),
            "sch",
            "erc",
            "--format",
            "json",
            "--severity-all",
            "--output",
            str(erc),
            str(schematic),
        ],
        capture_output=True,
        check=False,
        timeout=180,
    )
    violations = [v for s in json.loads(erc.read_text("utf-8"))["sheets"] for v in s["violations"]]
    assert violations == []


def test_preparation_falls_back_to_labelled_stubs_and_records_why(tmp_path, monkeypatch) -> None:
    from pcbsmith.native_project import prepare_native_project

    _install, symbols = _kicad()
    monkeypatch.setattr("pcbsmith.board_job.require_library_worker", lambda: None)

    def refuse(*_args, **_kwargs):
        raise ValueError("no free position found")

    monkeypatch.setattr("pcbsmith.readable_schematic.readable_page", refuse)
    spec = NativeProjectSpec.model_validate_json(FIXTURE.read_bytes())
    prepare_native_project(spec, tmp_path / "native", symbols)
    record = json.loads((tmp_path / "native/schematic-layout.json").read_text("utf-8"))
    assert record["style"] == "labelled-stubs"
    assert record["reason"] == "automatic layout failed: no free position found"
    closure = json.loads((tmp_path / "native/netlist-vs-intent.json").read_text("utf-8"))
    assert closure["status"] == "passed"


def _line(*cells: tuple[int, int]) -> set[tuple[tuple[int, int], tuple[int, int]]]:
    return {(min(a, b), max(a, b)) for a, b in zip(cells, cells[1:], strict=False)}


def test_wire_between_blocks_crosses_another_net_only_straight_through_a_plain_run() -> None:
    # Net A is a horizontal run with a corner at x=10; net B has one piece above and one below.
    a = _line(*[(x, 5) for x in range(0, 11)], (10, 6), (10, 7))
    wiring = {"A": set(a), "B": _line((4, 0), (4, 1)) | _line((4, 9), (4, 10))}
    labels = [("A", (0, 5), "right"), ("B", (4, 1), "left"), ("B", (4, 9), "left")]
    kept, joined = _join_blocks(
        wiring, labels, set(), {(4, 0), (4, 10), (0, 5), (10, 7)}, set(), (-5, -5, 20, 20), {}, {}
    )
    assert joined == ["B"]
    assert [entry for entry in kept if entry[0] == "B"] and len(
        [e for e in kept if e[0] == "B"]
    ) == 1
    cells_b = {cell for edge in wiring["B"] for cell in edge}
    cells_a = {cell for edge in wiring["A"] for cell in edge}
    # Exactly one shared point, in the middle of A's straight run, passed straight through.
    assert cells_a & cells_b == {(4, 5)}
    assert {((4, 4), (4, 5)), ((4, 5), (4, 6))} <= wiring["B"]


def test_wire_between_blocks_never_passes_through_a_corner_junction_pin_or_name() -> None:
    owner = {(x, 5): "A" for x in range(3, 7)} | {(5, 6): "A"}
    beside = {
        (3, 5): {(4, 5)},
        (4, 5): {(3, 5), (5, 5)},
        (5, 5): {(4, 5), (6, 5), (5, 6)},  # junction
        (6, 5): {(5, 5)},
        (5, 6): {(5, 5)},
    }

    def path(column: int, pinned: set[tuple[int, int]]):
        return _bridge(
            {(column, 3)},
            {(column, 7)},
            {(column, 3)},
            "B",
            owner,
            beside,
            set(),
            __import__("collections").defaultdict(int),
            set(),
            pinned,
            (column, 0, column, 9),
            [],
        )

    assert path(4, set()) is not None  # plain run: may cross
    assert path(4, {(4, 5)}) is None  # a named or pinned point: may not
    assert path(5, set()) is None  # junction
    assert path(3, set()) is None and path(6, set()) is None  # wire ends


def test_notes_are_prose_with_values_worked_out_from_the_circuit() -> None:
    names = {"2": "TRIG", "6": "THRES", "7": "DISCH", "3": "OUT"}
    timer = SymbolGeometry(dict(CHIP.pins) | {"7": (0, 0, 0)}, CHIP.body, names=names)
    parts = {
        "U1": CircuitPart(
            "U1",
            "555",
            {"1": "GND", "2": "T", "3": "OUT", "4": "+5V", "5": None, "6": "T", "7": "D"},
            timer,
        ),
        "R1": CircuitPart("R1", "10k 1%", {"1": "+5V", "2": "D"}, TWO_PIN),
        "R2": CircuitPart("R2", "330k 1%", {"1": "D", "2": "T"}, TWO_PIN),
        "C1": CircuitPart("C1", "1uF 10% film", {"1": "T", "2": "GND"}, TWO_PIN),
        "R4": CircuitPart("R4", "1.8k", {"1": "+5V", "2": "A"}, TWO_PIN),
        "D1": CircuitPart("D1", "RED", {"1": "OUT", "2": "A"}, TWO_PIN, symbol="Device:LED"),
    }
    facts = _computed_facts(list(parts), parts, {"+5V"}, {"GND"})
    assert len(facts) == 2
    # ln2 x (10k + 2 x 330k) x 1u = 464.4 ms; high for (10k + 330k) / 670k = 51 %.
    assert "= 464 ms (2.15 Hz), with the output high for 51 % of each period" in facts[0]
    assert "C1 charges through R1 and R2, then discharges through R2 alone" in facts[0]
    assert "(5 V - VF) / 1.8 kΩ = 1.67 mA" in facts[1] and "assumption" in facts[1]
    # A changed value changes the sentence; an unreadable one removes it rather than guessing.
    parts["C1"] = CircuitPart("C1", "see BOM", {"1": "T", "2": "GND"}, TWO_PIN)
    assert len(_computed_facts(list(parts), parts, {"+5V"}, {"GND"})) == 1
    assert _listed([f"COUNT{i}" for i in (3, 1, 0, 2)]) == "COUNT0 to COUNT3"
    assert _listed(["B", "A"]) == "A and B"
    assert _listed(["N1", "N5", "X", "Q", "Z"]) == "N1, N5, Q and 2 more"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10k 1%", 10e3),
        ("4k7", 4.7e3),
        ("2R2", 2.2),
        ("4u7 16V", 4.7e-6),
        ("330R", 330.0),
        ("100nF", 100e-9),
        ("1uF 10% film", 1e-6),
        ("2.2k", 2.2e3),
        ("1M", 1e6),
        ("47", 47.0),
        ("1N4148", None),
        ("1.5k7", None),
        ("see BOM", None),
    ],
)
def test_component_values_are_read_exactly_or_not_at_all(text: str, expected: float | None) -> None:
    from pcbsmith.schematic_autolayout import _quantity

    got = _quantity(text)
    assert got is None if expected is None else got == pytest.approx(expected)


def test_only_a_series_resistor_is_reported_as_setting_led_current() -> None:
    """Regression (OrbitLeaf): a collector pull-up on the LEDs' shared node was reported as
    the resistor that sets each LED's current."""
    parts = {
        "R1": CircuitPart("R1", "2k2", {"1": "+5V", "2": "A1"}, TWO_PIN),
        "D1": CircuitPart("D1", "RED", {"1": "COL", "2": "A1"}, TWO_PIN, symbol="Device:LED"),
        "R9": CircuitPart("R9", "47k", {"1": "+5V", "2": "COL"}, TWO_PIN),
        "Q1": CircuitPart("Q1", "NPN", {"1": "GND", "2": "B", "3": "COL"}, NPN),
    }
    facts = _computed_facts(list(parts), parts, {"+5V"}, {"GND"})
    assert len(facts) == 1 and facts[0].startswith("R1 sets the current in D1")
    assert "2.2 kΩ = 1.36 mA" in facts[0]
    # A rail at or below the assumed forward voltage yields no figure at all.
    assert _computed_facts(list(parts), parts, {"2V"}, {"GND"}) == []


def test_identical_stages_get_distinct_titles_and_named_rails_are_rails() -> None:
    from pcbsmith.schematic_autolayout import rail_named

    parts = {}
    for i in (1, 2):
        parts[f"Q{i}"] = CircuitPart(f"Q{i}", "NPN", {"1": "GND", "2": f"B{i}", "3": f"C{i}"}, NPN)
        parts[f"R{i}"] = CircuitPart(f"R{i}", "1k", {"1": f"B{i}", "2": f"IN{i}"}, TWO_PIN)
    sheet = derive_sheet(
        "Pair",
        parts,
        roles={"Q1": "npn-switch", "Q2": "npn-switch"},
        board_positions={},
        power_nets=("GND",),
    )
    assert [b.title for b in sheet.blocks] == ["Npn switch (Q1)", "Npn switch (Q2)"]
    assert all(rail_named(n) for n in ("GND", "AGND", "+5V", "3V3", "12V"))
    assert not any(rail_named(n) for n in ("OUT1", "POWER_1MM", "SIG3", "V_SENSE"))


def test_prose_groups_alike_parts_and_reads_slugs_as_words() -> None:
    from pcbsmith.schematic_autolayout import _sentences

    parts = {
        "J1": CircuitPart("J1", "1mm force-left", {"1": "P"}, TWO_PIN),
        "C1": CircuitPart("C1", "100nF 10%", {"1": "P", "2": "GND"}, TWO_PIN),
        "R1": CircuitPart("R1", "2k2", {"1": "P", "2": "A"}, TWO_PIN),
        "R2": CircuitPart("R2", "2k2", {"1": "P", "2": "B"}, TWO_PIN),
        "R3": CircuitPart("R3", "1k", {"1": "P", "2": "C"}, TWO_PIN),
    }
    roles = {
        "J1": "force-left",
        "C1": "film-lowpass-capacitor-10percent",
        "R1": "led-current-limit",
        "R2": "led-current-limit",
    }
    assert _sentences(list(parts), parts, roles) == (
        "J1 is 1mm force-left. C1 (100nF 10%) is the film lowpass capacitor 10 %, "
        "R1 and R2 (2k2) each serve as led current limit and R3 (1k) has no recorded role."
    )


def test_passive_network_is_titled_by_its_nets_and_ground_pads_are_not_a_power_input() -> None:
    parts = {
        "J1": CircuitPart("J1", "IN", {"1": "IN1", "2": "GND"}, HEADER),
        "R1": CircuitPart("R1", "1k", {"1": "IN1", "2": "OUT1"}, TWO_PIN),
        "C1": CircuitPart("C1", "100nF", {"1": "OUT1", "2": "GND"}, TWO_PIN),
        "J9": CircuitPart("J9", "GND PAD", {"1": "GND"}, TWO_PIN),
    }
    sheet = derive_sheet(
        "RC",
        parts,
        roles={"R1": "filter-resistor-1percent"},
        board_positions={},
        power_nets=("GND",),
    )
    assert [(b.title, b.members) for b in sheet.blocks] == [
        ("Ground Connections", ("J9",)),
        ("IN1 and OUT1", ("R1", "J1", "C1")),
    ]


def test_bypass_capacitor_joins_the_part_whose_supply_pin_it_serves() -> None:
    """A regulator has three pins and a header has six; the capacitor belongs to the
    regulator on its supply net, never to a signal connector that happens to be near."""
    reg = SymbolGeometry(
        {"1": (0, -5.08, 90), "2": (5.08, 0, 180), "3": (-5.08, 0, 0)}, (-3.0, -2.5, 3.0, 2.5)
    )
    parts = {
        "U2": CircuitPart("U2", "LDO", {"1": "GND", "2": "+5V", "3": "VIN"}, reg),
        "J2": CircuitPart(
            "J2", "ISP", {"1": "A", "2": "+5V", "3": "B", "4": "C", "5": "D", "6": "GND"}, CHIP
        ),
        "R1": CircuitPart("R1", "1k", {"1": "A", "2": "B"}, TWO_PIN),
        "C1": CircuitPart("C1", "10uF", {"1": "VIN", "2": "GND"}, TWO_PIN),
    }
    sheet = derive_sheet(
        "Reg",
        parts,
        roles={},
        board_positions={"C1": (0, 0), "J2": (1, 0), "U2": (30, 0)},
        power_nets=("VIN", "+5V", "GND"),
    )
    blocks = {b.id: b.members for b in sheet.blocks}
    assert blocks["block-u2"] == ("U2", "C1") and "C1" not in blocks["block-j2"]


def test_neighbouring_pins_on_one_rail_are_joined_and_named_once() -> None:
    twin = SymbolGeometry(
        {"1": (-1.27, 7.62, 270), "2": (1.27, 7.62, 270), "3": (0, -7.62, 90), "4": (7.62, 0, 180)},
        (-5.08, -5.08, 5.08, 5.08),
    )
    parts = {
        "U1": CircuitPart("U1", "MCU", {"1": "+5V", "2": "+5V", "3": "GND", "4": "X"}, twin),
        "R1": CircuitPart("R1", "1k", {"1": "X", "2": "GND"}, TWO_PIN),
    }
    block = FunctionalBlock(id="b", title="B", explanation="x", members=("U1", "R1"))
    layout = _layout_block(block, parts, RAILS, set())
    _owners(layout)
    assert [net for net, _cell, _side in layout.labels].count("+5V") == 1
    # Both supply pins still reach the one named piece of wire.
    chip = next(p for p in layout.parts if p.part.reference == "U1")
    cells = {cell for edge in layout.edges["+5V"] for cell in edge}
    assert chip.pins["1"].end in cells and chip.pins["2"].end in cells
