# Agent kinds: Codex, pi and omp beside Claude Code

Design approved 2026-11-29 (the session agent acted as approver, by the human's instruction). Three pull requests,
in this order; each is built, reviewed and proven with a live run before the next starts.

## Problem

Muster launches Claude Code only. `agent_kind` exists and refuses anything else (`claude.get_adapter`). The role
walls, the events and the model names are all written in Claude Code's terms. The human wants runs, roles and the
pipeline on Codex, pi and omp too.

## What was measured first (2026-11-29, this machine: codex 0.171, pi 1.5/1.7, omp 19.3, srt, hc)

- **Codex** has hooks with Claude Code's payload field names (`UserPromptSubmit`, `PostToolUse`, `Stop`,
  `SessionEnd`, `PermissionRequest`). They load per run from `-c hooks.<Event>=[…]` on top of the user's own
  config, and run unattended only with `--dangerously-bypass-hook-trust`. `-c check_for_update_on_startup=false`
  removes a start dialog. A permission profile in a per-run `CODEX_HOME/config.toml` walls shell commands and
  `apply_patch`: `"/" = "read"`, a hidden path `"deny"`, a path under it re-opened `"read"`, the worktree
  `"write"`, a locked path inside it `"read"`, and a domain allowlist with `features.network_proxy = true`. A
  per-run `CODEX_HOME` finds the login through a symlink to `~/.codex/auth.json`.
- **pi and omp** have no hooks file and no sandbox. Both load a TypeScript extension per run with `-e <file>`,
  whose handlers see prompt, tool result, turn end and shutdown. Both run whole inside `srt` with every wall probe
  held, in print mode and as a terminal UI, given: a per-run agent directory (`PI_CODING_AGENT_DIR`; omp also
  `PI_CONFIG_DIR`), `allowPty` for pi, `PI_PROXY` set to the wall's proxy for omp, the provider's API domain
  allowed, and an API key in the environment.
- **hc** (herdr-core) reports `status.app` `codex`, `pi` and `omp`, also when the foreground program is `srt`.
  `herdr agent start --kind` accepts all three.

## Chosen approach

**1. One adapter module per kind** (`muster/codex.py`, `muster/pi.py`, `muster/omp.py`), as decision
2026-10-07 planned; no base class. An adapter turns (model, hook command, run directory, role contract or none)
into: the files it writes under the run directory, the full command line, and env pairs. `agent_kind` accepts
`claude`, `codex`, `pi`, `omp`. `muster launch --agent <kind>` overrides it for one run. The kind is saved on
the launch record and every later step reads it from there (a setting change never re-reads a live run as another
kind); a record without one is `claude`.

**2. Events arrive in Claude Code's shape.** Each adapter's native mechanism calls the same `muster hook <event>`
with a payload using Claude Code's field names, so `events.py`, `bridge.py`, `progress.py` and the launcher's
prompt evidence are unchanged.
- Codex: `-c hooks.…` flags for `UserPromptSubmit`, `PostToolUse`, `Stop`, `SessionEnd`, `PermissionRequest`.
- pi, omp: one extension file shipped in the package, loaded with `-e`. It maps prompt submitted, tool result,
  settled turn and shutdown to `prompt`, `prompt`, `stop`, `session-end`.

**3. Plain runs (issue and ad-hoc, no role) are unconfined for the three new kinds.** pi and omp never ask.
Codex's own sandbox keeps a worktree's git directory read-only and the network off, so a builder could not commit
or push; it is started with `--dangerously-bypass-approvals-and-sandbox`. The user's own config, extensions and
login load, as Claude Code's do. Cut test: without this a Codex run cannot open a pull request. The control is
the human's review of the pull request; a role is the wall.

**4. Asking the human without an ask tool.** Muster answers Claude through its dialog. The other kinds have none,
so their brief gets a different `ask-the-human` text: ask by running `$hook notification` with the question as
JSON on stdin (the existing event that opens a wait card), then stop; the answer arrives as the next prompt in the
pane. A design approval's verdict (`design-reply-approve/revise`) is typed into the pane through the path the build
send-back already uses (`decisions._send`), for kinds without a dialog only.

**5. Roles.** The contract (`roles.py`) and `sandbox.py` (verify, role_prepare) do not change.
- Codex: native. A per-run `CODEX_HOME` under the run directory holds `config.toml` (the permission profile
  compiled from the contract, `approval_policy = "never"`, the hooks, no web search, no MCP servers) and a symlink
  to the login. Nothing of the user's config loads. No per-tool list: the profile is the wall.
- pi, omp: the launch line is `srt --settings <run>/agent.srt.json -- <kind> …`. The settings are the contract's
  profile plus what the harness itself needs: its install and per-run agent directory, `allowPty`, and the
  domains in the new setting `role_agent_domains`. The role's tool list goes to `--tools`. Credentials: the
  per-run agent directory gets the API-key entries of the harness's own store (pi: `auth.json`; omp: `.env`).
  Subscription logins are not copied: a copy that refreshes its token can sign the original out.
  Cut test for the per-run directory: an agent that can write its harness's config escapes the wall the next time
  the human starts that harness.
- Hosts: herdr-core and Orca type the launch line, so they take the `srt` wrapper; their checks look for the kind
  anywhere in the foreground command, not only first. The herdr TUI starts the kind's executable itself, so pi and
  omp roles are refused there with a message that says so.

