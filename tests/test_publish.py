"""publish: muster's own commit, push and pull request for a role run. Each step reads state first."""

import json
import subprocess
from pathlib import Path

import pytest

from muster import config, core, publish, runs

RUN = {"card": "t_r1", "repo": "o/r", "clone": "/clone", "worktree": "/wt", "branch": "feat/x", "base": "main",
       "title": "Add the thing", "role": "coder", "verify": "pytest -q",
       "tree_git_dir": "/clone/.git/worktrees/wt", "git_dir": "/clone/.git", "git_pointer": ""}
GIT = ["git", "--git-dir", "/clone/.git/worktrees/wt", "--work-tree", "/wt", "-c", "core.hooksPath=/dev/null",
       "-c", "core.fsmonitor=false", "-c", "diff.ignoreSubmodules=all"]


@pytest.fixture
def git(monkeypatch):
    state = {"calls": [], "changed": ["app.py"], "staged": [], "raw": "", "ahead": "1\n", "prs": [],
             "view": {"body": "old", "isDraft": True, "comments": []}}

    def fake(argv, env=None):
        state["calls"].append({"argv": argv, "env": env})
        if argv[0] == "git" and argv[-2:] == ["config", "user.name"]:
            return "Bot\n"
        if argv[0] == "git" and argv[-2:] == ["config", "user.email"]:
            return "bot@example.com\n"
        if argv[0] == "git" and "add" in argv:
            state["staged"] += state["changed"]
            state["changed"] = []
            return ""
        if argv[0] == "git" and "--raw" in argv:
            return state["raw"]
        if argv[0] == "git" and "--name-only" in argv:
            return "".join(f"{p}\n" for p in state["staged"])
        if argv[0] == "git" and "commit" in argv:
            state["staged"] = []
            return ""
        if argv[0] == "git" and "rev-list" in argv:
            return state["ahead"]
        if argv[0] == "git" and "status" in argv:
            return state.get("status", "")
        if argv[0] == "git":
            return ""
        if argv[:3] == ["gh", "pr", "list"]:
            return json.dumps(state["prs"])
        if argv[:3] == ["gh", "pr", "view"]:
            return json.dumps(state["view"])
        if argv[:2] == ["gh", "pr"] and argv[2] in ("edit", "comment", "ready"):
            return ""
        if argv[:3] == ["gh", "pr", "create"]:
            state["prs"].append({"url": "https://github.com/o/r/pull/9", "state": "OPEN"})
            return "https://github.com/o/r/pull/9\n"
        raise AssertionError(argv)
    monkeypatch.setattr(core, "run", fake)
    return state


def argvs(state, word):
    return [c for c in state["calls"] if word in c["argv"]]


def test_git_of_never_asks_the_worktree_where_its_git_directory_is():
    assert publish.git_of(RUN) == GIT
    assert "-C" not in publish.git_of(RUN)


def test_guard_refuses_a_changed_or_missing_git_pointer(tmp_path):
    run = {**RUN, "worktree": str(tmp_path), "git_pointer": "gitdir: /clone/.git/worktrees/wt\n"}
    with pytest.raises(core.LaunchError, match=".git file"):
        publish.guard(run)  # missing
    (tmp_path / ".git").write_text("gitdir: /clone/.git/worktrees/wt\n")
    publish.guard(run)
    (tmp_path / ".git").write_text("gitdir: /somewhere/else\n")
    with pytest.raises(core.LaunchError, match=".git file"):
        publish.guard(run)
    (tmp_path / ".git").unlink()
    (tmp_path / "real").write_text("gitdir: /clone/.git/worktrees/wt\n")
    (tmp_path / ".git").symlink_to(tmp_path / "real")
    with pytest.raises(core.LaunchError, match=".git file"):
        publish.guard(run)


def test_stage_adds_everything_when_nothing_was_untracked_at_launch(git):
    publish.stage(RUN)
    [add] = argvs(git, "add")
    assert add["argv"] == [*GIT, "add", "-A"]
    assert add["env"]["GIT_CONFIG_GLOBAL"] == "/dev/null" and add["env"]["GIT_CONFIG_NOSYSTEM"] == "1"


def test_stage_leaves_out_what_was_untracked_before_the_agent_started(git):
    core.save_json(runs.run_dir("t_r1") / "untracked.json", ["?? .venv/", "?? node_modules/", "?? odd name", "?? gone/"])
    git["status"] = "?? .venv/\0?? node_modules/\0?? odd name\0?? new.py\0"  # gone/: ignored or deleted since
    publish.stage(RUN)
    [add] = argvs(git, "add")
    assert add["argv"] == [*GIT, "add", "-A", "--", ":/", ":(exclude,top,literal).venv",
                           ":(exclude,top,literal)node_modules", ":(exclude,top,literal)odd name"]


