from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

KICAD_CLI_ENV = "PCBSMITH_KICAD_CLI"
WINDOWS_KICAD_CLI = Path("C:/Program Files/KiCad/10.0/bin/kicad-cli.exe")


class KiCadInstall(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: Path
    source: str


class KiCadProcessResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


def find_kicad_cli() -> KiCadInstall | None:
    env_path = os.environ.get(KICAD_CLI_ENV)
    if env_path:
        candidate = Path(env_path)
        if candidate.exists():
            return KiCadInstall(path=candidate, source=KICAD_CLI_ENV)

    path_candidate = shutil.which("kicad-cli")
    if path_candidate:
        return KiCadInstall(path=Path(path_candidate), source="PATH")

    if WINDOWS_KICAD_CLI.exists():
        return KiCadInstall(path=WINDOWS_KICAD_CLI, source="known_windows_path")

    return None


def run_kicad_process(
    command: Sequence[str | Path],
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    timeout_seconds: float = 180,
) -> KiCadProcessResult:
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("KiCad execution requires a positive finite timeout")
    command_text = tuple(str(part) for part in command)
    completed = runner(
        list(command_text),
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout_seconds,
    )
    return KiCadProcessResult(
        command=command_text,
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def run_progress_guarded_camera(
    command: Sequence[str | Path], *, progress: Callable[[str], None]
) -> KiCadProcessResult:
    """Keep one slow render alive only while it advances toward a six-minute cap."""
    args = tuple(map(str, command))
    if args[1:3] != ("pcb", "render"):
        raise ValueError("Camera progress supervision requires pcb render")
    # Independent read handles allow sampling without moving the child's file
    # position or blocking on a full stdout/stderr pipe on Windows.
    with tempfile.TemporaryDirectory(prefix="pcbsmith-camera-") as tmp:
        out, err = Path(tmp) / "stdout", Path(tmp) / "stderr"
        with out.open("wb") as stdout, err.open("wb") as stderr:
            started = time.monotonic()
            child = subprocess.Popen(args, stdout=stdout, stderr=stderr)
            try:
                previous = 0
                for mark in (120, 180, 240, 300, 360):
                    try:
                        child.wait(timeout=max(0, started + mark - time.monotonic()))
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    data = out.read_bytes()
                    values = re.findall(rb"(?m)^Rendering:[ \t]+([0-9]{1,3})[ \t]*\r?\n", data)
                    percent = int(values[-1]) if values else 0
                    progress(f"Camera at {mark} s, last rendering percentage {percent}")
                    if mark >= 180 and (
                        mark == 360 or not previous < percent <= 100 or percent * 360 < mark * 100
                    ):
                        raise subprocess.TimeoutExpired(
                            args, mark, output=data, stderr=err.read_bytes()
                        )
                    previous = percent
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
        return KiCadProcessResult(
            command=args,
            returncode=child.returncode,
            stdout=out.read_text(encoding="utf-8", errors="replace"),
            stderr=err.read_text(encoding="utf-8", errors="replace"),
        )
