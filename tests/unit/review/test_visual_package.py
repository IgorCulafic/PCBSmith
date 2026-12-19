from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pytest

from pcbsmith.kicad.cli import KiCadInstall, KiCadProcessResult
from pcbsmith.kicad.model_preflight import ModelPreflightReport
from pcbsmith.review.visual_package import (
    DetailRegion,
    DiagnosticViewDeclaration,
    RenderProfile,
    ReviewFeatures,
    VisualReviewManifest,
    audit_visual_review_package,
    build_visual_review_workflow_profile,
    generate_visual_review_package,
    record_visual_inspection,
    reprofile_visual_review_package,
    write_visual_review_manifest,
)
from pcbsmith.workflow_conformance import (
    ConformanceDisposition,
    DeviationLevel,
    RequirementState,
    WorkflowArtifactObservation,
    WorkflowDeviation,
    evaluate_workflow_conformance,
)


def _board(tmp_path: Path) -> Path:
    path = tmp_path / "board.kicad_pcb"
    path.write_text(
        """(kicad_pcb
  (version 20241229)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))
  (generator pcbnew)
  (net 1 "SIG")
  (footprint "Sensor"
    (layer "F.Cu")
    (at 5 5)
    (property "Reference" "U1")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "SIG")))
  (footprint "Sensor"
    (layer "F.Cu")
    (at 10 5)
    (property "Reference" "U2")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "SIG")))
  (segment (start 5 5) (end 10 5) (width 0.25) (layer "F.Cu") (net 1))
)""",
        encoding="utf-8",
    )
    return path


def _bottom_hole_board(tmp_path: Path) -> Path:
    path = tmp_path / "bottom-hole.kicad_pcb"
    path.write_text(
        """(kicad_pcb
  (version 20241229)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))
  (generator pcbnew)
  (footprint "BottomPart"
    (layer "B.Cu")
    (at 5 5)
    (property "Reference" "J1")
    (pad "1" thru_hole circle (at 0 0) (size 2 2) (drill 1) (layers "*.Cu")))
)""",
        encoding="utf-8",
    )
    return path


def _unrouted_board(tmp_path: Path) -> Path:
    path = tmp_path / "unrouted.kicad_pcb"
    path.write_text(
        """(kicad_pcb
  (version 20241229)
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))
  (generator pcbnew)
  (net 1 "SIG")
  (footprint "A" (layer "F.Cu") (at 1 1)
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "SIG")))
  (footprint "B" (layer "F.Cu") (at 5 1)
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "SIG")))
)""",
        encoding="utf-8",
    )
    return path


def _model_report(board: Path, status: str = "passed") -> ModelPreflightReport:
    return ModelPreflightReport(
        schema_id="pcbsmith-kicad-model-preflight-v1",
        board_file=str(board),
        board_sha256=hashlib.sha256(board.read_bytes()).hexdigest(),
        status=status,
        applicability="applicable",
        models=(),
        required_references=("U1",),
    )


@pytest.mark.parametrize("fault", ["missing-inner", "hide-layer-count"])
def test_four_layer_review_requires_inner_views_bound_to_native_stack(tmp_path, fault):
    board = _board(tmp_path)
    board.write_text(
        board.read_text().replace(
            '(31 "B.Cu" signal)', '(1 "In1.Cu" signal) (2 "In2.Cu" signal) (31 "B.Cu" signal)'
        )
    )
    runner = FakeRunner()
    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=runner,
        rasterizer=_rasterize,
        conformance_date=date(2026, 10, 10),
    )
    inner = [a for a in manifest.artifacts if a.artifact_id.startswith("2d:inner-")]
    assert len(inner) == 4 and all(a.required and a.state != "missing" for a in inner)
    assert all(not a.mirrored for a in inner)
    path = tmp_path / "out/review/manifest.json"
    if fault == "missing-inner":
        (path.parent / inner[0].relative_path).unlink()
    else:
        manifest = manifest.model_copy(update={"copper_layers": ("F.Cu", "B.Cu")})
        write_visual_review_manifest(path, manifest)
    report = audit_visual_review_package(path, evaluated_on=date(2026, 10, 10))
    assert report.disposition is ConformanceDisposition.NONCONFORMANT


