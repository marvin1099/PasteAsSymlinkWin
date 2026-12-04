"""Tests for the runtime-only tool dispatch (portable mode, setup delegation)."""

import os
import sys

from src import main as mainmod


class TestPortableMode:
    @staticmethod
    def _isolate(monkeypatch, tmp_path):
        """Tool dispatch must not see temp state from real installs/runs."""
        monkeypatch.setattr(mainmod, "get_install_dir", lambda: str(tmp_path))
        monkeypatch.setattr(mainmod.writeback, "child_args", lambda: None)
        monkeypatch.setattr(mainmod.task_scheduler, "read_args_file", lambda b: [])

    def test_without_config_runs_with_defaults(self, monkeypatch, tmp_path, capsys):
        self._isolate(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/noclip"])
        errors = []
        monkeypatch.setattr(
            mainmod, "_show_error", lambda title, msg: errors.append(title)
        )
        assert mainmod._main_impl() == 1
        # Reaches the normal "no destination" path without the wizard.
        assert errors == ["No destination path"]
        assert not (tmp_path / "PasteAsSymlinkWin.conf").exists()

    def test_no_config_never_writes_a_conf(self, monkeypatch, tmp_path, capsys):
        self._isolate(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin"])
        monkeypatch.setattr(mainmod, "_show_error", lambda title, msg: None)
        assert mainmod._main_impl() == 1
        assert list(tmp_path.iterdir()) == []


class TestSetupDelegation:
    def test_launch_setup_builds_command(self, monkeypatch, tmp_path):
        setup = tmp_path / "PasteAsSymlinkWin-setup.exe"
        setup.write_text("", encoding="utf-8")
        monkeypatch.setattr(mainmod, "_find_setup_exe", lambda d: str(setup))
        monkeypatch.setattr(
            mainmod.subprocess, "Popen", lambda cmd: captured.append(cmd)
        )
        captured = []
        assert mainmod._launch_setup(["/uninstall", "/nogui"]) is True
        assert captured == [[str(setup), "/uninstall", "/nogui"]]

    def test_launch_setup_without_args(self, monkeypatch, tmp_path):
        setup = tmp_path / "PasteAsSymlinkWin-setup.exe"
        setup.write_text("", encoding="utf-8")
        monkeypatch.setattr(mainmod, "_find_setup_exe", lambda d: str(setup))
        monkeypatch.setattr(
            mainmod.subprocess, "Popen", lambda cmd: captured.append(cmd)
        )
        captured = []
        assert mainmod._launch_setup([]) is True
        assert captured == [[str(setup)]]

    def test_launch_setup_missing_reports(self, monkeypatch, capsys):
        monkeypatch.setattr(mainmod, "_find_setup_exe", lambda d: None)
        assert mainmod._launch_setup([]) is False
        assert "not found" in capsys.readouterr().out

    def test_find_setup_exe_prefers_install_dir(
        self, monkeypatch, tmp_path
    ):
        install_dir = tmp_path / "inst"
        install_dir.mkdir()
        setup = install_dir / "PasteAsSymlinkWin-setup.exe"
        setup.write_text("", encoding="utf-8")
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no"))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "no"))
        monkeypatch.setattr(mainmod, "get_exe_path", lambda: str(tmp_path / "x.exe"))
        assert mainmod._find_setup_exe(str(install_dir)) == str(setup)

    def test_find_setup_exe_none_anywhere(self, monkeypatch, tmp_path):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no"))
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "no"))
        monkeypatch.setattr(mainmod, "get_exe_path", lambda: str(tmp_path / "x.exe"))
        assert mainmod._find_setup_exe(str(tmp_path)) is None


