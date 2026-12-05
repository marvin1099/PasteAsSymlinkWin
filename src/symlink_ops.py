"""Symlink creation with conflict resolution (GUI dialog or terminal menu)."""

import contextlib
import ctypes
import os
import secrets
import struct
import sys
import time
from ctypes import wintypes

PROBE_PREFIX = ".PasteAsSymlinkWin_probe_"
PROBE_SUFFIX = ".tmp"
# Age fallback for probes whose name carries no parseable PID (old-format
# leftovers). PID-bearing probes are swept by liveness instead.
STALE_PROBE_SECONDS = 3600.0

# ── Win32 API bindings ──────────────────────────────────────────────────────
# Direct API calls are ~26x faster than spawning cmd /c mklink per link
# (benchmarked: 1.1s vs 28s for 300 hardlinks).

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_kernel32.CreateSymbolicLinkW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
]
_kernel32.CreateSymbolicLinkW.restype = wintypes.BOOLEAN

_kernel32.CreateHardLinkW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    ctypes.c_void_p,
]
_kernel32.CreateHardLinkW.restype = wintypes.BOOLEAN

_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE

_kernel32.DeviceIoControl.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_kernel32.DeviceIoControl.restype = wintypes.BOOL

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

SYMBOLIC_LINK_FLAG_DIRECTORY = 0x1
SYMBOLIC_LINK_FLAG_ALLOW_UNPRIVILEGED_CREATE = 0x2

_kernel32.GetCurrentProcessId.restype = wintypes.DWORD
_kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
_kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD

_kernel32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
_kernel32.SetFileAttributesW.restype = wintypes.BOOL

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL

FILE_ATTRIBUTE_HIDDEN = 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259

GENERIC_WRITE = 0x40000000
DELETE_ACCESS = 0x00010000
FILE_DELETE_CHILD = 0x00000040
FILE_SHARE_ALL = 0x00000007
OPEN_EXISTING = 3
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FSCTL_SET_REPARSE_POINT = 0x000900A4
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_ACCESS_DENIED = 5
ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_SHARING_VIOLATION = 32
ERROR_INVALID_PARAMETER = 87

_MAX_PATH = 260


def _symlink(source: str, dest: str, is_dir: bool) -> bool:
    """Create a symbolic link via CreateSymbolicLinkW.

    Tries with ALLOW_UNPRIVILEGED_CREATE first (works in Developer Mode),
    then without it (works when elevated with SeCreateSymbolicLinkPrivilege).
    """
    flags = SYMBOLIC_LINK_FLAG_DIRECTORY if is_dir else 0
    result = _kernel32.CreateSymbolicLinkW(
        dest, source, flags | SYMBOLIC_LINK_FLAG_ALLOW_UNPRIVILEGED_CREATE
    )
    if not result:
        result = _kernel32.CreateSymbolicLinkW(dest, source, flags)
    return bool(result)


def _hardlink(source: str, dest: str) -> bool:
    """Create a hard link via CreateHardLinkW."""
    return bool(_kernel32.CreateHardLinkW(dest, source, None))


