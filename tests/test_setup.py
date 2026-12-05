"""Tests for the PasteAsSymlinkWin-setup entry point and installer core."""

import os
import sys

import pytest

from src import installer
from src.config import APP_USER_EXE_NAME
from src.setup_main import parse_setup_args


class TestSetupArgDispatch:
    def test_no_args_is_wizard(self):
        assert parse_setup_args([]) == "wizard"

    def test_help_flags(self):
        assert parse_setup_args(["/help"]) == "help"
        assert parse_setup_args(["/?"]) == "help"
        assert parse_setup_args(["/nogui", "/help"]) == "help"

    def test_uninstall_modes(self):
        assert parse_setup_args(["/uninstall"]) == "uninstall"
        assert parse_setup_args(["/uninstall", "/nogui"]) == "uninstall"

    def test_single_letter_aliases(self):
        """/n /a /r /u are the setup's own single-letter forms."""
        assert parse_setup_args(["/n"]) == "install_user"
        assert parse_setup_args(["/a"]) == "install_all"
        assert parse_setup_args(["/r"]) == "repair"
        assert parse_setup_args(["/u"]) == "uninstall"
        assert parse_setup_args(["/u", "/n"]) == "uninstall"
        assert parse_setup_args(["/restart", "/n"]) == "install_user"

    def test_repair_mode(self):
        assert parse_setup_args(["/repair"]) == "repair"

    def test_silent_install_scopes(self):
        assert parse_setup_args(["/nogui"]) == "install_user"
        assert parse_setup_args(["/noguiall"]) == "install_all"

    def test_restart_elevation_relaunch_keeps_mode(self):
        # /restart is added by the UAC relaunch and must not change the mode.
        assert parse_setup_args(["/restart", "/nogui"]) == "install_user"
        assert parse_setup_args(["/restart", "/repair"]) == "repair"
        assert parse_setup_args(["/restart"]) == "wizard"

    def test_unknown_flags_fall_back_to_wizard(self):
        assert parse_setup_args(["/bogus"]) == "wizard"


