import pytest

from reefkit_launcher.core.github import (
    API,
    GitHubClient,
    InvalidResponse,
    Offline,
    RateLimited,
    ReleaseNotFound,
    ServerError,
    parse_release,
    pick_release,
)
from reefkit_launcher.core.http import NetworkError
from tests.conftest import release_payload, response

REPO = "AoHaneX/Shrimp-it"
LATEST = f"{API}/repos/{REPO}/releases/latest"


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def client(tmp_path, transport, clock=None):
    return GitHubClient(transport, tmp_path, clock or Clock())


def test_parse_release_extracts_the_useful_fields():
    payload = release_payload(REPO, "1.1.0", {"ShrimpIt-v1.1.0-win64.zip": b"zip", "SHA256SUMS.txt": b"x"})
    release = parse_release(payload, REPO)
    assert release.version == "1.1.0" and release.tag == "v1.1.0"
    asset = release.asset("ShrimpIt-v1.1.0-win64.zip")
    assert asset.size == 3 and len(asset.sha256) == 64
    assert asset.download_url.startswith("https://github.com/AoHaneX/Shrimp-it/releases/download/")


def test_parse_release_rejects_drafts_bad_tags_and_foreign_urls():
    payload = release_payload(REPO, "1.0.0", {"a.zip": b"1"})
    with pytest.raises(InvalidResponse):
        parse_release({**payload, "draft": True}, REPO)
    with pytest.raises(InvalidResponse):
        parse_release({**payload, "tag_name": "latest"}, REPO)
    payload["assets"][0]["browser_download_url"] = "https://evil.example/a.zip"
    assert parse_release(payload, REPO).assets == ()
    with pytest.raises(InvalidResponse):
        parse_release("not an object", REPO)
    with pytest.raises(InvalidResponse):
        parse_release({"assets": []}, REPO)


def test_missing_digest_is_tolerated():
    payload = release_payload(REPO, "1.0.0", {"a.zip": b"1"}, digest=False)
    assert parse_release(payload, REPO).assets[0].sha256 is None


def test_fetch_caches_and_uses_etag(tmp_path, transport):
    payload = release_payload(REPO, "1.1.0", {"ShrimpIt-v1.1.0-win64.zip": b"zip"})
    transport.routes[LATEST] = [response(200, payload, {"ETag": '"abc"'}), response(304)]
    gh = client(tmp_path, transport)
    first = gh.fetch_latest(REPO)
    assert first.release.version == "1.1.0" and not first.from_cache
    second = gh.fetch_latest(REPO)
    assert second.release.version == "1.1.0" and second.from_cache
    assert transport.calls[1][1]["If-None-Match"] == '"abc"'
    assert "Authorization" not in transport.calls[0][1]


def test_plain_403_does_not_pause_the_other_repositories(tmp_path, transport):
    other = f"{API}/repos/AoHaneX/manta-layers/releases/latest"
    clock = Clock()
    headers = {"X-RateLimit-Remaining": "55", "X-RateLimit-Reset": str(int(clock.now) + 3000)}
    transport.routes[LATEST] = response(403, {"message": "Forbidden"}, headers)
    transport.routes[other] = response(200, release_payload("AoHaneX/manta-layers", "1.0.1", {"a.zip": b"1"}))
    gh = client(tmp_path, transport, clock)
    first = gh.fetch_latest(REPO)
    assert first.error is not None and not isinstance(first.error, RateLimited)
    second = gh.fetch_latest("AoHaneX/manta-layers")
    assert second.error is None and second.release.version == "1.0.1"
    assert len(transport.calls) == 2


def test_offline_returns_the_cached_release(tmp_path, transport):
    payload = release_payload(REPO, "1.1.0", {"ShrimpIt-v1.1.0-win64.zip": b"zip"})
    transport.routes[LATEST] = [response(200, payload), NetworkError("dns")]
    gh = client(tmp_path, transport)
    gh.fetch_latest(REPO)
    result = gh.fetch_latest(REPO)
    assert result.release.version == "1.1.0" and result.from_cache and isinstance(result.error, Offline)


def test_offline_without_cache(tmp_path, transport):
    transport.routes[LATEST] = NetworkError("dns")
    result = client(tmp_path, transport).fetch_latest(REPO)
    assert result.release is None and isinstance(result.error, Offline)


