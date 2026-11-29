# Role pipeline

## Problem

Role contracts (#97, #99) make one role run safe: a walled coder or debugger, published by muster. Forge's loop is
more than one run. Its build skill is a controller that dispatches an implementer per task, runs the task's verify
command, dispatches a reviewer, sends findings back for up to three fix rounds, ticks a checklist, then runs a
branch review. Today that controller is the builder agent, which has the operator's full reach and the bot's `gh`
login. So the loop itself is unwalled, and three limits the role-contracts design accepted are still open:

- Nothing tells a coder that muster's check failed; the human is paged instead.
- A role cannot ask a question; it writes `BLOCKED.md` and the human is paged after ten idle minutes.
- A coder run is one session for the whole brief, with no review before the pull request opens.

The first real coder run (card t_ad4cb79d, pull request #100, 2026-11-28) confirmed a single run works end to end.

## Chosen approach

The controller is muster's code, not an agent. No session holds the loop, so no session can skip a step.

1. **Input is a plan file.** `muster launch --plan docs/plans/<file>.md` takes a plan in forge's format, already
   committed or sitting uncommitted in the main checkout. Muster parses each `## Task N`: its title, `Model`, and
   `Verify` command. A plan with a task that has no Verify is refused before any card exists. Design and plan are
   written as they are today; this design starts where forge's build starts.
2. **One card, one worktree, one branch, many sessions.** The pipeline is a run like any other (card, worktree,
   workspace). Each step starts a fresh role session in a new tab of that workspace, so the human can watch, and
   closes the previous one. State is `pipeline.json` in the run's folder: the task list, the current step, and the
   fix-round count. The per-minute `flush` advances it, as it finishes a role run today. No new timer or daemon.
3. **Per task, in plan order:**
   - **Coder** (the existing role, the plan's model) gets the task's text only, never the whole plan.
   - **Check.** Muster stages and runs the task's Verify inside the coder's wall, as now.
   - **Commit.** On a pass, muster makes one commit for the task and pushes. The first push opens a draft pull
     request whose body is forge's checklist, one line per task.
   - **Reviewer** (new role, `sonnet`) gets the task's text and its diff. It reads the worktree and git, has no
     Edit or Write on the tree and no network, and writes `findings.json` to its scratch folder. Muster checks the
     file's shape and caps its size: each finding has a severity (p1, p2, p3), a verdict, a `file:line` and a
     failure scenario. Its lenses come from `docs/review-lenses.md` when the repo has one.
   - **Fix round.** A failed check, or any p1 or p2 finding, starts a fresh coder session whose brief is the task
     plus the check's output or the findings. At most three rounds per task. This closes the first limit above.
   - **Tick.** With the check passing and no p1 or p2 open, muster ticks the task's box. p3 findings go in one
     pull request comment per task and are not fixed.
4. **Stops are requests, not silence.** When a task is past three rounds, a role writes `BLOCKED.md`, or a step
   fails in a way a retry will not fix, the pipeline stops and opens one request through `muster decisions` with
   the reason and three choices: retry the step with a note from the human, skip the task, or stop the pipeline.
   The note becomes part of the next session's brief. This is how a role's question reaches the human and the
   answer gets back, which closes the second limit.
5. **Branch review, then hand back.** After the last tick, muster starts two or three reviewer sessions in
   parallel (read-only, so they cannot conflict), each with one lens, over the whole branch diff. Muster posts
   every finding as one pull request comment. p1 findings get one consolidated coder round and one re-review.
   Then muster marks the pull request ready, and the card finishes as a build does today: the coordinator
   reviews and recommends, and only the human merges.
6. **The reviewer's output is data.** A reviewer reads code an injected coder may have written, and its findings
   become the next coder's brief. Muster passes them as a quoted block with a fixed header, as it does a brief.
   A reviewer that lies ("no findings") is no worse than today's: the branch review, the coordinator and the
   human still follow.
7. **Planner role, built second.** `muster launch --design docs/decisions/<file>.md` starts a planner: reads
   the worktree, writes only `docs/plans/`, no network, done when the plan parses under point 1. Two reviewer
   sessions then attack the plan (ambiguity, adversary), as forge's plan skill requires, with fix rounds back to
   the planner. A passing plan flows into point 3. The human approves the design, not the plan, as in forge.

Two plans, built in order: points 1 to 6, then point 7.

Trade-off: every task costs at least two fresh sessions, and the loop is only as flexible as its code. A
controller agent can improvise around a bad plan; this one stops and asks.

## Cut and why

- **A designer role.** Brainstorming is a conversation with the human, with questions asked one at a time. A
  walled role cannot hold one. The design stays with the human and their own session or bot.
- **A router role.** Forge's `start` picks a route by reading an issue. Here the caller picks, by flag: `--role
  debugger`, `--design`, `--plan`. An agent choosing its own route is an agent choosing its own wall.
- **Debugger output feeding a plan automatically.** The root-cause file is read by the human, who decides what
  follows. Wire it once someone has used both.
- **Parallel tasks.** One implementer per tree, as forge says. Parallel worktrees are a later design.
- **Parking findings as GitHub issues.** Forge parks unfixed p2s and p3s as issues. Here they stay in the pull
  request comment; opening issues from agent-written text is a write to a shared place that needs its own rules.
- **Learnings and deviations files written by the loop.** The pull request body carries what deviated. A role
  that writes `docs/learnings.md` is a coder task the plan can name.
- **OpenMausBot bots as the faces of roles.** Still extra work on top (the role-contracts design, cut 3).
  Revisit when the pipeline has run real plans.
- **Other agent kinds.** Roles are Claude Code only, because the wall is compiled into its settings.

## Open questions

Answered by the human on 2026-11-28:

- **Skip stays.** The request offers retry, skip and stop. A skipped task stays unticked, the pull request body
  says so, and the pull request stays a draft at the end.
- **Reviewers may reach localhost.** The reviewer's wall allows loopback only, so it can exercise a web app the
  worktree serves. No other network. Measured 2026-11-28 (`srt` 0.0.83, macOS): the switch is
  `network.allowLocalBinding`, and it opens every loopback port, including a server running outside the wall.
  Listing `localhost` in `allowedDomains` does not open it. So a reviewer can reach any service the operator's
  machine serves on loopback; the coder and debugger still cannot.
- **Every task is reviewed,** `haiku` tasks included. Revisit with the measured cost.
- **The reviewer's model is a setting,** per repo, defaulting to `sonnet`.

Still open:

- Cost and time per task are unmeasured until the first real plan runs through it.

## Deviations

- T1 commit 07a89fc — deviation: written by the controller from the plan's complete code, no reviewer; marked xfail, not skip, so a test that starts passing shows — parked: none
- T2 commit 22f3b9f — deviation: built in parallel with T3 to T6 (disjoint files; the controller made the commits); the CLI refusal test lives in tests/test_role_runs.py — parked: none
- T3 commit b6a617f — deviation: none — parked: none
- T4 commit 6a94ccb — deviation: review found herdr-core left a finished terminal; close_tab there now always runs end_step (follow-up commit) — parked: none
- T5 commit 0327d41 — deviation: a shared `view` helper added — parked: none
- T6 commit bd94474 — deviation: the plan's Verify named tests/test_bridge.py, whose SIGTERM tests hang; dropped from the command; reviewed by the controller (two one-line conditions) — parked: none
- T7 commit 0296a2a — deviation: `recover` on a pipeline run ignores `--resend` and `--adopt`; `advance` reloads run.json under the lock (review) — parked: none
- T8 commit a3e4205 — deviation: review found four crash-replay gaps (page not retried, an answered request adopted later, a stop cut by the card gate, `at` saved before `step`); fixed in T9's commit — parked: none
- T9 commit 09bafb7 — deviation: a Retry after the round limit was hit from the review step starts a coder, not the reviewer (a plan gap); the T8 fixes landed here — parked: none
- T10 commit b3ac13d — deviation: README unchanged (it never mentions roles); written before T9 landed, checked by the controller — parked: none
- review commit 9860758 — deviation: the branch review's fixes: a findings file that is a FIFO or deeply nested no longer hangs or aborts the flush; a branch fix that changes nothing asks instead of handing back; a pipeline run's wait card is the pipeline's alone; branch reviewers' blocked notes count; a pull request closed by hand asks; `recover` honours `--resend` and `--adopt`; Verify is the first code span, fences follow their length, a task ends at the next h2 — parked: https://github.com/jasonrr/hermes-muster/issues/103 https://github.com/jasonrr/hermes-muster/issues/104 https://github.com/jasonrr/hermes-muster/issues/105
- review commit 8a12eaa — deviation: Skip sets the step's uncommitted work aside as a patch in the run's folder (git writes it, whatever the bytes) — parked: none
- P2-T1 commit 8635489 — deviation: none; the live wall test ran (3 passed) — parked: none
- P2-T2 commit 27f0109 — deviation: the plan's commit may hold only the plan and the design (anything else under docs/plans is sent back to the planner); checklist titles are code spans; follow-up 70989de: a Skip at the plan review survives a crash or a failed publish, and a plan of that name already on the base is refused — parked: a Retry after a failed plan publish re-runs both plan reviewers (https://github.com/jasonrr/hermes-muster/issues/104)
- P2-T3 commit 2056e88 — deviation: the controller corrected one sentence (Skip with no plan yet ends the run) — parked: none

## First real run (2026-11-28)

A two-task plan (a `slugify` function, then its command line) on a throwaway repo, standalone muster, herdr-core:
jasonrr/muster-pipeline-scratch pull request 1. It ran end to end in 13 minutes, of which about 4 were two stops
waiting for an answer: 11 sessions (5 coder, 3 task reviewer, 2 branch reviewer, 1 standby), each 10 to 40 seconds of
agent time; every step then waits for the next one-minute flush. Token cost at list prices was about 1 US dollar in
all: about 0.04 to 0.08 per haiku session and 0.09 to 0.18 per sonnet session, so about 0.25 for a task that passes
first time (one coder, one reviewer) plus about 0.30 for the branch review and hand-back.

What it showed:

- The reviewer caught a real defect the check could not: the coder's own test run left a `.pyc` that was committed.
- The fix-round coder wrote `BLOCKED.md` (it believed it needed `git rm`); the request reached the human, and a
  typed note retried the step with it. The coder prompt now says a deleted file is a change muster commits.
- `publish.stage` failed once the repo ignored a path muster had listed to leave out; fixed with a real-repo test.
- A repo Claude Code has never opened shows its trust dialog at the first session; the launch stops as setup
  trouble, and `recover` resumes it once the dialog is answered in the pane.

## Second real run: from a design (2026-11-28)

`muster launch --design` on the same throwaway repo, with a 20-line approved design for a word counter (a function,
then its command line): jasonrr/muster-pipeline-scratch pull request 2. Nobody touched it. In 8.6 minutes the planner
(opus) wrote a two-task plan, the two plan reviewers passed it with one p3 note (posted on the pull request), muster
committed the design and the plan as `plan: 2026-11-28-wordcount`, both tasks were built and reviewed first time, two
branch reviewers passed the branch, and the pull request was marked ready: 10 sessions, about 1.50 US dollars at
assumed list prices, of which the planner was 0.43 and the two plan reviewers 0.39.

