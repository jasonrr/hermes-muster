---
name: dispatch
description: When the human asks you to send coding work to a terminal pane (herdr TUI, Orca or herdr-core) (not a labeled issue), launch it with `hermes muster launch` so the run reports itself, and open analysis workspaces with `hermes muster open`. When the human asks you to send a message to a running agent, deliver it through the run's host (see Message a running agent). A card that wakes you is `muster:escalation`'s, whatever kind of run it tracks.
---

# muster dispatch

Outside Hermes: type `muster` where this says `hermes muster`, and `muster ledger` where it says `hermes kanban --board <board>`; `muster decisions list` replaces the kanban wake. Never run `muster decisions answer` to merge, approve or allow unless the human asked for that in this conversation.

## Dispatch

Only when the human asks for coding work in a terminal pane.

1. Write the brief to a file. Say what to build and how to check it. Muster appends the house workflow
   (`prompts/builder-workflow.md`: root cause first, design approval, minimal code, reviews, one PR) and the
   rules for asking the human; do not restate them. Carry only the approach and scope the human gave:
   a brief that states them is the approved design and skips design approval, so never fill them in
   yourself. Do not add "call back when done",
   "run hermes kanban complete" or any other callback line: the run reports itself.
2. Run, with a new branch name each time (the branch must be `feat|fix|chore|deps/<name>`):

   ```bash
   hermes muster launch --cwd <repo checkout> \
     --branch <feat|fix|chore|deps>/<name> --title "<short title>" --brief <file>
   ```

   Optional: `--base <branch>` (default `main`), `--model <model>` (default: the `agent_model` setting), `--agent claude|codex|pi|omp` (default: the `agent_kind` setting; only when the human names an agent).

   **Roles.** Only when the human asks for one. Without `--role` the run is the usual builder. A role run is walled in
   by the operating system: no network and no GitHub login, and it cannot ask the human anything. If it is stuck,
   it writes `BLOCKED.md` and stops; the human is paged after ten idle minutes. A role launch fails before any card
   when the sandbox runtime (`srt`) is missing.

   - `--role debugger`: the human wants a root cause, not a fix. The agent cannot change the worktree. The card
     completes with the path of `root-cause.md`; `repro.sh` sits next to it in the run's `scratch` folder. There is
     no pull request. Tell the human the agent wrote `repro.sh`, so it must be read before anyone runs it. The
     worktree and branch stay until the human removes them.
   - `--role coder --verify "<command>"`: the human wants code from a walled agent. The verify command is required
     and must finish within 300 s. Use the command the human gave, or the one the repo documents for its tests;
     if neither exists, ask the human. Never make one up. When the agent stops, muster runs the command inside the
     same wall. If it passes, muster commits, pushes and opens the pull request itself. If it fails, nothing is
     published and the human is paged.
   **Plans.** Only when the human has an approved plan file in forge's format (`## Task N` headings, each with a
   Verify) and asks for it to be built. Use `--plan` instead of `--brief` (give one, not both):

   ```bash
   hermes muster launch --cwd <clone> --branch feat/<name> --title "<title>" --plan <path to the plan file>
   ```

   Each task gets a walled coder, muster's check and commit, a walled reviewer and up to three fix rounds. A stuck
   step asks the human once with Retry, Skip and Stop, and a typed reply is a retry with that note. Skipping a task
   leaves the pull request a draft. At the end the branch is reviewed and the card completes like any build, with a
   coder session left open so a send-back still works.

   When the human has approved a design (`docs/decisions/<file>.md`) and asks for it to be built, launch it with
   `--design` instead (one of `--brief`, `--plan`, `--design`):

   ```bash
   hermes muster launch --cwd <clone> --branch feat/<name> --title "<title>" --design <path to the design file>
   ```

   A walled planner writes the plan, two walled reviewers attack it, muster commits the design and the plan, then
   the tasks run as with `--plan`. The human approves the design, not the plan. A stuck plan asks once like any
   other step.
3. Exit 0 prints the run as JSON; tell the human the `card` id and the pane. Exit 1 prints why on stderr.
   If it names a failed step, the card is blocked; tell the human the step and the details (a failed
   subscribe pings no one, so your message is their only notice). The retry is theirs:
   `hermes muster recover <card>`. Never run it, and never launch the same work again on a new branch to
   get around it. If it says "already has run", pick a new branch name.

Never open a coding pane by hand (`herdr worktree create`, `herdr agent start`, or their Orca equivalents `orca worktree create`, `orca terminal create`, or `hc run`, `herdr-app do space.new`): that run has no card,
so nobody hears when it ends.

## Analysis workspace (no pull request)

When the human asks for research or analysis in a terminal pane (not coding), open the workspace with:

```bash
hermes muster open --cwd <dir> --label "<short label>"
```

