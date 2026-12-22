import hashlib
from types import SimpleNamespace

import pytest
from tests.unit.test_board_job import finish
from tests.unit.test_board_job_completion_inventory import completion
from tests.unit.test_board_job_continuation import stopped as stopped
from tests.unit.test_board_job_diagnostic import assessment

from pcbsmith.board_job import JobStopped, _digest, input_identity, run_operation


@pytest.mark.parametrize("option", [("--generation-id", "old"), ("--generation-id=old",)])
def test_inspection_name_checked_before_claim(stopped, option):
    job, _, request = stopped
    job.continue_authorized(request)
    root = job.root / "publication"
    (root / "generations/old").mkdir(parents=True)
    before = job.snapshot()
    with pytest.raises(JobStopped, match="fresh successor"):
        run_operation(job, "pcbsmith.cli", (
            "production-visual-inspect", str(root), *option, "--generation-sha256", "a" * 64,
            "--decisions", "review.json", "--reviewer", "fixture", "--mechanism", "fixture",
        ))
    after = job.snapshot()
    assert after.attempts == before.attempts
    assert after.active_diagnostic is None
    assert after.active_deadline == before.active_deadline


def test_completed_collision_retains_one_exact_successor(tmp_path, monkeypatch):
    job, _, request = completion(tmp_path)
    root = job.root / "publication"
    (root / "generations/old").mkdir(parents=True)
    pointer = root / "CURRENT.json"
    decisions = job.root / "decisions.json"
    pointer.write_text("current")
    decisions.write_text("original")
    request = request.model_copy(update={
        "completion_allowances": {**request.completion_allowances, "visual-inspect": 1},
    })
    job.continue_authorized(request)
    command = (
        "pcbsmith.cli", "production-visual-inspect", str(root), "--generation-id", "old",
        "--generation-sha256", "a" * 64, "--decisions", str(decisions),
    )
    monkeypatch.setattr(
        "pcbsmith.production_workflow.resolve_current_generation",
        lambda _: SimpleNamespace(
            generation_id="old", generation_sha256="a" * 64, transaction_fingerprint="b" * 64
        ),
    )

    def inspect(args):
        return job.claim(
            operation="visual-inspect", phase="verify",
            input_sha256=_digest([input_identity(args[0], args[1:]), "standard"]),
            command=args,
        )

    # The failed attempt predates a software repair, but the decision bytes must match.
    attempt = job.claim(
        operation="visual-inspect", phase="verify", input_sha256="d" * 64, command=command
    )
    finish(job, attempt, "failed", "name collision")
    log = job.root / ".pcbsmith/job-runs" / attempt.token / "logs/visual-inspect.stderr.txt"
    log.parent.mkdir(parents=True)
    log.write_text("error: generation path already exists: " + str(root / "generations/old"))
    job.begin_diagnostic("input error")
    evidence = {
        f.relative_to(job.root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in [log, pointer, decisions]
    }
    job.complete_diagnostic(assessment(job.root).model_copy(update={"evidence": evidence}))
    with pytest.raises(JobStopped, match="authorization"):
        job.resolve_review_generation_collision(token=attempt.token, successor_id="reviewed")
    before = job.snapshot()
    decisions.write_text("changed before recovery")
    with pytest.raises(JobStopped, match="diagnosis does not bind"):
        job.resolve_review_generation_collision(
            token=attempt.token, successor_id="reviewed", authorization="Fixture ID-only approval"
        )
    decisions.write_text("original")
    job.resolve_review_generation_collision(
        token=attempt.token, successor_id="reviewed", authorization="Fixture ID-only approval"
    )
    successor = (*command[:4], "reviewed", *command[5:])
    decisions.write_text("drift")
    with pytest.raises(JobStopped, match="inputs or output changed"):
        inspect(successor)
    decisions.write_text("original")
    finish(job, inspect(successor))
    after = job.snapshot()
    assert after.active_deadline == before.active_deadline
    assert after.attempts[:-1] == before.attempts
    with pytest.raises(JobStopped, match="inventory"):
        inspect(command)


@pytest.fixture
def collision(stopped, monkeypatch):
    job, clock, request = stopped
    job.continue_authorized(request)
    root = job.root / "publication"
    (root / "generations/old").mkdir(parents=True)
    command = (
        "pcbsmith.cli",
        "production-visual-inspect",
        str(root),
        "--generation-id",
        "old",
        "--generation-sha256",
        "a" * 64,
    )
    attempt = job.claim(
        operation="visual-inspect", phase="verify", input_sha256="d" * 64, command=command
    )
    finish(job, attempt, "failed", "name collision")
    log = job.root / ".pcbsmith/job-runs" / attempt.token / "logs/visual-inspect.stderr.txt"
    log.parent.mkdir(parents=True)
    log.write_text("error: generation path already exists: " + str(root / "generations/old"))
    monkeypatch.setattr(
        "pcbsmith.production_workflow.resolve_current_generation",
        lambda _: SimpleNamespace(
            generation_id="old", generation_sha256="a" * 64, transaction_fingerprint="b" * 64
        ),
    )
    return job, attempt, command, log


def test_collision_resolution_preserves_clock_cycles_and_failed_attempt(collision):
    job, attempt, command, _ = collision
    before = job.snapshot()
    job.resolve_review_generation_collision(token=attempt.token, successor_id="reviewed")
    after = job.snapshot()
    assert after.active_deadline == before.active_deadline
    assert after.cycle == before.cycle
    assert after.attempts == before.attempts
    assert after.active_diagnostic is None
    changed = list(command)
    changed[changed.index("--generation-id") + 1] = "reviewed"
    next_attempt = job.claim(
        operation="visual-inspect", phase="verify", input_sha256="e" * 64, command=tuple(changed)
    )
    finish(job, next_attempt)


def test_collision_resolution_rejects_real_review_failure(collision):
    job, attempt, _, log = collision
    log.write_text("error: inspection rejected")
    with pytest.raises(JobStopped, match="exact precommit"):
        job.resolve_review_generation_collision(token=attempt.token, successor_id="reviewed")
    assert job.snapshot().active_diagnostic is not None


def test_collision_resolution_rejects_existing_successor(collision):
    job, attempt, _, _ = collision
    with pytest.raises(JobStopped, match="fresh"):
        job.resolve_review_generation_collision(token=attempt.token, successor_id="old")


def test_collision_retry_cannot_change_other_inputs(collision):
    job, attempt, command, _ = collision
    job.resolve_review_generation_collision(token=attempt.token, successor_id="reviewed")
    with pytest.raises(JobStopped, match="only successor"):
        job.claim(
            operation="visual-inspect", phase="verify", input_sha256="e" * 64, command=command
        )