class TestPayloadDir:
    def test_source_run_has_no_payload(self, monkeypatch):
        monkeypatch.delattr(sys, "frozen", raising=False)
        assert installer._payload_dir() is None

    def test_frozen_with_payload(self, tmp_path, monkeypatch):
        payload = tmp_path / "payload"
        payload.mkdir()
        (payload / "PasteAsSymlinkWin.exe").write_text("x", encoding="utf-8")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert installer._payload_dir() == str(payload)

    def test_frozen_missing_payload(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert installer._payload_dir() is None


class TestAppSubfolderLayout:
    def test_copy_payload_keeps_install_root_clean(self, tmp_path):
        payload = tmp_path / "payload"
        (payload / "_internal").mkdir(parents=True)
        (payload / "PasteAsSymlinkWin.exe").write_bytes(b"MZ")
        install = tmp_path / "install"

        installer._copy_payload(str(install), "PasteAsSymlinkWin", str(payload))

        assert (install / "PasteAsSymlinkWin.exe").is_file()
        assert (install / "_internal").is_dir()
        shim = install / "app" / "PasteAsSymlinkWin.bat"
        assert shim.is_file()
        assert f'"{install / "PasteAsSymlinkWin.exe"}"' in shim.read_text(encoding="utf-8")
        # Nothing executable besides the tool stays visible in the root.
        assert not (install / "app" / "PasteAsSymlinkWin-setup.exe").exists()

    def test_copy_payload_renames_exe_for_user_scope(self, tmp_path):
        payload = tmp_path / "payload"
        (payload / "_internal").mkdir(parents=True)
        (payload / "PasteAsSymlinkWin.exe").write_bytes(b"MZ")
        install = tmp_path / "install"

        installer._copy_payload(
            str(install),
            "PasteAsSymlinkWin",
            str(payload),
            exe_name=APP_USER_EXE_NAME,
        )

        assert (install / "PasteAsSymlinkWinUser.exe").is_file()
        assert not (install / "PasteAsSymlinkWin.exe").exists()
        shim = install / "app" / "PasteAsSymlinkWin.bat"
        assert f'"{install / "PasteAsSymlinkWinUser.exe"}"' in shim.read_text(encoding="utf-8")

    def test_source_install_writes_conf_and_launcher_into_app(
        self, monkeypatch, tmp_path
    ):
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        (source_dir / "setup_main.py").write_text("", encoding="utf-8")
        (source_dir / "main.py").write_text("", encoding="utf-8")
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(installer, "get_exe_path", lambda: str(source_dir / "setup_main.py"))
        monkeypatch.setattr(installer, "add_to_path", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "add_uninstall_entry", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "remove_uninstall_entry", lambda **kwargs: None)
        monkeypatch.setattr(installer, "remove_context_menu", lambda *a, **k: None)
        monkeypatch.setattr(installer.task_scheduler, "delete_task", lambda *args, **kwargs: None)

        install = tmp_path / "install"
        installer._do_install(
            "PasteAsSymlinkWin",
            {
                "install_dir": str(install),
                "all_users": False,
                "use_task": False,
                "admin_free": True,
                "wildcard_loops": False,
                "file_opts": "/f",
                "folder_opts": "/j",
                "admin_file_opts": "/f",
                "admin_folder_opts": "/d",
                "add_context": False,
                "add_to_path": False,
            },
        )

        assert (install / "app" / "PasteAsSymlinkWin.conf").is_file()
        assert (install / "app" / "PasteAsSymlinkWin-hidden.vbs").is_file()
        # Source-run CLI shim stays reachable from the PATH root (no exe).
        assert (install / "PasteAsSymlinkWin.bat").is_file()
        assert not (install / "app" / "PasteAsSymlinkWin.bat").exists()

    def test_frozen_user_install_renames_tool_exe(self, monkeypatch, tmp_path):
        """User scope renames the exe; context menu targets the renamed exe."""
        payload = tmp_path / "payload"
        (payload / "_internal").mkdir(parents=True)
        (payload / "PasteAsSymlinkWin.exe").write_bytes(b"MZ")
        install = tmp_path / "install"
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(installer, "_payload_dir", lambda: str(payload))
        monkeypatch.setattr(installer, "add_uninstall_entry", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "remove_uninstall_entry", lambda **kwargs: None)
        monkeypatch.setattr(installer, "add_to_path", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "remove_context_menu", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "write_hidden_launcher", lambda path, cwd: path)
        menu_calls = []
        monkeypatch.setattr(
            installer, "add_context_menu", lambda *args, **kwargs: menu_calls.append(args)
        )
        monkeypatch.setattr(installer.task_scheduler, "delete_task", lambda *args, **kwargs: None)

        installer._do_install(
            "PasteAsSymlinkWin",
            {
                "install_dir": str(install),
                "all_users": False,
                "use_task": False,
                "admin_free": True,
                "wildcard_loops": False,
                "file_opts": "/f",
                "folder_opts": "/j",
                "admin_file_opts": "/f",
                "admin_folder_opts": "/d",
                "add_context": True,
                "add_to_path": False,
            },
        )

        assert (install / "PasteAsSymlinkWinUser.exe").is_file()
        assert not (install / "PasteAsSymlinkWin.exe").exists()
        assert menu_calls and menu_calls[0][0] == str(install / "PasteAsSymlinkWinUser.exe")

    def test_repair_migrates_flat_config_into_app(self, monkeypatch, tmp_path):
        """An old flat install keeps its settings and gains the app layout."""
        install = tmp_path / "install"
        install.mkdir()
        (install / "PasteAsSymlinkWin.conf").write_text(
            "[settings]\n"
            "task = False\n"
            "wildcardloops = True\n"
            "scriptdefaultfileoptions = /h\n"
            "scriptdefaultfolderoptions = /d\n"
            "adminfileoptions = /f\n"
            "adminfolderoptions = /j\n"
            "adminfree = True\n"
            "allusers = False\n",
            encoding="utf-8",
        )
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(installer, "get_exe_path", lambda: str(install / "setup.exe"))
        monkeypatch.setattr(installer, "add_to_path", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "add_uninstall_entry", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "remove_uninstall_entry", lambda **kwargs: None)
        monkeypatch.setattr(installer, "remove_context_menu", lambda *a, **k: None)
        monkeypatch.setattr(installer.task_scheduler, "delete_task", lambda *args, **kwargs: None)

        cfg = installer._config_as_cfg(str(install), "PasteAsSymlinkWin")
        assert cfg is not None and cfg["file_opts"] == "/h"
        # A real add_context_menu run would write the real registry when
        # the suite runs elevated - keep registration out of the test.
        monkeypatch.setattr(installer, "add_context_menu", lambda *args, **kwargs: None)
        installer._do_install("PasteAsSymlinkWin", cfg)

        assert (install / "app" / "PasteAsSymlinkWin.conf").is_file()
        assert not (install / "PasteAsSymlinkWin.conf").exists()
        migrated = installer._load_install_config(str(install), "PasteAsSymlinkWin")
        assert migrated.load()
        assert migrated.script_default_file_opts == "/h"


class TestSilentInstallConfigPreservation:
    @staticmethod
    def _write_config(install_dir, monkeypatch, tmp_path, **overrides):
        install_dir.mkdir(parents=True, exist_ok=True)
        values = {
            "task": "False",
            "wildcardloops": "True",
            "scriptdefaultfileoptions": "/h",
            "scriptdefaultfolderoptions": "/d",
            "adminfileoptions": "/f",
            "adminfolderoptions": "/j",
            "adminfree": "True",
            "allusers": "False",
        }
        values.update(overrides)
        lines = ["[settings]"] + [f"{k} = {v}" for k, v in values.items()]
        (install_dir / "PasteAsSymlinkWin.conf").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "pf"))

    def test_existing_settings_survive_silent_upgrade(
        self, monkeypatch, tmp_path, capsys
    ):
        install_dir = tmp_path / "PasteAsSymlinkWin"
        self._write_config(install_dir, monkeypatch, tmp_path)
        monkeypatch.setattr(installer, "get_installed_location", lambda: None)
        captured = {}
        monkeypatch.setattr(
            installer,
            "_do_install",
            lambda basename, cfg: captured.update(cfg),
        )
        with pytest.raises(SystemExit):
            installer.run_installer_silent("PasteAsSymlinkWin", all_users=False)

        assert captured["install_dir"] == str(install_dir)
        assert captured["use_task"] is False
        assert captured["wildcard_loops"] is True
        assert captured["admin_free"] is True
        assert captured["file_opts"] == "/h"
        assert captured["folder_opts"] == "/d"
        assert captured["admin_file_opts"] == "/f"
        assert captured["admin_folder_opts"] == "/j"
        # Scope stays whatever the caller asked for.
        assert captured["all_users"] is False
        assert "Installation complete!" in capsys.readouterr().out

    def test_legacy_install_settings_survive_branding_migration(
        self, monkeypatch, tmp_path, capsys
    ):
        install_dir = tmp_path / "mklinktool"
        install_dir.mkdir()
        (install_dir / "mklinktool.conf").write_text(
            "[settings]\n"
            "task = False\n"
            "wildcardloops = True\n"
            "scriptdefaultfileoptions = /h\n"
            "scriptdefaultfolderoptions = /d\n"
            "adminfileoptions = /f\n"
            "adminfolderoptions = /j\n"
            "adminfree = True\n"
            "allusers = False\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "pf"))
        monkeypatch.setattr(installer, "get_installed_location", lambda: None)
        captured = {}
        monkeypatch.setattr(
            installer,
            "_do_install",
            lambda basename, cfg: captured.update(basename=basename, **cfg),
        )

        with pytest.raises(SystemExit):
            installer.run_installer_silent("PasteAsSymlinkWin", all_users=False)

        assert captured["basename"] == "PasteAsSymlinkWin"
        assert captured["install_dir"] == str(install_dir)
        assert captured["file_opts"] == "/h"
        assert captured["folder_opts"] == "/d"
        assert captured["wildcard_loops"] is True
        assert captured["admin_free"] is True
        assert captured["all_users"] is False
        assert "Installation complete!" in capsys.readouterr().out

    def test_fresh_install_uses_defaults(self, monkeypatch, tmp_path):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "pf"))
        monkeypatch.setattr(installer, "get_installed_location", lambda: None)
        captured = {}
        monkeypatch.setattr(
            installer,
            "_do_install",
            lambda basename, cfg: captured.update(cfg),
        )
        with pytest.raises(SystemExit):
            installer.run_installer_silent("PasteAsSymlinkWin", all_users=True)

        assert captured["install_dir"] == str(tmp_path / "pf" / "PasteAsSymlinkWin")
        assert captured["use_task"] is True
        assert captured["file_opts"] == "/f"
        assert captured["all_users"] is True


