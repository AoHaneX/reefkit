"""Remote catalogue: signature, cache, ETag, anti-rollback, mascots and the order bundled < cache < remote. Offline."""

import base64
import copy
import hashlib
import json
import struct
import zlib
from datetime import date, timedelta

import pytest

from reefkit_launcher.core import ed25519, remote_catalog
from reefkit_launcher.core.remote_catalog import OFFICIAL_CATALOG_URL, CatalogSource, CatalogStore, source_for
from reefkit_launcher.core.storage import Settings
from tests.conftest import SHIPPED_CATALOG_DATA, FakeTransport, response

OFFICIAL = CatalogSource(OFFICIAL_CATALOG_URL, True)
ASSETS = OFFICIAL_CATALOG_URL.rsplit("/", 1)[0] + "/assets/apps/"
SEED, PUBLIC = ed25519.generate()
REAL_KEYS = dict(remote_catalog.TRUSTED_KEYS)  # before the tests replace them with a test key
NEW_APP = {
    "id": "new-app",
    "displayName": "New App",
    "description": "Inconnue du launcher embarqué.",
    "status": "planned",
    "developmentBuilds": False,
    "icon": "new-app.png",
}


def png(width: int = 8, height: int = 8, extra: bytes = b"") -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\x00" + b"\x00" * (width * 4) for _ in range(height)))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"") + extra


def signature_file(body: bytes, seed: bytes = SEED, key_id: str = "test") -> bytes:
    sig = base64.b64encode(ed25519.sign(seed, body)).decode()
    return json.dumps({"keyId": key_id, "algorithm": "ed25519", "signature": sig}).encode()


AFTER_SHIPPED = (date.fromisoformat(SHIPPED_CATALOG_DATA["updated"]) + timedelta(days=1)).isoformat()


def remote_data(catalog_data: dict, updated: str = AFTER_SHIPPED, revision: int = 1, apps=(), icons=None) -> dict:
    """A catalogue newer than the shipped one (a copy of the published one, with its date and revision)."""
    data = copy.deepcopy(catalog_data)
    data["updated"], data["revision"] = updated, revision
    data["applications"] += [copy.deepcopy(app) for app in apps]
    if icons:
        data["icons"] = {
            name: {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)} for name, raw in icons.items()
        }
    return data


def serve(
    transport: FakeTransport, data: dict, *, url: str = OFFICIAL_CATALOG_URL, etag: str = '"e1"', icons=None, sig=None
):
    """Publish ``data`` (signed unless ``sig`` is given); answers 304 to a matching ``If-None-Match``."""
    body = json.dumps(data).encode()
    transport.routes[url] = lambda _url, headers: (
        response(304) if headers.get("If-None-Match") == etag else response(200, body, {"ETag": etag})
    )
    transport.routes[url + ".sig"] = response(200, signature_file(body) if sig is None else sig)
    for name, raw in (icons or {}).items():
        transport.routes[ASSETS + name] = response(200, raw)
    return body


@pytest.fixture(autouse=True)
def trusted_key(monkeypatch):
    monkeypatch.setattr(remote_catalog, "TRUSTED_KEYS", {"test": PUBLIC.hex()})


@pytest.fixture
def store(tmp_path, catalog_data):
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps(catalog_data), encoding="utf-8")
    return CatalogStore(bundled, tmp_path / "cache", OFFICIAL, today=lambda: date(2099, 6, 1))


def cache_files(store) -> list[str]:
    return sorted(p.name for p in store.dir.rglob("*") if p.is_file()) if store.dir.exists() else []


# --- primitives ---------------------------------------------------------------------------------------


def test_ed25519_matches_the_rfc_8032_vectors():
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    public = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    signature = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    assert ed25519.public_key(seed) == public and ed25519.sign(seed, b"") == signature
    assert ed25519.verify(public, b"", signature)
    assert not ed25519.verify(public, b"x", signature)
    assert not ed25519.verify(public, b"", signature[:-1] + b"\x00")
    assert not ed25519.verify(public, b"", signature[:10]) and not ed25519.verify(b"short", b"", signature)
    second = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
    assert ed25519.public_key(second).hex() == "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
    assert ed25519.sign(second, b"\x72").hex().startswith("92a009a9f0d4cab8720e820b5f642540")


def test_every_embedded_key_is_a_valid_curve_point():
    assert REAL_KEYS and all(ed25519._decompress(bytes.fromhex(key)) for key in REAL_KEYS.values())


