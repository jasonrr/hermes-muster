"""role runs: a launch with --role walls its pane, and its hooks leave delivery to the flush."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import muster.adhoc as adhoc
import muster.cli as cli
import muster.config as config
import muster.core as core
import muster.hosts as hosts
import muster.hosts.herdr as herdr
import muster.publish as publish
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
        return "?? .venv/\0" if name == "untracked" else ""
    monkeypatch.setattr(sandbox, "run", fake)
    return ran


def launch(clone, role="coder", verify="pytest -q", branch="fix/x"):
    return adhoc.launch_run(clone["path"], branch, "Fix the thing", clone["brief"], role=role, verify=verify)


def test_an_unknown_role_fails_before_any_card(board, clone, srt):
    with pytest.raises(core.LaunchError, match="tester"):
        launch(clone, role="tester")
    assert not calls(board, "create")


def test_a_planner_runs_only_inside_a_pipeline(board, clone, srt):
    with pytest.raises(core.LaunchError, match="--role planner runs only inside a pipeline"):
        launch(clone, role="planner")
    assert not calls(board, "create")


def test_a_reviewer_runs_only_inside_a_pipeline(board, clone, srt):
    with pytest.raises(core.LaunchError, match="only inside a pipeline"):
        launch(clone, role="reviewer")
    assert not calls(board, "create")
    parser = argparse.ArgumentParser()
    cli.setup(parser)
    with pytest.raises(SystemExit):
        parser.parse_args(["launch", "--cwd", "c", "--branch", "fix/x", "--title", "t", "--brief", "b", "--role", "reviewer"])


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
    assert settings["sandbox"]["network"] == {"allowedDomains": [], "allowLocalBinding": False}
    assert settings["hooks"]["Stop"][0]["hooks"][0]["command"].endswith(f"hook --card {run['card']} stop")
    assert (directory / "cache").is_dir() and (directory / "scratch").is_dir()


def test_a_role_pane_starts_with_the_roles_tools_and_no_gh_login(board, clone, srt):
    run = launch(clone, role="debugger", verify=None)
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--permission-mode") + 1] == "dontAsk"
    assert start[start.index("--tools") + 1] == "Bash,Read,Write,Glob,Grep"
    assert "--strict-mcp-config" in start and start[start.index("--setting-sources") + 1] == ""
    env = run["launch"]["env"]
    assert not [pair for pair in env if pair.startswith("GH_CONFIG_DIR=")]
    assert {"GH_TOKEN=", "GITHUB_TOKEN=", "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1"} <= set(env)
    assert f"XDG_CACHE_HOME={runs.run_dir(run['card']) / 'cache'}" in env
    # git reads $XDG_CONFIG_HOME/git/ignore: there, not in the home folder the role cannot read.
    assert f"XDG_CONFIG_HOME={runs.run_dir(run['card']) / 'cache' / 'config'}" in env
    # Claude starts in a shell built from nothing, before herdr types it (hosts.herdr.start_agent).
    order = [c[:3] for c in board["calls"] if c[:3] in (["herdr", "pane", "run"], ["herdr", "agent", "start"])]
    assert order == [["herdr", "pane", "run"], ["herdr", "agent", "start"]]
    shell = next(c for c in board["calls"] if c[:3] == ["herdr", "pane", "run"])[-1]
    assert shell == f"exec {hosts.clean_env(env)} /bin/zsh -f"


def test_a_roles_shell_commands_find_the_worktrees_tools_first_as_the_verify_command_does(board, clone, srt):
    """Claude Code sources CLAUDE_ENV_FILE before each Bash command: PATH starts as sandbox.env's does. Claude
    itself is found on the shell's PATH, so a repo's node_modules/.bin/claude cannot replace it."""
    run = launch(clone)
    env = dict(pair.split("=", 1) for pair in run["launch"]["env"])
    script = runs.run_dir(run["card"]) / "env.sh"
    assert env["CLAUDE_ENV_FILE"] == str(script)
    got = subprocess.run(["/bin/bash", "-c", f'. "$0" && echo "$PATH"', str(script)],
                         env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True).stdout.strip()
    tree = run["worktree"]
    assert got == f"{tree}/.venv/bin:{tree}/node_modules/.bin:/usr/bin:/bin"
    assert sandbox.env(runs.run_dir(run["card"]), tree)["PATH"].startswith(f"{tree}/.venv/bin:{tree}/node_modules/.bin:")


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
    assert not [c for c in board["calls"] if c[:3] == ["herdr", "pane", "run"]]  # the tab's own shell, as before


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


@pytest.fixture
def coder(board, run1, srt, monkeypatch, tmp_path):
    """A launched coder run whose worktree is a real folder. Publish steps are recorded, not run; muster's git on
    the role worktree (publish.git_of) answers from the board's state, as `git -C` does for a run with no role."""
    tree = tmp_path / "wt"
    tree.mkdir()
    run = {**RUN, "role": "coder", "verify": "pytest -q", "worktree": str(tree),
           "tree_git_dir": "/clone/.git/worktrees/wt", "git_dir": "/clone/.git", "git_pointer": ""}
    core.save_json(run1 / "run.json", run)
    steps = []
    for name in ("refuse_merged", "stage", "exclude_untracked", "publish"):
        monkeypatch.setattr(publish, name, lambda r, name=name: steps.append(name))
    monkeypatch.setattr(sandbox, "run", lambda command, *rest: steps.append("verify") or "")
    inner = core.run

    def role_git(argv, env=None):
        if argv[:2] == ["git", "--git-dir"]:
            assert argv[:len(publish.git_of(run))] == publish.git_of(run), argv
            if argv[-2:] == ["rev-parse", "HEAD"]:
                return board["head"] + "\n"
            if "status" in argv:
                return board["dirty"]
            raise AssertionError(argv)
        return inner(argv)
    monkeypatch.setattr(core, "run", role_git)
    return {"run": run, "tree": tree, "steps": steps, "dir": run1}


