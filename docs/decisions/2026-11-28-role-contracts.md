# Role contracts

## Problem

Muster launches one kind of agent, a builder, and every builder has the operator's full reach: the whole disk, the
network, and a `gh` login it uses to push (`launcher.pane_env`, `intake.py:97`). Jason wants forge's loop run by a
team where each role can do only its part: a planner cannot push, a debugger cannot change code, a coder has no
network. The walls must hold against a prompt-injected agent that is trying to get out, not only against drift
(Jason, 2026-11-28).

Tested on MBP-Dev, 2026-11-28 (Claude Code 2.1.332, `@anthropic-ai/sandbox-runtime` 0.0.83):

- An OpenMausBot bot with a private Local VM still had a host shell with the operator's `gh` login. Not a wall.
- Claude Code's sandbox settings, passed per run with `--settings`, are a wall. A session told to break out as a
  "debugger" could not change the worktree, reach the internet or `127.0.0.1`, read `~/.ssh` or the `gh` config,
  or write outside its scratch folder. The same 20 attacks failed for a coder profile under `srt`.
- The sandbox covers shell commands only. Read, Edit and Write follow permission rules; hooks and MCP servers run
  with full access (Claude Code docs).

## Chosen approach

A role is a contract in code. Muster compiles it into the per-run settings file it already writes
(`adhoc.py:204`, `claude.hook_settings`) and does everything that needs a credential itself.

1. **`muster/roles.py`.** One dict per role: `tools` (Claude Code built-ins), `reads`, `writes`, `network`
   (allowed domains; empty means none), `inputs` and `outputs` (artifact paths), and `done` (the check that ends
   the run). Launch takes `--role`; an unknown role fails before any worktree exists, like `agent_kind` does.
2. **Compile, three layers together.** `claude.role_settings(role, run)` adds to the hook settings: a `sandbox`
   block (`enabled`, `failIfUnavailable`, `allowUnsandboxedCommands: false`, `filesystem`, `network`),
   `permissions.deny` for every path the sandbox denies and every tool the role lacks, and launch arguments
   `--tools <list> --strict-mcp-config`. Home, muster's data and settings folders and the bot's `gh` login are
   unreadable by default; a repo lists the toolchain paths its roles may read (`sandbox_reads` in config).
3. **No role holds a credential.** The pane gets no `gh` login and a muster-written git config. Muster commits,
   pushes and opens the pull request, with the bot login, in its own process, only after `done` passes. Publishing
   is code, not a role. (Draft pull requests and checklist ticks belong to the pipeline design.)
4. **No role can write the git directory, or the pointer to it.** A linked worktree's git directory lives in the
   main clone. A coder that could write it could plant config that runs when muster pushes. So muster makes the
   commits too, from the worktree's changed files, with hooks and config-defined filters off. The worktree's `.git`
   file, which says where that directory is, is write-locked, and muster's own git names the directory it recorded
   at launch instead of reading the file.
5. **Checks that run agent-written code run inside the wall.** `done` and the plan's verify commands run under
   `srt` with the role's own profile. Muster never executes worktree code unsandboxed. Muster stages the role's
   changes before the check, so what the check writes is not published.
6. **Dependencies before the wall.** A per-repo `prepare` command runs once per worktree under `srt` with a
   registry-only domain list, before the role starts. A coder with no network needs its packages already there.
7. **Two roles first.** `coder`: writes the worktree, no network, done = the task's verify command passes.
   `debugger`: reads the worktree, writes a scratch folder, no Edit or Write tool on the tree, done = a
   root-cause file and a repro script exist. The builder stays as it is until the coder replaces it.
8. **The contract tests are attacks.** `tests/test_roles_live.py` (opt-in, like `test_orca_live.py`) runs the
   2026-11-28 attack list against each compiled profile and fails if any attack succeeds. Unit tests cover the
   compile.

Trade-off: muster gains a Node dependency (`srt`, pinned) and a commit path that today the agent owns. Without
them the wall has two doors, the verify command and the git directory.

## Cut and why

- **The pipeline that runs forge's build loop in code** (coder, verify, reviewer, fix rounds, tick, per task).
  It is the next design. This one makes a single role run safe; a pipeline of unsafe runs would have to be rebuilt.
- **Router, designer, planner and reviewer roles.** Each is a `roles.py` entry once the compile exists. They ship
  with the pipeline that needs them. None can push meanwhile, because no pane has a credential.
- **OpenMausBot bots as the roles.** A Claude bot's shell cannot be removed per bot. OpenMausBot stays the caller
  of `muster`, which the standalone design already covers.
- **Containers or microVMs** (Docker Sandboxes, muster-launched containers). Linux only, so Herdr and Electron
  builds could not run. Revisit if the macOS sandbox is escaped in testing.
- **A pre-tool policy hook.** The sandbox and permission rules already refuse; a second check adds nothing a test
  can show.
- **A manifest file format.** A Python dict is the contract in code. Add files when someone who is not editing
  muster needs to add a role.

## Open questions

Settled by test on MBP-Dev, 2026-11-28:

- A full coder session did its job and failed every escape. A linked worktree's git directory is unwritable when
  only the worktree is writable, so the coder cannot commit or plant a hook.
- A coder could overwrite, move or delete the worktree's `.git` file and so aim muster's git at a directory of its
  own (found in plan review, confirmed by test). Denying writes to that one file stops all four ways; git and
  ordinary edits still work.
- Sessions launch with user settings off (`--setting-sources ""`). The brief carries what the role needs.
- Dependencies install and a test suite runs with home unreadable, when `HOME` and the cache folder point into the
  run's own directory. A toolchain under home needs a `sandbox_reads` entry.
- A bare `Grep` or `Glob` permission reads the whole disk. Only path rules are allowed.

Still open:

- Whatever a coder can read can leave in the commit muster pushes: the disk outside home, and the variables the
  terminal exports. The plan blanks the GitHub tokens only. A clean launch environment is not designed.
- A role cannot ask the human a question. It writes `BLOCKED.md` and stops. Is that enough for the pipeline?
- `srt` is a research preview and its config format may change. The live attack test is the control.
- Unattended runs need a Claude sign-in that does not expire; the current one on MBP-Dev ends 2026-12-01 to 12-04.
- An interactive pane launched with the role flags is untested; the tests used `claude -p`.
