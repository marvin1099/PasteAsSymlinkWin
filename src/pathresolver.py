"""Path resolution with wildcard/glob support."""

# Module-level ctypes setup: avoids re-declaring argtypes on every call.
import ctypes
import glob
import os
import struct
from ctypes import wintypes

_mpr = ctypes.WinDLL("mpr", use_last_error=True)
_mpr.WNetGetConnectionW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_mpr.WNetGetConnectionW.restype = wintypes.DWORD

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetDriveTypeW.restype = wintypes.UINT

_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE

_kernel32.DeviceIoControl.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
_kernel32.DeviceIoControl.restype = wintypes.BOOL

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

DRIVE_REMOTE = 4
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_OPEN_EXISTING = 3
_FILE_SHARE_ALL = 0x7
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FSCTL_GET_REPARSE_POINT = 0x000900A8
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_MAX_REPARSE_DEPTH = 6
_MAXIMUM_REPARSE_DATA_BUFFER_SIZE = 16 * 1024

_NT_PREFIX = "\\??\\"
_EXTENDED_PREFIX = "\\\\?\\"
_EXTENDED_UNC_PREFIX = "\\\\?\\UNC\\"


def _utf16_at(data: bytes, offset: int, length: int) -> str:
    """Decode a UTF-16LE field at ``offset``/``length`` (byte units)."""
    try:
        return data[offset : offset + length].decode("utf-16-le", errors="replace").rstrip("\x00")
    except (IndexError, ValueError):
        return ""


