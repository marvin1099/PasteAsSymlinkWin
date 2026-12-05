"""Windows Task Scheduler integration for privilege elevation."""

import base64
import contextlib
import ctypes
import os
import subprocess
import tempfile
import time
import winreg
from ctypes import wintypes

from src import writeback
from src.config import APP_DIR_NAME
from src.vbs_launcher import write_hidden_launcher

# A transient Task Scheduler blip must not silently downgrade a paste to a
# UAC prompt; the query is retried once after this delay.
_QUERY_RETRY_DELAY = 0.5

_PROGRAM_FILES_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion"
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_kernel32.ReleaseMutex.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def _task_name(basename: str) -> str:
    return f"{basename}elevationtask"


def _powershell_literal(value: str) -> str:
    """Return a single-quoted PowerShell string literal."""
    return "'" + value.replace("'", "''") + "'"


def _run_powershell(script: str) -> bool:
    """Run a short PowerShell script without exposing arguments to shell parsing."""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError:
        return False
    return result.returncode == 0


def _grant_task_run_access(name: str) -> bool:
    """Allow standard users to read and run the fixed, protected task only."""
    task_literal = _powershell_literal(name)
    script = f"""\
try {{
    $ErrorActionPreference = 'Stop'
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
    $task = $service.GetFolder('\\').GetTask({task_literal})
    $sddl = $task.GetSecurityDescriptor(15)
    if ($sddl -notmatch '\\(A;;(?:FRFX|0x1200a9);;;BU\\)') {{
        $task.SetSecurityDescriptor($sddl + '(A;;FRFX;;;BU)', 0)
    }}
    exit 0
}} catch {{
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}}
"""
    return _run_powershell(script)


@contextlib.contextmanager
def task_run_lock(basename: str):
    """Serialize launches of one task in this logon session."""
    name = f"Local\\{_task_name(basename)}"
    mutex = _kernel32.CreateMutexW(None, False, name)
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    acquired = False
    try:
        result = _kernel32.WaitForSingleObject(mutex, 0xFFFFFFFF)
        if result not in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = True
        yield
    finally:
        if acquired:
            _kernel32.ReleaseMutex(mutex)
        _kernel32.CloseHandle(mutex)


def _legacy_launcher_path(basename: str) -> str:
    return os.path.join(tempfile.gettempdir(), f"{basename}_hidden.vbs")


def _launcher_path(basename: str, exe_path: str) -> str:
    """Return a launcher path protected with the installed executable.

    New installs keep the launcher in the install dir's ``app`` subfolder
    (out of the PATH-registered root); older flat installs had it beside
    the exe, which stays supported for task repair.
    """
    exe_dir = os.path.dirname(os.path.abspath(exe_path))
    return os.path.join(exe_dir, APP_DIR_NAME, f"{basename}-elevation.vbs")


def _ensure_launcher(basename: str, exe_path: str) -> str:
    """(Re)write the wscript launcher for the task action.

    The launcher lives in the protected install tree, not in the caller's
    writable temp directory: Task Scheduler runs it elevated. Setup/repair
    creates it, and runtime falls back to UAC if it has been removed.
    """
    cwd = os.path.dirname(exe_path) or os.getcwd()
    return write_hidden_launcher(_launcher_path(basename, exe_path), cwd)


def _xml_escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _program_files_dir() -> str | None:
    """Read the machine Program Files directory from HKLM, not user env vars."""
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _PROGRAM_FILES_KEY)
        try:
            path, _ = winreg.QueryValueEx(key, "ProgramFilesDir")
        finally:
            winreg.CloseKey(key)
        return path
    except OSError:
        return None


def is_secure_task_target(exe_path: str) -> bool:
    """Return whether an existing executable is under machine Program Files.

    Silent elevation is only supported for machine-protected installs. This
    keeps both the executable and its task launcher out of user-writable
    locations.
    """
    program_files = _program_files_dir()
    if not exe_path or not program_files or not os.path.isfile(exe_path):
        return False
    try:
        target = os.path.normcase(os.path.realpath(os.path.abspath(exe_path)))
        root = os.path.normcase(os.path.realpath(os.path.abspath(program_files)))
        return os.path.commonpath((target, root)) == root
    except (OSError, ValueError):
        return False


