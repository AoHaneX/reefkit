"""Tests of validate_catalog.py: python -m pytest reefkit/tests"""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import validate_catalog as validator

from tests.conftest import PLANNED_APP

CATALOG = json.loads((Path(validator.__file__).parent / "catalog.json").read_text(encoding="utf-8"))
CATALOG["applications"].append(PLANNED_APP)  # synthetic planned app (no shipped one any more)


def errors(catalog) -> list[str]:
    report = validator.Report()
    validator.check_catalog(catalog, report)
    return report.errors


def app(catalog, app_id):
    return next(item for item in catalog["applications"] if item["id"] == app_id)


@pytest.fixture
def catalog():
    return copy.deepcopy(CATALOG)


def test_catalog_is_valid(catalog):
    assert errors(catalog) == []


def test_ids_executables_and_app_ids_are_unique(catalog):
    catalog["applications"].append(copy.deepcopy(catalog["applications"][0]))
    found = errors(catalog)
    assert any("id 'shrimpit'" in error for error in found)
    assert any("appId" in error for error in found)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda a: a["assets"].update(portable="ShrimpIt-{version}-Windows-Portable.zip"), "assets.portable"),
        (lambda a: a["assets"].update(installer="Other-v{version}-setup.exe"), "assets.installer"),
        (lambda a: a["executable"].update(relativePath="ShrimpIt/ShrimpIt.exe"), "racine"),
        (lambda a: a.update(tag="{version}"), "tag"),
        (lambda a: a["install"]["installer"].update(appId="{4ea00032-3707-4362-b2d3-699d21c4fa44}"), "appId"),
        (lambda a: a["install"].update(preferred="msi"), "preferred"),
        (lambda a: a.update(availableVersion="1.0"), "availableVersion"),
        (lambda a: a.update(availableVersion=None), "availableVersion"),
        (lambda a: a["compatibility"]["legacy"][0]["versions"].update(min="1.2.0"), "versions.min"),
        (lambda a: a["compatibility"]["legacy"][0].update(executableRelativePath="../x.exe"), "executableRelativePath"),
        (lambda a: a["compatibility"]["legacy"][0].update(integrity="checksums-file"), "checksums-file"),
        (lambda a: (a.update(availableVersion="1.0.0"), a["compatibility"].update(legacy=[])), "sans règle legacy"),
    ],
)
def test_rule_violations_are_reported(catalog, change, message):
    change(app(catalog, "shrimpit"))
    assert any(message in error for error in errors(catalog)), errors(catalog)


def test_status_replaces_the_old_public_flag(catalog):
    app(catalog, "narwhave")["distribution"]["public"] = False
    assert any("remplacés par status" in error for error in errors(catalog))


@pytest.mark.parametrize(
    ("app_id", "change", "message"),
    [
        ("future-app", lambda a: a.update(status="soon"), "status"),
        ("future-app", lambda a: a.update(install={"types": ["portable"], "preferred": "portable"}), "incomplet"),
        ("narwhave", lambda a: a.update(availableVersion="0.3.0"), "null tant que"),
        ("shrimpit", lambda a: a.update(availableVersion=None), "disponible doit avoir"),
        ("future-app", lambda a: a.update(developmentBuilds="yes"), "developmentBuilds"),
    ],
)
def test_status_rules(catalog, app_id, change, message):
    change(app(catalog, app_id))
    assert any(message in error for error in errors(catalog)), errors(catalog)


def test_overlapping_legacy_rules_are_reported(catalog):
    shrimpit = app(catalog, "shrimpit")
    shrimpit["compatibility"]["legacy"].append(copy.deepcopy(shrimpit["compatibility"]["legacy"][0]))
    assert any("chevauchent" in error for error in errors(catalog))


def test_launcher_resolution_prefers_the_convention_then_legacy_rules():
    manta = app(CATALOG, "manta-layers")
    legacy = {"MantaLayers-1.0.0-Windows-Portable.zip", "MantaLayers-1.0.0-Setup.exe", "SHA256SUMS.txt"}
    files, exe = validator.resolve_assets(manta, "1.0.0", legacy)
    assert files["portable"] == "MantaLayers-1.0.0-Windows-Portable.zip" and exe == "MantaLayers/MantaLayers.exe"
    standard = {"MantaLayers-v1.2.0-win64.zip", "MantaLayers-v1.2.0-setup.exe", "SHA256SUMS.txt"}
    files, exe = validator.resolve_assets(manta, "1.2.0", standard)
    assert files["installer"] == "MantaLayers-v1.2.0-setup.exe" and exe == "MantaLayers.exe"
    # A draft completed by the workflow holds both sets of names: the convention wins.
    shrimpit = app(CATALOG, "shrimpit")
    both = {"ShrimpIt-v1.1.0-Windows-Portable.zip", "ShrimpIt-v1.1.0-win64.zip", "SHA256SUMS.txt"}
    assert validator.resolve_assets(shrimpit, "1.1.0", both)[0]["portable"] == "ShrimpIt-v1.1.0-win64.zip"
    assert validator.resolve_assets(manta, "1.3.0", {"MantaLayers-1.3.0-Windows-Portable.zip"}) is None


