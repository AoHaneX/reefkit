from tests.conftest import release_payload

from riftkit_launcher.core.github import parse_release
from riftkit_launcher.core.resolver import hashes_from_release_notes, parse_checksums_file, resolve


def names(*items):
    return dict.fromkeys(items, b"x")


def test_convention_assets_are_preferred(catalog):
    shrimpit = catalog.get("shrimpit")
    payload = release_payload(
        shrimpit.repository,
        "1.1.0",
        names(
            "ShrimpIt-v1.1.0-win64.zip",
            "ShrimpIt-v1.1.0-setup.exe",
            "SHA256SUMS.txt",
            "ShrimpIt-v1.1.0-Windows-Portable.zip",
        ),
    )
    resolved = resolve(shrimpit, parse_release(payload, shrimpit.repository))
    assert resolved.portable.name == "ShrimpIt-v1.1.0-win64.zip"
    assert resolved.installer.name == "ShrimpIt-v1.1.0-setup.exe"
    assert resolved.checksums.name == "SHA256SUMS.txt"
    assert resolved.integrity == "checksums-file" and not resolved.legacy
    assert resolved.executable_relative_path == "ShrimpIt.exe"


def test_legacy_rule_applies_inside_its_version_range(catalog):
    manta = catalog.get("manta-layers")
    payload = release_payload(
        manta.repository,
        "1.0.0",
        names("MantaLayers-1.0.0-Windows-Portable.zip", "MantaLayers-1.0.0-Setup.exe", "SHA256SUMS.txt"),
    )
    resolved = resolve(manta, parse_release(payload, manta.repository))
    assert resolved.legacy and resolved.executable_relative_path == "MantaLayers/MantaLayers.exe"
    assert resolved.portable.name == "MantaLayers-1.0.0-Windows-Portable.zip"


def test_unknown_names_or_source_archives_are_not_installable(catalog):
    manta = catalog.get("manta-layers")
    payload = release_payload(
        manta.repository, "1.3.0", names("MantaLayers-1.3.0-Windows-Portable.zip", "Source code.zip")
    )
    assert resolve(manta, parse_release(payload, manta.repository)) is None


def test_checksums_file_parsing():
    text = "ab" * 32 + "  App-v1.0.0-win64.zip\n" + "CD" * 32 + " *App-v1.0.0-setup.exe\nnot a line\n"
    sums = parse_checksums_file(text)
    assert sums == {"App-v1.0.0-win64.zip": "ab" * 32, "App-v1.0.0-setup.exe": "cd" * 32}


def test_hashes_from_release_notes_requires_an_unambiguous_match():
    body = f"| ShrimpIt-v1.0.0-Windows-Portable.zip | 56 Mo | `{'AB' * 32}` |\n| Other.exe | `{'CD' * 32}` |"
    assert hashes_from_release_notes(body, "ShrimpIt-v1.0.0-Windows-Portable.zip") == "ab" * 32
    assert hashes_from_release_notes(body, "Missing.zip") is None
    ambiguous = f"ShrimpIt.zip {'AB' * 32} {'CD' * 32}"
    assert hashes_from_release_notes(ambiguous, "ShrimpIt.zip") is None
