import copy
import json

import pytest

from reefkit_launcher.core.catalog import (
    PORTFOLIO_BASE_URL,
    AppKind,
    AppStatus,
    CatalogError,
    parse_catalog,
    portfolio_url,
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
        "octotap": AppStatus.AVAILABLE,
        "jellytimer": AppStatus.AVAILABLE,
        "sardiping": AppStatus.AVAILABLE,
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
        "sardiping",
        "reefkit-tools",
        "future-app",
    }
    assert {entry.id for entry in catalog.visible if entry.public_downloads} == {
        "shrimpit",
        "manta-layers",
        "coralpick",
        "octotap",
        "jellytimer",
        "sardiping",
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


def test_kind_defaults_to_app_and_the_tool_entry_is_a_published_portable(catalog):
    assert {entry.id for entry in catalog.applications if entry.is_tool} == {"reefkit-tools"}
    assert all(entry.kind is AppKind.APP for entry in catalog.applications if entry.id != "reefkit-tools")
    tools = catalog.get("reefkit-tools")
    assert tools.status is AppStatus.AVAILABLE and tools.published and tools.public_downloads
    assert tools.available_version == "1.2.0" and tools.icon == "reefkit-tools.png"
    assert tools.repository == "AoHaneX/ReefKit-Tools" and tools.executable_name == "reefkit-tools.exe"
    assert tools.install_types == ("portable",) and tools.installer is None and tools.assets.installer is None
    assert tools.assets.format("1.0.0").portable == "ReefKitTools-v1.0.0-win64.zip"
    assert tools.compatible_apps == ("shrimpit", "octotap", "coralpick", "manta-layers", "jellytimer")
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


def test_revision_minimum_launcher_and_icons_are_parsed(catalog_data):
    shipped = parse_catalog(copy.deepcopy(SHIPPED_CATALOG_DATA))
    revision = shipped.revision + 1
    catalog_data.update(
        revision=revision, minLauncherVersion="1.4.0", icons={"a.png": {"sha256": "b" * 64, "size": 12}}
    )
    parsed = parse_catalog(catalog_data)
    assert parsed.revision == revision and parsed.minimum_launcher == "1.4.0" and parsed.icons["a.png"].size == 12
    assert parsed.is_newer_than(shipped)
    assert shipped.revision > 0  # the shipped copy carries the revision of the published catalogue it was taken from
    del catalog_data["revision"]
    assert parse_catalog(catalog_data).revision == 0  # an older catalogue has none


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("revision", -1),
        ("revision", True),
        ("minLauncherVersion", "latest"),
        ("icons", {"../evil.png": {"sha256": "0" * 64, "size": 1}}),
        ("icons", {"a.png": {"sha256": "0" * 64, "size": 0}}),
        ("icons", {"a.png": {"sha256": "ZZ", "size": 5}}),
    ],
)
def test_malformed_publication_fields_reject_the_catalogue(catalog_data, key, value):
    catalog_data[key] = value
    with pytest.raises(CatalogError, match=key):
        parse_catalog(catalog_data)


def test_portfolio_pages_of_the_shipped_catalogue():
    catalog = parse_catalog(copy.deepcopy(SHIPPED_CATALOG_DATA))
    pages = {entry.id: entry.portfolio_url for entry in catalog.applications}
    assert pages == {
        "shrimpit": f"{PORTFOLIO_BASE_URL}shrimpit.html",
        "manta-layers": f"{PORTFOLIO_BASE_URL}manta-layers.html",
        "narwhave": f"{PORTFOLIO_BASE_URL}reefkit.html",  # no dedicated page yet
        "squidlink": f"{PORTFOLIO_BASE_URL}reefkit.html",
        "coralpick": f"{PORTFOLIO_BASE_URL}coralpick.html",
        "octotap": f"{PORTFOLIO_BASE_URL}octotap.html",
        "jellytimer": f"{PORTFOLIO_BASE_URL}jellytimer.html",
        "sardiping": f"{PORTFOLIO_BASE_URL}sardiping.html",
        "reefkit-tools": f"{PORTFOLIO_BASE_URL}reefkit-tools.html",
    }
    assert PORTFOLIO_BASE_URL == "https://blue-shrimp.rainbowaohane.workers.dev/"


def test_portfolio_page_is_optional_for_older_catalogues(catalog_data):
    for entry in catalog_data["applications"]:
        entry.pop("portfolioPage", None)
    parsed = parse_catalog(catalog_data)
    assert all(entry.portfolio_page == "" and entry.portfolio_url == "" for entry in parsed.applications)


@pytest.mark.parametrize(
    "value",
    [
        "https://evil.example/octotap.html",
        "http://blue-shrimp.rainbowaohane.workers.dev/octotap.html",
        "//evil.example/octotap.html",
        "/octotap.html",
        "../octotap.html",
        "pages/octotap.html",
        "..\\octotap.html",
        "octotap.html?x=1",
        "octotap.html#top",
        "OctoTap.html",
        "octotap.htm",
        "octotap",
        "javascript:alert(1)",
        "file:///C:/Windows/System32/calc.exe",
        "data:text/html,<script>1</script>",
        "octotap.html ",
        "octotap.html\n",
        "",
        None,
        42,
        ["octotap.html"],
    ],
)
def test_unsafe_portfolio_pages_hide_the_link_without_rejecting_the_catalogue(catalog_data, value):
    assert portfolio_url(value) == ""
    app(catalog_data, "shrimpit")["portfolioPage"] = value
    parsed = parse_catalog(catalog_data)  # no crash, the other applications stay usable
    assert parsed.get("shrimpit").portfolio_url == ""
    assert parsed.get("manta-layers") is not None


def test_features_are_kept_capped_and_ignored_when_malformed(catalog_data):
    app(catalog_data, "shrimpit")["features"] = [f"Phrase {n}" for n in range(12)]
    app(catalog_data, "manta-layers")["features"] = "pas une liste"
    parsed = parse_catalog(catalog_data)
    assert parsed.get("shrimpit").features == tuple(f"Phrase {n}" for n in range(8))
    assert parsed.get("manta-layers").features == ()  # the catalogue stays usable, only the bubble disappears


def test_the_editorial_news_note_is_trimmed_and_ignored_when_unusable(catalog_data):
    app(catalog_data, "shrimpit")["news"] = "  Nouveau : export WebP  "
    app(catalog_data, "octotap")["news"] = "x" * 81
    app(catalog_data, "manta-layers")["news"] = ["pas une phrase"]
    parsed = parse_catalog(catalog_data)
    assert parsed.get("shrimpit").news == "Nouveau : export WebP"
    assert parsed.get("octotap").news == "" and parsed.get("manta-layers").news == ""  # never rejects the catalogue
    assert parsed.get("octotap") is not None and parsed.get("coralpick").news == ""  # absent: no note


@pytest.mark.parametrize("page", ["octotap.html", "manta-layers.html", "reefkit-tools.html", "a1.html"])
def test_portfolio_page_is_a_plain_file_name_on_the_one_base_address(page):
    assert portfolio_url(page) == PORTFOLIO_BASE_URL + page