def test_source_is_official_by_default_and_a_custom_address_wins():
    assert source_for(True, "") == CatalogSource(OFFICIAL_CATALOG_URL, True)
    assert source_for(False, "") is None
    custom = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    assert source_for(True, custom) == CatalogSource(custom, False)
    assert source_for(False, custom) == CatalogSource(custom, False)


def test_png_check():
    assert remote_catalog.check_png(png()) is None
    assert remote_catalog.check_png(b"GIF89a" + b"\x00" * 40)
    assert remote_catalog.check_png(png(5000, 5000))
    assert remote_catalog.check_png(png(extra=b"\x00" * 600_000))


# --- first launch, adoption, cache ------------------------------------------------------------------------


def test_first_launch_with_internet_adopts_the_signed_catalogue_and_caches_it(store, transport, catalog_data):
    data = remote_data(catalog_data, apps=[NEW_APP])
    serve(transport, data)
    assert store.load_offline().source == "bundled"
    outcome = store.refresh(transport)
    assert outcome.refreshed and outcome.changed and outcome.error is None
    assert outcome.catalog.source == "remote" and outcome.catalog.get("new-app") is not None  # unknown to the bundle
    assert store.load_offline().source == "cache" and store.load_offline().revision == 1
    assert cache_files(store) == ["catalog.json", "meta.json"]


def test_first_launch_without_internet_uses_the_bundled_catalogue(store, transport):
    outcome = store.refresh(transport)  # no route: NetworkError
    assert outcome.catalog.source == "bundled" and not outcome.refreshed and outcome.error
    assert cache_files(store) == []


@pytest.mark.parametrize("status", [404, 500, 403])
def test_unavailable_remote_keeps_the_last_valid_copy(store, transport, catalog_data, status):
    serve(transport, remote_data(catalog_data, apps=[NEW_APP]))
    store.refresh(transport)
    transport.routes[OFFICIAL_CATALOG_URL] = response(status, b"nope")
    outcome = store.refresh(transport)
    assert outcome.catalog.source == "cache" and outcome.catalog.get("new-app") and not outcome.refreshed
    assert f"HTTP {status}" in outcome.error


@pytest.mark.parametrize("body", [b"{not json", b"[]", b'{"catalogVersion": 1}', b"\xff\xfe"])
def test_invalid_remote_catalogue_is_never_adopted(store, transport, body):
    transport.routes[OFFICIAL_CATALOG_URL] = response(200, body)
    transport.routes[OFFICIAL_CATALOG_URL + ".sig"] = response(200, signature_file(body))
    outcome = store.refresh(transport)
    assert outcome.catalog.source == "bundled" and outcome.error and cache_files(store) == []


def test_a_signed_catalogue_still_cannot_leave_the_allowed_owners(store, transport, catalog_data):
    data = remote_data(catalog_data)
    data["applications"][0]["distribution"]["repository"] = "Attacker/payload"
    serve(transport, data)
    assert store.refresh(transport).catalog.source == "bundled"


def test_oversized_catalogue_is_refused(store, transport, monkeypatch):
    monkeypatch.setattr(remote_catalog, "MAX_CATALOG_SIZE", 100)
    serve(transport, {"padding": "x" * 1000})
    assert "volumineux" in store.refresh(transport).error


# --- signature ----------------------------------------------------------------------------------------------


def _bad_signatures(body: bytes) -> dict[str, bytes]:
    other_seed, _ = ed25519.generate()
    good = json.loads(signature_file(body))
    return {
        "other key": signature_file(body, seed=other_seed),
        "unknown key id": signature_file(body, key_id="unknown"),
        "tampered body": signature_file(body + b" "),
        "garbage": b"not json",
        "bad base64": json.dumps({**good, "signature": "@@@"}).encode(),
        "wrong algorithm": json.dumps({**good, "algorithm": "rsa"}).encode(),
        "empty": b"",
    }


def test_an_invalid_signature_is_never_adopted(store, transport, catalog_data):
    data = remote_data(catalog_data, apps=[NEW_APP])
    body = json.dumps(data).encode()
    for label, sig in _bad_signatures(body).items():
        serve(transport, data, sig=sig)
        outcome = store.refresh(transport)
        assert outcome.catalog.source == "bundled" and outcome.error, label
        assert cache_files(store) == [], label


