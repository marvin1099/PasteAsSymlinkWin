"""Tests for path resolution helpers."""

import ctypes
import os
import struct
from types import SimpleNamespace

import src.pathresolver as pathresolver
from src.pathresolver import is_network_path
from src.symlink_ops import _junction, _symlink


def test_unc_path_is_network():
    assert is_network_path(r"\\server\share\file.txt")
    assert is_network_path(r"\\server\share")
    assert is_network_path(r"\\?\UNC\server\share\file.txt")


def test_empty_path_is_not_network():
    assert not is_network_path("")
    assert not is_network_path(None)  # type: ignore[arg-type]


def test_driveless_path_is_not_network():
    assert not is_network_path("relative/file.txt")


def test_local_fixed_drive_is_not_network():
    local_path = os.path.abspath(__file__)
    drive, _tail = os.path.splitdrive(local_path)
    assert not is_network_path(local_path)
    assert not is_network_path("\\\\?\\" + local_path)
    assert not pathresolver._reparse_target_is_network(
        local_path, "\\\\?\\" + drive + "\\local\\target", depth=2
    )
    assert pathresolver._reparse_target_is_network(local_path, "\\\\?\\UNC\\server\\share", depth=2)


def test_junction_to_unc_share_is_network(tmp_path):
    """A local junction pointing at a share is network-backed."""
    alias = tmp_path / "alias"
    assert _junction(r"\\server\share\data", str(alias))
    assert is_network_path(str(alias))
    # The final component is ordinary/missing; an ancestor junction must
    # still be discovered without touching the offline share target.
    assert is_network_path(str(alias / "subdir" / "file.txt"))


def test_directory_symlink_to_unc_share_is_network(tmp_path):
    """A symlink with an absolute UNC target is network-backed."""
    link = tmp_path / "link"
    assert _symlink(r"\\server\share\data", str(link), is_dir=True)
    assert is_network_path(str(link))


def test_local_junction_chain_is_not_network(tmp_path):
    """Links that stay on local drives must not trip the network gate."""
    real = tmp_path / "real"
    real.mkdir()
    mid = tmp_path / "mid"
    end = tmp_path / "end"
    assert _junction(str(real), str(mid))
    assert _junction(str(mid), str(end))
    assert not is_network_path(str(end))


def test_plain_local_dir_is_not_network(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert not is_network_path(str(plain))


def test_missing_path_is_not_network(tmp_path):
    assert not is_network_path(str(tmp_path / "gone"))


def test_read_reparse_target_uses_maximum_buffer_for_long_targets(monkeypatch):
    """A valid target larger than the old 2 KiB buffer must still parse."""
    target = r"\??\UNC\server\share" + "".join("\\" + ("x" * 200) for _ in range(12))
    substitute = target.encode("utf-16-le")
    print_name = target.encode("utf-16-le")
    path_buffer = substitute + b"\x00\x00" + print_name + b"\x00\x00"
    mount_data = (
        struct.pack("<HHHH", 0, len(substitute), len(substitute) + 2, len(print_name)) + path_buffer
    )
    reparse_data = (
        struct.pack("<IHH", pathresolver._IO_REPARSE_TAG_MOUNT_POINT, len(mount_data), 0)
        + mount_data
    )
    assert len(reparse_data) > 2048

    def fake_lstat(_path):
        return SimpleNamespace(st_file_attributes=pathresolver._FILE_ATTRIBUTE_REPARSE_POINT)

    monkeypatch.setattr(pathresolver.os, "lstat", fake_lstat)
    monkeypatch.setattr(pathresolver._kernel32, "CreateFileW", lambda *_args: 1234)
    monkeypatch.setattr(pathresolver._kernel32, "CloseHandle", lambda *_args: 1)

    def fake_device_io_control(
        _handle, _control, _inbuf, _in_size, outbuf, out_size, returned, _overlapped
    ):
        assert out_size >= len(reparse_data)
        ctypes.memmove(outbuf, reparse_data, len(reparse_data))
        returned._obj.value = len(reparse_data)
        return 1

    monkeypatch.setattr(pathresolver._kernel32, "DeviceIoControl", fake_device_io_control)

    is_reparse, actual_target = pathresolver._read_reparse_target(r"C:\link")

    assert is_reparse
    assert actual_target == target
