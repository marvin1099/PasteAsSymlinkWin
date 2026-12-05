"""Tests for the runtime-only tool dispatch (portable mode, setup delegation)."""

import os
import sys

import pytest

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


class TestInstallRelay:
    @staticmethod
    def _run(monkeypatch, tmp_path, argv, args_file=None):
        TestPortableMode._isolate(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", *argv])
        monkeypatch.setattr(
            mainmod.task_scheduler, "read_args_file", lambda b: args_file or []
        )
        monkeypatch.setattr(
            mainmod.task_scheduler, "delete_args_file", lambda b: None
        )
        launched = []
        monkeypatch.setattr(
            mainmod, "_launch_setup", lambda args: launched.append(args) or True
        )
        assert mainmod._main_impl() == 0
        return launched

    def test_i_forwards_question_mark_to_setup_help(self, monkeypatch, tmp_path):
        launched = self._run(monkeypatch, tmp_path, ["/i", "/?"])
        assert launched == [["/?"]]

    def test_i_forwards_repair_and_silent_flags(self, monkeypatch, tmp_path):
        launched = self._run(monkeypatch, tmp_path, ["/i", "/r"])
        assert launched == [["/r"]]
        launched = self._run(monkeypatch, tmp_path, ["/i", "/a"])
        assert launched == [["/a"]]

    def test_plain_i_opens_the_wizard(self, monkeypatch, tmp_path):
        launched = self._run(monkeypatch, tmp_path, ["/i"])
        assert launched == [[]]

    def test_relay_strips_tool_plumbing(self, monkeypatch, tmp_path):
        launched = self._run(
            monkeypatch, tmp_path, ["/i", "/writeback", "54321", "/restart"],
            args_file=["/probe:C:\\dest\\.probe"],
        )
        assert launched == [[]]

    def test_relay_forwards_relayed_task_args(self, monkeypatch, tmp_path):
        """An elevated child relaying /i args forwards them to the setup."""
        launched = self._run(
            monkeypatch, tmp_path, ["/taskwriteback", "54321"],
            args_file=["/i", "/u", "/n"],
        )
        # /u after /i wins the parse and takes the uninstall delegation,
        # which hands the setup the same /uninstall /nogui invocation.
        assert launched == [["/uninstall", "/nogui"]]

    def test_i_u_n_matches_the_uninstall_delegation(self, monkeypatch, tmp_path):
        """/i /u /n ends in the same setup call as /u /n."""
        launched = self._run(monkeypatch, tmp_path, ["/i", "/u", "/n"])
        assert launched == [["/uninstall", "/nogui"]]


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


class TestClipboardElevation:
    @staticmethod
    def _run(monkeypatch, tmp_path, cli_args, clipboard_sources):
        TestPortableMode._isolate(monkeypatch, tmp_path)
        config = mainmod.Config(str(tmp_path), mainmod.BASENAME)
        config.admin_file_opts = "/f"
        config.save()
        monkeypatch.setattr(sys, "argv", ["PasteAsSymlinkWin", *cli_args])
        monkeypatch.setattr(mainmod, "get_clipboard_paths", lambda: clipboard_sources)
        monkeypatch.setattr(mainmod, "is_admin", lambda: False)
        monkeypatch.setattr(mainmod, "create_write_probe", lambda dest: str(tmp_path / "probe"))
        monkeypatch.setattr(mainmod.task_scheduler, "delete_args_file", lambda name: None)
        monkeypatch.setattr(mainmod, "to_unc_path", lambda path: path)
        captured = []

        def fake_elevate(_basename, args, *, allow_task):
            captured.extend(args)
            raise SystemExit(0)

        monkeypatch.setattr(mainmod, "elevate", fake_elevate)
        with pytest.raises(SystemExit) as exc:
            mainmod._main_impl()
        assert exc.value.code == 0
        return captured

    def test_explorer_handoff_forwards_copied_file(self, monkeypatch, tmp_path):
        source = tmp_path / "source.txt"
        source.write_text("copied", encoding="utf-8")
        dest = tmp_path / "destination"
        dest.mkdir()

        args = self._run(
            monkeypatch, tmp_path, ["/f", "/j", "/gui", str(dest)], [str(source)]
        )

        assert args == [
            "/f", "/j", "/gui", "/n", str(source), str(dest), f"/probe:{tmp_path / 'probe'}",
        ]

    def test_force_clip_includes_both_explicit_and_copied_files(self, monkeypatch, tmp_path):
        explicit = tmp_path / "explicit.txt"
        copied = tmp_path / "copied.txt"
        explicit.write_text("explicit", encoding="utf-8")
        copied.write_text("copied", encoding="utf-8")
        dest = tmp_path / "destination"
        dest.mkdir()

        args = self._run(
            monkeypatch, tmp_path, ["/f", "/c", str(explicit), str(dest)], [str(copied)]
        )

        assert args == [
            "/f", "/n", str(explicit), str(copied), str(dest), f"/probe:{tmp_path / 'probe'}",
        ]


class TestConflictHandoff:
    @staticmethod
    def _setup(monkeypatch, tmp_path):
        """Parent with /gui, a conflicting source and the task-elevation path."""
        TestPortableMode._isolate(monkeypatch, tmp_path)
        config = mainmod.Config(str(tmp_path), mainmod.BASENAME)
        config.admin_file_opts = "/f"
        config.save()
        source = tmp_path / "dupe.txt"
        source.write_text("new", encoding="utf-8")
        dest = tmp_path / "destination"
        dest.mkdir()
        (dest / "dupe.txt").write_text("existing", encoding="utf-8")
        monkeypatch.setattr(
            sys, "argv", ["PasteAsSymlinkWin", "/f", "/j", "/gui", str(dest)]
        )
        monkeypatch.setattr(mainmod, "get_clipboard_paths", lambda: [str(source)])
        monkeypatch.setattr(mainmod, "is_admin", lambda: False)
        monkeypatch.setattr(mainmod, "create_write_probe", lambda d: str(tmp_path / "probe"))
        monkeypatch.setattr(mainmod.task_scheduler, "delete_args_file", lambda n: None)
        monkeypatch.setattr(mainmod, "to_unc_path", lambda p: p)
        monkeypatch.setattr(mainmod, "_conflict_dialog_answerable", lambda: True)
        captured = []

        def fake_elevate(_basename, args, *, allow_task):
            captured.extend(args)
            raise SystemExit(0)

        monkeypatch.setattr(mainmod, "elevate", fake_elevate)
        return dest, captured

    def test_parent_resolves_conflict_dialog_and_forwards_choice(
        self, monkeypatch, tmp_path
    ):
        dest, captured = self._setup(monkeypatch, tmp_path)
        asked = []

        class FakeDialog:
            def __init__(self, items):
                asked.extend(items)
                self.results = {str(dest / "dupe.txt"): "rename"}

        monkeypatch.setattr(mainmod, "ConflictDialog", FakeDialog)
        with pytest.raises(SystemExit):
            mainmod._main_impl()

        assert asked == [(str(tmp_path / "dupe.txt"), str(dest / "dupe.txt"), False)]
        assert f"/conflict:rename|{dest / 'dupe.txt'}" in captured

    def test_parent_without_gui_never_opens_conflict_dialog(
        self, monkeypatch, tmp_path
    ):
        dest, captured = self._setup(monkeypatch, tmp_path)
        monkeypatch.setattr(
            sys, "argv", ["PasteAsSymlinkWin", "/f", "/j", str(dest)]
        )
        opened = []
        monkeypatch.setattr(mainmod, "ConflictDialog", lambda items: opened.append(items))
        with pytest.raises(SystemExit):
            mainmod._main_impl()

        assert opened == []
        assert not any(a.startswith("/conflict:") for a in captured)

    def test_terminal_run_resolves_conflict_menu_before_uac(
        self, monkeypatch, tmp_path
    ):
        """A CLI terminal run asks in the terminal, then elevates with the choice."""
        dest, captured = self._setup(monkeypatch, tmp_path)
        monkeypatch.setattr(
            sys, "argv", ["PasteAsSymlinkWin", "/f", "/j", str(dest)]
        )
        monkeypatch.setattr(mainmod, "is_admin", lambda: False)
        monkeypatch.setattr(
            mainmod, "create_write_probe", lambda d: None
        )  # unwritable dest -> UAC path
        monkeypatch.setattr(mainmod, "_interactive_terminal", lambda: True)
        asked = []
        monkeypatch.setattr(
            mainmod,
            "_terminal_menu",
            lambda items: asked.extend(items)
            or {str(dest / "dupe.txt"): "overwrite"},
        )
        forced_uac = []
        monkeypatch.setattr(
            mainmod,
            "elevate_force_uac",
            lambda _b, args: forced_uac.extend(args) or (_ for _ in ()).throw(SystemExit(0)),
        )
        with pytest.raises(SystemExit):
            mainmod._main_impl()

        assert asked == [(str(tmp_path / "dupe.txt"), str(dest / "dupe.txt"), False)]
        assert f"/conflict:overwrite|{dest / 'dupe.txt'}" in forced_uac

    def test_preselected_conflict_action_never_asks_in_terminal(
        self, monkeypatch, tmp_path
    ):
        """/o /r /s are automation flags: the run never asks anywhere."""
        dest, captured = self._setup(monkeypatch, tmp_path)
        monkeypatch.setattr(
            sys, "argv", ["PasteAsSymlinkWin", "/f", "/j", "/s", str(dest)]
        )
        monkeypatch.setattr(mainmod, "is_admin", lambda: False)
        monkeypatch.setattr(mainmod, "_interactive_terminal", lambda: True)
        asked = []
        monkeypatch.setattr(mainmod, "_terminal_menu", lambda items: asked.append(items))
        opened = []
        monkeypatch.setattr(mainmod, "ConflictDialog", lambda items: opened.append(items))
        with pytest.raises(SystemExit):
            mainmod._main_impl()

        assert asked == [] and opened == []
        assert "/s" in captured
        assert not any(a.startswith("/conflict:") for a in captured)

    def test_child_applies_forwarded_conflict_resolutions(
        self, monkeypatch, tmp_path
    ):
        source = tmp_path / "dupe.txt"
        source.write_text("new", encoding="utf-8")
        dest = tmp_path / "destination"
        dest.mkdir()
        (dest / "dupe.txt").write_text("existing", encoding="utf-8")
        TestPortableMode._isolate(monkeypatch, tmp_path)
        config = mainmod.Config(str(tmp_path), mainmod.BASENAME)
        config.admin_file_opts = ""
        config.save()
        monkeypatch.setattr(
            sys,
            "argv",
            ["PasteAsSymlinkWin", f"/conflict:rename|{dest / 'dupe.txt'}"],
        )
        monkeypatch.setattr(
            mainmod.task_scheduler,
            "read_args_file",
            lambda b: [str(source), str(dest), "/probe:stub"],
        )
        monkeypatch.setattr(mainmod, "is_admin", lambda: True)
        monkeypatch.setattr(mainmod, "verify_write_probe", lambda d, p: True)
        monkeypatch.setattr(mainmod, "remove_probe_files", lambda p: None)
        monkeypatch.setattr(mainmod.task_scheduler, "delete_args_file", lambda n: None)
        monkeypatch.setattr(mainmod, "get_clipboard_paths", lambda: [])
        captured = {}
        monkeypatch.setattr(
            mainmod,
            "process_links",
            lambda *a, **k: captured.update(
                resolutions=k.get("resolutions"), allow_dialog=k.get("allow_dialog")
            )
            or (1, 0),
        )
        assert mainmod._main_impl() == 0
        assert captured["resolutions"] == {str(dest / "dupe.txt"): "rename"}
        assert captured["allow_dialog"] is False


class TestTaskChildDialogs:
    def test_task_child_never_shows_modal_error(self, monkeypatch, capsys):
        """A task child runs in another account's desktop; dialogs hang there."""
        import tkinter

        monkeypatch.setattr(mainmod.writeback, "task_child", lambda: True)

        def explode(*args, **kwargs):
            raise AssertionError("modal dialog opened in a task child")

        monkeypatch.setattr(tkinter.Tk, "withdraw", explode, raising=False)
        mainmod._show_error("No sources", "Clipboard is empty.")
        assert "No sources" in capsys.readouterr().out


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