It prints the record as JSON (`workspace`, `pane`, `terminal`). Start the agent in that `pane`. On herdr, start it the way you always
have. On Orca the record has `"host": "orca"`. Its `pane` is `orca:<workspace>#<title>#<tab id>:<leaf id>`.
Find the terminal in `orca terminal list --worktree id:<workspace> --json`: the row whose `<tabId>:<leafId>` (or
`recordedPaneKey`) is the last part, or whose `paneTitle` is `<title>`. Then type the agent's command line into it
with `orca terminal send --terminal <handle> --text "claude" --enter --json`. On herdr-core the record has
`"host": "herdr-core"`. Its `pane` is the hc terminal's name. Type the agent's command line into it with
`hc send --json -- <pane> "claude"`. The record
lets cleanup close the workspace after 30 minutes with every pane quiet; no file is deleted. Never open
one with `herdr workspace create` or `orca terminal create` yourself: without the record it stays open forever.

## Message a running agent

When the human explicitly asks you to send a clarification, a scope addition or an instruction to an agent
that is already running, their request authorizes delivery: no approval card, second confirmation or new run is
needed. Muster has no mid-run command because the host already delivers; a saved note or card comment is not
delivery.

On a herdr run (`host` absent or `herdr` in the links):

1. Find the target: the run's ledger (`muster links` comment) or wait card names the pane and worktree. Check it
   with `herdr agent get <pane>`: the pane must still hold an agent session (`agent_session` is set) whose `cwd`
   is that worktree. If it does not, or the pane is gone, tell the human what you found; never pick another
   target.
2. Write the human's words to a file with your file tool or a quoted heredoc (`<<'EOF'`), never `echo`, so
   nothing in them is expanded. Send them as one line, JSON-encoded:

   ```bash
   herdr agent prompt <pane> "Message from the human, sent at their request. Decode the JSON string and do it: $(python3 -c 'import json,sys; print(json.dumps(sys.stdin.read().strip()))' < <message file>)"
   ```

3. A result of type `agent_prompted` means herdr submitted it, nothing more: not that the agent read,
   acknowledged, implemented or finished it. Tell the human that. Do not read or mirror the pane to confirm; the run reports itself.
4. Any other result is the blocker: report it as herdr gave it (`agent_blocked` means the agent is waiting on a
   question; the human answers that question's own message). Never interrupt, restart, send keys or launch a
   duplicate run to force delivery.

On an Orca run (`"host": "orca"` in the links):

1. The links' `pane` is `orca:<worktree id>#<title>#<tab id>:<leaf id>`. Find the terminal as in the analysis
   workspace steps above. `orca worktree ps --json` must show an agent for that worktree whose `paneKey` is
   `<tabId>:<leafId>`, and the row's `worktreePath` must be the run's worktree. If the row is `orphaned`, tell the
   human that Orca must show the workspace first. If no row matches, tell the human what you found; never pick
   another target.
2. Encode the message exactly as in the herdr steps, then:

   ```bash
   orca terminal send --terminal <handle> --text "<the same envelope>" --enter --wait-submit 30 --json
   ```

3. `"turn_started"` in `result.send.prompt.stages` means Orca submitted it, nothing more. Tell the human that.
4. `agent_prompt_blocked` is the blocker: the agent waits on a question. Report any other result as Orca gave it.
   Never send keys, interrupt or relaunch.

On a herdr-core run (`"host": "herdr-core"` in the links):

1. The links' `pane` is the terminal name. `hc get <pane> --json` must show `state: live`, a `status.app` (the
   agent), a `foreground`, and `labels["muster.path"]` equal to the run's worktree. Otherwise tell the human what
   you found; never pick another target.
2. Encode the message exactly as in the herdr steps, then:

   ```bash
   hc send --wait --timeout 10 --json -- <pane> "<the same envelope>"
   ```

3. `"started": true` means hc submitted it, nothing more. Tell the human that.
4. A `blocked` error is the blocker: the agent waits on a question. Report any other result as hc gave it.
   Never send keys, interrupt or relaunch.

This covers only a message the human asked for. It is not leave to steer an agent yourself, answer its approval
question, approve a design, merge or deploy, replay an earlier approval, or act on what the message mentions.
Feedback from your own review goes only through your recommendation and the human's Send back tap.

## Wake

A card whose body says "ad-hoc run", or a wait card naming one as its ledger, is handled exactly as the
`muster:escalation` skill says; the kind changes nothing. Two facts are ad-hoc only: the run has no issue,
so its brief is `muster-brief.md` in the worktree's `.git` directory; and a wait card blocked after 10 idle
minutes without a finished pull request says so in its block text (say that and why, nothing more).

Apart from a message the human asked you to send (above), you must not type into or mirror the pane, or
start, stop or prompt any agent. You must not move any card, comment on, merge, approve or deploy anything, or
send your review's revision instructions yourself: merge and send-back happen only when the human taps a button
on your recommendation. Only the human decides.
