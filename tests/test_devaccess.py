"""Developer access through a scripted GitHub CLI: session, permission, release choice, download, safety.

Scenario numbers refer to the brief: 1 no gh, 2 signed out, 3 no access, 4 access, 5 no release,
6 no installable file, 7 downloadable release, 8 interrupted download, 11 no secrets.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from reefkit_launcher.core.devaccess import (
    AccessDenied,
    ConfigError,
    DevAccessError,
    DevDownloadError,
    DevNetworkError,
    GhCliProvider,
    NoInstallableAsset,
    NoTestRelease,
    NotSignedIn,
    PrivateApp,
    SessionExpired,
    dev_version_from_tag,
    load_config,
    parse_config,
    select_release,
)
from reefkit_launcher.core.downloader import DownloadCancelled, IntegrityError
from reefkit_launcher.core.installer import Progress
from tests.conftest import sha
from tests.fakegh import BAD_CREDENTIALS, FakeGh, Repo, narwhave_zip, write_config

REPO = "AoHaneX/narwhave-tests"
CONFIG = {"narwhave": {"repository": REPO, "channel": "prerelease", "asset_pattern": "Narwhave-*-win64.zip"}}
ZIP_NAME = "Narwhave-v0.4.0-beta.1-win64.zip"


@pytest.fixture
def gh() -> FakeGh:
    return FakeGh()


def setup_release(gh: FakeGh, **options) -> bytes:
    data = narwhave_zip()
    gh.release(
        REPO, "v0.4.0-beta.1", {ZIP_NAME: data, "SHA256SUMS.txt": f"{sha(data)}  {ZIP_NAME}\n".encode()}, **options
    )
    return data


# --- configuration -----------------------------------------------------------------------------------------


def test_missing_configuration_means_public_mode(tmp_path):
    assert load_config(tmp_path / "developer.json") == {}


def test_configuration_is_parsed_and_validated():
    apps = parse_config({"version": 1, "private_apps": CONFIG})
    assert apps == {"narwhave": PrivateApp("narwhave", REPO, "prerelease", "Narwhave-*-win64.zip")}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"private_apps": {"narwhave": {"repository": REPO, "token": "x"}}}, "aucun jeton"),
        ({"private_apps": {"narwhave": {"repository": REPO}}, "github_token": "x"}, "aucun jeton"),
        ({"private_apps": {"narwhave": {"repository": "ghp_" + "a" * 36}}}, "aucun jeton"),
        ({"private_apps": {"narwhave": {"repository": "OWNER/PRIVATE_REPO"}}}, "OWNER"),
        ({"private_apps": {"narwhave": {"repository": "Someone/narwhave"}}}, "non autorisé"),
        ({"private_apps": {"narwhave": {"repository": REPO, "channel": "nightly"}}}, "channel"),
        ({"private_apps": {"narwhave": {"repository": REPO, "asset_pattern": "../evil.exe"}}}, "asset_pattern"),
        ({"private_apps": {"narwhave": {"repository": REPO, "asset_pattern": "*.tar.gz"}}}, "asset_pattern"),
        ({"private_apps": {"Bad Id": {"repository": REPO}}}, "identifiant"),
        ({"private_apps": {"narwhave": {"repository": REPO, "url": "https://x"}}}, "inconnus"),
        ({"version": 2, "private_apps": {}}, "version"),
    ],
)
def test_bad_configurations_are_refused(data, message):
    with pytest.raises(ConfigError) as caught:
        parse_config(data)
    assert message in caught.value.user_message
    assert "a" * 36 not in caught.value.user_message  # a secret value is never echoed


# --- scenario 1: no GitHub CLI -------------------------------------------------------------------------------


def test_scenario_1_without_github_cli(tmp_path):
    provider = GhCliProvider(which=lambda name: None, environ={})
    assert not provider.available()
    assert provider.session().state == "missing"
    assert provider.start_login() is False
    with pytest.raises(DevAccessError):
        provider.command("api", "user")


# --- scenarios 2 to 7 through DeveloperAccess.refresh ---------------------------------------------------------


def test_scenario_2_installed_but_signed_out(gh, tmp_path):
    gh.signed_in = False
    write_config(tmp_path, CONFIG)
    snapshot = gh.access(tmp_path).refresh(["narwhave"])
    assert snapshot.session.state == "signed-out"
    assert snapshot.granted("narwhave") is None
    assert not any(call[:2] == ["api", f"repos/{REPO}"] for call in gh.calls)  # no repository call at all


def test_expired_session_is_detected(gh, tmp_path):
    gh.expired = True
    write_config(tmp_path, CONFIG)
    assert gh.access(tmp_path).refresh(["narwhave"]).session.state == "expired"


def test_scenario_3_signed_in_without_access(gh, tmp_path):
    write_config(tmp_path, CONFIG)
    snapshot = gh.access(tmp_path).refresh(["narwhave"])  # repository unknown to this account: HTTP 404
    assert snapshot.session.signed_in
    assert snapshot.apps["narwhave"].access == "denied"
    assert snapshot.granted("narwhave") is None


def test_read_permission_false_is_no_access(gh, tmp_path):
    gh.repos[REPO] = Repo(pull=False)
    write_config(tmp_path, CONFIG)
    assert gh.access(tmp_path).refresh(["narwhave"]).apps["narwhave"].access == "denied"


def test_scenario_4_signed_in_with_access(gh, tmp_path):
    setup_release(gh)
    write_config(tmp_path, CONFIG)
    snapshot = gh.access(tmp_path).refresh(["narwhave", "shrimpit"])
    state = snapshot.granted("narwhave")
    assert state is not None and state.release.version == "0.4.0-beta.1"
    assert state.release.asset.name == ZIP_NAME and state.release.asset.kind == "portable"
    assert ["api", f"repos/{REPO}", "--jq", ".permissions.pull"] in gh.calls


def test_unknown_catalogue_ids_are_ignored(gh, tmp_path):
    setup_release(gh)
    write_config(tmp_path, {**CONFIG, "squid": {"repository": "AoHaneX/squid"}})
    assert set(gh.access(tmp_path).refresh(["narwhave"]).apps) == {"narwhave"}


def test_scenario_5_repository_without_release(gh, tmp_path):
    gh.repos[REPO] = Repo()
    write_config(tmp_path, CONFIG)
    state = gh.access(tmp_path).refresh(["narwhave"]).apps["narwhave"]
    assert state.access == "granted" and state.release is None
    assert state.problem == NoTestRelease.user_message


def test_scenario_6_release_without_compatible_installer(gh, tmp_path):
    gh.release(REPO, "v0.4.0-beta.1", {"notes.txt": b"x", "Narwhave-src.tar.gz": b"y"})
    write_config(tmp_path, CONFIG)
    state = gh.access(tmp_path).refresh(["narwhave"]).apps["narwhave"]
    assert state.access == "granted" and state.release is None and "aucun fichier Windows" in state.problem


def config(**changes) -> PrivateApp:
    return PrivateApp("narwhave", REPO, changes.get("channel", "prerelease"), changes.get("pattern", "*.zip"))


FAKE_DIGEST = "sha256:" + "a" * 64


def raw(tag, names, prerelease=True, draft=False):
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "assets": [
            {"id": index + 1, "name": name, "size": 10, "digest": FAKE_DIGEST} for index, name in enumerate(names)
        ],
    }


def test_release_choice_rules():
    releases = [
        raw("v0.5.0-rc.1", ["a.zip"], draft=True),  # drafts are never used
        raw("v0.4.0", ["b.zip"], prerelease=False),  # stable: ignored by the prerelease channel
        raw("v0.4.0-beta.2", ["c.zip"]),
        raw("v0.4.0-beta.10", ["d.zip"]),  # version order, not text order
        raw("nightly", ["e.zip"]),  # not a version tag
    ]
    assert select_release(releases, config()).asset.name == "d.zip"
    assert select_release(releases, config(channel="any")).asset.name == "b.zip"
    with pytest.raises(NoTestRelease):
        select_release([raw("v0.4.0", ["b.zip"], prerelease=False)], config())
    with pytest.raises(NoTestRelease):
        select_release([raw("v1.0.0-rc.1", ["a.zip"], draft=True)], config())
    with pytest.raises(NoInstallableAsset, match="Plusieurs"):
        select_release([raw("v0.4.0-rc.1", ["x.zip", "y.zip"])], config())
    with pytest.raises(NoInstallableAsset):
        select_release([raw("v0.4.0-rc.1", ["../evil.zip", "source code.tar.gz"])], config(pattern="*"))


@pytest.mark.parametrize(
    ("tag", "version"),
    [("v0.4.0-beta.1", "0.4.0-beta.1"), ("v1.2.3", "1.2.3"), ("v1.2", None), ("v1.2.3-../x", None), ("1.2.3", None)],
)
def test_dev_tags(tag, version):
    assert dev_version_from_tag(tag) == version


def progress_log():
    seen: list[Progress] = []
    return seen, seen.append


def test_scenario_7_private_release_is_downloaded_and_verified(gh, tmp_path):
    data = setup_release(gh)
    write_config(tmp_path, CONFIG)
    access = gh.access(tmp_path)
    app_config, release = access.prepare("narwhave")  # session, permission and release checked again
    seen, report = progress_log()
    path = access.fetcher(app_config, release)(
        _asset(data),
        report,
        lambda: False,
    )
    assert path.read_bytes() == data and path.parent == (tmp_path / "Downloads").resolve()
    assert any(step.stage == "download" and step.done == len(data) for step in seen)
    downloads = [call for call in gh.calls if call[1].startswith(f"repos/{REPO}/releases/assets/")]
    assert len(downloads) == 2  # SHA256SUMS.txt, then the package
    assert all(call[2:] == ["-H", "Accept: application/octet-stream"] for call in downloads)


def test_contradicting_checksums_refuse_the_package(gh, tmp_path):
    data = narwhave_zip()
    gh.release(REPO, "v0.4.0-beta.1", {ZIP_NAME: data, "SHA256SUMS.txt": f"{'0' * 64}  {ZIP_NAME}\n".encode()})
    write_config(tmp_path, CONFIG)
    access = gh.access(tmp_path)
    app_config, release = access.prepare("narwhave")
    with pytest.raises(IntegrityError, match="contradictoires"):
        access.fetcher(app_config, release)(_asset(data), lambda p: None, lambda: False)


def test_access_is_checked_again_before_download(gh, tmp_path):
    setup_release(gh)
    write_config(tmp_path, CONFIG)
    access = gh.access(tmp_path)
    assert access.refresh(["narwhave"]).granted("narwhave") is not None
    gh.repos[REPO].pull = False  # access revoked after the refresh
    with pytest.raises(AccessDenied):
        access.prepare("narwhave")
    gh.repos[REPO].pull = True
    gh.signed_in = False  # signed out after the refresh
    with pytest.raises(NotSignedIn):
        access.prepare("narwhave")


def _asset(data: bytes):
    from reefkit_launcher.core.github import AssetInfo

    return AssetInfo(ZIP_NAME, len(data), "", None)


# --- scenario 8: interrupted downloads ----------------------------------------------------------------------


def prepared(gh, tmp_path):
    data = narwhave_zip()
    gh.release(REPO, "v0.4.0-beta.1", {ZIP_NAME: data})
    write_config(tmp_path, CONFIG)
    access = gh.access(tmp_path)
    app_config, release = access.prepare("narwhave")
    return access.fetcher(app_config, release), data


def test_scenario_8_network_cut_during_download(gh, tmp_path):
    fetch, data = prepared(gh, tmp_path)
    gh.truncate, gh.download_code, gh.download_stderr = len(data) // 2, 1, "connection reset by peer"
    with pytest.raises(DevNetworkError):
        fetch(_asset(data), lambda p: None, lambda: False)
    assert not list((tmp_path / "Downloads").glob("*"))  # no partial file left


def test_scenario_8_stream_ending_early_is_incomplete(gh, tmp_path):
    fetch, data = prepared(gh, tmp_path)
    gh.truncate = 10
    with pytest.raises(DevDownloadError, match="incomplet"):
        fetch(_asset(data), lambda p: None, lambda: False)
    assert not list((tmp_path / "Downloads").glob("*"))


def test_scenario_8_cancelled_download_kills_github_cli(gh, tmp_path):
    fetch, data = prepared(gh, tmp_path)
    with pytest.raises(DownloadCancelled):
        fetch(_asset(data), lambda p: None, lambda: True)
    assert gh.processes[-1].killed
    assert not list((tmp_path / "Downloads").glob("*"))


# --- GitHub CLI safety --------------------------------------------------------------------------------------


@pytest.mark.parametrize("args", [("auth", "token"), ("auth", "refresh"), ("auth", "logout"), ("repo", "clone")])
def test_forbidden_github_cli_commands(gh, args):
    with pytest.raises(DevAccessError):
        gh.provider().command(*args)


def test_github_cli_runs_without_shell_and_without_debug(tmp_path):
    gh = FakeGh()
    provider = GhCliProvider(
        executable=Path("C:/fake/gh.exe"), run=gh.run, popen=gh.popen, environ={"GH_DEBUG": "api", "PATH": "x"}
    )
    provider.session()
    kwargs = gh.run_kwargs[0]
    assert "GH_DEBUG" not in kwargs["env"] and kwargs["env"]["GH_PROMPT_DISABLED"] == "1"
    assert all("token" not in arg for call in gh.calls for arg in call)


def test_errors_never_carry_github_cli_output():
    leaked = "gh: Bad credentials (HTTP 401) token gho_" + "x" * 36
    error = GhCliProvider.classify(leaked)
    assert isinstance(error, SessionExpired)
    assert "gho_" not in error.user_message and "gho_" not in str(error)


def test_logs_contain_no_secret_nor_cli_output(gh, tmp_path, caplog):
    gh.release(REPO, "v0.4.0-beta.1", {ZIP_NAME: narwhave_zip()})
    write_config(tmp_path, CONFIG)
    with caplog.at_level(logging.DEBUG):
        gh.access(tmp_path).refresh(["narwhave"])
    text = caplog.text
    assert "keyring" not in text and "Logged in" not in text and REPO not in text


def test_bad_credentials_during_refresh_end_the_session(gh, tmp_path):
    setup_release(gh)
    write_config(tmp_path, CONFIG)
    gh.signed_in = True
    original = gh.run

    def run(command, **kwargs):
        if command[1:3] == ["api", f"repos/{REPO}"]:
            import subprocess

            return subprocess.CompletedProcess(command, 1, "", BAD_CREDENTIALS)
        return original(command, **kwargs)

    gh.run = run
    snapshot = gh.access(tmp_path).refresh(["narwhave"])
    assert snapshot.session.state == "expired" and snapshot.granted("narwhave") is None


def test_scenario_8_cancel_stops_a_stalled_github_cli(gh, tmp_path):
    """gh sends nothing (stalled network): cancelling must kill it instead of waiting for data forever."""
    import threading
    import time

    fetch, data = prepared(gh, tmp_path)

    class StalledStream:
        def __init__(self) -> None:
            self.killed = threading.Event()

        def read1(self, size: int) -> bytes:
            self.killed.wait(10)  # blocks like a silent pipe until the process dies
            return b""

        def close(self) -> None:
            pass

    class StalledProcess:
        def __init__(self) -> None:
            self.stdout = StalledStream()
            self.returncode = None

        def kill(self) -> None:
            self.returncode = -9
            self.stdout.killed.set()

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    process = StalledProcess()
    gh.popen = lambda command, **kwargs: process
    access_fetch = gh.access(tmp_path)
    app_config, release = access_fetch.prepare("narwhave")
    fetch = access_fetch.fetcher(app_config, release)
    cancel_at = time.monotonic() + 0.3
    started = time.monotonic()
    with pytest.raises(DownloadCancelled):
        fetch(_asset(data), lambda p: None, lambda: time.monotonic() > cancel_at)
    assert time.monotonic() - started < 3
    assert process.returncode == -9
    assert not list((tmp_path / "Downloads").glob("*"))
