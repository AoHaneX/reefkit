import json
from pathlib import Path

import pytest

from reefkit_launcher.core import storage
from reefkit_launcher.core.detection import Installation
from reefkit_launcher.core.github import parse_release
from reefkit_launcher.core.library import (
    AppView,
    Filter,
    Status,
    TaskState,
    apply_filter,
    human_size,
    primary_action,
    secondary_actions,
)
from reefkit_launcher.core.resolver import resolve
from reefkit_launcher.core.storage import InstallRecord, PreviousVersion, Settings, StateStore
from reefkit_launcher.ui.navigation import History, Route
from tests.conftest import release_payload

# --- settings and state persistence ---------------------------------------------------------------


def test_settings_defaults_and_round_trip(tmp_path):
    path = tmp_path / "settings.json"
    settings = Settings.load(path)
    assert settings.check_updates_automatically and not settings.install_updates_automatically
    assert not settings.start_minimized
    settings.install_updates_automatically = True
    settings.last_check = "2026-11-08T10:00:00"
    settings.save(path)
    again = Settings.load(path)
    assert again.install_updates_automatically and again.last_check == "2026-11-08T10:00:00"


def test_settings_ignore_unknown_or_mistyped_values(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"install_updates_automatically": "yes", "unknown": 1, "close_to_tray": True}))
    settings = Settings.load(path)
    assert settings.install_updates_automatically is False and settings.close_to_tray is True


def test_corrupted_settings_fall_back_to_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{oops", encoding="utf-8")
    assert Settings.load(path) == Settings()
    assert path.with_suffix(".json.corrupt").exists()


def test_locked_state_file_is_retried_and_never_set_aside(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"installs": {}}), encoding="utf-8")
    real_read_text = Path.read_text
    calls = []

    def flaky(self, *args, **kwargs):
        calls.append(self)
        if len(calls) < 3:
            raise PermissionError("locked")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(storage, "READ_RETRY_DELAY", 0)
    monkeypatch.setattr(Path, "read_text", flaky)
    assert storage.read_json(path) == {"installs": {}}
    assert len(calls) == 3 and path.exists()


