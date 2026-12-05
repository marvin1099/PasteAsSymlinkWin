"""Tests for the wscript-launched hidden task (no console popup)."""

import base64
import os
import subprocess
import threading
import xml.etree.ElementTree as ET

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
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: True)
    captured = {}
    monkeypatch.setattr(subprocess, "run", _fake_run(captured))
    return captured


def _wscript():
    return os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "wscript.exe")


def _powershell_script(argv):
    encoded = argv[argv.index("-EncodedCommand") + 1]
    return base64.b64decode(encoded).decode("utf-16le")


def test_create_task_action_is_wscript_with_launcher(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    install_dir = tmp_path / "Program Files" / "PasteAsSymlinkWin"
    install_dir.mkdir(parents=True)
    exe = install_dir / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    assert task_scheduler.create_task("testtool", str(exe)) is True

    xml = captured["xml"]
    assert f"<Command>{_wscript()}</Command>" in xml
    launcher = os.path.join(str(install_dir), "app", "testtool-elevation.vbs")
    assert f'"{launcher}" "{exe}"' in xml
    assert '/taskwriteback "$(Arg0)"' in xml
    assert "<MultipleInstancesPolicy>Queue</MultipleInstancesPolicy>" in xml
    assert "<Hidden>true</Hidden>" in xml
    # S4U: the task must start even when its principal is not logged on,
    # without a stored password and without a UAC prompt.
    assert "<LogonType>S4U</LogonType>" in xml
    assert "<RunLevel>HighestAvailable</RunLevel>" in xml
    assert (install_dir / "app" / "testtool-elevation.vbs").is_file()
    acl_script = next(
        _powershell_script(argv) for argv in captured["calls"] if "-EncodedCommand" in argv
    )
    assert "SetSecurityDescriptor" in acl_script
    assert "(A;;FRFX;;;BU)" in acl_script
    root = ET.fromstring(xml)
    ns = {"task": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    principal = root.find("task:Principals/task:Principal", ns)
    actions = root.find("task:Actions", ns)
    assert principal is not None
    assert actions is not None
    assert principal.attrib["id"] == actions.attrib["Context"]


def test_create_task_passes_source_arguments(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "python.exe"
    script = tmp_path / "src" / "main.py"
    exe.write_bytes(b"MZ")
    script.parent.mkdir()
    script.write_text("", encoding="utf-8")
    task_scheduler.create_task("testtool", str(exe), f'"{script}"')
    xml = captured["xml"]
    assert f'"{exe}" "{script}"' in xml


def test_run_task_refuses_missing_protected_launcher(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    task_scheduler.create_task("testtool", str(exe))
    launcher = tmp_path / "app" / "testtool-elevation.vbs"
    launcher.unlink()
    captured["calls"].clear()
    assert task_scheduler.run_task("testtool", str(exe), 45678) is False
    assert not captured["calls"]


def test_run_task_runs_with_existing_protected_launcher(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    task_scheduler._ensure_launcher("testtool", str(exe))
    captured.setdefault("calls", []).clear()

    assert task_scheduler.run_task("testtool", str(exe), 45678) is True
    scripts = [_powershell_script(argv) for argv in captured["calls"] if "-EncodedCommand" in argv]
    assert len(scripts) == 1
    assert ".Run([string[]]@('45678'))" in scripts[0]
    assert "GetTask('testtoolelevationtask')" in scripts[0]


def test_task_exists_requires_protected_launcher(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: True)
    captured = {}
    monkeypatch.setattr(subprocess, "run", _fake_run(captured))
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")

    assert not task_scheduler.task_exists("testtool", str(exe))
    task_scheduler._ensure_launcher("testtool", str(exe))
    assert task_scheduler.task_exists("testtool", str(exe))
    assert captured["calls"][-1] == [
        "schtasks",
        "/Query",
        "/TN",
        "testtoolelevationtask",
    ]


def test_task_exists_retries_transient_query_failure(monkeypatch, tmp_path):
    """One failed lookup (blip after a repair) must not cost a UAC prompt."""
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: True)
    monkeypatch.setattr(task_scheduler, "_QUERY_RETRY_DELAY", 0.0)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    task_scheduler._ensure_launcher("testtool", str(exe))
    queries = []

    class Result:
        def __init__(self, rc):
            self.returncode = rc

    def fake_run(argv, **kwargs):
        queries.append(list(argv))
        return Result(1 if len(queries) == 1 else 0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert task_scheduler.task_exists("testtool", str(exe)) is True
    assert len(queries) == 2


def test_task_exists_persistent_failure_reports_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: True)
    monkeypatch.setattr(task_scheduler, "_QUERY_RETRY_DELAY", 0.0)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    task_scheduler._ensure_launcher("testtool", str(exe))
    queries = []

    class Result:
        returncode = 1

    monkeypatch.setattr(subprocess, "run", lambda argv, **kwargs: queries.append(argv) or Result())

    assert task_scheduler.task_exists("testtool", str(exe)) is False
    assert len(queries) == 2


def test_task_exists_insecure_target_skips_query(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: False)
    queries = []

    class Result:
        returncode = 0

    monkeypatch.setattr(subprocess, "run", lambda argv, **kwargs: queries.append(argv) or Result())

    assert task_scheduler.task_exists("testtool", r"C:\somewhere\tool.exe") is False
    assert queries == []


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
    exe.write_bytes(b"MZ")
    task_scheduler.create_task("testtool", str(exe))
    assert (tmp_path / "app" / "testtool-elevation.vbs").is_file()
    assert task_scheduler.delete_task("testtool", str(exe)) is True
    assert not (tmp_path / "app" / "testtool-elevation.vbs").exists()


def test_create_task_cleans_up_xml(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    task_scheduler.create_task("testtool", str(exe))
    assert not (tmp_path / "testtool_task.xml").exists()


def test_launcher_xml_escapes_special_chars(monkeypatch, tmp_path):
    captured = _isolate(monkeypatch, tmp_path)
    exe = tmp_path / "my tool&co.exe"
    exe.write_bytes(b"MZ")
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
    monkeypatch.setattr(task_scheduler, "_program_files_dir", lambda: str(program_files))

    assert task_scheduler.is_secure_task_target(str(installed))
    assert not task_scheduler.is_secure_task_target(str(user_app))


def test_create_task_rejects_unprotected_target(monkeypatch, tmp_path):
    exe = tmp_path / "PasteAsSymlinkWin.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(task_scheduler, "is_secure_task_target", lambda path: False)

    assert not task_scheduler.create_task("testtool", str(exe))
    assert not (tmp_path / "app" / "testtool-elevation.vbs").exists()