def test_stage_refuses_a_nested_repository_and_unstages(git):
    git["raw"] = ":000000 160000 0000000 abc1234 A\tsub\n:100644 100644 aaa bbb M\tapp.py\n"
    with pytest.raises(core.LaunchError, match="nested git repository.*sub"):
        publish.stage(RUN)
    assert argvs(git, "reset")[0]["argv"] == [*GIT, "reset", "-q"]


def test_refuse_merged(git):
    publish.refuse_merged(RUN)
    git["prs"] = [{"url": "https://github.com/o/r/pull/9", "state": "MERGED"}]
    with pytest.raises(core.LaunchError, match="merged"):
        publish.refuse_merged(RUN)


def test_publish_commits_what_is_staged_pushes_and_opens_one_pull_request(git):
    publish.stage(RUN)
    publish.publish(RUN)
    [commit], [push], [create] = (argvs(git, w) for w in ("commit", "push", "create"))
    assert commit["argv"] == [*GIT, "-c", "user.name=Bot", "-c", "user.email=bot@example.com", "commit", "-q",
                              "--no-verify", "-m", "Add the thing"]
    assert commit["env"]["GIT_CONFIG_GLOBAL"] == "/dev/null" and commit["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert push["argv"] == [*GIT, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                            "push", "origin", "HEAD:refs/heads/feat/x"]
    assert create["argv"][3:] == ["-R", "o/r", "--head", "feat/x", "--base", "main", "--title", "Add the thing",
                                 "--body", publish.body(RUN)]
    order = [c["argv"] for c in git["calls"]]
    assert order.index(commit["argv"]) < order.index(push["argv"]) < order.index(create["argv"])


def test_push_and_pr_use_the_bot_login(git):
    publish.stage(RUN)
    publish.publish(RUN)
    for call in argvs(git, "push") + argvs(git, "create"):
        assert call["env"]["GH_CONFIG_DIR"] == str(core.gh_config_dir())
        assert call["env"]["GH_TOKEN"] == "" and call["env"]["GITHUB_TOKEN"] == ""


def test_with_no_bot_login_the_operators_own_environment_is_used(git, monkeypatch):
    monkeypatch.setitem(config.settings, "gh_config_dir", "")
    monkeypatch.setenv("GH_TOKEN", "mine")
    monkeypatch.delenv("GH_CONFIG_DIR", raising=False)
    publish.stage(RUN)
    publish.publish(RUN)
    [push] = argvs(git, "push")
    assert push["env"]["GH_TOKEN"] == "mine" and "GH_CONFIG_DIR" not in push["env"]


def test_a_replay_after_a_crash_between_add_and_commit_commits_once(git):
    publish.stage(RUN)  # the first attempt staged, then died
    publish.stage(RUN)
    publish.publish(RUN)
    assert len(argvs(git, "commit")) == 1


def test_a_replay_after_the_commit_commits_nothing_and_opens_nothing(git):
    git["changed"] = []
    git["prs"] = [{"url": "https://github.com/o/r/pull/9", "state": "OPEN"}]
    publish.stage(RUN)
    publish.publish(RUN)
    assert not argvs(git, "commit") and not argvs(git, "create")
    assert len(argvs(git, "push")) == 1  # a push of what is already there changes nothing


def test_nothing_to_publish_is_refused_before_any_push(git):
    git["changed"], git["ahead"] = [], "0\n"
    with pytest.raises(core.LaunchError, match="changed nothing"):
        publish.publish(RUN)
    assert not argvs(git, "push") and not argvs(git, "create")


def test_publish_takes_a_message_a_draft_flag_and_a_body(git):
    publish.stage(RUN)
    publish.publish(RUN, message="Task 1: X", draft=True, pr_body="B")
    assert argvs(git, "commit")[0]["argv"][-2:] == ["-m", "Task 1: X"]
    create = argvs(git, "create")[0]["argv"]
    assert create[-3:] == ["--body", "B", "--draft"] and "Add the thing" in create


def test_head_reads_rev_parse(git):
    publish.head(RUN)
    assert git["calls"][-1]["argv"] == [*GIT, "rev-parse", "HEAD"]


OPEN = [{"url": "https://github.com/o/r/pull/9", "state": "OPEN"}]


def test_pr_url_is_the_open_one(git):
    assert publish.pr_url(RUN) is None
    git["prs"] = [{"url": "m", "state": "MERGED"}, *OPEN]
    assert publish.pr_url(RUN) == OPEN[0]["url"]


def test_set_body_edits_only_on_a_difference(git):
    git["prs"] = OPEN
    publish.set_body(RUN, "old")
    assert not argvs(git, "edit")
    publish.set_body(RUN, "new")
    [edit] = argvs(git, "edit")
    assert edit["argv"] == ["gh", "pr", "edit", OPEN[0]["url"], "-R", "o/r", "--body", "new"]
    assert edit["env"]["GH_CONFIG_DIR"] == str(core.gh_config_dir())
    view = argvs(git, "view")[-1]
    assert view["argv"][-1] == "body,isDraft"


def test_ready_only_when_it_is_a_draft(git):
    git["prs"] = OPEN
    publish.ready(RUN)
    assert argvs(git, "ready")[0]["argv"] == ["gh", "pr", "ready", OPEN[0]["url"], "-R", "o/r"]
    git["view"]["isDraft"] = False
    publish.ready(RUN)
    assert len(argvs(git, "ready")) == 1


def test_comment_posts_once_per_marker(git):
    git["prs"] = OPEN
    publish.comment(RUN, "hi", "review-1")
    [post] = argvs(git, "comment")
    assert post["argv"][-1] == "hi\n\n<!-- muster:review-1 -->"
    git["view"]["comments"] = [{"body": post["argv"][-1]}]
    publish.comment(RUN, "hi", "review-1")
    assert len(argvs(git, "comment")) == 1
    with pytest.raises(core.LaunchError, match="marker"):
        publish.comment(RUN, "hi", "Bad Marker")


@pytest.mark.parametrize("call", [lambda: publish.set_body(RUN, "x"), lambda: publish.ready(RUN),
                                  lambda: publish.comment(RUN, "x", "m")])
def test_pr_calls_refuse_without_an_open_pull_request(git, call):
    with pytest.raises(core.LaunchError, match="no open pull request"):
        call()


def sh(*argv, cwd):
    return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True).stdout