def _junction(source: str, dest: str) -> bool:
    """Create a directory junction at ``dest`` pointing to ``source``.

    Junctions use a reparse point with an NT namespace substitute name
    (\\??\\C:\\path) and a Win32 print name (C:\\path). Unlike symlinks,
    junctions require no special privilege.
    """
    target = os.path.abspath(source)

    substitute = f"\\??\\{target}".encode("utf-16-le")
    print_name = target.encode("utf-16-le")
    sub_len = len(substitute)
    prt_len = len(print_name)

    # MountPointReparseBuffer: SubstituteNameOffset, SubstituteNameLength,
    # PrintNameOffset, PrintNameLength, then PathBuffer (null-terminated UTF-16).
    mount_header = struct.pack("<HHHH", 0, sub_len, sub_len + 2, prt_len)
    path_buffer = substitute + b"\x00\x00" + print_name + b"\x00\x00"
    mount_data = mount_header + path_buffer

    reparse_buffer = (
        struct.pack("<LHH", IO_REPARSE_TAG_MOUNT_POINT, len(mount_data), 0) + mount_data
    )

    os.makedirs(dest, exist_ok=True)
    handle = _kernel32.CreateFileW(
        dest,
        GENERIC_WRITE,
        0,
        None,
        OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle is None or handle == INVALID_HANDLE_VALUE:
        return False
    try:
        buf = ctypes.create_string_buffer(reparse_buffer)
        returned = wintypes.DWORD(0)
        return bool(
            _kernel32.DeviceIoControl(
                handle,
                FSCTL_SET_REPARSE_POINT,
                buf,
                len(reparse_buffer),
                None,
                0,
                ctypes.byref(returned),
                None,
            )
        )
    finally:
        _kernel32.CloseHandle(handle)


def create_link(source: str, dest: str, flags: str) -> bool:
    """Create a symlink, hardlink, or junction using direct Win32 API calls.

    Args:
        source: The original file/folder path.
        dest: The destination path (where the link goes).
        flags: mklink-style flags: "" for file symlink, "/h" hardlink,
               "/d" directory symlink, "/j" directory junction.

    Returns:
        True on success, False on failure.
    """
    flag_set = flags.split()
    if "/j" in flag_set:
        return _junction(source, dest)
    if "/h" in flag_set:
        return _hardlink(source, dest)
    if "/d" in flag_set:
        return _symlink(source, dest, is_dir=True)
    return _symlink(source, dest, is_dir=False)


# Backwards-compatible alias (older call sites may import create_symlink).
create_symlink = create_link


def _sweep_stale_probes(dest_dir: str) -> int:
    """Delete probe files left behind by dead processes.

    Every probe carries its creator's PID, so a sweep removes a probe as
    soon as that process is gone - crash leftovers disappear on the next
    paste into the directory, while a concurrent run's live probe (for
    example one held while its conflict dialog waits) is never touched.
    Probes without a parseable PID (old-format leftovers) fall back to the
    ``STALE_PROBE_SECONDS`` age rule.

    Returns the number of probes removed.
    """
    return remove_probe_files(dest_dir, older_than=STALE_PROBE_SECONDS)


def _hide_file(path: str) -> None:
    """Mark a probe file hidden; a failure never fails the probe itself."""
    with contextlib.suppress(OSError):
        _kernel32.SetFileAttributesW(path, FILE_ATTRIBUTE_HIDDEN)


def _probe_pid(probe_name: str) -> int | None:
    """Extract the creator PID from a probe file name, if present."""
    inner = probe_name[len(PROBE_PREFIX) : -len(PROBE_SUFFIX)]
    pid_part, sep, _rest = inner.partition("_")
    if sep and pid_part.isdigit():
        pid = int(pid_part)
        if 0 < pid <= 0xFFFFFFFF:
            return pid
    return None


def _process_alive(pid: int) -> bool:
    """Check whether a process ID belongs to a running process.

    A denied open still means the process exists (it just cannot be
    queried from this token), so that counts as alive. An unreadable
    exit code is treated as alive as well: never delete a live proof.
    """
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        try:
            error = ctypes.get_last_error()
            # Access denied means the process exists but is protected. Any
            # other failure is uncertain too, so fail closed and keep the
            # probe rather than risking deletion of a live proof.
            return error != ERROR_INVALID_PARAMETER
        except AttributeError:
            return True
    try:
        code = wintypes.DWORD(0)
        if _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return True
    finally:
        _kernel32.CloseHandle(handle)


def create_write_probe(dest_dir: str) -> str | None:
    """Create a write-proof probe file inside ``dest_dir``.

    The probe is created by the *unprivileged* caller and left in place so
    the elevated process can verify it before acting. Because the file can
    only exist when the caller could genuinely write to the destination, a
    silent (task-scheduler) elevation is only safe when the probe verifies.

    Stale probes from dead processes are swept first (see
    ``_sweep_stale_probes``).

    Args:
        dest_dir: Directory to probe.

    Returns:
        Full path of the created probe, or None when the directory is
        missing or not writable.
    """
    if not dest_dir or not os.path.isdir(dest_dir):
        return None
    _sweep_stale_probes(dest_dir)
    pid = os.getpid()
    token = secrets.token_hex(8)
    probe = os.path.join(dest_dir, f"{PROBE_PREFIX}{pid}_{token}{PROBE_SUFFIX}")
    try:
        with open(probe, "w", encoding="utf-8") as f:
            # The content must equal the name-embedded string so that
            # verify_write_probe can bind file and name.
            f.write(f"{pid}_{token}")
        _hide_file(probe)
        return probe
    except OSError:
        return None


def _try_open_access(path: str, desired_access: int, flags: int) -> tuple[bool, int | None]:
    """Open a path for an access check without changing it."""
    try:
        handle = _kernel32.CreateFileW(
            path,
            desired_access,
            FILE_SHARE_ALL,
            None,
            OPEN_EXISTING,
            flags,
            None,
        )
    except Exception:
        return False, None

    if handle == INVALID_HANDLE_VALUE:
        try:
            return False, ctypes.get_last_error()
        except AttributeError:
            return False, None

    _kernel32.CloseHandle(handle)
    return True, 0


def check_delete_access(path: str) -> bool | None:
    """Check whether the current token can delete an existing path.

    Windows permits deletion either through DELETE access on the object or
    FILE_DELETE_CHILD access on its parent. The target is opened as a
    reparse point so checking a symlink/junction never checks its target.

    Returns True when either access route is available, False when both are
    explicitly denied, and None when the check failed for another reason
    (for example, a sharing violation). A non-permission failure should not
    be mistaken for an ACL denial that UAC can fix.
    """
    if not path or not os.path.lexists(path):
        return True

    target_flags = FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
    target_allowed, target_error = _try_open_access(path, DELETE_ACCESS, target_flags)
    if target_allowed:
        return True

    parent = os.path.dirname(os.path.abspath(path))
    parent_allowed, parent_error = _try_open_access(
        parent, FILE_DELETE_CHILD, FILE_FLAG_BACKUP_SEMANTICS
    )
    if parent_allowed:
        return True

    # A missing destination means there is no existing object to delete.
    if target_error in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND):
        return True

    if target_error == ERROR_ACCESS_DENIED and parent_error == ERROR_ACCESS_DENIED:
        return False

    # In particular, UAC cannot repair a sharing violation.
    if ERROR_SHARING_VIOLATION in (target_error, parent_error):
        return None
    return None


