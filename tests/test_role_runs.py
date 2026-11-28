"""role runs: a launch with --role walls its pane, and its hooks leave delivery to the flush."""

import json
import shutil
from pathlib import Path

import pytest

import muster.adhoc as adhoc
import muster.config as config
import muster.core as core
import muster.roles as roles
import muster.runs as runs
import muster.sandbox as sandbox
from tests.test_runs import CARD, PR, RUN, board, calls, clone, fire, run1  # noqa: F401 - fixtures


@pytest.fixture
def srt(monkeypatch):
    """srt is installed; every sandboxed command is recorded, not run."""
    ran = []
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{Path(name).name}")

    def fake(command, cwd, contract, directory, name):
        ran.append({"command": command, "cwd": str(cwd), "contract": contract, "name": name})
        return "?? .venv/\n" if name == "untracked" else ""
    monkeypatch.setattr(sandbox, "run", fake)
    return ran


def launch(clone, role="coder", verify="pytest -q", branch="fix/x"):
    return adhoc.launch_run(clone["path"], branch, "Fix the thing", clone["brief"], role=role, verify=verify)


def test_an_unknown_role_fails_before_any_card(board, clone, srt):
    with pytest.raises(core.LaunchError, match="planner"):
        launch(clone, role="planner")
    assert not calls(board, "create")


def test_a_coder_needs_a_verify_command_before_any_card(board, clone, srt):
    with pytest.raises(core.LaunchError, match="needs --verify"):
        launch(clone, verify=None)
    assert not calls(board, "create")


def test_a_debugger_takes_no_verify_command(board, clone, srt):
    with pytest.raises(core.LaunchError, match="takes no --verify"):
        launch(clone, role="debugger")
    assert not calls(board, "create")


def test_verify_without_a_role_is_refused(board, clone, srt):
    with pytest.raises(core.LaunchError, match="--verify needs --role"):
        launch(clone, role=None)
    assert not calls(board, "create")


