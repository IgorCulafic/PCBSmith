"""Defects found while reviewing the December stabilization work: each stays fixed."""

from __future__ import annotations

import pytest
from tests.unit.test_board_geometry_rules import board, gnd_zone, module, rules

from pcbsmith.calculators.passive import parse_capacitance_value, read_quantity
from pcbsmith.netlist_rules import _rated_volts

EDGE = module(25, "(xy 17 0) (xy 33 0) (xy 33 8) (xy 17 8)")


def test_replay_sees_an_extra_part_and_a_deleted_wire(tmp_path, monkeypatch):
    from tests.unit.test_readable_schematic_default import FIXTURE, _kicad

    from pcbsmith.kicad.library import QuotedString, _atom, parse_sexpr, serialize_sexpr
    from pcbsmith.native_project import (
        NativeProjectSpec,
        prepare_native_project,
        replay_electrical_review,
        require_schematic_connectivity,
    )

    _, symbols = _kicad()
    monkeypatch.setattr("pcbsmith.board_job.require_library_worker", lambda: None)
    spec = NativeProjectSpec.model_validate_json(FIXTURE.read_bytes())
    project = tmp_path / "native"
    sheet = prepare_native_project(spec, project, symbols)
    before = sorted(p.relative_to(project) for p in project.rglob("*"))
    require_schematic_connectivity(spec, sheet)
    assert sorted(p.relative_to(project) for p in project.rglob("*")) == before

    original = sheet.read_text(encoding="utf-8")
    tree = parse_sexpr(original)
    wires = [n for n in tree if isinstance(n, list) and n and _atom(n[0]) == "wire"]
    assert wires
    sheet.write_text(serialize_sexpr([n for n in tree if not any(n is w for w in wires)]),
                     encoding="utf-8")
    replay_electrical_review(spec, sheet)  # judges the specification, so it cannot notice
    with pytest.raises(ValueError, match="wiring differs"):
        require_schematic_connectivity(spec, sheet)

    tree = parse_sexpr(original)
    fitted = next(n for n in tree if isinstance(n, list) and _atom(n[0]) == "symbol"
                  and "R2" in serialize_sexpr(n))
    text = serialize_sexpr(fitted).replace('"R2"', '"R99"')
    extra = parse_sexpr(text)
    assert isinstance(extra[0], (str, QuotedString))
    sheet.write_text(serialize_sexpr([*tree, extra]), encoding="utf-8")
    with pytest.raises(ValueError, match="undeclared parts: R99"):
        replay_electrical_review(spec, sheet)


def filled(points: str) -> str:
    return (gnd_zone(pts=points)[:-1]
            + f' (filled_polygon (layer "F.Cu") (pts {points})))')


@pytest.mark.parametrize(("points", "flagged"), [
    ("(xy 0 0) (xy 50 0) (xy 50 40) (xy 0 40)", True),  # covers the keepout whole
    ("(xy 0 2) (xy 50 2) (xy 50 5) (xy 0 5)", True),  # crosses it, no corner inside
    ("(xy 20 2) (xy 30 2) (xy 30 5) (xy 20 5)", True),  # lies inside it
    ("(xy 0 8) (xy 50 8) (xy 50 40) (xy 0 40)", False),  # ends on its edge
])
def test_pour_in_an_antenna_keepout(tmp_path, points, flagged):
    result = rules(board(tmp_path, EDGE, filled(points)), only="14.10")
    assert result == ([("14.10", "blocker")] if flagged else [])


@pytest.mark.parametrize(("text", "expected"), [
    ("4,7k", 4700), ("R47", 0.47), ("10UF", 1e-5), ("22P", 2.2e-11), ("10MEG", 1e7),
    ("100nF50V", 1e-7), ("10k\u00b11%", 1e4), ("4k7", 4700), ("10 \u2126", 10), ("2R2", 2.2),
    ("1,000", None), ("1N4148", None), ("see BOM", None), ("BC847", None), ("", None),
    ("74HC595", None), ("16MHz", None),
])
def test_values_as_people_write_them(text, expected):
    got = read_quantity(text)
    assert got is None if expected is None else got == pytest.approx(expected)


