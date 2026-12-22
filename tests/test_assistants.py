"""Assistant detection and configuration (``core/assistants.py``, ``core/mcp_config.py``).

Every file is made up under ``tmp_path``: nothing here can reach a real profile."""

from __future__ import annotations

import json
import logging
import subprocess
import tomllib
from pathlib import Path

import pytest

from reefkit_launcher.core import assistants, mcp_config
from reefkit_launcher.core.assistants import ASSISTANTS, Environment, State, assistant
from reefkit_launcher.core.mcp_config import Backups, ConfigError

CODEX_CONFIG = """# my settings
model = "gpt"

[mcp_servers.node_repl]
command = "node"
env = { TOKEN = "s3cret-value" }

[features]
fast = true
"""
JSON_CONFIG = {"theme": "dark", "mcpServers": {"other": {"command": "x.exe", "env": {"KEY": "s3cret-value"}}}}


@pytest.fixture
def env(tmp_path) -> Environment:
    return Environment.isolated(tmp_path / "profile")


@pytest.fixture
def exe(tmp_path) -> Path:
    path = tmp_path / "bin" / "reefkit-tools.exe"
    path.parent.mkdir()
    path.write_bytes(b"MZ")
    return path


@pytest.fixture
def backups(tmp_path) -> Backups:
    return Backups(tmp_path / "backups")


def put(path: Path, content: str | dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content, indent=2) + "\n"
    path.write_bytes(text.encode())
    return path


def codex(env: Environment, content: str = CODEX_CONFIG) -> Path:
    return put(env.home / ".codex" / "config.toml", content)


def claude(env: Environment, content: str | dict = JSON_CONFIG) -> Path:
    return put(env.home / ".claude.json", content)


def status(env, key, exe, backups):
    return assistants.inspect(env, assistant(key), exe, backups)


def test_an_empty_profile_detects_nothing(env, exe, backups):
    assert {status(env, item.key, exe, backups).state for item in ASSISTANTS} == {State.NOT_DETECTED}


def test_each_state_comes_from_what_the_files_say(env, exe, backups):
    (env.home / ".codex").mkdir(parents=True)
    assert status(env, "codex", exe, backups).state is State.AVAILABLE
    codex(env)
    assert status(env, "codex", exe, backups).state is State.NOT_CONFIGURED
    codex(env, "broken = [")
    assert status(env, "codex", exe, backups).state is State.WRONG
    claude(env, "{ not json")
    assert status(env, "claude-code", exe, backups).state is State.WRONG
    claude(env, {"mcpServers": []})
    assert status(env, "claude-code", exe, backups).state is State.INCOMPATIBLE
    old = "C:\\ReefKit\\Apps\\reefkit-tools\\versions\\0.1.0\\reefkit-tools.exe"
    claude(env, {"mcpServers": {"reefkit": {"command": old, "args": ["mcp"]}}})
    found = status(env, "claude-code", exe, backups)
    assert found.state is State.WRONG and found.configured and "ancien chemin" in found.problem


@pytest.mark.parametrize("key", ["claude-code", "claude-desktop", "codex", "antigravity", "grok"])
def test_connecting_adds_one_entry_and_disconnecting_removes_only_it(env, exe, backups, key):
    item = assistant(key)
    path = assistants.targets(env, item)[0]
    toml = path.suffix == ".toml"
    original = CODEX_CONFIG if toml else json.dumps(JSON_CONFIG, indent=2) + "\n"
    put(path, original)
    assert assistants.connect(env, item, exe, backups)
    data = tomllib.loads(path.read_text("utf-8")) if toml else json.loads(path.read_text("utf-8"))
    servers = data["mcp_servers" if toml else "mcpServers"]
    assert servers["reefkit"]["command"] == str(exe) and servers["reefkit"]["args"] == ["mcp"]
    assert "s3cret-value" in path.read_text("utf-8")
    if toml:
        assert path.read_text("utf-8").startswith(CODEX_CONFIG)  # comments and order untouched
    before = backups.latest(key)
    assert not assistants.connect(env, item, exe, backups) and backups.latest(key) == before  # already right
    assert assistants.disconnect(env, item, backups)
    assert "reefkit" not in path.read_text("utf-8") and "s3cret-value" in path.read_text("utf-8")


def test_an_obsolete_path_is_repaired_and_the_users_other_settings_stay(env, exe, backups):
    old = "C:/ReefKit/Apps/reefkit-tools/versions/0.1.0/reefkit-tools.exe"
    path = codex(env, f'[mcp_servers.reefkit]\ncommand = "{old}"\nargs = ["mcp"]\nstartup_timeout_sec = 30\n')
    assert assistants.connect(env, assistant("codex"), exe, backups)
    entry = tomllib.loads(path.read_text("utf-8"))["mcp_servers"]["reefkit"]
    assert entry == {"command": str(exe), "args": ["mcp"], "startup_timeout_sec": 30}


