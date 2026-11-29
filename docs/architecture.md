# Architecture

This page shows how a piece of work moves through muster's code. The [README](../README.md) covers what muster does, and [Setup](setup.md) and [Reference](reference.md) cover configuration and commands.

## The path of one run

1. **Approved work.** There are two routes in:
   - **Issue route:** the human labels a GitHub issue. The `tick` cron reads the label event and checks who applied it (`intake.approve`). It then creates one kanban card for that event (`intake.intake`).
   - **Ad-hoc route:** the Hermes agent runs `hermes muster launch` with a brief. That creates a card keyed `run:<repo>:<branch>` (`adhoc.launch_run`).
2. **Builder launch.** Both routes subscribe the card notify+wake to the human's chat (`core.subscribe`). Both then call the same launch engine, `launcher.ensure`. It creates a trusted worktree on the run's host (herdr TUI, Orca or herdr-core), opens a terminal, starts Claude with no task, and sends the brief as the first prompt. Each step is recorded before it runs, so `hermes muster recover <card>` resumes the launch where it stopped (`intake.recover`).
3. **Agent events.** The pane's Claude Code hooks run `hermes muster hook <event>` (`events.hook`); an ad-hoc pane passes `--card`, which goes to `adhoc.hook`. Every event is saved to the run's outbox first (`runs.enqueue`), then delivered in order (`runs.drain`). An issue run's events go through `events.replay`, an ad-hoc run's through `adhoc.deliver`. The `flush` cron (`runs.flush`) retries anything a hook could not deliver. For ad-hoc runs, it also notices hooks that never ran (`adhoc.reconcile`).
4. **Human decisions.** When the builder asks a question or needs approval, the hook records a request in `muster.decisions` (`bridge` waits on permission prompts). The gateway shows the request in Telegram or Slack (`gateway`, `channels`) and passes the human's answer back. A finished build or design gets the coordinator's recommendation (`hermes muster recommend` / `recommend-design`). The human's tap carries it out (`decisions.execute`).
5. **Verified completion.** A turn end alone is not success. An issue run's card completes when the builder runs `hook done <PR url>` and gh names the run's branch as that pull request's head (`events`). An ad-hoc run's card completes only when:
   - exactly one open or merged, non-draft pull request from its branch into its base has the worktree's HEAD as its head, and
   - no tracked file has uncommitted changes.

   `adhoc.verify` checks both conditions on the `stop` hook and on the flush, and `adhoc.complete` completes the card.
6. **Activation handoff.** A merge is not activation. Every merge Muster learns of (the Merge tap in `decisions._merge`, its recovery, and a merge made elsewhere, which `cleanup.resolve` finds) calls `decisions.handoff`: the coordinator's checked handoff for that head, else "activation unknown", on one Activate card per merged head. The card, not the run's final status line, is the current record.
7. **Resource cleanup.** The `cleanup` cron (`cleanup.cleanup`) closes a finished workspace once its work is merged and its panes have been quiet. It first backs up anything that would be lost.

**Roles.** `launch --role` compiles a contract from `roles.py` into three walls: Claude Code's sandbox settings
(shell commands), permission rules (Read, Grep, Glob, Edit, Write) and the `--tools` list (`claude.role_settings`,
`claude.launch_args`). The pane holds no login. Its hooks only save events; the flush runs the finish
(`adhoc.finish`): stage, then the verify command under `srt` with the same contract (`sandbox.run`), then
`publish.publish`, which commits, pushes and opens the pull request in muster's own process with hooks off.
Muster's git on a role worktree names the git directory recorded at launch (`publish.git_of`), never the one the
worktree's `.git` file points to.

### A pipeline run

