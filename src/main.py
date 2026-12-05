"""PasteAsSymlinkWin - Main entry point.

A CLI tool and context menu integration for creating symlinks
by copying files/folders and pasting them as symlinks.
"""

import contextlib
import os
import subprocess
import sys

from src import task_scheduler, writeback
from src.cli import (
    build_file_flags,
    build_folder_flags,
    parse_admin_opts,
    parse_flags,
    validate_args,
)
from src.clipboard import get_clipboard_paths
from src.config import (
    APP_BASENAME,
    APP_DIR_NAME,
    LEGACY_BASENAME,
    SETUP_EXE_NAME,
    Config,
)
from src.elevation import (
    elevate,
    elevate_force_uac,
    get_exe_path,
    is_admin,
)
from src.pathresolver import resolve_paths, to_unc_path
from src.symlink_ops import (
    ConflictDialog,
    _conflict_dialog_answerable,
    _interactive_terminal,
    _terminal_menu,
    create_write_probe,
    find_conflicts,
    process_links,
    remove_probe_files,
    verify_write_probe,
)

BASENAME = APP_BASENAME


def get_install_dir() -> str:
    """Find the install directory by searching for the config file."""
    script_dir = os.path.dirname(sys.executable)
    app_dir = os.path.join(script_dir, APP_DIR_NAME)

    def _has_conf(folder: str) -> bool:
        return any(
            os.path.isfile(os.path.join(folder, f"{name}.conf"))
            for name in (BASENAME, LEGACY_BASENAME)
        )

    # 1. Config next to exe (old flat layout) or in the app subfolder.
    if _has_conf(script_dir) or _has_conf(app_dir):
        return app_dir if _has_conf(app_dir) else script_dir
    # 2. Check known install locations (when launched from PATH / context menu);
    #    both the app subfolder (new) and the root (old) layouts are checked.
    candidates = [
        base
        for name in (BASENAME, LEGACY_BASENAME)
        for base in (
            os.path.join(os.environ.get("LOCALAPPDATA", ""), name),
            os.path.join(os.environ.get("PROGRAMFILES", ""), name),
        )
    ]
    for path in candidates:
        app = os.path.join(path, APP_DIR_NAME)
        if _has_conf(app):
            return app
        if _has_conf(path):
            return path
    # 3. Fallback: exe/script directory (portable mode: no config anywhere)
    return script_dir


HELP_TEXT = """PasteAsSymlinkWin - Usage:
  PasteAsSymlinkWin [/flags] [paths...]   Create links from clipboard
  PasteAsSymlinkWin /x                    Remove config
  PasteAsSymlinkWin /y                    Remove config and rerun setup
  PasteAsSymlinkWin /u [/n]               Uninstall (add /n to skip prompts)
  PasteAsSymlinkWin /i [setup-flags]      Run the setup: /i (wizard), /i /?,
                                          /i /r, /i /n, /i /u /n ...
  PasteAsSymlinkWin /?                    Show this help

  The last path is the destination; earlier paths are sources.
  With one path the clipboard supplies the sources (disable with /n).
  With 2+ paths the clipboard is ignored unless /c is set.
  Install, repair or uninstall: run PasteAsSymlinkWin-setup.exe (/? for help).
  Per-user installs provide the tool as PasteAsSymlinkWinUser.

Flags:
  /f  File symlink (default)   /h  File hard link
  /d  Directory symlink        /j  Directory junction
  /w  All wildcard matches     /m  First wildcard match only
  /c  Force clipboard sources  /n  Ignore the clipboard
  /g  GUI conflict dialog      /o  Overwrite duplicates
  /r  Rename duplicates (-N)   /s  Skip duplicates
  /a  Admin-free: skip ops that need admin instead of elevating
"""