class TestInstallRegistrationCleanup:
    def test_disabled_features_remove_existing_registrations(
        self, monkeypatch, tmp_path
    ):
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        setup_script = source_dir / "setup_main.py"
        setup_script.write_text("", encoding="utf-8")
        (source_dir / "main.py").write_text("", encoding="utf-8")
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(installer, "get_exe_path", lambda: str(setup_script))
        monkeypatch.setattr(installer, "_write_cli_shim", lambda *args: None)
        monkeypatch.setattr(installer, "write_hidden_launcher", lambda path, cwd: path)
        monkeypatch.setattr(installer, "add_to_path", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "add_uninstall_entry", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "remove_uninstall_entry", lambda **kwargs: None)

        calls = []
        monkeypatch.setattr(installer, "remove_context_menu", lambda *a, **k: calls.append("menu"))
        monkeypatch.setattr(
            installer.task_scheduler,
            "delete_task",
            lambda name, *args: calls.append(("delete", name)),
        )

        installer._do_install(
            "PasteAsSymlinkWin",
            {
                "install_dir": str(tmp_path / "install"),
                "all_users": False,
                "use_task": False,
                "admin_free": True,
                "wildcard_loops": False,
                "file_opts": "/f",
                "folder_opts": "/j",
                "admin_file_opts": "/f /h",
                "admin_folder_opts": "/d",
                "add_context": False,
                "add_to_path": False,
            },
        )

        assert calls == [
            "menu",
            ("delete", "mklinktool"),
            ("delete", "PasteAsSymlinkWin"),
        ]

    def test_task_registration_failure_disables_silent_elevation(
        self, monkeypatch, tmp_path
    ):
        source_dir = tmp_path / "source"
        source_dir.mkdir()
        setup_script = source_dir / "setup_main.py"
        setup_script.write_text("", encoding="utf-8")
        (source_dir / "main.py").write_text("", encoding="utf-8")
        install_dir = tmp_path / "install"
        monkeypatch.delattr(sys, "frozen", raising=False)
        # The install flow elevates via UAC when needed; a real prompt would
        # block the test run, so treat the caller as already elevated.
        monkeypatch.setattr(installer, "is_admin", lambda: True)
        monkeypatch.setattr(installer, "get_exe_path", lambda: str(setup_script))
        monkeypatch.setattr(installer, "_write_cli_shim", lambda *args: None)
        monkeypatch.setattr(installer, "write_hidden_launcher", lambda path, cwd: path)
        monkeypatch.setattr(installer, "remove_context_menu", lambda *a, **k: None)
        monkeypatch.setattr(installer, "add_to_path", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "add_uninstall_entry", lambda *args, **kwargs: None)
        monkeypatch.setattr(installer, "remove_uninstall_entry", lambda **kwargs: None)
        monkeypatch.setattr(installer, "_remove_legacy_files", lambda *args: None)
        monkeypatch.setattr(
            installer.task_scheduler, "is_secure_task_target", lambda path: True
        )
        monkeypatch.setattr(installer.task_scheduler, "delete_task", lambda *args: False)
        monkeypatch.setattr(installer.task_scheduler, "create_task", lambda *args: False)

        task_ready = installer._do_install(
            "PasteAsSymlinkWin",
            {
                "install_dir": str(install_dir),
                "all_users": False,
                "use_task": True,
                "admin_free": False,
                "wildcard_loops": False,
                "file_opts": "/f",
                "folder_opts": "/j",
                "admin_file_opts": "/f /h",
                "admin_folder_opts": "/d",
                "add_context": False,
                "add_to_path": False,
            },
        )

        config = installer.Config(
            installer._app_dir(str(install_dir)), "PasteAsSymlinkWin"
        )
        assert config.load()
        assert task_ready is False
        assert config.task is False


