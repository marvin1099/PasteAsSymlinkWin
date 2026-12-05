"""Tests for executable/script path resolution (uv-launcher regression)
and write-probe cleanup on failed UAC launches."""

import os
import sys
from contextlib import nullcontext

import pytest

from src import elevation
from src.elevation import get_exe_path
from src.symlink_ops import PROBE_PREFIX, PROBE_SUFFIX


def _probe_path(tmp_path, suffix: str = "deadbeef", pid: int | None = None) -> str:
    """A well-formed probe name (current PID by default)."""
    pid = os.getpid() if pid is None else pid
    return str(tmp_path / f"{PROBE_PREFIX}{pid}_{suffix}{PROBE_SUFFIX}")


def _write_probe(path: str) -> None:
    name = os.path.basename(path)
    token = name[len(PROBE_PREFIX) : -len(PROBE_SUFFIX)]
    with open(path, "w", encoding="utf-8") as f:
        f.write(token)


def test_script_path_returned_as_is(tmp_path, monkeypatch):
    """.py script path is returned unchanged."""
    script = tmp_path / "main.py"
    script.write_text("")
    monkeypatch.setattr(sys, "argv", [str(script)])
    assert get_exe_path() == str(script)


def test_extensionless_path_resolves_to_exe(tmp_path, monkeypatch):
    """uv launcher reports argv[0] without .exe → resolve to real exe."""
    launcher = tmp_path / "PasteAsSymlinkWin.exe"
    launcher.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "argv", [os.path.join(tmp_path, "PasteAsSymlinkWin")])
    assert get_exe_path() == str(launcher)


def test_missing_path_no_exe_returns_argv0(tmp_path, monkeypatch):
    """Neither argv[0] nor .exe variant exists → return argv[0] unchanged."""
    base = os.path.join(tmp_path, "nope")
    monkeypatch.setattr(sys, "argv", [base])
    assert get_exe_path() == base


def _fake_shell_execute_ex(monkeypatch, ok):
    """Fake ShellExecuteExW; captures what the launch would have received."""
    captured = {}

    def fake(info_ptr):
        info = getattr(info_ptr, "_obj", None) or info_ptr[0]
        captured["verb"] = info.lpVerb
        captured["file"] = info.lpFile
        captured["params"] = info.lpParameters
        return ok

    monkeypatch.setattr(elevation._shell32, "ShellExecuteExW", fake)
    return captured


def test_declined_uac_removes_probe(tmp_path, monkeypatch):
    """UAC refused → the probe no child will verify must be deleted."""
    probe = _probe_path(tmp_path)
    _write_probe(probe)
    _fake_shell_execute_ex(monkeypatch, False)  # declined prompt
    launched = elevation._launch_uac("C:\\tool.exe", "", [f"/probe:{probe}"])
    assert launched is False
    assert not os.path.exists(probe)


def test_declined_uac_ignores_forged_probe_shape(tmp_path, monkeypatch):
    """Another PID's probe-shaped file is not owned by this invocation."""
    forged = _probe_path(tmp_path, pid=99999999)
    _write_probe(forged)
    _fake_shell_execute_ex(monkeypatch, False)
    launched = elevation._launch_uac("C:\\tool.exe", "", [f"/probe:{forged}"])
    assert launched is False
    assert os.path.exists(forged)


def test_declined_uac_ignores_unrelated_file(tmp_path, monkeypatch):
    """A non-probe path is never removed as UAC cleanup."""
    forged = tmp_path / "important.txt"
    forged.write_text("keep", encoding="utf-8")
    _fake_shell_execute_ex(monkeypatch, False)
    launched = elevation._launch_uac("C:\\tool.exe", "", [f"/probe:{forged}"])
    assert launched is False
    assert forged.read_text(encoding="utf-8") == "keep"


def test_accepted_uac_keeps_probe_for_child(tmp_path, monkeypatch):
    probe = _probe_path(tmp_path)
    _write_probe(probe)
    _fake_shell_execute_ex(monkeypatch, True)
    launched = elevation._launch_uac("C:\\tool.exe", "", [f"/probe:{probe}"])
    assert launched is True
    assert os.path.exists(probe)


def test_launch_uac_quotes_trailing_backslash_destination(monkeypatch):
    """A destination typed as ``...dir\\`` must survive quoting intact.

    Naive quoting turned the backslash before the closing quote into an
    escaped quote; the elevated child then received mangled arguments and
    exited without doing the overwrite while the caller kept waiting.
    """
    captured = _fake_shell_execute_ex(monkeypatch, True)
    launched = elevation._launch_uac("C:\\tool.exe", "", ["C:\\src dir\\a.txt", "C:\\dest\\"])
    assert launched is True
    assert captured["verb"] == "runas"
    assert captured["file"] == "C:\\tool.exe"
    params = captured["params"]
    assert "/restart" in params
    assert '"C:\\src dir\\a.txt"' in params
    assert '"C:\\dest\\\\"' in params


