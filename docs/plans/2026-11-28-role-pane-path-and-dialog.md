# Plan: role panes run the verify command as written, without dialogs or git warnings (card t_ccb14f10)

The brief is the approved design for problems 1 and 3. Problem 2 was decided by the human on 2026-11-28 (two
AskUserQuestion answers on this card):

- Claude Code 2.1.332 has no settings.json key, CLI flag or env var for the LSP plugin dialog. The one documented
  control is `lspRecommendationDisabled: true` in `~/.claude.json`
  (code.claude.com/docs/en/plugins/code-intelligence, "Turn recommendations back on"). That file is global.
- A role-only `CLAUDE_CONFIG_DIR` was chosen first, then tested live: `claude -p` with a fresh config folder answers
  "Not logged in · Please run /login" (the Keychain sign-in belongs to the default config folder).
- Decision: the human sets the global key by hand (`/config`, or "Disable all LSP recommendations" in the dialog).
  Muster ships no code for it. Setup docs and the PR's Activation section say so.

Probe already done: `env -i PATH="$PWD/.venv/bin:$PWD/node_modules/.bin:$PATH" … claude -p` with
`--setting-sources ""` runs a Bash command that finds `<cwd>/.venv/bin/faketool`, and PATH starts with those two
folders. Claude Code's shell snapshot does not reset PATH.

PY = /Users/jasonrosoff/Code/hermes-muster/.venv/bin/python (pyproject sets pythonpath = ["."]). The suite runs as
`env -u MUSTER_PANE $PY -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`
(docs/learnings.md, role-contracts). It is compared against unchanged main the same way.

## Task 1: one list of worktree tool folders, used by the check and the pane
Files: muster/sandbox.py, muster/adhoc.py (role_env, role_prepare), tests/test_role_sandbox.py, tests/test_role_runs.py.
- Test first: `sandbox.TOOLS == (".venv/bin", "node_modules/.bin")`. A role launch's env has
  `CLAUDE_ENV_FILE=<run dir>/env.sh`. Sourcing that file in bash with `PATH=/usr/bin:/bin` gives
  `<worktree>/.venv/bin:<worktree>/node_modules/.bin:/usr/bin:/bin`, and sandbox.env's PATH starts the same way.
- Code: `sandbox.TOOLS`, which sandbox.env builds its first two entries from. role_prepare writes
  `export PATH=<quoted tools>:"$PATH"` to `<run dir>/env.sh` on every call (the worktree path is known there).
  role_env passes it as `CLAUDE_ENV_FILE`. Claude Code documents that it runs this file before each Bash command
  (code.claude.com/docs/en/env-vars).
- Deviation from the first draft: putting the folders on the pane's own PATH (`"$PWD/.venv/bin:…:$PATH"` in
  hosts.clean_env) was built, then dropped after the plan attack. The pane then resolves `claude` through
  `node_modules/.bin` first, so a repo depending on `@anthropic-ai/claude-code` would start its own `claude`, outside
  the wall. It also relied on the pane shell's `$PWD`. The env file uses the absolute worktree path and changes only
  the shell commands. Probe: `env -i … CLAUDE_ENV_FILE=<file> claude -p` ran a Bash command that found
  `<cwd>/.venv/bin/faketool`.
- Verify: `$PY -m pytest -q tests/test_role_sandbox.py tests/test_role_runs.py tests/test_hosts.py`
- Exists because: the pane's commands lack the worktree's tools that muster's check has, so `python -m pytest` is
  "not found" in the pane and passes for muster.

## Task 2: git stops looking in the unreadable home for its ignore file
Files: muster/adhoc.py (role_env), tests/test_role_runs.py.
- Test first: a role launch's env has `XDG_CONFIG_HOME=<run dir>/cache/config`. A launch with no role is unchanged:
  test_a_launch_with_no_role_is_unchanged already covers the env.
- Code: add the pair to role_env, next to XDG_CACHE_HOME (cache is already writable and readable by the role).
- Verify: `$PY -m pytest -q tests/test_role_runs.py`
- Exists because: every git command in the pane printed
  `warning: unable to access '~/.config/git/ignore': Operation not permitted`.

## Task 3: prompt and docs
Files: prompts/role-coder.md, docs/reference.md (Roles), docs/setup.md (Roles), tests/test_prompts.py if a golden copy exists.
- role-coder.md: files that were untracked before the role started (a `.venv`, `uv.lock`) are never published.
  Leave them alone.
- reference.md: the pane's PATH starts with the worktree's `.venv/bin` and `node_modules/.bin`, as the verify
  command's does. `XDG_CONFIG_HOME` is in the run's own folder.
- setup.md: set `lspRecommendationDisabled` once (why: a role cannot answer the dialog, and a plugin runs outside
  the wall). Note that it is global.
- Verify: `$PY -m pytest -q tests/test_prompts.py`
- Exists because: the coder worried `uv.lock` would be published, and the docs describe the old PATH.

## Task 4: live proof
- `ROLES_LIVE=1 $PY -m pytest -q tests/test_roles_live.py`.
- One real interactive `muster launch --role coder --verify "python -m pytest -q tests/test_role_runs.py"` in a
  throwaway MUSTER_HOME, against a clone of this repo with a local bare origin (pattern: #97's live run). Check that:
  the role runs the verify command as written; `hc get` / the screen shows no dialog before or after the turn ends;
  git prints no home-folder warning; and the finish reaches publish. The dialog check needs the human's global key
  set; until it is, record what shows.
- Exists because: the brief's "How to check it".