def real_tree(tmp_path):
    """A real clone with a linked worktree, as a role run records it at launch."""
    clone, tree = tmp_path / "clone", tmp_path / "wt"
    clone.mkdir()
    sh("git", "init", "-q", "-b", "main", ".", cwd=clone)
    (clone / "app.py").write_text("x = 1\n")
    sh("git", "add", "-A", cwd=clone)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "first", cwd=clone)
    sh("git", "worktree", "add", "-q", "-b", "feat/x", str(tree), cwd=clone)
    tree_git_dir = sh("git", "rev-parse", "--absolute-git-dir", cwd=tree).strip()
    return {**RUN, "clone": str(clone), "worktree": str(tree), "tree_git_dir": tree_git_dir,
            "git_dir": str(clone / ".git"), "git_pointer": (tree / ".git").read_text()}


def test_a_real_nested_repository_is_refused_unstaged_and_runs_nothing(tmp_path):
    run = real_tree(tmp_path)
    nest, marker = Path(run["worktree"]) / "nest", tmp_path / "ran"
    nest.mkdir()
    sh("git", "init", "-q", ".", cwd=nest)
    (nest / "f").write_text("f\n")
    sh("git", "add", "f", cwd=nest)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "n", cwd=nest)
    sh("git", "config", "core.fsmonitor", f"touch {marker}", cwd=nest)  # would run as muster if git looked inside
    with pytest.raises(core.LaunchError, match="nested git repository.*nest"):
        publish.stage(run)
    assert "160000" not in sh(*publish.git_of(run), "ls-files", "-s", cwd=tmp_path)
    assert not marker.exists()


def test_a_nested_repository_with_no_commit_is_a_refusal_not_a_retry(tmp_path):
    run = real_tree(tmp_path)
    nest = Path(run["worktree"]) / "nest"
    nest.mkdir()
    sh("git", "init", "-q", ".", cwd=nest)
    (nest / "f").write_text("f\n")
    with pytest.raises(core.LaunchError, match="nest"):
        publish.stage(run)


def test_untracked_names_with_spaces_or_accents_stay_out(tmp_path):
    run = real_tree(tmp_path)
    tree = Path(run["worktree"])
    (tree / "my notes.env").write_text("secret\n")
    (tree / "café.txt").write_text("x\n")
    listed = sh(*publish.git_of(run), "status", "--porcelain", "-z", "--untracked-files=normal", cwd=tmp_path)
    core.save_json(runs.run_dir(run["card"]) / "untracked.json", publish.untracked(listed))
    (tree / "new.py").write_text("y = 2\n")
    publish.stage(run)
    assert sh(*publish.git_of(run), "diff", "--cached", "--name-only", "-z", cwd=tmp_path).split("\0") == ["new.py", ""]