class TestRepair:
    def test_repair_reuses_installed_location_and_settings(
        self, monkeypatch, tmp_path, capsys
    ):
        install_dir = tmp_path / "PasteAsSymlinkWin"
        install_dir.mkdir()
        (install_dir / "PasteAsSymlinkWin.conf").write_text(
            "[settings]\n"
            "task = False\n"
            "wildcardloops = False\n"
            "scriptdefaultfileoptions = /h\n"
            "scriptdefaultfolderoptions = /j\n"
            "adminfileoptions = /f\n"
            "adminfolderopts = /d\n"
            "adminfree = True\n"
            "allusers = False\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "pf"))
        monkeypatch.setattr(
            installer, "_existing_install", lambda basename: str(install_dir)
        )
        captured = {}
        monkeypatch.setattr(
            installer,
            "_do_install",
            lambda basename, cfg: captured.update(cfg),
        )
        installer.run_repair("PasteAsSymlinkWin")
        assert captured["install_dir"] == str(install_dir)
        assert captured["file_opts"] == "/h"
        assert "Repair complete!" in capsys.readouterr().out

    def test_repair_without_installation_reports(self, monkeypatch, capsys):
        monkeypatch.setattr(installer, "_existing_install", lambda basename: None)
        installer.run_repair("PasteAsSymlinkWin")
        out = capsys.readouterr().out
        assert "No installation found to repair" in out

    def test_repair_rebuilds_config_when_conf_is_lost(
        self, monkeypatch, tmp_path, capsys
    ):
        install_dir = tmp_path / "PasteAsSymlinkWin"
        install_dir.mkdir()
        monkeypatch.setattr(
            installer, "_existing_install", lambda basename: str(install_dir)
        )
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "pf"))
        captured = {}
        monkeypatch.setattr(
            installer,
            "_do_install",
            lambda basename, cfg: captured.update(cfg),
        )
        installer.run_repair("PasteAsSymlinkWin")
        assert captured["install_dir"] == str(install_dir)
        assert captured["all_users"] is False
        assert captured["file_opts"] == "/f"