def test_a_missing_signature_is_refused(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data))
    transport.routes[OFFICIAL_CATALOG_URL + ".sig"] = response(404, b"")
    assert "HTTP 404" in store.refresh(transport).error


def test_a_custom_catalogue_needs_no_signature_but_the_same_validation(tmp_path, catalog_data, transport):
    url = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps(catalog_data), encoding="utf-8")
    custom = CatalogStore(bundled, tmp_path / "cache", CatalogSource(url, False), today=lambda: date(2099, 6, 1))
    serve(transport, remote_data(catalog_data, apps=[NEW_APP]), url=url)
    del transport.routes[url + ".sig"]
    assert custom.refresh(transport).catalog.get("new-app")
    foreign = CatalogStore(bundled, tmp_path / "cache2", CatalogSource("https://evil.example/c.json", False))
    assert foreign.refresh(transport).error == "adresse de catalogue non autorisée"


# --- cache ------------------------------------------------------------------------------------------------


def test_a_corrupted_cache_falls_back_to_the_bundled_catalogue(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data))
    store.refresh(transport)
    store.catalog_path.write_bytes(store.catalog_path.read_bytes() + b" ")  # altered: hash no longer matches
    assert store.load_offline().source == "bundled"
    store.catalog_path.write_text("{broken", encoding="utf-8")
    assert store.load_offline().source == "bundled"
    (store.dir / "meta.json").write_text("{broken", encoding="utf-8")
    assert store.load_offline().source == "bundled"


def test_a_corrupted_cache_is_repaired_by_the_next_refresh(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data))
    store.refresh(transport)
    store.catalog_path.write_text("{broken", encoding="utf-8")
    outcome = store.refresh(transport)  # no usable cache: no If-None-Match, a full answer
    assert outcome.catalog.source == "remote" and store.load_offline().source == "cache"


def test_cache_is_only_used_for_the_source_it_came_from(store, transport, catalog_data, tmp_path):
    serve(transport, remote_data(catalog_data))
    store.refresh(transport)
    assert store.load_offline().source == "cache"
    assert CatalogStore(store.bundled_path, tmp_path / "cache", None).load_offline().source == "bundled"  # turned off
    other = CatalogSource("https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json", False)
    assert CatalogStore(store.bundled_path, tmp_path / "cache", other).load_offline().source == "bundled"
    assert CatalogStore(store.bundled_path, tmp_path / "cache", OFFICIAL).load_offline().source == "cache"


def test_a_newer_bundled_catalogue_beats_an_older_cache(store, transport, catalog_data, tmp_path):
    serve(transport, remote_data(catalog_data))
    store.refresh(transport)
    newer = copy.deepcopy(catalog_data)
    newer["updated"] = "2027-02-01"
    store.bundled_path.write_text(json.dumps(newer), encoding="utf-8")  # a launcher update brought a newer one
    assert store.load_offline().source == "bundled"


def test_a_failed_cache_write_still_uses_the_valid_catalogue(store, transport, catalog_data, monkeypatch):
    serve(transport, remote_data(catalog_data))
    monkeypatch.setattr(remote_catalog.storage, "write_bytes_atomic", lambda *a: (_ for _ in ()).throw(OSError("full")))
    outcome = store.refresh(transport)
    assert outcome.catalog.source == "remote" and store.load_offline().source == "bundled"


# --- regression, dates, schema versions ------------------------------------------------------------------------


def test_an_older_catalogue_cannot_replace_a_newer_one(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data, updated="2099-02-01", revision=5))
    store.refresh(transport)
    for updated, revision in (("2099-01-31", 9), ("2099-02-01", 4)):
        serve(transport, remote_data(catalog_data, updated=updated, revision=revision), etag='"old"')
        outcome = store.refresh(transport)
        assert "plus ancien" in outcome.error and outcome.catalog.revision == 5
    serve(transport, remote_data(catalog_data, updated="2099-02-01", revision=5), etag='"same"')
    assert store.refresh(transport).refreshed  # the same one again is fine
    serve(transport, remote_data(catalog_data, updated="2099-02-01", revision=6), etag='"next"')
    assert store.refresh(transport).catalog.revision == 6


def test_a_remote_catalogue_older_than_the_bundled_one_is_ignored(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data, updated="2020-01-01"))
    assert "plus ancien" in store.refresh(transport).error


def test_a_catalogue_dated_in_the_future_is_refused(store, transport, catalog_data):
    store.today = lambda: date(2026, 12, 26)
    serve(transport, remote_data(catalog_data, updated="9999-12-31"))
    assert "futur" in store.refresh(transport).error