def _png(path, width, height):
    from PIL import Image

    Image.new("RGB", (width, height), "white").save(path)


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[tuple[str, ...]] = []

    def __call__(self, command: Sequence[str | Path]) -> KiCadProcessResult:
        text = tuple(str(item) for item in command)
        self.commands.append(text)
        if text[-1] == "version":
            return KiCadProcessResult(command=text, returncode=0, stdout="10.0.3\n", stderr="")
        output = Path(text[text.index("--output") + 1])
        output.parent.mkdir(parents=True, exist_ok=True)
        if "svg" in text:
            output.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="20mm" height="10mm" '
                'viewBox="0 0 20 10"><rect width="20" height="10"/></svg>',
                encoding="utf-8",
            )
        else:
            _png(
                output, int(text[text.index("--width") + 1]), int(text[text.index("--height") + 1])
            )
        return KiCadProcessResult(command=text, returncode=0, stdout="ok", stderr="")


def _rasterize(
    _source: Path,
    destination: Path,
    _width: int,
    _height: int,
    _view_box: tuple[float, float, float, float] | None,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    _png(destination, _width, _height)


def test_camera_size_option_is_explicit_and_bounded():
    from pcbsmith.cli import build_parser

    parser = build_parser()
    args = [
        "visual-review", "board", "output", "--stage", "placement", "--features", "features",
        "--model-preflight", "models",
    ]
    assert parser.parse_args(args).three_d_long_edge_px == 3840
    assert not parser.parse_args(args).guard_slow_cameras
    assert parser.parse_args([*args, "--guard-slow-cameras"]).guard_slow_cameras
    assert parser.parse_args([*args, "--three-d-long-edge-px", "1920"]).three_d_long_edge_px == 1920
    with pytest.raises(SystemExit):
        parser.parse_args([*args, "--three-d-long-edge-px", "480"])


@pytest.mark.parametrize("fault", ["none", "timeout", "undersized", "nonzero"])
def test_bounded_camera_profile_retains_all_obligations(tmp_path: Path, fault: str):
    board = _board(tmp_path)
    calls = []
    runner = FakeRunner()

    def render(command):
        assert "render" in command
        calls.append(command)
        assert command[command.index("--quality") + 1] == "high"
        assert command[command.index("--width") + 1] == "1984"
        output = Path(command[command.index("--output") + 1])
        if len(calls) == 1:
            if fault == "timeout":
                output.write_bytes(b"partial render")
                raise subprocess.TimeoutExpired(
                    command, 180, output=b"Loading...\rRendering: 27\rRendering: 61 \r\n",
                    stderr=b"fixture warning\xff",
                )
            if fault == "nonzero":
                _png(output, 1984, 1984)
                return KiCadProcessResult(command=(), returncode=1, stdout="", stderr="failed")
            if fault == "undersized":
                _png(output, 1810, 1810)
                return KiCadProcessResult(command=(), returncode=0, stdout="", stderr="")
        return runner(command)

    progress = []
    kwargs = dict(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="placement",
        features=ReviewFeatures(),
        profile=RenderProfile(three_d_long_edge_px=1920),
        progress=progress.append,
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=runner,
        camera_runner=render,
        rasterizer=_rasterize,
    )
    result = generate_visual_review_package(**kwargs)
    directory = tmp_path / "out" / "review"
    retained = VisualReviewManifest.model_validate_json((directory / "manifest.json").read_bytes())
    assert retained == result
    assert retained.render_profile.minimum_full_board_long_edge_px == 3840
    assert retained.render_profile.three_d_long_edge_px == 1920
    cameras = [a for a in retained.artifacts if a.artifact_id.startswith("3d:")]
    assert len(cameras) == 10 and all(a.required for a in cameras)
    assert len(calls) == (1 if fault == "timeout" else 10)
    assert sum("process elapsed" in line for line in progress) == len(calls)
    if fault == "none":
        assert result.package_status == "generated_pending_inspection"
    else:
        assert result.package_status == "generation_failed"
    if fault == "timeout":
        assert all(a.state == "missing" and a.sha256 is None for a in cameras)
        assert any("timed out after 180" in reason for reason in result.findings)
        assert any("Last KiCad output: Rendering: 61" in reason for reason in result.findings)
        assert any("last stderr: fixture warning" in line for line in progress)
        assert all("fixture warning" not in reason for reason in result.findings)
    if fault in ("timeout", "nonzero"):
        assert not (directory / "3d/populated/top.png").exists()
        assert (directory / "3d/populated/top.failed.png").is_file()
    with pytest.raises(ValueError, match="fresh directory"):
        generate_visual_review_package(**kwargs)


def test_generates_matrix_with_4k_scale_details_3d_and_pending_inspection(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)
    overlay = tmp_path / "sensor-overlay.png"
    _png(overlay, 400, 300)
    runner = FakeRunner()
    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="placement",
        features=ReviewFeatures(
            has_vias=True,
            declared_classes=("sensitive_analog_sensor",),
            class_overlays={"sensitive_analog_sensor": str(overlay)},
            detail_regions=(
                DetailRegion(
                    region_id="sensor-u1",
                    bounds_mm=(2.0, 2.0, 5.0, 4.0),
                    reason="sensor keepout and thermal isolation",
                ),
            ),
        ),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=runner,
        rasterizer=_rasterize,
    )

    front = next(item for item in manifest.artifacts if item.artifact_id == "2d:front-design:png")
    detail = next(
        item for item in manifest.artifacts if item.artifact_id == "detail:front:sensor-u1"
    )
    assert manifest.package_status == "generated_pending_inspection"
    assert front.pixel_size == (3840, 1920)
    assert front.pixels_per_mm == 192.0
    assert detail.pixel_size == (500, 400)
    assert len([item for item in manifest.artifacts if item.artifact_id.startswith("3d:")]) == 10
    assert (tmp_path / "out" / "review" / "manifest.json").exists()
    assert (tmp_path / "out" / "review" / "review-report.md").exists()
    assert (tmp_path / "out" / "review" / "conformance.json").exists()
    assert manifest.workflow_conformance_status == "conformant"


