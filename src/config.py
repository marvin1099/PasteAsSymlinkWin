"""Configuration management for PasteAsSymlinkWin."""

import configparser
import os

# The frozen application is a console build. Flash policy: when a terminal
# exists the tool attaches to its console; when none exists it must not
# create a console window (or hides the one Windows makes). CLI invocation
# goes through CLI_SHIM_NAME (batch shim on PATH) or the exe directly.

APP_BASENAME = "PasteAsSymlinkWin"
LEGACY_BASENAME = "mklinktool"

APP_EXE_NAME = f"{APP_BASENAME}.exe"
# User-scope installs rename the tool exe so both scopes can be selected
# independently on the CLI: `PasteAsSymlinkWin` (machine) vs
# `PasteAsSymlinkWinUser` (per-user), even when both dirs are on PATH.
APP_USER_EXE_NAME = f"{APP_BASENAME}User.exe"
CLI_SHIM_NAME = f"{APP_BASENAME}.bat"
SETUP_EXE_NAME = "PasteAsSymlinkWin-setup.exe"  # standalone installer (install/repair/uninstall)
# Subfolder (inside the install dir) holding everything except the tool
# bundle. The PATH-registered install root therefore only ever surfaces
# PasteAsSymlinkWin.exe (+ the _internal payload folder) in shell searches.
APP_DIR_NAME = "app"
# wscript wrapper (written at install time) that runs the uninstall command
# hidden so Apps & Features never flashes a console window.
HIDDEN_LAUNCHER_NAME = f"{APP_BASENAME}-hidden.vbs"

# Files from earlier branded builds that need migration or cleanup.
LEGACY_INSTALL_FILES = (
    f"{LEGACY_BASENAME}.conf",
    f"{LEGACY_BASENAME}.exe",
    f"{LEGACY_BASENAME}w.exe",
    f"{LEGACY_BASENAME}.bat",
    f"{LEGACY_BASENAME}-setup.exe",
    f"{LEGACY_BASENAME}-hidden.vbs",
    f"{LEGACY_BASENAME}.ico",
)


class Config:
    """Manages the tool's INI configuration file."""

    def __init__(self, install_dir: str, basename: str = APP_BASENAME):
        self.install_dir = install_dir
        self.basename = basename
        self.path = os.path.join(install_dir, f"{basename}.conf")
        self._parser = configparser.ConfigParser()
        self._loaded = False

        self.task: bool = True
        self.wildcard_loops: bool = False
        self.script_default_file_opts: str = "/f"
        self.script_default_folder_opts: str = "/j"
        self.admin_file_opts: str = "/f /h"
        self.admin_folder_opts: str = "/d"
        self.admin_free: bool = False
        self.all_users: bool = False

    def exists(self) -> bool:
        return os.path.isfile(self.path)

    def load(self) -> bool:
        """Load config from disk. Returns True if successful."""
        if not self.exists():
            return False
        self._parser.read(self.path, encoding="utf-8")
        if not self._parser.has_section("settings"):
            return False

        self.task = self._parser.get("settings", "task", fallback="True").lower() == "true"
        self.wildcard_loops = (
            self._parser.get("settings", "wildcardloops", fallback="False").lower() == "true"
        )

        file_opts = self._parser.get(
            "settings", "scriptdefaultfileoptions", fallback="/f"
        )
        folder_opts = self._parser.get(
            "settings", "scriptdefaultfolderoptions", fallback="/j"
        )
        admin_file = self._parser.get("settings", "adminfileoptions", fallback="/f /h")
        admin_folder = self._parser.get("settings", "adminfolderoptions", fallback="/d")

        self.script_default_file_opts = file_opts
        self.script_default_folder_opts = folder_opts
        self.admin_file_opts = admin_file
        self.admin_folder_opts = admin_folder
        self.admin_free = (
            self._parser.get("settings", "adminfree", fallback="False").lower() == "true"
        )
        self.all_users = (
            self._parser.get("settings", "allusers", fallback="False").lower() == "true"
        )
        self._loaded = True
        return True

    def save(self) -> bool:
        """Write config to disk."""
        self._parser["settings"] = {
            "task": str(self.task),
            "wildcardloops": str(self.wildcard_loops),
            "scriptdefaultfileoptions": self.script_default_file_opts,
            "scriptdefaultfolderoptions": self.script_default_folder_opts,
            "adminfileoptions": self.admin_file_opts,
            "adminfolderoptions": self.admin_folder_opts,
            "adminfree": str(self.admin_free),
            "allusers": str(self.all_users),
        }
        os.makedirs(self.install_dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            self._parser.write(f)
        return True

    def delete(self) -> None:
        """Remove the config file."""
        if self.exists():
            os.remove(self.path)
