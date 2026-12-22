from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
from tests.unit.test_board_job import finish
from tests.unit.test_board_job_completion_inventory import completion
from tests.unit.test_board_job_diagnostic import assessment

from pcbsmith.board_job import ContinuationRequest, JobState, JobStopped


@pytest.fixture
def inspected(tmp_path, monkeypatch):
    job, clock, original = completion(tmp_path)
    job.continue_authorized(
        original.model_copy(
            update={
                "build_operations": ("routing",),
                "completion_allowances": {
                    "routing": 1,
                    "visual-render": 2,
                    "visual-inspect": 2,
                    "routed-review": 1,
                },
            }
        )
    )
    root = tmp_path / "transactions"
    directory = root / "generations" / "inspected" / "review"
    directory.mkdir(parents=True)
    pointer = root / "CURRENT.json"
    pointer.write_bytes(b"fixture")
    (directory / "manifest.json").write_bytes(b"fixture")
    board = tmp_path / "fixture.kicad_pcb"
    board.write_bytes(b"retained")
    sha = hashlib.sha256(board.read_bytes()).hexdigest()
    current = SimpleNamespace(generation_id="inspected", generation_sha256=sha)
    review = SimpleNamespace(board_sha256=sha, stage="placement", package_status="accepted")
    monkeypatch.setattr(
        "pcbsmith.production_workflow.resolve_current_generation", lambda p: current
    )
    monkeypatch.setattr(
        "pcbsmith.review.visual_package.VisualReviewManifest.model_validate_json", lambda p: review
    )
    monkeypatch.setattr("pcbsmith.routing_policy.routing_design_fingerprint", lambda *_: "9" * 64)
    finish(
        job,
        job.claim(
            operation="visual-render",
            phase="verify",
            input_sha256="d" * 64,
            command=("pcbsmith.cli", "visual-review", "--stage", "placement"),
        ),
    )
    finish(
        job,
        job.claim(
            operation="visual-inspect",
            phase="verify",
            input_sha256="e" * 64,
            command=(
                "pcbsmith.cli",
                "production-visual-inspect",
                str(root),
                "--generation-id",
                "inspected",
                "--generation-sha256",
                sha,
            ),
        ),
    )
    job.stop("quota")
    clock.now += 9000
    evidence = {"transactions/CURRENT.json": hashlib.sha256(pointer.read_bytes()).hexdigest()}
    report = assessment(tmp_path).model_copy(
        update={
            "cause": "constraints",
            "action": "stop",
            "evidence": evidence,
        }
    )
    file = tmp_path / "stop.json"
    file.write_text(report.model_dump_json())
    request = ContinuationRequest(
        predecessor_sha256=hashlib.sha256(job.path.read_bytes()).hexdigest(),
        assessment_file=file.name,
        assessment_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
        authorization_reference="fresh fixture authorization",
        seconds=600,
        reserve_seconds=120,
        build_operations=("routing",),
        evaluation_seconds=1200,
        blocker_resolution="quota reset",
        resolved_evidence=evidence,
        inspected_placement_pointer="transactions/CURRENT.json",
    )
    route = (
        "pcbsmith.production_routing",
        "--board",
        str(board),
        "--layout",
        "layout",
        "--netlist",
        "netlist",
    )
    return job, request, review, route


def test_carry_forward_unused_operations(inspected):
    job, request, _, route = inspected
    before = JobState.model_validate(json.loads(job.path.read_bytes())["state"])
    job.continue_authorized(request)
    assert before.continuation == job.snapshot().continuation_history[-1]
    assert before.attempts == job.snapshot().attempts
    assert before.cycle == job.snapshot().cycle
    with pytest.raises(JobStopped, match="unstarted"):
        job.claim(
            operation="visual-render",
            phase="verify",
            input_sha256="f" * 64,
            command=("pcbsmith.cli", "visual-review", "--stage", "placement"),
        )
    with pytest.raises(JobStopped, match="inspected board"):
        job.claim(
            operation="routing",
            phase="build",
            input_sha256="f" * 64,
            command=(*route, "--legacy-native-reason", "no"),
        )
    finish(job, job.claim(operation="routing", phase="build", input_sha256="f" * 64, command=route))
    for i, operation in enumerate(("visual-render", "routed-review", "visual-inspect")):
        finish(
            job,
            job.claim(
                operation=operation,
                phase="verify",
                input_sha256=str(i) * 64,
                command=("pcbsmith.cli", "visual-review", "--stage", "final")
                if not i
                else ("pcbsmith.cli", operation),
            ),
        )
    assert len(job.snapshot().attempts) == len(before.attempts) + 4
    with pytest.raises(JobStopped, match="allowance is one attempt"):
        job.claim(operation="routing", phase="build", input_sha256="0" * 64, command=route)