def test_golden_render_contract_repeats_tiles_mirroring_cameras_and_diagnostics(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)
    diagnostic = tmp_path / "return-current.png"
    _png(diagnostic, 400, 300)
    profile = RenderProfile(tile_max_edge_px=2048)

    def generate(output: str) -> VisualReviewManifest:
        return generate_visual_review_package(
            board_file=board,
            output_dir=tmp_path / output,
            stage="placement",
            features=ReviewFeatures(diagnostic_images=(str(diagnostic),)),
            model_preflight=_model_report(board),
            profile=profile,
            finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
            runner=FakeRunner(),
            rasterizer=_rasterize,
            conformance_date=date(2026, 7, 23),
        )

    first = generate("first")
    second = generate("second")
    first_by_id = {item.artifact_id: item for item in first.artifacts}
    second_by_id = {item.artifact_id: item for item in second.artifacts}

    assert first.board_sha256 == second.board_sha256
    assert first.copper_sha256 == second.copper_sha256
    assert set(first_by_id) == set(second_by_id)
    assert {artifact_id: item.sha256 for artifact_id, item in first_by_id.items()} == {
        artifact_id: item.sha256 for artifact_id, item in second_by_id.items()
    }
    front_tiles = tuple(
        item for item in first.artifacts if item.artifact_id.startswith("detail:tile:front:")
    )
    back_tiles = tuple(
        item for item in first.artifacts if item.artifact_id.startswith("detail:tile:back:")
    )
    assert len(front_tiles) > 1
    assert len(front_tiles) == len(back_tiles)
    assert all(not item.mirrored for item in front_tiles)
    assert all(item.mirrored for item in back_tiles)
    assert all(item.pixels_per_mm == 192.0 for item in (*front_tiles, *back_tiles))
    assert {
        item.camera for item in first.artifacts if item.artifact_id.startswith("3d:populated:")
    } == {"top", "bottom", "perspective", "front-low", "rear-low"}
    assert first_by_id["3d:populated:bottom"].side == "back"
    assert first_by_id["3d:populated:rear-low"].side == "back"
    retained_diagnostic = first_by_id["diagnostic:01"]
    assert retained_diagnostic.required
    assert retained_diagnostic.sha256 == hashlib.sha256(diagnostic.read_bytes()).hexdigest()


def test_declared_class_without_overlay_fails_generation(tmp_path: Path) -> None:
    board = _board(tmp_path)

    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(declared_classes=("fast_bus",)),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
    )

    overlay = next(item for item in manifest.artifacts if item.artifact_id == "electrical:fast_bus")
    assert overlay.state == "missing"
    assert manifest.package_status == "generation_failed"


