"""Windows 'Apps & Features' uninstall registry entry management."""

import os
import winreg

from src.config import APP_BASENAME, LEGACY_BASENAME

_UNINSTALL_ROOT = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
# Machine-scope installs register under the plain product name; user-scope
# installs get their own name so both scopes can coexist visibly (e.g. a
# per-user install kept alongside a later all-users install) without two
# identically named entries colliding across the hives.
_UNINSTALL_KEY = rf"{_UNINSTALL_ROOT}\{APP_BASENAME}"
_USER_UNINSTALL_KEY = rf"{_UNINSTALL_ROOT}\{APP_BASENAME}User"
_USER_DISPLAY_NAME = f"{APP_BASENAME} (user)"
_LEGACY_UNINSTALL_KEY = rf"{_UNINSTALL_ROOT}\{LEGACY_BASENAME}"
# Uninstall keys written by earlier versions that used one shared name for
# both scopes. User-scope entries landed in HKCU under the plain name.
_OLD_USER_UNINSTALL_KEY = _UNINSTALL_KEY


def add_uninstall_entry(
    install_dir: str, exe_path: str, all_users: bool = False, command: str | None = None
) -> bool:
    """Create an uninstall entry in Windows Settings > Apps.

    ``command`` overrides the launch prefix (e.g. ``"python" "script.py"``)
    used for the uninstall strings; defaults to the exe path alone.
    """
    hive = winreg.HKEY_LOCAL_MACHINE if all_users else winreg.HKEY_CURRENT_USER
    subkey = _UNINSTALL_KEY if all_users else _USER_UNINSTALL_KEY
    display_name = APP_BASENAME if all_users else _USER_DISPLAY_NAME
    icon_path = os.path.join(install_dir, f"{APP_BASENAME}.ico")
    icon = icon_path if os.path.isfile(icon_path) else exe_path
    prefix = command or f'"{exe_path}"'
    try:
        key = winreg.CreateKeyEx(hive, subkey, 0, winreg.KEY_ALL_ACCESS)
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display_name)
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, icon)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, "1.2")
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, 5000)
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, install_dir)
        # ModifyPath (the Settings "Modify" button) reopens the configuration
        # wizard, which doubles as repair/reconfigure for the installation.
        winreg.SetValueEx(key, "ModifyPath", 0, winreg.REG_SZ, prefix)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 0)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "PasteAsSymlinkWin")
        uninstall_cmd = f"{prefix} /uninstall"
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, uninstall_cmd)
        quiet_cmd = f"{prefix} /uninstall /nogui"
        winreg.SetValueEx(key, "QuietUninstallString", 0, winreg.REG_SZ, quiet_cmd)
        winreg.CloseKey(key)
        return True
    except OSError:
        return False


def remove_uninstall_entry(all_users: bool = False) -> bool:
    """Remove the uninstall entries belonging to the given scope.

    Machine scope removes the machine key (plus its legacy-branded key);
    user scope removes the user key, its legacy key and the old shared
    plain-name key older user installs left in HKCU. Entries of the other
    scope - possibly belonging to other users - are never touched.
    """
    hive = winreg.HKEY_LOCAL_MACHINE if all_users else winreg.HKEY_CURRENT_USER
    if all_users:
        keys = (_UNINSTALL_KEY, _LEGACY_UNINSTALL_KEY)
    else:
        keys = (_USER_UNINSTALL_KEY, _OLD_USER_UNINSTALL_KEY, _LEGACY_UNINSTALL_KEY)
    removed = False
    for subkey in keys:
        try:
            winreg.DeleteKeyEx(hive, subkey)
            removed = True
        except OSError:
            pass
    return removed


def get_installed_location() -> str | None:
    """Read InstallLocation from the uninstall registry entry.

    Checks the machine install first (HKLM, plain and legacy names), then
    the current user's install (HKCU, user and legacy names). Returns the
    path if found, None otherwise.
    """
    for subkey, hive in (
        (_UNINSTALL_KEY, winreg.HKEY_LOCAL_MACHINE),
        (_LEGACY_UNINSTALL_KEY, winreg.HKEY_LOCAL_MACHINE),
        (_USER_UNINSTALL_KEY, winreg.HKEY_CURRENT_USER),
        (_OLD_USER_UNINSTALL_KEY, winreg.HKEY_CURRENT_USER),
        (_LEGACY_UNINSTALL_KEY, winreg.HKEY_CURRENT_USER),
    ):
        try:
            key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
            value, _ = winreg.QueryValueEx(key, "InstallLocation")
            winreg.CloseKey(key)
            if value:
                return str(value)
        except OSError:
            pass
    return None
