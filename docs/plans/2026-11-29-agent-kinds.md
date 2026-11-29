# Plan: agent kinds, pull request 1 — kinds and plain runs

**Goal:** muster runs plain (issue and ad-hoc, no role) runs on Codex, pi and omp beside Claude Code. One adapter
module per kind builds the agent's command line, its env pairs and its files; every event reaches `muster hook` in
Claude Code's payload shape, so events.py, bridge.py and progress.py keep working unchanged; the kind is saved on the
launch record at plan time and read from there everywhere after; a kind without an ask dialog asks the human through
`hook notification` and gets its answers, design verdicts included, typed into its pane. Roles stay Claude-only in
this pull request and are refused for any other kind.

**Design:** `docs/decisions/2026-11-29-agent-kinds.md` — "Pull request 1: Kinds and plain runs" only (Chosen
approach points 1 to 4, the hosts' kind detection, fakes and tests per kind, docs). Points 5 to 7 are pull requests 2
and 3: nothing here plans them, and nothing here blocks them (the adapter returns the whole command line, and hosts
find the kind anywhere in the foreground command, so a later `srt … -- pi …` line needs no host change).

**Branch:** `feat/agent-kinds`

**Verify the whole feature:**

```bash
env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"
env -u MUSTER_PANE -u MUSTER_HOME KINDS_LIVE=1 .venv/bin/python -m pytest -q -s -p no:cacheprovider tests/test_kinds_live.py
```

Never run `tests/test_bridge.py` unfiltered (two self-SIGTERM tests hang in a Herdr session, docs/learnings.md:249).
Baseline on main (2026-11-29): the filtered suite passes, with the xfails listed in tests/known_failures.txt.

## The adapter interface (every task below relies on it)

One module per kind: `muster/claude.py`, `muster/codex.py`, `muster/pi.py`, `muster/omp.py` (omp imports from
pi). No base class, no registry: `core.adapter(kind)` imports `muster/<kind>.py`. Each module has:

```python
NAME: str      # how muster's messages name the agent: "Claude", "Codex", "pi", "omp"
DIALOG: bool   # True: it asks through dialogs muster answers (AskUserQuestion, PermissionRequest); only claude
def write(hook_cmd: list[str], settings: str | Path, contract: dict | None = None) -> None: ...   # its files (claude: the settings JSON)
def command(model: str, hook_cmd: list[str], settings: str | Path, tools: list[str] | None = None) -> list[str]: ...  # the WHOLE command line
def env(hook_cmd: list[str]) -> list[str]: ...   # extra "NAME=value" pairs for the pane / agent
```

`hook_cmd` is the argv every muster hook of the pane runs: `core.hook_cmd()` for an issue run,
`[*core.hook_cmd(), "--card", card]` for an ad-hoc or pipeline run. It is passed to `launcher.ensure(..., hook=)`
by each route, never stored on the record (so a recover uses the current hermes path, as `prepare` already does).

What each consumer reads from a hook payload, and who supplies it:

| Consumer | Fields it reads | Codex (native hooks) | pi / omp (the extension) |
|---|---|---|---|
| `launcher.prompt_seen` (launcher.py:164) | `prompt` (str), `session_id` | UserPromptSubmit has both | `input`.text (pi) / `before_agent_start`.prompt (omp) → `prompt`; `ctx.sessionManager.getSessionId()` → `session_id` |
| `progress.hooked` (progress.py:82) | `hook_event_name` for `prompt` events: `UserPromptSubmit` → prompt, `PostToolUse` → tool; `stop`/`session-end` by event | native names | the extension sets `UserPromptSubmit` / `PostToolUse` / `Stop` / `SessionEnd` |
| `claude.ignore` (claude.py:89) | `reason` of a session-end | no SessionEnd hook is registered (see departures) | `reason`: `quit` passed on; any other shutdown reason sent as `clear` (ignored, as Claude's /clear) |
| `claude.asked_by_shell` (Task 4; only for kinds with `DIALOG = False`) | `hook_event_name` + `tool_input.command` of a prompt | PostToolUse `tool_input.command` | `tool_input` = the tool's input (`command` for bash) |
| `claude.detail` (claude.py:94) | `message` | a notification the agent sends itself: plain text on stdin, made `{"message": <text>}` by `claude.payload` (Task 4) | same |
| `claude.ask` / `claude.approval` (claude.py:106,117) | `tool_name == "AskUserQuestion"` | never sent: no dialog | never sent: no dialog |
| `events.hook` issue route (events.py:499) | `cwd` | native | `ctx.cwd` |
| `bridge.settle` (bridge.py:209) | `hook_event_name` | UserPromptSubmit stales open dialogs (none exist) | same |

## Deliberate departures and additions (decided while planning)

- **`write()` instead of returning file contents.** The adapter writes its own files, called where `prepare`
  writes the settings file today (intake.py:193, adhoc.py:364, pipeline.py:307). Codex, pi and omp write nothing in
  this pull request.
- **`agent_model` defaults to `""`** (config.py:21, plugin.yaml:20). Otherwise every Codex, pi and omp run would get
  `--model opus`. `claude.command` turns `""` into `opus`, so Claude runs are unchanged.
- **A shell-asked question's own tool result is not an answer.** The new kinds ask by running
  `hook notification < <file>` in their shell tool; that tool's PostToolUse arrives as a `prompt` right after and would
  archive the wait card it just opened (the same shape as docs/learnings.md:125). `claude.asked_by_shell` recognises
  that command's shape, and both hook handlers drop it only for a run whose kind has `DIALOG = False` (Task 4).
- **Codex registers no SessionEnd hook.** Its `reason` is always `other`, so `/new` or `/clear` in the Codex TUI would
  read as the session ending and block the card. An ad-hoc run whose pane lost its agent is ended by
  `adhoc.reconcile` (adhoc.py:177-179). Issue runs have no such backstop today: `runs.issue_runs` (runs.py:229) only
  calls `host_block`, which treats a gone pane as no news (runs.py:206). So Task 3 adds the same gone-agent check to
  `runs.issue_runs` for Codex records only (Claude, pi and omp send session-end from their own hooks).
- **`agent_model` belongs to the kind `agent_kind` names.** A run whose kind (from `--agent`) differs from the setting
  gets no model unless `--model` is given. One helper decides it: `config.model_for(kind, given=None)` (Task 3).
- **hc's `<hc from="…">…</hc>` wrapper is unwrapped in prompt evidence** (Task 4), as Claude's paste wrapper is
  (launcher.py:161). Seen in the Codex spike when the sender ran inside an hc terminal; the typed design verdict is
  confirmed by that evidence.
- **orca.quiet counts any kind's agent process** (orca.py:325): quiet takes a workspace, not a record, and a
  workspace runs one run's agent.
- **bridge.py stays unchanged**, including "Claude wants to use …" (bridge.py:81): Codex runs bypass approvals, so
  its PermissionRequest hook never fires in a plain run. The hook is still registered, as the design lists it.
- **Codex hooks carry only the verified keys** (`type`, `command`): no `timeout` key.
- **The extension lives at `muster/pi_events.ts`** and is found through the checkout, as `prompts/` is
  (config.py:228; docs/setup.md:284 "Prompts are found only through an editable install"); pyproject.toml packages no
  data files for prompts either, so none is added.
- **`prompts/dependency-setup.md` keeps "Ask the human with your ask tool"** (tests/test_prompts.py asserts it); the
  plain ask text says that phrase means its own way of asking.

## Task 1
**Adapters: one module per kind, the kind list, and the extension**

Exists because: nothing can start Codex, pi or omp, or name an unknown kind, without an adapter per kind.

Model: sonnet

Files: `muster/config.py`, `muster/core.py`, `muster/claude.py`, `muster/codex.py` (new), `muster/pi.py` (new),
`muster/omp.py` (new), `muster/pi_events.ts` (new), `plugin.yaml`, `tests/test_kinds.py` (new),
`tests/test_claude.py`, `tests/test_config.py`.

Interfaces produced (used by Tasks 2 to 6):
- `config.KINDS = ("claude", "codex", "pi", "omp")`
- `core.kind_of(rec: dict | None) -> str` — the record's `"kind"`, `"claude"` when absent.
- `core.adapter(kind: str | None = None)` — the module `muster/<kind>.py`; `None` reads the `agent_kind` setting
  (kept only until Task 3 removes it); an unknown kind raises `config.ConfigError`.
- On every adapter: `NAME`, `DIALOG`, `write`, `command`, `env` (signatures above).
- `codex.HOOKS`, `pi.EXTENSION`.

Steps:

1. Write `tests/test_kinds.py` (fails: no `config.KINDS`, no codex/pi/omp modules):

```python
import json
import shlex
import tomllib
from pathlib import Path

import pytest

from muster import claude, codex, config, core, omp, pi

HOOK = ["/opt/my dir/muster", "hook", "--card", "t_1"]


def test_every_kind_has_an_adapter_with_the_contract():
    for kind in config.KINDS:
        adapter = core.adapter(kind)
        assert isinstance(adapter.NAME, str) and isinstance(adapter.DIALOG, bool)
        assert adapter.command("", HOOK, Path("/r/settings.json"))[0] == kind
        assert all(isinstance(pair, str) and "=" in pair for pair in adapter.env(HOOK))
    assert [core.adapter(k).DIALOG for k in config.KINDS] == [True, False, False, False]


def test_an_unknown_kind_is_a_config_error():
    with pytest.raises(config.ConfigError, match="gemini"):
        core.adapter("gemini")


def test_a_record_without_a_kind_is_claudes():
    assert core.kind_of({}) == core.kind_of(None) == "claude"
    assert core.kind_of({"kind": "pi"}) == "pi"


def test_claude_keeps_opus_when_no_model_is_given_and_writes_its_settings(tmp_path):
    settings = tmp_path / "s.json"
    assert claude.command("", HOOK, settings) == [
        "claude", "--model", "opus", "--permission-mode", "auto", "--settings", str(settings)]
    assert claude.command("sonnet", HOOK, settings)[1:3] == ["--model", "sonnet"]
    claude.write(HOOK, settings)
    assert json.loads(settings.read_text()) == claude.hook_settings(HOOK)
    contract = {"tools": ["Bash"], "reads": ["/wt"], "writes": ["/wt"], "locked": [], "network": [], "hidden": []}
    claude.write(HOOK, settings, contract)
    assert json.loads(settings.read_text()) == claude.role_settings(HOOK, contract)
    assert claude.env(HOOK) == []


def test_codex_hooks_parse_as_toml_and_each_runs_muster_hook():
    argv = codex.command("gpt-6-sol", HOOK, Path("/r/s.json"))
    assert argv[:5] == ["codex", "-m", "gpt-6-sol", "-c", "check_for_update_on_startup=false"]
    assert argv[-2:] == ["--dangerously-bypass-hook-trust", "--dangerously-bypass-approvals-and-sandbox"]
    hooks = {}
    for flag, value in zip(argv, argv[1:]):
        if flag == "-c" and value.startswith("hooks."):
            name, toml = value[len("hooks."):].split("=", 1)
            [entry] = tomllib.loads(f"v = {toml}")["v"]
            [hooks[name]] = entry["hooks"]
    assert {name: h["type"] for name, h in hooks.items()} == dict.fromkeys(codex.HOOKS, "command")
    for name, event in codex.HOOKS.items():
        assert shlex.split(hooks[name]["command"].removesuffix(" || exit 0")) == [*HOOK, event]
    assert hooks["PermissionRequest"]["command"].endswith(" || exit 0")
    assert set(codex.HOOKS) == {"UserPromptSubmit", "PostToolUse", "Stop", "PermissionRequest"}  # no SessionEnd
    assert codex.command("", HOOK, Path("/r/s.json"))[1:3] == ["-c", "check_for_update_on_startup=false"]
    assert codex.env(HOOK) == []


@pytest.mark.parametrize("adapter", [pi, omp])
def test_pi_and_omp_load_the_one_extension_and_carry_the_hook_as_env(adapter, tmp_path):
    assert adapter.command("", HOOK, "/r/s.json") == [adapter.NAME, "-e", str(pi.EXTENSION)]
    assert adapter.command("anthropic/claude-haiku-4-5", HOOK, "/r/s.json")[1:3] == [
        "--model", "anthropic/claude-haiku-4-5"]
    pairs = dict(pair.split("=", 1) for pair in adapter.env(HOOK))
    assert shlex.split(pairs["MUSTER_HOOK"]) == HOOK and pairs["MUSTER_AGENT"] == adapter.NAME
    adapter.write(HOOK, tmp_path / "s.json")
    assert not (tmp_path / "s.json").exists()


def test_the_extension_maps_each_harness_event_to_a_muster_hook():
    text = pi.EXTENSION.read_text()
    for name in ("input", "before_agent_start", "tool_result", "agent_settled", "session_stop", "session_shutdown",
                 "prompt", "stop", "session-end", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"):
        assert f'"{name}"' in text, name
    for snippet in ("process.env.MUSTER_HOOK", "TIMEOUT_MS = 30_000", 'e.reason === "quit"', "process.kill(-child.pid"):
        assert snippet in text, snippet
```

   In `tests/test_config.py` replace `test_require_rejects_an_unknown_agent_kind` (lines 112-115) with:

```python
def test_require_rejects_an_unknown_agent_kind():
    config.settings.update(approver_login="me", repos=["o/a"], approver_id=7, agent_kind="gemini")
    with pytest.raises(config.ConfigError, match="agent_kind 'gemini'"):
        config.require()


@pytest.mark.parametrize("kind", config.KINDS)
def test_require_accepts_every_agent_kind(kind):
    config.settings.update(approver_login="me", repos=["o/a"], approver_id=7, agent_kind=kind, host="tmux")
    with pytest.raises(config.ConfigError, match="host 'tmux'"):  # the next check fails: the kind passed
        config.require()
```

   In `tests/test_claude.py` delete `test_get_adapter` (lines 71-74).

2. `muster/config.py`: line 19 becomes `"agent_kind": "claude",  # claude, codex, pi or omp (KINDS); a run keeps the
   kind it was planned with`. After `SLUG` (line 48) add
   `KINDS = ("claude", "codex", "pi", "omp")  # one adapter module each, muster/<kind>.py (core.adapter)`.
   In `require()` replace lines 120-122 (the `claude.get_adapter` import and call) with:

```python
    if settings["agent_kind"] not in KINDS:  # before any worktree or card exists
        raise ConfigError(f"muster: agent_kind {settings['agent_kind']!r} is not one of {', '.join(KINDS)}")
```

3. `muster/core.py`: add `import importlib`; line 15 becomes `from . import config` (claude is no longer imported
   here; `grep -rn "core\.claude" muster tests` is empty today). Replace lines 31-35 with:

```python
_adapter = None  # a test may pin one adapter module


def kind_of(rec):
    """The agent kind a launch record was planned with; a record from before agent kinds is Claude's."""
    return (rec or {}).get("kind") or "claude"


def adapter(kind=None):
    """An agent kind's adapter, the module muster/<kind>.py (config.KINDS). Each has NAME (the agent's name in
    messages), DIALOG (True when it asks through dialogs muster answers), write(hook_cmd, settings, contract=None)
    (its files), command(model, hook_cmd, settings, tools=None) (the whole command line) and env(hook_cmd) (extra
    NAME=value pairs for the pane). No base class, as hosts/ and channels/. kind=None: the agent_kind setting."""
    kind = kind or config.settings["agent_kind"]
    if kind not in config.KINDS:
        raise config.ConfigError(f"muster: agent kind {kind!r} is not one of {', '.join(config.KINDS)}")
    return _adapter or importlib.import_module(f"{__package__}.{kind}")
```

4. `muster/claude.py`: add `import json`; after `ASK_NOTIFICATIONS` (line 10) add
   `NAME = "Claude"` and `DIALOG = True  # AskUserQuestion and permission dialogs, answered by bridge.py`. Delete
   `get_adapter` (lines 122-125). Keep `KIND` and `is_ours` for now (Tasks 2 and 3 remove their callers). Add after
   `launch_args`:

```python
def write(hook_cmd: list[str], settings, contract: dict | None = None) -> None:
    """The pane's settings file: muster's hooks, plus a role's wall when contract is given."""
    chosen = role_settings(hook_cmd, contract) if contract is not None else hook_settings(hook_cmd)
    Path(settings).write_text(json.dumps(chosen, indent=2))


def command(model: str, hook_cmd: list[str], settings, tools: list[str] | None = None) -> list[str]:
    """The whole command line. No model: opus, as before agent kinds. The hooks are in the settings file."""
    return ["claude", *launch_args(model or "opus", settings, tools)]


def env(hook_cmd: list[str]) -> list[str]:
    return []  # the hooks travel in the settings file
```

5. New `muster/codex.py`:

```python
"""codex: OpenAI's Codex CLI as a muster agent (docs/decisions/2026-11-29-agent-kinds.md).

Its hooks carry Claude Code's payload field names (session_id, cwd, hook_event_name, prompt, tool_name, tool_input,
reason), so each runs `muster hook <event>` unchanged. They load per run from -c flags on top of the user's own
config, and run unattended only with --dangerously-bypass-hook-trust (measured 2026-11-29, codex 0.171). A plain run
is unconfined, as a Claude run in auto mode: Codex's own sandbox keeps a worktree's git directory read-only and the
network off, so a builder could not commit or push. The human's review of the pull request is the control. Codex has
no ask dialog muster can answer, so it asks by `hook notification < <file>` (prompts/ask-the-human-plain.md).
"""

import json
import shlex

NAME = "Codex"
DIALOG = False
# Codex hook -> muster hook event, as claude.hook_settings maps Claude Code's. No SessionEnd: its reason is always
# "other", so /new or /clear in the TUI would read as the end of the session; the host check ends a run whose pane
# lost its agent (adhoc.reconcile, runs.issue_runs).
HOOKS = {"UserPromptSubmit": "prompt", "PostToolUse": "prompt", "Stop": "stop", "PermissionRequest": "permission"}


def write(hook_cmd, settings, contract=None):
    """Nothing: a plain run's hooks travel on the command line."""


def command(model, hook_cmd, settings, tools=None):
    """codex [-m model] with no update dialog, muster's hooks, hook trust given, and no approvals or Codex sandbox.
    Each -c value is TOML; a JSON string is a valid TOML basic string. Only the hook keys measured live are used."""
    argv = ["codex", *(["-m", model] if model else []), "-c", "check_for_update_on_startup=false"]
    for name, event in HOOKS.items():
        # || exit 0, as for Claude Code (claude.hook_settings): a failed permission hook leaves the decision to the pane.
        line = shlex.join([*hook_cmd, event]) + (" || exit 0" if event == "permission" else "")
        argv += ["-c", f'hooks.{name}=[{{hooks=[{{type="command",command={json.dumps(line)}}}]}}]']
    return [*argv, "--dangerously-bypass-hook-trust", "--dangerously-bypass-approvals-and-sandbox"]


def env(hook_cmd):
    return []
```

6. New `muster/pi.py`:

```python
"""pi: the pi coding agent as a muster agent (docs/decisions/2026-11-29-agent-kinds.md).

pi has no hooks file and never asks for approval. One TypeScript extension beside this module (pi_events.ts), loaded
per run with -e, runs `$MUSTER_HOOK <event>` with a Claude Code-shaped payload for each prompt, tool result, settled
turn and shutdown (measured 2026-11-29, pi 1.5 and 1.7). The user's own settings, extensions and login load, as
Claude Code's do. Like prompts/, the file is found through the checkout (an editable install, docs/setup.md).
"""

import shlex
from pathlib import Path

NAME = "pi"
DIALOG = False
EXTENSION = Path(__file__).resolve().with_name("pi_events.ts")


def write(hook_cmd, settings, contract=None):
    """Nothing: the extension is this package's own file, and the hook command is an env pair."""


def command(model, hook_cmd, settings, tools=None):
    return ["pi", *(["--model", model] if model else []), "-e", str(EXTENSION)]


def env(hook_cmd):
    """What the extension reads: the hook command, shell-quoted, and which harness's events to listen to."""
    return [f"MUSTER_HOOK={shlex.join(hook_cmd)}", "MUSTER_AGENT=pi"]
```

7. New `muster/omp.py`:

```python
"""omp (oh-my-pi): pi's extension API, so pi's extension and adapter under omp's own program name. omp's default
approval mode is already yolo, so it never asks (measured 2026-11-29, omp 19.3)."""

import shlex

from .pi import DIALOG, EXTENSION, write  # noqa: F401 - part of the adapter contract (core.adapter)

NAME = "omp"


def command(model, hook_cmd, settings, tools=None):
    return ["omp", *(["--model", model] if model else []), "-e", str(EXTENSION)]


def env(hook_cmd):
    return [f"MUSTER_HOOK={shlex.join(hook_cmd)}", "MUSTER_AGENT=omp"]
```

8. New `muster/pi_events.ts` (complete source):

```ts
// muster's hooks for pi and omp, loaded per run with `-e` (muster/pi.py). Each event runs `$MUSTER_HOOK <event>`
// with one JSON object on stdin in Claude Code's hook shape, so muster reads it as it reads Claude's hooks.
// Nothing here throws into the agent, not even at load, and a hook still running after 30 s is killed with its
// whole process group, as Claude Code kills a hook at its 30 s timeout (muster/claude.py hook_settings).
import { spawn } from "node:child_process";

const HOOK = process.env.MUSTER_HOOK;
const OMP = process.env.MUSTER_AGENT === "omp";
const TIMEOUT_MS = 30_000;

function hook(event: string, payload: Record<string, unknown>, ctx: any): Promise<void> {
  return new Promise((resolve) => {
    if (!HOOK) return resolve();
    try {
      let session: unknown = null;
      try {
        session = ctx?.sessionManager?.getSessionId?.() ?? null;
      } catch {}
      const cwd = ctx?.cwd ?? process.cwd();
      // detached: the hook leads its own process group, so a timeout kills the shell and muster under it.
      const child = spawn(`${HOOK} ${event}`, { shell: true, detached: true, cwd, stdio: ["pipe", "ignore", "ignore"] });
      const timer = setTimeout(() => {
        try {
          if (child.pid) process.kill(-child.pid, "SIGKILL");
        } catch {}
        resolve();
      }, TIMEOUT_MS);
      const done = () => {
        clearTimeout(timer);
        resolve();
      };
      child.on("error", done);
      child.on("close", done);
      child.stdin?.on("error", () => {});
      child.stdin?.end(JSON.stringify({ ...payload, session_id: session, cwd }));
    } catch {
      resolve();
    }
  });
}

export default function (pi: any) {
  try {
    // Each registration on its own: an event name this pi or omp does not know costs only that event.
    const on = (name: string, run: (e: any, ctx: any) => Promise<void>) => {
      try {
        pi.on(name, async (e: any, ctx: any) => {
          try {
            await run(e ?? {}, ctx);
          } catch {}
        });
      } catch {}
    };
    // omp does not fire "input" in print mode; its "before_agent_start" carries the prompt in both modes.
    if (OMP) on("before_agent_start", (e, ctx) => hook("prompt", { hook_event_name: "UserPromptSubmit", prompt: e.prompt }, ctx));
    else on("input", (e, ctx) => hook("prompt", { hook_event_name: "UserPromptSubmit", prompt: e.text }, ctx));
    on("tool_result", (e, ctx) =>
      hook("prompt", { hook_event_name: "PostToolUse", tool_name: e.toolName, tool_input: e.input }, ctx));
    // pi's idle signal is "agent_settled" ("agent_end" can be followed by a retry); omp's turn end is "session_stop".
    on(OMP ? "session_stop" : "agent_settled", (e, ctx) =>
      hook("stop", { hook_event_name: "Stop", last_assistant_message: e.last_assistant_message }, ctx));
    // Only a quit ends the session. Any other reason (a switch to a new or resumed session) is sent as "clear", which
    // muster ignores as it ignores Claude's /clear: the agent goes on in the same pane.
    on("session_shutdown", (e, ctx) =>
      hook("session-end", { hook_event_name: "SessionEnd", reason: e.reason === "quit" ? "quit" : "clear" }, ctx));
  } catch {}
}
```

9. `plugin.yaml` line 18 becomes:
   `agent_kind: {type: str, default: claude, choices: [claude, codex, pi, omp], description: "Coding agent CLI for new runs: claude, codex, pi or omp. Each run keeps the kind it started with"}`

Verify: `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_kinds.py tests/test_claude.py tests/test_config.py`

## Task 2
**A launch starts the record's kind on every host, with the whole command line**

Exists because: the launcher passes Claude's flags after a fixed `claude` (launcher.py:346-348), and herdr-core and
Orca only recognise an agent whose program is the first word (herdr_core.py:201, :228; orca.py:329), so no other kind
can start or be adopted.

Model: sonnet

Files: `muster/launcher.py`, `muster/hosts/__init__.py`, `muster/hosts/herdr.py`, `muster/hosts/herdr_core.py`,
`muster/hosts/orca.py`, `muster/hold.py`, `muster/claude.py`, `muster/intake.py`, `muster/adhoc.py`,
`muster/pipeline.py`, `muster/config.py`, `plugin.yaml`, `tests/fake_herdr.py`, `tests/fake_orca.py`,
`tests/fake_herdr_core.py`, `tests/test_launch.py`, `tests/test_launch_herdr_core.py`, `tests/test_launch_orca.py`,
`tests/test_herdr_core.py`, `tests/test_orca.py`, `tests/test_role_runs.py`, `tests/test_herdr_core_live.py`,
`tests/test_orca_live.py`, `tests/test_claude.py`.

Interfaces consumed: `core.kind_of`, `core.adapter(kind)`, adapter `NAME`/`command`/`env`, `config.KINDS` (Task 1).

Interfaces produced:
- `launcher.plan(owner, repo, clone, branch, base, label, name, model, settings, tab, env=(), kind=None)` — the record
  gains `"kind": kind or config.settings["agent_kind"]`.
- `launcher.ensure(rec, save, directory, prepare, known=None, *, hook)` — `hook` is the pane's hook argv.
- `launcher.is_ours(agent: dict, rec: dict) -> bool` (replaces `claude.is_ours`).
- `hosts.runs(argv: list[str], kind: str) -> bool`.
- Host contract: `start_agent(name, kind, pane, argv, env, clean=False)` — `argv` is the agent's whole command line.
- `tests/fake_herdr.AGENTS` and `World.kind` (inherited by `OrcaWorld` and `HcWorld`).

Steps:

1. Parameterise the fakes by kind (no copies). In `tests/fake_herdr.py` after the imports add:

```python
# Each agent kind as the hosts show it: hc's status.app, the foreground argv of a running agent, and one word its start
# line always carries (the adapter's command, muster/<kind>.py). npm installs pi as a node script.
AGENTS = {
    "claude": ("claude-code", ["claude", "--model", "opus"], "--settings"),
    "codex": ("codex", ["codex", "-c", "check_for_update_on_startup=false"], "--dangerously-bypass-hook-trust"),
    "pi": ("pi", ["node", "/opt/homebrew/bin/pi", "-e", "/m/pi_events.ts"], "-e"),
    "omp": ("omp", ["omp", "-e", "/m/pi_events.ts"], "-e"),
}
```

   `World.__init__`: add `self.kind = "claude"  # the kind every agent in this world runs (AGENTS)`.
   Line 59 and line 188: `"agent": self.kind`. Line 110: `{"agent": self.kind}`. Line 182 becomes:

```python
        assert argv[argv.index("--kind") + 1] == self.kind and AGENTS[self.kind][2] in tail
        if self.kind == "claude":
            assert tail.count("--permission-mode") == 1
```

   `tests/fake_orca.py` `claude()` (lines 70-77): `"agentType": self.kind` and the process
   `" ".join(AGENTS[self.kind][1])` (import `AGENTS` from `tests.fake_herdr`); docstring: the run's agent, of
   `self.kind`. `tests/fake_herdr_core.py` `hc_claude()` (lines 46-55): `app, argv, _ = AGENTS[self.kind]`, the
   process `" ".join(argv)`, `status={"app": app, "state": state}`, `foreground={"argv": list(argv), "cwd": t["cwd"],
   "name": "2.1.328" if self.kind == "claude" else argv[0], "pid": self.pid}`; line 174:
   `t["status"] = {"app": AGENTS[self.kind][0], "state": "working"}`. Method names stay (fewer call-site edits).

2. Failing tests. `tests/test_launch.py`: add `HOOK = ["muster", "hook", "--card", "t_card"]` at module level; the
   `ensure` helper (line 53) calls `launcher.ensure(rec, save, w.dir, lambda r, g: brief, known, hook=HOOK)`; the
   direct call at line 419 gets `hook=HOOK`. Add:

```python
@pytest.mark.parametrize("kind", config.KINDS)
def test_each_kind_starts_its_own_command_line_with_its_env_on_the_tab(world, kind):
    world.kind = kind
    rec = new_rec(world, kind=kind)
    assert ensure(world, rec) == "working"
    adapter = core.adapter(kind)
    [start] = herdr_calls(world, "agent", "start")
    assert start[start.index("--kind") + 1] == kind
    assert start[start.index("--") + 1:] == adapter.command("opus", HOOK, rec["settings"])[1:]
    [tab] = herdr_calls(world, "tab", "create")
    assert [tab[i + 1] for i, a in enumerate(tab) if a == "--env"] == ["GH_TOKEN=", *adapter.env(HOOK)]
    assert last(world)["kind"] == kind


def test_a_record_names_the_configured_kind_and_one_from_before_kinds_starts_claude(world, monkeypatch):
    monkeypatch.setitem(config.settings, "agent_kind", "pi")
    assert new_rec(world)["kind"] == "pi"
    monkeypatch.setitem(config.settings, "agent_kind", "claude")
    rec = new_rec(world)
    del rec["kind"]
    assert ensure(world, rec) == "working"
    [start] = herdr_calls(world, "agent", "start")
    assert start[start.index("--kind") + 1] == "claude"


def test_a_live_agent_of_another_kind_is_not_adopted(world):
    path, _ = world.worktree(world.clone, "fix/x", owner="t_card")
    workspace = world.worktrees[path]["workspace"]
    world.live_agent(f"{workspace}:p1", workspace, "run-x", path)  # a claude: world.kind
    with pytest.raises(launcher.LaunchFailure, match="runs claude named run-x, not codex named run-x"):
        ensure(world, new_rec(world, kind="codex"))
    assert herdr_calls(world, "agent", "start") == [] and world.submitted == []


def test_is_ours_matches_the_records_kind_name_and_checkout():
    rec = {"kind": "codex", "name": "n", "path": "/w/repo"}
    ok = {"agent": "codex", "name": "n", "foreground_cwd": "/w/repo/sub"}
    assert launcher.is_ours(ok, rec)
    assert launcher.is_ours({"agent": "codex", "name": "n", "cwd": "/w/repo"}, rec)
    assert not launcher.is_ours({**ok, "agent": "claude"}, rec)
    assert launcher.is_ours({**ok, "agent": "claude"}, {"name": "n", "path": "/w/repo"})  # no kind: claude's
    assert not launcher.is_ours({**ok, "name": "other"}, rec)
    assert not launcher.is_ours({**ok, "foreground_cwd": "/w/repo2"}, rec)
    assert not launcher.is_ours({"agent": "codex", "name": "n"}, rec)
```

   (`test_a_live_agent_of_another_kind_is_not_adopted` is `test_a_live_agent_of_this_launch_is_adopted_not_restarted`,
   tests/test_launch.py:326, with the record's kind changed.)
   Delete `test_is_ours` from `tests/test_claude.py` (lines 47-55).

   `tests/test_launch_herdr_core.py` (import `shlex`, and `HOOK` from `tests.test_launch`):

```python
@pytest.mark.parametrize("kind", config.KINDS)
def test_each_kind_is_typed_with_its_env_and_found_anywhere_in_the_foreground(w, kind):
    w.kind = kind
    rec = new_rec(w, kind=kind)
    assert ensure(w, rec) == "working"
    adapter = core.adapter(kind)
    assert shlex.split(w.typed[0]) == ["env", "GH_TOKEN=", *adapter.env(HOOK), *adapter.command("opus", HOOK, rec["settings"])]
    assert w.submitted == [rec["text"]]
```

   `tests/test_launch_orca.py` (same imports):

```python
@pytest.mark.parametrize("kind", config.KINDS)
def test_each_kind_is_typed_after_its_exported_env(w, kind):
    w.kind = kind
    rec = new_rec(w, kind=kind)
    assert ensure(w, rec) == "working"
    adapter = core.adapter(kind)
    exported, line = w.typed[0].split("; ", 1)
    assert shlex.split(exported) == ["export", "GH_TOKEN=", *adapter.env(HOOK)]
    assert shlex.split(line) == adapter.command("opus", HOOK, rec["settings"])
```

   Parameterise existing host tests by kind instead of copying them: in `tests/test_herdr_core.py` add
   `@pytest.mark.parametrize("kind", config.KINDS)` to `test_agent_maps_hc_status_to_herdrs_shape` (line 141) and
   `test_quiet_passes_an_idle_agent_and_the_spaces_shell` (line 278), set `w.kind = kind` first, and expect
   `"agent": kind`. In `tests/test_orca.py` do the same for `test_an_idle_checkout_is_quiet_with_a_stable_fingerprint`
   (line 243) with `world.kind = kind` before `quiet_world(world)`. Add to `tests/test_herdr_core.py`:

```python
def test_the_kind_is_found_anywhere_in_the_foreground_argv():
    t = {"address": "t1", "name": "run-x", "status": {"app": "pi", "state": "idle"}, "labels": {}}
    for argv in (["node", "/opt/homebrew/bin/pi", "-e", "/m/x.ts"], ["node", "/opt/homebrew/bin/srt", "--settings",
                                                                     "/s.json", "--", "pi", "--model", "m"]):
        assert herdr_core.shape({**t, "foreground": {"argv": argv}})["agent"] == "pi"
    assert herdr_core.shape({**t, "foreground": {"argv": ["/bin/zsh", "-l"]}}) is None  # a status left after pi exited


@pytest.mark.parametrize("argv, kind, agent", [
    (["claude", "--model", "opus"], "claude", True),
    (["/opt/homebrew/bin/codex", "-c", "x=1"], "codex", True),
    (["node", "/opt/homebrew/bin/pi", "-e", "/m/pi_events.ts"], "pi", True),
    (["bun", "/x/omp.js"], "omp", True),
    (["node", "/opt/homebrew/bin/srt", "--settings", "x.json", "--", "pi", "--model", "m"], "pi", True),
    (["vim", "pi"], "pi", False),
    (["git", "log", "codex"], "codex", False),
    (["ssh", "pi"], "pi", False),
    (["less", "codex"], "codex", False),
    (["node", "/x/server.js", "pi"], "pi", False),
    ([], "pi", False),
])
def test_runs_names_the_agent_only_as_program_script_or_wrapped_command(argv, kind, agent):
    assert hosts.runs(argv, kind) is agent
```

   (`tests/test_herdr_core.py` imports `hosts` from `muster` if it does not already.)

3. Hosts. `muster/hosts/__init__.py` (it already imports `re`): the docstring entry at line 24 becomes: start_agent(name, kind, pane, argv, env,
   clean=False): start the agent's whole command line (the adapter's command, muster/<kind>.py) in the pane,
   returning once it is ready … (rest unchanged). After `program()` add:

```python
INTERPRETERS = re.compile(r"node|bun|python[0-9.]*")  # programs that run an agent's script: `node …/bin/pi`


def runs(argv, kind):
    """True when a command is kind's agent: its program is kind (`claude …`, `/opt/homebrew/bin/codex …`); or its
    program is an interpreter whose script is kind or a script named for it (`node /opt/homebrew/bin/pi`,
    `bun …/omp.js`); or the word right after a literal `--` is kind (a wrapper: `node …/srt --settings x.json -- pi …`).
    Any other word is an argument (`vim pi`, `ssh pi`, `git log codex`), never the agent."""
    if not argv:
        return False
    if program(argv[0]) == kind:
        return True
    if INTERPRETERS.fullmatch(program(argv[0])) and len(argv) > 1 and program(argv[1]).split(".", 1)[0] == kind:
        return True
    return any(word == "--" and i + 1 < len(argv) and program(argv[i + 1]) == kind for i, word in enumerate(argv))
```

   `muster/hosts/herdr.py` `start_agent(name, kind, pane_id, argv, env, clean=False)`: line 110 passes
   `"--", *argv[1:]`; docstring adds "herdr types kind itself (--kind is its canonical executable), so argv's program
   word is dropped".

   `muster/hosts/herdr_core.py`: import `runs`. Line 36 comment: `# hc status.app -> muster's agent kind; codex, pi
   and omp report their own names`. `shape()` line 201:
   `if t is None or app(t) is None or not runs(fg.get("argv") or [], app(t)):`.
   `start_agent(name, kind_, pane_id, argv, env, clean=False)`: line 228 `if running and not runs(running, kind_):`;
   line 231 `line = " ".join(shlex.quote(a) for a in argv)`. `quiet()` line 287:
   `if fg and program((fg.get("argv") or [""])[0]) not in QUIET and not (app(t) and runs(fg.get("argv") or [], app(t))):`.
   Docstrings: "Claude" → "the agent" where any kind is meant.

   `muster/hosts/orca.py`: `from .. import config, core`; import `runs`. `start_agent(name, kind, pane_id, argv, env,
   clean=False)` line 236: `line = " ".join(shlex.quote(a) for a in argv)`. `quiet()` lines 325-336:

```python
    agents_running = 0
    for shell in roots:
        tree = under(shell, table)
        for _, depth, command in tree:
            # No record here: a workspace runs one run's agent, of whichever kind (hosts.runs: pi runs under node).
            if depth == 1 and any(runs(command.split(), kind) for kind in config.KINDS):
                agents_running += 1  # judged by Orca's state above
            elif not (depth == 1 and program(command) in QUIET) and not helper(command):
                raise NotReady(f"{path}: {command[:80]} is running")
        seen.append([shell, [p for p, _, _ in tree]])
    if agents_running > len(showing):
        raise NotReady(f"{path}: {agents_running} agent processes but Orca shows no state for "
                       f"{agents_running - len(showing)} of them")
```

   Direct host calls in tests now pass the whole command line. Find every one with
   `rg -n "start_agent\(" tests` (the fakes' own `def start_agent(self, argv)` is not a host call) and prepend
   `"claude"` to its argv argument (`[]` → `["claude"]`, `["--model", "opus"]` → `["claude", "--model", "opus"]`). Where such a test asserts the typed
   line (tests/test_orca.py:118), it is unchanged: the line already began with `claude`.

4. Launcher (muster/launcher.py). Module docstring line 3 and `take_agent`'s docstring: "a Claude" → "the agent".
   Record field list (lines 65-76): add `#   kind   the agent kind (config.KINDS), fixed at plan; none is claude's (core.kind_of)`.
   `plan()` (line 122) gains `kind=None` and the record `"kind": kind or config.settings["agent_kind"]`.
   Replace `check_agent` (lines 324-331) with:

```python
def is_ours(agent, rec):
    """The host's agent dict (herdr's shape) is this record's: its kind, its name, in its checkout."""
    if agent.get("agent") != core.kind_of(rec) or agent.get("name") != rec["name"]:
        return False
    where = agent.get("foreground_cwd") or agent.get("cwd") or ""
    return where == rec["path"] or where.startswith(rec["path"] + "/")


def check_agent(rec, agent):
    if is_ours(agent, rec):
        return
    kind = core.kind_of(rec)
    if agent.get("agent") != kind or agent.get("name") != rec["name"]:
        raise LaunchFailure("refused", f"pane {rec['pane']} runs {agent.get('agent')} named {agent.get('name')}, "
                                       f"not {kind} named {rec['name']}")
    cwd = agent.get("foreground_cwd") or agent.get("cwd") or ""
    raise LaunchFailure("refused", f"agent {rec['name']} runs in {cwd}, not in {rec['path']}")
```

   `take_pane(rec, save, env)`: line 320 passes `env` instead of `rec["env"]`.
   `take_agent(rec, save, hook, env)`: at the top `kind = core.kind_of(rec)` and `adapter = core.adapter(kind)`;
   lines 346-348 become
   `host.start_agent(rec["name"], kind, rec["pane"], adapter.command(rec["model"], hook, rec["settings"], rec.get("tools")), env, clean=rec.get("tools") is not None)`;
   the messages at 354, 367 and 369 say `{adapter.NAME}` where they say "Claude".
   `send_prompt`: `name = core.adapter(core.kind_of(rec)).NAME` at the top; messages at 400, 416 and 424 say `{name}`
   where they say "Claude" (tests/test_launch.py:156 and tests/test_core.py:428 still read "Claude": a claude record).
   `ensure` (line 436) becomes `def ensure(rec, save, directory, prepare, known=None, *, hook):`, its docstring adds
   "hook: the argv every muster hook of this pane runs; the adapter puts it on the agent's command line or in its env
   pairs", and before `take_worktree`:

```python
    env = [*rec["env"], *core.adapter(core.kind_of(rec)).env(hook)]  # the pane's pairs, then the kind's own
```

   then `take_pane(rec, save, env)` and both `take_agent(rec, save, hook, env)` calls (lines 461, 466).

5. Callers. `muster/intake.py` line 198: `launcher.ensure(record["launch"], save, directory, prepare,
   intake_known(repo, number), hook=core.hook_cmd())`. `muster/adhoc.py` `relaunch`: move
   `hook = [*core.hook_cmd(), "--card", card]` from `prepare` (line 355) to the top of `relaunch`, and line 374 passes
   `hook=hook`. `muster/pipeline.py` `ensure_sessions`: add `hook = [*core.hook_cmd(), "--card", card]` at the top,
   use it at line 307 in place of the inline list, and line 315 passes `hook=hook`.
   `muster/hold.py` line 98: `return agent if agent and launcher.is_ours(agent, launch) else None` (hold already imports
   launcher). Delete `claude.is_ours` (claude.py:81-86).

6. `muster/config.py` line 21: `"agent_model": "",  # passed to the agent CLI; "" → its own default (Claude Code: opus)`.
   `plugin.yaml` line 20: `agent_model: {type: str, default: "", description: "Model for the agent_kind CLI; empty = its own default (Claude Code: opus). A run on another kind (--agent) gets --model or that kind's own default"}`.
   (tests/test_core.py:290-292 still sees `--model opus`: `claude.command` turns `""` into opus.)

Verify: `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`

## Task 3
**Every later step reads the kind from the record; `--agent`; roles refused for other kinds**

Exists because: reconcile, the pipeline's turn check and the settings writers still ask the agent_kind setting
(adhoc.py:180, pipeline.py:497, intake.py:129, adhoc.py:359-362, pipeline.py:307), so a setting change would read a
live run as another kind; there is no way to pick a kind for one run, nor a refusal for a role on another kind; a run
on another kind would get agent_model, a model of the configured kind; and an issue run on Codex (no SessionEnd hook)
would never be ended when its agent leaves.

Model: sonnet

Files: `muster/adhoc.py`, `muster/intake.py`, `muster/pipeline.py`, `muster/runs.py`, `muster/cli.py`, `muster/core.py`,
`muster/config.py`, `muster/claude.py`, `muster/events.py` (docstring only), `tests/test_runs.py`, `tests/test_cli.py`,
`tests/test_config.py`.

Interfaces consumed: `launcher.plan(..., kind=)`, `launcher.ensure(..., hook=)` (Task 2); `core.kind_of`,
`core.adapter`, adapter `write` (Task 1).

Interfaces produced: `adhoc.launch_run(clone, branch, title, brief, base=None, model=None, role=None, verify=None,
plan=None, design=None, agent=None)`; `muster launch --agent {claude,codex,pi,omp}`; `core.adapter(kind)` with
`kind` required; `config.model_for(kind: str, given: str | None = None) -> str`, the one place a run's model is decided.

Steps:

1. Failing tests in `tests/test_runs.py` (next to `test_launch_opens_a_trusted_worktree_and_starts_claude_in_auto_mode`,
   line 517, using its `board` and `clone` fixtures and the `launch` helper, line 457):

```python
def test_launch_saves_the_settings_kind_and_agent_overrides_it_for_one_run(board, clone, monkeypatch):
    monkeypatch.setitem(config.settings, "agent_kind", "codex")
    board["world"].kind = "codex"
    assert launch(clone)["launch"]["kind"] == "codex"
    board["world"].kind = "pi"
    run = adhoc.launch_run(clone["path"], "fix/y", "Fix another", clone["brief"], agent="pi")
    assert run["launch"]["kind"] == "pi" and config.settings["agent_kind"] == "codex"
    starts = [c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]
    assert [c[c.index("--kind") + 1] for c in starts] == ["codex", "pi"]


def test_agent_model_is_the_configured_kinds_and_another_kind_gets_only_model(board, clone, monkeypatch):
    monkeypatch.setitem(config.settings, "agent_model", "sonnet")  # agent_kind stays "claude"
    board["world"].kind = "codex"
    run = adhoc.launch_run(clone["path"], "fix/x", "Fix", clone["brief"], agent="codex")
    other = adhoc.launch_run(clone["path"], "fix/y", "Fix another", clone["brief"], model="gpt-x", agent="codex")
    assert run["launch"]["model"] == "" and other["launch"]["model"] == "gpt-x"
    first, second = [c[c.index("--") + 1:] for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]
    assert "-m" not in first
    assert second[second.index("-m") + 1] == "gpt-x"


def test_a_role_on_another_kind_is_refused_before_any_card(board, clone):
    with pytest.raises(core.LaunchError, match="claude only"):
        adhoc.launch_run(clone["path"], "fix/x", "Fix", clone["brief"], role="coder", verify="true", agent="codex")
    assert calls(board, "create") == []


def test_a_role_on_claude_is_not_refused_when_the_setting_names_another_kind(board, clone, monkeypatch):
    monkeypatch.setitem(config.settings, "agent_kind", "codex")
    monkeypatch.setitem(config.settings, "srt_bin", "no-such-srt")
    with pytest.raises(core.LaunchError, match="sandbox runtime"):  # past the kind check, at the next one
        adhoc.launch_run(clone["path"], "fix/x", "Fix", clone["brief"], role="coder", verify="true", agent="claude")
```

   Beside `test_a_pane_that_no_longer_runs_claude_ends_the_session` (line 622; same `board` and `run1` fixtures and
   the same `core.run` override). `run1` saves `RUN` (line 23), which has no `launch`; the test saves it again with
   one, so reconcile reads the kind from the record. A `working` agent is not ready, so a matching kind leaves the
   card alone; a mismatching one is a session-end, and with no pull request (`board["prs"] == []`) the ledger blocks:

```python
@pytest.mark.parametrize("shown, after", [("codex", "ready"), ("claude", "blocked")])
def test_reconcile_reads_the_kind_from_the_run_record(board, run1, monkeypatch, shown, after):
    core.save_json(run1 / "run.json", {**RUN, "launch": {"kind": "codex"}})
    real = core.run

    def run(argv):
        if argv[:3] == ["herdr", "agent", "get"]:
            return json.dumps({"result": {"agent": {"agent": shown, "agent_status": "working", "state_change_seq": 1}}})
        return real(argv)
    monkeypatch.setattr(core, "run", run)
    runs.flush()
    assert board["cards"] == {CARD: after}
```

   Beside `test_a_gone_pane_or_an_unknown_status_is_no_news_the_block_card_stays` (tests/test_runs.py:1160), on its
   `issue_run` fixture (line 1100; `board["hc"] = None` makes `hc get` answer not_found, so the pane has no agent):

```python
@pytest.mark.parametrize("kind, after", [("codex", "blocked"), ("claude", "ready")])
def test_an_issue_run_on_codex_whose_agent_left_is_ended_by_the_host_check(board, issue_run, kind, after):
    record = json.loads(issue_run["record"].read_text())
    core.save_json(issue_run["record"], {**record, "launch": {**record["launch"], "kind": kind}})
    board["hc"] = None
    runs.flush()
    assert board["cards"] == {"t_220": after}  # claude: its own SessionEnd hook reports an end, as before
    if kind == "codex":
        assert block_text(board, "t_220") == "The agent's session ended before it opened a pull request."
```

   `tests/test_cli.py`, with the module's `parse` helper (line 21):

```python
def test_launch_takes_an_agent_kind_for_one_run():
    base = ["launch", "--cwd", ".", "--branch", "feat/x", "--title", "t", "--brief", "b"]
    assert parse(base).agent is None
    assert parse([*base, "--agent", "omp"]).agent == "omp"
    with pytest.raises(SystemExit):
        parse([*base, "--agent", "gemini"])
```

   `tests/test_config.py`:

```python
def test_agent_model_belongs_to_the_configured_kind(monkeypatch):
    monkeypatch.setitem(config.settings, "agent_kind", "claude")
    monkeypatch.setitem(config.settings, "agent_model", "sonnet")
    assert config.model_for("claude") == "sonnet"
    assert config.model_for("codex") == ""
    assert config.model_for("codex", "gpt-x") == "gpt-x"
    assert config.model_for("claude", "opus") == "opus"
```

2. `muster/adhoc.py`:
   - Docstring line 5: add `[--agent claude|codex|pi|omp]`.
   - `launch_run` gains `agent=None`. After the `elif design:` branch (line 411), before `if role:` (line 412):

```python
    kind = agent or config.settings["agent_kind"]
    if role and kind != "claude":  # role walls are Claude Code's until the Codex, pi and omp walls land
        raise core.LaunchError(f"--role, --plan and --design run on claude only for now; this run's agent is {kind} "
                               f"(the agent_kind setting, or --agent claude for this run)")
```

     and line 450-451's `launcher.plan(...)` takes `config.model_for(kind, model)` as its model (in place of
     `model or config.settings["agent_model"]`) and passes `kind=kind`.
   - `launch()` (line 535) passes `agent=getattr(args, "agent", None)` to `launch_run`.
   - `relaunch.prepare` (lines 353-365):

```python
    def prepare(rec, git_dir):
        run.update(workspace=rec["workspace"], worktree=rec["path"], pane=rec["pane"])
        contract = role_prepare(run, rec["path"], git_dir) if run.get("role") else None
        prompt = prepare_text.rstrip() + "\n" + (role_footer(run, contract) if contract else footer(run))
        (directory / "brief.md").write_text(prompt)  # the audit copy of what the agent was told
        core.adapter(core.kind_of(rec)).write(hook, rec["settings"], contract)
        return prompt
```

   - `reconcile` lines 180-182:

```python
    kind = core.kind_of(run.get("launch"))
    if agent.get("agent") != kind:
        runs.enqueue(card, "session-end", f"the pane runs {agent.get('agent')}, not {kind}")
        return
```

   - `recover`'s plan for a run from before launch records (lines 587-589) passes `kind="claude"` (such a run was
     Claude's, whatever the setting says now), as line 590 pins its host, and `config.model_for("claude")` in place of
     `config.settings["agent_model"]`.
   - `muster/config.py`, after `muster_name()`:

```python
def model_for(kind, given=None):
    """The model a run of kind gets: the one given (--model); else agent_model, which names a model of the agent_kind
    setting's kind, when kind is that kind; else "" (the harness's own default)."""
    if given:
        return given
    return settings["agent_model"] if kind == settings["agent_kind"] else ""
```
3. `muster/intake.py`: delete `agent_settings` (lines 127-129); `prepare` line 193 becomes
   `core.adapter(core.kind_of(rec)).write(core.hook_cmd(), rec["settings"])`; `launch()` line 231 passes
   `config.model_for(config.settings["agent_kind"])` in place of `config.settings["agent_model"]` (the same value: one
   place decides). `muster/events.py` docstring line 3:
   "(intake.agent_settings)" → "(the run's adapter writes it: muster/claude.py write)".
4. `muster/pipeline.py`: `start_session` (line 277-278) passes `kind=core.kind_of(run["launch"])` to
   `launcher.plan` (a session runs the run's kind); `prepare` lines 307-309 become

```python
        adapter = core.adapter(core.kind_of(rec))
        for file in (rec["settings"], directory / "settings.json"):  # events.muster_pages reads settings.json
            adapter.write(hook, file, contract)
```

   and `turn_ended` line 497: `if agent is None or agent.get("agent") != core.kind_of(rec):`.
   `muster/runs.py` `issue_runs` (lines 248-249): read the agent first, and end a Codex run whose pane lost its agent,
   as `adhoc.reconcile` (adhoc.py:177-179) does for every ad-hoc run:

```python
                agent = hosts.of(launch).agent(launch["pane"])
                # Codex registers no SessionEnd hook (muster/codex.py): the host's word is its only end signal.
                if agent is None and core.kind_of(launch) == "codex":
                    enqueue(card, "session-end", "the pane's agent is gone", git_dir=str(git_dir), link=link)
                    continue
                host_block(card, git_dir, agent, rec.get("host_blocked"), flag, git_dir=str(git_dir), link=link)
```
5. `muster/cli.py` after `--model` (line 39):
   `p.add_argument("--agent", default=None, choices=config.KINDS, help="the agent kind for this run (default: the agent_kind setting)")`.
6. `muster/core.py`: `adapter(kind)` loses its default — delete `kind = kind or config.settings["agent_kind"]` and
   the docstring's "kind=None" sentence. `muster/claude.py`: delete `KIND` (line 7).
   `rtk proxy grep -rn "adapter()\|claude\.KIND\|claude\.is_ours\|get_adapter" muster tests` must print nothing.

Verify: `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`

## Task 4
**Asking the human without an ask dialog, and design verdicts typed into the pane**

Exists because: Codex, pi and omp have no AskUserQuestion, so the brief's "ask with your ask tool" (prompts/ask-the-human.md)
reaches no one, and a design approval is delivered only into that dialog (decisions.py:602 `_answer_approval`), so it
would never arrive.

Model: sonnet

Files: `prompts/ask-the-human-plain.md` (new), `prompts/README.md`, `muster/core.py`, `muster/intake.py`,
`muster/adhoc.py`, `muster/events.py`, `muster/claude.py`, `muster/launcher.py`, `muster/decisions.py`, `tests/test_prompts.py`,
`tests/test_claude.py`, `tests/test_runs.py`, `tests/test_launch.py`, `tests/test_decisions.py`.

Interfaces consumed: adapter `DIALOG` (Task 1); `core.kind_of`; records carrying `kind` (Tasks 2-3).

Interfaces produced:
- `core.ask_text(kind: str, hook: str) -> str`
- `intake.brief(repo, number, bug, base="main", auto=None, kind="claude")`
- `intake.links` and `decisions.run_of` carry `"agent_kind"`.
- `claude.payload(event: str, raw: str) -> dict` (a hook's stdin; plain text is a notification's message) and
  `claude.asked_by_shell(event: str, payload: dict) -> bool` (the tool result of the agent's own ask command).
- `decisions.type_prompt(rid: str, run: dict, text: str) -> str | None` (None once the prompt hook saw it, else why).
- `decisions._type_design(req)`, `decisions._design_done(req)`, `decisions._stale(req) -> bool`; a design request's
  `intent["typed"]` and a retried one's `retry_of`.

How the wait card closes (traced): `hook notification < <file>` opens it (events.open_wait via events.move / adhoc.deliver);
today a `prompt` event closes it (events.move `prompt` → close_wait, events.py:403-404; adhoc.deliver, adhoc.py:120-123).
The typed answer or verdict reaches the pane as a prompt, so Codex's UserPromptSubmit hook, pi's `input` and omp's
`before_agent_start` (Task 1's extension) send `prompt` with `hook_event_name: UserPromptSubmit`, which closes it and
records the prompt evidence the typing waits for (launcher.prompt_seen, called before the early return at
adhoc.py:654 and at events.py:532-534). The only new rule: the asking command's own PostToolUse must not close it, and only for a kind whose adapter has
`DIALOG = False` (a Claude run never asks from its shell, so its tool results are never dropped).
Delivery timing reuses `_send`'s checks (decisions.py:976-998): typed only when the agent is there and neither
working nor blocked, never typed twice (the evidence is read first), confirmed within SEEN_WAIT. A typed verdict
first runs `settle_design`'s stale-version check (decisions.py:704-707), with the same outcome and words. A busy or
gone agent is not terminal: as `_retry` (decisions.py:937) does for a send-back, the request fails with "a retry is
available below" and an open copy of it is offered once, so the human can tap again; the evidence check stops a
double send if the first one lands late.

Steps:

1. Failing tests.
   `tests/test_prompts.py`:

```python
@pytest.mark.parametrize("kind", ["codex", "pi", "omp"])
def test_a_kind_without_an_ask_dialog_asks_by_hook_notification(kind):
    issue = intake.brief("o/r", 1, False, kind=kind)
    footer = adhoc.footer({"card": "t_1", "repo": "o/r", "branch": "feat/a", "base": "main", "launch": {"kind": kind}})
    for text, hook in ((issue, f"{config.muster_cli()} hook"), (footer, f"{config.muster_cli()} hook --card t_1")):
        assert f"`{hook} notification < /tmp/muster-question.txt`" in text and f"`{hook} propose <file>`" in text
        assert '{"message"' not in text  # plain text in a file, no JSON
        assert "AskUserQuestion" not in text
    assert "AskUserQuestion" in intake.brief("o/r", 1, False)  # claude, the default, is unchanged
```

   `tests/test_claude.py`:

```python
ASK = "/Users/x/.local/bin/hermes muster hook --card t_1 notification < /tmp/muster-question.txt"


@pytest.mark.parametrize("command, asked", [
    (ASK, True),
    ("/opt/bin/muster hook notification < /tmp/q.txt", True),
    ("muster hook --card t_1 notification", True),
    ("muster hook notification 2>/dev/null < /tmp/q.txt", True),
    ("cd /wt && muster hook --card t_1 notification <q.txt; echo asked", True),
    ('git commit -m "hook notification"', False),
    ('git commit -m "muster hook notification"', False),
    ("rg hook | rg notification", False),
    ("muster hook propose notification-design.md", False),
    ("muster hook notifications", False),
    ("ls", False),
])
def test_asked_by_shell_matches_only_the_ask_commands_shape(command, asked):
    payload = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": command}}
    assert claude.asked_by_shell("prompt", payload) is asked


def test_asked_by_shell_is_only_a_tool_result_of_a_prompt_event():
    payload = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": ASK}}
    assert not claude.asked_by_shell("prompt", {**payload, "hook_event_name": "UserPromptSubmit"})
    assert not claude.asked_by_shell("notification", payload)
    assert not claude.asked_by_shell("prompt", {**payload, "tool_input": "x"})
    assert not claude.ignore("prompt", payload)  # ignore is unchanged: the handlers check the kind first


@pytest.mark.parametrize("event, raw, payload", [
    ("notification", "Which file: hello.txt or greeting.md?\n", {"message": "Which file: hello.txt or greeting.md?"}),
    ("notification", '{"message": "m", "notification_type": "idle_prompt"}', {"message": "m", "notification_type": "idle_prompt"}),
    ("notification", "42", {"message": "42"}),
    ("notification", "", {}),
    ("prompt", "not json", {}),
    ("prompt", '["a"]', {}),
])
def test_payload_reads_plain_text_as_a_notifications_message_only(event, raw, payload):
    assert claude.payload(event, raw) == payload
```

   `tests/test_runs.py` (beside `test_a_prompt_closes_the_open_wait_silently_and_the_archive_acks_it`, line 279):

```python
ASKED = f"/bin/muster hook --card {CARD} notification < /tmp/muster-question.txt"


@pytest.mark.parametrize("kind, kept", [("codex", True), ("claude", False)])
def test_an_ask_by_shell_keeps_its_wait_open_until_the_answer_is_typed(board, run1, monkeypatch, kind, kept):
    core.save_json(run1 / "run.json", {**RUN, "launch": {"kind": kind}})
    fire(monkeypatch, "notification", raw="Which file name?\n")  # plain text, as ask-the-human-plain.md asks
    assert block_text(board, "t_wait1").startswith("Which file name?")
    fire(monkeypatch, "prompt", hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": ASKED})
    assert board["cards"]["t_wait1"] == ("blocked" if kept else "archived")  # a Claude run's tool results are not dropped
    if kept:
        fire(monkeypatch, "prompt", hook_event_name="UserPromptSubmit", prompt="Use hello.txt", session_id="s1")
        assert board["cards"]["t_wait1"] == "archived"
```

   `tests/test_launch.py` (import `hashlib`):

```python
def test_a_prompt_hc_wrapped_is_evidence_of_the_text_inside(world):
    launcher.prompt_seen(world.dir, {"prompt": '<hc from="t48">Approve: the human approved Proposal v1 abc.</hc>',
                                     "session_id": "s"})
    assert launcher.seen(world.dir, hashlib.sha256(b"Approve: the human approved Proposal v1 abc.").hexdigest())
```

   `tests/test_decisions.py` (after `test_a_run_without_evidence_is_never_sent_to`, line 795, on its `world` fixture):

```python
def typed_design(world, answer, agent_kind="codex"):
    """An answered design request on a run of agent_kind. Not named design: tests/test_decisions.py:1187 has one.
    decisions.create(kind, ledger, **fields) (decisions.py:65) saves the fields as given; run_of is the world
    fixture's stub (line 248), so the run _type_design types into is world.run_dict: RUN's pane "p_1", no host (herdr,
    hosts.of), and evidence_dir = world.evidence, where World.run's herdr agent prompt records the hook's evidence."""
    req = decisions.create("design", "t_1", run={**world.run_dict, "agent_kind": agent_kind},
                           proposal={"version": 2, "sha": "abc"}, review="r", summary=None, feedback="Use a list.",
                           wait=None, actions=["approve", "send-back", "nothing"],
                           choices=[["Approve v2", "Send back", "Do nothing"]],
                           questions=[{"text": "t", "header": "Design", "multi": False, "options": []}])
    return decisions.transition(req["id"], ("open",), "answered", answer=answer)[0]["id"]


def retries(rid):
    return [r for r in decisions.for_ledger("t_1", "design") if r.get("retry_of") == rid]


def test_a_design_approval_is_typed_into_a_pane_without_an_ask_dialog(world):
    rid = typed_design(world, {"action": "approve"})
    decisions.execute(rid, "b1")
    status, outcome = state(rid)
    assert status == "done" and outcome.startswith("✅ Approved")
    assert world.prompts == ["Approve: the human approved Proposal v2 abc."]
    assert decisions.load(rid)["intent"]["typed"] is True
    assert decisions.settle_design(decisions.load(rid)) is None


@pytest.mark.parametrize("agent, why", [({"agent_status": "working"}, "busy"), (None, "gone")])
def test_a_typed_verdict_to_a_busy_or_gone_agent_offers_a_retry(world, agent, why):
    world.agent = agent
    rid = typed_design(world, {"action": "send-back"})
    decisions.execute(rid)
    decisions.execute(rid)  # a second delivery of the same tap
    status, outcome = state(rid)
    assert status == "done" and outcome.startswith("⚠️ Needs attention\n")  # not terminal: the human can tap again
    assert why in outcome and "a retry is available below" in outcome and outcome.endswith("The revisions were not sent.")
    assert world.prompts == []
    [retry] = retries(rid)  # offered once
    assert retry["status"] == "open" and retry["proposal"] == {"version": 2, "sha": "abc"}
    assert retry["run"]["agent_kind"] == "codex" and retry["feedback"] == "Use a list."
    world.agent = {"agent_status": "idle"}  # the human taps again once the builder is free
    decisions.transition(retry["id"], ("open",), "answered", answer={"action": "send-back"})
    decisions.execute(retry["id"])
    assert state(retry["id"])[0] == "done" and len(world.prompts) == 1


def test_a_typed_verdict_for_a_replaced_version_is_not_sent(world, monkeypatch):
    monkeypatch.setattr(events, "versions", lambda ledger: [1, 2, 3])
    rid = typed_design(world, {"action": "approve"})
    decisions.execute(rid)
    assert state(rid) == ("failed", "Design v3 replaced v2 before the builder asked. Nothing was approved.")
    assert world.prompts == [] and retries(rid) == []


def test_a_claude_design_approval_still_waits_for_its_question(world):
    rid = typed_design(world, {"action": "approve"}, agent_kind="claude")
    decisions.execute(rid)
    assert state(rid)[0] == "executing" and world.prompts == [] and "typed" not in decisions.load(rid)["intent"]


def test_an_interrupted_typed_verdict_is_finished_by_recover_without_a_second_send(world):
    rid = typed_design(world, {"action": "approve"})
    decisions.transition(rid, ("answered",), "executing",
                         intent={"reply": "Approve: the human approved Proposal v2 abc.", "action": "approve", "typed": True})
    decisions.recover(decisions.load(rid))
    decisions.recover(decisions.load(rid))
    assert state(rid)[0] == "done" and world.prompts == ["Approve: the human approved Proposal v2 abc."]
```

   Update the two `run_of` tests (tests/test_decisions.py:112-114, 128-130): each expected dict gains
   `"agent_kind": "claude"`.

2. New `prompts/ask-the-human-plain.md`:

```text
When you need a decision or a fact you cannot read, ask the human through muster, and wait. Never guess. A question
in plain text in this pane does not reach them. To ask, write your whole question as plain text (no JSON, no
quoting) to /tmp/muster-question.txt, then run exactly:

    $hook notification < /tmp/muster-question.txt

Then end your turn and do nothing else: the answer arrives as your next prompt in this pane. Wherever this brief says
to ask with your ask tool, ask this way. Before you ask the human to approve a design, write it (the design as "How to
work" defines it, plus the decision you need; no secrets) to a file and run `$hook propose <file>`. Run it again after
every revision. Then ask for approval as above, naming the proposal version it printed. The reply starts with
`Approve` or `Revise`. The human reviews from the cards, not your pane: never ask them to approve something "as
described above".
```

   `prompts/README.md` inventory, after the `ask-the-human.md` row:
   | `ask-the-human-plain.md` | builder | "Asking the human" for an agent without an ask dialog (Codex, pi, omp; adapter DIALOG), via `core.ask_text` | `$hook`, as for `ask-the-human.md` |

3. `muster/core.py` (both literal `config.prompt("…"` calls, so tests/test_prompts.py's orphan check sees both files):

```python
def ask_text(kind, hook):
    """A brief's "Asking the human" section: through the ask dialog muster answers, or, for an agent without one, by
    running `hook notification < <file>` and waiting for the answer as its next prompt."""
    if adapter(kind).DIALOG:
        return config.prompt("ask-the-human", hook=hook)
    return config.prompt("ask-the-human-plain", hook=hook)
```

   `muster/intake.py`: `brief(..., auto=None, kind="claude")`, line 101 `ask=core.ask_text(kind, f"{config.muster_cli()} hook")`;
   `prepare` line 191 passes `kind=core.kind_of(rec)`; `links()` (line 168) adds `"agent_kind": core.kind_of(rec)`.
   `muster/adhoc.py` `footer` line 215:
   `ask=core.ask_text(core.kind_of(run.get("launch")), f"{config.muster_cli()} hook --card {run['card']}")`.
   (Claude's text is byte-identical, so tests/golden stays unchanged.)

4. `muster/claude.py`: add `import json` and `import re`; `ignore` (lines 89-91) is unchanged. Add:

```python
# The agent's own ask (ask-the-human-plain.md): `<muster> hook [--card <card>] notification`, then a redirect, a pipe, a
# separator or the end. Not a word of it inside a quoted message, a search for it, or another hook command.
ASKED_BY_SHELL = re.compile(r"\bmuster\s+hook(?:\s+--card\s+\S+)?\s+notification\s*(?:$|\d*[<>]|[|;&])")


def payload(event: str, raw: str) -> dict:
    """A hook's stdin: Claude Code's JSON object. For a notification, anything else is the agent's own question in
    plain text (`$hook notification < <file>`, ask-the-human-plain.md), so it becomes the message claude.detail reads."""
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        value = None
    if isinstance(value, dict):
        return value
    return {"message": raw.strip()} if event == "notification" and raw.strip() else {}


def asked_by_shell(event: str, payload: dict) -> bool:
    """The tool result of the agent's own ask command: as a `prompt` it would close the wait card that command just
    opened. The handlers drop it only for a kind whose adapter has DIALOG False: a Claude run never asks so."""
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return (event == "prompt" and payload.get("hook_event_name") in ("PostToolUse", "PostToolUseFailure")
            and isinstance(command, str) and bool(ASKED_BY_SHELL.search(command)))
```

   `muster/events.py` `hook` (lines 488-494): `payload = claude.payload(event, sys.stdin.read())` in place of the
   `json.loads` block (still only for an event not in AGENT_RUN). After `git_dir, link = found` (line 517), before
   `progress.hooked`:

```python
    if claude.asked_by_shell(event, payload) and not core.adapter(link.get("agent_kind") or "claude").DIALOG:
        return 0  # the agent's own ask command finished: no answer, its wait card stays open
```

   `muster/adhoc.py` `hook` (lines 637-642): `payload = claude.payload(event, sys.stdin.read())` in place of the
   `json.loads` block; after the `claude.ignore` check (line 643-644):

```python
        if claude.asked_by_shell(event, payload) and not core.adapter(core.kind_of(runs.load(card).get("launch"))).DIALOG:
            return 0  # the agent's own ask command finished: no answer, its wait card stays open
```

5. `muster/launcher.py` lines 160-172:

```python
# How Claude Code hands a long paste to UserPromptSubmit (sessions 43300d37, dae8bcbc): this exact shape only.
PASTED = re.compile(r'\n\n<pasted_content id="([0-9a-f]+)">\n(?P<inner>.*)\n</pasted_content id="\1">\n', re.S)
# How `hc send` types a prompt sent from inside an hc terminal (seen 2026-11-29 in a Codex pane).
HC_SENT = re.compile(r'<hc from="[^"]*">(?P<inner>.*)</hc>', re.S)
```

   and in `prompt_seen`:

```python
    wrapped = PASTED.fullmatch(payload["prompt"]) or HC_SENT.fullmatch(payload["prompt"])
    if wrapped:
        record["inner"] = hashlib.sha256(wrapped.group("inner").encode()).hexdigest()
```

   (docstring: "a prompt Claude wrapped as a paste, or hc wrapped as sent from a terminal".)

6. `muster/decisions.py`:
   - `run_of` (lines 197-199): add `"agent_kind": core.kind_of(run["launch"])`; (lines 204-208): add
     `"agent_kind": link.get("agent_kind") or "claude"`.
   - Extract `_send`'s typing (lines 976-998) into:

```python
def type_prompt(rid, run, text):
    """Type text into the run's pane as its next prompt, once, and wait for the prompt hook's evidence: None once it
    is seen, else why not. Typed only to an agent that is there and neither working nor at a dialog; text the hook
    already saw is never typed again. run carries evidence_dir."""
    evidence, sha = run["evidence_dir"], hashlib.sha256(text.encode()).hexdigest()
    if not launcher.seen(evidence, sha):
        host = hosts.of(run)
        try:
            agent = host.agent(run["pane"]) if run.get("pane") else None
        except core.CommandError as caught:  # unknown, not gone: an Orca terminal detached by a restart
            core.log("decisions", f"{rid}: {host.NAME} agent: {caught}")
            return "Not sent: the host cannot show the builder's session right now, so Muster did not send it"
        if agent is None:
            return "Not sent: the builder's session is gone, so Muster did not send it"
        if agent.get("agent_status") in ("working", "blocked"):
            return "Not sent: the builder was busy, so Muster did not send it"
        try:
            host.prompt(run["pane"], text)
        except core.CommandError as caught:  # not proof the prompt did not arrive: the hook's evidence decides
            core.log("decisions", f"{rid}: {host.NAME} prompt: {caught}")
    end = time.monotonic() + SEEN_WAIT
    while not launcher.seen(evidence, sha):
        if time.monotonic() >= end:
            return "Delivery could not be confirmed"
        time.sleep(min(SEEN_POLL, max(end - time.monotonic(), 0)))
    return None
```

     and `_send` ends (after its evidence check, line 975):

```python
    why = type_prompt(rid, run, wire)
    if why:
        _retry(req, why)
        return
    delivered(transition(rid, ("executing",), "done", outcome=DELIVERED))
```

   - `_design` lines 599-602:

```python
    typed = not core.adapter((req.get("run") or {}).get("agent_kind") or "claude").DIALOG
    req, ok = transition(rid, ("answered",), "executing", executing_boot=boot,
                         intent={"reply": reply, "action": action, **({"typed": True} if typed else {})},
                         **({"resolved": revisions} if action == "revise" else {}))
    if ok:
        (_type_design if typed else _answer_approval)(req)
```

   - New, after `_give`:

```python
DESIGN_FIELDS = ("run", "proposal", "review", "summary", "feedback", "wait", "actions", "choices", "recommended", "hints",
                 "questions")


def _stale(req):
    """True, with the request failed, when a newer proposal version replaced its own: nothing is sent for it."""
    newest = (events.versions(req["ledger"]) or [0])[-1]
    if newest > req["proposal"]["version"]:
        fail(req["id"], f"Design v{newest} replaced v{req['proposal']['version']} before the builder asked. "
                        f"{words(req)[1]}")
        return True
    return False


def _type_design(req):
    """The reply for an agent without an ask dialog (Codex, pi, omp): it asked by `hook notification` and stopped, so
    the reply is typed into its pane as its next prompt (type_prompt, as a send-back), and that prompt's hook closes
    the wait card the notification opened. A busy or gone agent is not the end: as _retry, an open copy of the request
    is offered once, so the human taps again; a reply the hook already saw is never typed again."""
    if _stale(req):
        return
    run = run_of(req["ledger"])
    if not run.get("evidence_dir"):
        fail(req["id"], f"This run predates delivery evidence; answer in the pane. {words(req)[1]}")
        return
    why = type_prompt(req["id"], run, req["intent"]["reply"])
    if not why:
        _design_done(req)
        return
    if not [r for r in for_ledger(req["ledger"], "design") if r.get("retry_of") == req["id"]]:
        create("design", req["ledger"], retry_of=req["id"], **{k: req[k] for k in DESIGN_FIELDS if k in req})
    transition(req["id"], ("executing",), "done",
               outcome=f"⚠️ Needs attention\n{why}; a retry is available below. {words(req)[1]}")


def _design_done(req):
    """End a design request whose reply reached the builder; a revision is pending in the run's message."""
    revise, n = not req["intent"]["reply"].startswith("Approve"), req["proposal"]["version"]
    transition(req["id"], ("executing",), "done", outcome=(
        f"↩️ Revisions sent\nThe builder received your revisions to design v{n}; a new version is pending."
        if revise else f"✅ Approved\nThe builder received your approval of design v{n}. Next: implementation, "
                       "then a pull request for you to review here. Nothing is merged or deployed."))
    if revise:
        progress.touch(req["ledger"], "revision")
```

   - `settle_design`: after `what, nothing = words(req)` (line 702) add
     `if req["intent"].get("typed"):\n        return f"{what} recorded · delivering to the builder"  # _type_design ends it`;
     replace lines 724-732 (the `revise = …` block up to `return None`) with `_design_done(req)` then `return None`;
     and lines 704-707 (the stale check) become `if _stale(req):\n            return None`, so both paths share its
     outcome and words.
   - `_recover` line 1004-1005: `(_type_design if (req.get("intent") or {}).get("typed") else _answer_approval)(req)`.

Verify: `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`

## Task 5
**Docs and settings text name the four kinds**

Exists because: docs/setup.md:9,122,124, docs/design.md:48 and docs/reference.md:24,69 still say Claude Code is the
only agent and `agent_model` is `opus`, and the coordinator's dispatch skill does not know `--agent`.

Model: sonnet

Files: `docs/setup.md`, `docs/design.md`, `docs/reference.md`, `prompts/dispatch.md`, `plugin.yaml` (description only).

Interfaces consumed: everything above, as built.

Steps (no test first: prose only; the suite must stay green because tests/test_prompts.py reads prompts/):

1. `docs/setup.md`:
   - Requirements (lines 9-10): end the host sentence with "…, `git`, `gh` (logged in) and a coding agent, signed
     in: Claude Code (`claude`), Codex (`codex`), pi (`pi`) or omp (`omp`)." and drop "Claude Code is the only
     supported coding agent."
   - Table rows (lines 122, 124):
     | `agent_kind` | `claude` | The coding agent for new runs: `claude`, `codex`, `pi` or `omp`. A run keeps the kind it started with; `muster launch --agent <kind>` picks another for one run. Roles (`--role`, `--plan`, `--design`) run on `claude` only for now. |
     | `agent_model` | empty | The model passed to the `agent_kind` agent's CLI (`--model`; Codex `-m`). Empty: that agent's own default (Claude Code: `opus`). A run on another kind (`--agent`) gets `--model` if given, else its own default. |
   - New subsection `### Codex, pi and omp`, placed right before the heading `### Operating profile` (line 133),
     so it closes the section headed `### The agent and the board` (line 118). It says:
     - What each run is started with. Codex: muster's hooks as `-c hooks.…` flags on top of your own config,
       `--dangerously-bypass-hook-trust` and `--dangerously-bypass-approvals-and-sandbox`. pi and omp:
       `-e <checkout>/muster/pi_events.ts`, so muster must be an editable install, as for prompts.
     - That a Codex plain run passes `--dangerously-bypass-hook-trust`, so hooks checked into the repository
       (`.codex/` in the worktree) also run without Codex asking you to trust them, and that muster's `-c` hooks
       replace your own Codex hooks for UserPromptSubmit, PostToolUse, Stop and PermissionRequest for that run (your
       hooks for other events still run).
     - That your own config, extensions and login load, as Claude Code's do.
     - That a plain run on these kinds is unconfined (Codex's own sandbox would stop a commit and a push), and your
       review of the pull request is the control.
     - That they ask by writing the question to a file and running `hook notification < <file>`. The question shows
       as a waiting card, and the answer is typed into the pane, by you or by your Hermes agent when you ask it to
       send it. A design approval or revision from the channel is typed into the pane by muster; if the agent is
       busy, the card says so and offers the same choice again.
     - That Codex reports no session end muster can tell from `/new` or `/clear`, so muster registers none: a
       Codex run whose pane no longer runs Codex is ended by the next flush.
     - That there is no permission bridge for them.
     - That herdr TUI, herdr-core and Orca can host them, Orca untested live.
2. `docs/design.md` lines 48-49 become: "Muster runs Claude Code, Codex, pi or omp (`agent_kind`; decision
   docs/decisions/2026-11-29-agent-kinds.md). One adapter module per kind builds the agent's command line, and every
   kind's events reach muster in Claude Code's hook shape. Roles run on Claude Code only for now."
3. `docs/reference.md` line 24: add `[--agent claude|codex|pi|omp]` after `[--model <model>]`; after line 69 add this bullet:
   - **Agent:** `--agent`, else `agent_kind`. A role (`--role`, `--plan`, `--design`) on another kind than claude is refused before any card.
4. `prompts/dispatch.md` line 27: add ", `--agent claude|codex|pi|omp` (default: the `agent_kind` setting; only when
   the human names an agent)".
5. `plugin.yaml` line 3 description: "…becomes a Claude Code run in a herdr TUI…" → "…becomes a coding-agent run
   (Claude Code, Codex, pi or omp) in a herdr TUI…".

Verify: `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_prompts.py tests/test_config.py`

## Task 6
**Live check: each real CLI, on its adapter's command line, reaches `muster hook`**

Exists because: every fact about Codex hooks, pi and omp events and hc's typing was measured in spikes, not through
muster's own command lines and `muster hook`; a wrong flag or event name would fail silently in production.

Model: sonnet

Files: `tests/test_kinds_live.py` (new); the findings go into the pull request description.

Interfaces consumed: `core.adapter(kind).command/env` (Task 1); standalone muster (`MUSTER_HOME`), `progress`'s
activity files and `launcher.prompt_seen`'s `prompt-seen.jsonl` as the evidence muster itself records.

Steps:

1. Write `tests/test_kinds_live.py` (opt-in like tests/test_roles_live.py:21-24; skipped in the normal suite):

```python
"""Opt-in: each kind's real CLI, started with its adapter's own command line in print mode, reaches `muster hook`
(KINDS_LIVE=1; a kind whose program is not on PATH fails: an opt-in run checks every kind). Everything lives under tmp_path: a throwaway
MUSTER_HOME and git repo; the operator's muster home, ledger and config are never read. Costs one short turn per kind
on each harness's own default model; KINDS_LIVE_MODEL_<KIND> picks one (KINDS_LIVE_MODEL_CODEX=gpt-6-luna)."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from muster import core

pytestmark = pytest.mark.skipif(os.environ.get("KINDS_LIVE") != "1", reason="Opt-in live agent-kind check; set KINDS_LIVE=1")

ROOT = Path(__file__).resolve().parent.parent
PROMPT = "Run the shell command `echo muster-live` once, then reply with exactly: ok"


def print_mode(kind, argv):
    """The adapter's interactive command line as a one-shot run: codex's exec subcommand, pi's and omp's -p."""
    if kind == "codex":
        return [argv[0], "exec", "--skip-git-repo-check", *argv[1:], PROMPT]
    return [*argv, "-p", PROMPT]


def appears(path, wait=30):
    """A hook may still be finishing when the agent exits (the extension does not hold the exit for it)."""
    end = time.time() + wait
    while not path.exists() and time.time() < end:
        time.sleep(0.5)
    return path.exists()


@pytest.mark.parametrize("kind", ["codex", "pi", "omp"])
def test_each_kinds_events_reach_muster_hook(tmp_path, kind):
    assert shutil.which(kind), f"{kind} is not on PATH: KINDS_LIVE=1 checks every kind"
    muster = ROOT / ".venv" / "bin" / "muster"
    assert muster.exists(), "needs this checkout's editable install: .venv/bin/muster"
    home = tmp_path / "muster-home"
    home.mkdir()
    (home / "config.toml").write_text("")  # defaults; a hook reads nothing else
    card = f"t_live_{kind}"
    run_dir = home / "data" / "runs" / card
    (run_dir / "activity").mkdir(parents=True)  # progress.touch writes only where a launch made this folder
    hook_dir = tmp_path / "hook dir"  # a space: the hook command must survive each harness's shell quoting
    hook_dir.mkdir()
    (hook_dir / "muster").symlink_to(muster)
    hook = [str(hook_dir / "muster"), "hook", "--card", card]
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    adapter = core.adapter(kind)
    argv = adapter.command(os.environ.get(f"KINDS_LIVE_MODEL_{kind.upper()}", ""), hook, tmp_path / "settings.json")
    env = {k: v for k, v in os.environ.items() if k != "MUSTER_PANE"}
    env.update(MUSTER_HOME=str(home), **dict(pair.split("=", 1) for pair in adapter.env(hook)))
    done = subprocess.run(print_mode(kind, argv), cwd=repo, env=env, capture_output=True, text=True, timeout=600)
    print(f"--- {kind} exit {done.returncode}\n{done.stdout[-2000:]}\n{done.stderr[-2000:]}")
    # Codex registers no SessionEnd hook (muster/codex.py HOOKS): only pi and omp report an end.
    for observed in ("prompt", "tool", "stop", *(("end",) if kind != "codex" else ())):
        assert appears(run_dir / "activity" / observed), f"{kind}: no {observed} hook reached muster"
    seen = [json.loads(line) for line in (run_dir / "prompt-seen.jsonl").read_text().splitlines()]
    want = hashlib.sha256(PROMPT.encode()).hexdigest()
    assert any(r["sha256"] == want and r["session"] for r in seen), f"{kind}: prompt evidence {seen}"
    print(f"{kind}: hook log:\n" + ((home / "data" / "logs" / "events.log").read_text()
                                    if (home / "data" / "logs" / "events.log").is_file() else "(none)"))
```

   (The stop and, for pi and omp, session-end hooks log a failed delivery to the throwaway home's events.log: there is no ledger card
   behind `t_live_<kind>`. That is expected; the activity files are written first, by `progress.hooked`.)

2. Run it: `env -u MUSTER_PANE -u MUSTER_HOME KINDS_LIVE=1 .venv/bin/python -m pytest -q -s -p no:cacheprovider tests/test_kinds_live.py`.
   A failure means an adapter flag or an extension event is wrong: fix the adapter (Task 1) and rerun; never loosen
   the assertion.

3. The TUI checks are not automated here: after the build, the controller runs them on herdr-core (a long
   multi-line brief sent through `hc` for each kind, and Codex `/new`).

Verify: `env -u MUSTER_PANE -u MUSTER_HOME KINDS_LIVE=1 .venv/bin/python -m pytest -q -s -p no:cacheprovider tests/test_kinds_live.py`