def test_what_the_verify_command_leaves_untracked_is_never_published(tmp_path):
    run = real_tree(tmp_path)
    tree = Path(run["worktree"])
    (tree / "new.py").write_text("y = 2\n")
    publish.stage(run)
    (tree / "junit.xml").write_text("<testsuite/>\n")  # what the check wrote
    publish.exclude_untracked(run)
    publish.stage(run)  # a replayed finish
    assert sh(*publish.git_of(run), "diff", "--cached", "--name-only", cwd=tmp_path).split() == ["new.py"]
    (tree / "junit.xml").unlink()  # a later check run leaves another file; the list keeps the first one too
    (tree / "cov.xml").write_text("<coverage/>\n")
    publish.exclude_untracked(run)
    (tree / "junit.xml").write_text("<testsuite/>\n")
    publish.stage(run)
    assert sh(*publish.git_of(run), "diff", "--cached", "--name-only", cwd=tmp_path).split() == ["new.py"]


def test_a_left_out_path_the_repo_now_ignores_does_not_break_staging(tmp_path):
    """Seen live 2026-11-28: the check wrote __pycache__/ (left out), then a coder added it to .gitignore, and git
    refused the whole stage because the exclude pathspec named an ignored path."""
    run = real_tree(tmp_path)
    tree = Path(run["worktree"])
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "x.pyc").write_text("bytes\n")
    publish.exclude_untracked(run)
    (tree / ".gitignore").write_text("__pycache__/\n")
    (tree / "new.py").write_text("y = 2\n")
    publish.stage(run)
    assert sorted(sh(*publish.git_of(run), "diff", "--cached", "--name-only", cwd=tmp_path).split()) == [".gitignore", "new.py"]


def test_discard_drops_changes_and_new_files_but_not_what_was_untracked_before(tmp_path):
    run = real_tree(tmp_path)
    tree = Path(run["worktree"])
    (tree / "keep.env").write_text("secret\n")
    core.save_json(runs.run_dir(run["card"]) / "untracked.json", ["?? keep.env"])
    (tree / "app.py").write_text("x = 2\n")
    (tree / "new.py").write_text("y = 2\n")
    publish.discard(run)
    assert (tree / "app.py").read_text() == "x = 1\n" and not (tree / "new.py").exists()
    assert (tree / "keep.env").exists()


def test_discard_guards_first_and_a_nested_repository_still_refuses(tmp_path):
    run = real_tree(tmp_path)
    with pytest.raises(core.LaunchError, match=".git file"):
        publish.discard({**run, "git_pointer": "gitdir: elsewhere\n"})
    nest = Path(run["worktree"]) / "nest"
    nest.mkdir()
    sh("git", "init", "-q", ".", cwd=nest)
    (nest / "f").write_text("f\n")
    with pytest.raises(core.LaunchError, match="nest"):
        publish.discard(run)


def test_comment_matches_the_marker_only_as_the_last_line(git):
    git["prs"] = OPEN
    git["view"]["comments"] = [{"body": "quoting <!-- muster:review-1 --> in a review\n\nmore"}]
    publish.comment(RUN, "hi", "review-1")
    assert len(argvs(git, "comment")) == 1


def test_comment_cuts_a_long_text_and_keeps_the_marker(git):
    git["prs"] = OPEN
    publish.comment(RUN, "x" * 70000, "review-1")
    [post] = argvs(git, "comment")
    assert post["argv"][-1] == "x" * 60000 + "\n\n(cut: too long for one comment)\n\n<!-- muster:review-1 -->"


def test_discard_saves_what_it_drops_as_a_patch(tmp_path):
    run = real_tree(tmp_path)
    tree = Path(run["worktree"])
    publish.discard(run)  # nothing to drop: no patch
    assert not list(runs.run_dir(run["card"]).glob("discarded-*.patch"))
    (tree / "app.py").write_text("x = 2\n")
    (tree / "new.py").write_text("y = 2\n")
    (tree / "latin.txt").write_bytes(b"caf\xe9\n")  # not UTF-8: muster must not decode what it sets aside
    (tree / "blob.bin").write_bytes(b"\0\1\2\3")  # --binary: a binary file's bytes are kept, not just its name
    publish.discard(run)
    [patch] = runs.run_dir(run["card"]).glob("discarded-*.patch")
    text = patch.read_text(errors="replace")
    assert "+x = 2" in text and "new.py" in text and (tree / "app.py").read_text() == "x = 1\n"
    assert "GIT binary patch" in text and "latin.txt" in text
