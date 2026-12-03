"""Tests for the wscript-launched hidden task (no console popup)."""

import os
import subprocess
import threading

from src import task_scheduler


def _fake_run(captured):
    def fake_run(argv, **kwargs):
        captured.setdefault("calls", []).append(list(argv))
        if "/XML" in argv:
            xml_path = argv[argv.index("/XML") + 1]
            with open(xml_path, encoding="utf-16") as f:
                captured["xml"] = f.read()

        class Result:
            returncode = 0

        return Result()

    return fake_run


def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler.tempfile, "gettempdir", lambda: str(tmp_path))
    captured = {}
    monkeypatch.setattr(subprocess, "run", _fake_run(captured))
    return captured


def _wscript():
    return os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "wscript.exe")


def test_create_task_action_is_wscript_with_launcher(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    assert task_scheduler.create_task("testtool", str(exe)) is True

    xml = captured["xml"]
    assert f"<Command>{_wscript()}</Command>" in xml
    launcher = os.path.join(str(tmp_path), "testtool_hidden.vbs")
    assert f'"{launcher}" "{exe}"' in xml
    assert "<Hidden>true</Hidden>" in xml
    assert (tmp_path / "testtool_hidden.vbs").is_file()


def test_create_task_passes_source_arguments(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    task_scheduler.create_task("testtool", "python.exe", '"C:\\repo\\src\\main.py"')
    xml = captured["xml"]
    assert '"python.exe" "C:\\repo\\src\\main.py"' in xml


def test_run_task_rewrites_missing_launcher(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    task_scheduler.create_task("testtool", str(exe))
    launcher = tmp_path / "testtool_hidden.vbs"
    launcher.unlink()
    assert task_scheduler.run_task("testtool", str(exe)) is True
    assert launcher.is_file()
    commands = [argv[1] for argv in captured["calls"] if argv[0] == "schtasks"]
    assert "/End" in commands and "/Run" in commands


def test_task_run_lock_serializes_threads():
    first_entered = threading.Event()
    second_attempted = threading.Event()
    second_entered = threading.Event()
    release_first = threading.Event()
    active = 0
    max_active = 0

    def first():
        nonlocal active, max_active
        with task_scheduler.task_run_lock("mutex-test"):
            active += 1
            max_active = max(max_active, active)
            first_entered.set()
            release_first.wait(5)
            active -= 1

    def second():
        nonlocal active, max_active
        first_entered.wait(5)
        second_attempted.set()
        with task_scheduler.task_run_lock("mutex-test"):
            active += 1
            max_active = max(max_active, active)
            second_entered.set()
            active -= 1

    first_thread = threading.Thread(target=first)
    second_thread = threading.Thread(target=second)
    first_thread.start()
    assert first_entered.wait(5)
    second_thread.start()
    try:
        assert second_attempted.wait(5)
        assert not second_entered.wait(0.1)
    finally:
        release_first.set()
    first_thread.join(5)
    second_thread.join(5)

    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert second_entered.is_set()
    assert max_active == 1


def test_delete_task_removes_launcher(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    task_scheduler.create_task("testtool", str(exe))
    assert (tmp_path / "testtool_hidden.vbs").is_file()
    assert task_scheduler.delete_task("testtool") is True
    assert not (tmp_path / "testtool_hidden.vbs").exists()


def test_create_task_cleans_up_xml(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    task_scheduler.create_task("testtool", str(exe))
    assert not (tmp_path / "testtool_task.xml").exists()


def test_launcher_xml_escapes_special_chars(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "my tool&co.exe"
    task_scheduler.create_task("testtool", str(exe))
    assert "my tool&amp;co.exe" in captured["xml"]


def test_secure_task_target_requires_machine_program_files(monkeypatch, tmp_path):
    program_files = tmp_path / "Program Files"
    program_files.mkdir()
    installed = program_files / "PasteAsSymlinkWin.exe"
    installed.write_bytes(b"MZ")
    user_app = tmp_path / "AppData" / "PasteAsSymlinkWin.exe"
    user_app.parent.mkdir()
    user_app.write_bytes(b"MZ")
    monkeypatch.setattr(
        task_scheduler, "_program_files_dir", lambda: str(program_files)
    )

    assert task_scheduler.is_secure_task_target(str(installed))
    assert not task_scheduler.is_secure_task_target(str(user_app))


def test_create_task_rejects_unprotected_target(monkeypatch, tmp_path):
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: False)

    assert not task_scheduler.create_task("testtool", str(exe))
    assert not (tmp_path / "testtool-elevation.vbs").exists()
