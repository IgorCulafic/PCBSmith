from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pcbsmith.kicad.cli import (
    KiCadInstall,
    find_kicad_cli,
    run_kicad_process,
    run_progress_guarded_camera,
)


@pytest.mark.parametrize(
    ("samples", "stop"),
    [
        ([], None),
        (["35", "50", "67", "84"], None),
        (["20", "49"], 180),
        (["50", "50"], 180),
        (["30", "101"], 180),
        (["34", "60%", "80"], 180),
        (["35", "65", "66"], 240),
        (["35", "65", "89", "88"], 300),
        (["35", "50", "67", "84", "100"], 360),
    ],
)
def test_camera_requires_measurable_progress(monkeypatch, samples, stop):
    command = ("kicad-cli", "pcb", "render")
    launched = []
    messages = []

    class Camera:
        def __init__(self, args, stdout, stderr):
            launched.append(self)
            assert args == command
            self.samples = iter(samples)
            self.stdout = stdout
            self.returncode = None
            stderr.write(b"warning\n")
            stderr.flush()

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -1

        def wait(self, timeout=None):
            if timeout is None:
                assert self.returncode is not None
                return self.returncode
            value = next(self.samples, None)
            if value is None:
                self.returncode = 0
                return 0
            self.stdout.write(f"Rendering: {value} \r\n".encode())
            self.stdout.flush()
            raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(subprocess, "Popen", Camera)
    if stop:
        with pytest.raises(subprocess.TimeoutExpired) as error:
            run_progress_guarded_camera(command, progress=messages.append)
        assert error.value.timeout == stop
        assert b"Rendering:" in error.value.stdout
        assert error.value.stderr == b"warning\n"
        assert launched[0].returncode == -1
    else:
        result = run_progress_guarded_camera(command, progress=messages.append)
        assert result.returncode == 0 and result.stderr == "warning\n"
        assert len(messages) == len(samples)
    assert len(launched) == 1


def test_camera_allowance_does_not_apply_to_other_processes():
    with pytest.raises(ValueError, match="pcb render"):
        run_progress_guarded_camera(("kicad-cli", "pcb", "drc"), progress=print)


def test_find_kicad_cli_uses_environment_override(tmp_path: Path, monkeypatch) -> None:
    executable = tmp_path / "kicad-cli.exe"
    executable.write_text("", encoding="utf-8")
    monkeypatch.setenv("PCBSMITH_KICAD_CLI", str(executable))

    assert find_kicad_cli() == KiCadInstall(path=executable, source="PCBSMITH_KICAD_CLI")


def test_run_kicad_process_captures_command_output() -> None:
    def fake_runner(command, **_kwargs):
        assert _kwargs["timeout"] == 180
        return subprocess.CompletedProcess(command, 0, stdout="10.0.2\n", stderr="")

    result = run_kicad_process(
        (Path("kicad-cli.exe"), "version"),
        runner=fake_runner,
    )

    assert result.returncode == 0
    assert result.command == ("kicad-cli.exe", "version")
    assert result.stdout == "10.0.2\n"
    assert result.stderr == ""


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_native_process_requires_finite_positive_timeout(timeout):
    with pytest.raises(ValueError, match="positive finite timeout"):
        run_kicad_process(("unused-native-executable",), timeout_seconds=timeout)


def test_run_kicad_erc_rejects_path_traversal_report_names() -> None:
    from pathlib import Path

    import pytest

    from pcbsmith.kicad.validate import run_kicad_erc

    for bad in ("../escape.json", "sub/dir.json", "..", ""):
        with pytest.raises(ValueError, match="bare file name"):
            run_kicad_erc(Path("x.kicad_sch"), report_name=bad)
