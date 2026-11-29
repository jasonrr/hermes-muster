# Set up Muster

This guide installs Muster, connects it to your repositories and chat, and checks the setup. For what
Muster does, start with the [README](../README.md).

## Requirements

- Hermes >= 0.23.1, with its gateway running and connected to Telegram or Slack.
- herdr TUI >= 0.9.3, Orca (its runtime reachable whenever cron ticks: `orca serve service install`), **or** the Herdr desktop app (`herdr-core`, `hc` >= 0.1.20), `git`, `gh` (logged in) and a coding agent, signed
  in: Claude Code (`claude`), Codex (`codex`), pi (`pi`) or omp (`omp`).
- macOS or Linux.
- Local clones of the repositories Muster will work in.

## Install

1. Install the plugin:

   ```bash
   hermes plugins install <path-or-git-url>
   ```

2. Enable it and add its settings in `$HERMES_HOME/config.yaml`. Hermes loads the plugin only if it is in
   `plugins.enabled`:

   ```yaml
   plugins:
     enabled: [muster]
     entries:
       muster:
         settings:
           approver_login: your-github-login
           approver_id: 123456      # gh api user --jq .id
           repos: ["you/app", "you/site=/srv/site"]
           board: muster
   ```

   For Slack, also set the [Slack settings](channels.md#slack-setup).

3. Create Muster's kanban board. The slug is your `board` setting:

   ```bash
   hermes kanban boards create muster
   ```

   Then add `"human_notices": true` to the board's `board.json`
   (`${HERMES_HOME:-$HOME/.hermes}/kanban/boards/muster/board.json`). This is Hermes's own setting. With it,
   a status ping reads "✔ <task>" followed by Muster's text. Without it, the ping reads
   "✔ [muster] Kanban t_… done — <task>", which says "done" while review is still under way.

4. Copy the cron scripts and schedule them:

   ```bash
   cp scripts/*.sh "${HERMES_HOME:-$HOME/.hermes}/scripts/"   # from this repo
   hermes cron create "every 1m" --no-agent --script muster-tick.sh --name muster-tick
   hermes cron create "every 5m" --no-agent --script muster-cleanup.sh --name muster-cleanup
   hermes cron create "every 1m" --no-agent --script muster-flush.sh --name muster-flush
   ```

   `tick` starts newly approved issues. `cleanup` removes finished workspaces. `flush` delivers events a
   pane could not deliver itself.

5. Restart the Hermes gateway. It registers Muster's chat handlers only when it starts, so restart it
   after every install or update. The gateway and the panes must use the same `HERMES_HOME`.

6. Check the setup without launching anything:

   ```bash
   hermes muster tick --dry-run
   ```

The `hermes muster` commands do not exist under `plugins.isolation: host`, because Hermes then skips
plugin CLI commands.

### Before installing an update

Run the acceptance gate against the checkout you are about to install, and install only on `PASS`:

```bash
HERMES_AGENT_DIR=~/.hermes/hermes-agent ~/.cache/muster-acceptance/venv/bin/python tests/acceptance/gate.py
```

`tests/acceptance/README.md` builds that interpreter once. `FAIL`, `BLOCKED` (a skip, xfail or xpass) and
`CONFIG MISMATCH` all stop the install; the gate prints the reason or the differing key names. It reads only
the display and Muster keys it checks from `config.yaml`.

The gate expects Hermes to clean up the coordinator's tool-progress bubbles in Slack once a turn succeeds.
That is one line in `config.yaml`, for you to add (it applies to every Slack turn, your own chats with your
Hermes agent included):

```yaml
display:
  platforms:
    slack:
      cleanup_progress: true
```

## Configuration

Settings go under `plugins.entries.muster.settings`. Three are required: `approver_login`, `approver_id`
and `repos`. Commands that launch, recover, recommend or clean up refuse to run while a setting is missing
or malformed.

### Who approves and which repositories

| Key | Default | Meaning |
|---|---|---|
| `approver_login` | (required) | The GitHub login allowed to approve work. Compared case-insensitively; `approver_id` is what authorizes. |
| `approver_id` | (required) | That account's numeric GitHub id (`gh api user --jq .id`), unquoted. A login can be renamed; an id cannot. |
| `label` | `agent-ready` | The label that authorizes work when the approver applies it. |
| `bug_label` | `bug` | Issues with this label are briefed as bugs; all others as features. |
| `auto_approvers` | `[]` | Bots allowed to start work on their own issues. See [automatic approvals](#automatic-approvals). |
| `repos` | (required) | A list of `owner/name` (cloned at `clone_root/<name>`) or `owner/name=/abs/clone/path`. Add `@base` to name the base branch (`you/app@develop`, `you/site=/srv/site@master`). See [base branch](#base-branch). |
| `clone_root` | `~/Code` | Where clones live when an entry gives no path. |
| `worktrees` | `~/.herdr/worktrees` | herdr's worktree directory, which herdr-core shares. Orca uses its own, `~/orca/workspaces`. |
| `branch_prefix` | `muster/` | Issue branches are named `<prefix><issue number>`. Must be non-empty and used only by Muster, because cleanup treats worktrees on those branches as its own. |

### The agent and the board

| Key | Default | Meaning |
|---|---|---|
| `agent_kind` | `claude` | The coding agent for new runs: `claude`, `codex`, `pi` or `omp`. A run keeps the kind it started with; `muster launch --agent <kind>` picks another for one run. Roles (`--role`, `--plan`, `--design`) run on `claude` and `codex`; `pi` and `omp` roles are refused for now. |
| `host` | `herdr` | Terminal host for new runs: `herdr` (the herdr TUI), `orca` or `herdr-core`. A run keeps the host it started on, so changing this never moves a running job. |
| `agent_model` | empty | The model passed to the `agent_kind` agent's CLI (`--model`; Codex `-m`). Empty: that agent's own default (Claude Code: `opus`). A run on another kind (`--agent`) gets `--model` if given, else its own default. |
| `board` | `muster` | The Hermes kanban board. Give Muster its own board, and create it before the first tick. |
| `operating_profile` | `""` | The Hermes profile Muster runs as. Empty: the profile it is enabled in. See [Operating profile](#operating-profile). |
| `coordinator_name` | `Coordinator` | The name Muster's messages give your Hermes agent ("Ella is reviewing design v2"). |
| `button_hints` | `true` | `false` drops the "What each button does" list and the input hints from decision cards. The recommendation, the feedback, the reason and the deploy line always stay. |
| `gh_config_dir` | `""` | Empty: the pane uses your own `gh` login. Set it to a `GH_CONFIG_DIR` holding another login, such as a bot's, and the pane's `gh` and `git push` act as that login. The directory must contain `hosts.yml`. |
| `notes_dir` | `""` | Where [production notes](#production-notes) live. Empty means `$HERMES_HOME/plugin-data/muster/repos`. |
| `workflow_prompt_file` | `""` | A non-empty file that replaces [`prompts/builder-workflow.md`](../prompts/builder-workflow.md) in every brief. |

### Codex, pi and omp

- **Start.** Codex gets muster's hooks as `-c hooks.…` flags on top of your own config, plus `--dangerously-bypass-hook-trust` and `--dangerously-bypass-approvals-and-sandbox`. It also gets the run's worktree marked trusted on its command line (`-c projects={"<worktree>"={trust_level="trusted"}}`), because Codex otherwise shows a "Trust this folder?" dialog in a new worktree. pi and omp get `-e <checkout>/muster/pi_events.ts`, so muster must be an editable install, as for prompts.
- **Trust.** Starting Codex with the worktree trusted lets the repository's own Codex settings and hooks apply to that run.
- **Hooks.** Because of `--dangerously-bypass-hook-trust`, hooks checked into the repository (`.codex/` in the worktree) also run without Codex asking you to trust them. Muster's `-c` hooks replace your own Codex hooks for UserPromptSubmit, PostToolUse and Stop for that run; your hooks for other events still run.
- **Your setup.** On a plain run, your own config, extensions and login load, as Claude Code's do. A Codex role turns plugins, apps, web search and MCP servers off (below).
- **Unconfined.** A plain run on these kinds is unconfined (Codex's own sandbox would stop a commit and a push). Your review of the pull request is the control.
- **Codex roles.**
  - The wall is Codex's own permission profile, compiled from the role's contract (`muster/roles.py`) and given on the command line (`-c default_permissions="muster" -c permissions.muster={...} -c approval_policy="never"`). Denied: your home, muster's folders and your Codex home. The role's reads are re-opened; its writes and its run's cache are writable; locked paths are read-only. A hidden, read or locked path is ruled as given and by its real path; a writable path by its real path only. Network: off, or only the contract's domains through Codex's proxy, with loopback only for the reviewer. Never `--sandbox`, `--profile` or the bypass.
  - A writable path reached through a symlink is ruled by its real path, and a link inside the worktree that leaves it refuses the role (it would otherwise grant a write outside the worktree).
  - A writable path that is itself a link (the run's cache, scratch, or a `tmp` folder in one) refuses the role's next start, because agent-written code could otherwise point it at any folder; a link in a parent folder outside the worktree is allowed and ruled by its real path.
  - The Codex home is fixed at launch for the whole run: the run saves it, and every later session, recover and MCP list uses that one, whatever `CODEX_HOME` the process has then.
  - It runs on your real `CODEX_HOME` (your login and `config.toml`), and muster passes that path to the pane as `CODEX_HOME`. `TMPDIR` is the run's `cache/tmp`. Nothing else of your environment reaches it (the clean pane, as for Claude roles).
  - Turned off for a role: plugins (and their hooks), apps (connectors), computer use, browser use, the in-app browser, web search, and every MCP server in your Codex `config.toml`, in one `-c mcp_servers={...}` flag. A config that does not parse refuses the role. Image generation and `view_image` stay.
  - Your own Codex hooks still run in a role, outside the wall: they are your own programs, and Codex cannot turn them off without turning off muster's.
  - A repository with a `.codex` entry at its root, on the base branch or in the checkout, refuses a Codex role, because a trusted folder's `.codex/config.toml` can widen the wall. Run such a role with `--agent claude`. A walled alternative is tracked in https://github.com/jasonrr/hermes-muster/issues/119.
  - There is no per-tool list (Codex has none): the role's tool list is ignored, and the profile is the wall.
  - The agent's shell does not put the worktree's `.venv/bin` and `node_modules/.bin` first on `PATH`, so the brief tells the agent to run them by path.
  - The verify command and `role_prepare` still run in `srt`, so a Codex role needs the same `srt` setup as a Claude one.
- **Questions.** Codex has a question UI of its own that muster cannot see or answer, so a Codex, pi or omp agent asks by running `hook notification` with the question as a here-document. The question shows as a waiting card, and the answer is typed into the pane, by you or by your Hermes agent when you ask it to send it. A design approval or revision from the channel is typed into the pane by muster; if the agent is busy, the card says so and offers the same choice again.
- **Session end.** Codex reports no session end muster can tell from `/new` or `/clear`, so muster registers none: a Codex run whose pane no longer runs Codex is ended by the next flush.
- **No permission bridge** for these kinds.
- **Hosts.** herdr TUI, herdr-core and Orca can host them, Orca untested live.
- **macOS permission dialog.** The first time Codex runs in a new place, macOS may show a permission dialog that blocks every Codex process until a person answers it (seen 2026-11-29: all Codex commands hung for 15 minutes). If Codex runs hang, look for the dialog and answer it.

### Operating profile

Hermes loads Muster, its settings and its state (`plugin-data/muster`) separately in each profile. Muster runs
as the profile it is enabled in. That profile:

- is pinned in every hook command it writes (`hermes -p <profile> muster hook`, none for `default`);
- owns its notifier subscriptions (`--notifier-profile`), so that profile's gateway delivers the pings and
  wakes its agent;
- gives the pane its `HERMES_HOME`.

In a multiplexed gateway this is the served profile, not the host's. A shared transport, such as the host's
Slack adapter, is only the transport and does not change it.

Set `operating_profile` in the Hermes desktop app: Settings, pick the profile, Plugins, muster,
"Operating profile". You can also set it under `plugins.entries.muster.settings` in that profile's
`config.yaml`. It is a text field, because Hermes's plugin settings form has no list of profiles to choose from.

- **Empty** (the default): Muster uses the profile Hermes resolves. A single-profile install behaves as before.
- **A profile name** confirms it. Any other name, or an unknown one, stops Muster before it does anything, and
  the error names both profiles. That covers every `hermes muster` command and hook, and in the gateway the
  connect hook, every tap and every typed reply.
  - Hook events a running builder fires while the setting is wrong are lost, not queued. Its `done`,
    `propose` and `duplicate` commands fail visibly.
  - Fix the setting promptly. Clearing it brings nothing back.

The setting checks the profile that already runs Muster. **It never moves Muster to another profile.** Saving it
does not re-home anything. It rewrites no card, subscription, notifier cursor, decision, receipt or ACK, and
it does not start or stop a gateway scan. Runs already under way keep the hook commands they were launched
with. Moving Muster to another profile needs its own state-preserving handoff, planned and approved
separately. Enabling it in a second profile is not such a move: each profile has its own state.

- **When a change takes effect:** commands, hooks and cron ticks read it on their next run. The gateway
  reads it when it starts, so restart the gateway after changing it.
- **Rollback:** clear the field, or remove the key.

### Chat

| Key | Default | Meaning |
|---|---|---|
| `notify_platform` | `telegram` | `telegram` or `slack`. |
| `notify_chat_id` | `""` | Telegram: empty sends DMs to `TELEGRAM_HOME_CHANNEL` from `$HERMES_HOME/.env`; a group id needs `notify_user_id` too. Slack: the channel id (`C…`), required. |
| `notify_user_id` | `""` | Who may answer Muster's prompts: one id, or several separated by commas (`"42,43"`). The first is the user card subscriptions are made for. |
| `notify_chat_type` | `group` | The chat type of `notify_chat_id`. The Telegram DM fallback uses `dm`. Slack needs `group`. |
| `notify_topics` | `false` | One Telegram forum topic or Slack thread per run. Needs `notify_chat_id` and `notify_user_id`. See [run topics](channels.md#run-topics). |

### GitHub Project status (optional)

| Key | Default | Meaning |
|---|---|---|
| `project_owner` | `""` | With `project_number`, names a GitHub Project (v2) whose status moves when an issue's builder gets its brief. Empty turns this off. |
| `project_number` | `0` | That Project's number. Set both keys or neither. |
| `project_status_field` | `Status` | The single-select field to set. |
| `project_status_value` | `In Progress` | The option to set it to. |

The move happens once, after the brief is delivered, and is never retried or allowed to block a launch.
Its outcome is one card comment, such as `project: In Progress` or `project: not in Project #<n>` (only the
first 300 items are searched). The `gh` login the tick uses needs the `project` scope:
`gh auth refresh -s project`.

### Using Orca

The herdr TUI stays the default. Set `host: orca` to run new work in Orca instead.

- Muster needs an Orca runtime whenever cron ticks. Run `orca serve service install` once: it adds a LaunchAgent
  that runs `orca serve --supervise` for your profile. It waits while the desktop app is open and takes over when
  you quit it, so quitting the app no longer stalls runs. Open a window on it with the Orca app or `orca open`.
  Remove it with `orca serve service uninstall`. Muster finds `orca` at `/Applications/Orca.app/Contents/Resources/bin`.
- Quitting Orca normally (Cmd-Q) leaves agents running: Orca's terminal daemon owns them. "Quit Completely",
  "Kill all sessions" and a reboot end them.
- A configured clone is added to Orca on its first run.
- A branch with commits of its own is checked out by git, because Orca would rename it. Muster sets each repo it
  opens a terminal in to show external worktrees, so Orca can see such a checkout.
- After Orca restarts, a run's terminal is "detached" until its workspace is open in Orca again. Muster reads it
  as unknown and waits. It never ends or removes the run meanwhile, and it types nothing into a detached
  terminal or one with no agent.
- Orca's CLI cannot remove a folder project, so a `hermes muster open` folder stays listed in Orca. Closing the
  workspace closes only its muster terminal.

### Using herdr-core

The Herdr desktop app's core (`hc`) is a third host. Set `host: herdr-core` to run new work there.

- Worktrees go where the `worktrees` setting says (default `~/.herdr/worktrees`, the app's own layout).
- With no window open, Muster opens Herdr in the background. A run that still finds no window runs hidden.
- Find a hidden run with `hc ls --label muster.path=<path>`. Give it a tab with
  `herdr-app do terminal.keep --terminal <name>`, or watch it with `hc attach <name>` (Ctrl+\ detaches).
- Quitting the app (Cmd-Q) leaves terminals running. A core restart (`hc server restart`, a reboot) leaves each
  run's terminal as a bare shell, so the run then reads as agent-gone. Recover it with
  `hermes muster recover <card> --resend`.
- `hc` starts its core on demand (hc's manual); confirm with one cron tick.

### Base branch

Worktrees are cut from, and pull requests target, the repository's base branch. Without an `@base` suffix,
Muster reads `origin/HEAD` in the clone, runs `git remote set-head origin -a` once if it is unset, and
falls back to `main` with a note on the card.

An `@` right after `/` belongs to the path (`node_modules/@scope`); any other `@` in a path is read as the
suffix, so give such a path an explicit `@base`. Two clones may not share a directory name, because herdr, Orca and herdr-core
name worktrees `<worktrees>/<clone dir name>/<branch>`; give one an explicit path.

### Roles

`muster launch --role coder|debugger` starts an agent walled into a contract (`muster/roles.py`). It needs macOS
and Anthropic's sandbox runtime, pinned:

    npm install -g @anthropic-ai/sandbox-runtime@0.0.83

- `srt_bin` (default `srt`): the runtime's command, if it is not on `PATH`.
- `sandbox_reads`: extra paths every role may read. A role cannot read your home folder, muster's data folder,
  its settings or the bot's `gh` login, so list a toolchain that lives under home (for example
  `~/.local/share/uv`, `~/.nvm`). `/opt/homebrew` and `/usr/local` need no entry.
- `role_prepare`: `owner/name=command` entries. The command installs the repo's dependencies. It runs once per
  worktree, inside the wall, before the role starts, and may reach only `role_prepare_domains`. A role has no
  network, so what it needs must be installed here. Whatever is untracked when it finishes (a `.venv`,
  `node_modules`) is never published.
- `role_prepare_domains` (default `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org`).
- Pipelines (`muster launch --plan`) need the same `srt` setup, `sandbox_reads` and `role_prepare` as roles.
- `reviewer_model`: `owner/name=model` entries. The model the reviewer role (pipeline runs only) uses for that repo;
  default `sonnet`.
- `model_tiers`: `tier=model` entries (`sonnet=gpt-6.2-sol`). Plans, the pipeline and `reviewer_model`'s default say `haiku`, `sonnet`, `opus`. For a role or pipeline on another kind each is replaced by its entry here, and a launch that would need a missing one is refused before any card. A design run needs all three. A name that is not a tier passes as written. Ignored for `claude`; plain runs never use it.

A role pane's Claude starts with a clean environment too, on every host: `PATH`, `HOME`, `TERM` and `LANG` come
from the pane's shell and nothing else is inherited (the full list is in the reference, under Roles). Its shell
commands on Claude Code get the worktree's `.venv/bin` and `node_modules/.bin` in front of that `PATH`, as the verify command
has them. A tool the agent needs must be on that `PATH`; a setting it needs from an exported variable is not there.

Turn off Claude Code's LSP plugin recommendations once. The next time the "LSP plugin recommendation" dialog opens
in any session, answer "Disable all LSP recommendations". That sets `"lspRecommendationDisabled": true` in
`~/.claude.json`, which you can also add by hand while no Claude is running
([Claude Code docs](https://code.claude.com/docs/en/plugins/code-intelligence)). Otherwise the dialog can open in
a role pane once it reads a `.py` file. A role cannot answer it, and a plugin would run outside the wall. Claude
Code has no setting that limits this to role panes, so it turns recommendations off in your own sessions too.

The verify command and `role_prepare` run with a clean environment: `HOME` is a folder inside the run, and `PATH`
is the worktree's `.venv/bin` and `node_modules/.bin`, the folders holding `srt` and `node`, then
`/opt/homebrew/bin`, `/usr/local/bin` and the system folders. A tool anywhere else is not found.

After changing Claude Code, the runtime or `muster/roles.py`, run the attack test:
`ROLES_LIVE=1 python -m pytest tests/test_roles_live.py`.
After changing Codex or `muster/codex.py`, run `KINDS_LIVE=1 python -m pytest tests/test_kinds_live.py -k walled`.

## Standalone

Muster also runs with no Hermes installed, as the `muster` command. It keeps its settings, ledger and decisions in
files, and any harness that can run a shell command can use it.

1. Install it from a checkout:

   ```bash
   uv tool install --editable <checkout>
   ```

   Prompts are found only through an editable install.

2. Write `~/.muster/config.toml`. It takes the same keys as the plugin settings above:

   ```toml
   repos = ["you/app", "you/lib=/Users/you/Code/lib"]
   approver_login = "you"
   approver_id = 1234567
   host = "herdr"
   ```

   Set `MUSTER_HOME` to use another directory than `~/.muster`. Data lives in `$MUSTER_HOME/data`.

3. Run the three timers from one crontab. Cron's `PATH` is bare, so the first line must include the directory of
   `muster` (`which muster`):

   ```crontab
   PATH=/Users/<you>/.local/bin:/opt/homebrew/bin:/usr/bin:/bin
   * * * * * muster tick
   * * * * * muster flush
   */5 * * * * muster cleanup
   ```

4. Put the coordinator skills where your harness reads them: `~/.claude/skills/<name>/SKILL.md` for Claude Code and
   `~/.codex/skills/<name>/SKILL.md` for Codex. MausBot bots pick them up from those two locations. The skills are
   `prompts/escalation.md`, `prompts/dispatch.md` and `prompts/review-standard.md`; copy or symlink each one.

Decisions go through the calling harness: it runs `muster decisions list` and `muster decisions answer` (see the
[reference](reference.md#decisions-standalone)). Anyone with a shell as you can answer decisions, the coordinator
agent included, so the skill rule that it never merges, approves or allows unless you asked in the conversation is the
control.

Not available standalone:

- Telegram and Slack, and run topics. `notify_topics` is ignored.
- The duplicate check. Every run launches without it, including an `auto_approvers` launch.

## Production notes

Each repository can have a note at `<notes_dir>/<owner>__<repo>.md`, for example `you__app.md`. It goes
into every brief for that repository, issue or ad-hoc, and your Hermes agent reads it to say what a merge
triggers. Cover where production runs, how to read its config and logs, the tools and read-only credentials
the work needs, and what the builder must not touch. Also cover activation, which the builder's handoff and
your agent's check build on: what a merge triggers (often nothing), how a merged change is installed or
deployed, how to check it is live, and how to roll it back. Without a note, the brief tells the builder to
ask. You (or your agent) edit the note; the builder only reads it. See
[activation after merge](reference.md#activation-after-merge).

## Automatic approvals

A bot such as an error tracker can start work on the issues it opens. Add it to `auto_approvers`:

```yaml
auto_approvers:
  - login: "sentry[bot]"
    id: 39604003
    repos: ["you/app"]
    # label: automatic-approval   # optional; must differ from `label`
```

`login`, `id` and `repos` are required, and `repos` must be a subset of `repos` above. An issue is approved
automatically when the bot opened it in one of those repositories and the bot made the newest event for
both `label` and the entry's own label. Entries are tried in order. These runs are briefed as bugs, and
the brief and card say the bot approved them, not you.

Before an automatic approval launches, Muster asks a model whether it duplicates a live run (see
[duplicate reports](reference.md#duplicate-reports)). Muster does not pick that model. To use a cheap one:

```yaml
auxiliary:
  muster_dedupe:
    model: <a cheap model your provider offers>
```

Next: [connect your chat](channels.md).
