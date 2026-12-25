import copy
import json
from datetime import date

import pytest

from reefkit_launcher.core.catalog import (
    AppKind,
    AppStatus,
    CatalogError,
    CatalogStore,
    parse_catalog,
    remote_url_allowed,
    safe_relative_exe,
)
from tests.conftest import ROOT, SHIPPED_CATALOG_DATA


def app(data, app_id):
    return next(item for item in data["applications"] if item["id"] == app_id)


def test_shipped_catalogue_is_valid():
    catalog = parse_catalog(copy.deepcopy(SHIPPED_CATALOG_DATA))
    statuses = {entry.id: entry.status for entry in catalog.applications}
    assert statuses == {
        "shrimpit": AppStatus.AVAILABLE,
        "manta-layers": AppStatus.AVAILABLE,
        "narwhave": AppStatus.IN_DEVELOPMENT,
        "squidlink": AppStatus.IN_DEVELOPMENT,
        "coralpick": AppStatus.AVAILABLE,
        "octotap": AppStatus.IN_DEVELOPMENT,
        "jellytimer": AppStatus.IN_DEVELOPMENT,
        "reefkit-tools": AppStatus.AVAILABLE,
    }
    squidlink = catalog.get("squidlink")
    assert squidlink.published and not squidlink.public_downloads and squidlink.icon == "squidlink.png"
    assert squidlink.repository == "AoHaneX/squidlink"
    shrimpit = catalog.get("shrimpit")
    assert shrimpit.repository == "AoHaneX/Shrimp-it"
    assert shrimpit.assets.format("1.2.0").portable == "ShrimpIt-v1.2.0-win64.zip"
    assert shrimpit.installer.silent_arguments == ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER")


def test_every_status_is_shown_but_only_available_apps_download_publicly(catalog):
    assert {entry.id for entry in catalog.visible} == {
        "shrimpit",
        "manta-layers",
        "narwhave",
        "squidlink",
        "coralpick",
        "octotap",
        "jellytimer",
        "reefkit-tools",
        "future-app",
    }
    assert {entry.id for entry in catalog.visible if entry.public_downloads} == {
        "shrimpit",
        "manta-layers",
        "coralpick",
        "reefkit-tools",
    }
    narwhave, planned = catalog.get("narwhave"), catalog.get("future-app")
    assert narwhave.published and not narwhave.public_downloads  # install details kept for later
    assert not planned.published and planned.repository == "" and planned.icon is None


def test_icons_exist_in_launcher_assets():
    for entry in parse_catalog(copy.deepcopy(SHIPPED_CATALOG_DATA)).applications:
        if entry.published and not entry.is_tool:
            assert entry.icon is not None  # published apps show their official mascot (a tool has none: monogram)
        if entry.icon is not None:
            assert (ROOT / "src" / "reefkit_launcher" / "assets" / "apps" / entry.icon).is_file()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda a: a["distribution"].update(repository="Evil/Shrimp-it"), "non autorisé"),
        (lambda a: a["distribution"].update(repository="not a repo"), "propriétaire/dépôt"),
        (lambda a: a["executable"].update(relativePath="../evil.exe"), "relativePath"),
        (lambda a: a["executable"].update(relativePath="C:/Windows/evil.exe"), "relativePath"),
        (lambda a: a["assets"].update(portable="../ShrimpIt-v{version}-win64.zip"), "portable"),
        (lambda a: a["install"]["installer"].update(technology="nsis"), "inno-setup"),
        (lambda a: a.update(availableVersion="latest"), "availableVersion"),
        (lambda a: a.update(icon="../../x.png"), "icon"),
        (lambda a: a["install"].update(preferred="msi"), "preferred"),
        (lambda a: a.update(id="Shrimp It"), "id"),
        (lambda a: a["distribution"].update(channel="beta"), "channel"),
        (lambda a: a.pop("executable"), "champs manquants"),
        (lambda a: a["distribution"].update(repository="AoHaneX/.."), "propriétaire/dépôt"),
        (lambda a: a["install"]["installer"].update(silentArguments=["/VERYSILENT", "/DIR=C:\\x"]), "seulement"),
        # Another program's uninstall entry (here: a made-up AppId of a third-party app), never ours to remove.
        (
            lambda a: a["install"]["installer"].update(
                uninstallKey=r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{771FD6B0-FA20-440A-A002-3B3BAC16DC50}_is1"
            ),
            "uninstallKey",
        ),
        (
            lambda a: a["install"]["installer"].update(
                uninstallKey=r"HKCU\Software\Evil\{4EA00032-3707-4362-B2D3-699D21C4FA44}_is1"
            ),
            "uninstallKey",
        ),
    ],
)
def test_invalid_entries_are_rejected(catalog_data, change, message):
    change(app(catalog_data, "shrimpit"))
    with pytest.raises(CatalogError, match=message):
        parse_catalog(catalog_data)