def _main_impl() -> int:
    install_relay = "/i" in sys.argv or "/install" in sys.argv
    if (
        "/help" in sys.argv or "/?" in sys.argv
    ) and not install_relay:
        writeback.dbg(f"help-dispatch silent={writeback.is_silent()}")
        print(HELP_TEXT)
        return 0

    install_dir = get_install_dir()
    config = Config(install_dir, BASENAME)

    if (
        "/resetconfig" in sys.argv or "/x" in sys.argv
        or "/reconfigure" in sys.argv or "/y" in sys.argv
    ):
        config.delete()
        print(f"Config removed: {config.path}")
        if "/resetconfig" in sys.argv or "/x" in sys.argv:
            return 0
        return 0 if _launch_setup([]) else 1

    if config.exists():
        config.load()
    else:
        # No installation anywhere: portable mode - run with the defaults in
        # memory, never write a config and never open the setup wizard.
        writeback.dbg("config-missing portable-defaults")

    _skip_flags = {
        "/restart",
        "/nogui",
        "/noguiall",
        "/adminfree",
        "/a",
        "/help",
        "/?",
        "/resetconfig",
        "/x",
        "/reconfigure",
        "/y",
        "/writeback",
    }
    cli_raw = [a for a in sys.argv[1:] if a not in _skip_flags]
    temp_raw = writeback.child_args()
    if temp_raw is None:
        temp_raw = task_scheduler.read_args_file(BASENAME)

    probe_arg = _find_probe_arg(cli_raw) or _find_probe_arg(temp_raw)

    cli_raw, cli_conflicts = _split_conflict_args(cli_raw)
    temp_raw, temp_conflicts = _split_conflict_args(temp_raw)
    handoff_resolutions: dict[str, str] = {**cli_conflicts, **temp_conflicts}

    cli_flags, cli_paths = validate_args(cli_raw)
    temp_flags, temp_paths = validate_args(temp_raw)
    all_args = cli_flags + cli_paths + temp_flags + temp_paths

    file_opts_combined = (
        (f"{config.script_default_file_opts} {config.script_default_folder_opts}").strip().split()
    )
    combined_args = file_opts_combined + all_args
    parsed = parse_flags(combined_args)
    cli_operations = parse_flags(all_args)
    for key in ("file_flags", "folder_flags"):
        if cli_operations[key]:
            parsed[key] = cli_operations[key]

    wildcard = parsed["wildcard"]
    if wildcard is None:
        wildcard = config.wildcard_loops

    install_mode = parsed["install_mode"]
    if install_mode is True:
        # Uninstall belongs to the setup executable now - delegate to it.
        # /n (the tool's /nogui alias) keeps the uninstall silent, also
        # when it arrives through the elevated relay instead of argv.
        task_scheduler.delete_args_file(BASENAME)
        relay_args = sys.argv[1:] + temp_raw
        quiet = ["/nogui"] if ("/nogui" in relay_args or "/n" in relay_args) else []
        return 0 if _launch_setup(["/uninstall", *quiet]) else 1

    if install_mode is False:
        # /i: relay everything to the setup executable - plain "/i" opens
        # the wizard, "/i /?" shows the setup help, "/i /r" repairs,
        # "/i /u /n" uninstalls silently.
        task_scheduler.delete_args_file(BASENAME)
        return 0 if _launch_setup(_setup_forward_args(sys.argv[1:], temp_raw)) else 1

    admin_file_flags = parse_admin_opts(config.admin_file_opts)
    admin_folder_flags = parse_admin_opts(config.admin_folder_opts)

    file_flags = build_file_flags(parsed)
    folder_flags = build_folder_flags(parsed)

    paths_from_args = cli_paths + temp_paths
    clip_mode = parsed["clip"]
    clipboard_paths: list[str] = []

    if len(paths_from_args) >= 2:
        dest_path_arg = paths_from_args[-1]
        source_paths_raw = paths_from_args[:-1]
        if clip_mode is True:
            clipboard_paths = get_clipboard_paths()
            source_paths_raw = source_paths_raw + clipboard_paths
    elif len(paths_from_args) == 1:
        dest_path_arg = paths_from_args[0]
        if clip_mode is not False:
            clipboard_paths = get_clipboard_paths()
            source_paths_raw = list(clipboard_paths)
        else:
            source_paths_raw = []
    else:
        dest_path_arg = None
        source_paths_raw = []

    dest_dir = None
    if dest_path_arg:
        dest_dir = dest_path_arg if os.path.isdir(dest_path_arg) else None
        if dest_dir is None:
            _show_error(
                "Invalid destination",
                f"Destination path is not a valid directory:\n{dest_path_arg}",
            )
            task_scheduler.delete_args_file(BASENAME)
            return 1

    if dest_dir is None:
        _show_error(
            "No destination path",
            "No destination folder specified.\n\n"
            "Pass a destination folder as the last argument,\n"
            "or right-click a folder in Explorer.",
        )
        task_scheduler.delete_args_file(BASENAME)
        return 1

    file_paths, folder_paths = resolve_paths(source_paths_raw, wildcard)

    has_files = len(file_paths) > 0
    has_folders = len(folder_paths) > 0

    if not has_files and not has_folders:
        msg = "No source files or folders found."
        if clip_mode is False:
            msg += "\n\nClipboard is disabled (/noclip)."
        elif not source_paths_raw and clip_mode is not False:
            msg += "\n\nClipboard is empty. Copy files or folders first."
        _show_error("No sources", msg)
        task_scheduler.delete_args_file(BASENAME)
        return 1

    needs_admin = _check_needs_admin(
        has_files,
        has_folders,
        parsed["file_flags"],
        parsed["folder_flags"],
        admin_file_flags,
        admin_folder_flags,
    )

    admin_free = (
        "/adminfree" in sys.argv or "/a" in sys.argv or config.admin_free
    )

    # Elevation safety:
    # The silent task-scheduler elevator can be triggered by any user, so it is
    # only trusted when a write-probe (created by THIS process inside the
    # destination) can be verified by the elevated child. Without that proof we
    # fall back to an explicit UAC prompt, where the OS shows a consent dialog.
    if is_admin():
        # An elevated token is not proof by itself: the silent task-scheduler
        # path also runs elevated but can be triggered by any user. Accept the
        # operation only when the caller proved write access (verified probe),
        # or when the request arrived with consent (UAC /restart flag, or args
        # typed directly in an already-elevated shell). A silent launch whose
        # args came only from the user-writable temp file is refused.
        try:
            verified = bool(probe_arg) and verify_write_probe(dest_dir, probe_arg)
            if not verified and "/restart" not in sys.argv and not cli_paths:
                _show_error(
                    "Access denied",
                    "Write access to the destination could not be verified."
                    "\nOperation refused.",
                )
                task_scheduler.delete_args_file(BASENAME)
                return 1
        finally:
            # Never leave probe files behind - also on the refusal path
            # (verify_write_probe removes the verified one itself).
            remove_probe_files(dest_dir)
    elif admin_free:
        probe = create_write_probe(dest_dir)
        need = needs_admin or probe is None
        if probe:
            remove_probe_files(dest_dir)
        if need:
            print(
                "Skipped: admin-free mode — operation needs admin or the"
                " destination is not writable."
                " Run as admin or disable admin-free."
            )
            task_scheduler.delete_args_file(BASENAME)
            return 1
    else:
        probe = create_write_probe(dest_dir)
        writeback.dbg(
            f"elevation-check: needs_admin={needs_admin} "
            f"probe_created={probe is not None} task_enabled={config.task}"
        )
        if needs_admin or probe is None:
            task_scheduler.delete_args_file(BASENAME)
            # The task may run in a different logon session, where the user's
            # Explorer clipboard is not available. Forward the sources found
            # here as explicit paths instead of asking the child to read it.
            if clipboard_paths:
                elevate_args = [
                    *[flag for flag in cli_flags if flag.lower() not in ("/c", "/clip")],
                    "/n",
                    *(to_unc_path(path) for path in source_paths_raw),
                    to_unc_path(dest_path_arg),
                ]
            else:
                elevate_args = [
                    to_unc_path(a) if not a.startswith("/") else a
                    for a in sys.argv[1:]
                ]
            # Conflict resolution must happen HERE: this process owns the
            # terminal or desktop the user answers in, while an elevated
            # child may run without either. GUI runs (/g) get the dialog,
            # interactive terminal runs get the terminal menu; anything
            # else keeps the documented skip behavior. Preselected actions
            # (/o /r /s) are automation: the run never asks, in neither
            # this process nor the elevated child.
            chosen: dict[str, str] | None = None
            if (
                (parsed["gui"] or _interactive_terminal())
                and parsed["conflict"] is None
            ):
                handoff = find_conflicts(file_paths, folder_paths, dest_dir)
                if handoff:
                    if parsed["gui"]:
                        if _conflict_dialog_answerable():
                            chosen = ConflictDialog(handoff).results
                    elif _interactive_terminal():
                        chosen = _terminal_menu(handoff)
                if chosen:
                    for conflict_dest, action in chosen.items():
                        elevate_args.append(f"/conflict:{action}|{conflict_dest}")
            if probe is not None:
                # Proven writable: silent task-scheduler elevation is safe.
                elevate_args.append(f"/probe:{to_unc_path(probe)}")
                elevate(BASENAME, elevate_args, allow_task=config.task)
            else:
                # Cannot prove write access: require an explicit UAC prompt.
                elevate_force_uac(BASENAME, elevate_args)
            # elevate() normally never returns (it exits the process). If it
            # did, no elevated child is running, so this process still owns
            # the probe and must clean it up.
            remove_probe_files(dest_dir)
            return 1
        remove_probe_files(dest_dir)

    task_scheduler.delete_args_file(BASENAME)

    success, skipped = process_links(
        file_paths,
        folder_paths,
        dest_dir,
        file_flags,
        folder_flags,
        allow_dialog=parsed["gui"],
        conflict_action=parsed["conflict"],
        resolutions=handoff_resolutions or None,
    )

    if success > 0:
        print(f"Created {success} symlink(s) in {dest_dir}")
    if skipped > 0:
        print(f"Skipped {skipped} item(s)")
    return 0 if success > 0 and skipped == 0 else 1