**6. Models.** `agent_model` empty means the harness's own default (Claude Code: `opus`, as today). The pipeline
keeps writing `haiku`, `sonnet`, `opus` in plans; a new list setting `model_tiers` (`"sonnet=gpt-6.2-sol"`) maps
them. For `claude` the map is the identity. For another kind a pipeline launch with a missing tier is refused
before any worktree, naming the setting.

**7. Role prompts** lose the Claude-only line about its command check for other kinds.

## Pull requests

1. **Kinds and plain runs:** points 1 to 4, hosts' kind detection, fakes and tests per kind, docs.
2. **Codex roles and model tiers:** points 5 (Codex), 6, 7.
3. **pi and omp roles:** point 5 (pi, omp).

Each ends with a live run on herdr-core against a throwaway repo, from a separate `MUSTER_HOME`.

## Cut and why

- **Mixed kinds in one pipeline** (a Codex reviewer for a Claude coder): nothing asked for it; the record's kind
  makes it a small later change.
- **Subscription logins for pi and omp roles:** see point 5; API keys only.
- **pi and omp roles on the herdr TUI:** its start command cannot take a wrapper.
- **A permission bridge for pi and omp:** they have no permission dialogs.
- **Per-tool lists for Codex roles:** Codex has no such flag; the profile already denies the writes.
- **Reading `AskUserQuestion`-style answers into Codex, pi or omp:** no dialog to answer; point 4 instead.

## Open questions

- Orca: the typed line and the checks are built and unit-tested; a live Orca run with each kind is not part of
  this work.
- Whether Codex rewrites `auth.json` in place or by rename when it refreshes a token (a rename would leave the
  per-run symlink replaced and the original stale). Checked in PR 2 before the symlink is relied on; if it renames,
  the role uses the user's `CODEX_HOME` with the profile under `-p`.

## Deviations
- T1 commit 8aaa225 — deviation: none (an unused import removed from muster/claude.py) — parked: none
- T2 commit 6f6afb1 + e52672d — deviation: review fixes in e52672d: the word after `--` counts as the agent only after an interpreter or srt; a program path with a space is recognised; the herdr host refuses a wrapped command line; an unknown kind fails in launcher.plan — parked: none
- T3 commit f0d8a8e + 2f39dcc — deviation: review fixes and one live finding in 2f39dcc: adapters take the worktree path (cwd) so Codex is started with the folder already trusted, since its trust dialog blocked the first live launch; the Codex gone-agent check skips a run with an open wait; a role on another kind is refused before the plan or design file is read — parked: none
- T4 commit ec40eaa + fdda465 — deviation: review fix and one live finding in fdda465: a typed verdict the hook already saw is finished as delivered before the stale-version check; the plain ask text forbids built-in question tools, since Codex has a question UI of its own that muster cannot see — parked: none
- T5 commit 729a75f — deviation: the Codex, pi and omp section of docs/setup.md also records three facts measured live: the trusted-folder flag, asking through the hook, and the macOS permission dialog that can block Codex — parked: none
- T6 commit d9a3ca5 — deviation: the live test found omp sends no reason on shutdown, so the extension reports every omp shutdown as the session ending; checked live that /new in omp emits no shutdown at all — parked: none
- review commit 7583ba2 — deviation: Codex registers no PermissionRequest hook (it cannot fire in a bypass run and replaced the user's own); the plain ask is a here-document, not a file; omp sub-agent events are dropped; a typed verdict's retry carries the human's revisions, recovery never types, and a verdict is refused when the builder was already answered in the pane; the unused adapter test seam is deleted — parked: https://github.com/jasonrr/hermes-muster/issues/118
- review commit 8cb267e — deviation: "already answered in the pane" counts prompts since the proposal version was saved, not since the request; a retry's card is rebuilt from the amended revisions — parked: none
- PR 2 (Codex roles, #120) supersedes point 5 for Codex and the second open question: Codex saves its login by rename, so a role runs on the user's own Codex home with the wall given on the command line; a worktree that ships `.codex` is refused (https://github.com/jasonrr/hermes-muster/issues/119); the user's own Codex hooks keep running outside the wall (accepted: they are the operator's own and cannot be turned off without muster's)
- PR 2 T1 commit def4bac — deviation: none — parked: none (review p3s dropped: a tier mapped to a path-like or tier-like name is passed once to -m and is harmless; duplicate tier entries are refused in T2's commit)
- PR 2 T2 commit e937694 — deviation: model_tiers also refuses a tier named twice (Task 1 review) — parked: none
- PR 2 T3 commit afa4447 — deviation: none; live on herdr-core a walled Codex coder refused a write outside its worktree and a read of the Codex login — parked: none (review p3s dropped: the early base check can miss an unresolved base or a differently-cased name, and the check at each start still refuses)
- PR 2 T4 commit 0afcdef — deviation: none (reviewed by the controller reading the diff; the branch review covers it) — parked: none
- PR 2 T5 commit 85ba022 — deviation: the live tests point CODEX_HOME back at the real Codex home (the suite's sandbox fixture empties it); live on herdr-core a one-task pipeline ran a walled Codex coder and reviewer to a pull request — parked: none
- PR 2 review commit 967a806 — deviation: the Codex home is saved on the run at launch; a writable path is ruled by its real path only and a link inside the worktree that leaves it refuses the role; role prompts use one wording for every kind (no per-kind words in code); the pipeline's fixed tiers are named once — parked: none
- PR 2 review commit aa09478 — deviation: a writable path that is itself a link refuses a Codex role's start (the verify step could swap the cache folder for a link) — parked: https://github.com/jasonrr/hermes-muster/issues/121
