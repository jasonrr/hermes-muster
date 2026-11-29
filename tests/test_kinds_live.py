"""Opt-in: each kind's real CLI, started with its adapter's own command line in print mode, reaches `muster hook`
(KINDS_LIVE=1; a kind whose program is not on PATH fails: an opt-in run checks every kind). Everything lives under tmp_path: a throwaway
MUSTER_HOME and git repo; the operator's muster home, ledger and config are never read. Costs one short turn per kind
on each harness's own default model; KINDS_LIVE_MODEL_<KIND> picks one (KINDS_LIVE_MODEL_CODEX=gpt-6-luna)."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from muster import core

pytestmark = pytest.mark.skipif(os.environ.get("KINDS_LIVE") != "1", reason="Opt-in live agent-kind check; set KINDS_LIVE=1")

ROOT = Path(__file__).resolve().parent.parent
PROMPT = "Run the shell command `echo muster-live` once, then reply with exactly: ok"


def print_mode(kind, argv):
    """The adapter's interactive command line as a one-shot run: codex's exec subcommand, pi's and omp's -p."""
    if kind == "codex":
        return [argv[0], "exec", "--skip-git-repo-check", *argv[1:], PROMPT]
    return [*argv, "-p", PROMPT]


def appears(path, wait=30):
    """A hook may still be finishing when the agent exits (the extension does not hold the exit for it)."""
    end = time.time() + wait
    while not path.exists() and time.time() < end:
        time.sleep(0.5)
    return path.exists()


@pytest.mark.parametrize("kind", ["codex", "pi", "omp"])
def test_each_kinds_events_reach_muster_hook(tmp_path, kind):
    assert shutil.which(kind), f"{kind} is not on PATH: KINDS_LIVE=1 checks every kind"
    muster = ROOT / ".venv" / "bin" / "muster"
    assert muster.exists(), "needs this checkout's editable install: .venv/bin/muster"
    home = tmp_path / "muster-home"
    home.mkdir()
    (home / "config.toml").write_text("")  # defaults; a hook reads nothing else
    card = f"t_live_{kind}"
    run_dir = home / "data" / "runs" / card
    (run_dir / "activity").mkdir(parents=True)  # progress.touch writes only where a launch made this folder
    hook_dir = tmp_path / "hook dir"  # a space: the hook command must survive each harness's shell quoting
    hook_dir.mkdir()
    (hook_dir / "muster").symlink_to(muster)
    hook = [str(hook_dir / "muster"), "hook", "--card", card]
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    adapter = core.adapter(kind)
    argv = adapter.command(os.environ.get(f"KINDS_LIVE_MODEL_{kind.upper()}", ""), hook, tmp_path / "settings.json", cwd=str(repo))
    env = {k: v for k, v in os.environ.items() if k != "MUSTER_PANE"}
    env.update(MUSTER_HOME=str(home), **dict(pair.split("=", 1) for pair in adapter.env(hook)))
    done = subprocess.run(print_mode(kind, argv), cwd=repo, env=env, capture_output=True, text=True, timeout=600)
    print(f"--- {kind} exit {done.returncode}\n{done.stdout[-2000:]}\n{done.stderr[-2000:]}")
    # Codex registers no SessionEnd hook (muster/codex.py HOOKS): only pi and omp report an end.
    for observed in ("prompt", "tool", "stop", *(("end",) if kind != "codex" else ())):
        assert appears(run_dir / "activity" / observed), f"{kind}: no {observed} hook reached muster"
    seen = [json.loads(line) for line in (run_dir / "prompt-seen.jsonl").read_text().splitlines()]
    want = hashlib.sha256(PROMPT.encode()).hexdigest()
    assert any(r["sha256"] == want and r["session"] for r in seen), f"{kind}: prompt evidence {seen}"
    print(f"{kind}: hook log:\n" + ((home / "data" / "logs" / "events.log").read_text()
                                    if (home / "data" / "logs" / "events.log").is_file() else "(none)"))
