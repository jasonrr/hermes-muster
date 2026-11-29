# Role pipeline, plan 2: the planner

- **Goal:** `muster launch --design <file>` starts a pipeline whose first steps write the plan: a walled planner writes
  `docs/plans/<name>.md` from an approved design, two walled reviewers attack the plan (ambiguity, adversary), findings
  go back to the planner for up to three rounds, then muster commits the plan and the tasks run as in plan 1.
  Design point 7.
- **Design:** `docs/decisions/2026-11-28-role-pipeline.md`
- **Branch:** the branch of pull request 102 (plan 1 is on it and this builds on its code).
- **Whole-feature verification:**
  `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`

Run every test command from the repo root with the `env -u MUSTER_PANE -u MUSTER_HOME` prefix. Never run
`tests/test_bridge.py` alone (its SIGTERM tests hang).

## What is already there (plan 1, read before starting)

- `muster/pipeline.py` is the controller. `pipeline.json` holds the state (`new_state`); `advance(run)` runs once per
  flush under the launch lock; a transition is `goto(run, state, step)` (one save, old tabs closed, then `begin`);
  `begin` is the only place sessions start; `STEPS` maps a step name to the function that judges it once every
  session's turn has ended; `stop(run, state, why)` asks the human (Retry, Skip, Stop, or a typed note) and
  `retry` / `skip` / `halt` perform the answer; `fix` counts a task's rounds.
- `pipeline.parse(text)` is the plan format's one definition; `read_findings`, `blocking`, `quoted`, `lens_text`,
  `reviewer_brief` exist. `MAX_ROUNDS = 3`.
- `adhoc.launch_run(..., plan=None)` parses the plan before any card, saves `pipeline.json` and `plan.md` before
  `run.json`, then calls `pipeline.begin`. `adhoc.launch(args)` checks the flag combinations. `cli.py` has `--plan`.
- Roles are data in `muster/roles.py`; `claude.role_settings` and `sandbox.profile` compile a contract; a role's prompt
  is `prompts/role-<name>.md`, filled by `adhoc.role_footer` with `card, repo, branch, base, cache, scratch, verify`.
  `tests/test_roles.py` pins the contract keys; `tests/test_prompts.py` pins the set of prompt names;
  `tests/test_roles_live.py` (opt-in) runs an attack table for every role.
- `publish.publish(run, message=, draft=, pr_body=)` commits what `publish.stage` staged, pushes, and opens the draft.
- Test fixtures: `tests/test_pipeline_loop.py` has `pipe` (a launched two-task run) and helpers to set a pane's
  status, give Stop-hook evidence and write a findings file; `tests/test_pipeline_runs.py` has `plan_file`.

## Shapes this plan adds