def task_exists(basename: str, exe_path: str | None = None) -> bool:
    """Query the task through Task Scheduler under the caller's own rights.

    Standard users can be allowed to read/run a task by its scheduler ACL
    while Windows denies them direct reads of the TaskCache registry key.
    When ``exe_path`` is supplied, also require a protected install and its
    registered, non-temp launcher. A task registered by another account is
    still usable by design: the installer grants Users run rights and the
    write-probe gates every invocation.

    The query is retried once: a transient Task Scheduler blip (observed
    as one failed lookup right after a repair) would otherwise silently
    downgrade the paste to a UAC prompt. Every failure reason is logged
    for diagnosis.
    """
    if exe_path is not None:
        if not is_secure_task_target(exe_path):
            writeback.dbg("task-exists: insecure target; task unavailable")
            return False
        if not os.path.isfile(_launcher_path(basename, exe_path)):
            writeback.dbg("task-exists: launcher missing; task unavailable")
            return False
    name = _task_name(basename)
    for attempt in (1, 2):
        try:
            result = subprocess.run(
                ["schtasks", "/Query", "/TN", name],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as exc:
            writeback.dbg(f"task-exists: query attempt {attempt} raised {exc!r}")
        else:
            if result.returncode == 0:
                if attempt > 1:
                    writeback.dbg("task-exists: retry succeeded")
                return True
            stderr = getattr(result, "stderr", b"") or b""
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            writeback.dbg(
                f"task-exists: query attempt {attempt} failed "
                f"rc={result.returncode} stderr={stderr.strip()[:200]!r}"
            )
        if attempt == 1:
            time.sleep(_QUERY_RETRY_DELAY)
    return False


def create_task(basename: str, exe_path: str, arguments: str = "") -> bool:
    """Create a task with no triggers and HIGHEST run level.

    The task has no auto-trigger; it is only started via run_task(). The
    task is marked Hidden so it is not shown in the Task Scheduler UI, and
    the action runs through a VBScript launcher with window style 0, so
    running it never shows a console window. ``arguments`` is passed
    through verbatim (used for non-frozen launches: the python executable
    plus the script path).

    S4U logon lets the task start even when its principal account is not
    logged on - the whole point of the silent elevation path. S4U uses no
    stored password and grants no network credentials; the child only
    needs the local filesystem and a localhost writeback socket, and every
    invocation is gated by the caller's write-proof probe (and, for
    overwrites, delete access on the target).
    """
    if not is_secure_task_target(exe_path):
        return False
    name = _task_name(basename)
    try:
        launcher = _ensure_launcher(basename, exe_path)
    except OSError:
        return False
    action_args = f'"{launcher}" "{exe_path}"'
    if arguments:
        action_args += f" {arguments}"
    action_args += ' /taskwriteback "$(Arg0)"'
    wscript = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "wscript.exe")
    xml = f"""\
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>PasteAsSymlinkWin privilege elevation</Description>
  </RegistrationInfo>
  <Triggers />
  <Principals>
    <Principal id="Author">
      <LogonType>S4U</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>Queue</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{_xml_escape(wscript)}</Command>
      <Arguments>{_xml_escape(action_args)}</Arguments>
    </Exec>
  </Actions>
</Task>"""
    temp_dir = tempfile.gettempdir()
    xml_path = os.path.join(temp_dir, f"{basename}_task.xml")
    try:
        with open(xml_path, "w", encoding="utf-16") as f:
            f.write(xml)
        try:
            result = subprocess.run(
                ["schtasks", "/Create", "/F", "/TN", name, "/XML", xml_path],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            return False
        return result.returncode == 0 and _grant_task_run_access(name)
    except OSError:
        return False
    finally:
        if os.path.exists(xml_path):
            with contextlib.suppress(OSError):
                os.remove(xml_path)


def run_task(basename: str, exe_path: str, writeback_port: int) -> bool:
    """Run the protected task, passing its writeback port through Arg0."""
    if not is_secure_task_target(exe_path) or not os.path.isfile(
        _launcher_path(basename, exe_path)
    ):
        return False
    if not 1 <= writeback_port <= 65535:
        return False
    script = f"""\
try {{
    $ErrorActionPreference = 'Stop'
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
    $task = $service.GetFolder('\\').GetTask({_powershell_literal(_task_name(basename))})
    # S4U logon: the instance starts even when the principal is not logged
    # on. A start that produces no child is caught by the parent's
    # connect timeout, which falls back to UAC.
    $task.Run([string[]]@({_powershell_literal(str(writeback_port))})) | Out-Null
    exit 0
}} catch {{
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}}
"""
    return _run_powershell(script)


def delete_task(basename: str, exe_path: str | None = None) -> bool:
    """Delete the scheduled task and its launcher(s).

    ``exe_path`` identifies the protected launcher's installed location.
    The temp-path launcher is also removed for cleanup of older versions.
    """
    name = _task_name(basename)
    try:
        result = subprocess.run(
            ["schtasks", "/Delete", "/F", "/TN", name],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        deleted = result.returncode == 0
    except OSError:
        deleted = False
    launcher_paths = [_legacy_launcher_path(basename)]
    if exe_path:
        launcher_paths.append(_launcher_path(basename, exe_path))
    for path in launcher_paths:
        with contextlib.suppress(OSError):
            os.remove(path)
    return deleted


def write_port_file(basename: str, port: int) -> str:
    """Write the writeback port marker for the elevated task to read."""
    temp_dir = tempfile.gettempdir()
    port_file = os.path.join(temp_dir, f"{basename}.port")
    with open(port_file, "w", encoding="utf-8") as f:
        f.write(str(port) + "\n")
    return port_file


def write_args_file(basename: str, args: list[str]) -> str:
    """Write arguments to temp file for the elevated task to read. Returns path."""
    temp_dir = tempfile.gettempdir()
    arg_file = os.path.join(temp_dir, f"{basename}.args.temp")
    with open(arg_file, "w", encoding="utf-8") as f:
        for arg in args:
            if arg:
                f.write(arg + "\n")
    return arg_file


def read_args_file(basename: str) -> list[str]:
    """Read arguments from temp file written by non-admin process."""
    temp_dir = tempfile.gettempdir()
    arg_file = os.path.join(temp_dir, f"{basename}.args.temp")
    if not os.path.exists(arg_file):
        return []
    with open(arg_file, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def delete_args_file(basename: str) -> None:
    """Clean up the temp argument and port-marker files."""
    temp_dir = tempfile.gettempdir()
    for name in (f"{basename}.args.temp", f"{basename}.port"):
        path = os.path.join(temp_dir, name)
        if os.path.exists(path):
            os.remove(path)
