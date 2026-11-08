from pathlib import Path

from riftkit_launcher.core.detection import Probes, detect, validate_manual_choice
from riftkit_launcher.core.storage import InstallRecord


def probes(registry=None, default_dir=None, file_version=None):
    return Probes(
        uninstall_entries=lambda app_id, key: registry or [],
        file_version=lambda path: file_version,
        expand=lambda path: str(default_dir) if default_dir else "Z:/nowhere",
    )


def exe(folder: Path, name: str = "ShrimpIt.exe") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"MZ")
    return path


def test_nothing_installed(catalog):
    assert detect(catalog.get("shrimpit"), None, probes()) is None


def test_stale_record_is_not_an_installation(tmp_path, catalog):
    record = InstallRecord("portable", str(tmp_path / "gone" / "ShrimpIt.exe"), "1.1.0", str(tmp_path / "gone"))
    assert detect(catalog.get("shrimpit"), record, probes()) is None


def test_portable_record_with_existing_exe(tmp_path, catalog):
    path = exe(tmp_path / "v")
    found = detect(catalog.get("shrimpit"), InstallRecord("portable", str(path), "1.1.0", str(path.parent)), probes())
    assert found.kind == "portable" and found.version == "1.1.0" and found.managed


def test_inno_setup_uninstall_entry(tmp_path, catalog):
    path = exe(tmp_path / "Programs" / "Shrimpit")
    registry = [{"InstallLocation": str(path.parent) + "\\", "DisplayVersion": "1.1.0"}]
    found = detect(catalog.get("shrimpit"), None, probes(registry))
    assert found.kind == "installer" and found.version == "1.1.0" and found.executable == path


def test_uninstall_entry_without_exe_is_ignored(tmp_path, catalog):
    registry = [{"InstallLocation": str(tmp_path / "empty"), "DisplayVersion": "1.1.0"}]
    assert detect(catalog.get("shrimpit"), None, probes(registry)) is None


def test_known_default_directory(tmp_path, catalog):
    exe(tmp_path)
    found = detect(catalog.get("shrimpit"), None, probes(default_dir=tmp_path, file_version="1.0.0.0"))
    assert found.kind == "detected" and found.version == "1.0.0" and not found.managed


def test_manual_choice_reads_the_file_version(tmp_path, catalog):
    path = exe(tmp_path)
    record = InstallRecord("manual", str(path), None, str(tmp_path))
    found = detect(catalog.get("shrimpit"), record, probes(file_version="1.1.0.0"))
    assert found.kind == "manual" and found.version == "1.1.0"


def test_manual_choice_validation(tmp_path, catalog):
    app = catalog.get("shrimpit")
    assert validate_manual_choice(app, exe(tmp_path)) is None
    assert "ShrimpIt.exe" in validate_manual_choice(app, exe(tmp_path, "Other.exe"))
    assert validate_manual_choice(app, tmp_path / "missing.exe") is not None
