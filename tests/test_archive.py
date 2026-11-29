import io
import stat
import zipfile

import pytest

from reefkit_launcher.core import archive
from tests.conftest import make_zip


def write(tmp_path, data: bytes):
    path = tmp_path / "package.zip"
    path.write_bytes(data)
    return path


def test_extracts_a_normal_archive(tmp_path):
    package = write(tmp_path, make_zip({"App.exe": b"MZ", "_internal/lib.dll": b"dll", "docs/": b""}))
    target = tmp_path / "out"
    archive.extract(package, target)
    assert (target / "App.exe").read_bytes() == b"MZ"
    assert (target / "_internal" / "lib.dll").is_file()


@pytest.mark.parametrize(
    "name", ["../evil.exe", "a/../../evil.exe", "/abs/evil.exe", "C:/evil.exe", "a//b.exe", "..\\evil.exe"]
)
def test_path_traversal_is_refused(tmp_path, name):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        handle.writestr("App.exe", b"MZ")
        handle.writestr(zipfile.ZipInfo(name), b"evil")
    package = write(tmp_path, buffer.getvalue())
    target = tmp_path / "out"
    with pytest.raises(archive.UnsafeArchive):
        archive.extract(package, target)
    assert not target.exists()  # nothing half-extracted is left behind
    assert not (tmp_path / "evil.exe").exists()


def test_symlinks_are_refused(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        handle.writestr(info, "C:/Windows")
    with pytest.raises(archive.UnsafeArchive, match="lien"):
        archive.extract(write(tmp_path, buffer.getvalue()), tmp_path / "out")


def test_duplicate_entries_are_refused(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        handle.writestr("App.exe", b"1")
        handle.writestr("app.EXE", b"2")
    with pytest.raises(archive.UnsafeArchive, match="double"):
        archive.extract(write(tmp_path, buffer.getvalue()), tmp_path / "out")


def test_oversized_archives_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "MAX_TOTAL_SIZE", 10)
    with pytest.raises(archive.UnsafeArchive, match="volumineuse"):
        archive.extract(write(tmp_path, make_zip({"App.exe": b"0123456789ABC"})), tmp_path / "out")


def test_cancellation_removes_partial_output(tmp_path):
    package = write(tmp_path, make_zip({"a.bin": b"1", "b.bin": b"2"}))
    with pytest.raises(InterruptedError):
        archive.extract(package, tmp_path / "out", cancelled=lambda: True)
    assert not (tmp_path / "out").exists()


def test_corrupted_zip_raises(tmp_path):
    with pytest.raises(zipfile.BadZipFile):
        archive.extract(write(tmp_path, b"not a zip"), tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "name",
    ["App.exe.", "App.exe ", "docs./readme.txt", "lib/data.bin:stream", "NUL", "con.txt", "sub/COM1.dll", "a?b", "a|b"],
)
def test_names_windows_would_alias_are_refused(tmp_path, name):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        handle.writestr("App.exe", b"MZ")
        handle.writestr(name, b"evil")
    target = tmp_path / "out"
    with pytest.raises(archive.UnsafeArchive):
        archive.extract(write(tmp_path, buffer.getvalue()), target)
    assert not target.exists()


@pytest.mark.parametrize("name", ["console.exe", "nullable/lib.dll", "com10.txt", "app.v2.exe"])
def test_names_close_to_reserved_ones_are_accepted(tmp_path, name):
    archive.extract(write(tmp_path, make_zip({name: b"ok"})), tmp_path / "out")
    assert (tmp_path / "out" / name).read_bytes() == b"ok"