@pytest.mark.parametrize(("text", "volts"), [
    ("100n 50V", 50), ("10uF 6V3", 6.3), ("10uF 6,3V", 6.3), ("100nF50V", 50), ("6.3 V", 6.3),
    ("100n X7R", None), ("GRM188R71H104KA93", None),
])
def test_capacitor_rating_spellings(text, volts):
    assert _rated_volts(text) == volts


@pytest.mark.parametrize(("text", "expected"), [
    ("100n/50V", (1e-7, 50.0)), ("10uF X5R 16V", (1e-5, 16.0)), ("100n 50V 10%", (1e-7, 50.0)),
    ("47u 6V3", (4.7e-5, 6.3)), ("4u7 X7S", (4.7e-6, None)),
])
def test_strict_capacitor_parser(text, expected):
    nominal, volts = parse_capacitance_value(text)[:2]
    assert nominal == pytest.approx(expected[0])
    assert volts == expected[1]


@pytest.mark.parametrize("text", ["100n 50V 16V", "100n blue", "abc", "100n X7R X5R"])
def test_strict_capacitor_parser_still_refuses(text):
    with pytest.raises(ValueError, match="Unparseable"):
        parse_capacitance_value(text)


def test_peg_holes_count_for_parts_on_the_back():
    from types import SimpleNamespace

    from pcbsmith.predesign_preparation import _board_holes

    pads = [{"x_mm": 2.0, "y_mm": 1.0, "drill_mm": 1.1}, {"x_mm": 0, "y_mm": 0, "drill_mm": 0}]

    def holes(side: str, angle: float) -> tuple[tuple[float, float, float], ...]:
        spec = SimpleNamespace(parts=[SimpleNamespace(
            reference="J1", board_at=(10.0, 20.0, angle), side=side)])
        return _board_holes(spec, [{"reference": "J1", "cad_pads": pads}])["J1"]

    assert holes("front", 0) == ((12, 21, 1.1),)
    assert holes("back", 0) == ((8, 21, 1.1),)
    assert holes("front", 90)[0] == pytest.approx((11, 18, 1.1))




def test_a_missing_fact_is_named_in_the_coverage():
    from tests.unit.test_netlist_rules import c, crystal, part
    from tests.unit.test_netlist_topology_rules import chip

    from pcbsmith.netlist_rules import check_netlist_rules

    coverage: dict = {}
    loads = [c("C1", "XIN", "GND", "see BOM"), c("C2", "XOUT", "GND", "18p")]
    check_netlist_rules([crystal(), *loads], coverage=coverage)
    assert any("unreadable" in item for item in coverage["7.11"]["missing"])

    coverage = {}
    out = part("U1", "MCU:Generic", "x", {"1": ("VDD", "power_in", "V_A"),
                                          "2": ("GND", "power_in", "GND"),
                                          "3": ("OUT", "output", "SIG")})
    check_netlist_rules([out, chip("U2", vdd="V_B", IN=("IN", "input", "SIG"))], coverage=coverage)
    assert coverage["7.19"]["status"] != "passed"


def test_only_a_supplied_net_is_drawn_as_a_rail(monkeypatch):
    from types import SimpleNamespace

    from pcbsmith import readable_schematic as module

    def fitted(ref, symbol, pins, kind="passive"):
        return SimpleNamespace(
            reference=ref, symbol=symbol, pins=pins, role="", board_at=(0, 0, 0), populated=True,
            geometry=SimpleNamespace(kinds=dict.fromkeys(pins, kind)))

    parts = [fitted("J1", "Connector_Generic:Conn_01x02", {"1": "CELL", "2": "GND"}),
             fitted("R1", "Device:R", {"1": "CELL", "2": "TAP"}),
             fitted("R2", "Device:R", {"1": "TAP", "2": "GND"}),
             fitted("U1", "Logic:Chip", {"1": "CORE"}, "power_in")]
    spec = SimpleNamespace(
        parts=parts, driven_power_nets=(), readable_sheet=None, title="", notes=(),
        net_voltages={"CELL": 4.2, "TAP": 2.1, "CORE": 1.1})
    seen = {}
    monkeypatch.setattr(module, "derive_sheet", lambda *a, **kw: (
        seen.update(kw), SimpleNamespace(notes=("kept",)))[1])
    module.sheet_for(spec, {p.reference: p for p in parts})
    assert set(seen["power_nets"]) == {"CELL", "CORE", "GND"}  # not the divider tap