`launch --plan` or `launch --design` makes an ad-hoc role run (`"pipeline": true`) whose controller is `muster/pipeline.py`. The
`flush` advances it once a minute; no agent holds the loop. State is `pipeline.json` in the run's folder, saved
before every side effect, so a crash repeats an action rather than skipping one. A `--design` run begins with two planning steps: `plan` (one walled planner writes `docs/plans/<design>`) and
`plan-review` (two reviewers side by side); when the plan holds, muster commits it with the design and the task
loop starts. The task steps are `coder`, `review`,
`branch-review`, `branch-fix`, `branch-rereview` and `conclude`, then `finished` (or `stopped`). Each step
starts fresh role sessions in new tabs of the run's workspace. The check and the commit are the role run's own
(`sandbox.run`, `publish.publish`). When a step cannot go on, `pipeline.py` opens a request of kind `question`
through `muster.decisions` (Retry, Skip, Stop the pipeline); the gateway or `muster decisions list` shows it, and
the controller reads the answer on a later flush. A reviewer runs with loopback allowed: it can reach every
service this machine serves on loopback.

## Three processes

| Process | What starts it | Entry | Main modules |
|---|---|---|---|
| CLI / cron | `hermes muster <command>`: cron runs `tick`, `flush` and `cleanup`; the Hermes agent runs `launch`, `recover`, `recommend` and `open` | `cli.SUBCOMMANDS` | `intake`, `adhoc`, `runs`, `cleanup`, `decisions` |
| Pane hook | Claude Code in the builder's pane runs `hermes muster hook <event>`. The builder also runs `hook propose`, `done` and `duplicate` itself | `events.hook` → `adhoc.hook` with `--card` | `events`, `adhoc`, `runs`, `bridge`, `progress`, `launcher.prompt_seen` |
| Hermes gateway | loads the plugin at startup (`__init__.register`) | `gateway.setup`, `gateway.on_dispatch` | `gateway`, `channels/*`, `decisions`, `conversation`, `progress` |

The three processes share no memory. They communicate only through files under `<data dir>` (`$HERMES_HOME/plugin-data/muster/`), through the kanban board, and through Hermes's notifier.

## Module map

| Module | Owns |
|---|---|
| `cli` | The `hermes muster` subcommands and which module runs each |
| `config` | Settings, their validation, the prompt files, and `data_dir()` |
| `core` | Shared plumbing: the files muster writes, the data paths, the one subprocess seam (`run`, which tests replace), `kanban()`, the environment, the board check, the chat target and `subscribe()`, and `save_json` |
| `launcher` | The launch engine both routes use: the launch record (`plan`), `ensure` and its worktree, tab, agent and prompt steps, the launch lock, the prompt-seen evidence, and launch-failure reporting and `recoverable` |
| `intake` | The issue route: approval rules, the issue brief, the card, `launch`, `recover_card`, `intake` and `tick`, plus `recover`, which dispatches `hermes muster recover` for every kind of card |
| `hold` | Duplicate holds: a cheap model judges an automatic approval before it launches |
| `adhoc` | The ad-hoc route: `launch_run`, `recover`, its `hook --card`, and what its events mean (`deliver`, `reconcile`, `verify`, `complete`) |
| `roles` | What each role may touch: the contracts (`ROLES`) and one run's filled-in paths (`resolve`) |
| `sandbox` | One command inside a role's wall, under `srt`: the verify command and `role_prepare` |
| `publish` | A role run's commit, push and pull request, made by muster: `git_of`, `guard`, `stage`, `publish` |
| `runs` | Every run's directory `<data dir>/runs/<card>/` and its durable event delivery: `enqueue`, `drain`, gateway acks and `flush` |
| `events` | The issue route's hooks, wait cards, design proposals and their approval gate, and `replay` for issue-run outbox entries |
| `bridge` | The pane side of a permission prompt: record it, wait for the human's answer, then print it as the hook's decision |
| `decisions` | The request store (one JSON file per question, approval or build), the actions a tap carries out, and the activation handoff after a merge |
| `gateway`, `channels/` | The gateway side: present requests in Telegram or Slack and take the answers |
| `conversation` | A run's topic or thread, and where its messages go |
| `progress` | The evidence behind each run's status message |
| `cleanup` | Close finished workspaces, after backing up unsaved work (Git preservation lives here) |
| `ledger` | Standalone only: the card ledger as one JSON file per card, with the verbs of `hermes kanban` |
| `inbox` | Standalone only: `muster decisions list\|show\|answer`, `muster ledger`, and the sweep `flush` runs |
| `claude` | The Claude Code adapter: launch arguments, hook settings, and payload parsing |
| `hermes_private` | The only module that touches private Hermes names (see [AGENTS.md](../AGENTS.md)) |