class TestSelfDelete:
    def test_cleanup_cmd_runs_outside_install_dir(self, monkeypatch, tmp_path):
        """The hidden launcher sets our cwd into the install dir - a cmd
        whose own cwd is the target cannot rmdir it, so spawn it elsewhere."""
        import subprocess

        captured = {}
        monkeypatch.setattr(
            subprocess,
            "Popen",
            lambda cmd, **kwargs: captured.update(cmd=cmd, **kwargs),
        )
        monkeypatch.setenv("SystemRoot", r"C:\Windows")
        installer._schedule_self_delete(
            str(tmp_path), [str(tmp_path / "PasteAsSymlinkWin-setup.exe")]
        )
        assert captured["cwd"] == r"C:\Windows"
        assert str(tmp_path) in captured["cmd"]


class TestInstalledFromSelf:
    def test_source_run_returns_none(self, monkeypatch, tmp_path):
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
        assert installer._installed_from_self("PasteAsSymlinkWin") is None

    def test_frozen_setup_in_app_subfolder_marks_parent_installation(
        self, tmp_path, monkeypatch
    ):
        install = tmp_path / "install"
        app = install / "app"
        app.mkdir(parents=True)
        (app / "PasteAsSymlinkWin.conf").write_text("[settings]\n", encoding="utf-8")
        (install / "PasteAsSymlinkWin.exe").write_bytes(b"MZ")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            sys, "executable", str(app / "PasteAsSymlinkWin-setup.exe")
        )
        assert installer._installed_from_self("PasteAsSymlinkWin") == str(install)

    def test_frozen_setup_in_loose_app_folder_marks_parent(
        self, tmp_path, monkeypatch
    ):
        """Exe marker in the parent decides even without any conf file."""
        install = tmp_path / "install"
        app = install / "app"
        app.mkdir(parents=True)
        (install / "PasteAsSymlinkWin.exe").write_bytes(b"MZ")
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            sys, "executable", str(app / "PasteAsSymlinkWin-setup.exe")
        )
        assert installer._installed_from_self("PasteAsSymlinkWin") == str(install)

    def test_frozen_setup_with_conf_marks_installation(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "PasteAsSymlinkWin-setup.exe"))
        (tmp_path / "PasteAsSymlinkWin.conf").write_text("[settings]\n", encoding="utf-8")
        assert installer._installed_from_self("PasteAsSymlinkWin") == str(tmp_path)

    def test_frozen_setup_with_legacy_conf_marks_installation(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            sys, "executable", str(tmp_path / "PasteAsSymlinkWin-setup.exe")
        )
        (tmp_path / "mklinktool.conf").write_text("[settings]\n", encoding="utf-8")
        assert installer._installed_from_self("PasteAsSymlinkWin") == str(tmp_path)

    def test_frozen_setup_beside_tool_exe_marks_installation(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "PasteAsSymlinkWin-setup.exe"))
        (tmp_path / "PasteAsSymlinkWin.exe").write_text("MZ", encoding="utf-8")
        assert installer._installed_from_self("PasteAsSymlinkWin") == str(tmp_path)

    def test_frozen_setup_outside_installation(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(tmp_path / "PasteAsSymlinkWin-setup.exe"))
        assert installer._installed_from_self("PasteAsSymlinkWin") is None


