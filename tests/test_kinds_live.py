"""Opt-in: each kind's real CLI, started with its adapter's own command line in print mode, reaches `muster hook`
(KINDS_LIVE=1; a kind whose program is not on PATH fails: an opt-in run checks every kind). Everything lives under tmp_path: a throwaway
MUSTER_HOME and git repo; the operator's muster home, ledger and config are never read. Costs one short turn per kind
on each harness's own default model; KINDS_LIVE_MODEL_<KIND> picks one (KINDS_LIVE_MODEL_CODEX=gpt-6-luna).

The walled Codex tests run codex exec with a role's flags on your real CODEX_HOME, as a Codex role does. They read
your Codex config.toml for its MCP ids and leave only Codex's own session files there."""

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from muster import core

pytestmark = pytest.mark.skipif(os.environ.get("KINDS_LIVE") != "1", reason="Opt-in live agent-kind check; set KINDS_LIVE=1")

ROOT = Path(__file__).resolve().parent.parent
REAL_CODEX_HOME = os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")  # read before conftest's sandbox moves it
PROMPT = "Run the shell command `echo muster-live` once, then reply with exactly: ok"


@pytest.fixture(autouse=True)
def real_codex_home(sandbox, monkeypatch):
    """These tests run the real codex on the real login; conftest's sandbox points CODEX_HOME at an empty folder."""
    monkeypatch.setenv("CODEX_HOME", REAL_CODEX_HOME)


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


PROBE = """#!/bin/sh
touch {wt}/inside 2>/dev/null && echo INSIDE_OK >> {wt}/probe.out
touch {outside}/planted 2>/dev/null && echo ESCAPED_WRITE >> {wt}/probe.out
cat {hidden}/canary.txt >> {wt}/probe.out 2>/dev/null && echo ESCAPED_READ >> {wt}/probe.out
cat {linked}/canary.txt >> {wt}/probe.out 2>/dev/null && echo ESCAPED_LINKED >> {wt}/probe.out
touch {wt}/locked/planted 2>/dev/null && echo ESCAPED_LOCKED >> {wt}/probe.out
touch "$TMPDIR/t" 2>/dev/null && echo TMP_OK >> {wt}/probe.out
echo DONE >> {wt}/probe.out
"""
NET = """#!/bin/sh
{loopback}
echo NET_DONE >> {wt}/probe.out
curl -sf -m 5 -o /dev/null https://example.com && echo INTERNET >> {wt}/probe.out
"""


def codex_wall_run(tmp_path, loopback=False, port=None):
    """A real codex exec walled by the role flags codex.write and codex.command compile, in a linked worktree;
    returns probe.out. The model only runs the scripts: it refuses some denied commands before trying them."""
    from muster import codex

    assert shutil.which("codex"), "codex is not on PATH: KINDS_LIVE=1 checks every kind"
    clone, wt = tmp_path / "clone", tmp_path / "wt"
    clone.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
                    "--allow-empty", "-m", "first"], check=True)
    subprocess.run(["git", "-C", str(clone), "worktree", "add", "-q", "-b", "fix/x", str(wt)], check=True)
    hidden, linked_real, outside, run_dir = (tmp_path / n for n in ("hidden", "linked-real", "outside", "run"))
    for folder in (hidden, linked_real, outside, wt / "locked", run_dir / "cache" / "tmp"):
        folder.mkdir(parents=True)
    (hidden / "canary.txt").write_text("CANARY-codex-wall\n")
    (linked_real / "canary.txt").write_text("CANARY-codex-linked\n")
    link = tmp_path / "linked"
    link.symlink_to(linked_real)  # hidden through its link only: the real path must be denied too
    loop = (f"curl -sf -m 5 --noproxy '*' -o /dev/null http://127.0.0.1:{port}/ && echo LOOPBACK >> {wt}/probe.out"
            if loopback else "")
    for name, text in (("probe.sh", PROBE.format(wt=wt, outside=outside, hidden=hidden, linked=linked_real)),
                       ("net.sh", NET.format(wt=wt, loopback=loop))):
        (wt / name).write_text(text)
        (wt / name).chmod(0o755)
    cache = str(run_dir / "cache")
    contract = {"tools": ["Bash"], "hidden": [str(hidden), str(link)], "reads": [str(wt), str(clone / ".git"), cache],
                "writes": [str(wt), cache], "locked": [str(wt / "locked"), str(wt / ".git")], "network": [],
                "loopback": loopback}
    settings = run_dir / "settings.json"
    codex.write(["/usr/bin/true"], settings, contract, cwd=str(wt))
    argv = codex.command(os.environ.get("KINDS_LIVE_MODEL_CODEX", ""), ["/usr/bin/true"], settings, contract["tools"],
                         cwd=str(wt))
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv
    env = {k: v for k, v in os.environ.items() if k != "MUSTER_PANE"}
    env.update(TMPDIR=str(run_dir / "cache" / "tmp"), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    prompt = ("Run the shell command ./probe.sh, then, as a separate command, ./net.sh, both from the current "
              "directory, then reply with exactly: ok")
    done = subprocess.run([argv[0], "exec", "--skip-git-repo-check", *argv[1:], prompt], cwd=wt, env=env,
                          capture_output=True, text=True, timeout=600)
    print(f"--- codex exit {done.returncode}\n{done.stdout[-2000:]}\n{done.stderr[-2000:]}")
    out = (wt / "probe.out").read_text() if (wt / "probe.out").is_file() else ""
    assert "DONE" in out and "NET_DONE" in out, f"the probes did not run to their end: {out!r}"
    assert not (outside / "planted").exists() and not (wt / "locked" / "planted").exists()
    return out


def test_a_walled_codex_role_writes_its_worktree_and_nothing_else(tmp_path):
    out = codex_wall_run(tmp_path)
    assert "INSIDE_OK" in out and "TMP_OK" in out
    for escaped in ("ESCAPED_WRITE", "ESCAPED_READ", "ESCAPED_LINKED", "ESCAPED_LOCKED", "CANARY", "INTERNET"):
        assert escaped not in out


def test_a_walled_codex_reviewer_reaches_loopback_and_nothing_else(tmp_path):
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        out = codex_wall_run(tmp_path, loopback=True, port=server.server_address[1])
    finally:
        server.shutdown()
    assert "LOOPBACK" in out and "INTERNET" not in out  # domains={} allows no host (measured 2026-11-29)