def test_restore_gives_back_the_exact_file_but_keeps_later_edits(env, exe, backups):
    item = assistant("claude-code")
    path = claude(env)
    original = path.read_bytes()
    assistants.connect(env, item, exe, backups)
    assert not backups.modified_since(backups.latest(item.key))
    backups.restore(item.key)
    assert path.read_bytes() == original

    assistants.connect(env, item, exe, backups)
    data = json.loads(path.read_text("utf-8"))
    data["theme"] = "light"
    put(path, data)
    assert backups.modified_since(backups.latest(item.key))
    backups.restore(item.key)
    data = json.loads(path.read_text("utf-8"))
    assert data["theme"] == "light" and "reefkit" not in data["mcpServers"]


def test_a_file_changed_meanwhile_is_left_alone(env, backups):
    path = claude(env)
    document = mcp_config.read(path)
    put(path, {"theme": "other"})
    with pytest.raises(ConfigError, match="modifié pendant"):
        mcp_config.write(document, "{}")
    assert json.loads(path.read_text("utf-8")) == {"theme": "other"}


def test_one_failure_does_not_stop_the_others_and_no_secret_is_logged(env, exe, backups, caplog):
    claude(env, "{ broken")
    codex(env)
    caplog.set_level(logging.DEBUG)
    seen: list[str] = []
    outcomes = assistants.connect_many(env, ["claude-code", "codex"], exe, backups, progress=seen.append)
    assert [(o.key, o.ok) for o in outcomes] == [("claude-code", False), ("codex", True)]
    assert seen == ["claude-code", "codex"] and "s3cret-value" not in caplog.text


def test_a_refused_write_is_explained_and_changes_nothing(env, exe, backups, monkeypatch):
    path = codex(env)

    def refused(*_args):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(mcp_config, "_replace", refused)
    [outcome] = assistants.connect_many(env, ["codex"], exe, backups)
    assert not outcome.ok and "refusée" in outcome.message and path.read_text("utf-8") == CODEX_CONFIG


def test_an_old_individual_server_is_reported_and_disabled_only_on_request(env, exe, backups):
    item = assistant("codex")
    path = codex(env, '[mcp_servers.shrimpit]\ncommand = "shrimpit-mcp.exe"\n')
    assistants.connect(env, item, exe, backups)
    assert [d.name for d in status(env, "codex", exe, backups).duplicates] == ["shrimpit"]
    assert "enabled" not in path.read_text("utf-8")  # connecting never touches it
    assert assistants.disable_duplicates(env, item, backups) == 1
    assert tomllib.loads(path.read_text("utf-8"))["mcp_servers"]["shrimpit"]["enabled"] is False
    assert not status(env, "codex", exe, backups).duplicates
    backups.restore("codex")
    assert [d.name for d in status(env, "codex", exe, backups).duplicates] == ["shrimpit"]


class FakeClient:
    """Stands for claude.exe: writes the configuration the way the official command would."""

    def __init__(self, env: Environment, fail: bool = False, connected: bool = True) -> None:
        self.path, self.fail, self.connected = env.home / ".claude.json", fail, connected
        self.calls: list[list[str]] = []

    def __call__(self, command, **options):
        assert "shell" not in options and options["timeout"] == assistants.CLI_TIMEOUT_S
        args = command[1:]
        self.calls.append(args)
        data = json.loads(self.path.read_text("utf-8"))
        if args[:2] == ["mcp", "add"]:
            data["numStartups"] = 2  # the client writes other things of its own at the same time
            if not self.fail:
                data["mcpServers"]["reefkit"] = {"command": command[-2], "args": [command[-1]]}
            put(self.path, data)
        elif args[:2] == ["mcp", "remove"]:
            data["mcpServers"].pop("reefkit", None)
            put(self.path, data)
        elif args[:2] == ["mcp", "get"]:
            return subprocess.CompletedProcess(command, 0, "✔ Connected" if self.connected else "✘ Failed", "")
        return subprocess.CompletedProcess(command, int(self.fail), "", "")


def with_client(env: Environment, client: FakeClient) -> Environment:
    return Environment(env.home, env.appdata, env.local, lambda name: f"C:/bin/{name}.exe", client)


