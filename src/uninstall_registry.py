"""Windows 'Apps & Features' uninstall registry entry management."""

import os
import winreg

from src.config import APP_BASENAME, LEGACY_BASENAME

_UNINSTALL_ROOT = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
_UNINSTALL_KEY = rf"{_UNINSTALL_ROOT}\{APP_BASENAME}"
_LEGACY_UNINSTALL_KEY = rf"{_UNINSTALL_ROOT}\{LEGACY_BASENAME}"


def add_uninstall_entry(
    install_dir: str, exe_path: str, all_users: bool = False, command: str | None = None
) -> bool:
    """Create an uninstall entry in Windows Settings > Apps.

    ``command`` overrides the launch prefix (e.g. ``"python" "script.py"``)
    used for the uninstall strings; defaults to the exe path alone.
    """
    hive = winreg.HKEY_LOCAL_MACHINE if all_users else winreg.HKEY_CURRENT_USER
    subkey = _UNINSTALL_KEY
    icon_path = os.path.join(install_dir, f"{APP_BASENAME}.ico")
    icon = icon_path if os.path.isfile(icon_path) else exe_path
    prefix = command or f'"{exe_path}"'
    try:
        key = winreg.CreateKeyEx(hive, subkey, 0, winreg.KEY_ALL_ACCESS)
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "PasteAsSymlinkWin")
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
    """Remove current and legacy uninstall entries from the registry."""
    hive = winreg.HKEY_LOCAL_MACHINE if all_users else winreg.HKEY_CURRENT_USER
    removed = False
    for subkey in (_UNINSTALL_KEY, _LEGACY_UNINSTALL_KEY):
        try:
            winreg.DeleteKeyEx(hive, subkey)
            removed = True
        except OSError:
            pass
    return removed


def get_installed_location() -> str | None:
    """Read InstallLocation from the uninstall registry entry.

    Checks both HKLM and HKCU. Returns the path if found, None otherwise.
    """
    for subkey in (_UNINSTALL_KEY, _LEGACY_UNINSTALL_KEY):
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
                value, _ = winreg.QueryValueEx(key, "InstallLocation")
                winreg.CloseKey(key)
                if value:
                    return str(value)
            except OSError:
                pass
    return None