def verify_write_probe(dest_dir: str, probe_path: str) -> bool:
    """Verify a write-probe file and remove it.

    Returns True only when the file sits directly inside ``dest_dir``, its
    name has the expected prefix/suffix, and its content matches the token
    encoded in the name (i.e. it was produced by create_write_probe). The
    dest_dir check prevents an attacker from pointing at a probe they can
    write while the operation targets a protected folder.

    Args:
        dest_dir: The destination directory that must contain the probe.
        probe_path: Full path of the probe to verify.
    """
    if not probe_in_dest(dest_dir, probe_path):
        return False
    name = os.path.basename(probe_path)
    token = name[len(PROBE_PREFIX) : -len(PROBE_SUFFIX)]
    try:
        with open(probe_path, encoding="utf-8") as f:
            if f.read().strip() != token:
                return False
        os.remove(probe_path)
        return True
    except OSError:
        return False


def probe_in_dest(dest_dir: str, probe_path: str) -> bool:
    """Check whether ``probe_path`` is a well-formed probe inside ``dest_dir``.

    Cleanup must be as picky as verification: a forged ``/probe:`` argument
    must never make the elevated process delete an arbitrary file, only a
    probe-shaped file directly inside the destination it operates on.
    """
    if not dest_dir or not probe_path:
        return False
    probe_parent = os.path.normcase(os.path.normpath(os.path.abspath(os.path.dirname(probe_path))))
    expected_parent = os.path.normcase(os.path.normpath(os.path.abspath(dest_dir)))
    if probe_parent != expected_parent:
        return False
    name = os.path.basename(probe_path)
    return name.startswith(PROBE_PREFIX) and name.endswith(PROBE_SUFFIX)


def remove_probe(probe_path: str, *, expected_pid: int | None = None) -> bool:
    """Remove one probe file by its exact path (own-probe cleanup).

    Callers must use this for the probe their own invocation created.
    Mass cleanup (``remove_probe_files``) would also delete a concurrent
    invocation's live probe - for example one held while its conflict
    dialog waits for an answer - which breaks that run's elevation proof.

    Args:
        probe_path: Full path of the probe to remove.
        expected_pid: When supplied, remove only a probe whose filename
            records this creator PID. Used by elevation cleanup so an
            untrusted ``/probe:`` argument cannot select another file.

    Returns:
        True when the file existed and was removed.
    """
    if not probe_path or not os.path.isfile(probe_path):
        return False
    if expected_pid is not None and _probe_pid(os.path.basename(probe_path)) != expected_pid:
        return False
    try:
        os.remove(probe_path)
        return True
    except OSError:
        return False


