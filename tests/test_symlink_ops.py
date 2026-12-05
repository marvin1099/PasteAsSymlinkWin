"""Tests for symlink operation helpers."""

import os
import time

import src.symlink_ops as symlink_ops
from src.symlink_ops import (
    PROBE_PREFIX,
    PROBE_SUFFIX,
    STALE_PROBE_SECONDS,
    create_write_probe,
    probe_in_dest,
    remove_probe,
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


def test_create_write_probe_sweeps_stale_probes(tmp_path):
    """Probes left by dead processes are swept by the next run."""
    stale = tmp_path / f"{PROBE_PREFIX}deadbeefdeadbeef{PROBE_SUFFIX}"
    stale.write_text("deadbeefdeadbeef", encoding="utf-8")
    old_time = time.time() - 7200
    os.utime(stale, (old_time, old_time))
    fresh = tmp_path / f"{PROBE_PREFIX}cafebabecafebabe{PROBE_SUFFIX}"
    fresh.write_text("cafebabecafebabe", encoding="utf-8")

    probe = create_write_probe(str(tmp_path))

    assert probe is not None
    assert not stale.exists()
    assert fresh.exists()
    assert os.path.isfile(probe)


def test_create_write_probe_sets_hidden_attribute(tmp_path):
    """Probes are internal machinery; Explorer should not show them."""
    import stat as stat_module

    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    st = os.stat(probe)
    assert st.st_file_attributes & stat_module.FILE_ATTRIBUTE_HIDDEN


def test_create_write_probe_embeds_creator_pid(tmp_path):
    """The sweep needs the creator PID to tell live from crashed runs."""
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    name = os.path.basename(probe)
    inner = name[len(PROBE_PREFIX) : -len(PROBE_SUFFIX)]
    pid_part, sep, _token = inner.partition("_")
    assert sep
    assert int(pid_part) == os.getpid()


def test_check_delete_access_accepts_delete_on_the_target(monkeypatch, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("existing")
    calls = []

    def _open(path, access, flags):
        calls.append((path, access, flags))
        return True, 0

    monkeypatch.setattr(symlink_ops, "_try_open_access", _open)

    assert symlink_ops.check_delete_access(str(target)) is True
    assert calls == [
        (
            str(target),
            symlink_ops.DELETE_ACCESS,
            symlink_ops.FILE_FLAG_BACKUP_SEMANTICS | symlink_ops.FILE_FLAG_OPEN_REPARSE_POINT,
        )
    ]


def test_check_delete_access_accepts_delete_child_on_parent(monkeypatch, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("existing")
    calls = []

    def _open(path, access, flags):
        calls.append((path, access, flags))
        if access == symlink_ops.DELETE_ACCESS:
            return False, symlink_ops.ERROR_ACCESS_DENIED
        return True, 0

    monkeypatch.setattr(symlink_ops, "_try_open_access", _open)

    assert symlink_ops.check_delete_access(str(target)) is True
    assert calls[1] == (
        str(tmp_path),
        symlink_ops.FILE_DELETE_CHILD,
        symlink_ops.FILE_FLAG_BACKUP_SEMANTICS,
    )


def test_check_delete_access_reports_acl_denial(monkeypatch, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("existing")
    monkeypatch.setattr(
        symlink_ops,
        "_try_open_access",
        lambda *_args: (False, symlink_ops.ERROR_ACCESS_DENIED),
    )

    assert symlink_ops.check_delete_access(str(target)) is False


def test_check_delete_access_does_not_treat_sharing_violation_as_acl_denial(monkeypatch, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("existing")
    errors = iter([symlink_ops.ERROR_SHARING_VIOLATION, symlink_ops.ERROR_ACCESS_DENIED])
    monkeypatch.setattr(symlink_ops, "_try_open_access", lambda *_args: (False, next(errors)))

    assert symlink_ops.check_delete_access(str(target)) is None


def test_check_delete_access_missing_target_needs_no_delete_right(tmp_path):
    assert symlink_ops.check_delete_access(str(tmp_path / "gone.txt")) is True


def test_verify_valid_probe(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    assert verify_write_probe(str(tmp_path), probe) is True
    assert not os.path.exists(probe)


def test_verify_probe_normalizes_dot_segments_in_destination(tmp_path):
    parent = tmp_path / "parent"
    parent.mkdir()
    dest = tmp_path / "destination"
    dest.mkdir()
    dotted_dest = os.path.join(str(parent), "..", "destination")

    probe = create_write_probe(dotted_dest)

    assert probe is not None
    assert os.path.exists(probe)
    assert verify_write_probe(dotted_dest, probe) is True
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


def _unhide(path: str) -> None:
    """Clear the hidden attribute so the test can rewrite a probe's content."""
    import ctypes

    ctypes.windll.kernel32.SetFileAttributesW(path, 0)


def test_verify_wrong_token(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    _unhide(probe)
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


def _dead_pid_probe(dest) -> str:
    """Create a probe and rename it to a creator PID that is not running."""
    probe = create_write_probe(str(dest))
    assert probe is not None
    dead = os.path.join(str(dest), f"{PROBE_PREFIX}99999999_{os.urandom(4).hex()}{PROBE_SUFFIX}")
    os.rename(probe, dead)
    return dead


def test_remove_probe_files_cleans_up(tmp_path):
    first = create_write_probe(str(tmp_path))
    second = create_write_probe(str(tmp_path))
    assert first is not None and second is not None
    # Rename to unique dead-creator PIDs after both exist: create_write_probe
    # sweeps dead-pid probes immediately, so they cannot be accumulated.
    os.rename(first, os.path.join(str(tmp_path), f"{PROBE_PREFIX}99999998_a{PROBE_SUFFIX}"))
    os.rename(second, os.path.join(str(tmp_path), f"{PROBE_PREFIX}99999999_b{PROBE_SUFFIX}"))
    assert remove_probe_files(str(tmp_path)) == 2
    assert os.listdir(tmp_path) == []


def test_remove_probe_files_keeps_other_files(tmp_path):
    _dead_pid_probe(tmp_path)
    (tmp_path / "normal.txt").write_text("x")
    assert remove_probe_files(str(tmp_path)) == 1
    assert os.listdir(tmp_path) == ["normal.txt"]


def test_remove_probe_files_never_removes_a_live_probe(tmp_path):
    """The sweep cannot delete another invocation's live proof, whatever
    its age - a conflict dialog may hold its probe for over an hour."""
    live = create_write_probe(str(tmp_path))
    assert live is not None
    old_time = time.time() - 7200
    os.utime(live, (old_time, old_time))

    assert remove_probe_files(str(tmp_path), older_than=STALE_PROBE_SECONDS) == 0
    assert os.path.exists(live)


def test_remove_probe_files_removes_dead_pid_probe_immediately(tmp_path):
    """A probe whose creator is gone is swept on sight, without waiting
    for an age threshold."""
    dead = _dead_pid_probe(tmp_path)

    assert remove_probe_files(str(tmp_path), older_than=STALE_PROBE_SECONDS) == 1
    assert not os.path.exists(dead)


def test_remove_probe_files_age_rule_for_unparseable_names(tmp_path):
    """Probes without a parseable PID (old format) fall back to age."""
    fresh_legacy = tmp_path / f"{PROBE_PREFIX}cafebabecafebabe{PROBE_SUFFIX}"
    fresh_legacy.write_text("cafebabecafebabe", encoding="utf-8")
    old_legacy = tmp_path / f"{PROBE_PREFIX}deadbeefdeadbeef{PROBE_SUFFIX}"
    old_legacy.write_text("deadbeefdeadbeef", encoding="utf-8")
    old_time = time.time() - 7200
    os.utime(old_legacy, (old_time, old_time))

    removed = remove_probe_files(str(tmp_path), older_than=STALE_PROBE_SECONDS)

    assert removed == 1
    assert not old_legacy.exists()
    assert fresh_legacy.exists()


def test_remove_probe_removes_only_its_exact_path(tmp_path):
    first = create_write_probe(str(tmp_path))
    assert first is not None
    second = create_write_probe(str(tmp_path))
    assert second is not None

    assert remove_probe(first) is True

    assert not os.path.exists(first)
    assert os.path.exists(second)


def test_remove_probe_tolerates_missing_path(tmp_path):
    assert remove_probe(str(tmp_path / "gone.tmp")) is False
    assert remove_probe("") is False


def test_probe_in_dest_accepts_only_wellformed_probe_in_destination(tmp_path):
    probe = create_write_probe(str(tmp_path))
    assert probe is not None
    assert probe_in_dest(str(tmp_path), probe)
    # Wrong directory.
    other = tmp_path / "other"
    other.mkdir()
    assert not probe_in_dest(str(other), probe)
    # Probe-shaped name but outside the destination: forged argument.
    forged = tmp_path / "important.txt"
    forged.write_text("x")
    assert not probe_in_dest(str(tmp_path), str(forged))
    # Wrong shape.
    assert not probe_in_dest(str(tmp_path), str(tmp_path / "random.tmp"))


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
    assert resolve_conflicts(items, allow_dialog=True) == {"C:/dest/a.txt": "rename"}


def test_resolve_conflicts_dialog_flag_without_desktop_skips(monkeypatch):
    """Asking for the GUI in a session without an interactive desktop
    must not hang: the conflicts resolve as skips."""
    monkeypatch.setattr(symlink_ops, "_conflict_dialog_answerable", lambda: False)
    items = [("C:/src/a.txt", "C:/dest/a.txt", False)]
    assert resolve_conflicts(items, allow_dialog=True) == {"C:/dest/a.txt": "skip"}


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
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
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
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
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
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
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
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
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
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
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
