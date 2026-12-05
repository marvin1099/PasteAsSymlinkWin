"""Tests for scope-separated Apps & Features registry entries."""

from types import SimpleNamespace

from src import uninstall_registry

HKLM = 1
HKCU = 2

MACHINE_KEY = uninstall_registry._UNINSTALL_KEY
USER_KEY = uninstall_registry._USER_UNINSTALL_KEY
LEGACY_KEY = uninstall_registry._LEGACY_UNINSTALL_KEY


def _fake_winreg():
    """In-memory registry: {hive: {subkey: {name: value}}}."""
    store = {HKLM: {}, HKCU: {}}
    closed = []

    def create_key(root, subkey, *_args):
        store.setdefault(root, {}).setdefault(subkey, {})
        return (root, subkey)

    def set_value(key, name, _reserved, _typ, value):
        root, subkey = key
        store[root][subkey][name] = value

    def delete_key(root, subkey):
        store[root].pop(subkey, None)

    def open_key(root, subkey, *_args):
        values = store.get(root, {}).get(subkey)
        if values is None:
            raise OSError("missing")
        return ("open", root, subkey)

    def query_value(key, name):
        _tag, root, subkey = key
        if name not in store[root][subkey]:
            raise OSError("missing")
        return store[root][subkey][name], 1

    fake = SimpleNamespace(
        HKEY_LOCAL_MACHINE=HKLM,
        HKEY_CURRENT_USER=HKCU,
        KEY_ALL_ACCESS=3,
        KEY_READ=4,
        REG_SZ=5,
        REG_DWORD=6,
        CreateKeyEx=create_key,
        SetValueEx=set_value,
        DeleteKeyEx=delete_key,
        OpenKey=open_key,
        QueryValueEx=query_value,
        CloseKey=lambda *args: closed.append(args),
    )
    return fake, store


def test_user_install_uses_dedicated_key_and_display_name():
    fake, store = _fake_winreg()
    uninstall_registry.winreg = fake

    assert uninstall_registry.add_uninstall_entry(
        r"C:\Users\u\PasteAsSymlinkWin", r"C:\Users\u\PasteAsSymlinkWin\PasteAsSymlinkWin.exe"
    )

    values = store[HKCU][USER_KEY]
    assert values["DisplayName"] == "PasteAsSymlinkWin (user)"
    assert values["DisplayVersion"] == "1.2"
    assert values["InstallLocation"] == r"C:\Users\u\PasteAsSymlinkWin"
    assert values["UninstallString"].endswith("/uninstall")
    assert values["QuietUninstallString"].endswith("/uninstall /nogui")
    assert MACHINE_KEY not in store[HKCU]


def test_machine_install_uses_plain_key():
    fake, store = _fake_winreg()
    uninstall_registry.winreg = fake

    assert uninstall_registry.add_uninstall_entry(
        r"C:\Program Files\PasteAsSymlinkWin",
        r"C:\Program Files\PasteAsSymlinkWin\PasteAsSymlinkWin.exe",
        all_users=True,
    )

    values = store[HKLM][MACHINE_KEY]
    assert values["DisplayName"] == "PasteAsSymlinkWin"
    assert USER_KEY not in store[HKLM]
    # ModifyPath launches the setup wizard without any uninstall flag.
    assert "/uninstall" not in values["ModifyPath"]


def test_user_removal_keeps_machine_entry():
    fake, store = _fake_winreg()
    uninstall_registry.winreg = fake
    uninstall_registry.add_uninstall_entry(
        r"C:\Program Files\PasteAsSymlinkWin", r"x.exe", all_users=True
    )
    uninstall_registry.add_uninstall_entry(r"C:\Users\u\PasteAsSymlinkWin", r"x.exe")

    uninstall_registry.remove_uninstall_entry(all_users=False)

    assert USER_KEY not in store[HKCU]
    assert MACHINE_KEY in store[HKLM]
    assert LEGACY_KEY not in store[HKCU]


def test_machine_removal_keeps_user_entries():
    fake, store = _fake_winreg()
    uninstall_registry.winreg = fake
    uninstall_registry.add_uninstall_entry(
        r"C:\Program Files\PasteAsSymlinkWin", r"x.exe", all_users=True
    )
    uninstall_registry.add_uninstall_entry(r"C:\Users\u\PasteAsSymlinkWin", r"x.exe")

    uninstall_registry.remove_uninstall_entry(all_users=True)

    assert MACHINE_KEY not in store[HKLM]
    assert USER_KEY in store[HKCU]


def test_get_installed_location_prefers_machine_install():
    fake, store = _fake_winreg()
    uninstall_registry.winreg = fake
    store[HKCU][USER_KEY] = {"InstallLocation": r"C:\Users\u\PasteAsSymlinkWin"}
    store[HKLM][MACHINE_KEY] = {"InstallLocation": r"C:\Program Files\PasteAsSymlinkWin"}

    assert uninstall_registry.get_installed_location() == r"C:\Program Files\PasteAsSymlinkWin"

    del store[HKLM][MACHINE_KEY]
    assert uninstall_registry.get_installed_location() == r"C:\Users\u\PasteAsSymlinkWin"
