import pytest

from reefkit_launcher.core.downloader import (
    OWNER_MARKER,
    DownloadCancelled,
    Downloader,
    DownloadError,
    DownloadRequest,
    IntegrityError,
    NotEnoughSpace,
    claim_folder,
)
from reefkit_launcher.core.http import ForbiddenHost, NetworkError
from tests.conftest import response, sha

URL = "https://github.com/AoHaneX/Shrimp-it/releases/download/v1.1.0/ShrimpIt-v1.1.0-win64.zip"
DATA = bytes(range(256)) * 4096  # 1 MiB


def request(data=DATA, digest=True):
    return DownloadRequest(URL, "ShrimpIt-v1.1.0-win64.zip", len(data), sha(data) if digest else None)


def test_download_reports_progress_and_verifies(tmp_path, transport, no_sleep):
    transport.routes[URL] = response(200, DATA)
    seen = []
    path = Downloader(transport, tmp_path, no_sleep).download(request(), lambda d, t: seen.append((d, t)))
    assert path.read_bytes() == DATA
    assert seen[-1] == (len(DATA), len(DATA)) and len(seen) > 1
    assert not list(tmp_path.glob("*.part"))


def test_hash_mismatch_is_rejected_and_cleaned(tmp_path, transport, no_sleep):
    transport.routes[URL] = response(200, DATA)
    bad = DownloadRequest(URL, "ShrimpIt-v1.1.0-win64.zip", len(DATA), "0" * 64)
    with pytest.raises(IntegrityError):
        Downloader(transport, tmp_path, no_sleep).download(bad)
    assert list(tmp_path.iterdir()) == []


def test_size_mismatch_is_rejected(tmp_path, transport, no_sleep):
    transport.routes[URL] = response(200, DATA + b"extra")
    with pytest.raises(IntegrityError):
        Downloader(transport, tmp_path, no_sleep).download(request(digest=False))


def test_interrupted_download_resumes_with_range(tmp_path, transport, no_sleep):
    half = len(DATA) // 2

    def server(url, headers):
        if "Range" in headers:
            start = int(headers["Range"].split("=")[1].rstrip("-"))
            return response(206, DATA[start:])
        return response(200, DATA[:half])  # connection drops after half the file

    transport.routes[URL] = server
    path = Downloader(transport, tmp_path, no_sleep).download(request())
    assert path.read_bytes() == DATA
    assert transport.calls[1][1]["Range"] == f"bytes={half}-"


def test_server_ignoring_range_restarts_from_zero(tmp_path, transport, no_sleep):
    (tmp_path / "ShrimpIt-v1.1.0-win64.zip.part").write_bytes(b"garbage")
    transport.routes[URL] = response(200, DATA)
    assert Downloader(transport, tmp_path, no_sleep).download(request()).read_bytes() == DATA


def test_network_errors_retry_then_fail(tmp_path, transport, no_sleep):
    transport.routes[URL] = NetworkError("reset")
    with pytest.raises(DownloadError, match="interrompue"):
        Downloader(transport, tmp_path, no_sleep).download(request())
    assert len(transport.calls) == 3


def test_http_error_status(tmp_path, transport, no_sleep):
    transport.routes[URL] = response(404)
    with pytest.raises(DownloadError, match="404"):
        Downloader(transport, tmp_path, no_sleep).download(request())


def test_cancellation_removes_the_partial_file(tmp_path, transport, no_sleep):
    transport.routes[URL] = response(200, DATA)
    with pytest.raises(DownloadCancelled):
        Downloader(transport, tmp_path, no_sleep).download(request(), cancelled=lambda: True)
    assert list(tmp_path.iterdir()) == []


def test_only_github_hosts_are_allowed(tmp_path, transport, no_sleep):
    foreign = DownloadRequest("https://evil.example/x.zip", "x.zip", 1, None)
    with pytest.raises(ForbiddenHost):
        Downloader(transport, tmp_path, no_sleep).download(foreign)
    plain = DownloadRequest("http://github.com/AoHaneX/x/releases/download/v1.0.0/x.zip", "x.zip", 1, None)
    with pytest.raises(ForbiddenHost):
        Downloader(transport, tmp_path, no_sleep).download(plain)


def test_file_names_cannot_escape_the_download_folder(tmp_path, transport, no_sleep):
    with pytest.raises(DownloadError):
        Downloader(transport, tmp_path, no_sleep).download(DownloadRequest(URL, "../x.zip", 1, None))


def test_disk_space_is_checked(tmp_path, transport, no_sleep):
    huge = DownloadRequest(URL, "x.zip", 1 << 60, None)
    with pytest.raises(NotEnoughSpace):
        Downloader(transport, tmp_path, no_sleep).download(huge)


def test_clean_removes_leftovers(tmp_path, transport):
    claim_folder(tmp_path, trusted=False)  # new, empty folder: ReefKit's
    (tmp_path / "a.part").write_bytes(b"123")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b").write_bytes(b"45")
    assert Downloader(transport, tmp_path).clean() == 5
    assert [p.name for p in tmp_path.iterdir()] == [OWNER_MARKER]


def test_clean_never_empties_a_folder_reefkit_does_not_own(tmp_path, transport):
    user_downloads = tmp_path / "Downloads"  # e.g. REEFKIT_HOME pointing at the user's profile
    user_downloads.mkdir()
    (user_downloads / "photos.zip").write_bytes(b"precious")
    claim_folder(user_downloads, trusted=False)
    assert Downloader(transport, user_downloads).clean() == 0
    assert (user_downloads / "photos.zip").read_bytes() == b"precious"
    assert not (user_downloads / OWNER_MARKER).exists()


def test_the_real_profile_folder_is_claimed_even_with_leftovers(tmp_path, transport):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "old.zip.part").write_bytes(b"12")  # left by a version without the marker
    claim_folder(folder, trusted=True)
    assert Downloader(transport, folder).clean() == 2
