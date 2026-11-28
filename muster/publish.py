"""publish: a role run's commit, push and pull request, made by muster in its own process.

A role cannot write the git directory or the worktree's .git file, and holds no login. Muster still trusts neither:
its git commands on a role worktree name the git directory recorded at launch (git_of), hooks are off, and a commit
reads only the clone's own config. Every step reads state first, so a replayed finish repeats nothing.
"""

import json
import os
from pathlib import Path

from . import config, core, runs

SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "diff.ignoreSubmodules=all"]
HELPER = ["-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]


def git_of(run):
    """git for a role worktree: the git directory recorded before the agent ran, never what its .git file says now.
    diff.ignoreSubmodules: status must not start a git process inside a directory the role made."""
    return ["git", "--git-dir", run["tree_git_dir"], "--work-tree", run["worktree"], *SAFE]


def guard(run):
    """Raises LaunchError unless the worktree's .git file is the one recorded at launch. The wall denies writing it;
    this is the second check, before muster runs anything on the worktree."""
    pointer = Path(run["worktree"]) / ".git"
    now = pointer.read_text(errors="replace") if pointer.is_file() and not pointer.is_symlink() else None
    if now != run["git_pointer"] and not (now is None and run["git_pointer"] == "" and not pointer.exists()):
        raise core.LaunchError("the worktree's .git file was changed: nothing is run or published")


def repo_only_env():
    """git reads the clone's config and nothing from the operator's home or the machine."""
    return {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def bot_env():
    """The bot's gh login when one is configured (as launcher.pane_env gives a builder), else the operator's own."""
    if not config.settings["gh_config_dir"]:
        return dict(os.environ)
    return {**os.environ, "GH_CONFIG_DIR": str(core.gh_config_dir()), "GH_TOKEN": "", "GITHUB_TOKEN": ""}


def body(run):
    return (f"Written by a muster {run['role']} run (card {run['card']}), which had no network and no GitHub login. "
            f"Muster ran `{run['verify']}` inside the same wall, then made this commit and pull request itself.")


def open_prs(run):
    return [pr for pr in json.loads(core.run(
        ["gh", "pr", "list", "-R", run["repo"], "--head", run["branch"], "--state", "all", "--json", "url,state"],
        env=bot_env())) if pr["state"] in ("OPEN", "MERGED")]


def refuse_merged(run):
    if any(pr["state"] == "MERGED" for pr in open_prs(run)):
        raise core.LaunchError("the pull request is merged: nothing more is published from this run")


def untracked(listed):
    """The untracked entries of `git status --porcelain -z`: "?? <path>", unquoted, whatever the name holds."""
    return [entry for entry in listed.split("\0") if entry.startswith("?? ")]


def exclude_untracked(run):
    """Add what is untracked now to the list stage leaves out. Called after the verify command: what the check
    wrote (a junit.xml, a coverage report) is never published, by this finish or a replayed one."""
    path = runs.run_dir(run["card"]) / "untracked.json"
    before = json.loads(path.read_text()) if path.is_file() else []
    now = untracked(core.run([*git_of(run), "status", "--porcelain", "-z", "--untracked-files=normal"],
                             env=repo_only_env()))
    core.save_json(path, list(dict.fromkeys(before + now)))


def stage(run):
    """Stage what the role changed. Paths that were untracked before the agent started stay out (role_prepare's
    list: a .venv, node_modules). A nested repository is refused: git would record it as a submodule."""
    git = git_of(run)
    listed = runs.run_dir(run["card"]) / "untracked.json"
    before = json.loads(listed.read_text()) if listed.is_file() else []
    skip = [f":(exclude,top,literal){line[3:].rstrip('/')}" for line in before]
    try:
        core.run([*git, "add", "-A", *(["--", ":/", *skip] if skip else [])], env=repo_only_env())
    except core.CommandError as error:  # a nested repository with no commit: git refuses it, and will again
        raise core.LaunchError(f"git could not stage the changes: {' '.join(str(error).split())[-300:]}") from None
    # --ignore-submodules=none: SAFE hides gitlinks from diffs, and this one must see them. A cached diff compares
    # the index with HEAD only; it starts no git inside the nested repository.
    raw = core.run([*git, "diff", "--cached", "--raw", "--no-renames", "--ignore-submodules=none"],
                   env=repo_only_env())
    nested = [line.split("\t", 1)[-1] for line in raw.splitlines() if line.split()[1:2] == ["160000"]]
    if nested:
        core.run([*git, "reset", "-q"], env=repo_only_env())
        raise core.LaunchError(f"a nested git repository cannot be published: {nested[0][:200]}")


def publish(run):
    git = git_of(run)
    if core.run([*git, "diff", "--cached", "--name-only"], env=repo_only_env()).strip():
        # The author is the operator's, read from their own config; the commit itself reads only the clone's.
        name = core.run(["git", "-C", run["clone"], "config", "user.name"]).strip()
        email = core.run(["git", "-C", run["clone"], "config", "user.email"]).strip()
        core.run([*git, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "--no-verify",
                  "-m", run["title"]], env=repo_only_env())
    if core.run([*git, "rev-list", "--count", f"origin/{run['base']}..HEAD"], env=repo_only_env()).strip() == "0":
        raise core.LaunchError(f"the {run['role']} changed nothing: there is nothing to publish")
    core.run([*git, *HELPER, "push", "origin", f"HEAD:refs/heads/{run['branch']}"], env=bot_env())
    if not open_prs(run):
        core.run(["gh", "pr", "create", "-R", run["repo"], "--head", run["branch"], "--base", run["base"],
                  "--title", run["title"], "--body", body(run)], env=bot_env())
