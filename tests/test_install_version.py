"""Installing a chosen version from the history: official, verifiable and compatible releases only."""

import json
from dataclasses import replace

from reefkit_launcher.core.github import API, GitHubClient, HistoryResult, Offline, parse_history
from reefkit_launcher.core.resolver import release_for_install
from reefkit_launcher.ui.history_window import HistoryWindow
from tests.conftest import response, serve_release
from tests.test_installer import REPO, build_release
from tests.test_repair import history
from tests.test_ui_controller import LATEST, MANTA, wait_until

HISTORY_URL = f"{API}/repos/{REPO}/releases?per_page=100"


def entries(*versions, **kwargs):
    payloads = []
    for version in versions:
        payload, _assets = build_release(version, **kwargs)
        payloads.append(payload)
    return parse_history(payloads, REPO)


def test_only_official_verifiable_releases_with_compatible_files_are_offered(catalog):
    app = catalog.get("shrimpit")
    good = entries("1.1.0")[0]
    resolved, reason = release_for_install(app, good, "portable")
    assert resolved is not None and reason == "" and resolved.version == "1.1.0"
    assert release_for_install(app, replace(good, prerelease=True), "portable")[0] is None  # never a pre-release
    assert release_for_install(app, replace(good, assets=()), "portable")[0] is None  # a 1.3.0 history: no files
    assert release_for_install(app, replace(good, tag="v1.1"), "portable")[0] is None  # not a vX.Y.Z tag
    no_zip = replace(good, assets=tuple(a for a in good.assets if not a.name.endswith(".zip")))
    assert "compatible" in release_for_install(app, no_zip, "portable")[1]
    unverifiable = entries("1.1.0", checksums=False)[0]
    unverifiable = replace(unverifiable, assets=tuple(replace(a, sha256=None) for a in unverifiable.assets))
    resolved, reason = release_for_install(app, unverifiable, "portable")
    assert resolved is None and "empreinte" in reason  # no way to check it: not proposed, never worked around


def test_a_history_cached_by_1_3_0_is_fetched_again_so_that_it_gains_the_files(tmp_path, transport):
    github = GitHubClient(transport, tmp_path)
    old = {
        "etag": '"old"',
        "fetched_at": 1.0,
        "entries": [
            {
                "version": "1.0.0",
                "tag": "v1.0.0",
                "name": "v1.0.0",
                "published_at": "2026-01-01T00:00:00Z",
                "body": "",
                "prerelease": False,
                "html_url": "",
            }
        ],
    }
    path = github._history_file(REPO)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(old), encoding="utf-8")
    assert github.cached_history(REPO).entries[0].assets == ()  # still readable, offline included
    payload, assets = build_release("1.0.0")
    serve_release(transport, payload, assets)
    transport.routes[HISTORY_URL] = response(200, [payload], {"ETag": '"new"'})
    result = github.fetch_history(REPO)
    assert "If-None-Match" not in transport.calls[0][1]  # a 304 would have kept the entries without files
    assert result.entries[0].assets and github.find_release(REPO, "1.0.0") is not None
    assert github.find_release(REPO, "9.9.9") is None


def test_a_history_that_cannot_be_read_is_not_a_release_that_is_gone(tmp_path, transport):
    github = GitHubClient(transport, tmp_path)
    try:
        github.find_release(REPO, "1.0.0")  # nothing routes: offline
    except Offline:
        pass
    else:
        raise AssertionError("an unreadable history must not look like a missing release")
    transport.routes[HISTORY_URL] = response(404, {"message": "Not Found"})
    assert github.find_release(REPO, "1.0.0") is None  # GitHub answered: there is nothing of that version


def test_going_back_keeps_the_newer_version_out_of_the_automatic_updates_and_stays_reversible(launcher, transport):
    ctl = launcher()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    history(transport, "1.2.0", "1.1.0")
    payload, _assets = build_release("1.2.0")
    transport.routes[LATEST] = response(200, payload)
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: not ctl.busy())
    assert ctl.view("shrimpit").installation.version == "1.2.0"
    messages = []
    ctl.message.connect(lambda level, text: messages.append(text))

    ctl.install_version("shrimpit", "1.1.0")
    wait_until(lambda: not ctl.busy())
    view = ctl.view("shrimpit")
    assert view.installation.version == "1.1.0" and view.update_available  # 1.2.0 is still on offer…
    assert view.postponed_version == "1.2.0"  # …but deferred
    assert ctl.state.state.postponed == {"shrimpit": "1.2.0"} and ctl.previous_version("shrimpit") == "1.2.0"
    assert "ramenée à la version 1.1.0" in messages[-1]

    ctl.settings.install_updates_automatically = True
    ctl._auto_install()  # what the next periodic check would do
    assert ctl.view("shrimpit").task is None and ctl.view("shrimpit").installation.version == "1.1.0"

    ctl.rollback("shrimpit")  # the version it came from is one click away
    wait_until(lambda: not ctl.busy())
    assert ctl.view("shrimpit").installation.version == "1.2.0"
    ctl.install_version("shrimpit", "1.1.0")
    wait_until(lambda: not ctl.busy())
    assert "ramenée à la version 1.1.0" in messages[-1]
    ctl.install("shrimpit")  # « Mettre à jour » takes it back whenever the user wants
    wait_until(lambda: not ctl.busy())
    assert ctl.view("shrimpit").installation.version == "1.2.0" and ctl.state.state.postponed == {}


