# PasteAsSymlinkWin

Create file and directory symlinks, hard links, or junctions from Windows
Explorer or the command line.

## Features

- Explorer context-menu action: **Create Symlinks Here**
- Reads copied file paths from the clipboard; it does not replace or clear them
- CLI flags for symlinks, hard links, junctions, and wildcard matches
- Optional on-demand Task Scheduler elevation, with a UAC fallback
- Conflict dialog to overwrite, rename, or skip existing destinations
- Per-user or all-users installation

Links are created with Windows APIs rather than spawning `mklink` for each
item. Hard links require the source and destination to be on the same volume.

## Install

Download and run **`PasteAsSymlinkWin-setup.exe`** from the
[Releases page](https://codeberg.org/marvin1099/PasteAsSymlinkWin/releases).
The wizard can install for the current user or all users and configure the
context menu, PATH, and Task Scheduler elevation.

The setup executable also supports:

| Command | Action |
| --- | --- |
| *(no flags)* | Open the install/repair wizard |
| `/n` (`/nogui`) | Install for the current user |
| `/a` (`/noguiall`) | Install for all users (administrator required) |
| `/r` (`/repair`) | Repair the existing installation and keep its settings |
| `/u` (`/uninstall`) | Uninstall with confirmation |
| `/u /n` (`/uninstall /nogui`) | Uninstall without prompts |

## Use from Explorer

Copy files or folders in Explorer with **Ctrl+C**, then right-click the
destination folder and choose **Create Symlinks Here**. On a per-user
install the entry is labelled **Create User Symlinks Here**; with both a
machine and a per-user install present, both entries appear and each
launches its own installation. On Windows 11, this
classic context-menu item is under **Show more options** (or **Shift+F10**).

The app reads Explorer's copied paths and creates links in the destination.
It also accepts newline-separated paths copied as text.

<details>
<summary><strong>Windows 11 context menu (manual setup, click to expand)</strong></summary>

The installer registers a classic (registry-based) menu entry, and Windows 11
folds all classic entries into **Show more options** (**Shift+F10**). To get an
entry into the new, compact top-level menu instead, use a shell extension such
as [Custom Context Menu for Windows 11]
(https://github.com/ikas-mc/ContextMenuForWindows11) (Microsoft Store or
[GitHub Releases](https://github.com/ikas-mc/ContextMenuForWindows11/releases)):

1. Install the app, open it, and add a new item named e.g.
   **Create Symlinks Here** (the app stores menu items as JSON files and can
   also import from the clipboard).
2. Use this command so the right-clicked folder becomes the destination and
   the clipboard supplies the sources:
   ```bat
   "C:\Program Files\PasteAsSymlinkWin\PasteAsSymlinkWin.exe" /f /j /g "%1"
   ```
   Adjust `/f` and `/j` to the link types you want (see the flag table under
   *Command line*); `/g` shows the conflict dialog on duplicate names.
3. Save - the item appears in the new menu under the app's
   **Custom Context Menu** submenu.

Alternatively, restore the full classic menu with a tweak tool of your
choice; the installer's entry then sits at the top level again.

</details>

## Command line

With **Add to PATH** enabled, run:

```bat
PasteAsSymlinkWin [/flags] <source>... <destination>
```

The last path is the destination folder; earlier paths are sources. Quote paths
that contain spaces. Avoid a trailing backslash before the closing quote -
`"C:\dir\"` reaches the tool as a stray-quote-mangled argument; use
`"C:\dir"` instead.

| Flag | Operation |
| --- | --- |
| `/f` | File symlink |
| `/h` | File hard link |
| `/d` | Directory symlink |
| `/j` | Directory junction |
| `/w` | Process every wildcard match |
| `/m` | Process only the first wildcard match |
| `/c` (`/clip`) | Add clipboard paths to the command-line sources |
| `/n` (`/noclip`) | Do not read the clipboard |
| `/g` (`/gui`) | Show the GUI conflict dialog on duplicate names |
| `/o` | On duplicate names: overwrite (automation, never asks) |
| `/r` | On duplicate names: rename with a (-N) suffix (automation) |
| `/s` | On duplicate names: skip (automation) |
| `/a` (`/adminfree`) | Skip operations configured to require elevation |
| `/?` (`/help`) | Show help |

Installed defaults are file symlinks and directory junctions. An explicit
operation flag overrides the corresponding default.

Duplicate names at the destination:

- The context menu runs with `/g`, so duplicates open the GUI conflict
  dialog (overwrite, rename, or skip).
- A CLI run in an interactive terminal asks in the terminal instead
  (overwrite, rename, skip, or skip all).
- Without a terminal — scripts, redirected output, automation — duplicates
  are skipped and reported via `Skipped N item(s)`; the run never blocks.
- `/o`, `/r` and `/s` preselect the action for automation: the run
  never asks and never opens a dialog, whatever the context.

Clipboard rules:

- With two or more paths, the clipboard is ignored unless `/c` is set.
- With one path, it is the destination and the clipboard supplies the sources.
- Use `/n` to disable clipboard input.

Examples:

```bat
PasteAsSymlinkWin /w /h "C:\source\*.txt" "C:\destination"
PasteAsSymlinkWin /d "C:\source\folder" "C:\destination"
PasteAsSymlinkWin /f /j "C:\destination"
```

The third example uses clipboard paths to create file symlinks and directory
junctions in the destination.

The installed tool also accepts `/x` (`/resetconfig`), `/y`
(``/reconfigure``), `/i` (`/install`), and `/u` (`/uninstall`). These
delegate setup actions to `PasteAsSymlinkWin-setup.exe`. `/i` relays its
remaining arguments to the setup, so `/i /?` shows the setup help,
`/i /r` repairs and `/i /a` performs a silent all-users install.

## Elevation

Creating symlinks may require administrator privileges unless Windows
Developer Mode or policy permits unprivileged symlink creation. Junctions do
not require that privilege; hard links instead require a writable destination
and a same-volume source.

When enabled, the installer registers an on-demand scheduled task to perform
configured elevated operations without a UAC prompt on every paste. The task
runs with S4U logon: it starts even when its administrator account is not
logged on, stores no password, and its elevated child needs no desktop.
Before using that silent path, the caller must prove it can write to the destination.
For overwrite conflicts, the caller must also have permission to delete the
existing item; otherwise the app asks for UAC consent instead of silently
elevating the overwrite. Rename only needs permission to create in the
destination directory. An inconclusive overwrite access check also falls back
to UAC when the operation would otherwise use the task. If the task is
unavailable, configured elevated operations use the normal UAC prompt instead.
If Task Scheduler accepts a launch but the elevated process does not connect,
the app falls back to UAC after a short timeout instead of leaving the terminal
waiting.
Operations that touch a network share - a UNC or mapped-drive destination,
or a source on one - always use UAC: the S4U logon type grants no network
credentials, so a silent task child could not access the share, while the
UAC consent token keeps the user's share access. Detection covers local
junctions and symlinks that resolve to a share, not just literal UNC paths.
Silent elevation is limited to machine-protected installs under Program Files;
its hidden launcher is stored beside the installed executable, not in a
user-writable temporary directory. Setup reports task-registration failures
and disables the task setting rather than claiming that prompt-free elevation
is available. To support standard accounts, the installer grants local Users
read/run rights to this task only; they cannot modify the task or its Program
Files launcher.

## Build from source

Build on Windows 10 or 11 with Python 3.10+ and [uv](https://docs.astral.sh/uv/):

```bat
git clone https://codeberg.org/marvin1099/PasteAsSymlinkWin.git
cd PasteAsSymlinkWin
build.bat
```

`build-run.bat` builds and launches the setup wizard. Alternatively:

```bat
uv sync
uv run build.py
```

The build produces `dist\PasteAsSymlinkWin\` and
`dist\PasteAsSymlinkWin-setup.exe`.

## Configuration and removal

The installer stores `PasteAsSymlinkWin.conf` in the `app` subfolder of the
install directory; the install root holds only `PasteAsSymlinkWin.exe` (and its
`_internal` payload folder), so the PATH entry surfaces just the tool.
A per-user install registers its Apps & Features entry as
**PasteAsSymlinkWin (user)**, so it stays cleanly separated from a later
all-users install (**PasteAsSymlinkWin**) — both can coexist side by side.
Per-user installs also name the CLI tool `PasteAsSymlinkWinUser.exe`, so
`PasteAsSymlinkWin` and `PasteAsSymlinkWinUser` select the machine and
per-user tools independently when both are on the PATH.
Use **Settings → Apps → PasteAsSymlinkWin → Modify** to reopen the configuration
wizard (it also serves as repair/reconfigure), or **Uninstall** to remove it.
From the command line, run `PasteAsSymlinkWin-setup.exe /u` (`/uninstall`).
Uninstall removes the registered context menu, scheduled task, PATH entry,
configuration, and installed files.

## License

[AGPL-3.0-only](LICENSE)