def _setup_forward_args(*arg_lists: list[str]) -> list[str]:
    """Args to relay to PasteAsSymlinkWin-setup.exe for ``/i``.

    The /i trigger itself and the tool's internal plumbing (/writeback and
    /taskwriteback plus their numeric ports, /restart, /probe: markers)
    are stripped; everything else is passed through verbatim so the setup
    parses it with its own flag set.
    """
    drop = {"/i", "/install", "/writeback", "/taskwriteback", "/restart"}
    out: list[str] = []
    args = [arg for arg_list in arg_lists for arg in arg_list]
    index = 0
    while index < len(args):
        arg = args[index]
        low = arg.strip().lower()
        if low in drop:
            # The writeback flags travel with a numeric port argument.
            if index + 1 < len(args) and args[index + 1].isdigit():
                index += 1
            index += 1
            continue
        if low.startswith("/probe:"):
            index += 1
            continue
        out.append(arg)
        index += 1
    return out


def _find_probe_arg(args: list[str]) -> str | None:
    """Find a `/probe:<path>` arg passed for elevation verification."""
    for arg in args:
        if arg.startswith("/probe:"):
            return arg[len("/probe:") :]
    return None


def _split_conflict_args(args: list[str]) -> tuple[list[str], dict[str, str]]:
    """Split `/conflict:action|dest` handoff args from the rest.

    The delegating parent resolves conflicts in its own interactive session
    and forwards the chosen actions; the elevated child applies them. The
    pseudo-flags are stripped so validate_args does not silently drop them.
    """
    rest = [a for a in args if not a.startswith("/conflict:")]
    resolutions: dict[str, str] = {}
    for arg in args:
        if not arg.startswith("/conflict:"):
            continue
        body = arg[len("/conflict:") :]
        action, sep, dest = body.partition("|")
        if sep and action in (
            ConflictDialog.OVERWRITE,
            ConflictDialog.RENAME,
            ConflictDialog.SKIP,
        ):
            resolutions[dest] = action
    return rest, resolutions