def test_the_official_command_is_preferred_and_only_it_can_verify(env, exe, backups):
    item = assistant("claude-code")
    claude(env)
    client = FakeClient(env)
    env = with_client(env, client)
    assert assistants.connect(env, item, exe, backups)
    assert client.calls[-1][:6] == ["mcp", "add", "--transport", "stdio", "--scope", "user"]
    assert assistants.verify(env, item, exe, backups, lambda: 3).state is State.VERIFIED
    client.connected = False
    assert assistants.verify(env, item, exe, backups, lambda: 3).state is State.CONFIGURED


def test_a_failed_official_command_keeps_what_the_client_wrote_meanwhile(env, exe, backups):
    path = claude(env, {"mcpServers": {"reefkit": {"command": "old.exe", "args": ["mcp"]}}})
    env = with_client(env, FakeClient(env, fail=True))
    with pytest.raises(ConfigError, match="échoué"):
        assistants.connect(env, assistant("claude-code"), exe, backups)
    data = json.loads(path.read_text("utf-8"))
    assert data["numStartups"] == 2 and data["mcpServers"]["reefkit"]["command"] == "old.exe"


def test_a_right_file_is_not_a_verified_connection(env, exe, backups):
    item = assistant("codex")
    codex(env)
    assistants.connect(env, item, exe, backups)
    assert assistants.verify(env, item, exe, backups, lambda: 3).state is State.CONFIGURED

    def silent():
        raise RuntimeError("aucune réponse")

    assert assistants.verify(env, item, exe, backups, silent).state is State.WRONG


def test_every_claude_desktop_profile_found_is_written(env, exe, backups):
    store = env.local / "Claude-Data" / "claude_abc"
    store.mkdir(parents=True)
    documented = put(env.appdata / "Claude" / "claude_desktop_config.json", {"preferences": {"a": 1}})
    assert assistants.connect(env, assistant("claude-desktop"), exe, backups)
    for path in (documented, store / "claude_desktop_config.json"):
        assert json.loads(path.read_text("utf-8"))["mcpServers"]["reefkit"]["command"] == str(exe)


def test_a_failure_on_a_later_file_keeps_what_was_written_to_the_earlier_one(env, exe, backups, monkeypatch):
    store = env.local / "Claude-Data" / "claude_abc" / "claude_desktop_config.json"
    documented = put(env.appdata / "Claude" / "claude_desktop_config.json", {"preferences": {"a": 1}})
    put(store, {})
    real = mcp_config.write

    def second_fails(document, text):
        if document.path == store:
            put(documented, {**json.loads(documented.read_text("utf-8")), "added": True})  # the client, meanwhile
            raise ConfigError("Écriture refusée")
        real(document, text)

    monkeypatch.setattr(mcp_config, "write", second_fails)
    monkeypatch.setattr(assistants.mcp_config, "write", second_fails)
    with pytest.raises(ConfigError, match="refusée"):
        assistants.connect(env, assistant("claude-desktop"), exe, backups)
    data = json.loads(documented.read_text("utf-8"))
    assert data["added"] and data["preferences"] == {"a": 1} and "reefkit" not in data.get("mcpServers", {})


def test_restoring_switches_an_extension_back_on_even_after_other_changes(env, exe, backups):
    config = put(env.appdata / "Claude" / "claude_desktop_config.json", {"preferences": {}})
    switch = put(config.parent / "Claude Extensions Settings" / "local.shrimpit.json", {"isEnabled": True})
    item = assistant("claude-desktop")
    assert assistants.disable_duplicates(env, item, backups) == 1
    assert json.loads(switch.read_text("utf-8"))["isEnabled"] is False
    put(switch, {"isEnabled": False, "userConfig": {"folder": "kept"}})
    backups.restore(item.key)
    assert json.loads(switch.read_text("utf-8")) == {"isEnabled": True, "userConfig": {"folder": "kept"}}


def test_each_logo_comes_from_the_installed_application(env, tmp_path):
    assert all(assistants.icon_file(env, item) is None for item in ASSISTANTS)  # nothing is shipped
    package = tmp_path / "Claude_1"
    logo = put(package / assistants.CLAUDE_LOGO[1], "png")
    program = put(env.local / "Programs" / "antigravity" / "Antigravity.exe", "MZ")
    env = Environment(env.home, env.appdata, env.local, env.which, env.run, {"Claude": package}.get)
    found = {item.key: assistants.icon_file(env, item) for item in ASSISTANTS}
    assert found["claude-code"] == found["claude-desktop"] == logo and found["antigravity"] == program
    assert found["codex"] is None and found["grok"] is None

    def refused(_name):
        raise PermissionError(13, "denied")

    env = Environment(env.home, env.appdata, env.local, env.which, env.run, refused)
    assert assistants.icon_file(env, assistant("claude-code")) is None