def test_duplicate_ids_are_rejected(catalog_data):
    catalog_data["applications"].append(json.loads(json.dumps(catalog_data["applications"][0])))
    with pytest.raises(CatalogError, match="deux applications"):
        parse_catalog(catalog_data)


def test_unsupported_catalog_version(catalog_data):
    catalog_data["catalogVersion"] = 2
    with pytest.raises(CatalogError, match="catalogVersion"):
        parse_catalog(catalog_data)


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        ("App.exe", True),
        ("Dir/App.exe", True),
        ("../App.exe", False),
        ("Dir\\App.exe", False),
        ("/App.exe", False),
        ("C:App.exe", False),
        ("App.txt", False),
        ("Dir//App.exe", False),
    ],
)
def test_safe_relative_exe(path, ok):
    assert safe_relative_exe(path) is ok


def test_remote_url_allow_list():
    assert remote_url_allowed("https://raw.githubusercontent.com/AoHaneX/reefkit/main/catalog.json")
    assert not remote_url_allowed("https://raw.githubusercontent.com/Someone/reefkit/main/catalog.json")
    assert not remote_url_allowed("http://raw.githubusercontent.com/AoHaneX/reefkit/main/catalog.json")
    assert not remote_url_allowed("https://example.com/AoHaneX/catalog.json")


def _store(tmp_path, catalog_data, url="https://raw.githubusercontent.com/AoHaneX/reefkit/main/catalog.json"):
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps(catalog_data), encoding="utf-8")
    return CatalogStore(bundled, tmp_path / "cache", url, today=lambda: date(2099, 1, 1))


def test_remote_catalogue_is_validated_then_cached(tmp_path, catalog_data):
    store = _store(tmp_path, catalog_data)
    remote = json.loads(json.dumps(catalog_data))
    remote["updated"] = "2099-01-01"
    remote["applications"][0]["description"] = "Nouvelle description"
    adopted = store.refresh(lambda url: remote)
    assert adopted.source == "remote" and adopted.get("shrimpit").description == "Nouvelle description"
    # Offline afterwards: the cached copy wins over the older bundled one.
    assert store.load_offline().source == "cache"
    assert store.refresh(lambda url: (_ for _ in ()).throw(OSError("offline"))).updated == "2099-01-01"


def test_invalid_remote_catalogue_keeps_last_valid(tmp_path, catalog_data):
    store = _store(tmp_path, catalog_data)
    tampered = json.loads(json.dumps(catalog_data))
    tampered["updated"] = "2099-01-01"
    tampered["applications"][0]["distribution"]["repository"] = "Attacker/payload"
    result = store.refresh(lambda url: tampered)
    assert result.source == "bundled"
    assert result.get("shrimpit").repository == "AoHaneX/Shrimp-it"
    assert not store.cache_path.exists()


def test_remote_disabled_or_foreign_url_uses_bundled(tmp_path, catalog_data):
    calls = []
    assert _store(tmp_path, catalog_data, url=None).refresh(calls.append).source == "bundled"
    assert (
        _store(tmp_path, catalog_data, url="https://evil.example/catalog.json").refresh(calls.append).source
        == "bundled"
    )
    assert calls == []