def test_unsupported_schema_or_launcher_requirement_keeps_the_current_catalogue(store, transport, catalog_data):
    future = remote_data(catalog_data)
    future["catalogVersion"] = 2
    serve(transport, future)
    assert "catalogVersion" in store.refresh(transport).error
    needs_more = remote_data(catalog_data)
    needs_more["minLauncherVersion"] = "9.0.0"
    serve(transport, needs_more, etag='"m"')
    assert "9.0.0" in store.refresh(transport).error
    store.launcher_version = "9.0.0"
    assert store.refresh(transport).catalog.source == "remote"


def test_unknown_fields_are_ignored_so_the_schema_can_grow(store, transport, catalog_data):
    data = remote_data(catalog_data)
    data["applications"][0]["someFutureField"] = {"anything": True}
    data["someFutureSection"] = 1
    serve(transport, data)
    assert store.refresh(transport).catalog.source == "remote"


# --- ETag ----------------------------------------------------------------------------------------------------


def test_etag_avoids_downloading_an_unchanged_catalogue(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data, apps=[NEW_APP]))
    store.refresh(transport)
    calls_before = len(transport.calls)
    outcome = store.refresh(transport)
    # the secrets and animations manifests are asked for on their own (see test_secrets.py, test_animations.py);
    # no signature or image for a 304
    manifests = ("/secrets.json", "/animations.json")
    second = [call for call in transport.calls[calls_before:] if not call[0].endswith(manifests)]
    assert [url for url, _ in second] == [OFFICIAL_CATALOG_URL]
    assert second[0][1]["If-None-Match"] == '"e1"'
    assert outcome.refreshed and not outcome.changed and outcome.catalog.source == "cache"


def test_etag_is_not_sent_without_a_usable_cache(store, transport, catalog_data):
    serve(transport, remote_data(catalog_data))
    store.refresh(transport)
    store.catalog_path.unlink()
    store.refresh(transport)
    first_after = [headers for url, headers in transport.calls if url == OFFICIAL_CATALOG_URL][1]
    assert "If-None-Match" not in first_after


# --- mascots ---------------------------------------------------------------------------------------------------


def test_a_new_application_arrives_with_its_own_mascot(store, transport, catalog_data):
    mascot = png()
    serve(
        transport,
        remote_data(catalog_data, apps=[NEW_APP], icons={"new-app.png": mascot}),
        icons={"new-app.png": mascot},
    )
    outcome = store.refresh(transport)
    assert outcome.changed and (store.icons_dir / "new-app.png").read_bytes() == mascot
    assert not list(store.dir.rglob("*.tmp"))
    again = store.refresh(transport)  # unchanged: nothing downloaded twice
    assert not again.changed
    assert [url for url, _ in transport.calls].count(ASSETS + "new-app.png") == 1


def test_a_new_mascot_for_an_existing_application_replaces_the_old_one(store, transport, catalog_data):
    old, new = png(8, 8), png(16, 16)
    serve(transport, remote_data(catalog_data, apps=[NEW_APP], icons={"new-app.png": old}), icons={"new-app.png": old})
    store.refresh(transport)
    serve(
        transport,
        remote_data(catalog_data, revision=2, apps=[NEW_APP], icons={"new-app.png": new}),
        etag='"e2"',
        icons={"new-app.png": new},
    )
    assert store.refresh(transport).changed and (store.icons_dir / "new-app.png").read_bytes() == new


@pytest.mark.parametrize(
    "served",
    [b"GIF89a" + b"\x00" * 50, png(5000, 5000), png(extra=b"\x00" * 600_000), b"", png(9, 9)],
    ids=["not-a-png", "too-large-dimensions", "too-heavy", "empty", "other-image-than-declared"],
)
def test_a_bad_mascot_is_skipped_without_losing_the_catalogue(store, transport, catalog_data, served):
    declared = png()
    serve(
        transport,
        remote_data(catalog_data, apps=[NEW_APP], icons={"new-app.png": declared}),
        icons={"new-app.png": served},
    )
    outcome = store.refresh(transport)
    assert outcome.catalog.get("new-app") and outcome.error is None  # the catalogue itself is fine
    assert not (store.icons_dir / "new-app.png").exists()  # the UI falls back to the bundled mascot, then the monogram