## Two backends

`config.standalone` picks the backend. `hermes muster` leaves it `False`: the ledger is `hermes kanban`, settings come
from the plugin context, and the gateway shows decisions in Telegram or Slack. The `muster` command sets it `True`
(`cli.standalone`): `core.kanban()` calls `ledger.py` instead of `hermes kanban`, settings come from
`$MUSTER_HOME/config.toml`, and `inbox.py` lists and answers decisions. `inbox.sweep` runs the gateway's channel-free
housekeeping from `muster flush`. `tests/test_kanban_contract.py` runs on both backends, so they cannot drift. The
design is in [`docs/decisions/2026-11-21-standalone-muster.md`](decisions/2026-11-21-standalone-muster.md).

## Where durable state lives

| Path | Written by | Holds |
|---|---|---|
| kanban board (`board` setting) | `intake`, `adhoc`, `events`, `runs`, `decisions` | One ledger card per run; wait, review and Activate cards; card comments such as the links (with `host`) and proposal versions |
| `<data dir>/intake/<card>/` | `intake`, `launcher`, `hold` | `launch.json` (the issue launch record, with its `host`), `launch.lock`, `prompt-seen.jsonl`, and a held duplicate's record |
| `<data dir>/runs/<card>/` | `runs`, `adhoc`, `events`, `progress`, `conversation` | `outbox/`, `sent/` and `lock` for every run. Only an ad-hoc run has `run.json` (its launch record is `run.json`'s `launch`), `brief.md`, `caller-brief.md`, `settings.json`, `launch.lock` and `prompt-seen.jsonl`. Every run has `proposals/`, `activity/`, `progress.json` and `conversation.json` |
| `<git dir>/muster-card.json`, `muster-brief.md`, `muster-launch-owner.json` | `intake`, `launcher` | The issue worktree's link to its card (it carries `host`), the audit copy of its brief, and which launch owns the checkout |
| `<data dir>/decisions/` | `decisions`, `bridge`, `gateway` | One request per file; finished requests move to `archive/` |
| `<data dir>/workspaces/`, `<data dir>/backups/cleanup/` | `cleanup` | Analysis workspaces muster opened (each with its `host`), and backups made before cleanup |
| `<data dir>/logs/` | all | Cron and hook logs, and the `tick` lock |

## Tracing

- **Issue launch:** `intake.tick` → `intake.intake` → `intake.launch` → `launcher.ensure`. Its record is `<data dir>/intake/<card>/launch.json`, and the cron's output says which step failed.
- **Ad-hoc launch:** `adhoc.launch` → `adhoc.launch_run` → `adhoc.relaunch` → `launcher.ensure`. Its record is `<data dir>/runs/<card>/run.json`.
- **Recovery:** `intake.recover` takes the tick lock, then routes the card. A card with `run.json` goes to `adhoc.recover`. A held card goes to `hold.release`. Anything else goes to `intake.recover_card`. Both routes resume through `launcher.ensure`, from the step the record names.
- **One hook:** `events.hook`, or `adhoc.hook` with `--card`, saves the event to `runs/<card>/outbox/`, then calls `runs.drain`. A delivered event moves to `sent/` until the gateway acks it, and `<data dir>/logs/runs.log` records every delivery and failure. If an event is stuck, look at the entry left in `outbox/`: its `error` field says why.