def test_unreadable_state_file_raises_instead_of_being_set_aside(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")

    def locked(self, *args, **kwargs):
        raise PermissionError("locked")

    monkeypatch.setattr(storage, "READ_RETRY_DELAY", 0)
    monkeypatch.setattr(Path, "read_text", locked)
    with pytest.raises(PermissionError):
        storage.read_json(path)
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == "{}"
    assert not path.with_suffix(".json.corrupt").exists()


def test_non_utf8_file_is_set_aside(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(b"\xff\xfe\x00garbage")
    assert storage.read_json(path) is None
    assert path.with_suffix(".json.corrupt").exists()


def test_state_round_trip(tmp_path):
    path = tmp_path / "state.json"
    store = StateStore(path)
    store.set_record(
        "shrimpit",
        InstallRecord("portable", "C:/x/ShrimpIt.exe", "1.2.0", "C:/x", previous=PreviousVersion("1.1.0", "C:/y")),
    )
    store.mark("seen_notes", "shrimpit", "1.2.0")
    reloaded = StateStore(path)
    assert reloaded.record("shrimpit").previous.version == "1.1.0"
    assert reloaded.state.seen_notes == {"shrimpit": "1.2.0"}
    reloaded.set_record("shrimpit", None)
    assert StateStore(path).record("shrimpit") is None


# --- navigation history -----------------------------------------------------------------------------


def test_history_back_forward_and_branching():
    history = History(Route.library())
    assert not history.can_go_back()
    history.visit(Route.app("shrimpit"))
    history.visit(Route.settings())
    assert history.back() == Route.app("shrimpit")
    assert history.back() == Route.library()
    assert history.back() is None
    assert history.forward() == Route.app("shrimpit")
    history.visit(Route.app("manta-layers"))  # drops the forward "settings" entry
    assert not history.can_go_forward()
    assert history.back() == Route.app("shrimpit")


def test_history_ignores_repeated_visits_and_forgets_removed_apps():
    history = History(Route.library())
    assert history.visit(Route.library()) is False
    history.visit(Route.app("old"))
    history.visit(Route.settings())
    history.visit(Route.app("old"))
    history.forget_app("old")
    assert history.current == Route.settings()
    assert history.back() == Route.library()


def test_history_limit():
    history = History(Route.library(), limit=3)
    for index in range(10):
        history.visit(Route.app(str(index)))
    count = 0
    while history.back():
        count += 1
    assert count == 2


# --- library states, actions and filters ----------------------------------------------------------------


def make_view(catalog, app_id="shrimpit", installed=None, latest=None, **changes):
    app = catalog.get(app_id)
    view = AppView(app=app)
    if latest:
        name = app.assets.format(latest).portable
        release = parse_release(release_payload(app.repository, latest, {name: b"x"}), app.repository)
        view = view.with_(release=release, resolved=resolve(app, release))
    if installed:
        view = view.with_(installation=Installation("portable", Path("C:/a/x.exe"), installed, Path("C:/a"), "x"))
    return view.with_(**changes)


def test_status_and_primary_action_follow_the_spec(catalog):
    cases = [
        (make_view(catalog, latest="1.1.0"), Status.NOT_INSTALLED, "install"),
        (make_view(catalog, installed="1.1.0", latest="1.1.0"), Status.UP_TO_DATE, "launch"),
        (make_view(catalog, installed="1.1.0", latest="1.2.0"), Status.UPDATE_AVAILABLE, "update"),
        (make_view(catalog, latest="1.1.0", task=TaskState("download", 5, 10)), Status.DOWNLOADING, "cancel"),
        (make_view(catalog, latest="1.1.0", task=TaskState("extract")), Status.INSTALLING, "busy"),
        (make_view(catalog, latest="1.1.0", error="boom"), Status.ERROR, "retry"),
        (make_view(catalog), Status.NOT_INSTALLED, "unavailable"),
    ]
    for view, status, action in cases:
        assert view.status is status
        assert primary_action(view).key == action


def test_launch_stays_available_during_an_update(catalog):
    view = make_view(catalog, installed="1.1.0", latest="1.2.0")
    assert [action.key for action in secondary_actions(view)] == ["launch"]
    assert secondary_actions(make_view(catalog, latest="1.2.0")) == []


def test_unknown_installed_version_never_shows_an_update(catalog):
    view = make_view(catalog, installed=None, latest="9.9.9")
    view = view.with_(installation=Installation("manual", Path("C:/x.exe"), None, Path("C:/"), "x"))
    assert not view.update_available and view.status is Status.UP_TO_DATE


def test_filters_and_search(catalog):
    views = [
        make_view(catalog, "shrimpit", installed="1.1.0"),
        make_view(catalog, "manta-layers"),
        make_view(catalog, "narwhave"),
    ]
    assert [v.app.id for v in apply_filter(views, Filter.ALL)] == ["manta-layers", "narwhave", "shrimpit"]
    assert [v.app.id for v in apply_filter(views, Filter.INSTALLED)] == ["shrimpit"]
    assert [v.app.id for v in apply_filter(views, Filter.NOT_INSTALLED)] == ["manta-layers", "narwhave"]
    assert [v.app.id for v in apply_filter(views, Filter.ALL, "shrimpit")] == ["shrimpit"]  # apostrophe-insensitive
    assert [v.app.id for v in apply_filter(views, Filter.ALL, "MANTA")] == ["manta-layers"]
    assert [v.app.id for v in apply_filter(views, Filter.ALL, "nàrw")] == ["narwhave"]  # accent-insensitive
    assert apply_filter(views, Filter.INSTALLED, "manta") == []


def test_human_size():
    assert human_size(None) == "—"
    assert human_size(512) == "512 o"
    assert human_size(57276101) == "54,6 Mo"


def test_self_test_checks_the_brand_logos(monkeypatch, capsys):
    from reefkit_launcher import app

    assert app.self_test() == 0
    real_asset = app.asset
    monkeypatch.setattr(app, "asset", lambda *parts: real_asset(*parts[:-1], "missing-" + parts[-1]))
    assert app.self_test() == 1
    assert "reefkit-logo.png" in capsys.readouterr().out


def test_atomic_write_retries_a_briefly_locked_target(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    real_replace = Path.replace
    calls = []

    def flaky(self, other):
        calls.append(self)
        if len(calls) < 3:
            raise PermissionError("locked by a scanner")
        return real_replace(self, other)

    monkeypatch.setattr(storage, "READ_RETRY_DELAY", 0)
    monkeypatch.setattr(Path, "replace", flaky)
    storage.write_json_atomic(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1} and len(calls) == 3
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]  # no temporary file left
