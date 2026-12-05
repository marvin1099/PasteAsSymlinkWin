"""Windows context menu registration (classic context menu)."""

import contextlib
import os
import sys
import winreg

from src.config import APP_BASENAME, LEGACY_BASENAME

BASENAME = APP_BASENAME

# Machine installs register under the plain product key with the plain
# label; user installs get their own key and label so both scopes can
# coexist side by side ("Create Symlinks Here" + "Create User Symlinks
# Here") without ambiguity about which install a menu entry launches.
_MACHINE_MENU_KEYS = (
    rf"Directory\shell\{APP_BASENAME}",
    rf"Directory\Background\shell\{APP_BASENAME}",
)
_USER_MENU_KEYS = (
    rf"Directory\shell\{APP_BASENAME}User",
    rf"Directory\Background\shell\{APP_BASENAME}User",
)
_MACHINE_LABEL = "Create Symlinks Here"
_USER_LABEL = "Create User Symlinks Here"
# Backwards-compatible alias for the machine-scope key set.
_MENU_KEYS = _MACHINE_MENU_KEYS
_LEGACY_MENU_KEYS = (
    r"Directory\shell\SysLink",
    r"Directory\Background\shell\SysLink",
    rf"Directory\shell\{LEGACY_BASENAME}",
    rf"Directory\Background\shell\{LEGACY_BASENAME}",
)


def _exe_command(exe_path: str) -> str:
    """Build the shell command string for the context menu."""
    if getattr(sys, "frozen", False):
        return f'"{exe_path}"'
    if os.path.splitext(exe_path)[1].lower() == ".py":
        return f'"{sys.executable}" "{exe_path}"'
    return f'"{exe_path}"'


def _get_icon_path(exe_path: str) -> str:
    """Get the icon path - exe itself if compiled, else look for .ico."""
    if getattr(sys, "frozen", False):
        return exe_path
    ico = os.path.join(os.path.dirname(exe_path), f"{BASENAME}.ico")
    if os.path.isfile(ico):
        return ico
    return exe_path


def _write_entry(
    root, subkey: str, label: str, ico: str, cmd: str, full_opts: str
) -> bool:
    """Write one context menu entry under ``root``. Returns True on success."""
    try:
        key = winreg.CreateKeyEx(root, subkey, 0, winreg.KEY_ALL_ACCESS)
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, label)
        winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, ico)
        winreg.CloseKey(key)

        cmd_key = winreg.CreateKeyEx(root, f"{subkey}\\command", 0, winreg.KEY_ALL_ACCESS)
        winreg.SetValueEx(cmd_key, None, 0, winreg.REG_SZ, f'{cmd} {full_opts}"%V"')
        winreg.CloseKey(cmd_key)
        return True
    except OSError:
        return False


def add_context_menu(
    exe_path: str,
    file_opts: str = "",
    folder_opts: str = "",
    launcher_path: str | None = None,
    user_scope: bool = False,
) -> None:
    r"""Add context menu entries to the classic context menu.

    Machine scope (default) tries machine-wide first (HKCR, requires
    admin), falling back to the current user's classes view; user scope
    writes the dedicated ``{APP_BASENAME}User`` keys so it coexists with a
    machine install's menu instead of overriding it.

    Note: On Windows 11 the classic menu appears via "Show more options".
    """
    icon = _get_icon_path(exe_path)
    cmd = _exe_command(exe_path)
    if launcher_path:
        # Explorer starts a console-subsystem exe with a visible window before
        # Python can hide it. Start it hidden from birth through WScript.
        cmd = f'wscript.exe "{launcher_path}" {cmd}'
    # /gui: the context menu runs where the user is present, so duplicate
    # names may be resolved with the GUI dialog.
    opts = f"{file_opts} {folder_opts} /gui".split()
    full_opts = " ".join(dict.fromkeys(opts))
    if full_opts:
        full_opts = full_opts + " "

    menu_keys = _USER_MENU_KEYS if user_scope else _MACHINE_MENU_KEYS
    label = _USER_LABEL if user_scope else _MACHINE_LABEL
    entries = [(key, label, icon) for key in menu_keys]

    if user_scope:
        # A user install must never touch the machine menu (a separate
        # install): sweep only HKCU. Old versions wrote user menus under
        # the shared plain key name - clean those leftovers up here.
        _remove_keys_in_roots(_LEGACY_MENU_KEYS, (winreg.HKEY_CURRENT_USER,))
        _remove_keys_in_roots(_MACHINE_MENU_KEYS, (winreg.HKEY_CURRENT_USER,))
    else:
        # Machine (re)install: refresh the plain keys in both hives (the
        # HKCU copies are leftovers from older user-scope installs) and
        # clear the legacy generic entries. User-scope keys of possibly
        # existing per-user installs are left alone.
        _remove_keys(_LEGACY_MENU_KEYS)
        _remove_keys(_MACHINE_MENU_KEYS)

    for subkey, menu_label, menu_icon in entries:
        if user_scope:
            # A user menu belongs in the current user's classes only. Even
            # an admin running a per-user install must not publish it
            # machine-wide: HKCR would show it to every user, pointing at
            # this account's private install.
            roots = (winreg.HKEY_CURRENT_USER,)
        else:
            roots = (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_CURRENT_USER)
        for root in roots:
            full_subkey = (
                subkey if root is winreg.HKEY_CLASSES_ROOT else "Software\\Classes\\" + subkey
            )
            if _write_entry(root, full_subkey, menu_label, menu_icon, cmd, full_opts):
                break


def remove_context_menu(all_users: bool = False) -> None:
    """Remove this scope's menu entries plus the legacy keys.

    Per-user scope only sweeps HKCU: the machine menu in HKCR belongs to a
    separate installation and must survive a per-user uninstall. Machine
    scope clears the plain keys and legacy entries from both hives.
    """
    if all_users:
        _remove_keys(_MACHINE_MENU_KEYS)
        _remove_keys(_LEGACY_MENU_KEYS)
    else:
        _remove_keys_in_roots(_USER_MENU_KEYS, (winreg.HKEY_CURRENT_USER,))
        _remove_keys_in_roots(_MACHINE_MENU_KEYS, (winreg.HKEY_CURRENT_USER,))
        _remove_keys_in_roots(_LEGACY_MENU_KEYS, (winreg.HKEY_CURRENT_USER,))


def _remove_keys(keys: tuple[str, ...]) -> None:
    """Remove shell keys from both the merged and per-user classes hives."""
    _remove_keys_in_roots(
        keys, (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_CURRENT_USER)
    )


def _remove_keys_in_roots(keys: tuple[str, ...], roots: tuple) -> None:
    """Remove shell keys from the given classes hives."""
    for root in roots:
        for subkey in keys:
            full_subkey = (
                subkey if root is winreg.HKEY_CLASSES_ROOT else "Software\\Classes\\" + subkey
            )
            with contextlib.suppress(OSError):
                winreg.DeleteKeyEx(root, f"{full_subkey}\\command")
            with contextlib.suppress(OSError):
                winreg.DeleteKeyEx(root, full_subkey)