def flush_stop(monkeypatch):
    fire(monkeypatch, "stop")
    runs.drain(CARD)


def test_a_passing_verify_stages_first_publishes_then_completes_on_the_pull_request(board, coder, monkeypatch):
    board["prs"] = [PR]
    flush_stop(monkeypatch)
    assert coder["steps"] == ["refuse_merged", "stage", "verify", "exclude_untracked", "publish"]
    assert board["cards"][CARD] == "done"


def test_the_verify_command_runs_in_the_worktree_inside_the_coders_own_wall(board, coder, monkeypatch):
    seen = []
    monkeypatch.setattr(sandbox, "run", lambda *args: seen.append(args) or "")
    adhoc.finish(coder["run"])
    [(command, cwd, contract, directory, name)] = seen
    assert (command, cwd, name) == ("pytest -q", coder["run"]["worktree"], "verify")
    assert contract["network"] == [] and contract["locked"] == [coder["run"]["worktree"] + "/.git"]
    assert directory == coder["dir"]


def test_a_failing_verify_publishes_nothing_and_stays_quiet(board, coder, monkeypatch):
    def fail(*args):
        raise core.CommandError("srt --settings: exit 1\n1 failed,   3 passed")
    monkeypatch.setattr(sandbox, "run", fail)
    flush_stop(monkeypatch)
    assert "publish" not in coder["steps"] and board["cards"][CARD] == "ready"
    assert coder["steps"][-1] == "exclude_untracked"  # a failed check's output stays out of the next attempt
    assert not runs.pending(CARD)  # delivered: a turn end is not a page
    assert adhoc.finish(coder["run"]) == (None, "the verify command failed: 1 failed, 3 passed")


def test_a_blocked_note_stops_the_finish_before_anything_runs(board, coder):
    (coder["tree"] / "BLOCKED.md").write_text("\nThe brief names\ta table that does not exist.\nMore.\n")
    assert adhoc.finish(coder["run"]) == (None, "the coder is blocked: The brief names a table that does not exist.")
    assert coder["steps"] == []


@pytest.mark.parametrize("text", ["", " \n\t\n"])
def test_an_empty_blocked_note_still_stops_the_finish(board, coder, text):
    (coder["tree"] / "BLOCKED.md").write_text(text)
    assert adhoc.finish(coder["run"]) == (None, "the coder is blocked: (no reason given)")
    assert coder["steps"] == []


def test_a_blocked_note_is_capped_before_it_reaches_a_person(board, coder):
    (coder["tree"] / "BLOCKED.md").write_text("x" * 5000)
    result, why = adhoc.finish(coder["run"])
    assert result is None and len(why) == len("the coder is blocked: ") + 300