class TestUninstallDispatch:
    """The uninstall must target the installation the setup exe lives in."""

    @staticmethod
    def _run(monkeypatch, tmp_path, argv, setup_dir):
        from src import setup_main

        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin-setup.exe", *argv])
        monkeypatch.setattr(
            installer,
            "_installed_from_self",
            lambda b: str(setup_dir) if setup_dir else None,
        )
        monkeypatch.setattr(
            installer, "_existing_install", lambda b: str(tmp_path / "registry")
        )
        captured = {}
        monkeypatch.setattr(
            installer,
            "run_uninstaller",
            lambda basename, install_dir, use_task, quiet=False: captured.update(
                install_dir=install_dir, quiet=quiet
            ),
        )
        setup_main._main_impl()
        return captured

    def test_uninstall_prefers_self_directory(self, monkeypatch, tmp_path):
        setup_dir = tmp_path / "inst"
        setup_dir.mkdir()
        (setup_dir / "PasteAsSymlinkWin.conf").write_text(
            "[settings]\ntask = False\n", encoding="utf-8"
        )
        captured = self._run(monkeypatch, tmp_path, ["/uninstall", "/nogui"], setup_dir)
        assert captured["install_dir"] == str(setup_dir)
        assert captured["quiet"] is True

    def test_uninstall_falls_back_to_registry(self, monkeypatch, tmp_path):
        captured = self._run(monkeypatch, tmp_path, ["/uninstall"], None)
        assert captured["install_dir"] == str(tmp_path / "registry")
        assert captured["quiet"] is False


