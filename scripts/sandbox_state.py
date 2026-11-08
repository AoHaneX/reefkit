"""Edit the state of a local ReefKit sandbox (see scripts/run_local.ps1).

Only ever touches the ``state.json`` of the folder it is given, and refuses folders that are not sandboxes.

    python scripts/sandbox_state.py simulate-update <sandbox> <app-id>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from reefkit_launcher.core.storage import read_json, write_json_atomic

MARKER = ".reefkit-sandbox"
OLD_VERSION = "0.0.1"


class SandboxError(Exception):
    pass


def simulate_update(sandbox: Path, app_id: str) -> str:
    """Pretend an old version of ``app_id`` is installed, so the next check offers an update.

    Only portable copies installed by the sandbox itself are changed: the real files stay in place, the
    launcher simply believes they are older. The "already notified / seen / postponed" marks of the app
    are cleared so the notification and the "Nouveau" badge show again. Returns the version it replaced.
    """
    if not (sandbox / MARKER).is_file():
        raise SandboxError(f"{sandbox} n'est pas un bac à sable ReefKit (fichier {MARKER} absent).")
    state_file = sandbox / "state.json"
    state = read_json(state_file) if state_file.is_file() else None
    record = (state or {}).get("installs", {}).get(app_id)
    if not isinstance(record, dict):
        raise SandboxError(f"« {app_id} » n'est pas installée dans ce bac à sable : installez-la d'abord.")
    if record.get("kind") != "portable":
        raise SandboxError(
            f"« {app_id} » est une installation {record.get('kind')} (hors bac à sable) : "
            "seule une copie portable installée par le bac à sable peut être simulée."
        )
    replaced = str(record.get("version"))
    record["version"] = OLD_VERSION
    for mark in ("notified", "seen_notes", "postponed"):
        marks = state.get(mark)
        if isinstance(marks, dict):
            marks.pop(app_id, None)
    write_json_atomic(state_file, state)
    return replaced


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    simulate = commands.add_parser("simulate-update", help="make an installed portable app look outdated")
    simulate.add_argument("sandbox", type=Path)
    simulate.add_argument("app_id")
    args = parser.parse_args(argv)
    try:
        replaced = simulate_update(args.sandbox, args.app_id)
    except SandboxError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"{args.app_id} : version {replaced} → {OLD_VERSION} ; « Vérifier » proposera la mise à jour.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