def test_a_mascot_that_is_not_declared_is_never_downloaded_and_old_ones_are_pruned(store, transport, catalog_data):
    mascot = png()
    serve(
        transport,
        remote_data(catalog_data, apps=[NEW_APP], icons={"new-app.png": mascot}),
        icons={"new-app.png": mascot},
    )
    store.refresh(transport)
    (store.icons_dir / "leftover.png").write_bytes(png())
    serve(transport, remote_data(catalog_data, revision=2, apps=[NEW_APP]), etag='"e2"')  # no icons table any more
    store.refresh(transport)
    assert list(store.icons_dir.glob("*.png")) == []
    assert ASSETS + "leftover.png" not in [url for url, _ in transport.calls]


def test_mascots_are_resumed_after_an_unchanged_answer(store, transport, catalog_data):
    mascot = png()
    serve(transport, remote_data(catalog_data, apps=[NEW_APP], icons={"new-app.png": mascot}))  # image unavailable
    store.refresh(transport)
    assert not (store.icons_dir / "new-app.png").exists()
    transport.routes[ASSETS + "new-app.png"] = response(200, mascot)
    outcome = store.refresh(transport)  # 304 for the catalogue, but the missing mascot is fetched now
    assert outcome.changed and (store.icons_dir / "new-app.png").read_bytes() == mascot


# --- settings migration --------------------------------------------------------------------------------------------


def test_settings_from_an_older_version_get_the_official_catalogue(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"check_updates_automatically": False, "close_to_tray": True}), encoding="utf-8")
    settings = Settings.load(path)
    assert settings.official_catalog is True and settings.catalog_last_refresh == ""
    assert settings.check_updates_automatically is False  # an explicit choice is kept
    assert source_for(settings.official_catalog, settings.remote_catalog_url).signed


def test_a_custom_catalogue_address_from_an_older_version_is_preserved(tmp_path):
    url = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"remote_catalog_url": url}), encoding="utf-8")
    settings = Settings.load(path)
    assert source_for(settings.official_catalog, settings.remote_catalog_url) == CatalogSource(url, False)


def five_new_mascots(transport, catalog_data):
    apps = [{**NEW_APP, "id": f"new-{i}", "icon": f"new-{i}.png"} for i in range(5)]
    mascots = {app["icon"]: png(8 + i, 8) for i, app in enumerate(apps)}  # five different images
    serve(transport, remote_data(catalog_data, apps=apps, icons=mascots), icons=mascots)
    return list(mascots)


def icon_requests(transport) -> list[str]:
    return [url for url, _ in transport.calls if url.startswith(ASSETS)]


def test_one_silent_mascot_does_not_stop_the_others_from_being_fetched(store, transport, catalog_data, monkeypatch):
    from reefkit_launcher.core.http import NetworkError

    monkeypatch.setattr(remote_catalog, "MAX_PARALLEL_REQUESTS", 1)  # one at a time: a deterministic order
    names = five_new_mascots(transport, catalog_data)
    transport.routes[ASSETS + names[0]] = NetworkError("connection reset")
    store.refresh(transport)
    assert len(icon_requests(transport)) == 5
    assert sorted(p.name for p in store.icons_dir.glob("*.png")) == sorted(names[1:])  # the bundled one stays for #1


def test_mascots_are_not_asked_for_once_nothing_answers(store, transport, catalog_data, monkeypatch):
    from reefkit_launcher.core.http import NetworkError

    monkeypatch.setattr(remote_catalog, "MAX_PARALLEL_REQUESTS", 1)
    names = five_new_mascots(transport, catalog_data)
    for name in names:
        transport.routes[ASSETS + name] = NetworkError("no network")
    store.refresh(transport)
    assert len(icon_requests(transport)) == 2  # two silent requests and no answer: the rest is not asked


def test_two_silent_mascots_do_not_stop_the_fetching_once_one_has_arrived(store, transport, catalog_data, monkeypatch):
    from reefkit_launcher.core.http import NetworkError

    monkeypatch.setattr(remote_catalog, "MAX_PARALLEL_REQUESTS", 1)
    names = five_new_mascots(transport, catalog_data)
    transport.routes[ASSETS + names[1]] = NetworkError("reset")
    transport.routes[ASSETS + names[2]] = NetworkError("reset")
    store.refresh(transport)
    assert len(icon_requests(transport)) == 5  # an answer was seen: the network is there
    assert sorted(p.name for p in store.icons_dir.glob("*.png")) == sorted([names[0], names[3], names[4]])