def test_remove_probe_arg_tolerates_missing_and_unrelated_args(tmp_path):
    missing = _probe_path(tmp_path, suffix="gone")
    unrelated = tmp_path / "keepme.txt"
    unrelated.write_text("x", encoding="utf-8")
    elevation._remove_probe_arg(["/restart", f"/probe:{missing}", str(unrelated)])
    assert unrelated.exists()


def test_disabled_task_setting_uses_uac_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(elevation, "get_launch_command", lambda: (r"C:\tool.exe", ""))
    monkeypatch.setattr(elevation, "get_exe_path", lambda: r"C:\tool.exe")
    monkeypatch.setattr(elevation.task_scheduler, "is_secure_task_target", lambda path: True)
    monkeypatch.setattr(
        elevation.task_scheduler,
        "task_exists",
        lambda *args: (_ for _ in ()).throw(AssertionError("task must be skipped")),
    )
    monkeypatch.setattr(elevation, "is_admin", lambda: False)
    monkeypatch.setattr(elevation.writeback, "should_relay", lambda: False)
    monkeypatch.setattr(
        elevation,
        "_launch_uac",
        lambda command, task_args, args: calls.append(("uac", command, task_args, args)) or False,
    )
    monkeypatch.setattr(elevation, "_exit_process", lambda code: calls.append(("exit", code)))

    elevation.elevate("tool", [r"C:\destination"], allow_task=False)

    assert calls == [
        ("uac", r"C:\tool.exe", "", [r"C:\destination"]),
        ("exit", 1),
    ]


def test_uac_relay_uses_bounded_connect_timeout(monkeypatch):
    """The UAC relay must not wait the full writeback timeout for a dead child."""
    captured = {}

    def fake_parent(
        launch,
        args,
        *,
        silent=False,
        connect_timeout=None,
        require_child=False,
    ):
        captured["timeout"] = connect_timeout
        return 0

    monkeypatch.setattr(elevation.writeback, "run_writeback_parent", fake_parent)
    monkeypatch.setattr(elevation, "get_launch_command", lambda: (r"C:\tool.exe", ""))
    monkeypatch.setattr(elevation.task_scheduler, "is_secure_task_target", lambda _path: False)
    monkeypatch.setattr(elevation, "is_admin", lambda: False)
    monkeypatch.setattr(elevation.writeback, "should_relay", lambda: True)
    monkeypatch.setattr(elevation, "_launch_uac", lambda *_args: False)
    monkeypatch.setattr(elevation, "_exit_process", lambda code: None)

    elevation.elevate("tool", [r"C:\destination"], allow_task=False)

    assert captured["timeout"] == elevation._UAC_CHILD_CONNECT_TIMEOUT


def test_accepted_task_without_child_falls_back_to_uac(monkeypatch):
    """A task accepted by Scheduler but with no worker must not hang or suppress UAC."""
    monkeypatch.setattr(elevation, "get_launch_command", lambda: (r"C:\tool.exe", ""))
    monkeypatch.setattr(elevation, "get_exe_path", lambda: r"C:\tool.exe")
    monkeypatch.setattr(elevation.task_scheduler, "is_secure_task_target", lambda _path: True)
    monkeypatch.setattr(elevation.task_scheduler, "task_exists", lambda *_args: True)
    monkeypatch.setattr(elevation.task_scheduler, "run_task", lambda *_args: True)
    monkeypatch.setattr(elevation.task_scheduler, "task_run_lock", lambda _name: nullcontext())
    monkeypatch.setattr(elevation.task_scheduler, "delete_args_file", lambda _name: None)
    monkeypatch.setattr(elevation, "is_admin", lambda: False)
    monkeypatch.setattr(elevation.writeback, "should_relay", lambda: True)
    monkeypatch.setattr(elevation, "_TASK_CHILD_CONNECT_TIMEOUT", 0.01)

    uac_calls = []
    monkeypatch.setattr(
        elevation,
        "_launch_uac",
        lambda command, task_args, args: uac_calls.append((command, task_args, args)) or False,
    )
    monkeypatch.setattr(
        elevation,
        "_exit_process",
        lambda code: (_ for _ in ()).throw(SystemExit(code)),
    )

    with pytest.raises(SystemExit) as exit_info:
        elevation.elevate("tool", ["/f", "source", "destination"], allow_task=True)

    assert exit_info.value.code == 1
    assert len(uac_calls) == 1
    command, task_args, args = uac_calls[0]
    assert (command, task_args) == (r"C:\tool.exe", "")
    assert args[:3] == ["/f", "source", "destination"]
    assert "/writeback" in args
