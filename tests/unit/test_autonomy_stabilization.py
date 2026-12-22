"""Boundary regressions for the December autonomous design review."""

import json
from dataclasses import replace

import pytest
from tests.unit.test_board_geometry_rules import board, module, rules
from tests.unit.test_netlist_rules import (
    ams,
    buck,
    budget,
    carded,
    catch,
    check_netlist_rules,
    coil,
    esp_module,
    heat,
    part,
    usb,
)

from pcbsmith.kicad.native_edits import NativeEdit, apply_native_edits
from pcbsmith.kicad.saved_board import read_saved_board

MODULE = module(25, "(xy 17 0) (xy 33 0) (xy 33 8) (xy 17 8)")
TRACK = '(segment (start 34 3) (end 34 5) (width 0.25) (layer "B.Cu") (net "/EN"))'


def test_edited_module_carries_its_keepout(tmp_path):
    path = board(tmp_path, MODULE, TRACK)
    assert not rules(path, only="14.10")
    moved, _ = apply_native_edits(
        path.read_bytes(), (NativeEdit(kind="component", target="U1", position_mm=(27, 20)),),
        maximum_displacement_mm=3, maximum_changed_objects=1,
    )
    path.write_bytes(moved)
    assert read_saved_board(path).footprints[0].zones[0].outline[0] == (19, 0)
    assert rules(path, only="14.10") == [("14.10", "blocker")]


def test_rotated_module_carries_its_keepout_and_respects_budget(tmp_path):
    path = board(tmp_path, MODULE)
    payload = path.read_bytes()
    edits = (NativeEdit(kind="component", target="U1", position_mm=(25, 20), rotation_deg=90),)
    with pytest.raises(ValueError, match="displacement"):
        apply_native_edits(payload, edits, maximum_displacement_mm=15, maximum_changed_objects=1)
    path.write_bytes(apply_native_edits(
        payload, edits, maximum_displacement_mm=40, maximum_changed_objects=1,
    )[0])
    assert read_saved_board(path).footprints[0].zones[0].outline[0] == (5, 28)
    reverse = (NativeEdit(kind="component", target="U1", position_mm=(25, 20), rotation_deg=0),)
    path.write_bytes(apply_native_edits(
        path.read_bytes(), reverse, maximum_displacement_mm=40, maximum_changed_objects=1,
    )[0])
    assert read_saved_board(path).footprints[0].zones[0].outline[0] == (17, 0)


@pytest.mark.parametrize("item", [
    TRACK.replace("34 ", "33.05 "),
    '(via (at 33.2 4) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "/EN"))',
])
def test_copper_edge_enters_keepout(tmp_path, item):
    assert rules(board(tmp_path, MODULE, item), only="14.10") == [("14.10", "blocker")]
    assert not rules(board(tmp_path, MODULE, TRACK.replace("34 ", "33.125 ")), only="14.10")


def test_unfitted_controller_cannot_satisfy_usb():
    pd = part("U3", "Interface_USB:FUSB302B", "PD", {
        "1": ("CC1", "bidirectional", "CC1"), "2": ("CC2", "bidirectional", "CC2"),
    }, populated=False)
    assert len([f for f in check_netlist_rules([usb({}), pd]) if f.rule == "7.8"]) == 2


def test_unfitted_radio_draws_no_current():
    ap = carded("U1", "AP2112K-3.3TRG1", {"1": "+5V", "2": "GND", "3": "+5V", "5": "+3V3"})
    assert not budget([ap, esp_module(), replace(esp_module(), reference="U4", populated=False)])


def test_current_limit_independent_of_input_voltage():
    assert ("7.21", "blocker") in heat(ams("VIN"), amps={"+3V3": 1.2})


def test_buck_output_limit_independent_of_component_ratings():
    parts = buck(l=coil(isat=7.6, irms=5), d=catch(i_f=5))
    assert ("7.23", "blocker") in budget(parts, {"+5V": 4.0})


def test_partial_and_inapplicable_rules_cannot_appear_as_passed():
    coverage = {}
    check_netlist_rules(ams("VIN"), net_currents={"+3V3": 0.2}, coverage=coverage)
    # Every rule reports, including the topology rules: none may be absent without a word.
    assert set(coverage) == {f"7.{number}" for number in range(8, 44)}
    assert coverage["7.8"]["status"] == "not_applicable"
    assert coverage["7.21"]["status"] == "insufficient_information"
    assert coverage["7.23"]["missing"]
    check_netlist_rules(ams("VIN"), net_currents={"+3V3": 1.1}, coverage=coverage)
    assert coverage["7.21"]["status"] == "failed"
    assert coverage["7.21"]["missing"]


