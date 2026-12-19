"""Scoped custom DRC rules that ship with a project (rulebook 5.7)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from pcbsmith.circuit.intent import classify_circuit_intent
from pcbsmith.circuit.topologies import select_topology
from pcbsmith.generation.thermometer import compose_thermometer
from pcbsmith.kicad.export_thermometer import export_thermometer_to_kicad
from pcbsmith.kicad.library import _atom, _children, load_footprint
from pcbsmith.kicad.project_rules import (
    FOOTPRINT_RULE_EXCEPTIONS,
    USB4105_FOOTPRINT,
    project_rule_notes,
    render_custom_rules,
    write_custom_rules,
)
from pcbsmith.rule_profiles import DEFAULT_PCB_RULE_PROFILE

RESISTOR = "Resistor_SMD:R_0603_1608Metric"
THERMOMETER_REQUEST = (
    "A thermometer shaped board with an ESP32-C3, an SHT31 temperature and "
    "humidity sensor and a 16 LED mercury column"
)


def test_boards_without_an_excepted_footprint_get_no_rule_file(tmp_path: Path) -> None:
    project_file = tmp_path / "Plain.kicad_pro"

    assert render_custom_rules([RESISTOR, None, ""]) is None
    assert write_custom_rules(project_file, [RESISTOR]) is None
    assert not project_file.with_suffix(".kicad_dru").exists()
    assert project_rule_notes([RESISTOR]) == ()


def test_usb_c_rule_is_scoped_to_the_receptacle_only(tmp_path: Path) -> None:
    project_file = tmp_path / "Usb.kicad_pro"

    rules_file = write_custom_rules(project_file, [RESISTOR, USB4105_FOOTPRINT, USB4105_FOOTPRINT])

    assert rules_file == tmp_path / "Usb.kicad_dru"
    assert rules_file.read_text(encoding="utf-8") == (
        "(version 1)\n"
        '(rule "USB4105 pad to own locating hole"\n'
        f"  (condition \"A.memberOfFootprint('{USB4105_FOOTPRINT}') && "
        f"B.memberOfFootprint('{USB4105_FOOTPRINT}')\")\n"
        "  (constraint hole_clearance (min 0.19mm)))\n"
    )
    (note,) = project_rule_notes([USB4105_FOOTPRINT])
    assert "0.19 mm" in note and "0.1944 mm" in note and "fabricator" in note


def _pad_to_hole_gaps(library_id: str) -> list[float]:
    """Exact copper-to-hole gap from every SMD roundrect pad to every NPTH hole."""
    tree = load_footprint(library_id).tree
    holes: list[tuple[float, float, float]] = []
    pads: list[tuple[float, float, float, float, float]] = []
    for pad in _children(tree, "pad"):
        kind, shape = _atom(pad[2]), _atom(pad[3])
        at = _children(pad, "at")[0]
        size = _children(pad, "size")[0]
        x, y = float(_atom(at[1])), float(_atom(at[2]))
        width, height = float(_atom(size[1])), float(_atom(size[2]))
        if kind == "np_thru_hole":
            drill = float(_atom(_children(pad, "drill")[0][1]))
            holes.append((x, y, drill / 2))
        elif kind == "smd" and shape == "roundrect":
            assert len(at) == 3, "rotated pads need the angle applied"
            ratio = float(_atom(_children(pad, "roundrect_rratio")[0][1]))
            pads.append((x, y, width, height, ratio * min(width, height)))
    assert holes and pads
    gaps: list[float] = []
    for hole_x, hole_y, hole_radius in holes:
        for x, y, width, height, corner in pads:
            dx = max(abs(hole_x - x) - (width / 2 - corner), 0.0)
            dy = max(abs(hole_y - y) - (height / 2 - corner), 0.0)
            gaps.append(math.hypot(dx, dy) - corner - hole_radius)
    return gaps


def test_usb_c_exception_matches_the_library_footprint() -> None:
    """The floor tracks the real land pattern: tighter fails, looser is not needed."""
    (exception,) = [
        item for item in FOOTPRINT_RULE_EXCEPTIONS if item.footprint == USB4105_FOOTPRINT
    ]
    smallest = min(_pad_to_hole_gaps(USB4105_FOOTPRINT))

    # KiCad 10.0.6 reports "actual 0.1944 mm" for this pair.
    assert smallest == pytest.approx(exception.measured_mm, abs=5e-4)
    assert exception.minimum_mm <= smallest
    assert smallest - exception.minimum_mm < 0.01, "the floor sits just under the real gap"
    # The exception exists only because the land pattern misses the board rule.
    assert exception.board_minimum_mm == (
        DEFAULT_PCB_RULE_PROFILE.fab_spacing.minimum_hole_to_copper_mm
    )
    assert smallest < exception.board_minimum_mm


def test_thermometer_export_ships_the_rule_file_beside_the_project(tmp_path: Path) -> None:
    intent = classify_circuit_intent(THERMOMETER_REQUEST)
    circuit = compose_thermometer(intent, select_topology(intent))

    artifacts = export_thermometer_to_kicad(circuit, tmp_path, project_name="Thermo")

    rules_file = Path(artifacts["project_file"]).with_suffix(".kicad_dru")
    assert rules_file.name == "Thermo.kicad_dru"
    assert "hole_clearance (min 0.19mm)" in rules_file.read_text(encoding="utf-8")
