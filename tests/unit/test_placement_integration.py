"""Synthetic preparation and job observations. No actual board approvals or CAD release."""

import json
from pathlib import Path

import pytest
from tests.unit.kicad.test_floorplan import concept as concept
from tests.unit.kicad.test_floorplan import native as synthetic_board
from tests.unit.kicad.test_floorplan import package
from tests.unit.kicad.test_selected_model_binding import (
    base_inventory as base_inventory,
)
from tests.unit.kicad.test_selected_model_binding import (
    inventory as inventory,
)
from tests.unit.kicad.test_selected_model_binding import (
    native as native,
)
from tests.unit.kicad.test_selected_model_binding import (
    test_complete_prepare_approve_publish_with_bound_inventory as exercise,
)
from tests.unit.test_board_job import running as running

from pcbsmith.board_job import run_operation
from pcbsmith.execution import GateExecutionResult, SubprocessGateRunner
from pcbsmith.native_project import NativeProjectSpec


@pytest.mark.parametrize("op", ["prepare", "refresh", "edit"])
def test_handoff_or_failure(op, running, tmp_path, monkeypatch, capsys, concept):
    job, clock = running
    monkeypatch.setattr("pcbsmith.board_job._IMPLEMENTATION_ROOT", tmp_path)
    monkeypatch.setenv("PCBSMITH_PREVIEW", "off")
    output = tmp_path / "preview"
    if op == "edit":
        module = "pcbsmith.cli"
        board = tmp_path / "fixture.kicad_pcb"
        board.write_text(synthetic_board(concept))
        req = tmp_path / "requests.json"
        req.write_text(
            json.dumps(
                {
                    "rationale": "synthetic refusal",
                    "edits": [{"kind": "component", "target": "D1", "position_mm": [0, 0]}],
                }
            )
        )
        args = ["production-edit-board", str(board), "--request", str(req), "--output", str(output)]
    else:
        module = "pcbsmith.predesign_preparation"
        args = [op, "test-spec", "test-project", str(output)]

    def mockrun(self, gate, **kwargs):
        if op != "edit":
            package(concept, output)
        else:
            assert (kwargs["output_dir"] / "placement-proposal.json").is_file()
        return GateExecutionResult(
            gate_id=gate.gate_id,
            command=gate.command,
            termination="passed" if op != "edit" else "failed",
            command_sha256="a" * 64,
            elapsed_seconds=1,
            memory_limit_mb=1024,
            memory_limit_enforced=True,
        )

    monkeypatch.setattr(SubprocessGateRunner, "run", mockrun)
    code = run_operation(job, module, args)
    result = json.loads(capsys.readouterr().out)
    if op == "edit":
        assert code == 2
        report = json.loads(Path(result["placement_observation"]).read_bytes())
        assert report["candidate_accepted"] is False and report["failure_signature"]
        assert report["proposals"][0]["from"] == [25, 25, 0]
    else:
        assert code == 0
        assert Path(result["preview_page"]).exists()
        assert result["floorplan_preview"] == str((output / "floorplan.png").resolve())
        assert not result["browser_launch_requested"]


def test_back_placement_and_polygon_survive_preparation(inventory, tmp_path, monkeypatch):
    spec, root, fp = inventory
    raw = spec.model_dump(mode="json")
    raw["parts"][0]["side"] = "back"
    raw["outline"] = [[0, 0], [30, 0], [30, 30], [20, 30], [20, 20], [0, 20]]
    new = NativeProjectSpec.model_validate(raw)
    exercise((new, root, fp), tmp_path, monkeypatch, None)
    d = json.loads((root / "complete-preparation/floorplan.json").read_bytes())
    assert d["layout_input"]["outline"] == raw["outline"]
    assert d["layout_input"]["part_flip"] == ["U1"]
    assert d["geometry"]["parts"][0]["side"] == "back"
    assert 'data-side="back"' in (root / "complete-preparation/floorplan.svg").read_text()
