"""Tests for symlink operation helpers."""

import os

import src.symlink_ops as symlink_ops
from src.symlink_ops import (
    PROBE_PREFIX,
    PROBE_SUFFIX,
    create_write_probe,
    remove_probe_files,
    resolve_conflicts,
    verify_write_probe,
)


def test_create_write_probe_writable_dir(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    assert os.path.isfile(probe)
    name = os.path.basename(probe)
    assert name.startswith(PROBE_PREFIX)
    assert name.endswith(PROBE_SUFFIX)


def test_create_write_probe_missing_dir(tmp_path):
    assert create_write_probe(str(tmp_path / "missing")) is None


def test_create_write_probe_file_as_dir(tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("x")
    assert create_write_probe(str(f)) is None


def test_verify_valid_probe(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    assert verify_write_probe(str(tmp_path), probe) is True
    assert not os.path.exists(probe)


def test_verify_removes_probe(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    verify_write_probe(str(tmp_path), probe)
    assert not os.path.exists(probe)


def test_verify_probe_outside_dest_dir(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    probe = create_write_probe(str(other))
    assert probe is not None
    assert verify_write_probe(str(tmp_path), probe) is False
    assert os.path.exists(probe)


def test_verify_wrong_token(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    with open(probe, "w", encoding="utf-8") as f:
        f.write("not-the-token")
    assert verify_write_probe(str(tmp_path), probe) is False


def test_verify_wrong_name_shape(tmp_path):
    fake = tmp_path / "some_other_file.txt"
    fake.write_text("x")
    assert verify_write_probe(str(tmp_path), str(fake)) is False


def test_verify_missing_probe(tmp_path):
    probe = str(tmp_path / "missing_probe.tmp")
    assert verify_write_probe(str(tmp_path), probe) is False


def test_verify_no_probe_path(tmp_path):
    assert verify_write_probe(str(tmp_path), "") is False


def test_remove_probe_files_cleans_up(tmp_path):
    create_write_probe(str(tmp_path))
    create_write_probe(str(tmp_path))
    assert remove_probe_files(str(tmp_path)) == 2
    assert os.listdir(tmp_path) == []


def test_remove_probe_files_keeps_other_files(tmp_path):
    create_write_probe(str(tmp_path))
    (tmp_path / "normal.txt").write_text("x")
    assert remove_probe_files(str(tmp_path)) == 1
    assert os.listdir(tmp_path) == ["normal.txt"]


def test_resolve_conflicts_skips_without_interactive_desktop(monkeypatch):
    """Without an interactive terminal the run must never block on a
    prompt: conflicts resolve as skips."""
    monkeypatch.setattr(symlink_ops, "_interactive_terminal", lambda: False)
    items = [
        ("C:/src/a.txt", "C:/dest/a.txt", False),
        ("C:/src/b", "C:/dest/b", True),
    ]
    assert resolve_conflicts(items) == {
        "C:/dest/a.txt": "skip",
        "C:/dest/b": "skip",
    }


def test_resolve_conflicts_dialog_with_flag_and_desktop(monkeypatch):
    """/g routes allow_dialog=True; with an interactive desktop the GUI
    dialog runs (stubbed here)."""
    monkeypatch.setattr(symlink_ops, "_conflict_dialog_answerable", lambda: True)

    class _FakeDialog:
        def __init__(self, items):
            self.results = {"C:/dest/a.txt": "rename"}

    monkeypatch.setattr(symlink_ops, "ConflictDialog", _FakeDialog)
    items = [("C:/src/a.txt", "C:/dest/a.txt", False)]
    assert resolve_conflicts(items, allow_dialog=True) == {
        "C:/dest/a.txt": "rename"
    }


def test_resolve_conflicts_dialog_flag_without_desktop_skips(monkeypatch):
    """Asking for the GUI in a session without an interactive desktop
    must not hang: the conflicts resolve as skips."""
    monkeypatch.setattr(symlink_ops, "_conflict_dialog_answerable", lambda: False)
    items = [("C:/src/a.txt", "C:/dest/a.txt", False)]
    assert resolve_conflicts(items, allow_dialog=True) == {
        "C:/dest/a.txt": "skip"
    }


def test_resolve_conflicts_uses_terminal_menu_when_interactive(monkeypatch):
    monkeypatch.setattr(symlink_ops, "_interactive_terminal", lambda: True)
    monkeypatch.setattr(
        symlink_ops,
        "_terminal_menu",
        lambda items: {"C:/dest/a.txt": "rename"},
    )
    items = [("C:/src/a.txt", "C:/dest/a.txt", False)]
    assert resolve_conflicts(items) == {"C:/dest/a.txt": "rename"}


def test_terminal_menu_per_item_choices(monkeypatch):
    answers = iter(["o", "r", "s"])
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": next(answers)
    )
    items = [
        ("C:/src/a.txt", "C:/dest/a.txt", False),
        ("C:/src/b.txt", "C:/dest/b.txt", False),
        ("C:/src/c", "C:/dest/c", True),
    ]
    assert symlink_ops._terminal_menu(items) == {
        "C:/dest/a.txt": "overwrite",
        "C:/dest/b.txt": "rename",
        "C:/dest/c": "skip",
    }


def test_terminal_menu_skip_all_and_eof(monkeypatch):
    answers = iter(["a"])
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": next(answers)
    )
    items = [
        ("C:/src/a.txt", "C:/dest/a.txt", False),
        ("C:/src/b.txt", "C:/dest/b.txt", False),
    ]
    assert symlink_ops._terminal_menu(items) == {
        "C:/dest/a.txt": "skip",
        "C:/dest/b.txt": "skip",
    }

    # EOF (Ctrl+Z / closed stdin) resolves everything remaining as skip.
    def _eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", _eof)
    assert symlink_ops._terminal_menu(items) == {
        "C:/dest/a.txt": "skip",
        "C:/dest/b.txt": "skip",
    }


def test_terminal_menu_rename_all(monkeypatch):
    answers = iter(["n"])
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": next(answers)
    )
    items = [
        ("C:/src/a.txt", "C:/dest/a.txt", False),
        ("C:/src/b", "C:/dest/b", True),
    ]
    assert symlink_ops._terminal_menu(items) == {
        "C:/dest/a.txt": "rename",
        "C:/dest/b": "rename",
    }


def test_terminal_menu_rename_all_after_single_choice(monkeypatch):
    """A per-item choice can switch to rename-all partway through."""
    answers = iter(["o", "n"])
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": next(answers)
    )
    items = [
        ("C:/src/a.txt", "C:/dest/a.txt", False),
        ("C:/src/b.txt", "C:/dest/b.txt", False),
        ("C:/src/c.txt", "C:/dest/c.txt", False),
    ]
    assert symlink_ops._terminal_menu(items) == {
        "C:/dest/a.txt": "overwrite",
        "C:/dest/b.txt": "rename",
        "C:/dest/c.txt": "rename",
    }


def test_terminal_menu_accepts_slash_prefixed_answers(monkeypatch):
    """Flag muscle memory (/s) must not dead-end the prompt."""
    answers = iter(["/o", "/r", "/s", "/n", "/a"])
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": next(answers)
    )
    items = [
        ("C:/src/a.txt", "C:/dest/a.txt", False),
        ("C:/src/b.txt", "C:/dest/b.txt", False),
        ("C:/src/c.txt", "C:/dest/c.txt", False),
        ("C:/src/d.txt", "C:/dest/d.txt", False),
        ("C:/src/e.txt", "C:/dest/e.txt", False),
    ]
    assert symlink_ops._terminal_menu(items) == {
        "C:/dest/a.txt": "overwrite",
        "C:/dest/b.txt": "rename",
        "C:/dest/c.txt": "skip",
        "C:/dest/d.txt": "rename",
        "C:/dest/e.txt": "rename",
    }


def test_process_links_conflict_action_overwrite(tmp_path):
    """With a preselected conflict action the run never asks: the existing
    destination file is replaced."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("new")
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "a.txt").write_text("old")

    success, skipped = symlink_ops.process_links(
        [str(src / "a.txt")], [], str(dest), "/h", "", conflict_action="overwrite"
    )
    assert (success, skipped) == (1, 0)
    assert (dest / "a.txt").read_text() == "new"


def test_process_links_conflict_action_skip(tmp_path):
    """Preselected skip keeps the existing file and counts it as skipped."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("new")
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "a.txt").write_text("old")

    success, skipped = symlink_ops.process_links(
        [str(src / "a.txt")], [], str(dest), "/h", "", conflict_action="skip"
    )
    assert (success, skipped) == (0, 1)
    assert (dest / "a.txt").read_text() == "old"


def test_process_links_conflict_action_rename(tmp_path):
    """Preselected rename keeps the existing file and links a (-N) name."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("new")
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "a.txt").write_text("old")

    success, skipped = symlink_ops.process_links(
        [str(src / "a.txt")], [], str(dest), "/h", "", conflict_action="rename"
    )
    assert (success, skipped) == (1, 0)
    assert (dest / "a.txt").read_text() == "old"
    renamed = [p for p in dest.iterdir() if p.name != "a.txt"]
    assert len(renamed) == 1
    assert renamed[0].read_text() == "new"