def test_repository_cross_check_detects_a_changed_app_id(tmp_path):
    narwhave = app(CATALOG, "narwhave")
    packaging = tmp_path / "Narwhave" / "packaging"
    packaging.mkdir(parents=True)
    release = {
        "id": "narwhave",
        "appName": "Narwhave",
        "displayName": "Narwhave",
        "repository": "AoHaneX/narwhave",
        "executable": "Narwhave.exe",
        "installer": True,
    }
    (packaging / "release.json").write_text(json.dumps(release), encoding="utf-8")
    (packaging / "narwhave.iss").write_text("AppId={{00000000-0000-0000-0000-000000000000}\n", encoding="utf-8")
    report = validator.Report()
    validator.check_repositories({"applications": [narwhave]}, tmp_path, report)
    assert any("AppId" in error for error in report.errors)
    (packaging / "narwhave.iss").write_text(f"AppId={{{narwhave['install']['installer']['appId']}\n", encoding="utf-8")
    report = validator.Report()
    validator.check_repositories({"applications": [narwhave]}, tmp_path, report)
    assert report.errors == []


@pytest.mark.parametrize(
    ("app_id", "change", "message"),
    [
        ("reefkit-tools", lambda a: a.update(kind="service"), "kind"),
        ("reefkit-tools", lambda a: a.update(compatibleApps=["Shrimp It"]), "compatibleApps"),
        ("shrimpit", lambda a: a.update(compatibleApps=["octotap"]), "réservé aux entrées de type tool"),
        ("shrimpit", lambda a: a.update(portfolioPage="https://evil.example/x.html"), "portfolioPage"),
        ("shrimpit", lambda a: a.update(portfolioPage="../x.html"), "portfolioPage"),
        ("shrimpit", lambda a: a.update(portfolioPage="/x.html"), "portfolioPage"),
        ("shrimpit", lambda a: a.update(portfolioPage="javascript:alert(1)"), "portfolioPage"),
        ("shrimpit", lambda a: a.update(portfolioPage="X.html"), "portfolioPage"),
        ("shrimpit", lambda a: a.update(portfolioPage=7), "portfolioPage"),
        ("shrimpit", lambda a: a.update(features="une phrase"), "features"),
        ("shrimpit", lambda a: a.update(features=["ok", ""]), "features"),
        ("shrimpit", lambda a: a.update(features=["x"] * 9), "features"),
        ("shrimpit", lambda a: a.update(features=["x" * 161]), "features"),
        ("shrimpit", lambda a: a.update(news="x" * 81), "news"),
        ("shrimpit", lambda a: a.update(news=["Nouveau"]), "news"),
    ],
)
def test_kind_rules(catalog, app_id, change, message):
    change(app(catalog, app_id))
    assert any(message in error for error in errors(catalog)), errors(catalog)


def test_tool_repository_outside_the_repos_folder_is_not_reported(tmp_path):
    tools = app(CATALOG, "reefkit-tools")
    report = validator.Report()
    validator.check_repositories({"applications": [tools]}, tmp_path, report)
    assert report.errors == [] and report.warnings == []
    report = validator.Report()
    validator.check_repositories({"applications": [{**tools, "kind": "app"}]}, tmp_path, report)
    assert report.warnings  # an application, unlike a tool, is expected under the folder


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda c: c.update(revision=-1), "revision"),
        (lambda c: c.update(revision="3"), "revision"),
        (lambda c: c.update(minLauncherVersion="2"), "minLauncherVersion"),
        (lambda c: c.update(icons=[]), "icons"),
        (lambda c: c.update(icons={"Bad Name.png": {"sha256": "0" * 64, "size": 10}}), "icons"),
        (lambda c: c.update(icons={"ok.png": {"sha256": "XYZ", "size": 10}}), "icons"),
        (lambda c: c.update(icons={"ok.png": {"sha256": "0" * 64, "size": 10**9}}), "icons"),
    ],
)
def test_publication_fields_are_checked(catalog, change, message):
    change(catalog)
    assert any(message in error for error in errors(catalog))


def test_publication_fields_are_accepted_when_well_formed(catalog):
    catalog.update(revision=4, minLauncherVersion="1.4.0", icons={"ok.png": {"sha256": "a" * 64, "size": 10}})
    assert errors(catalog) == []


def test_validator_and_launcher_agree_on_what_a_portfolio_page_is():
    from reefkit_launcher.core import catalog as launcher_catalog

    assert validator.PORTFOLIO_PAGE.pattern == launcher_catalog._PORTFOLIO_PAGE.pattern


def test_portfolio_page_is_optional_and_checked_by_the_schema(catalog):
    for entry in catalog["applications"]:
        entry.pop("portfolioPage", None)
    assert errors(catalog) == []
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((Path(validator.__file__).parent / "catalog.schema.json").read_text(encoding="utf-8"))
    app(catalog, "shrimpit")["portfolioPage"] = "shrimpit.html"
    jsonschema.validate(catalog, schema)
    app(catalog, "shrimpit")["portfolioPage"] = "https://evil.example/x.html"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(catalog, schema)