def _check_needs_admin(
    has_files: bool,
    has_folders: bool,
    file_flags: list[str],
    folder_flags: list[str],
    admin_file_flags: list[str],
    admin_folder_flags: list[str],
) -> bool:
    """Check if admin elevation is needed based on configured admin-required ops."""
    return (has_files and bool(set(file_flags) & set(admin_file_flags))) or (
        has_folders and bool(set(folder_flags) & set(admin_folder_flags))
    )


def _find_setup_exe(install_dir: str) -> str | None:
    """Locate PasteAsSymlinkWin-setup.exe (app subfolder) or in a known location."""
    exe_dir = os.path.dirname(get_exe_path())
    install_bases = (
        install_dir,
        os.path.dirname(exe_dir) if os.path.basename(exe_dir) == APP_DIR_NAME else exe_dir,
    )
    candidates = [
        os.path.join(base, APP_DIR_NAME, SETUP_EXE_NAME) for base in install_bases
    ] + [
        os.path.join(base, SETUP_EXE_NAME) for base in install_bases  # old flat layout
    ] + [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), BASENAME, APP_DIR_NAME, SETUP_EXE_NAME),
        os.path.join(os.environ.get("PROGRAMFILES", ""), BASENAME, APP_DIR_NAME, SETUP_EXE_NAME),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _launch_setup(args: list[str]) -> bool:
    """Start the setup executable with ``args``; False when it is missing.

    The tool never installs/uninstalls itself - every install action is
    delegated to PasteAsSymlinkWin-setup.exe (or reported as unavailable).
    """
    setup = _find_setup_exe(get_install_dir())
    if not setup:
        print("PasteAsSymlinkWin-setup.exe not found - download it from the Releases page.")
        return False
    subprocess.Popen([setup, *args])
    print(f"Launched: {setup}" + (f" {' '.join(args)}" if args else ""))
    return True