class TestConfigFlags:
    @staticmethod
    def _prep(monkeypatch, tmp_path):
        TestPortableMode._isolate(monkeypatch, tmp_path)
        conf = tmp_path / "PasteAsSymlinkWin.conf"
        conf.write_text("[settings]\n", encoding="utf-8")
        launched = []
        monkeypatch.setattr(
            mainmod, "_launch_setup", lambda args: launched.append(args) or True
        )
        return conf, launched

    def test_resetconfig_deletes_and_stops(self, monkeypatch, tmp_path, capsys):
        conf, launched = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/resetconfig"])
        assert mainmod._main_impl() == 0
        assert not conf.exists()
        assert launched == []
        assert "Config removed" in capsys.readouterr().out

    def test_reconfigure_deletes_and_launches_setup(self, monkeypatch, tmp_path):
        conf, launched = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/reconfigure"])
        assert mainmod._main_impl() == 0
        assert not conf.exists()
        assert launched == [[]]

    def test_single_letter_aliases_resetconfig_and_reconfigure(
        self, monkeypatch, tmp_path, capsys
    ):
        """/x and /y behave exactly like /resetconfig and /reconfigure."""
        conf, launched = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/x"])
        assert mainmod._main_impl() == 0
        assert not conf.exists()
        assert launched == []
        assert "Config removed" in capsys.readouterr().out

        conf2, launched2 = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/y"])
        assert mainmod._main_impl() == 0
        assert not conf2.exists()
        assert launched2 == [[]]

    def test_uninstall_flag_delegates_to_setup(self, monkeypatch, tmp_path):
        _conf, launched = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/uninstall", "/nogui"])
        assert mainmod._main_impl() == 0
        assert launched == [["/uninstall", "/nogui"]]

    def test_uninstall_single_letter_aliases(self, monkeypatch, tmp_path):
        """/u /n delegate like /uninstall /nogui."""
        _conf, launched = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/u", "/n"])
        assert mainmod._main_impl() == 0
        assert launched == [["/uninstall", "/nogui"]]

    def test_install_flag_delegates_to_setup_wizard(self, monkeypatch, tmp_path):
        _conf, launched = self._prep(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", "/install"])
        assert mainmod._main_impl() == 0
        assert launched == [[]]


class TestExplicitOperationFlags:
    @staticmethod
    def _run(monkeypatch, tmp_path, default_file, default_folder, cli_flag, source_is_dir):
        TestPortableMode._isolate(monkeypatch, tmp_path)
        config = mainmod.Config(str(tmp_path), mainmod.BASENAME)
        config.script_default_file_opts = default_file
        config.script_default_folder_opts = default_folder
        config.save()

        source = tmp_path / "source"
        if source_is_dir:
            source.mkdir()
        else:
            source.write_text("source", encoding="utf-8")
        dest = tmp_path / "dest"
        dest.mkdir()
        captured = {}
        monkeypatch.setattr(
            sys, "argv", ["PasteAsSymlinkWin", "/noclip", cli_flag, str(source), str(dest)]
        )
        monkeypatch.setattr(mainmod, "is_admin", lambda: True)
        monkeypatch.setattr(mainmod, "remove_probe_files", lambda path: None)
        monkeypatch.setattr(mainmod.task_scheduler, "delete_args_file", lambda name: None)
        monkeypatch.setattr(
            mainmod,
            "process_links",
            lambda *args, **kwargs: captured.update(
                file=args[3], folder=args[4], allow_dialog=kwargs.get("allow_dialog"),
                conflict_action=kwargs.get("conflict_action"),
            ) or (1, 0),
        )
        return mainmod._main_impl(), captured

    def test_directory_symlink_flag_overrides_junction_default(
        self, monkeypatch, tmp_path
    ):
        code, captured = self._run(
            monkeypatch, tmp_path, "/f", "/j", "/d", source_is_dir=True
        )
        assert code == 0
        assert captured["folder"] == "/d"

    def test_file_symlink_flag_overrides_hardlink_default(self, monkeypatch, tmp_path):
        code, captured = self._run(
            monkeypatch, tmp_path, "/h", "/j", "/f", source_is_dir=False
        )
        assert code == 0
        assert captured["file"] == ""


class TestProbeCleanup:
    """Probes must never stay behind, even on refused elevations."""

    @staticmethod
    def _isolate(monkeypatch, tmp_path, temp_args):
        TestPortableMode._isolate(monkeypatch, tmp_path)
        monkeypatch.setattr(mainmod.task_scheduler, "read_args_file", lambda b: temp_args)
        monkeypatch.setattr(mainmod.task_scheduler, "delete_args_file", lambda b: None)
        monkeypatch.setattr(mainmod, "is_admin", lambda: True)

    def test_elevated_verify_failure_removes_all_probes(self, monkeypatch, tmp_path):
        from src.symlink_ops import create_write_probe

        dest = tmp_path / "dest"
        dest.mkdir()
        src = tmp_path / "src"
        src.mkdir()
        # Probe from the parent process, tampered with so verification fails.
        probe = create_write_probe(str(dest))
        assert probe is not None
        with open(probe, "w", encoding="utf-8") as f:
            f.write("tampered")
        # Stale probe from an earlier crashed run.
        stale = create_write_probe(str(dest))
        assert stale is not None

        errors = []
        monkeypatch.setattr(mainmod, "_show_error", lambda t, m: errors.append(t))
        self._isolate(monkeypatch, tmp_path, [str(src), str(dest), f"/probe:{probe}"])
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin"])
        mainmod._main_impl()

        assert errors == ["Access denied"]
        assert not os.path.exists(probe)
        assert not os.path.exists(stale)

    def test_elevated_verified_probe_continues_without_leftovers(
        self, monkeypatch, tmp_path
    ):
        from src.symlink_ops import create_write_probe

        dest = tmp_path / "dest"
        dest.mkdir()
        src = tmp_path / "src"
        src.mkdir()
        probe = create_write_probe(str(dest))
        assert probe is not None

        monkeypatch.setattr(mainmod, "_show_error", lambda t, m: None)
        self._isolate(monkeypatch, tmp_path, [str(src), str(dest), f"/probe:{probe}"])
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin"])
        mainmod.process_links = lambda *a, **k: (0, 0)
        mainmod._main_impl()

        assert not os.path.exists(probe)
