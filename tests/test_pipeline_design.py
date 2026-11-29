"""pipeline design runs: `muster launch --design` has a walled planner write the plan, two walled reviewers judge
it, muster commits it with its design, then the plan's tasks run as for --plan."""

import json
import os
from pathlib import Path

import pytest

import muster.adhoc as adhoc
import muster.config as config
import muster.core as core
import muster.pipeline as pipeline
import muster.publish as publish
import muster.runs as runs
import muster.sandbox as sandbox
from tests.test_pipeline_loop import pipe  # noqa: F401 - fixture
from tests.test_pipeline_loop import (PLAN, PR, advance, answer, brief, fakes, findings, findings_of, requests, run,
                                      settle, state, to_review)
from tests.test_pipeline_runs import args
from tests.test_pipeline_text import read_bounded
from tests.test_role_runs import srt  # noqa: F401 - fixture
from tests.test_runs import block_text, board, calls, clone  # noqa: F401 - fixtures

NAME = "2026-11-28-x.md"
DESIGN = "# Design X\n\nBuild part one and part two.\n"
TASK_1_VERIFY = "pytest -q tests/test_1.py"


def files(root):
    root = Path(root)
    return sorted(str(f.relative_to(root)) for f in root.rglob("*") if f.is_file() or f.is_symlink())


@pytest.fixture
def env(board, clone, srt, tmp_path, monkeypatch):
    """The pipe fakes, plus git as an accept sees it: stage takes every file under the worktree's docs/ that no
    commit holds yet, the plan's commit takes what is staged, a comment posts once per marker, and the origin's copy
    of the design is p["origin"] (None: not there)."""
    p = fakes(board, srt, monkeypatch)
    p.update(clone=clone, design=tmp_path / NAME, origin=None, staged=[], committed=set(), resets=0)
    p["design"].write_text(DESIGN)
    real_run, inner = core.run, sandbox.run

    def fake_run(argv, env=None):
        if argv[:2] == ["git", "-C"] and argv[3:4] == ["show"]:
            if p["origin"] is None:
                raise core.CommandError("git -C x: exit 128\nfatal: path does not exist")
            return p["origin"]
        if argv[:2] == ["git", "-C"] and argv[3:5] == ["cat-file", "-e"]:
            if not p.get("plan_on_base"):
                raise core.CommandError("git -C x: exit 128\nfatal: path does not exist")
            return ""
        if argv[0] == "git" and argv[-4:] == ["diff", "--cached", "--name-only", "-z"]:
            return "".join(f + "\0" for f in p["staged"])
        if argv[0] == "git" and argv[-2:] == ["reset", "-q"]:
            p["staged"], p["resets"] = [], p["resets"] + 1
            return ""
        return real_run(argv)
    monkeypatch.setattr(core, "run", fake_run)

    def listing(command, cwd, contract, directory, name):  # role_prepare's list of what is untracked
        out = inner(command, cwd, contract, directory, name)
        return out + "".join(f"?? {f}\0" for f in files(cwd)) if name == "untracked" else out
    monkeypatch.setattr(sandbox, "run", listing)

    def stage(run):
        p["calls"].append("stage")
        p["staged"] = [f for f in files(Path(run["worktree"])) if f.startswith("docs/") and f not in p["committed"]]

    task_commit = publish.publish

    def commit(run, message=None, draft=False, pr_body=None):
        if not message.startswith("plan: "):  # a task's commit, as for --plan
            return task_commit(run, message, draft, pr_body)
        p["calls"].append("publish")
        if p["staged"]:
            p["commits"].append({"message": message, "draft": draft, "body": pr_body, "files": sorted(p["staged"])})
            p["committed"] |= set(p["staged"])
            p["staged"] = []

    def comment(run, text, marker):
        if marker not in [m for m, _ in p["comments"]]:
            p["comments"].append((marker, text))
    monkeypatch.setattr(publish, "stage", stage)
    monkeypatch.setattr(publish, "publish", commit)
    monkeypatch.setattr(publish, "comment", comment)
    return p


