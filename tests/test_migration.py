"""A home folder written by ReefKit 1.3.0 opens in 1.4.0 with everything in place, and what 1.4.0 saves keeps
every key 1.3.0 wrote (nothing is dropped, nothing is invented: no unread dot, no counter history)."""

from __future__ import annotations

import json

from reefkit_launcher.core.storage import Settings
from tests.test_favorites import install_fake

SETTINGS_1_3_0 = {
    "check_updates_automatically": False,
    "install_updates_automatically": False,
    "start_minimized": True,
    "close_to_tray": True,
    "remote_catalog_url": "",
    "official_catalog": True,
    "catalog_last_refresh": "2026-12-20T10:00:00",
    "last_check": "2026-12-20T10:00:00",
    "window_geometry": "AAAA",
    "tray_hint_shown": True,
    "app_order": ["octotap", "shrimpit"],
    "assistant_files": {},
    "assistant_groups_closed": ["claude"],
    "tool_install_requested": False,
    "assistants_offered": True,
    "tool_suggestions": False,
    "tool_suggestion_after": "2026-12-31",
}


def test_a_1_3_0_home_opens_intact_and_keeps_its_keys_when_1_4_0_saves(launcher):
    first = launcher()
    folder = install_fake(first, "shrimpit", "ShrimpIt.exe", "1.2.0").parent
    first.shutdown()
    paths = launcher.paths
    state = json.loads(paths.state_file.read_text(encoding="utf-8"))
    for key in ("unlocked", "mascots", "news_seen"):  # what 1.3.0 never wrote
        state.pop(key, None)
    state["seen_notes"] = {"shrimpit": "1.2.0"}
    state["postponed"] = {"shrimpit": "1.3.0"}
    paths.state_file.write_text(json.dumps(state), encoding="utf-8")
    paths.settings_file.write_text(json.dumps(SETTINGS_1_3_0), encoding="utf-8")
    paths.usage_file.unlink(missing_ok=True)

    ctl = launcher()
    settings = ctl.settings
    assert settings.app_order == ["octotap", "shrimpit"] and settings.close_to_tray and not settings.tool_suggestions
    assert settings.favorites == [] and settings.usage_statistics and settings.sound_volume == 100  # new defaults
    view = ctl.view("shrimpit")
    assert view.installed and view.installation.version == "1.2.0" and view.postponed_version == "1.3.0"
    assert not any(v.news for v in ctl.views.values())  # first run: everything known counts as seen
    assert ctl.state.state.mascots == {} and ctl.state.state.unlocked == {}
    assert ctl.usage.snapshot().counters["launcher_opens"] == 1 and ctl.usage.snapshot().since  # counting starts now

    ctl.set_favorite("octotap", True)
    ctl.state.mark("seen_notes", "shrimpit", "1.2.0")
    saved = json.loads(paths.settings_file.read_text(encoding="utf-8"))
    assert {key: saved[key] for key in SETTINGS_1_3_0} == SETTINGS_1_3_0
    assert saved["favorites"] == ["octotap"]
    kept = json.loads(paths.state_file.read_text(encoding="utf-8"))
    assert kept["installs"]["shrimpit"]["directory"] == str(folder) and kept["postponed"] == {"shrimpit": "1.3.0"}
    assert Settings.load(paths.settings_file).favorites == ["octotap"]  # and 1.4.0 reads its own file back
