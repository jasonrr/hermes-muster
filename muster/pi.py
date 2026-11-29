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


def write(hook_cmd, settings, contract=None, cwd=None):
    """Nothing: the extension is this package's own file, and the hook command is an env pair."""


def command(model, hook_cmd, settings, tools=None, cwd=None):
    return ["pi", *(["--model", model] if model else []), "-e", str(EXTENSION)]


def env(hook_cmd):
    """What the extension reads: the hook command, shell-quoted, and which harness's events to listen to."""
    return [f"MUSTER_HOOK={shlex.join(hook_cmd)}", "MUSTER_AGENT=pi"]