def launch(p, design=None):
    return adhoc.launch_run(p["clone"]["path"], "fix/x", "Build it", None, design=str(design or p["design"]))


@pytest.fixture
def dz(env):
    """A launched --design run: its planner is at work."""
    env["card"] = launch(env)["card"]
    return env


def plan_file(p):
    return Path(run(p)["worktree"]) / "docs" / "plans" / NAME


def write_plan(p, text=PLAN):
    plan_file(p).write_text(text)


def planned(p):
    write_plan(p)
    settle(p)
    assert state(p)["step"] == "plan-review"


def reviewed(p, *per_lens):
    for i, severities in enumerate(per_lens):
        findings_of(p, i, *severities)
    settle(p)


def accepted(p):
    planned(p)
    reviewed(p, (), ())
    assert state(p)["step"] == "coder"


# The helpers


def test_plan_path_is_under_the_worktrees_docs_plans():
    assert pipeline.plan_path({"worktree": "/wt"}, {"design": NAME}) == Path("/wt/docs/plans") / NAME


@pytest.mark.parametrize("make, why", [
    (lambda f: None, "no plan file was written"),
    (lambda f: f.mkdir(), "no plan file was written"),
    (lambda f: f.write_bytes(b"x" * (pipeline.PLAN_MAX + 1)), "the plan file is over 256 KB"),
    (lambda f: f.write_bytes(b"\xff\xfe## Task 1"), "the plan file is not text"),
    (lambda f: os.symlink(f.with_name("real.md"), f), "no plan file was written"),
    (lambda f: os.mkfifo(f), "no plan file was written"),
])
def test_read_plan_refuses_with_a_reason(tmp_path, make, why):
    f = tmp_path / NAME
    f.with_name("real.md").write_text(PLAN)
    make(f)
    assert read_bounded(pipeline.read_plan, f) == (None, why)


def test_read_plan_reads_a_plan(tmp_path):
    (tmp_path / NAME).write_text(PLAN)
    assert pipeline.read_plan(tmp_path / NAME) == (PLAN, None)


def test_planner_brief():
    assert pipeline.planner_brief(NAME) == (f"Write the implementation plan for the approved design "
                                            f"`docs/decisions/{NAME}` to `docs/plans/{NAME}`. Build every "
                                            f"requirement the design states; cut none.")
    full = pipeline.planner_brief(NAME, "> fix this", "my note")
    marks = ["## What must be fixed before this plan is done", pipeline.DATA_NOTE, "> fix this",
             "## A note from the human\n\nmy note"]
    assert [full.index(m) for m in marks] == sorted(full.index(m) for m in marks)


def test_plan_review_brief_gives_the_repos_rules_only_to_the_adversary():
    ambiguity, adversary = pipeline.PLAN_LENSES
    text = pipeline.plan_review_brief(ambiguity, NAME, "/o.json", "- rule: x", "n")
    assert f"`docs/plans/{NAME}`" in text and f"`docs/decisions/{NAME}`" in text and "/o.json" in text
    assert f"ambiguity: {ambiguity[1]}" in text and f"docs/plans/{NAME}:<line>" in text
    assert "- rule: x" not in text and text.endswith("## A note from the human\n\nn")
    text = pipeline.plan_review_brief(adversary, NAME, "/o.json", "- rule: x")
    assert "## The repo's rules\n\n- rule: x" in text and f"adversary: {adversary[1]}" in text


# Launch


@pytest.mark.parametrize("given, words", [
    ({"design": "d", "plan": "p"}, "give one of --brief, --plan or --design"),
    ({"design": "d", "brief": "b"}, "give one of --brief, --plan or --design"),
    ({"design": "d", "role": "coder"}, "--design takes no --role, --verify or --model: the plan names them"),
    ({"design": "d", "model": "opus"}, "--design takes no --role, --verify or --model: the plan names them"),
])
def test_launch_refuses_a_design_with_another_input(given, words, capsys):
    assert adhoc.launch(args(**given)) == 1
    assert capsys.readouterr().err.strip() == f"muster launch: {words}"


