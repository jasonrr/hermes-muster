import os
import shutil
import subprocess

import pytest

import muster.config as config
import muster.hosts as hosts


def test_a_record_without_a_host_is_herdrs():
    assert hosts.of({}).NAME == "herdr"
    assert hosts.of(None).NAME == "herdr"


def test_a_record_names_its_host_itself_or_through_its_launch():
    assert hosts.of({"host": "orca"}).NAME == "orca"
    assert hosts.of({"launch": {"host": "orca"}}).NAME == "orca"


def test_an_unknown_host_is_a_config_error():
    with pytest.raises(config.ConfigError, match="host 'tmux' is not one of herdr, orca, herdr-core"):
        hosts.get("tmux")


def test_herdr_core_is_a_host():
    assert hosts.get("herdr-core").NAME == "herdr-core"
    assert hosts.of({"host": "herdr-core"}).NAME == "herdr-core"


def test_configured_follows_the_setting(monkeypatch):
    monkeypatch.setitem(config.settings, "host", "orca")
    assert hosts.configured().NAME == "orca"


def test_program_names_the_program():
    assert hosts.program("-/bin/zsh -l") == "zsh"
    assert hosts.program("/usr/local/bin/claude --model x") == "claude"
    assert hosts.program("") == ""
    assert hosts.program("-zsh") == "zsh"  # a login shell's argv0, with no path


def test_git_worktrees_reads_the_porcelain_main_first_unlinked_with_short_branches(monkeypatch):
    porcelain = ("worktree /c\nHEAD a\nbranch refs/heads/main\n\nworktree /w/x\nHEAD b\nbranch refs/heads/fix/x\n\n"
                 "worktree /w/d\nHEAD c\ndetached\n")
    monkeypatch.setattr(hosts.core, "run", lambda argv: porcelain)
    assert hosts.git_worktrees("/c") == [
        {"path": "/c", "branch": "main", "is_linked_worktree": False},
        {"path": "/w/x", "branch": "fix/x", "is_linked_worktree": True},
        {"path": "/w/d", "branch": None, "is_linked_worktree": True}]


@pytest.mark.parametrize("command, expect", [
    ("tally mcp", True), ("node /x/langserver.index.js", True), ("/usr/bin/pyright-langserver --stdio", True),
    ("foo-mcp --x", True), ("rust-analyzer-lsp", True), ("sleep mcp", True), ("sleep 100", False),
    ("npm run dev", False), ("python -m mcp", False)])
def test_a_helper_is_named_by_its_program_or_first_argument_only(command, expect):
    assert hosts.helper(command) is expect


def test_a_delivered_prompt_is_working_blocked_or_done_and_ready_is_idle_or_done():
    assert set(hosts.DELIVERED) == {"working", "blocked", "done"} and set(hosts.READY) == {"idle", "done"}


def test_clean_env_takes_the_basics_from_the_shell_and_quotes_the_pairs():
    assert hosts.clean_env(["A=1", "B=two words"]) == \
        """env -i PATH="$PATH" HOME="$HOME" TERM="$TERM" LANG="$LANG" A=1 'B=two words'"""


@pytest.mark.parametrize("shell", [["/bin/zsh", "-fc"], ["/bin/bash", "-c"]])
def test_a_clean_line_hides_what_the_shell_exports_and_the_plain_line_does_not(shell):
    """The role pane's line, run for real: a marker the launching shell exports never reaches the command."""
    if not shutil.which(shell[0]):
        pytest.skip(f"{shell[0]} is not installed")
    probe = "/bin/sh -c 'echo ${MUSTER_MARKER-absent} $A $HOME'"
    env = {**os.environ, "MUSTER_MARKER": "leak"}

    def typed(line):
        return subprocess.run([*shell, line], env=env, capture_output=True, text=True, check=True).stdout.split()
    assert typed(f"{hosts.clean_env(['A=1'])} {probe}") == ["absent", "1", os.environ["HOME"]]
    assert typed(f"env A=1 {probe}") == ["leak", "1", os.environ["HOME"]]  # a launch with no role, as before