def test_triggered_diagnostic_views_are_required_and_unresolved_fails_closed(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)
    return_current = tmp_path / "return-current.png"
    _png(return_current, 400, 300)
    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="placement",
        features=ReviewFeatures(
            diagnostic_views=(
                DiagnosticViewDeclaration(
                    view_id="usb-return",
                    kind="return_current",
                    applicability="applicable",
                    trigger_ids=("netclass.usb",),
                    source_image=str(return_current),
                    authority_sha256="a" * 64,
                    rationale="USB return-current continuity is triggered.",
                ),
                DiagnosticViewDeclaration(
                    view_id="power-density",
                    kind="thermal_current_density",
                    applicability="unresolved",
                    trigger_ids=("power.current.high",),
                    rationale="Current-density evaluator has not produced evidence.",
                ),
                DiagnosticViewDeclaration(
                    view_id="bga-escape",
                    kind="bga",
                    applicability="not_applicable",
                    rationale="No BGA package is present.",
                ),
            )
        ),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
        conformance_date=date(2026, 7, 23),
    )

    available = next(
        item
        for item in manifest.artifacts
        if item.artifact_id == "diagnostic:return_current:usb-return"
    )
    unresolved = next(
        item
        for item in manifest.artifacts
        if item.artifact_id == "diagnostic:thermal_current_density:power-density"
    )
    assert available.required and available.state == "generated"
    assert unresolved.required and unresolved.state == "missing"
    assert all("bga-escape" not in item.artifact_id for item in manifest.artifacts)
    assert manifest.package_status == "generation_failed"


def test_saved_board_facts_strengthen_incomplete_feature_declaration(tmp_path: Path) -> None:
    board = _bottom_hole_board(tmp_path)

    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="placement",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
        conformance_date=date(2026, 7, 22),
    )

    back_assembly = next(
        item for item in manifest.artifacts if item.artifact_id == "2d:back-assembly:png"
    )
    holes = next(item for item in manifest.artifacts if item.artifact_id == "2d:holes-vias:png")
    assert back_assembly.required
    assert holes.required
    conformance = json.loads((tmp_path / "out" / "review" / "conformance.json").read_text("utf-8"))
    requirement_ids = {item["requirement_id"] for item in conformance["evaluations"]}
    assert "visual.2d.back-assembly.png" in requirement_ids
    assert "visual.2d.holes-vias.png" in requirement_ids


def test_reprofile_promotes_existing_supplement_when_applicability_is_corrected(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)
    generated = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="placement",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
        conformance_date=date(2026, 7, 22),
    )
    assert not next(
        item for item in generated.artifacts if item.artifact_id == "2d:holes-vias:png"
    ).required

    report = reprofile_visual_review_package(
        tmp_path / "out" / "review" / "manifest.json",
        features=ReviewFeatures(has_holes=True),
        evaluated_on=date(2026, 7, 23),
    )

    assert report.disposition is ConformanceDisposition.CONFORMANT
    updated = VisualReviewManifest.model_validate_json(
        (tmp_path / "out" / "review" / "manifest.json").read_text("utf-8")
    )
    assert next(
        item for item in updated.artifacts if item.artifact_id == "2d:holes-vias:png"
    ).required


def test_failed_required_model_preflight_withholds_populated_but_keeps_bare_3d(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)

    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board, "failed"),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
    )

    three_d = tuple(item for item in manifest.artifacts if item.artifact_id.startswith("3d:"))
    assert len(three_d) == 10
    assert all(
        item.state == "missing" for item in three_d if item.artifact_id.startswith("3d:populated:")
    )
    assert all(
        item.state == "generated" for item in three_d if item.artifact_id.startswith("3d:bare:")
    )
    assert manifest.package_status == "generation_failed"


def test_review_rejects_model_preflight_from_another_board_revision(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)
    foreign = _model_report(board).model_copy(update={"board_sha256": "f" * 64})

    with pytest.raises(ValueError, match="different saved board"):
        generate_visual_review_package(
            board_file=board,
            output_dir=tmp_path / "out",
            stage="placement",
            features=ReviewFeatures(),
            model_preflight=foreign,
            finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
            runner=FakeRunner(),
            rasterizer=_rasterize,
        )


def test_inspection_gate_requires_every_required_artifact_to_be_accepted(tmp_path: Path) -> None:
    board = _board(tmp_path)
    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
    )
    path = tmp_path / "out" / "review" / "manifest.json"
    decisions = {
        item.artifact_id: (
            "accepted",
            ("Synthetic renderer fixture: required view generated with expected board geometry.",),
        )
        for item in manifest.artifacts
        if item.required
    }

    accepted = record_visual_inspection(
        path,
        reviewer="fixture-reviewer",
        mechanism="human visual inspection",
        decisions=decisions,
    )

    assert accepted.package_status == "accepted"
    required = tuple(item for item in accepted.artifacts if item.required)
    assert all(item.reviewer == "fixture-reviewer" for item in required)