def test_a_changed_git_pointer_stops_the_finish_before_any_git(board, coder):
    (coder["tree"] / ".git").write_text("gitdir: /evil\n")
    before = len(board["calls"])
    result, why = adhoc.finish(coder["run"])
    assert result is None and ".git file was changed" in why
    assert coder["steps"] == [] and len(board["calls"]) == before


@pytest.mark.parametrize("step", ["refuse_merged", "stage", "publish"])
def test_a_refusal_is_reported_and_nothing_later_runs(board, coder, monkeypatch, step):
    def refuse(run):
        raise core.LaunchError(f"{step} says no")
    monkeypatch.setattr(publish, step, refuse)
    assert adhoc.finish(coder["run"]) == (None, f"{step} says no")
    assert step not in coder["steps"] and "publish" not in coder["steps"]


def test_a_push_that_fails_is_reported_not_retried_every_minute(board, coder, monkeypatch):
    def down(run):
        raise core.CommandError("git --git-dir /g: exit 128\nremote: Permission denied")
    monkeypatch.setattr(publish, "publish", down)
    flush_stop(monkeypatch)
    assert not runs.pending(CARD) and board["cards"][CARD] == "ready"
    assert adhoc.finish(coder["run"]) == (None, "publishing failed: remote: Permission denied")


def test_github_not_answering_keeps_the_stop_for_the_next_flush(board, coder, monkeypatch):
    def down(run):
        raise core.CommandError("gh pr list: exit 1\nHTTP 502")
    monkeypatch.setattr(publish, "refuse_merged", down)
    flush_stop(monkeypatch)
    assert [p.name.split("-", 1)[1] for p in runs.pending(CARD)] == ["stop.json"]  # unknown is never success
    assert "verify" not in coder["steps"]  # the cheap check comes first: the verify command is not rerun each minute


def test_a_debugger_is_done_when_both_files_exist_and_is_never_published(board, coder, monkeypatch):
    run = {**coder["run"], "role": "debugger", "verify": None}
    core.save_json(coder["dir"] / "run.json", run)
    scratch = coder["dir"] / "scratch"
    scratch.mkdir()
    (scratch / "root-cause.md").write_text("The cache key omits the tenant.\n")
    assert adhoc.finish(run) == (None, "not written yet: repro.sh")
    (scratch / "repro.sh").write_text("  \n")
    assert adhoc.finish(run) == (None, "not written yet: repro.sh")  # empty does not count
    (scratch / "repro.sh").write_text("pytest tests/test_cache.py::test_tenant\n")
    flush_stop(monkeypatch)
    assert board["cards"][CARD] == "done"
    [complete] = calls(board, "complete")
    assert complete[7] == (f"Root cause written: {scratch / 'root-cause.md'} "
                           f"(the agent wrote repro.sh: read it before you run it)")
    assert coder["steps"] == []


def test_a_late_stop_after_done_republishes_a_coders_revision(board, coder, monkeypatch):
    board["prs"] = [PR]
    flush_stop(monkeypatch)
    flush_stop(monkeypatch)  # the ledger is done now
    assert coder["steps"].count("publish") == 2
    assert len(calls(board, "complete")) == 1


def test_a_late_stop_after_the_merge_publishes_nothing(board, coder, monkeypatch):
    board["prs"] = [PR]
    flush_stop(monkeypatch)

    def merged(run):
        raise core.LaunchError("the pull request is merged: nothing more is published from this run")
    monkeypatch.setattr(publish, "refuse_merged", merged)
    flush_stop(monkeypatch)
    assert coder["steps"].count("publish") == 1 and coder["steps"].count("verify") == 1
    assert not runs.pending(CARD)


def test_a_symlinked_blocked_note_is_not_read(board, coder, tmp_path):
    secret = tmp_path / "token.txt"  # a file the role cannot read; muster could
    secret.write_text("ghp_not_for_chat\n")
    (coder["tree"] / "BLOCKED.md").symlink_to(secret)
    result, why = adhoc.finish(coder["run"])
    assert "ghp_not_for_chat" not in (why or "")


def test_a_symlinked_report_does_not_count(board, coder):
    run = {**coder["run"], "role": "debugger", "verify": None}
    scratch = coder["dir"] / "scratch"
    scratch.mkdir()
    (scratch / "real.md").write_text("x\n")
    (scratch / "root-cause.md").symlink_to(scratch / "real.md")
    (scratch / "repro.sh").write_text("true\n")
    assert adhoc.finish(run) == (None, "not written yet: root-cause.md")