`pipeline.json` gains: `"design": None` (the design's file name, e.g. `2026-11-28-x.md`, for a `--design` run),
`"plan_rounds": 0`, `"plan_skipped": False`. `new_state(tasks, design=None)` sets them; with a design it also sets
`"step": "plan"` (and `tasks` is `[]`). Read the three new keys with `state.get(...)` everywhere: a plan-1 run still
in flight has a `pipeline.json` without them. `PLAN_STEPS = ("plan", "plan-review")` sits beside `TASK_STEPS`. Two new
steps: `plan` (one planner session) and `plan-review` (two reviewer sessions side by side). The plan's path in the
worktree is always `docs/plans/<design file name>`.

## Task 1
**The planner role and its prompt**

- **Exists because:** the plan must be written inside a wall that can change nothing but `docs/plans/`: a planner
  with the coder's wall could write code no check or reviewer ever sees.
- **Model:** sonnet
- **Files:** `muster/roles.py`, `prompts/role-planner.md` (new), `prompts/README.md`, `docs/reference.md`,
  `muster/cli.py` (only if needed, see step 3), `muster/adhoc.py` (the one refusal), `tests/test_roles.py`,
  `tests/test_claude.py`, `tests/test_prompts.py`, `tests/test_role_runs.py`, `tests/test_roles_live.py`.
- **Interface produced:** `roles.ROLES["planner"]`.
- **Steps, test-first:**
  1. `tests/test_roles.py`: the planner contract is exactly the dict below; resolved, its `writes` are
     `<worktree>/docs/plans`, the run's scratch and cache, and `loopback` is false. That file's
     `test_an_unknown_role_is_refused_by_name` uses `"planner"` as its unknown role: change it to `"tester"` (the
     message lists `sorted(ROLES)`; adjust its pattern). `tests/test_claude.py`: its settings allow
     `Edit(//<absolute worktree>/docs/plans/**)` (the two slashes are how `claude.role_settings` writes an absolute
     path; follow the existing reviewer test) and no Edit rule on the worktree root.

```python
    "planner": {
        # Reads the tree, writes the plan and nothing else (docs/decisions/2026-11-28-role-pipeline.md, point 7).
        "tools": ["Bash", "Read", "Edit", "Write", "Glob", "Grep"],
        "reads": ["{worktree}", "{git}", "{cache}", "{scratch}"],
        "writes": ["{worktree}/docs/plans", "{scratch}", "{cache}"],
        "locked": ["{worktree}/.git"],
        "network": [],
        "loopback": False,
        "outputs": [],
        "blocked": "{scratch}/BLOCKED.md",
        "done": "plan",  # checked by pipeline.py (the plan parses), never by adhoc.finish
        "prompt": "role-planner",
    },
```

  2. `--role planner` is refused from the command line exactly as `reviewer` is: `adhoc.launch_run` raises
     `core.LaunchError("--role planner runs only inside a pipeline (--design)")` before any card: a second branch
     beside the existing `if role == "reviewer"` check. Test beside the reviewer's test in `tests/test_role_runs.py`;
     that file's `test_an_unknown_role_fails_before_any_card` launches `role="planner"` and still passes (the new
     message holds the word): make it launch `role="tester"` instead so it tests what its name says. The CLI's `--role` choices are already the literal `["coder", "debugger"]`: no change.
  3. `prompts/role-planner.md` (new):

```markdown
## This run: $card (planner)

You are in a git worktree of $repo on branch `$branch`, cut from origin/$base. You write the plan your brief names.
You write no code.

The operating system enforces these walls. They are not suggestions and there is no way to ask for more:

- You can read this worktree and git's history. You can write only under `docs/plans/`, `$scratch` and `$cache`.
- No network at all, `localhost` included. Dependencies are already installed; you may run the repo's tests to
  learn how they are run, but you cannot change a file outside `docs/plans/`.
- Your home folder is unreadable. Git's own directory is read-only; `git add` and `git commit` fail: muster commits
  the plan.
- You cannot ask the human a question. If the design cannot be planned as written, write why in
  `$scratch/BLOCKED.md` and end your turn. The human is told.

Write a plan a fresh agent with no other context can execute. Each task is later given, alone, to a coder that
sees nothing else of the plan, so every task must stand on its own. Read the code the design touches before you
write a task about it, and name the existing pattern a task follows.

The file's shape (muster refuses a plan it cannot read this way):

- A short header: the goal, the design's path, and the command that verifies the whole feature.
- Every task is a heading that is exactly `## Task N` (N = 1, 2, 3 in order, nothing else on the line, never inside
  a code fence), with `**<title>**` on the next line. Put no other `## ` heading after the first task: muster ends a
  task at the next one, and what follows it reaches no coder.
- Each task states: **Exists because:** one line naming what breaks without it; **Model:** `haiku` only when the
  task already holds the complete code, `sonnet` otherwise, `opus` only for a task that is itself architectural;
  **Files** it touches and the interfaces it takes from or gives to its neighbours; **Steps**, test first, with
  complete code where you know it; and a last line `**Verify:** `followed by one command in backticks.
- The Verify command is run by muster inside a wall with no network, from the worktree root, after the coder ends
  its turn. It must pass when the task is done and fail before. Use a command you have run or seen in this repo.
