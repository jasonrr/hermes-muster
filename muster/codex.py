"""codex: OpenAI's Codex CLI as a muster agent (docs/decisions/2026-11-29-agent-kinds.md).

Its hooks carry Claude Code's payload field names (session_id, cwd, hook_event_name, prompt, tool_name, tool_input,
reason), so each runs `muster hook <event>` unchanged. They load per run from -c flags on top of the user's own
config, and run unattended only with --dangerously-bypass-hook-trust (measured 2026-11-29, codex 0.171). A plain run
is unconfined, as a Claude run in auto mode: Codex's own sandbox keeps a worktree's git directory read-only and the
network off, so a builder could not commit or push. The human's review of the pull request is the control. Codex has
no ask dialog muster can answer, so it asks by `hook notification <<'MUSTER_QUESTION'` (prompts/ask-the-human-plain.md).
"""

import json
import shlex

NAME = "Codex"
DIALOG = False
# Codex hook -> muster hook event, as claude.hook_settings maps Claude Code's. No SessionEnd: its reason is always
# "other", so /new or /clear in the TUI would read as the end of the session; the host check ends a run whose pane
# lost its agent (adhoc.reconcile, runs.issue_runs).
# No PermissionRequest either: a plain run bypasses approvals so it never fires, and registering it would replace the
# user's own hook for the run.
HOOKS = {"UserPromptSubmit": "prompt", "PostToolUse": "prompt", "Stop": "stop"}


def write(hook_cmd, settings, contract=None):
    """Nothing: a plain run's hooks travel on the command line."""


def command(model, hook_cmd, settings, tools=None, cwd=None):
    """codex [-m model] with no update dialog, muster's hooks, hook trust given, and no approvals or Codex sandbox.
    cwd (the run's worktree) is trusted, or Codex shows a "Trust this folder?" dialog the host reports no status for.
    Each -c value is TOML; a JSON string is a valid TOML basic string. Only the hook keys measured live are used."""
    argv = ["codex", *(["-m", model] if model else []), "-c", "check_for_update_on_startup=false"]
    if cwd:
        argv += ["-c", f'projects={{{json.dumps(cwd, ensure_ascii=False)}={{trust_level="trusted"}}}}']
    for name, event in HOOKS.items():
        line = shlex.join([*hook_cmd, event])
        argv += ["-c", f'hooks.{name}=[{{hooks=[{{type="command",command={json.dumps(line, ensure_ascii=False)}}}]}}]']
    return [*argv, "--dangerously-bypass-hook-trust", "--dangerously-bypass-approvals-and-sandbox"]


def env(hook_cmd):
    return []