def test_final_inspection_cannot_promote_an_unrouted_board(tmp_path: Path) -> None:
    board = _unrouted_board(tmp_path)
    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
    )
    assert manifest.package_status == "generation_failed"
    path = tmp_path / "out" / "review" / "manifest.json"
    decisions = {
        item.artifact_id: (
            "accepted",
            ("Synthetic renderer fixture: required view generated with expected board geometry.",),
        )
        for item in manifest.artifacts
        if item.required
    }

    inspected = record_visual_inspection(
        path,
        reviewer="fixture-reviewer",
        mechanism="human visual inspection",
        decisions=decisions,
    )

    assert inspected.package_status == "generation_failed"
    assert inspected.routing_evidence is not None
    assert inspected.routing_evidence.state.value == "placement_only"


def test_declared_missing_predecessor_fails_comparison_artifacts(tmp_path: Path) -> None:
    board = _board(tmp_path)

    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(predecessor_board=str(tmp_path / "missing.kicad_pcb")),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
    )

    comparisons = tuple(
        item for item in manifest.artifacts if item.artifact_id.startswith("comparison:")
    )
    assert manifest.package_status == "generation_failed"
    assert len(comparisons) == 6
    assert all(item.state == "missing" for item in comparisons)


def test_retained_profile_detects_deleted_file_and_reduces_package_status(tmp_path: Path) -> None:
    board = _board(tmp_path)
    generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
        conformance_date=date(2026, 7, 22),
    )
    manifest_path = tmp_path / "out" / "review" / "manifest.json"
    manifest = VisualReviewManifest.model_validate_json(manifest_path.read_text("utf-8"))
    target = next(
        item for item in manifest.artifacts if item.artifact_id == "3d:populated:rear-low"
    )
    (manifest_path.parent / target.relative_path).unlink()

    report = audit_visual_review_package(
        manifest_path,
        evaluated_on=date(2026, 7, 23),
    )

    assert report.disposition is ConformanceDisposition.NONCONFORMANT
    evaluation = next(
        item for item in report.evaluations if item.requirement_id == "visual.3d.populated.rear-low"
    )
    assert evaluation.state is RequirementState.INVALID
    updated = VisualReviewManifest.model_validate_json(manifest_path.read_text("utf-8"))
    assert updated.package_status == "generation_failed"


def test_retained_profile_rejects_manifest_layer_relabeling(tmp_path: Path) -> None:
    board = _board(tmp_path)
    generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
        conformance_date=date(2026, 7, 22),
    )
    manifest_path = tmp_path / "out" / "review" / "manifest.json"
    manifest = VisualReviewManifest.model_validate_json(manifest_path.read_text("utf-8"))
    altered = tuple(
        item.model_copy(update={"layers": ("F.Cu", "Edge.Cuts")})
        if item.artifact_id == "2d:combined-copper:png"
        else item
        for item in manifest.artifacts
    )
    write_visual_review_manifest(
        manifest_path,
        manifest.model_copy(update={"artifacts": altered}),
    )

    report = audit_visual_review_package(
        manifest_path,
        evaluated_on=date(2026, 7, 22),
    )

    evaluation = next(
        item
        for item in report.evaluations
        if item.requirement_id == "visual.2d.combined-copper.png"
    )
    assert evaluation.state is RequirementState.INVALID
    assert any("layer mismatch" in finding for finding in evaluation.findings)


