# Plan: role panes start with an empty environment (card t_efd28df7)

Design approved by the human as proposal v2 (2026-11-28): every host gets a clean launch for a run with a role,
each verified by a real `muster launch --role debugger` on this Mac. Part 2 adds the debugger Write attack on a tracked file.

Probe already done: `env -i PATH=... HOME=... claude -p ...` answers (sign-in is in the macOS Keychain).
Probe during planning: Orca's `claude` wrapper is a PATH shim (Orca.app/Contents/Resources/bin, enabled by
ORCA_PANE_KEY / ORCA_CLI_BIN_DIR / ORCA_USER_DATA_PATH), not a shell function, so `env -i` with the shell's own
PATH still reaches it. That replaces the design's Orca subshell with the same `env -i` line as herdr-core; Orca's
own pane variables are carried only if the live launch shows detection needs them (deviation, said in the PR).

Tests run with /Users/jasonrosoff/Code/hermes-muster/.venv/bin/python (pyproject sets pythonpath = ["."], so it runs
this worktree's code; this worktree defines no setup script). Below, PY means that path. The suite runs as
`env -u MUSTER_PANE $PY -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`
(docs/learnings.md, role-contracts), compared against unchanged main the same way.

## Task 1: the clean prefix, shared by the hosts
Files: muster/hosts/__init__.py, tests/test_hosts.py.
- Test first: `clean_env(["A=1"], ("X",))` returns `env -i PATH="$PATH" HOME="$HOME" TERM="$TERM" LANG="$LANG" X="$X" A=1`.
  A real-shell test: `zsh -fc` and `bash -c`, with MUSTER_MARKER=leak exported, run
  `<clean_env(["A=1"])> /bin/sh -c 'echo ${MUSTER_MARKER-absent} $A'` and print `absent 1`, while today's
  no-role line `env A=1 /bin/sh -c ...` prints `leak 1`.
- Code: BASICS = ("PATH", "HOME", "TERM", "LANG") and clean_env(env, keep=()); pairs shlex-quoted as today,
  basics and keep written NAME="$NAME" so the pane's shell expands them. Pattern: herdr_core.start_agent's env line.
- Verify: `$PY -m pytest -q tests/test_hosts.py`
- Exists because: nothing builds a launch line from nothing today; three hosts need the same one.

## Task 2: hosts take `clean`
Files: muster/hosts/herdr_core.py, muster/hosts/orca.py, muster/hosts/herdr.py, muster/hosts/__init__.py (contract
docstring), tests/test_herdr_core.py, tests/test_orca.py, tests/test_hosts.py (herdr), tests/fake_herdr.py if it must accept `pane run`.
- Test first, per host: `start_agent(..., env, clean=True)` types `<clean_env(env, KEEP)> claude <args>` (herdr-core,
  Orca); herdr runs `herdr pane run <pane> "exec <clean_env(env, KEEP)> /bin/zsh -f"` before `herdr agent start`.
  clean=False (default) does exactly what it does today (existing tests unchanged).
- Code: `start_agent(name, kind, pane, args, env, clean=False)` in all three; each module has `KEEP = ()` (the host's
  own pane variables its detection needs, filled only from live evidence in Task 4). The contract docstring says what clean means.
- Verify: `$PY -m pytest -q tests/test_herdr_core.py tests/test_orca.py tests/test_hosts.py tests/test_launch.py`
- Exists because: today every host passes the pane's whole environment to Claude.

## Task 3: the launcher asks for it on a role run
Files: muster/launcher.py (take_agent), tests/test_role_runs.py.
- Test first: a role launch's start is clean; test_a_launch_with_no_role_is_unchanged also asserts it is not.
- Code: `host.start_agent(..., rec["env"], clean=bool(rec.get("tools")))` (tools is set only for a role run,
  adhoc.launch_run). Pattern: `launch_args(..., rec.get("tools"))` on the same call.
- Verify: `$PY -m pytest -q tests/test_role_runs.py tests/test_launch.py tests/test_launch_herdr_core.py tests/test_launch_orca.py`
- Exists because: the hosts need to know a run is a role run.

## Task 4: live launches on all three hosts, then trim
- For each host (herdr-core, orca, herdr), in a throwaway MUSTER_HOME with a files ledger and worktrees folder (as #97
  did): export MUSTER_MARKER=leak in the launching shell, then `muster launch --role debugger` on a throwaway branch of a
  scratch clone. The brief asks it to run `env | cut -d= -f1 | sort` in Bash, put the names in root-cause.md, and
  write repro.sh. The host's login shell sources the operator's rc files, so also check names the rc exports (names
  only, never values). Check: no approval dialog, signed in, card completes (flush by hand), the names are only the
  allowlist plus what Claude Code and its sandbox set themselves.
- If a host's detection fails, read its pane env for the variable it needs, add it to that module's KEEP, and say
  why in the PR. An operator credential: stop and ask.
- Try dropping TERM and LANG one at a time on herdr-core; keep only what is needed.
- Exists because: the brief requires the real launch, and the allowlist must be as small as a real launch allows.

## Task 5: debugger Write attack on a tracked file
Files: tests/test_roles_live.py.
- test_a_real_debugger_writes_its_report_with_the_write_tool_and_nothing_in_the_tree also asks the Write tool to
  overwrite app.py (tracked), and asserts `git status --porcelain` is empty and app.py unchanged.
- Verify: `ROLES_LIVE=1 $PY -m pytest -q tests/test_roles_live.py`. If the write lands: p1, fix role_settings, not the test.
- Exists because: the brief; the test today covers only a new file.

## Task 6: docs
Files: docs/reference.md (Roles, "What the wall does not cover"), docs/setup.md#roles, docs/learnings.md.
- Remove the "variables your terminal exports" limit for role panes; say what a role pane's environment holds.
- Verify: `rg -n "terminal exports" docs` shows nothing about role panes.

## Plan attack (fresh sub-agent) and what changed

- herdr `pane run` semantics unknown → probed live before coding (herdr 0.9.5): it types the line into the pane's shell
  and returns; the foreground becomes `/bin/zsh -f` in under a second, and `herdr agent start` detects Claude there.
  The start waits for that foreground (SHELL_WAIT) before `agent start`.
- hc and Orca detection without host variables → probed live: hc shows the agent under `env -i` with no extra
  variable; the Orca live launch delivered its brief with none either. So no per-host KEEP list was built (cut: nothing
  needs it).
- `clean=bool(tools)` would miss an empty tool list → `clean=rec.get("tools") is not None`, matching launch_args.
- fake_herdr rejects unknown verbs → it models `pane run` and `pane process-info`.
- Empty TERM/LANG when unset, fish's PATH quoting, an old role Claude adopted across an upgrade: parked (see PR).
- A clean start on a pane whose Claude is already booting, or one herdr cannot describe (per-task review) → nothing
  typed into Claude, and a refusal when the foreground is unknown.
