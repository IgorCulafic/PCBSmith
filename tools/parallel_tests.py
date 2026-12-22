"""Run the ordinary test suite as independent parallel shards.

The maintained gate (``tools/verify.py``) runs every test in one process. This
runs the same worker, options and environment once per shard, so the selection
is identical; only the process boundaries differ. Files are never split, each
shard owns its temporary directory, and a file that no shard reported is an
error rather than a silent gap.

    .venv/Scripts/python.exe tools/parallel_tests.py --output DIR [paths...]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from collections import defaultdict
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[1]
DURATIONS = ROOT / ".tmp" / "test-durations.json"
DEFAULT_FILE_SECONDS = 2.0
# KiCad draws its pictures on every core. Beside eight shards one picture took more than
# its 180 s limit instead of 7 s (2026-12-22), so these files run after the others.
ALONE = ("tests/integration/test_divider_highpass_led_authority_cli.py",)


def discover(paths: list[str]) -> list[str]:
    files: set[str] = set()
    for value in paths:
        path = (ROOT / value).resolve()
        found = [path] if path.is_file() else path.rglob("test_*.py")
        files.update(item.relative_to(ROOT).as_posix() for item in found)
    return sorted(files)


def plan_shards(files: list[str], weights: dict[str, float], count: int) -> list[list[str]]:
    """Longest first onto the least loaded shard; ties resolve by name."""
    shards: list[list[str]] = [[] for _ in range(max(1, min(count, len(files))))]
    loads = [0.0] * len(shards)
    for name in sorted(files, key=lambda f: (-weights.get(f, DEFAULT_FILE_SECONDS), f)):
        index = min(range(len(shards)), key=lambda i: (loads[i], i))
        shards[index].append(name)
        loads[index] += weights.get(name, DEFAULT_FILE_SECONDS)
    return [sorted(shard) for shard in shards]


def read_junit(path: Path) -> tuple[dict[str, int], dict[str, float], list[str]]:
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    seconds: dict[str, float] = defaultdict(float)
    failed: list[str] = []
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        counts["tests"] += 1
        classname = case.get("classname", "")
        parts = classname.split(".")
        while parts and not (ROOT / ("/".join(parts) + ".py")).is_file():
            parts.pop()
        if parts:
            seconds["/".join(parts) + ".py"] += float(case.get("time", 0.0))
        for tag, key in (("failure", "failures"), ("error", "errors"), ("skipped", "skipped")):
            if case.find(tag) is not None:
                counts[key] += 1
                if tag != "skipped":
                    failed.append(f"{classname}::{case.get('name')}")
    return counts, dict(seconds), failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="A new diagnostics directory")
    # Half the logical cores leaves room for the KiCad and geometry children tests start.
    parser.add_argument("--shards", type=int, default=max(1, min(8, (os.cpu_count() or 2) // 2)))
    parser.add_argument("paths", nargs="*", default=["tests"])
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    files = discover(args.paths)
    weights = json.loads(DURATIONS.read_text("utf-8")) if DURATIONS.is_file() else {}
    alone = [name for name in files if name in ALONE]
    others = [name for name in files if name not in ALONE]
    shards = plan_shards(others, weights, args.shards) if others else []
    beside = len(shards)
    shards += [alone] if alone else []
    started = time.monotonic()
    running: list[tuple[subprocess.Popen[bytes], TextIO]] = []
    for index, shard in enumerate(shards):
        if index == beside:
            for process, _ in running:
                process.wait()
        environment = dict(os.environ)
        environment.update(
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONDONTWRITEBYTECODE="1",
            QT_QPA_PLATFORM="offscreen",
            HYPOTHESIS_STORAGE_DIRECTORY=str(output / f"hypothesis-{index}"),
        )
        log = (output / f"shard-{index}.log").open("w", encoding="utf-8")
        command = [
            sys.executable, "-B", str(ROOT / "tools" / "verify.py"), "--pytest-worker", "-q",
            "--basetemp", str(output / f"tmp-{index}"),
            "--junitxml", str(output / f"shard-{index}.xml"), *shard,
        ]
        running.append(
            (subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log, stderr=log), log)
        )
    exit_codes = []
    for process, log in running:
        exit_codes.append(process.wait())
        log.close()
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    durations: dict[str, float] = {}
    failed: list[str] = []
    missing: list[str] = []
    for index, shard in enumerate(shards):
        report = output / f"shard-{index}.xml"
        if not report.is_file():
            missing.extend(shard)
            continue
        counts, seconds, names = read_junit(report)
        for key, value in counts.items():
            totals[key] += value
        durations.update(seconds)
        failed.extend(names)
        missing.extend(name for name in shard if name not in seconds)
    passed = not any(exit_codes) and not failed and not missing
    result = {
        "schema": "pcbsmith-parallel-tests-v1",
        "status": "passed" if passed else "failed",
        "files": len(files),
        **totals,
        "elapsed_s": round(time.monotonic() - started, 1),
        "shard_exit_codes": exit_codes,
        "failed_tests": failed,
        "files_without_results": missing,
        "slowest_files": sorted(durations.items(), key=lambda item: -item[1])[:15],
    }
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    DURATIONS.parent.mkdir(exist_ok=True)
    DURATIONS.write_text(json.dumps({**weights, **durations}, indent=0), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
