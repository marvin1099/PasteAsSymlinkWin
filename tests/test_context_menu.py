"""Tests for context menu command building (uv-launcher regression)."""

import sys
from types import SimpleNamespace

from src import context_menu
from src.config import APP_BASENAME
from src.context_menu import _exe_command


def test_py_script_runs_via_python(tmp_path, monkeypatch):
    """.py script → "<python>" "<script>""" ""
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\py\python.exe")
    script = tmp_path / "main.py"
    script.write_text("")
    cmd = _exe_command(str(script))
    assert cmd == f'"C:\\py\\python.exe" "{script}"'


def test_launcher_exe_runs_directly(tmp_path, monkeypatch):
    """uv/pip launcher exe → direct invocation, not via python."""
    monkeypatch.delattr(sys, "frozen", raising=False)
    launcher = tmp_path / "PasteAsSymlinkWin.exe"
    launcher.write_bytes(b"MZ")
    cmd = _exe_command(str(launcher))
    assert cmd == f'"{launcher}"'


def test_frozen_runs_directly(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    cmd = _exe_command(rf"C:\Program Files\{APP_BASENAME}\{APP_BASENAME}.exe")
    assert cmd == rf'"C:\Program Files\{APP_BASENAME}\{APP_BASENAME}.exe"'


def test_add_context_menu_uses_branded_key_and_removes_syslink(monkeypatch):
    created = []
    deleted = []
    written = []

    def create_key(root, path, *_args):
        created.append((root, path))
        return (root, path)

    def set_value(key, value_name, _reserved, _typ, value):
        written.append(value)

    fake_winreg = SimpleNamespace(
        HKEY_CLASSES_ROOT=1,
        HKEY_CURRENT_USER=2,
        KEY_ALL_ACCESS=3,
        REG_SZ=4,
        CreateKeyEx=create_key,
        SetValueEx=set_value,
        CloseKey=lambda *_args: None,
        DeleteKeyEx=lambda root, path: deleted.append((root, path)),
    )
    monkeypatch.setattr(context_menu, "winreg", fake_winreg)

    context_menu.add_context_menu(r"C:\Program Files\PasteAsSymlinkWin.exe")

    paths = [path for _, path in created]
    assert rf"Directory\shell\{APP_BASENAME}" in paths
    assert rf"Directory\Background\shell\{APP_BASENAME}" in paths
    assert (1, r"Directory\shell\SysLink") in deleted
    assert (1, r"Directory\Background\shell\SysLink") in deleted
    # Machine-scope label.
    assert "Create Symlinks Here" in written
    # The context menu runs where the user is present, so it must ask for
    # the GUI conflict dialog on duplicate names.
    commands = [v for v in written if isinstance(v, str) and '"%V"' in v]
    assert commands
    for command in commands:
        assert "/gui" in command


def test_user_scope_menu_uses_dedicated_key_and_label(monkeypatch):
    """User installs register their own key/label and never touch HKCR."""
    created = []
    deleted = []
    written = []

    def create_key(root, path, *_args):
        if root == 1:  # HKCR: a standard user cannot write machine-wide
            raise OSError("access denied")
        created.append((root, path))
        return (root, path)

    fake_winreg = SimpleNamespace(
        HKEY_CLASSES_ROOT=1,
        HKEY_CURRENT_USER=2,
        KEY_ALL_ACCESS=3,
        REG_SZ=4,
        CreateKeyEx=create_key,
        SetValueEx=lambda key, name, _r, _t, value: written.append(value),
        CloseKey=lambda *_args: None,
        DeleteKeyEx=lambda root, path: deleted.append((root, path)),
    )
    monkeypatch.setattr(context_menu, "winreg", fake_winreg)

    context_menu.add_context_menu(
        r"C:\Users\u\PasteAsSymlinkWin\PasteAsSymlinkWin.exe", user_scope=True
    )

    paths = [path for _, path in created]
    assert rf"Software\Classes\Directory\shell\{APP_BASENAME}User" in paths
    plain = rf"Software\Classes\Directory\shell\{APP_BASENAME}"
    assert not any("SysLink" in path or path == plain for path in paths)
    assert deleted and all(root == 2 for root, _path in deleted)
    assert "Create User Symlinks Here" in written
    assert "Create Symlinks Here" not in written


def test_user_scope_menu_never_writes_hkcr_even_for_admin(monkeypatch):
    """An admin doing a per-user install must not publish the user menu
    machine-wide - HKCR would show it to every user with dead paths."""
    created = []

    def create_key(root, path, *_args):
        created.append((root, path))
        return (root, path)

    fake_winreg = SimpleNamespace(
        HKEY_CLASSES_ROOT=1,
        HKEY_CURRENT_USER=2,
        KEY_ALL_ACCESS=3,
        REG_SZ=4,
        CreateKeyEx=create_key,
        SetValueEx=lambda *args: None,
        CloseKey=lambda *_args: None,
        DeleteKeyEx=lambda *args: None,
    )
    monkeypatch.setattr(context_menu, "winreg", fake_winreg)

    context_menu.add_context_menu(
        r"C:\Users\u\PasteAsSymlinkWin\PasteAsSymlinkWinUser.exe", user_scope=True
    )

    assert created
    assert all(root == 2 for root, _path in created)


def test_context_menu_uses_hidden_launcher(monkeypatch):
    written = []
    monkeypatch.setattr(
        context_menu,
        "_write_entry",
        lambda root, key, label, icon, cmd, opts: written.append((cmd, opts)) or True,
    )
    monkeypatch.setattr(context_menu, "_remove_keys", lambda keys: None)

    context_menu.add_context_menu(
        r"C:\Program Files\PasteAsSymlinkWin\PasteAsSymlinkWin.exe",
        "/f",
        "/j",
        launcher_path=r"C:\Program Files\PasteAsSymlinkWin\PasteAsSymlinkWin-hidden.vbs",
    )

    assert written
    for cmd, opts in written:
        assert cmd == (
            'wscript.exe "C:\\Program Files\\PasteAsSymlinkWin\\PasteAsSymlinkWin-hidden.vbs" '
            '"C:\\Program Files\\PasteAsSymlinkWin\\PasteAsSymlinkWin.exe"'
        )
        assert opts == "/f /j /gui "


def test_machine_remove_cleans_both_hives(monkeypatch):
    deleted = []
    fake_winreg = SimpleNamespace(
        HKEY_CLASSES_ROOT=1,
        HKEY_CURRENT_USER=2,
        DeleteKeyEx=lambda root, path: deleted.append((root, path)),
    )
    monkeypatch.setattr(context_menu, "winreg", fake_winreg)

    context_menu.remove_context_menu(all_users=True)

    assert (1, rf"Directory\shell\{APP_BASENAME}") in deleted
    assert (2, rf"Software\Classes\Directory\shell\{APP_BASENAME}") in deleted
    assert (1, r"Directory\shell\SysLink") in deleted
    assert (2, r"Software\Classes\Directory\shell\SysLink") in deleted


def test_user_remove_sweeps_hkcu_only_and_keeps_machine_menu(monkeypatch):
    deleted = []
    fake_winreg = SimpleNamespace(
        HKEY_CLASSES_ROOT=1,
        HKEY_CURRENT_USER=2,
        DeleteKeyEx=lambda root, path: deleted.append((root, path)),
    )
    monkeypatch.setattr(context_menu, "winreg", fake_winreg)

    context_menu.remove_context_menu(all_users=False)

    # The dedicated user key and the old shared plain-name leftovers go;
    # nothing is ever deleted from HKCR (the machine menu survives).
    assert (2, rf"Software\Classes\Directory\shell\{APP_BASENAME}User") in deleted
    assert (2, rf"Software\Classes\Directory\shell\{APP_BASENAME}") in deleted
    assert (2, r"Software\Classes\Directory\shell\SysLink") in deleted
    assert all(root == 2 for root, _path in deleted)