- Size a task so a reviewer could approve it while rejecting its neighbour. No placeholders ("TBD", "handle
  errors appropriately", "as in task 2").

You are finished when the plan file your brief names exists and holds at least one task in that shape. Muster
reads it each time you end a turn; reviewers then attack it, and their findings come back to you.
```

     Add `"role-planner"` to the pinned set in
     `tests/test_prompts.py`, a row to the table in `prompts/README.md` (copy `role-reviewer`'s), and name it in the
     `docs/reference.md` bullet that lists the role prompts.
  4. `tests/test_roles.py`'s key test: add `"plan"` to the allowed `done` values. `tests/test_roles_live.py`: the
     attack table runs for every role; the planner must pass it unchanged (it can write under `docs/plans` only, so
     the table's "write outside" attacks still fail). Add one live test,
     `test_the_planner_writes_the_plan_and_nothing_else`: inside the planner's wall
     `mkdir -p docs/plans && echo x > docs/plans/p.md` succeeds on a worktree that has no `docs/plans` yet (muster
     creates the folder before the planner starts, Task 2; create it in the test's setup the same way), and
     `echo x > app.py` and `echo x > docs/other.md` fail. Run the live file with `ROLES_LIVE=1` if `srt` is installed and say whether you did.

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_roles.py tests/test_claude.py tests/test_prompts.py tests/test_role_runs.py tests/test_role_sandbox.py`

## Task 2
**`muster launch --design`: the planner, the plan's two reviewers, then the tasks**

- **Exists because:** design point 7: without it a person or an unwalled agent still writes every plan, and the
  pipeline starts only where forge's build starts.
- **Model:** opus
- **Files:** `muster/cli.py`, `muster/adhoc.py`, `muster/pipeline.py`, `tests/test_pipeline_design.py` (new),
  `tests/test_cli.py`, `tests/test_pipeline_runs.py` (the two pinned refusal messages), `tests/test_pipeline_loop.py`
  (extract the `pipe` fixture's monkeypatching into a helper both fixtures call; add a per-session variant of its
  `findings` helper), `tests/test_pipeline_text.py` (the checklist's titles).
- **Consumes:** Task 1's role; everything listed under "What is already there".
- **Behaviour:**
  1. **CLI.** `--design` on the `launch` parser
     (`help="write the plan from this approved design with a walled planner, then run it (muster/pipeline.py)"`).
     `adhoc.launch`: exactly one of `--brief`, `--plan`, `--design`; more than one or none both print
     `"give one of --brief, --plan or --design"` (this replaces plan 1's two messages: update the two asserts in
     `tests/test_pipeline_runs.py`);
     `--design` takes none of `--role`, `--verify`, `--model` (the same words as `--plan`'s refusal, naming
     `--design`). Read it with `getattr(args, "design", None)`.
  2. **`adhoc.launch_run(..., design=None)`.** With `design`: read the file (`Path(design).expanduser()`, a relative
     path resolves against `clone`); empty or unreadable raises `core.LaunchError` before any card; its file name
     must match `[A-Za-z0-9][A-Za-z0-9._-]*\.md` (else `LaunchError("the design's file name must be plain and end in .md")`);
     over 256 KB is refused too. If `git -C <clone> show origin/<base>:docs/decisions/<name>` succeeds and its text
     differs from the file given, raise
     `LaunchError("docs/decisions/<name> on origin/<base> differs from the file given: push the approved version first")`
     (the worktree is cut from the base, so the planner would read the old one); run that check after `base` is known
     and before the card. `brief` is `None`; every place in `launch_run` that today tests `plan` to choose the
     pipeline path (parsing, the brief text, `run["pipeline"]` and the state, `pipeline.begin`) takes the pipeline path
     for `design` as well, and `run["role"]` is `"coder"` as for `--plan`. Then as a `--plan` launch, with these
     differences: `verify="true"` until the plan exists; the first session's
     model is `"opus"`; the state is `new_state([], design=<file name>)`; the design's text
     is saved to `directory / "design.md"` before `run.json` (no `plan.md` yet); `caller-brief.md` holds
     `planner_brief(name)`.
  3. **The design reaches the worktree.** The planner reads it there, and muster's first commit carries it. In
     `pipeline.ensure_sessions`'s `prepare`, **after** the `adhoc.role_prepare` call (that call lists what is
     untracked so `publish.stage` leaves it out for good: a design written before it would never be committed),
     when `state.get("design")` is set: create `<worktree>/docs/plans` and `<worktree>/docs/decisions` if missing, and
     write `design.md`'s text to `docs/decisions/<name>` when that file does not exist. Muster does this in its own
     process, so first check that `(worktree / "docs/decisions").resolve()` and `(worktree / "docs/plans").resolve()`
     are inside `worktree.resolve()`; if not, raise `core.LaunchError("docs/decisions or docs/plans leaves the worktree")`.
  4. **Pure helpers** in `pipeline.py`, each tested in `tests/test_pipeline_design.py`:

```python
PLAN_MAX = 256 * 1024  # bytes of a plan file muster will read
PLAN_LENSES = [
    ["ambiguity", "You are an implementer with no other context. List every place you would have to guess: a missing "
                  "file path, an undefined interface, a placeholder step, a decision the plan assumes you know, a "
                  "Verify command that cannot run as written. p1 = a task that cannot be built without guessing."],
    ["adversary", "This plan is confident and may be confidently wrong. For each task, name every documented rule of "
                  "the repo it touches and trace one concrete failure (state or input, then the wrong behavior) through "
                  "the plan's own code, read as shipped code. Check each task against the design: a requirement of the "
                  "design no task builds is a finding. p1 = a task that, built as written, breaks a rule or ships a bug."],
]

def plan_path(run, state) -> Path          # <worktree>/docs/plans/<state["design"]>
def read_plan(path) -> tuple[str | None, str | None]   # (text, None) or (None, why); never through a symlink
def planner_brief(name, feedback=None, note=None) -> str
def plan_review_brief(lens, name, out, lens_text, note=None) -> str
```

     - `read_plan`: open with `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK`, `fstat`; not a regular file or an
       `OSError`: `(None, "no plan file was written")`; over `PLAN_MAX`: `(None, "the plan file is over 256 KB")`;
       not UTF-8: `(None, "the plan file is not text")`. Share the open-and-check lines with `read_findings` in one
       small private helper rather than copying them.
     - `planner_brief(name, feedback, note)`: `f"Write the implementation plan for the approved design `docs/decisions/{name}` to `docs/plans/{name}`. Build every requirement the design states; cut none."`
       then, when `feedback`, the same "What must be fixed" section `coder_brief` adds (share the text; say "before
       this plan is done"), then the note section.
     - `plan_review_brief(lens, name, out, lens_text, note)`: review the plan `docs/plans/{name}` against its design
       `docs/decisions/{name}` and the code it cites, through one lens (`f"{lens[0]}: {lens[1]}"`); write findings to
       `out`; for the adversary lens also give the repo's lens charters under `## The repo's rules` (`lens_text`);
       `where` in a finding is `docs/plans/{name}:<line>`.
  5. **`begin`** learns two steps. `plan`, no session:
     `start_session(run, state, "planner", "opus", planner_brief(state["design"], state["feedback"], state["note"]), label="planner")`.
     `plan-review`: one reviewer per `PLAN_LENSES` entry, started like the branch reviewers (only the missing ones,
     `out = scratch / f"findings-plan-{name}.json"`, unlinked first, label `f"plan-{name}"`, model
     `roles.reviewer_model(run["repo"])`). `advance`'s "lacks sessions" test for this step is
     `len(sessions) < len(PLAN_LENSES)`; generalize the existing branch-review test instead of adding a second one.
  6. **Step `plan`** (`STEPS["plan"]`): the planner's blocked note stops (`"the planner is blocked: ..."`). Then
     `text, why = read_plan(plan_path(run, state))`; then `parse(text)` (a `core.LaunchError` is a `why` too:
     `adhoc.said(error)`). A `why`: `plan_fix(run, state, "> " + why)`. Else `state["feedback"] = None`, `state["note"] = None` (as
     `coder_step` does on a pass: a later Retry reads a set feedback as "the round limit was hit"), then
     `goto(run, state, "plan-review")`.
  7. **Step `plan-review`**: the reviewer's blocked note stops. Read each session's `out` (a `why`:
     `stop(run, state, f"the {lens} reviewer left no usable findings: {why}")`); all findings in lens order, each
     summary prefixed `f"[{lens}] "`. If `blocking(found)`: `plan_fix(run, state, quoted(blocking(found)))`. Else
     `accept_plan(run, state, found)`.
  8. **`plan_fix(run, state, feedback)`**: `state["plan_rounds"] += 1`; `state["feedback"] = feedback`; save; past
     `MAX_ROUNDS`: `stop(run, state, f"the plan is still failing after {MAX_ROUNDS} fix rounds")`; else
     `goto(run, state, "plan")` (a fresh planner session whose brief carries the feedback; the plan file from the
     last round is still there for it to edit).
  9. **`accept_plan(run, state, found)`**, safe to repeat:
     - read and parse the plan again (it is what gets committed; a failure here is `plan_fix` as in step 6);
     - `publish.guard`, `publish.refuse_merged` (a `LaunchError` stops, as in `coder_step`); then
       `publish.stage`: a `LaunchError` from it (a nested repository under `docs/plans`) is
       `plan_fix(run, state, "> " + adhoc.said(error))`, not a stop;
     - only the plan and the design may be in the commit. Read
       `[*publish.git_of(run), "diff", "--cached", "--name-only", "-z"]` (`publish.repo_only_env()`); any path other
       than `docs/plans/<name>` and `docs/decisions/<name>`: `[*git_of(run), "reset", "-q"]`, then
       `plan_fix(run, state, "> You changed " + ", ".join(the first 5 such paths) + ". Only docs/plans/<name> may change: remove the rest.")`.
       (The wall lets the planner write anything under `docs/plans/`; this is what keeps a planted test file or a
       second plan out of the branch.)
     - `tasks = new_state(parsed)["tasks"]`; `publish.publish(run, message=f"plan: {name minus .md}"[:72], draft=True, pr_body=checklist(tasks))`
       (errors stop, as in `coder_step`); this one commit holds the design file and the plan;
     - `state["pr"] = publish.pr_url(run)`; when `found` has p3 findings:
       `publish.comment(run, comment("Plan review: notes, not fixed", p3s), "plan-review")` (a `LaunchError` stops, a
       `CommandError` is logged and the step is tried again next flush, as `tick` does);
     - then the change from planning to building, in this order: `run["verify"] = tasks[0]["verify"]` and save
       `run.json` first (a crash after it leaves a planning run whose unused verify is already right); write the
       plan's text to `directory / "plan.md"`; then `state["tasks"] = tasks`, `state["at"] = 0`,
       `state["feedback"] = None`, `state["note"] = None` and `goto(run, state, "coder")` (one save holds the tasks and
       the new step). From here plan 1's loop runs unchanged.
     - No extra crash guard is needed: the tasks and the new step land in one save, so a plan step never has
       tasks. `skip`'s plan branch (step 10) still comes first in `skip`, so a replayed decision cannot reach the
       task branch.
     - `checklist` now carries titles an agent wrote: render each title as a code span,
       `f"- [x] Task {n}: `{title with backticks removed}`"` (and the same for the unticked and skipped lines), so a
       title can neither mention a person nor inject a link. Update `tests/test_pipeline_text.py` and any test that
       pins a checklist line.
  10. **The human's answer in the plan steps** (`retry`, `skip`; `halt` is unchanged):
      - Retry at `plan`: `state["plan_rounds"] = min(state["plan_rounds"], MAX_ROUNDS)`, keep or set the feedback as the
        coder's retry does, `goto(run, state, "plan")`. Retry at `plan-review` with feedback set (the round limit was
        hit from the review): the same, to `plan`; without feedback: `goto(run, state, "plan-review")`.
      - Skip: an early `if state["step"] in PLAN_STEPS:` branch at the top of `skip`, before anything else (today
        `skip` treats every step outside `TASK_STEPS` as a branch step and would discard the plan). At `plan-review`
        the human accepts the plan as written: `state["plan_skipped"] = True`, save, then `answered(run, state)`
        **before** `accept_plan(run, state, [])` (with the decision still set, the next flush would replay `skip` on
        task 1; with the request still set, a `stop` inside `accept_plan` would only re-page the old one). At
        `plan` there is no plan to go on with: call `halt(run, state)`.
      - Retry's blocked-note cleanup: `goto` deletes both blocked notes on every transition (plan 1's review fix);
        the planner's note is the scratch one, so it is covered. Check that this is so in the code before relying
        on it, and if `goto` does not do it, add the planner and plan-review to whatever does.
      - `skipped(state)` names `"the plan review"` when `plan_skipped`, so the pull request stays a draft at the end,
        as for any skip. `where(state)` says `"the plan"` in both plan steps.
      - `skip` must not call `publish.discard` in the plan steps (the plan file would be dropped).
- **Tests** in `tests/test_pipeline_design.py`: a fixture like `pipe` but launched with `design=` (reuse the helpers
  of `tests/test_pipeline_loop.py` by import; `publish.*` recorded by monkeypatch as there; a helper writes a plan
  file into the fake worktree's `docs/plans/`). One test each:
  - `--design` with `--plan`, with `--role`, a design with a path-like or non-.md name, and an empty design: each
    refused before any card; a design that differs from the one on `origin/<base>` refused, the same text accepted;
  - a good launch: `pipeline.json` has `tasks []`, `step "plan"`, `design` set; `design.md` saved; the first session
    is a planner on `opus` whose settings allow edits only under `docs/plans`; the design file is written into the
    worktree's `docs/decisions/` after `role_prepare` ran (it is not in `untracked.json`);
  - planner idle, no plan file: a new planner session whose brief quotes "no plan file was written"; `plan_rounds 1`;
  - a plan that does not parse (a task without Verify): the same with the parser's words;
  - a good plan: two reviewer sessions (ambiguity, adversary), each with its own `out`; a crash after the first
    started starts only the second;
  - a p1 from a plan reviewer: a planner session whose brief quotes it; only p3s: one commit `plan: <name>`, draft,
    body is the checklist of the plan's tasks, one comment with marker `plan-review`; then `tasks` filled,
    `run["verify"]` is task 1's, `plan.md` written, a coder session for task 1 on that task's model;
  - the fourth failed round stops with `the plan is still failing`; Retry starts a planner with the feedback; Skip
    at `plan-review` commits the plan as written, runs the tasks, and the run ends blocked with the draft (the plan
    review named as skipped); Skip at `plan` ends as Stop;
  - a planner's `BLOCKED.md` stops with its first line, and after a Retry the next planner's turn is judged on its
    plan (the old note is gone);
  - a plan commit that would carry another file (`docs/plans/conftest.py`) is a failed round naming it, and
    nothing is committed;
  - Skip at `plan-review` then a second `advance`: task 1 is not skipped (the decision was cleared first);
  - a state without the three new keys (a plan-1 run) still advances;
  - a symlink at the plan's path, and an oversized plan, each count as a failed round with the reader's reason;
  - a crash after the plan's commit and before the state changed: the next `advance` commits nothing twice and
    reaches the coder step; replay at every point makes no second commit, session or comment;
  - a `--plan` run is unchanged (plan 1's tests pass untouched).

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_pipeline_design.py tests/test_pipeline_text.py tests/test_pipeline_runs.py tests/test_pipeline_loop.py tests/test_pipeline_branch.py tests/test_role_runs.py tests/test_cli.py`

## Task 3
**Say how to use `--design`**

- **Exists because:** the coordinator launches from `prompts/dispatch.md`; without the flag there nobody starts a
  planner, and the reference would describe a pipeline that begins at a plan only.
- **Model:** sonnet
- **Files:** `prompts/dispatch.md`, `docs/reference.md`, `docs/architecture.md`.
- **Steps:**
  1. `prompts/dispatch.md`, in the "Plans" paragraph plan 1 added: when the human has approved a design
     (`docs/decisions/<file>.md`) and asks for it to be built, launch
     `hermes muster launch --cwd <clone> --branch feat/<name> --title "<title>" --design <path to the design file>`.
     Say: a walled planner writes the plan, two walled reviewers attack it, muster commits design and plan, then the
     tasks run as with `--plan`; the human approves the design, not the plan; a stuck plan asks once like any step.
  2. `docs/reference.md`: the `launch` row (`--design`; one of three), the `planner` role beside the reviewer's
     paragraph (reads the tree, writes only `docs/plans/` and its scratch, no network), the two new steps in
     "Pipeline runs", and `design.md` among the run folder's files.
  3. `docs/architecture.md`, "A pipeline run": the two planning steps before the task loop, two sentences.
  Read `muster/pipeline.py` as it is after Task 2 so every sentence is true to the code. Write plainly.

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_prompts.py tests/test_cli.py`
