from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pcbsmith.predesign_gate import (
    ConceptApproval,
    file_sha256,
    require_concept_approval,
    write_approval_request,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
R002_ROOT = REPOSITORY_ROOT / "outputs" / "retro-pad-r002" / "predesign"
R002_BRIEF = R002_ROOT / "normalized-brief.json"
R002_CONCEPT = R002_ROOT / "concept-review.json"
R002_APPROVAL = R002_ROOT / "concept-approval.json"


def test_exact_retained_r002_brief_concept_and_approval_bytes_are_accepted() -> None:
    approval = require_concept_approval(
        project_id="retro-pad",
        normalized_brief_file=R002_BRIEF,
        concept_review_file=R002_CONCEPT,
        approval_file=R002_APPROVAL,
    )

    assert approval.approved
    assert approval.approved_at is not None
    assert approval.approved_at.utcoffset() is not None


def test_historical_exception_is_locked_against_one_byte_mutation(
    tmp_path: Path,
) -> None:
    brief = tmp_path / "normalized-brief.json"
    brief.write_bytes(R002_BRIEF.read_bytes() + b" ")

    with pytest.raises(RuntimeError, match="changed after concept approval"):
        require_concept_approval(
            project_id="retro-pad",
            normalized_brief_file=brief,
            concept_review_file=R002_CONCEPT,
            approval_file=R002_APPROVAL,
        )


def test_historical_approval_file_is_locked_against_whitespace_mutation(
    tmp_path: Path,
) -> None:
    approval_file = tmp_path / "concept-approval.json"
    approval_file.write_bytes(R002_APPROVAL.read_bytes() + b" ")

    with pytest.raises(RuntimeError, match="exact retained Retro-Pad R002"):
        require_concept_approval(
            project_id="retro-pad",
            normalized_brief_file=R002_BRIEF,
            concept_review_file=R002_CONCEPT,
            approval_file=approval_file,
        )


def test_pending_request_can_only_be_written_for_exact_r002(
    tmp_path: Path,
) -> None:
    approval_file = tmp_path / "approval.json"
    request = write_approval_request(
        project_id="retro-pad",
        normalized_brief_file=R002_BRIEF,
        concept_review_file=R002_CONCEPT,
        output_file=approval_file,
    )

    assert not request.approved
    with pytest.raises(RuntimeError, match="pending"):
        require_concept_approval(
            project_id="retro-pad",
            normalized_brief_file=R002_BRIEF,
            concept_review_file=R002_CONCEPT,
            approval_file=approval_file,
        )


def test_nonhistorical_v1_request_must_migrate_to_v2(tmp_path: Path) -> None:
    changed_brief = tmp_path / "normalized-brief.json"
    changed_brief.write_bytes(R002_BRIEF.read_bytes() + b" ")

    with pytest.raises(RuntimeError, match="migrate this request"):
        write_approval_request(
            project_id="retro-pad",
            normalized_brief_file=changed_brief,
            concept_review_file=R002_CONCEPT,
            output_file=tmp_path / "approval.json",
        )


def test_forged_future_v1_approval_must_migrate_to_v2(tmp_path: Path) -> None:
    changed_brief = tmp_path / "normalized-brief.json"
    changed_brief.write_bytes(R002_BRIEF.read_bytes() + b" ")
    forged = ConceptApproval(
        project_id="retro-pad",
        approved=True,
        approved_by="requester",
        approved_at=datetime(2026, 7, 31, 12, 0, tzinfo=UTC),
        normalized_brief_sha256=file_sha256(changed_brief),
        concept_review_sha256=file_sha256(R002_CONCEPT),
        accepted_decisions=("forged future decision",),
    )
    approval_file = tmp_path / "approval.json"
    approval_file.write_text(forged.model_dump_json(indent=2), encoding="utf-8")

    with pytest.raises(RuntimeError, match="migrate this request"):
        require_concept_approval(
            project_id="retro-pad",
            normalized_brief_file=changed_brief,
            concept_review_file=R002_CONCEPT,
            approval_file=approval_file,
        )


def test_v1_request_rejects_partial_brief_instead_of_reading_loose_fields(
    tmp_path: Path,
) -> None:
    partial = tmp_path / "normalized-brief.json"
    partial.write_text('{"outcome":"ready_for_concept"}', encoding="utf-8")

    with pytest.raises(RuntimeError, match="not a full typed artifact"):
        write_approval_request(
            project_id="retro-pad",
            normalized_brief_file=partial,
            concept_review_file=R002_CONCEPT,
            output_file=tmp_path / "approval.json",
        )


def test_v1_approval_requires_timezone_aware_metadata(tmp_path: Path) -> None:
    payload = R002_APPROVAL.read_text(encoding="utf-8").replace(
        "2026-07-20T17:12:00+02:00",
        "2026-07-20T17:12:00",
    )
    approval_file = tmp_path / "approval.json"
    approval_file.write_text(payload, encoding="utf-8")

    with pytest.raises(RuntimeError, match="valid typed v1 record"):
        require_concept_approval(
            project_id="retro-pad",
            normalized_brief_file=R002_BRIEF,
            concept_review_file=R002_CONCEPT,
            approval_file=approval_file,
        )


def test_v1_approval_rejects_caller_project_mismatch() -> None:
    with pytest.raises(RuntimeError, match="different project"):
        require_concept_approval(
            project_id="retro-pad-r001",
            normalized_brief_file=R002_BRIEF,
            concept_review_file=R002_CONCEPT,
            approval_file=R002_APPROVAL,
        )