def _show_error(title: str, msg: str) -> None:
    writeback.dbg(f"error-show {title!r}")
    print(f"{title}: {msg}")
    if writeback.task_child():
        # A scheduled-task child may run in another account's invisible
        # desktop; a modal dialog there would hang the run forever.
        return
    if not writeback.is_silent():
        return
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    messagebox.showerror(f"PasteAsSymlinkWin - {title}", msg, parent=root)
    root.destroy()


def main() -> int:
    """Entry point. Relays output to the parent when running elevated."""
    writeback.dbg(f"main-entry argv={sys.argv!r}")
    writeback_child = writeback.activate_child(BASENAME)
    if writeback.invalid_task_invocation():
        writeback.dbg("invalid scheduled-task bootstrap")
        return 1
    writeback.setup_console_streams(writeback_child)
    code = 0
    try:
        code = _main_impl()
    except Exception as e:
        import traceback

        writeback.dbg(f"exception {e!r}")
        print(f"ERROR: {e}")
        print(traceback.format_exc())
        if writeback_child is None and sys.stdin is not None and sys.stdin.isatty():
            with contextlib.suppress(EOFError):
                input("Press Enter to exit...")
        code = 1
    finally:
        if writeback_child is not None:
            writeback_child.finish(code)
    return code


if __name__ == "__main__":
    sys.exit(main())