def remove_probe_files(dest_dir: str, older_than: float | None = None) -> int:
    """Remove probe files in ``dest_dir``.

    Probes whose creator's process is still alive are never removed,
    regardless of age: a concurrent invocation's live proof must survive
    cleanup (``older_than=None`` included - that mode is for tests).

    Args:
        dest_dir: Directory to scan.
        older_than: Age rule for probes without a parseable creator PID:
            only probes at least this many seconds old are removed; None
            removes every unparseable probe.

    Returns:
        Number of probe files removed.
    """
    if not dest_dir or not os.path.isdir(dest_dir):
        return 0
    removed = 0
    try:
        now = time.time()
        for name in os.listdir(dest_dir):
            if not (name.startswith(PROBE_PREFIX) and name.endswith(PROBE_SUFFIX)):
                continue
            path = os.path.join(dest_dir, name)
            try:
                pid = _probe_pid(name)
                if pid is not None:
                    if _process_alive(pid):
                        continue
                elif older_than is not None and now - os.path.getmtime(path) <= older_than:
                    continue
                os.remove(path)
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return removed


def _next_available_name(dest_path: str, name: str, is_dir: bool) -> str:
    """Generate next available name with (N) suffix."""
    base, ext = os.path.splitext(name)
    candidate = os.path.join(dest_path, name)
    counter = 1
    while os.path.exists(candidate):
        if is_dir:
            candidate = os.path.join(dest_path, f"{base} ({counter})")
        else:
            candidate = os.path.join(dest_path, f"{base} ({counter}){ext}")
        counter += 1
    return candidate


class ConflictDialog:
    """Tkinter dialog for file/folder conflict resolution."""

    OVERWRITE = "overwrite"
    RENAME = "rename"
    SKIP = "skip"

    def __init__(self, items: list[tuple[str, str, bool]]):
        """
        Args:
            items: List of (source, dest, is_dir) tuples for conflicting items.
        """
        import tkinter as tk  # lazy: only loaded when conflicts actually occur

        self._tk = tk
        # Never mutate the caller's list: _choose() pops answered items, and
        # callers (the delegating parent) iterate the list afterwards to
        # forward the choices to the elevated child.
        self.items = list(items)
        self.results: dict[str, str] = {}
        self.apply_to_all = False

        self.root = tk.Tk()
        self.root.title("Symlink Conflict")
        self.root.geometry("600x450")
        self.root.resizable(True, True)
        # Match the error-dialog behavior: the dialog must be noticeable
        # even when its process was launched with a hidden console.
        self.root.attributes("-topmost", True)
        self._build_ui()
        self.root.mainloop()

    def _build_ui(self):
        tk = self._tk
        title = tk.Label(
            self.root,
            text=f"{len(self.items)} item(s) already exist at destination:",
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        )
        title.pack(fill="x", padx=12, pady=(12, 4))

        list_frame = tk.Frame(self.root)
        list_frame.pack(fill="both", expand=True, padx=12, pady=4)

        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side="right", fill="y")

        self.listbox = tk.Listbox(
            list_frame,
            yscrollcommand=scrollbar.set,
            font=("Consolas", 9),
            selectmode="single",
        )
        self.listbox.pack(fill="both", expand=True)
        scrollbar.config(command=self.listbox.yview)

        for src, _dst, is_dir in self.items:
            kind = "folder" if is_dir else "file"
            self.listbox.insert("end", f"[{kind}] {os.path.basename(src)}")

        if self.items:
            self.listbox.select_set(0)
            self.listbox.see(0)

        action_frame = tk.Frame(self.root)
        action_frame.pack(fill="x", padx=12, pady=8)

        self.apply_all_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            action_frame,
            text="Apply to all remaining conflicts",
            variable=self.apply_all_var,
            command=self._on_apply_all_changed,
        ).pack(side="left")

        btn_frame = tk.Frame(self.root)
        btn_frame.pack(fill="x", padx=12, pady=(0, 12))

        for label, action in (
            ("Overwrite", self.OVERWRITE),
            ("Rename (-N)", self.RENAME),
            ("Skip", self.SKIP),
        ):
            tk.Button(
                btn_frame,
                text=label,
                width=14,
                command=lambda a=action: self._choose(a),
            ).pack(side="left", padx=(0, 4) if label == "Overwrite" else 4)

        self.status_label = tk.Label(
            btn_frame,
            text=f"1 / {len(self.items)} resolved",
            fg="gray",
        )
        self.status_label.pack(side="right")

    def _on_apply_all_changed(self):
        self.apply_to_all = self.apply_all_var.get()

    def _choose(self, action: str):
        if self.apply_to_all:
            for _, dst, _ in self.items:
                self.results[dst] = action
            self.root.destroy()
            return

        selected = self.listbox.curselection()
        if selected:
            idx = selected[0]
            if idx < len(self.items):
                _, dst, _ = self.items[idx]
                self.results[dst] = action
                self.listbox.delete(idx)
                self.items.pop(idx)
                resolved = len(self.results)
                total = resolved + len(self.items)
                self.status_label.config(text=f"{resolved} / {total} resolved")

                if self.items:
                    next_idx = min(idx, len(self.items) - 1)
                    self.listbox.select_set(next_idx)
                    self.listbox.see(next_idx)

        if not self.items:
            self.root.destroy()