class TestUninstallFlow:
    @staticmethod
    def _recorder(monkeypatch):
        import src.context_menu as context_menu

        calls = []
        monkeypatch.setattr(
            installer,
            "elevate_force_uac",
            lambda basename, flags: calls.append(("elevate", tuple(flags))),
        )
        monkeypatch.setattr(
            installer.task_scheduler,
            "delete_task",
            lambda b, *args: calls.append(("task", b)),
        )
        monkeypatch.setattr(
            installer,
            "remove_from_path",
            lambda d, all_users=False: calls.append(("path", all_users)),
        )
        monkeypatch.setattr(
            installer,
            "remove_uninstall_entry",
            lambda all_users=False: calls.append(("entry", all_users)),
        )
        monkeypatch.setattr(
            installer,
            "_schedule_self_delete",
            lambda install_dir, paths: calls.append(("selfdel",)),
        )
        monkeypatch.setattr(
            context_menu, "remove_context_menu", lambda *a, **k: calls.append(("ctx",))
        )
        return calls

    @staticmethod
    def _write_conf(install_dir, all_users):
        install_dir.mkdir(parents=True, exist_ok=True)
        (install_dir / "PasteAsSymlinkWin.conf").write_text(
            f"[settings]\ntask = False\nallusers = {all_users}\n", encoding="utf-8"
        )

    def test_all_users_uninstall_relaunches_elevated(self, monkeypatch, tmp_path):
        install_dir = tmp_path / "pf" / "PasteAsSymlinkWin"
        self._write_conf(install_dir, "True")
        monkeypatch.setattr(installer, "is_admin", lambda: False)
        calls = self._recorder(monkeypatch)
        installer.run_uninstaller("PasteAsSymlinkWin", str(install_dir), False, quiet=True)
        # Only the elevation relaunch - no half-removal from the medium shell.
        assert calls == [("elevate", ("/uninstall", "/nogui"))]

    def test_user_uninstall_runs_directly(self, monkeypatch, tmp_path, capsys):
        install_dir = tmp_path / "PasteAsSymlinkWin"
        self._write_conf(install_dir, "False")
        monkeypatch.setattr(installer, "is_admin", lambda: False)
        calls = self._recorder(monkeypatch)
        installer.run_uninstaller("PasteAsSymlinkWin", str(install_dir), False, quiet=True)
        kinds = [c[0] for c in calls]
        assert "elevate" not in kinds
        assert "ctx" in kinds and "selfdel" in kinds
        assert ("task", "PasteAsSymlinkWin") in calls
        assert ("task", "mklinktool") in calls
        # Only this scope's entry is removed; a machine install's entry
        # must survive a per-user uninstall.
        assert calls.count(("entry", False)) == 1
        assert not any(c == ("entry", True) for c in calls)
        assert "Uninstallation complete!" in capsys.readouterr().out

    def test_config_delete_failure_does_not_abort(self, monkeypatch, tmp_path, capsys):
        install_dir = tmp_path / "PasteAsSymlinkWin"
        self._write_conf(install_dir, "False")
        monkeypatch.setattr(installer, "is_admin", lambda: False)

        class GrumpyConfig:
            def __init__(self, install_dir, basename):
                self.path = os.path.join(install_dir, "PasteAsSymlinkWin.conf")
                self.all_users = False
                self.task = False

            def load(self):
                return True

            def delete(self):
                raise PermissionError(13, "Access is denied")

        monkeypatch.setattr(installer, "Config", GrumpyConfig)
        calls = self._recorder(monkeypatch)
        installer.run_uninstaller("PasteAsSymlinkWin", str(install_dir), True, quiet=True)
        out = capsys.readouterr().out
        assert "Warning: could not remove" in out
        assert "Uninstallation complete!" in out
        kinds = [c[0] for c in calls]
        assert "task" in kinds and "ctx" in kinds and "selfdel" in kinds