def test_404_means_no_published_release(tmp_path, transport):
    transport.routes[LATEST] = response(404, {"message": "Not Found"})
    result = client(tmp_path, transport).fetch_latest(REPO)
    assert result.release is None and isinstance(result.error, ReleaseNotFound)


def test_rate_limit_blocks_further_requests_until_reset(tmp_path, transport):
    clock = Clock()
    headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(clock.now + 600))}
    transport.routes[LATEST] = response(403, {"message": "rate limit"}, headers)
    gh = client(tmp_path, transport, clock)
    assert isinstance(gh.fetch_latest(REPO).error, RateLimited)
    assert isinstance(gh.fetch_latest(REPO).error, RateLimited)
    assert len(transport.calls) == 1  # the second call never hit the network
    clock.now += 601
    transport.routes[LATEST] = response(200, release_payload(REPO, "1.1.0", {}))
    assert gh.fetch_latest(REPO).release.version == "1.1.0"


def test_429_with_retry_after(tmp_path, transport):
    transport.routes[LATEST] = response(429, b"", {"Retry-After": "30"})
    assert isinstance(client(tmp_path, transport).fetch_latest(REPO).error, RateLimited)


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_errors(tmp_path, transport, status):
    transport.routes[LATEST] = response(status)
    assert isinstance(client(tmp_path, transport).fetch_latest(REPO).error, ServerError)


def test_malformed_json_is_an_invalid_response(tmp_path, transport):
    transport.routes[LATEST] = response(200, b"<html>")
    assert isinstance(client(tmp_path, transport).fetch_latest(REPO).error, InvalidResponse)


def test_prerelease_is_ignored_on_the_stable_channel(tmp_path, transport):
    transport.routes[LATEST] = response(200, release_payload(REPO, "2.0.0", {}, prerelease=True))
    assert client(tmp_path, transport).fetch_latest(REPO).release is None


def test_beta_channel_picks_the_highest_version():
    releases = [
        release_payload(REPO, "1.9.0", {}),
        release_payload(REPO, "1.10.0", {}, prerelease=True),
        release_payload(REPO, "2.0.0", {}, draft=True),
    ]
    assert pick_release(releases, REPO).version == "1.10.0"


def test_a_cache_that_cannot_be_written_does_not_fail_the_check(tmp_path, transport, monkeypatch):
    from reefkit_launcher.core import storage

    def locked(path, data):
        raise PermissionError("cache locked")

    monkeypatch.setattr(storage, "write_json_atomic", locked)
    payload = release_payload(REPO, "1.1.0", {"ShrimpIt-v1.1.0-win64.zip": b"zip"})
    transport.routes[LATEST] = response(200, payload)
    result = client(tmp_path, transport).fetch_latest(REPO)
    assert result.error is None and result.release.version == "1.1.0"


def test_an_oversized_api_answer_is_refused(tmp_path, transport, monkeypatch):
    from reefkit_launcher.core import github

    monkeypatch.setattr(github, "MAX_API_RESPONSE", 10)
    transport.routes[LATEST] = response(200, b'{"tag_name": "v1.1.0", "padding": "' + b"x" * 50 + b'"}')
    assert isinstance(client(tmp_path, transport).fetch_latest(REPO).error, InvalidResponse)


def test_a_gzip_answer_is_read_and_the_request_asks_for_it(tmp_path, transport):
    import gzip
    import json

    payload = release_payload(REPO, "1.1.0", {"a.zip": b"zip", "SHA256SUMS.txt": b"x"})
    packed = gzip.compress(json.dumps(payload).encode())
    transport.routes[LATEST] = response(200, packed, {"Content-Encoding": "gzip"})
    result = client(tmp_path, transport).fetch_latest(REPO)
    assert result.error is None and result.release.version == "1.1.0"
    assert transport.calls[0][1]["Accept-Encoding"] == "gzip"


def test_a_gzip_bomb_or_a_broken_gzip_is_refused_like_any_bad_answer(tmp_path, transport):
    import gzip

    from reefkit_launcher.core import github

    bomb = gzip.compress(b"0" * (github.MAX_API_RESPONSE + 10))  # tiny on the wire, huge once unpacked
    assert len(bomb) < github.MAX_API_RESPONSE
    for body in (bomb, b"not gzip at all"):
        transport.routes[LATEST] = response(200, body, {"Content-Encoding": "gzip"})
        result = client(tmp_path, transport).fetch_latest(REPO)
        assert isinstance(result.error, InvalidResponse) and result.release is None