def _conflict_dialog_answerable() -> bool:
    """Whether a modal dialog could actually be seen and answered here.

    The conflict dialog blocks until someone clicks a resolution. In
    sessions with no interactive desktop (SSH, services, other non-console
    sessions) nobody could ever answer it, so callers must not show it -
    it would hang the run forever. Compares this process's logon session
    with the active console session; when that cannot be determined, keep
    the old interactive behavior.
    """
    try:
        session = wintypes.DWORD(0)
        if not _kernel32.ProcessIdToSessionId(
            _kernel32.GetCurrentProcessId(), ctypes.byref(session)
        ):
            return True
        return session.value == _kernel32.WTSGetActiveConsoleSessionId()
    except Exception:
        return True


def _interactive_terminal() -> bool:
    """Whether both stdin and stdout are a real interactive terminal.

    Only then can a terminal conflict menu actually be answered. Scripts,
    redirected output, the hidden task child and Explorer-launched silent
    runs all fail this check and must never block on a prompt.
    """
    try:
        return (
            sys.stdin is not None
            and sys.stdout is not None
            and sys.stdin.isatty()
            and sys.stdout.isatty()
        )
    except Exception:
        return False


_TERMINAL_ACTIONS = {
    "o": ConflictDialog.OVERWRITE,
    "r": ConflictDialog.RENAME,
    "s": ConflictDialog.SKIP,
}


def _terminal_menu(items: list[tuple[str, str, bool]]) -> dict[str, str]:
    """Ask the user to resolve conflicts in the terminal.

    Only called with a real interactive console on both ends (see
    ``_interactive_terminal``). Per item the user picks overwrite, rename
    or skip; ``a`` applies skip to all remaining items, ``n`` applies the
    (-N) rename to them. EOF or Ctrl+C resolves everything remaining as
    skip so the run can never block.
    """
    resolutions: dict[str, str] = {}
    skip_rest = False
    rename_rest = False
    for _src, dst, is_dir in items:
        if skip_rest:
            resolutions[dst] = ConflictDialog.SKIP
            continue
        if rename_rest:
            resolutions[dst] = ConflictDialog.RENAME
            continue
        kind = "folder" if is_dir else "file"
        while True:
            try:
                answer = (
                    input(
                        f"[{kind}] {os.path.basename(dst)} already exists at the"
                        " destination - [o]verwrite, [r]ename, [s]kip,"
                        " [a] skip all, [n] rename all? "
                    )
                    .strip()
                    .lower()
                    .lstrip("/")
                )
            except (EOFError, KeyboardInterrupt):
                print()
                skip_rest = True
                resolutions[dst] = ConflictDialog.SKIP
                break
            if answer == "a":
                skip_rest = True
                resolutions[dst] = ConflictDialog.SKIP
                break
            if answer == "n":
                rename_rest = True
                resolutions[dst] = ConflictDialog.RENAME
                break
            action = _TERMINAL_ACTIONS.get(answer)
            if action is not None:
                resolutions[dst] = action
                break
    return resolutions