def test_custom_rule_replay_rejects_missing_or_relaxed_exception(tmp_path):
    from pcbsmith.kicad.project_rules import (
        USB4105_FOOTPRINT,
        require_custom_rules,
        write_custom_rules,
    )

    path = tmp_path / "board.kicad_pro"
    parts = [USB4105_FOOTPRINT]
    with pytest.raises(ValueError, match="clearance rules"):
        require_custom_rules(path, parts)
    rules_file = write_custom_rules(path, parts)
    require_custom_rules(path, parts)
    rules_file.write_text(rules_file.read_text().replace("0.19mm", "0.10mm"))
    with pytest.raises(ValueError, match="clearance rules"):
        require_custom_rules(path, parts)


def test_real_sheet_replay_and_revision_notes(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tests.unit.test_readable_schematic_default import FIXTURE, _kicad

    from pcbsmith.kicad.library import parse_sexpr, serialize_sexpr
    from pcbsmith.kicad.native_format import upgrade_generated_native_file
    from pcbsmith.manufacturing_lineage import file_sha256
    from pcbsmith.native_project import (
        NativeProjectSpec,
        embedded_symbols,
        prepare_native_project,
        replay_electrical_review,
        require_native_input_closure,
    )
    from pcbsmith.production_readiness import ReadinessEvidenceFile, review_managed_project
    from pcbsmith.readable_schematic import refresh_derived_notes

    _, symbols = _kicad()
    monkeypatch.setattr("pcbsmith.board_job.require_library_worker", lambda: None)
    spec = NativeProjectSpec.model_validate_json(FIXTURE.read_bytes())
    project = tmp_path / "native"
    sheet = prepare_native_project(spec, project, symbols)
    report = project / "electrical-review.json"
    original = json.loads(report.read_bytes())
    require_native_input_closure(spec, project)
    report.write_text("{}")
    with pytest.raises(ValueError, match="Stale electrical"):
        require_native_input_closure(spec, project)
    upgrade_generated_native_file(sheet, tmp_path / "upgrade.json")
    assert replay_electrical_review(spec, sheet) == original
    report.write_text(json.dumps(original))
    source = project / "design-spec.json"
    inventory = project / "inventory.json"
    inventory.write_text(json.dumps({
        "source_inputs": {str(p): file_sha256(p) for p in (source, report)}
    }))
    files = {
        key: ReadinessEvidenceFile(relative_path=path.name, sha256=file_sha256(path))
        for key, path in (("component-readiness", inventory), ("design-spec", source),
                          ("electrical-review", report))
    }
    bundle = SimpleNamespace(evidence_files=files, approval=SimpleNamespace(
        project_id=spec.project_id))
    assert review_managed_project(bundle, project, sheet) == (source, original)
    report.write_text("{}")
    with pytest.raises(ValueError, match="no longer matches"):
        review_managed_project(bundle, project, sheet)
    del files["electrical-review"]
    with pytest.raises(ValueError, match="missing its electrical review"):
        review_managed_project(bundle, project, sheet)
    del files["design-spec"]
    with pytest.raises(ValueError, match="lacks retained"):
        review_managed_project(bundle, project, sheet)
    tree = parse_sexpr(sheet.read_text(encoding="utf-8"))
    new = spec.model_copy(update={"parts": tuple(
        p.model_copy(update={"value": "220k 1%"}) if p.reference == "R2" else p
        for p in spec.parts
    )})
    assert "464 ms" in serialize_sexpr(tree)
    with pytest.raises(ValueError, match="differs from schematic: R2"):
        replay_electrical_review(new, sheet)
    refresh_derived_notes(tree, spec, new, embedded_symbols(spec, tree))
    saved = serialize_sexpr(tree)
    assert "312 ms" in saved and "464 ms" not in saved
    with pytest.raises(ValueError, match="was edited"):
        refresh_derived_notes(tree, spec, new, embedded_symbols(spec, tree))
    monkeypatch.setattr("pcbsmith.components.CARDS_DIR", tmp_path / "missing")
    with pytest.raises(ValueError, match="card library unavailable"):
        replay_electrical_review(spec, sheet)
