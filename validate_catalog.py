"""Validate the ReefKit Launcher catalogue (catalog.json). Standard library only, Python 3.11+.

    python validate_catalog.py                       structure and consistency rules
    python validate_catalog.py --repos ../apps       + each application repository (release.json, AppId)
    python validate_catalog.py --online              + GitHub: the releases and their files exist

Exit code 0 when the catalogue is valid, 1 otherwise. ``--online`` only checks available applications
(their repositories are public); GITHUB_TOKEN (or GH_TOKEN) is read when set, to raise GitHub's rate limit.
When the optional ``jsonschema`` package is installed, catalog.schema.json is applied as well.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
GUID = re.compile(r"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
PORTFOLIO_PAGE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*\.html$")  # mirror of core/catalog.py; tests check it
MAX_FEATURES, MAX_FEATURE_LENGTH = 8, 160  # same
MAX_NEWS_LENGTH = 80  # same
REPOSITORY = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"]
ALLOWED_OWNERS = ("AoHaneX",)  # mirror of core/catalog.py ALLOWED_OWNERS; tests check they match
STATUSES = ("available", "in-development", "planned")
KINDS = ("app", "tool")
PUBLICATION = (
    "distribution",
    "availableVersion",
    "platform",
    "tag",
    "assets",
    "executable",
    "install",
    "userData",
    "requirements",
    "compatibility",
)


def version_key(version: str) -> tuple[int, int, int]:
    return tuple(int(part) for part in version.split("."))


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, where: str, message: str) -> None:
        self.errors.append(f"{where}: {message}")

    def warn(self, where: str, message: str) -> None:
        self.warnings.append(f"{where}: {message}")


def relative_exe_ok(path: object) -> bool:
    return (
        isinstance(path, str)
        and path.lower().endswith(".exe")
        and not path.startswith("/")
        and "\\" not in path
        and ":" not in path
        and ".." not in path.split("/")
    )


def check_application(app: dict, report: Report) -> None:
    where = f"applications[{app.get('id', '?')}]"
    missing = [key for key in ("id", "displayName", "status") if key not in app]
    if missing:
        report.error(where, f"champs manquants : {', '.join(missing)}")
        return
    if not re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", app["id"]):
        report.error(where, "id : minuscules, chiffres et tirets (ex. manta-layers)")
    if not app["displayName"]:
        report.error(where, "displayName vide")
    status = app["status"]
    if status not in STATUSES:
        report.error(where, f"status : {', '.join(STATUSES)}")
        return
    if not isinstance(app.get("developmentBuilds", False), bool):
        report.error(where, "developmentBuilds : true ou false")
    if app.get("kind", "app") not in KINDS:
        report.error(where, f"kind : {', '.join(KINDS)}")
    if "portfolioPage" in app and not (
        isinstance(app["portfolioPage"], str) and PORTFOLIO_PAGE.fullmatch(app["portfolioPage"])
    ):
        report.error(
            where, "portfolioPage : nom de fichier .html en minuscules (ex. octotap.html), sans chemin ni adresse"
        )
    features = app.get("features", [])
    if not (
        isinstance(features, list)
        and len(features) <= MAX_FEATURES
        and all(isinstance(item, str) and 0 < len(item) <= MAX_FEATURE_LENGTH for item in features)
    ):
        report.error(where, f"features : au plus {MAX_FEATURES} phrases de {MAX_FEATURE_LENGTH} caractères")
    news = app.get("news", "")
    if not (isinstance(news, str) and len(news.strip()) <= MAX_NEWS_LENGTH):
        report.error(where, f"news : une phrase de {MAX_NEWS_LENGTH} caractères au plus")
    compatible = app.get("compatibleApps", [])
    if not isinstance(compatible, list) or not all(
        isinstance(item, str) and re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", item) for item in compatible
    ):
        report.error(where, "compatibleApps : liste d'identifiants d'applications")
    elif compatible and app.get("kind", "app") != "tool":
        report.error(where, "compatibleApps est réservé aux entrées de type tool")
    present = [key for key in PUBLICATION if key in app]
    if not present and status != "available":
        return  # planned or in development, without publication details yet
    missing = [key for key in PUBLICATION if key not in app]
    if missing:
        report.error(where, f"bloc de publication incomplet, champs manquants : {', '.join(missing)}")
        return

    distribution = app["distribution"]
    if distribution.get("provider") != "github-releases":
        report.error(where, "distribution.provider doit valoir github-releases")
    for key in ("repository", "publicRepository"):
        if key in distribution and not REPOSITORY.match(str(distribution[key])):
            report.error(where, f"distribution.{key} doit être de la forme propriétaire/dépôt")
    # Same rules as the launcher (core/catalog.py): otherwise a catalogue passing CI could not be loaded.
    owner = str(distribution.get("repository", "")).split("/")[0]
    if owner not in ALLOWED_OWNERS:
        report.error(
            where, f"distribution.repository : propriétaire {owner!r} non autorisé ({', '.join(ALLOWED_OWNERS)})"
        )
    if distribution.get("channel", "latest") != "latest":
        report.error(where, "distribution.channel doit valoir latest")
    if "public" in distribution or "privateReason" in distribution:
        report.error(where, "distribution.public et privateReason sont remplacés par status")

    available = app["availableVersion"]
    if available is not None and not VERSION.match(str(available)):
        report.error(where, f"availableVersion {available!r} : MAJOR.MINOR.PATCH ou null")
    if available is None and status == "available":
        report.error(where, "une application disponible doit avoir une availableVersion")
    if available is not None and status != "available":
        report.error(where, "availableVersion reste null tant que l'application n'est pas disponible")
    if app["platform"] != {**app["platform"], "os": "windows", "arch": "x64"}:
        report.error(where, "plateforme : windows x64 seulement (convention 1)")
    if app["tag"] != "v{version}":
        report.error(where, "tag doit valoir v{version}")

    assets, executable = app["assets"], app["executable"]
    match = re.fullmatch(r"([A-Za-z][A-Za-z0-9]*)-v\{version\}-win64\.zip", str(assets.get("portable")))
    if not match:
        report.error(where, "assets.portable doit valoir <AppName>-v{version}-win64.zip")
    elif assets.get("installer") not in (None, f"{match.group(1)}-v{{version}}-setup.exe"):
        report.error(where, f"assets.installer doit valoir {match.group(1)}-v{{version}}-setup.exe ou null")
    if assets.get("checksums") != "SHA256SUMS.txt":
        report.error(where, "assets.checksums doit valoir SHA256SUMS.txt")
    name = executable.get("name", "")
    if not re.fullmatch(r"[^\\/:]+\.exe", name):
        report.error(where, "executable.name : nom d'un .exe")
    if executable.get("relativePath") != name:
        report.error(where, "convention 1 : l'exécutable est à la racine de l'archive (relativePath = name)")

    install = app["install"]
    types = install.get("types", [])
    if not types or any(kind not in ("portable", "installer") for kind in types) or len(set(types)) != len(types):
        report.error(where, "install.types : portable et/ou installer, sans doublon")
    if install.get("preferred") not in types:
        report.error(where, "install.preferred doit faire partie de install.types")
    if ("installer" in types) != (assets.get("installer") is not None):
        report.error(where, "install.types contient installer si et seulement si assets.installer est défini")
    installer = install.get("installer")
    if "installer" in types:
        if not isinstance(installer, dict):
            report.error(where, "install.installer manquant")
        else:
            app_id = installer.get("appId", "")
            if installer.get("technology") != "inno-setup":
                report.error(where, "install.installer.technology doit valoir inno-setup")
            if not GUID.match(app_id):
                report.error(where, "install.installer.appId : {GUID} en majuscules")
            elif not str(installer.get("uninstallKey", "")).endswith(f"\\{app_id}_is1"):
                report.error(where, "install.installer.uninstallKey doit se terminer par \\{appId}_is1")
            if installer.get("silentArguments") != SILENT:
                report.error(where, f"install.installer.silentArguments doit valoir {SILENT}")

    for entry in app["userData"]:
        if not isinstance(entry, dict) or not entry.get("path") or not entry.get("content"):
            report.error(where, "userData : objets {path, content}")

    for requirement in app["requirements"]:
        if not {"type", "name", "required", "bundled"} <= set(requirement):
            report.error(where, "requirements : type, name, required et bundled obligatoires")

    compatibility = app["compatibility"]
    first = compatibility.get("firstConventionVersion")
    if not VERSION.match(str(first)):
        report.error(where, "compatibility.firstConventionVersion : MAJOR.MINOR.PATCH")
        return
    ranges = []
    for index, rule in enumerate(compatibility.get("legacy", [])):
        rule_where = f"{where}.compatibility.legacy[{index}]"
        low, high = rule.get("versions", {}).get("min"), rule.get("versions", {}).get("max")
        if not (VERSION.match(str(low)) and VERSION.match(str(high))):
            report.error(rule_where, "versions.min et versions.max : MAJOR.MINOR.PATCH")
            continue
        if version_key(low) > version_key(high):
            report.error(rule_where, "versions.min est après versions.max")
        if version_key(low) >= version_key(first):
            report.error(rule_where, "une règle ancienne doit commencer avant firstConventionVersion")
        ranges.append((version_key(low), version_key(high)))
        legacy_assets = rule.get("assets", {})
        for key in ("portable", "installer"):
            value = legacy_assets.get(key)
            if value is None and key == "installer":
                continue
            if not isinstance(value, str) or "{version}" not in value or re.search(r"[\\/]", value):
                report.error(rule_where, f"assets.{key} : nom de fichier contenant {{version}}")
        if not relative_exe_ok(rule.get("executableRelativePath")):
            report.error(rule_where, "executableRelativePath : chemin relatif avec /, sans .., vers un .exe")
        integrity = rule.get("integrity")
        if integrity not in ("checksums-file", "release-notes", "none"):
            report.error(rule_where, "integrity : checksums-file, release-notes ou none")
        if (integrity == "checksums-file") != bool(legacy_assets.get("checksums")):
            report.error(rule_where, "integrity checksums-file si et seulement si assets.checksums est défini")
    ranges.sort()
    for (_, previous_high), (low, _) in itertools.pairwise(ranges):
        if low <= previous_high:
            report.error(where, "les intervalles de compatibility.legacy se chevauchent")
    if available is not None and version_key(available) < version_key(first):
        if not any(low <= version_key(available) <= high for low, high in ranges):
            report.error(where, f"availableVersion {available} précède la convention sans règle legacy")


def check_catalog(catalog: dict, report: Report) -> None:
    if catalog.get("catalogVersion") != 1 or catalog.get("releaseConvention") != 1:
        report.error("catalogue", "catalogVersion et releaseConvention doivent valoir 1")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(catalog.get("updated"))):
        report.error("catalogue", "updated : date AAAA-MM-JJ")
    revision = catalog.get("revision", 0)
    if type(revision) is not int or revision < 0:
        report.error("catalogue", "revision : entier positif ou nul")
    minimum = catalog.get("minLauncherVersion")
    if minimum is not None and not VERSION.match(str(minimum)):
        report.error("catalogue", "minLauncherVersion : MAJOR.MINOR.PATCH")
    icons = catalog.get("icons", {})
    if not isinstance(icons, dict):
        report.error("catalogue", "icons : objet attendu")
        icons = {}
    for name, spec in icons.items():
        spec = spec if isinstance(spec, dict) else {}
        if not re.fullmatch(r"[a-z0-9-]+\.png", name) or not re.fullmatch(r"[0-9a-f]{64}", str(spec.get("sha256"))):
            report.error(f"icons[{name}]", "nom .png en minuscules et sha256 hexadécimal minuscule")
        if type(spec.get("size")) is not int or not 0 < spec["size"] <= 512 * 1024:
            report.error(f"icons[{name}]", "size : entre 1 et 524288 octets")
    applications = catalog.get("applications")
    if not isinstance(applications, list) or not applications:
        report.error("catalogue", "applications : liste non vide")
        return
    seen: dict[str, set[str]] = {"id": set(), "exe": set(), "app": set(), "appId": set()}
    for app in applications:
        check_application(app, report)
        keys = {
            "id": app.get("id"),
            "exe": str(app.get("executable", {}).get("name", "")).lower(),
            "app": str(app.get("assets", {}).get("portable", "")).split("-v{")[0].lower(),
            "appId": (app.get("install", {}).get("installer") or {}).get("appId"),
        }
        for kind, value in keys.items():
            if value and value in seen[kind]:
                report.error("catalogue", f"{kind} {value!r} utilisé par deux applications")
            elif value:
                seen[kind].add(value)


def check_schema(catalog: dict, report: Report) -> None:
    try:
        import jsonschema
    except ImportError:
        return
    schema = json.loads((HERE / "catalog.schema.json").read_text(encoding="utf-8"))
    for problem in jsonschema.Draft202012Validator(schema).iter_errors(catalog):
        location = "/".join(str(part) for part in problem.absolute_path) or "catalogue"
        report.error(f"schéma {location}", problem.message)


def check_repositories(catalog: dict, root: Path, report: Report) -> None:
    """Each application repository found under ``root`` must describe the same application."""
    found = {}
    for config in root.glob("*/packaging/release.json"):
        data = json.loads(config.read_text(encoding="utf-8"))
        found[data.get("id")] = (config.parents[1], data)
    for app in catalog.get("applications", []):
        where = f"dépôt de {app.get('id')}"
        if "assets" not in app:
            continue  # no publication details yet: nothing to compare
        if app.get("id") not in found:
            if app.get("kind") == "tool":
                continue  # a tool's repository lives beside ``apps`` (..\ReefKit-Tools), not under ``root``
            report.warn(where, f"aucun packaging/release.json avec cet id sous {root}")
            continue
        folder, data = found[app["id"]]
        expected = {
            "appName": app["assets"]["portable"].split("-v{")[0],
            "displayName": app["displayName"],
            "repository": app["distribution"]["repository"],
            "executable": app["executable"]["name"],
            "installer": app["assets"]["installer"] is not None,
        }
        for key, value in expected.items():
            if data.get(key) != value:
                report.error(where, f"release.json {key} = {data.get(key)!r}, catalogue = {value!r}")
        installer = app["install"].get("installer")
        if installer:
            scripts = list((folder / "packaging").glob("*.iss"))
            ids = {
                m.group(1).upper()
                for s in scripts
                for m in re.finditer(r"^AppId=\{(\{[^}]+\})", s.read_text(encoding="utf-8-sig"), re.M)
            }
            if ids != {installer["appId"]}:
                report.error(where, f"AppId des scripts Inno Setup {sorted(ids)} ≠ catalogue {installer['appId']}")


def github(path: str, token: str | None) -> dict | list | None:
    request = urllib.request.Request(
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "reefkit-catalog-validator"},
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def resolve_assets(app: dict, version: str, names: set[str]) -> tuple[dict, str] | None:
    """The rule a launcher applies: the convention first, then the legacy rule covering the version."""
    standard = {
        key: (value.format(version=version) if value and "{version}" in value else value)
        for key, value in app["assets"].items()
    }
    if standard["portable"] in names:
        return standard, app["executable"]["relativePath"]
    for rule in app["compatibility"]["legacy"]:
        low, high = rule["versions"]["min"], rule["versions"]["max"]
        if version_key(low) <= version_key(version) <= version_key(high):
            legacy = {key: (value.format(version=version) if value else None) for key, value in rule["assets"].items()}
            if legacy["portable"] in names:
                return legacy, rule["executableRelativePath"]
    return None


def check_online(catalog: dict, report: Report) -> None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    for app in catalog.get("applications", []):
        if app.get("status") != "available":
            continue  # nothing public to download yet
        distribution, version = app["distribution"], app["availableVersion"]
        where = f"GitHub {distribution['repository']}"
        release = github(f"repos/{distribution['repository']}/releases/tags/v{version}", token)
        if release is None:
            report.error(where, f"release v{version} introuvable")
            continue
        if release.get("draft") or release.get("prerelease"):
            report.error(where, f"v{version} n'est pas une release publiée")
        names = {asset["name"] for asset in release.get("assets", [])}
        resolved = resolve_assets(app, version, names)
        if resolved is None:
            report.error(where, f"v{version} : aucun fichier portable selon la convention ou une règle legacy")
            continue
        files, executable = resolved
        for key in ("installer", "checksums"):
            if files.get(key) and files[key] not in names:
                report.error(where, f"v{version} : {files[key]} absent")
        latest = github(f"repos/{distribution['repository']}/releases/latest", token)
        if latest and latest.get("tag_name") != f"v{version}":
            report.warn(where, f"availableVersion {version}, mais la dernière release est {latest.get('tag_name')}")
        print(f"OK  {app['id']} v{version} : {files['portable']} → {executable}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("catalog", nargs="?", type=Path, default=HERE / "catalog.json")
    parser.add_argument("--repos", type=Path, help="folder holding the application repositories")
    parser.add_argument("--online", action="store_true", help="check the releases on GitHub")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    report = Report()
    try:
        catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"ERREUR : catalogue illisible : {error}", file=sys.stderr)
        return 1
    check_catalog(catalog, report)
    check_schema(catalog, report)
    if args.repos and not report.errors:
        check_repositories(catalog, args.repos, report)
    if args.online and not report.errors:
        try:
            check_online(catalog, report)
        except (urllib.error.URLError, TimeoutError) as error:
            report.error("GitHub", f"inaccessible : {error}")
    for warning in report.warnings:
        print(f"AVERTISSEMENT  {warning}")
    for error in report.errors:
        print(f"ERREUR  {error}", file=sys.stderr)
    count = len(catalog.get("applications", []))
    print(f"{args.catalog.name} : {count} application(s), {len(report.errors)} erreur(s).")
    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