def resolve_conflicts(
    items: list[tuple[str, str, bool]], allow_dialog: bool = False
) -> dict[str, str]:
    """Resolve conflicting destination names.

    Args:
        items: List of (source, dest, is_dir) for items that conflict.
        allow_dialog: Whether the GUI conflict dialog may be shown.
            Callers pass it only when the user explicitly asked for the
            GUI (context menu, CLI /g). Without it an interactive terminal
            gets the terminal menu; anything non-interactive (scripts,
            redirected output, hidden task children) resolves as skips so
            a run can never block on a question.

    Returns:
        Dict mapping destination path to action ("overwrite", "rename", "skip").
    """
    if not items:
        return {}
    if allow_dialog:
        if not _conflict_dialog_answerable():
            # The GUI dialog was requested, but this session has no
            # interactive desktop (SSH, services, other non-console
            # sessions) and the modal would block forever with nobody
            # able to answer it. Skip the conflicts instead; the caller
            # reports them through its "Skipped N item(s)" output.
            return {dst: ConflictDialog.SKIP for _, dst, _ in items}
        return ConflictDialog(items).results
    if _interactive_terminal():
        return _terminal_menu(items)
    return {dst: ConflictDialog.SKIP for _, dst, _ in items}


def find_conflicts(
    file_paths: list[str], folder_paths: list[str], dest_dir: str
) -> list[tuple[str, str, bool]]:
    """List (source, dest, is_dir) items whose destination name already exists.

    Shared by the delegating parent (which resolves them in its own
    interactive session) and the elevated child (which applies the
    resolutions), so both sides compute the identical conflict set.
    """
    conflicts = []
    for src in file_paths:
        dest = os.path.join(dest_dir, os.path.basename(src))
        if os.path.exists(dest):
            conflicts.append((src, dest, False))
    for src in folder_paths:
        dest = os.path.join(dest_dir, os.path.basename(src))
        if os.path.exists(dest):
            conflicts.append((src, dest, True))
    return conflicts


def process_links(
    file_paths: list[str],
    folder_paths: list[str],
    dest_dir: str,
    file_flags: str,
    folder_flags: str,
    allow_dialog: bool = False,
    conflict_action: str | None = None,
    resolutions: dict[str, str] | None = None,
) -> tuple[int, int]:
    """Create links for all files and folders.

    On conflicting destination names the resolution depends on the caller:
    ``conflict_action`` preselects it for automation ("overwrite", "rename"
    or "skip" - the run never asks and never opens a dialog),
    ``resolutions`` supplies per-destination actions resolved by the
    delegating parent's dialog, and otherwise ``resolve_conflicts``
    decides between the GUI dialog, the interactive terminal menu and
    silent skips.

    Returns:
        Tuple of (success_count, skip_count).
    """
    conflicts = find_conflicts(file_paths, folder_paths, dest_dir)

    if conflict_action is not None:
        resolutions = {dest: conflict_action for _src, dest, _is_dir in conflicts}
    else:
        base = dict(resolutions) if resolutions else {}
        unresolved = [(s, d, i) for s, d, i in conflicts if d not in base]
        if unresolved:
            base.update(resolve_conflicts(unresolved, allow_dialog))
        resolutions = base

    success = 0
    skipped = 0

    for src in file_paths:
        name = os.path.basename(src)
        dest = os.path.join(dest_dir, name)

        if dest in resolutions:
            action = resolutions[dest]
            if action == "skip":
                skipped += 1
                continue
            elif action == "rename":
                dest = _next_available_name(dest_dir, name, False)
            elif action == "overwrite":
                try:
                    if os.path.islink(dest):
                        os.unlink(dest)
                    elif os.path.isfile(dest):
                        os.remove(dest)
                except OSError:
                    skipped += 1
                    continue

        if create_link(src, dest, file_flags):
            success += 1
        else:
            skipped += 1

    for src in folder_paths:
        name = os.path.basename(src)
        dest = os.path.join(dest_dir, name)

        if dest in resolutions:
            action = resolutions[dest]
            if action == "skip":
                skipped += 1
                continue
            elif action == "rename":
                dest = _next_available_name(dest_dir, name, True)
            elif action == "overwrite":
                try:
                    if os.path.islink(dest):
                        os.unlink(dest)
                    elif os.path.isdir(dest):
                        os.rmdir(dest)
                except OSError:
                    skipped += 1
                    continue

        if create_link(src, dest, folder_flags):
            success += 1
        else:
            skipped += 1

    return success, skipped
