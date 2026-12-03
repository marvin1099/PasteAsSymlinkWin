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
| `/nogui` | Install for the current user |
| `/noguiall` | Install for all users (administrator required) |
| `/repair` | Repair the existing installation and keep its settings |
| `/uninstall` | Uninstall with confirmation |
| `/uninstall /nogui` | Uninstall without prompts |

## Use from Explorer

Copy files or folders in Explorer with **Ctrl+C**, then right-click the
destination folder and choose **Create Symlinks Here**. On Windows 11, this
classic context-menu item is under **Show more options** (or **Shift+F10**).

The app reads Explorer's copied paths and creates links in the destination.
It also accepts newline-separated paths copied as text.

## Command line

With **Add to PATH** enabled, run:

```bat
PasteAsSymlinkWin [/flags] <source>... <destination>
```

The last path is the destination folder; earlier paths are sources. Quote paths
that contain spaces.

| Flag | Operation |
| --- | --- |
| `/f` | File symlink |
| `/h` | File hard link |
| `/d` | Directory symlink |
| `/j` | Directory junction |
| `/w` | Process every wildcard match |
| `/m` | Process only the first wildcard match |
| `/clip` | Add clipboard paths to the command-line sources |
| `/noclip` | Do not read the clipboard |
| `/adminfree` | Skip operations configured to require elevation |
| `/help`, `/?` | Show help |

Installed defaults are file symlinks and directory junctions. An explicit
operation flag overrides the corresponding default.

Clipboard rules:

- With two or more paths, the clipboard is ignored unless `/clip` is set.
- With one path, it is the destination and the clipboard supplies the sources.
- Use `/noclip` to disable clipboard input.

Examples:

```bat
PasteAsSymlinkWin /w /h "C:\source\*.txt" "C:\destination"
PasteAsSymlinkWin /d "C:\source\folder" "C:\destination"
PasteAsSymlinkWin /f /j "C:\destination"
```

The third example uses clipboard paths to create file symlinks and directory
junctions in the destination.

The installed tool also accepts `/resetconfig`, `/reconfigure`, `/install`,
and `/uninstall`. These delegate setup actions to `PasteAsSymlinkWin-setup.exe`.

## Elevation

Creating symlinks may require administrator privileges unless Windows
Developer Mode or policy permits unprivileged symlink creation. Junctions do
not require that privilege; hard links instead require a writable destination
and a same-volume source.

When enabled, the installer registers an on-demand scheduled task to perform
configured elevated operations without a UAC prompt on every paste. Before
using that silent path, the caller must prove it can write to the destination.
If the task is unavailable or that check cannot be verified, the app uses the
normal UAC prompt instead. Silent elevation is limited to machine-protected
installs under Program Files; its hidden launcher is stored beside the
installed executable, not in a user-writable temporary directory. Setup reports
task-registration failures and disables the task setting rather than claiming
that prompt-free elevation is available. To support standard accounts, the
installer grants local Users read/run rights to this task only; they cannot
modify the task or its Program Files launcher.

## Portable bundle

`PasteAsSymlinkWin.zip` contains the CLI executable bundle and a batch shim. It
can run without installation, but does not register the context menu, PATH
entry, configuration, or its own elevation task. Use the installer for
Explorer integration and configured elevation.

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

The build produces `dist\PasteAsSymlinkWin\`,
`dist\PasteAsSymlinkWin-setup.exe`, and `dist\PasteAsSymlinkWin.zip`.

## Configuration and removal

The installer stores `PasteAsSymlinkWin.conf` alongside the installed executable.
Use **Settings → Apps → PasteAsSymlinkWin → Uninstall**, or run
`PasteAsSymlinkWin-setup.exe /uninstall`. Uninstall removes the registered context
menu, scheduled task, PATH entry, configuration, and installed files.

## License

[AGPL-3.0-only](LICENSE)