def test_a_role_needs_srt_before_any_card(board, clone, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(core.LaunchError, match="srt"):
        launch(clone)
    assert not calls(board, "create")


def test_a_role_launch_writes_the_wall_into_the_settings_file(board, clone, srt):
    run = launch(clone)
    directory = runs.run_dir(run["card"])
    saved = json.loads((directory / "run.json").read_text())
    assert saved["role"] == "coder" and saved["verify"] == "pytest -q"
    assert Path(saved["tree_git_dir"]).is_absolute()
    assert saved["git_dir"] == str(roles.common_git_dir(saved["tree_git_dir"]))
    assert "git_pointer" in saved
    settings = json.loads((directory / "settings.json").read_text())
    assert settings["sandbox"]["filesystem"]["allowWrite"] == [saved["worktree"], str(directory / "cache")]
    assert settings["sandbox"]["filesystem"]["denyWrite"] == [saved["worktree"] + "/.git"]
    assert settings["sandbox"]["network"] == {"allowedDomains": []}
    assert settings["hooks"]["Stop"][0]["hooks"][0]["command"].endswith(f"hook --card {run['card']} stop")
    assert (directory / "cache").is_dir() and (directory / "scratch").is_dir()


def test_a_role_pane_starts_with_the_roles_tools_and_no_gh_login(board, clone, srt):
    run = launch(clone, role="debugger", verify=None)
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--permission-mode") + 1] == "dontAsk"
    assert start[start.index("--tools") + 1] == "Bash,Read,Glob,Grep"
    assert "--strict-mcp-config" in start and start[start.index("--setting-sources") + 1] == ""
    env = run["launch"]["env"]
    assert not [pair for pair in env if pair.startswith("GH_CONFIG_DIR=")]
    assert {"GH_TOKEN=", "GITHUB_TOKEN=", "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1"} <= set(env)
    assert f"XDG_CACHE_HOME={runs.run_dir(run['card']) / 'cache'}" in env


def test_a_role_brief_ends_with_the_roles_own_footer(board, clone, srt):
    run = launch(clone)
    brief = (runs.run_dir(run["card"]) / "brief.md").read_text()
    assert brief.startswith("Fix the thing.\n")
    assert "(coder)" in brief and "    pytest -q" in brief
    assert "You never report it yourself" not in brief  # ad-hoc-run.md's text: the builder's footer is not sent


def test_a_launch_with_no_role_is_unchanged(board, clone, srt):
    run = adhoc.launch_run(clone["path"], "fix/x", "Fix the thing", clone["brief"])
    assert "role" not in run and "tools" not in run["launch"] and "tree_git_dir" not in run
    settings = json.loads((runs.run_dir(run["card"]) / "settings.json").read_text())
    assert set(settings) == {"hooks"}
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--permission-mode") + 1] == "auto" and "--tools" not in start
    assert not srt


@pytest.fixture
def unprepared(board, run1, srt, tmp_path):
    """A coder run's record and a real folder for its worktree, before role_prepare."""
    tree = tmp_path / "wt"
    tree.mkdir()
    (tree / ".git").write_text("gitdir: /clone/.git/worktrees/wt\n")
    return {**RUN, "role": "coder", "verify": "pytest -q", "worktree": str(tree)}, tree


def test_role_prepare_records_git_once_and_never_rereads_it(unprepared, srt):
    run, tree = unprepared
    adhoc.role_prepare(run, str(tree), "/clone/.git/worktrees/wt")
    assert run["tree_git_dir"] == "/clone/.git/worktrees/wt" and run["git_dir"] == "/clone/.git"
    assert run["git_pointer"] == "gitdir: /clone/.git/worktrees/wt\n"
    (tree / ".git").write_text("gitdir: /evil\n")
    adhoc.role_prepare(run, str(tree), "/evil")
    assert run["tree_git_dir"] == "/clone/.git/worktrees/wt" and run["git_dir"] == "/clone/.git"
    assert run["git_pointer"] == "gitdir: /clone/.git/worktrees/wt\n"


def test_the_repos_prepare_command_runs_once_inside_a_registry_only_wall(unprepared, srt, monkeypatch):
    run, tree = unprepared
    monkeypatch.setitem(config.settings, "role_prepare", ["o/r=uv sync --frozen"])
    adhoc.role_prepare(run, str(tree), "/clone/.git/worktrees/wt")
    assert [r["name"] for r in srt] == ["prepare", "untracked"]
    prepared = srt[0]
    assert prepared["command"] == "uv sync --frozen" and prepared["cwd"] == str(tree)
    assert prepared["contract"]["network"] == config.settings["role_prepare_domains"]
    assert prepared["contract"]["locked"] == [f"{tree}/.git"] and str(tree) in prepared["contract"]["writes"]
    assert srt[1]["contract"]["network"] == []
    directory = runs.run_dir(CARD)
    assert (directory / "prepared").read_text() == "uv sync --frozen"
    assert json.loads((directory / "untracked.json").read_text()) == ["?? .venv/"]
    adhoc.role_prepare(run, str(tree), "/clone/.git/worktrees/wt")
    assert [r["name"] for r in srt] == ["prepare", "untracked"]  # the marker: nothing runs a second time


def test_with_no_prepare_command_the_marker_is_still_written(unprepared, srt, monkeypatch):
    run, tree = unprepared
    adhoc.role_prepare(run, str(tree), "/clone/.git/worktrees/wt")
    assert [r["name"] for r in srt] == ["untracked"]
    monkeypatch.setitem(config.settings, "role_prepare", ["o/r=npm ci"])  # added after the agent may have run
    adhoc.role_prepare(run, str(tree), "/clone/.git/worktrees/wt")
    assert [r["name"] for r in srt] == ["untracked"]
    assert (runs.run_dir(CARD) / "prepared").read_text() == ""


def test_a_role_runs_stop_hook_saves_the_event_and_delivers_nothing(board, run1, monkeypatch):
    core.save_json(run1 / "run.json", {**RUN, "role": "coder", "verify": "pytest -q"})
    monkeypatch.setattr(adhoc, "finish", lambda run: pytest.fail("a hook must not run the finish"))
    before = len(board["calls"])
    assert fire(monkeypatch, "stop") == 0
    assert [p.name.split("-", 1)[1] for p in runs.pending(CARD)] == ["stop.json"]
    made = board["calls"][before:]
    assert not [c for c in made if c[0] in ("git", "gh") or "complete" in c or "block" in c]
