import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from muster import config, core
import muster.hosts.orca as orca

# Hermes's own launcher puts its checkout root on sys.path; its venv's editable-install map can predate newer
# root modules (hermes_yaml). Appended, so this repo's own packages still win.
_hermes = importlib.util.find_spec("hermes_cli")
_hermes_root = str(Path(_hermes.origin).parent.parent) if _hermes and _hermes.origin else None
if _hermes_root and _hermes_root not in sys.path:
    sys.path.append(_hermes_root)

REPO_NAMES = ("radicalcandorai", "radicalcandorwebsite", "RC-Data-Tools", "hermes-rc-engineering-intake")


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """No test touches the real lock, the real hermes home, a real gh config or a real clone."""
    # The launching profile's environment (HERMES_PROFILE, HERMES_KANBAN_DB, ...) would outrank the sandbox home.
    for name in [n for n in os.environ if n.startswith("HERMES_")]:
        monkeypatch.delenv(name)
    hermes = tmp_path / "hermes"
    hermes.mkdir()
    (hermes / ".env").write_text("OTHER=1\nTELEGRAM_HOME_CHANNEL=4242\n")
    monkeypatch.setenv("HERMES_HOME", str(hermes))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(hermes))
    # prepare_env() rewrites PATH; setenv first so pytest restores it afterwards.
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    bot = tmp_path / "gh-bot"
    bot.mkdir()
    (bot / "hosts.yml").write_text("github.com:\n  user: candor-code-factory\n")
    repos = []
    for name in REPO_NAMES:
        clone = tmp_path / "clones" / name
        clone.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(clone)], check=True)
        repos.append(f"Radical-Candor-LLC/{name}={clone}")
    for key, value in {
        "approver_login": "jasonrr", "approver_id": 108170, "repos": repos,
        "gh_config_dir": str(bot), "notify_chat_id": "", "worktrees": str(tmp_path / "worktrees"),
    }.items():
        monkeypatch.setitem(config.settings, key, value)
    monkeypatch.setattr(core, "_adapter", None)
    monkeypatch.setattr(orca, "ROOT", str(tmp_path / "orca-workspaces"))
    return tmp_path


@pytest.fixture
def standalone_home(sandbox, monkeypatch):
    """A MUSTER_HOME whose config.toml holds the sandbox settings; the flag is off until load_file or standalone()
    turns it on, and is restored afterwards."""
    home = sandbox / "muster-home"
    home.mkdir()
    monkeypatch.setenv("MUSTER_HOME", str(home))
    monkeypatch.setattr(config, "settings", dict(config.settings))
    monkeypatch.setattr(config, "standalone", False)
    monkeypatch.setattr(config, "muster_bin", lambda: "/bin/muster")  # under pytest sys.argv[0] sits in .hermes
    keys = ("repos", "worktrees", "gh_config_dir", "approver_login", "approver_id")
    (home / "config.toml").write_text("".join(f"{k} = {json.dumps(config.settings[k])}\n" for k in keys))
    return home


KNOWN_FAILURES = {line.strip() for line in (Path(__file__).parent / "known_failures.txt").read_text().splitlines()
                  if line.strip() and not line.startswith("#")}


def pytest_collection_modifyitems(config, items):
    """Expect the tests listed in known_failures.txt to fail: they fail on main for a reason outside this repo."""
    for item in items:
        if item.nodeid in KNOWN_FAILURES:
            item.add_marker(pytest.mark.xfail(reason="known failure on main (tests/known_failures.txt)", strict=False))