def test_a_clean_shell_that_never_starts_fails_the_start(monkeypatch):
    ran = []
    monkeypatch.setattr(core, "run", lambda argv: ran.append(argv) or json.dumps(
        {"result": {"process_info": {"foreground_processes": [{"argv": ["-zsh"]}]}}}))
    now = iter(range(0, 100, 5))
    monkeypatch.setattr(herdr, "clock", lambda: next(now))
    monkeypatch.setattr(herdr, "sleep", lambda s: None)
    with pytest.raises(core.CommandError, match="clean shell did not start"):
        herdr.start_agent("run-x", "claude", "w1:p1", ["claude"], ["A=1"], clean=True)
    assert not [argv for argv in ran if argv[1:3] == ["agent", "start"]]


def herdr_with(monkeypatch, foreground):
    """herdr's process-info answers foreground (a reply dict); every call is recorded."""
    ran = []
    monkeypatch.setattr(core, "run", lambda argv: ran.append(argv) or json.dumps(
        {"result": foreground} if argv[1:3] == ["pane", "process-info"] else {"result": {}}))
    return ran


def test_a_clean_start_types_nothing_into_a_pane_whose_claude_is_already_booting(monkeypatch):
    ran = herdr_with(monkeypatch, {"process_info": {"foreground_processes": [{"argv": ["claude", "--model", "x"]}]}})
    herdr.start_agent("run-x", "claude", "w1:p1", ["claude"], ["A=1"], clean=True)
    assert [argv[1:3] for argv in ran if argv[1:3] != ["pane", "process-info"]] == [["agent", "start"]]


def test_herdr_starts_the_kind_itself_and_refuses_a_wrapper(monkeypatch):
    ran = herdr_with(monkeypatch, {})
    with pytest.raises(core.CommandError, match="herdr host starts pi itself.*wrapper"):
        herdr.start_agent("run-x", "pi", "w1:p1", ["srt", "--settings", "x.json", "--", "pi"], [])
    assert ran == []


@pytest.mark.parametrize("reply", [{}, {"process_info": {"foreground_processes": []}}])
def test_a_clean_start_refuses_a_pane_herdr_cannot_describe(monkeypatch, reply):
    ran = herdr_with(monkeypatch, reply)
    with pytest.raises(core.CommandError, match="cannot tell"):
        herdr.start_agent("run-x", "claude", "w1:p1", ["claude"], ["A=1"], clean=True)
    assert [argv for argv in ran if argv[1:3] != ["pane", "process-info"]] == []


def codex_launch(clone, board, role="coder", verify="pytest -q", model=None):
    board["world"].kind = "codex"
    return adhoc.launch_run(clone["path"], "fix/x", "Fix the thing", clone["brief"], role=role, verify=verify,
                            model=model, agent="codex")