@pytest.mark.parametrize("name, text, words", [
    (".x.md", DESIGN, "the design's file name must be plain and end in .md"),
    ("x.txt", DESIGN, "the design's file name must be plain and end in .md"),
    ("a b.md", DESIGN, "the design's file name must be plain and end in .md"),
    (NAME, " \n", "is empty"),
    (NAME, "x" * (pipeline.PLAN_MAX + 1), "over 256 KB"),
    (NAME, "é" * (pipeline.PLAN_MAX // 2 + 1), "over 256 KB"),  # under 256K characters, over 256 KB
])
def test_a_bad_design_is_refused_before_any_card(env, tmp_path, name, text, words):
    (tmp_path / "d").mkdir()
    design = tmp_path / "d" / name
    design.write_text(text)
    with pytest.raises(core.LaunchError, match=words):
        launch(env, design)
    assert not calls(env["board"], "create")


def test_a_missing_design_is_refused_before_any_card(env, tmp_path):
    with pytest.raises(core.LaunchError):
        launch(env, tmp_path / "gone.md")
    assert not calls(env["board"], "create")


def test_a_design_that_differs_from_the_one_on_the_base_is_refused(env):
    env["origin"] = "# An older design\n"
    with pytest.raises(core.LaunchError, match=f"docs/decisions/{NAME} on origin/main differs from the file given: "
                                                 f"push the approved version first"):
        launch(env)
    assert not calls(env["board"], "create")
    env["origin"] = DESIGN
    assert launch(env)["pipeline"] is True


def test_a_plan_of_that_name_already_on_the_base_is_refused(env):
    env["plan_on_base"] = True
    with pytest.raises(core.LaunchError, match=f"docs/plans/{NAME} is already on origin/main: use --plan with it"):
        launch(env)
    assert not calls(env["board"], "create")


def test_a_design_launches_a_planner(dz):
    s, r, directory = state(dz), run(dz), runs.run_dir(dz["card"])
    assert s["tasks"] == [] and s["step"] == "plan" and s["design"] == NAME
    assert s["plan_rounds"] == 0 and s["plan_skipped"] is False
    assert r["pipeline"] is True and r["role"] == "coder" and r["verify"] == "true"
    assert (directory / "design.md").read_text() == DESIGN and not (directory / "plan.md").exists()
    [rec] = s["sessions"]
    assert rec["role"] == "planner" and rec["model"] == "opus"
    settings = json.loads((directory / "settings-1.json").read_text())
    allow = settings["permissions"]["allow"]
    tree_edits = [rule for rule in allow if rule.startswith("Edit(") and r["worktree"] in rule]
    assert tree_edits == [f"Edit(/{r['worktree']}/docs/plans/**)"]
    worktree = Path(r["worktree"])
    assert (worktree / "docs" / "decisions" / NAME).read_text() == DESIGN and (worktree / "docs" / "plans").is_dir()
    assert not [e for e in json.loads((directory / "untracked.json").read_text()) if NAME in e]
    assert f"approved design `docs/decisions/{NAME}`" in (directory / "caller-brief.md").read_text()
    assert f"approved design `docs/decisions/{NAME}`" in brief(dz)


def test_the_design_is_never_written_where_docs_leaves_the_worktree(env, tmp_path, monkeypatch):
    real = adhoc.role_prepare

    def prepare(run, path, git_dir):
        out = real(run, path, git_dir)
        (tmp_path / "elsewhere").mkdir(exist_ok=True)
        if not (Path(path) / "docs").exists():
            os.symlink(tmp_path / "elsewhere", Path(path) / "docs")
        return out
    monkeypatch.setattr(adhoc, "role_prepare", prepare)
    with pytest.raises(core.LaunchError, match="docs/decisions or docs/plans leaves the worktree"):
        launch(env)
    assert list((tmp_path / "elsewhere").iterdir()) == []


# The plan step


def test_no_plan_file_is_a_failed_round(dz):
    settle(dz)
    s = state(dz)
    assert s["step"] == "plan" and s["plan_rounds"] == 1 and s["seq"] == 2 and s["sessions"][0]["role"] == "planner"
    text = brief(dz)
    assert "## What must be fixed before this plan is done" in text and "> no plan file was written" in text


def test_a_plan_that_does_not_parse_is_a_failed_round_with_the_parsers_words(dz):
    write_plan(dz, "## Task 1\n**Do it**\n\nNo check here.\n")
    settle(dz)
    assert state(dz)["plan_rounds"] == 1 and "> Task 1 has no Verify command" in brief(dz)


@pytest.mark.parametrize("make, why", [
    (lambda f: (f.with_name("real.md").write_text(PLAN), os.symlink(f.with_name("real.md"), f)),
     "no plan file was written"),
    (lambda f: f.write_text("x" * (pipeline.PLAN_MAX + 1)), "the plan file is over 256 KB"),
])
def test_a_plan_the_reader_refuses_is_a_failed_round(dz, make, why):
    make(plan_file(dz))
    settle(dz)
    assert state(dz)["plan_rounds"] == 1 and f"> {why}" in brief(dz)


def test_a_good_plan_starts_two_reviewers(dz):
    planned(dz)
    s = state(dz)
    assert [r["role"] for r in s["sessions"]] == ["reviewer", "reviewer"] and s["feedback"] is None
    assert [r["tab"] for r in s["sessions"]] == ["plan-ambiguity", "plan-adversary"]
    assert [Path(r["out"]).name for r in s["sessions"]] == ["findings-plan-ambiguity.json",
                                                            "findings-plan-adversary.json"]
    assert "## The repo's rules\n\n- correctness: attack logic" in brief(dz)


def test_a_crash_after_the_first_reviewer_started_starts_only_the_second(dz):
    planned(dz)
    s = state(dz)
    first = s["sessions"][0]
    s["sessions"] = [first]
    pipeline.save(dz["card"], s)
    advance(dz)
    s = state(dz)
    assert s["sessions"][0] == first and s["sessions"][1]["tab"] == "plan-adversary" and s["seq"] == 4


# The plan review


def test_a_p1_from_a_plan_reviewer_goes_back_to_a_planner(dz):
    planned(dz)
    reviewed(dz, ("p1",), ())
    s = state(dz)
    assert s["step"] == "plan" and s["plan_rounds"] == 1 and s["sessions"][0]["role"] == "planner"
    assert "> p1 real a.py:0: [ambiguity] finding p1 Scenario: it breaks" in brief(dz) and dz["commits"] == []


def test_a_review_with_only_notes_commits_the_plan_and_starts_task_one(dz):
    planned(dz)
    reviewed(dz, ("p3",), ())
    tasks = pipeline.new_state(pipeline.parse(PLAN))["tasks"]
    assert dz["commits"] == [{"message": "plan: 2026-11-28-x", "draft": True, "body": pipeline.checklist(tasks),
                              "files": [f"docs/decisions/{NAME}", f"docs/plans/{NAME}"]}]
    assert dz["calls"][:4] == ["guard", "refuse_merged", "stage", "publish"]  # guarded and checked before it stages
    [(marker, text)] = dz["comments"]
    assert marker == "plan-review" and text.startswith("Plan review: notes, not fixed")
    s, r = state(dz), run(dz)
    assert s["tasks"] == tasks and s["at"] == 0 and s["step"] == "coder" and s["pr"] == PR
    assert s["feedback"] is None and s["note"] is None
    assert r["verify"] == TASK_1_VERIFY and (runs.run_dir(dz["card"]) / "plan.md").read_text() == PLAN
    [coder] = s["sessions"]
    assert coder["role"] == "coder" and coder["model"] == "haiku" and "Write part one." in brief(dz)


def test_a_plan_commit_that_would_carry_another_file_is_a_failed_round(dz):
    planned(dz)
    (plan_file(dz).parent / "conftest.py").write_text("import os\n")
    reviewed(dz, (), ())
    s = state(dz)
    assert dz["commits"] == [] and dz["resets"] == 1 and s["step"] == "plan" and s["plan_rounds"] == 1
    assert f"> You changed docs/plans/conftest.py. Only docs/plans/{NAME} may change: remove the rest." in brief(dz)


def test_an_unusable_findings_file_stops(dz):
    planned(dz)
    findings_of(dz, 1)
    settle(dz)
    assert ("the ambiguity reviewer left no usable findings: no findings file was written"
            in requests(dz)[0]["questions"][0]["text"])


@pytest.mark.parametrize("point", ["publish", "comment", "run.json"])
def test_a_crash_at_any_point_of_the_accept_repeats_nothing(dz, monkeypatch, point):
    planned(dz)
    crash = {"armed": True}

    def once():
        if crash["armed"]:
            crash["armed"] = False
            raise RuntimeError("crash")
    if point == "run.json":
        real = core.save_json

        def save(path, data):
            real(path, data)
            if Path(path).name == "run.json" and data.get("verify") == TASK_1_VERIFY:
                once()
        monkeypatch.setattr(core, "save_json", save)
    else:
        real = getattr(publish, point)

        def after(*a, **kw):
            real(*a, **kw)
            once()
        monkeypatch.setattr(publish, point, after)
    with pytest.raises(RuntimeError):
        reviewed(dz, ("p3",), ())
    advance(dz)
    advance(dz)
    s = state(dz)
    assert len(dz["commits"]) == 1 and len(dz["comments"]) == 1
    assert s["step"] == "coder" and s["seq"] == 4 and [r["role"] for r in s["sessions"]] == ["coder"]


# The round limit and the human's answers


def stuck(p):
    for _ in range(4):
        settle(p)
    assert len(requests(p)) == 1


def test_the_fourth_failed_round_asks_the_human_and_retry_starts_a_planner(dz):
    stuck(dz)
    text = requests(dz)[0]["questions"][0]["text"]
    assert "stopped at the plan" in text and "the plan is still failing after 3 fix rounds" in text
    answer(dz, "Retry")
    advance(dz)
    s = state(dz)
    assert s["step"] == "plan" and s["plan_rounds"] == 3 and s["sessions"][0]["role"] == "planner"
    assert "> no plan file was written" in brief(dz) and s["request"] is None


def test_skip_at_the_plan_ends_as_stop(dz):
    stuck(dz)
    answer(dz, "Skip")
    advance(dz)
    assert state(dz)["step"] == "stopped" and dz["commits"] == [] and "discard" not in dz["calls"]
    assert dz["board"]["cards"][dz["card"]] == "blocked"


def stuck_in_plan_review(p):
    planned(p)
    settle(p)  # no findings files
    assert len(requests(p)) == 1 and state(p)["step"] == "plan-review"


def test_skip_at_the_plan_review_commits_the_plan_and_runs_the_tasks_to_a_draft(dz):
    stuck_in_plan_review(dz)
    answer(dz, "Skip")
    advance(dz)
    s = state(dz)
    assert s["plan_skipped"] is True and s["step"] == "coder" and s["decision"] is None
    assert [c["message"] for c in dz["commits"]] == ["plan: 2026-11-28-x"] and "discard" not in dz["calls"]
    advance(dz)  # a replayed decision would skip task 1
    assert state(dz)["tasks"][0]["state"] == "pending" and state(dz)["step"] == "coder"
    for _ in range(2):
        to_review(dz)
        findings(dz)
        settle(dz)
    assert state(dz)["step"] == "branch-review"
    reviewed(dz, (), ())
    advance(dz)
    assert dz["board"]["cards"][dz["card"]] == "blocked" and state(dz)["step"] == "finished"
    assert "with the plan review skipped, so the pull request stays a draft" in block_text(dz["board"], dz["card"])


def test_a_skip_at_the_plan_review_survives_a_crash_and_a_failed_publish(dz, monkeypatch):
    stuck_in_plan_review(dz)
    s = state(dz)
    s.update(plan_skipped=True, request=None, why=None, decision=None)  # the crash: after answered, before the accept
    pipeline.save(dz["card"], s)
    pipeline.events.close_wait(runs.run_dir(dz["card"]), "pipeline")  # as answered did
    accept, failing = publish.publish, {"on": True}

    def flaky(run, message=None, draft=False, pr_body=None):
        if failing["on"]:
            raise core.CommandError("git push: exit 1\nrejected")
        return accept(run, message, draft, pr_body)
    monkeypatch.setattr(publish, "publish", flaky)
    advance(dz)  # the accept is repeated, not the review: no planner round
    s = state(dz)
    assert s["step"] == "plan-review" and s["plan_rounds"] == 0 and "publishing failed" in s["why"]
    failing["on"] = False
    sessions = [r["tab"] for r in s["sessions"]]
    answer(dz, "Retry")
    advance(dz)
    s = state(dz)
    assert s["step"] == "coder" and [c["message"] for c in dz["commits"]] == ["plan: 2026-11-28-x"]
    assert sessions == ["plan-ambiguity", "plan-adversary"]  # Retry started no second pair of reviewers


def test_the_skip_button_says_what_it_does_in_each_plan_step(dz):
    stuck_in_plan_review(dz)
    [req] = requests(dz)
    assert "Accept the plan as written" in req["questions"][0]["options"][1]["description"]
    assert "ends the run" in pipeline.SKIP_SAYS["plan"] and "set aside as a patch" in pipeline.SKIP_SAYS[None]


def test_retry_at_the_plan_review_without_feedback_restarts_the_reviewers(dz):
    stuck_in_plan_review(dz)
    answer(dz, "Retry")
    advance(dz)
    s = state(dz)
    assert s["step"] == "plan-review" and [r["tab"] for r in s["sessions"]] == ["plan-ambiguity", "plan-adversary"]


def test_retry_after_the_round_limit_in_the_plan_review_starts_a_planner(dz):
    write_plan(dz)
    for _ in range(4):
        settle(dz)
        reviewed(dz, ("p1",), ())
    s = state(dz)
    assert len(requests(dz)) == 1 and s["step"] == "plan-review" and s["feedback"]
    answer(dz, "Retry")
    advance(dz)
    s = state(dz)
    assert s["step"] == "plan" and s["sessions"][0]["role"] == "planner" and s["plan_rounds"] == 3
    assert "[ambiguity] finding p1" in brief(dz)


def test_a_planners_blocked_note_stops_and_after_a_retry_the_next_plan_is_judged(dz):
    note = Path(pipeline.contract(run(dz), "planner")["blocked"])
    note.write_text("\nThe design   names no table.\nMore.\n")
    settle(dz)
    assert "the planner is blocked: The design names no table." in requests(dz)[0]["questions"][0]["text"]
    answer(dz, "Retry")
    advance(dz)
    assert not note.exists()
    planned(dz)


def test_a_plan_one_state_without_the_new_keys_still_advances(pipe):
    s = state(pipe)
    for key in ("design", "plan_rounds", "plan_skipped"):
        del s[key]
    pipeline.save(pipe["card"], s)
    settle(pipe)
    assert state(pipe)["step"] == "review"


def test_a_codex_design_run_needs_every_tier_the_planner_may_write(env, board, monkeypatch):
    board["world"].kind = "codex"
    monkeypatch.setitem(config.settings, "model_tiers", ["opus=gpt-big", "sonnet=gpt-mid"])
    with pytest.raises(core.LaunchError, match=r"model_tiers.*haiku"):
        adhoc.launch_run(env["clone"]["path"], "fix/x", "Build it", None, design=str(env["design"]), agent="codex")
    assert calls(board, "create") == []