def test_cached_remote_catalogue_is_dropped_when_the_url_is_turned_off(tmp_path, catalog_data):
    store = _store(tmp_path, catalog_data)
    remote = json.loads(json.dumps(catalog_data))
    remote["updated"] = "2099-01-01"
    assert store.refresh(lambda url: remote).source == "remote"
    assert store.load_offline().source == "cache"
    turned_off = CatalogStore(store.bundled_path, store.cache_path.parent, None)
    assert turned_off.load_offline().source == "bundled"
    other = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    assert CatalogStore(store.bundled_path, store.cache_path.parent, other).load_offline().source == "bundled"


def test_remote_catalogue_dated_in_the_future_is_refused(tmp_path, catalog_data):
    store = _store(tmp_path, catalog_data)
    store.today = lambda: date(2026, 11, 29)
    remote = json.loads(json.dumps(catalog_data))
    remote["updated"] = "9999-12-31"
    assert store.refresh(lambda url: remote).source == "bundled"
    assert not store.cache_path.exists()


def test_corrupted_cache_falls_back_to_bundled(tmp_path, catalog_data):
    store = _store(tmp_path, catalog_data)
    store.cache_path.parent.mkdir(parents=True)
    store.cache_path.write_text("{broken", encoding="utf-8")
    assert store.load_offline().source == "bundled"


def test_kind_defaults_to_app_and_the_tool_entry_is_a_published_portable(catalog):
    assert {entry.id for entry in catalog.applications if entry.is_tool} == {"reefkit-tools"}
    assert all(entry.kind is AppKind.APP for entry in catalog.applications if entry.id != "reefkit-tools")
    tools = catalog.get("reefkit-tools")
    assert tools.status is AppStatus.AVAILABLE and tools.published and tools.public_downloads
    assert tools.available_version == "1.2.0" and tools.icon == "reefkit-tools.png"
    assert tools.repository == "AoHaneX/ReefKit-Tools" and tools.executable_name == "reefkit-tools.exe"
    assert tools.install_types == ("portable",) and tools.installer is None and tools.assets.installer is None
    assert tools.assets.format("1.0.0").portable == "ReefKitTools-v1.0.0-win64.zip"
    assert tools.compatible_apps == ("shrimpit", "octotap", "coralpick")
    assert tools.user_data[0].path == "%LOCALAPPDATA%\\ReefKit\\Tools"


def test_kind_must_be_app_or_tool(catalog_data):
    app(catalog_data, "shrimpit")["kind"] = "service"
    with pytest.raises(CatalogError, match="kind"):
        parse_catalog(catalog_data)


@pytest.mark.parametrize("value", ["Shrimp It", 3, "shrimpit"])
def test_compatible_apps_are_ids_and_only_for_tools(catalog_data, value):
    app(catalog_data, "reefkit-tools")["compatibleApps"] = [value] if value != "shrimpit" else "shrimpit"
    with pytest.raises(CatalogError, match="compatibleApps"):
        parse_catalog(catalog_data)
    app(catalog_data, "reefkit-tools")["compatibleApps"] = ["shrimpit"]
    app(catalog_data, "reefkit-tools")["kind"] = "app"
    with pytest.raises(CatalogError, match="réservé aux entrées de type tool"):
        parse_catalog(catalog_data)


def test_flipping_the_tool_to_available_only_needs_a_version(catalog_data):
    entry = app(catalog_data, "reefkit-tools")
    entry.update(status="available", availableVersion="0.1.0")
    tools = parse_catalog(catalog_data).get("reefkit-tools")
    assert tools.public_downloads and tools.is_tool


def test_schema_accepts_the_shipped_catalogue_and_rejects_a_bad_kind():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((ROOT / "catalog.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    assert list(validator.iter_errors(SHIPPED_CATALOG_DATA)) == []
    broken = copy.deepcopy(SHIPPED_CATALOG_DATA)
    app(broken, "reefkit-tools")["kind"] = "service"
    assert list(validator.iter_errors(broken))
    broken = copy.deepcopy(SHIPPED_CATALOG_DATA)
    app(broken, "shrimpit")["compatibleApps"] = ["shrimpit"]  # only a tool may list compatible apps
    assert list(validator.iter_errors(broken))