def test_bldc_r002_legacy_custom_views_are_retained_as_failure_corpus(
    tmp_path: Path,
) -> None:
    board = _board(tmp_path)
    generated = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=ReviewFeatures(),
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=FakeRunner(),
        rasterizer=_rasterize,
        conformance_date=date(2026, 7, 22),
    )
    profile = build_visual_review_workflow_profile(
        manifest=generated,
        features=ReviewFeatures(),
    )
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "fixtures"
            / "review"
            / "bldc_r002_legacy_custom_review.json"
        ).read_text("utf-8")
    )
    observations = tuple(
        WorkflowArtifactObservation(
            artifact_id=artifact_id,
            generated=True,
            media_type="image/png",
            board_sha256=generated.board_sha256,
            stage="final",
            content_sha256="d" * 64,
        )
        for artifact_id in fixture["observed_artifact_ids"]
    )
    additions = tuple(
        WorkflowDeviation(
            deviation_id=f"d0:{item.artifact_id}",
            level=DeviationLevel.ADDITION,
            artifact_id=item.artifact_id,
            reason="Retained legacy thermal-mechanical visual aid.",
            consequence="Does not alter canonical coverage.",
            residual_risk="Cannot replace a canonical view.",
        )
        for item in observations
    )

    report = evaluate_workflow_conformance(
        profile=profile,
        observations=observations,
        deviations=additions,
        evaluated_on=date(2026, 7, 22),
    )

    assert report.disposition is ConformanceDisposition.NONCONFORMANT
    states = {item.requirement_id: item.state for item in report.evaluations}
    assert all(
        states[requirement_id] is RequirementState.MISSING
        for requirement_id in fixture["must_remain_missing"]
    )


def _current_camera_diagnostic(tmp_path, monkeypatch, legacy_missing=False):
    import pcbsmith.review.visual_package as owner

    board = _board(tmp_path)
    features = ReviewFeatures(
        diagnostic_views=(
            DiagnosticViewDeclaration(
                view_id="current-top",
                kind="dfm",
                applicability="applicable",
                trigger_ids=("synthetic-dfm",),
                authority_sha256="a" * 64,
                source_image=str((tmp_path / "out/review/3d/populated/top.png").resolve()),
                rationale="Synthetic current-camera dependency",
            ),
        )
    )
    collect = owner._collect_diagnostics
    if legacy_missing:

        def missing(features, root):
            return tuple(
                a.model_copy(update={"state": "missing", "sha256": None})
                for a in collect(features, root)
            )

        monkeypatch.setattr(owner, "_collect_diagnostics", missing)
    runner = FakeRunner()
    manifest = generate_visual_review_package(
        board_file=board,
        output_dir=tmp_path / "out",
        stage="final",
        features=features,
        model_preflight=_model_report(board),
        finder=lambda: KiCadInstall(path=Path("kicad-cli"), source="fixture"),
        runner=runner,
        rasterizer=_rasterize,
    )
    monkeypatch.setattr(owner, "_collect_diagnostics", collect)
    return board, features, manifest, runner


def test_current_run_camera_is_ready_before_diagnostic_collection(tmp_path, monkeypatch):
    _, _, manifest, _ = _current_camera_diagnostic(tmp_path, monkeypatch)
    diagnostic = next(a for a in manifest.artifacts if a.category == "diagnostics/dfm")
    top = next(a for a in manifest.artifacts if a.artifact_id == "3d:populated:top")
    assert diagnostic.state == "generated" and diagnostic.sha256 == top.sha256
    assert manifest.package_status == "generated_pending_inspection"


@pytest.mark.parametrize("fault", [None, "board", "image", "declaration", "source"])
def test_missing_diagnostics_complete_without_render_or_approval(tmp_path, monkeypatch, fault):
    from pcbsmith.review.visual_package import complete_retained_diagnostics

    board, features, _, runner = _current_camera_diagnostic(tmp_path, monkeypatch, True)
    model = _model_report(board)
    source = tmp_path / "out/review/manifest.json"
    before = source.read_bytes()
    commands = list(runner.commands)
    if fault == "board":
        board.write_text(board.read_text() + " ")
    elif fault == "image":
        (tmp_path / "out/review/3d/populated/top.png").write_bytes(b"changed")
    elif fault in {"declaration", "source"}:
        change = (
            {"rationale": "changed"}
            if fault == "declaration"
            else {"source_image": str(tmp_path / "unbound.png")}
        )
        features = features.model_copy(
            update={"diagnostic_views": (features.diagnostic_views[0].model_copy(update=change),)}
        )
    monkeypatch.setattr("pcbsmith.board_job.require_library_worker", lambda: None)
    if fault:
        with pytest.raises(ValueError):
            complete_retained_diagnostics(
                source, tmp_path / "successor", features=features, model_preflight=model
            )
        assert not (tmp_path / "successor").exists()
    else:
        result = complete_retained_diagnostics(
            source, tmp_path / "successor", features=features, model_preflight=model
        )
        assert result.package_status == "generated_pending_inspection"
        assert all(a.inspection == "uninspected" for a in result.artifacts)
        assert all(a.state == "generated" for a in result.artifacts if a.required)
    assert source.read_bytes() == before
    assert runner.commands == commands