def _read_reparse_target(path: str) -> tuple[bool, str | None]:
    """Read the substitute target of a reparse point without opening it.

    The path is opened with FILE_FLAG_OPEN_REPARSE_POINT, which opens the
    link itself - the target is never accessed, so an offline network
    share behind the link cannot block this check.

    Returns:
        ``(True, target)`` for a recognized symlink/junction,
        ``(True, None)`` for a reparse point whose target could not be read,
        or ``(False, None)`` when the path is not a recognized reparse point.
    """
    try:
        st = os.lstat(path)
    except OSError:
        return False, None
    if not getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
        return False, None
    try:
        handle = _kernel32.CreateFileW(
            path,
            0,
            _FILE_SHARE_ALL,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
    except Exception:
        return True, None
    if handle == _INVALID_HANDLE_VALUE or not handle:
        return True, None
    try:
        buf = ctypes.create_string_buffer(_MAXIMUM_REPARSE_DATA_BUFFER_SIZE)
        returned = wintypes.DWORD(0)
        if not _kernel32.DeviceIoControl(
            handle,
            _FSCTL_GET_REPARSE_POINT,
            None,
            0,
            buf,
            len(buf),
            ctypes.byref(returned),
            None,
        ):
            return True, None
        data = buf.raw[: returned.value]
        try:
            tag = struct.unpack_from("<I", data, 0)[0]
        except struct.error:
            return True, None
        if tag == _IO_REPARSE_TAG_MOUNT_POINT:
            try:
                sub_offset, sub_length = struct.unpack_from("<HH", data, 8)
                target = _utf16_at(data, 16 + sub_offset, sub_length)
            except struct.error:
                return True, None
            return (True, target) if target else (True, None)
        if tag == _IO_REPARSE_TAG_SYMLINK:
            try:
                sub_offset, sub_length = struct.unpack_from("<HH", data, 8)
                target = _utf16_at(data, 20 + sub_offset, sub_length)
            except struct.error:
                return True, None
            return (True, target) if target else (True, None)
        # Other reparse tags (e.g. cloud-file placeholders) aren't
        # filesystem redirects whose targets we can classify here.
        return False, None
    finally:
        _kernel32.CloseHandle(handle)


def _reparse_target_is_network(path: str, target: str, depth: int) -> bool:
    """Classify a reparse target (NT-prefixed or Win32 path form)."""
    normalized = _normalize_extended_path(target)
    if normalized.lower().startswith(_NT_PREFIX):
        normalized = normalized[len(_NT_PREFIX) :]
        if normalized.upper().startswith("UNC\\"):
            return True
    elif normalized.startswith("\\\\"):
        return True
    if not os.path.isabs(normalized):
        normalized = os.path.join(os.path.dirname(os.path.abspath(path)), normalized)
    elif normalized.startswith("\\") and not os.path.splitdrive(normalized)[0]:
        # A rooted path such as ``\local\target`` is on the same local drive
        # as its link; preserve that drive before recursing.
        drive, _tail = os.path.splitdrive(os.path.abspath(path))
        if drive:
            normalized = drive + normalized
    return is_network_path(normalized, depth=depth - 1)


def _normalize_extended_path(path: str) -> str:
    """Translate Win32 extended-length prefixes to ordinary path spelling."""
    normalized = path.replace("/", "\\")
    if normalized.lower().startswith(_EXTENDED_UNC_PREFIX.lower()):
        return "\\\\" + normalized[len(_EXTENDED_UNC_PREFIX) :]
    if normalized.startswith(_EXTENDED_PREFIX):
        return normalized[len(_EXTENDED_PREFIX) :]
    return normalized


def _path_components(path: str):
    """Yield existing-path prefixes from the volume root downwards."""
    absolute = os.path.abspath(path)
    drive, tail = os.path.splitdrive(absolute)
    if not drive:
        return
    current = drive + os.sep
    yield current
    for component in tail.split(os.sep):
        if not component or component == ".":
            continue
        current = os.path.join(current, component)
        yield current


def is_network_path(path: str, depth: int = _MAX_REPARSE_DEPTH) -> bool:
    """Check whether a path sits on a network share (UNC or mapped drive).

    Mapped drives and SMB sessions are per-logon-session, so an S4U token
    (the silent scheduled-task child) cannot authenticate to a network
    share. Callers use this to route network-backed operations to UAC,
    whose consent token keeps the user's share credentials.

    Local-looking paths are also checked through reparse points: a
    junction or symlink whose target is a UNC share (possibly through a
    chain of links) is network-backed as well.

    Args:
        path: Win32 path to classify.
        depth: Remaining recursion budget for reparse-point chains.

    Returns:
        True for UNC paths, paths on mapped (remote) drives, and local
        reparse points resolving to either.
    """
    if not path:
        return False
    normalized = _normalize_extended_path(path)
    # Extended UNC paths are shares; ordinary extended local paths have had
    # only their ``\\?\`` prefix removed above and continue through drive
    # classification. Device namespace paths (``\\.\...``) aren't UNC.
    if normalized.startswith("\\\\.\\"):
        return False
    if normalized.startswith("\\\\"):
        return True
    drive, _rest = os.path.splitdrive(normalized)
    if not drive:
        normalized = os.path.abspath(normalized)
        drive, _rest = os.path.splitdrive(normalized)
        if not drive:
            return False
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if _mpr.WNetGetConnectionW(drive, buf, ctypes.byref(size)) == 0 and buf.value:
            return True
    except Exception:
        pass
    # WNetGetConnectionW only knows *mapped* drives; GetDriveTypeW also
    # reports DRIVE_REMOTE for them.
    try:
        if _kernel32.GetDriveTypeW(drive + "\\") == DRIVE_REMOTE:
            return True
    except Exception:
        pass
    for component in _path_components(normalized):
        is_reparse, target = _read_reparse_target(component)
        if not is_reparse:
            continue
        # An unreadable redirect or a chain deeper than our recursion budget
        # is ambiguous. Fail closed to UAC rather than silently trying S4U.
        if target is None or depth <= 0:
            return True
        if _reparse_target_is_network(component, target, depth):
            return True
    return False


def to_unc_path(path: str) -> str:
    """Convert a mapped-drive path to its UNC form; return other paths unchanged.

    Mapped network drives (net use) are per-session, so an elevated process
    may not see them. Resolving the drive letter to its UNC share makes the
    path usable in the elevated process.
    """
    drive, rest = os.path.splitdrive(path)
    if not drive:
        return path
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if _mpr.WNetGetConnectionW(drive, buf, ctypes.byref(size)) == 0 and buf.value:
            return buf.value + rest
    except Exception:
        pass
    return path


def resolve_paths(patterns: list[str], wildcard_loops: bool = False) -> tuple[list[str], list[str]]:
    """Resolve path patterns to actual files and folders.

    Args:
        patterns: List of path patterns (may contain wildcards like * and ?).
        wildcard_loops: If True, expand wildcards to all matches.
                        If False, use only the first match per pattern.

    Returns:
        Tuple of (file_paths, folder_paths).
    """
    files: list[str] = []
    folders: list[str] = []

    for pattern in patterns:
        if not pattern:
            continue
        pattern = pattern.rstrip("\\")
        if not pattern:
            continue

        if any(c in pattern for c in "*?"):
            for match in glob.glob(pattern, recursive=False):
                if os.path.isdir(match):
                    folders.append(os.path.normpath(match))
                elif os.path.isfile(match):
                    files.append(os.path.normpath(match))
                if not wildcard_loops:
                    break
        elif os.path.exists(pattern):
            norm = os.path.normpath(pattern)
            if os.path.isdir(norm):
                folders.append(norm)
            elif os.path.isfile(norm):
                files.append(norm)

    return files, folders