def test_restoring_a_version_between_two_choices_keeps_the_newest_release_deferred(launcher, transport):
    ctl = launcher()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    history(transport, "1.3.0", "1.2.0", "1.1.0")
    payload, _assets = build_release("1.3.0")
    transport.routes[LATEST] = response(200, payload)
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: not ctl.busy())
    for version in ("1.2.0", "1.1.0"):  # two steps back: 1.3.0 is deferred, and what is left behind is restorable
        ctl.install_version("shrimpit", version)
        wait_until(lambda: not ctl.busy())
    assert ctl.state.state.postponed == {"shrimpit": "1.3.0"} and ctl.previous_version("shrimpit") == "1.2.0"
    ctl.rollback("shrimpit")  # back up to 1.2.0: 1.1.0 is older, it is not what to keep out of the updates
    wait_until(lambda: not ctl.busy())
    assert ctl.view("shrimpit").installation.version == "1.2.0"
    assert ctl.state.state.postponed == {"shrimpit": "1.3.0"}
    ctl.settings.install_updates_automatically = True
    ctl._auto_install()  # the next periodic check must not put the refused 1.3.0 back
    assert ctl.view("shrimpit").task is None and ctl.view("shrimpit").installation.version == "1.2.0"


def test_the_controller_tells_the_history_window_why_a_version_is_refused(launcher, transport):
    ctl = launcher()
    history(transport, "1.2.0", "1.1.0")
    messages = []
    ctl.message.connect(lambda level, text: messages.append(text))
    ctl.install_version("shrimpit", "1.1.0")  # not installed yet: a fresh install of a chosen version is fine
    wait_until(lambda: not ctl.busy())
    assert messages[-1] == "Shrimp'It 1.1.0 installée." and not any("ramenée" in text for text in messages)
    assert ctl.view("shrimpit").installation.version == "1.1.0" and ctl.state.state.postponed == {}  # no check yet
    items = {entry.version: entry for entry in ctl.cached_history("shrimpit").entries}
    assert ctl.version_install_reason("shrimpit", items["1.1.0"]).startswith("C'est la version installée")
    assert ctl.version_install_reason("shrimpit", items["1.2.0"]) == ""
    assert "pré-version" in ctl.version_install_reason("shrimpit", replace(items["1.2.0"], prerelease=True)).lower()
    assert ctl.version_install_reason("octotap", items["1.2.0"])  # no release of its own in the catalogue sense
    # an unknown or removed version is never installed, and nothing changes
    ctl.install_version("shrimpit", "0.0.1")
    wait_until(lambda: not ctl.busy())
    assert ctl.view("shrimpit").installation.version == "1.1.0" and "plus disponible" in (
        ctl.view("shrimpit").error or ""
    )


def test_the_install_button_follows_a_task_that_starts_while_the_window_is_open(qapp):
    window = HistoryWindow("Shrimp'It")
    busy = []
    window.install_reason = lambda entry: "Une opération est déjà en cours." if busy else ""
    window.set_versions("1.2.0", None)
    window.set_result(HistoryResult(entries("1.2.0", "1.1.0"), False, 1.0))
    window.list.setCurrentRow(1)
    assert window.install_button.isEnabled()
    busy.append(1)  # an update or a repair starts from the application's page
    window.refresh_button()
    assert not window.install_button.isEnabled() and "déjà en cours" in window.install_note.text()
    busy.clear()
    window.refresh_button()
    assert window.install_button.isEnabled() and window.install_note.text() == ""


def test_the_history_window_tags_the_versions_and_only_enables_what_can_be_installed(qapp):
    window = HistoryWindow("Shrimp'It")
    found = entries("1.3.0", "1.2.0", "1.1.0")
    found[0] = replace(found[0], prerelease=True)
    window.install_reason = lambda entry: "" if entry.version == "1.1.0" else f"non : {entry.version}"
    window.set_versions("1.2.0", None)
    window.set_result(HistoryResult(found, False, 1.0))
    labels = [window.list.item(i).text() for i in range(window.list.count())]
    assert "pré-version" in labels[0] and "dernière stable" not in labels[0]
    assert (
        "Installée" in labels[1] and "dernière stable" in labels[1]
    )  # 1.3.0 is a pre-release: 1.2.0 is the latest stable
    window.list.setCurrentRow(0)
    assert not window.install_button.isEnabled() and "1.3.0" in window.install_note.text()
    window.list.setCurrentRow(1)
    assert "version actuelle" in window.meta.text() and "dernière version stable" in window.meta.text()
    window.list.setCurrentRow(2)
    asked = []
    window.install_requested.connect(asked.append)
    assert window.install_button.isEnabled() and window.install_note.text() == ""
    window.install_button.click()
    assert asked == ["1.1.0"]
    window.deleteLater()