def test_inspection_must_be_accepted(inspected):
    job, request, review, _ = inspected
    review.package_status = "generated_pending_inspection"
    with pytest.raises(JobStopped, match="accepted inspection"):
        job.continue_authorized(request)


def test_inspection_cannot_change_before_routing(inspected):
    job, request, _, route = inspected
    job.continue_authorized(request)
    (job.root / "transactions/CURRENT.json").write_bytes(b"new")
    with pytest.raises(JobStopped, match="pointer changed"):
        job.claim(operation="routing", phase="build", input_sha256="1" * 64, command=route)


def test_no_double_inventory(inspected):
    _, request, _, _ = inspected
    with pytest.raises(ValueError, match="unstarted routing"):
        ContinuationRequest.model_validate(
            {
                **request.model_dump(),
                "completion_allowances": {"routing": 1},
            }
        )


def test_loopback_denied_before_launch(monkeypatch):
    from pcbsmith.board_job import _check_java_loopback

    def denied(*_args, **_kwargs):
        raise PermissionError("blocked")

    monkeypatch.setattr("socket.socket", denied)
    with pytest.raises(JobStopped, match="No routing attempt"):
        _check_java_loopback()


def test_one_verified_startup_failure(inspected, monkeypatch):
    job, request, _, route = inspected
    job.continue_authorized(request)
    root = job.root
    out = root / "route"
    work = out / "routing-candidates/candidate-01"
    engine = work / "freerouting/engine"
    engine.mkdir(parents=True)
    dsn = engine.parent / "interchange/input.dsn"
    dsn.parent.mkdir()
    dsn.write_bytes(b"dsn")
    config = work / "inputs/evidence/freerouting-config.json"
    config.parent.mkdir(parents=True)
    config.write_bytes(b"pinned")
    monkeypatch.setattr("pcbsmith.routing_policy.resolve_freerouting_config", lambda *_: config)
    stdout = engine / "stdout.log"
    stderr = engine / "stderr.log"
    stdout.write_text("Freerouting v2.3.0\nUnable to establish loopback connection\n")
    stderr.write_text(
        "app.freerouting.util.VersionChecker.<init>\n"
        "java.net.SocketException: Permission denied: connect"
    )
    result = out / "result.json"
    result.write_text(
        json.dumps(
            {
                "status": "rejected",
                "validation": None,
                "generation_transaction": None,
                "candidate": {
                    "partial_status": "failed_no_delta",
                    "segment_deltas": [],
                    "via_deltas": [],
                    "zone_deltas": [],
                    "termination": {
                        "reason": "external_process_failed",
                        "exit_code": 1,
                        **{
                            p.stem + "_sha256": hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in (stdout, stderr)
                        },
                    },
                },
            }
        )
    )
    args = list(route[:3])
    sources = [dsn, stdout, stderr, result, root / "fixture.kicad_pcb"]
    for key in ("layout", "netlist", "profile", "gate-inputs", "routing-options"):
        path = root / key
        path.write_text(key)
        sources.append(path)
        args.extend(("--" + key, str(path)))
    args.extend(("--output", str(out)))
    attempt = job.claim(operation="routing", phase="build", input_sha256="1" * 64, command=args)
    finish(job, attempt, "failed", "Java startup")
    job.begin_diagnostic("loopback")
    evidence = {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources
    }
    job.complete_diagnostic(assessment(root).model_copy(update={"evidence": evidence}))
    before = job.snapshot()
    with pytest.raises(JobStopped, match="authorized"):
        job.authorize_routing_startup(token=attempt.token, authorization="")
    ses = dsn.with_suffix(".ses")
    ses.write_bytes(b"unexpected")
    with pytest.raises(JobStopped, match="pre-search"):
        job.authorize_routing_startup(token=attempt.token, authorization="fixture")
    ses.unlink()
    job.authorize_routing_startup(token=attempt.token, authorization="fixture")
    args[-1] = str(root / "second")
    with pytest.raises(JobStopped, match="cannot change"):
        job.claim(
            operation="routing", phase="build", input_sha256="2" * 64, command=[*args, "extra"]
        )
    dsn.write_bytes(b"altered")
    with pytest.raises(JobStopped, match="evidence changed"):
        job.claim(operation="routing", phase="build", input_sha256="2" * 64, command=args)
    dsn.write_bytes(b"dsn")
    finish(job, job.claim(operation="routing", phase="build", input_sha256="2" * 64, command=args))
    after = job.snapshot()
    assert (
        after.attempts[:-1] == before.attempts and after.active_deadline == before.active_deadline
    )
    with pytest.raises(JobStopped, match="authorized"):
        job.authorize_routing_startup(token=attempt.token, authorization="fixture")
    with pytest.raises(JobStopped, match="one attempt"):
        job.claim(operation="routing", phase="build", input_sha256="3" * 64, command=args)
