from dataclasses import replace

import pytest

from reefkit_launcher import LAUNCHER_REPOSITORY
from reefkit_launcher.core.downloader import IntegrityError
from reefkit_launcher.core.github import FetchResult, Offline, parse_release
from reefkit_launcher.core.installer import InstallError, InstallManager
from reefkit_launcher.core.self_update import UNINSTALL_KEY, find_update, prepare_update, windows
from reefkit_launcher.core.storage import StateStore
from tests.conftest import make_zip, release_payload, serve_release, sha


@pytest.fixture
def update_data(tmp_path, transport, monkeypatch):
    monkeypatch.setattr(windows, "read_registry_values", lambda _key: None)
    executable = tmp_path / "ReefKit-v1.0.2" / "ReefKit.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"old ReefKit")
    assets = {
        "ReefKit-v99.0.0-win64.zip": make_zip({"ReefKit.exe": b"new ReefKit", "_internal/lib.dll": b"dll"}),
        "ReefKit-v99.0.0-setup.exe": b"new Setup",
    }
    assets["SHA256SUMS.txt"] = "".join(f"{sha(data)}  {name}\n" for name, data in assets.items()).encode()
    payload = release_payload(LAUNCHER_REPOSITORY, "99.0.0", assets)
    serve_release(transport, payload, assets)
    fetched = FetchResult(parse_release(payload, LAUNCHER_REPOSITORY), False, 0)
    installer = InstallManager(
        tmp_path / "Apps", tmp_path / "Downloads", tmp_path / "Logs", transport, StateStore(tmp_path / "state.json")
    )
    return executable, fetched, installer


def test_portable_update_keeps_existing_copy_and_never_overwrites(update_data):
    executable, fetched, installer = update_data
    update = find_update(fetched, executable)
    prepared, arguments = prepare_update(update, installer, lambda _p: None, lambda: False)
    assert prepared == executable.parent.parent / "ReefKit-v99.0.0" / "ReefKit.exe"
    assert prepared.read_bytes() == b"new ReefKit"
    assert executable.read_bytes() == b"old ReefKit"
    assert arguments == ()
    with pytest.raises(InstallError, match="existe déjà"):
        prepare_update(update, installer, lambda _p: None, lambda: False)


def test_registered_install_prepares_setup_for_the_same_directory(update_data, monkeypatch):
    executable, fetched, installer = update_data
    registry = {f"HKCU\\{UNINSTALL_KEY}": {"InstallLocation": str(executable.parent)}}
    monkeypatch.setattr(windows, "read_registry_values", registry.get)
    update = find_update(fetched, executable)
    setup, arguments = prepare_update(update, installer, lambda _p: None, lambda: False)
    assert setup.read_bytes() == b"new Setup"
    assert arguments == ("/CURRENTUSER", "/NORESTART", f"/DIR={executable.parent}")
    other_copy = executable.parent.parent / "Portable" / "ReefKit.exe"
    assert find_update(fetched, other_copy).installer_scope is None


def test_unavailable_or_unsafe_release_cannot_be_offered(update_data):
    executable, fetched, _ = update_data
    release = fetched.release
    assert find_update(replace(fetched, error=Offline()), executable) is None
    assert find_update(replace(fetched, release=replace(release, prerelease=True)), executable) is None
    assert find_update(replace(fetched, release=replace(release, tag="v1.0.0", version="1.0.0")), executable) is None
    foreign = tuple(replace(asset, download_url="https://example.com/" + asset.name) for asset in release.assets)
    assert find_update(replace(fetched, release=replace(release, assets=foreign)), executable) is None


def test_hash_mismatch_leaves_the_portable_installation_intact(update_data):
    executable, fetched, installer = update_data
    update = find_update(fetched, executable)
    tampered = replace(update, asset=replace(update.asset, sha256="0" * 64))
    with pytest.raises(IntegrityError):
        prepare_update(tampered, installer, lambda _p: None, lambda: False)
    assert executable.read_bytes() == b"old ReefKit"
    assert not update.portable_target.exists()
