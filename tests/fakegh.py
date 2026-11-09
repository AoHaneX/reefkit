"""A scripted GitHub CLI for the tests: answers the few commands ReefKit uses, never touches the network.

No real token is involved anywhere: the fake only knows "signed in as <login>" or not.
"""

from __future__ import annotations

import io
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from tests.conftest import make_zip, sha

from reefkit_launcher.core.devaccess import DeveloperAccess, GhCliProvider

NOT_LOGGED = "You are not logged into any GitHub hosts. To log in, run: gh auth login\n"
NOT_FOUND = "gh: Not Found (HTTP 404)\n"
BAD_CREDENTIALS = "gh: Bad credentials (HTTP 401)\n"
OFFLINE = "error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com\n"


@dataclass
class Repo:
    pull: bool = True
    releases: list[dict] = field(default_factory=list)


class FakeProcess:
    def __init__(self, data: bytes, code: int, stderr_text: str, stderr_target) -> None:
        self.stdout = io.BytesIO(data)
        self.returncode: int | None = None
        self._code = code
        self.killed = False
        if stderr_text and hasattr(stderr_target, "write"):
            stderr_target.write(stderr_text.encode())

    def wait(self, timeout=None) -> int:
        self.returncode = -9 if self.killed else self._code
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self) -> None:
        self.killed = True


class FakeGh:
    def __init__(self) -> None:
        self.signed_in = True
        self.expired = False
        self.offline = False
        self.login = "tester"
        self.repos: dict[str, Repo] = {}
        self.assets: dict[int, bytes] = {}
        self.calls: list[list[str]] = []
        self.run_kwargs: list[dict] = []
        self.processes: list[FakeProcess] = []
        self.truncate: int | None = None  # serve only the first N bytes of a download
        self.download_code = 0
        self.download_stderr = ""
        self._next_id = 1000

    # --- data -------------------------------------------------------------------------------------------

    def release(
        self,
        repo: str,
        tag: str,
        assets: dict[str, bytes],
        prerelease: bool = True,
        draft: bool = False,
        digest: bool = True,
    ) -> dict:
        raw_assets = []
        for name, data in assets.items():
            self._next_id += 1
            self.assets[self._next_id] = data
            raw_assets.append(
                {
                    "id": self._next_id,
                    "name": name,
                    "size": len(data),
                    "digest": f"sha256:{sha(data)}" if digest else None,
                    "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/{name}",
                }
            )
        payload = {
            "tag_name": tag,
            "name": f"Test {tag}",
            "body": "Notes de test",
            "draft": draft,
            "prerelease": prerelease,
            "published_at": "2026-11-09T10:00:00Z",
            "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
            "assets": raw_assets,
        }
        self.repos.setdefault(repo, Repo()).releases.insert(0, payload)
        return payload

    # --- subprocess doubles ----------------------------------------------------------------------------

    def run(self, command, **kwargs) -> subprocess.CompletedProcess:
        assert isinstance(command, list) and "shell" not in kwargs, "gh must be run without a shell"
        args = command[1:]
        self.calls.append(args)
        self.run_kwargs.append(kwargs)

        def done(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(command, code, out, err)

        if self.offline and args[:2] != ["auth", "status"]:
            return done(1, err=OFFLINE)
        if args[:2] == ["auth", "status"]:
            if not self.signed_in:
                return done(1, err=NOT_LOGGED)
            if self.expired:
                return done(
                    1, err="X Failed to log in to github.com using token (GITHUB_TOKEN)\n- The token is invalid.\n"
                )
            return done(0, out=f"github.com\n  ✓ Logged in to github.com account {self.login} (keyring)\n")
        if args[0] != "api":
            return done(1, err="unknown command")
        path = args[1]
        if path == "user":
            return done(0, out=f"{self.login}\n") if self.signed_in else done(1, err=BAD_CREDENTIALS)
        if path.endswith("/releases?per_page=30"):
            repo = self.repos.get(path[len("repos/") : -len("/releases?per_page=30")])
            if repo is None or not repo.pull:
                return done(1, err=NOT_FOUND)
            return done(0, out=json.dumps(repo.releases))
        if path.startswith("repos/"):
            repo = self.repos.get(path[len("repos/") :])
            if repo is None:
                return done(1, err=NOT_FOUND)
            return done(0, out="true\n" if repo.pull else "false\n")
        return done(1, err=NOT_FOUND)

    def popen(self, command, **kwargs) -> FakeProcess:
        args = command[1:]
        self.calls.append(args)
        if args[:2] == ["auth", "login"]:
            return FakeProcess(b"", 0, "", None)
        asset_id = int(args[1].rsplit("/", 1)[1])
        data = self.assets.get(asset_id, b"")
        if self.truncate is not None:
            data = data[: self.truncate]
        process = FakeProcess(data, self.download_code, self.download_stderr, kwargs.get("stderr"))
        self.processes.append(process)
        return process

    def provider(self) -> GhCliProvider:
        return GhCliProvider(executable=Path("C:/fake/gh.exe"), run=self.run, popen=self.popen, environ={})

    def access(self, home: Path) -> DeveloperAccess:
        return DeveloperAccess(self.provider(), home / "developer.json", home / "Downloads")


def write_config(home: Path, apps: dict) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    path = home / "developer.json"
    path.write_text(json.dumps({"version": 1, "private_apps": apps}), encoding="utf-8")
    return path


def narwhave_zip(content: bytes = b"MZ test build") -> bytes:
    return make_zip({"Narwhave.exe": content, "_internal/readme.txt": b"x"})