def test_a_codex_role_starts_walled_with_its_own_tmp_and_codex_home(board, clone, srt):
    run = codex_launch(clone, board)
    directory = runs.run_dir(run["card"])
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--kind") + 1] == "codex"
    assert "--dangerously-bypass-approvals-and-sandbox" not in start and "--sandbox" not in start
    assert 'default_permissions="muster"' in start and 'approval_policy="never"' in start
    saved = json.loads((directory / "settings.json").read_text())["argv"]
    wall = next(v for v in saved if v.startswith("permissions.muster="))
    assert json.dumps(run["worktree"]) + '="write"' in wall and json.dumps(run["worktree"] + "/.git") + '="read"' in wall
    assert json.dumps(os.environ["CODEX_HOME"]) + '="deny"' in wall
    env = dict(pair.split("=", 1) for pair in run["launch"]["env"])
    assert env["TMPDIR"] == str(directory / "cache" / "tmp") and (directory / "cache" / "tmp").is_dir()
    assert env["CODEX_HOME"] == os.environ["CODEX_HOME"]  # conftest's, never the operator's
    assert {"GH_TOKEN", "GITHUB_TOKEN", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"} <= set(env)
    shell = next(c for c in board["calls"] if c[:3] == ["herdr", "pane", "run"])[-1]
    assert shell == f"exec {hosts.clean_env(run['launch']['env'])} /bin/zsh -f"  # the pairs reach the clean pane


def test_a_codex_debugger_launches_and_a_claude_roles_pairs_are_unchanged(board, clone, srt):
    run = codex_launch(clone, board, role="debugger", verify=None)
    assert run["role"] == "debugger" and run["launch"]["kind"] == "codex"
    assert not [p for p in adhoc.role_env(run["card"]) if p.startswith(("TMPDIR=", "CODEX_HOME="))]


def test_a_codex_role_with_a_tier_model_and_no_entry_is_refused_before_any_card(board, clone, srt, monkeypatch):
    with pytest.raises(core.LaunchError, match=r"model_tiers.*opus"):
        codex_launch(clone, board, model="opus")
    assert calls(board, "create") == []
    monkeypatch.setitem(config.settings, "model_tiers", ["opus=gpt-big"])
    run = codex_launch(clone, board, model="opus")
    assert run["launch"]["model"] == "gpt-big"


def test_a_codex_role_is_refused_before_any_card_when_the_base_ships_codex_settings(board, clone, srt):
    board["world"].on_base.add(".codex")
    with pytest.raises(core.LaunchError, match=r"\.codex is on origin/main"):
        codex_launch(clone, board)
    assert calls(board, "create") == [] and not board["world"].worktrees


def test_a_codex_role_is_refused_before_any_card_when_the_codex_config_does_not_parse(board, clone, srt):
    home = Path(os.environ["CODEX_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text("[mcp_servers\n")
    with pytest.raises(core.LaunchError, match="config.toml"):
        codex_launch(clone, board)
    assert calls(board, "create") == []


def test_a_codex_role_whose_checkout_has_codex_settings_starts_no_agent(board, clone, srt, monkeypatch):
    real = adhoc.role_prepare

    def prepare(run, path, git_dir):  # the checkout as a .codex the base check could not see would give it
        (Path(path) / ".codex").mkdir(exist_ok=True)
        return real(run, path, git_dir)
    monkeypatch.setattr(adhoc, "role_prepare", prepare)
    with pytest.raises(core.LaunchError, match=r"\.codex"):
        codex_launch(clone, board)
    assert not [c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]


NEUTRAL = [(", and you have no Edit tool", ""), ("The Write tool and shell commands", "File edits and shell commands"),
           (" with the Write tool", "")]
CLAUDE_TOOL_WORDS = {
    "role-coder": [], "role-planner": [],
    "role-reviewer": [", and you have no Edit tool. The Write tool and shell commands work\n  only under",
                      "Write it with the Write tool,\nas JSON"],
    "role-debugger": [", and you have no Edit tool. The Write tool and shell commands work\n  only under",
                      "Write your two files with the Write tool."],
}
TICK = chr(96)  # a backtick: the prompts put paths and commands in code spans


@pytest.mark.parametrize("prompt, work", [("role-coder", "cache"), ("role-debugger", "scratch"),
                                          ("role-reviewer", "scratch"), ("role-planner", "scratch")])
def test_role_prompts_fill_claudes_passages_for_claude_only(prompt, work):
    run = {"card": "t_1", "repo": "o/r", "branch": "fix/x", "base": "main", "verify": "pytest -q"}
    claude_text = adhoc.role_footer({**run, "launch": {"kind": "claude"}}, {"prompt": prompt})
    codex_text = adhoc.role_footer({**run, "launch": {"kind": "codex"}}, {"prompt": prompt})
    lines = claude_text.splitlines()
    check = next(line for line in lines if "command check" in line)
    assert check.startswith("- A shell line can be refused by Claude Code's command check")
    assert f"do throwaway work under {TICK}{runs.run_dir('t_1') / work}{TICK}" in check
    assert lines[lines.index(check) - 1].endswith("The human is told.")  # right after the "cannot ask" bullet
    for words in CLAUDE_TOOL_WORDS[prompt]:
        assert words in claude_text
    paths = next(line for line in codex_text.splitlines() if "by their path" in line)
    assert paths.startswith("- ") and f"{TICK}.venv/bin/" in paths and f"{TICK}node_modules/.bin/" in paths
    want = claude_text.replace(check, paths)
    for old, new in NEUTRAL:
        want = want.replace(old, new)
    assert codex_text == want  # nothing else differs, and no blank line or bare placeholder is left
    assert "Claude" not in codex_text and "Write tool" not in codex_text and "Edit tool" not in codex_text
    assert "$" not in codex_text  # no unfilled placeholder: no role prompt has a literal $ today
    assert adhoc.role_footer({**run, "launch": {}}, {"prompt": prompt}) == claude_text  # a record from before kinds
