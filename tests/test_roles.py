"""roles: a role's contract, and the paths one run fills it with."""

from pathlib import Path

import pytest

from muster import config, core, roles, runs

RUN = {"card": "t_r1", "role": "coder", "worktree": "/wt", "git_dir": "/clone/.git", "repo": "o/r"}


def test_an_unknown_role_is_refused_by_name():
    with pytest.raises(core.LaunchError, match="tester.*coder.*debugger.*planner"):
        roles.get("tester")


def test_every_contract_has_the_same_keys():
    keys = {"tools", "reads", "writes", "locked", "network", "loopback", "outputs", "blocked", "done", "prompt"}
    assert all(set(role) == keys for role in roles.ROLES.values())
    assert {role["done"] for role in roles.ROLES.values()} <= {"verify", "report", "findings", "plan"}


def test_no_role_has_a_network_or_a_web_tool():
    for role in roles.ROLES.values():
        assert role["network"] == []
        assert not {"WebFetch", "WebSearch", "Agent", "NotebookEdit", "AskUserQuestion"} & set(role["tools"])


def test_a_coder_writes_the_worktree_and_its_cache_only():
    got = roles.resolve(RUN)
    cache = str(runs.run_dir("t_r1") / "cache")
    assert got["writes"] == ["/wt", cache]
    assert got["reads"] == ["/wt", "/clone/.git", cache]
    assert got["locked"] == ["/wt/.git"]  # the pointer to its git directory: muster's git must not be redirected
    assert got["blocked"] == "/wt/BLOCKED.md"


def test_home_and_musters_own_folders_are_hidden_from_every_role(monkeypatch):
    monkeypatch.setitem(config.settings, "gh_config_dir", "/bot/gh")
    hidden = roles.resolve(RUN)["hidden"]
    own = config.home() if config.standalone else core.hermes_home()
    assert hidden[0] == str(Path.home())
    assert {str(config.data_dir()), str(own), "/bot/gh"} <= set(hidden)
    assert len(hidden) == len(set(hidden))


def test_with_no_bot_login_configured_nothing_extra_is_hidden(monkeypatch):
    monkeypatch.setitem(config.settings, "gh_config_dir", "")
    own = config.home() if config.standalone else core.hermes_home()
    assert roles.hidden() == [str(Path.home()), str(config.data_dir()), str(own)]


def test_a_debugger_cannot_write_the_worktree_and_has_no_edit_tool():
    got = roles.resolve({**RUN, "role": "debugger"})
    scratch = str(runs.run_dir("t_r1") / "scratch")
    assert got["locked"] == ["/wt"]
    assert "/wt" not in got["writes"] and scratch in got["writes"]
    assert "Edit" not in got["tools"] and "Write" in got["tools"]  # Write reaches scratch only (claude.role_settings)
    assert got["outputs"] == [f"{scratch}/root-cause.md", f"{scratch}/repro.sh"]
    assert got["blocked"] == f"{scratch}/BLOCKED.md"


def test_sandbox_reads_are_added_to_every_roles_reads(monkeypatch):
    monkeypatch.setitem(config.settings, "sandbox_reads", ["~/.local/share/uv"])
    assert roles.resolve(RUN)["reads"][-1] == str(Path("~/.local/share/uv").expanduser())


def test_resolve_does_not_change_the_contract_in_code():
    before = repr(roles.ROLES)
    roles.resolve(RUN)["writes"].append("/elsewhere")
    assert repr(roles.ROLES) == before


@pytest.mark.parametrize("git_dir, want", [("/clone/.git/worktrees/fix-x", "/clone/.git"), ("/clone/.git", "/clone/.git"),
                                           ("/x/worktrees/.git", "/x/worktrees/.git")])
def test_common_git_dir(git_dir, want):
    assert roles.common_git_dir(git_dir) == Path(want)


def test_the_reviewer_is_the_debuggers_wall_plus_loopback():
    got = roles.ROLES["reviewer"]
    assert got == {**roles.ROLES["debugger"], "loopback": True, "outputs": [], "done": "findings",
                   "prompt": "role-reviewer"}
    assert roles.resolve({**RUN, "role": "reviewer"})["loopback"] is True
    assert roles.resolve(RUN)["loopback"] is False


def test_the_planner_writes_the_plans_folder_and_nothing_else_in_the_tree():
    assert roles.ROLES["planner"] == {
        "tools": ["Bash", "Read", "Edit", "Write", "Glob", "Grep"],
        "reads": ["{worktree}", "{git}", "{cache}", "{scratch}"],
        "writes": ["{worktree}/docs/plans", "{scratch}", "{cache}"],
        "locked": ["{worktree}/.git"], "network": [], "loopback": False, "outputs": [],
        "blocked": "{scratch}/BLOCKED.md", "done": "plan", "prompt": "role-planner"}
    got = roles.resolve({**RUN, "role": "planner"})
    assert got["writes"][0] == "/wt/docs/plans" and len(got["writes"]) == 3
    assert got["loopback"] is False


def test_reviewer_model_is_per_repo_and_defaults_to_sonnet(monkeypatch):
    assert roles.reviewer_model("o/r") == "sonnet"
    monkeypatch.setitem(config.settings, "reviewer_model", ["O/R=opus"])
    assert roles.reviewer_model("o/r") == "opus"
    assert roles.reviewer_model("o/other") == "sonnet"


def test_prepare_command_is_per_repo_and_case_insensitive(monkeypatch):
    monkeypatch.setitem(config.settings, "role_prepare", ["O/R=uv sync --frozen", "o/other=npm ci"])
    assert roles.prepare_command("o/r") == "uv sync --frozen"
    assert roles.prepare_command("o/none") is None


def test_a_tier_is_claudes_own_name_and_another_kinds_model_tiers_entry(monkeypatch):
    monkeypatch.setitem(config.settings, "model_tiers", ["sonnet=gpt-6.2-sol", " opus = gpt-6.2 "])
    assert roles.tier("claude", "sonnet") == "sonnet"  # identity: model_tiers is ignored for claude
    assert roles.tier("claude", "haiku") == "haiku"
    assert roles.tier("codex", "sonnet") == "gpt-6.2-sol"
    assert roles.tier("codex", "opus") == "gpt-6.2"
    assert roles.tier("codex", "gpt-x") == "gpt-x"  # not a tier name: as given
    assert roles.tier("codex", "") == ""  # the harness's own default
    with pytest.raises(core.LaunchError, match=r"model_tiers.*haiku"):
        roles.tier("codex", "haiku")
