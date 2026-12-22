"""Read-only observations of placement proposals. Never a CAD acceptance criterion."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pcbsmith.kicad.library import _atom, parse_sexpr
from pcbsmith.kicad.native_edits import child, object_id, reference

Pose = tuple[float, float, float]
State = dict[str, Pose]


def pose(x: float, y: float, degrees: float) -> Pose:
    if not all(math.isfinite(v) for v in (x, y, degrees)):
        raise ValueError("placement requires finite coordinates")
    return (round(float(x), 6), round(float(y), 6), round(float(degrees) % 360, 6) % 360)


def angle_delta(a: float, b: float) -> float:
    return abs((b - a + 180) % 360 - 180)


def trajectory(states: Sequence[State]) -> dict[str, Any]:
    """Use applied states only. Stationary components have undefined backtracking."""
    if not states or any(s.keys() != states[0].keys() for s in states):
        raise ValueError("trajectory requires a fixed reference set")
    normalized = [{k: pose(*v) for k, v in state.items()} for state in states]
    keys = [tuple(sorted(s.items())) for s in normalized]
    seen = {keys[0]}
    repeated = 0
    for before, after in zip(keys, keys[1:], strict=False):
        repeated += int(before != after and after in seen)
        seen.add(after)
    parts = {}
    for ref in sorted(states[0]):
        chain = [s[ref] for s in normalized]
        visits = {chain[0]}
        moves = turns = returns = 0
        distance = rotation = 0.0
        for a, b in zip(chain, chain[1:], strict=False):
            distance += math.dist(a[:2], b[:2])
            rotation += angle_delta(a[2], b[2])
            moves += int(a[:2] != b[:2])
            turns += int(a[2] != b[2])
            returns += int(a != b and b in visits)
            visits.add(b)
        net = math.dist(chain[0][:2], chain[-1][:2])
        angle = angle_delta(chain[0][2], chain[-1][2])
        parts[ref] = dict(
            translations=moves,
            rotations=turns,
            revisits=returns,
            travel_mm=distance,
            displacement_mm=net,
            backtracking=max(0.0, 1 - net / distance) if distance else None,
            travel_deg=rotation,
            displacement_deg=angle,
            angular_backtracking=max(0.0, 1 - angle / rotation) if rotation else None,
        )
    return dict(
        parts=parts,
        repeated_states=repeated,
        **{
            k: sum(p[k] for p in parts.values() if p[k] is not None)
            for k in (
                "translations",
                "rotations",
                "revisits",
                "travel_mm",
                "travel_deg",
                "displacement_mm",
            )
        },
    )


def native_state(board: Path) -> tuple[State, dict[str, str]]:
    result: State = {}
    names = {}
    for i, node in enumerate(parse_sexpr(board.read_text(encoding="utf-8"))):
        if not isinstance(node, list) or not node or node[0] != "footprint":
            continue
        name = reference(node)
        if not name or name in result:
            raise ValueError("ambiguous native reference")
        values = [float(_atom(v)) for v in child(node, "at")[1:]]
        result[name] = pose(values[0], values[1], values[2] if len(values) == 3 else 0)
        names[object_id(node, i)] = name
    return result, names


def observe_edit(board: Path, request: Path) -> dict[str, Any]:
    """Snapshot the requested batch before the worker can reject it."""
    raw = request.read_bytes()
    data = json.loads(raw)
    edits = [e for e in data.get("edits", []) if e["kind"] == "component"]
    if not edits:
        return {}
    initial, aliases = native_state(board)
    targets = []
    for edit in edits:
        ref = aliases.get(edit["target"], edit["target"])
        targets.append({"reference": ref, "from": initial.get(ref), "edit": edit})
    return dict(
        schema="pcbsmith-placement-observation-v1",
        source_sha256=hashlib.sha256(board.read_bytes()).hexdigest(),
        request_sha256=hashlib.sha256(raw).hexdigest(),
        rationale=data.get("rationale"),
        before=initial,
        proposals=targets,
    )


def edit_result(
    observation: dict[str, Any], board: Path, output: Path, passed: bool
) -> dict[str, Any]:
    receipt = output / "revision.json"
    report = json.loads(receipt.read_bytes()) if receipt.is_file() else {}
    accepted = passed and report.get("status") in ("digitally_checked_candidate", "no_change")
    after: State | None = None
    if accepted:
        candidate = output / "design" / board.name
        if (
            hashlib.sha256(candidate.read_bytes()).hexdigest()
            != report["candidate_inputs"][board.name]
            or report["source_inputs"][board.name] != observation["source_sha256"]
        ):
            raise ValueError("candidate/source identity mismatch")
        after, _ = native_state(candidate)
    return dict(
        candidate_accepted=accepted,
        revision_status=report.get("status"),
        after=after,
        metrics=trajectory([observation["before"], after])
        if after is not None and after.keys() == observation["before"].keys()
        else None,
    )
