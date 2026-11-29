import json
import re
import shlex
from pathlib import Path

NAME = "Claude"
DIALOG = True  # AskUserQuestion and permission dialogs, answered by bridge.py
# Claude Code notification_type values that mean a dialog waits on a person. Not idle_prompt: Claude
# sends it while background work runs and after the job is done (F11).
ASK_NOTIFICATIONS = "permission_prompt|elicitation_dialog|elicitation_url_dialog|worker_permission_prompt"


def hook_settings(hook_cmd: list[str]) -> dict:
    """Claude Code settings.json: every hook runs `<hook_cmd> <event>`. Same eight hooks for issue and ad-hoc runs."""
    def hook(event, matcher=None):
        # A short timeout: a hook waits on hermes, git and gh, and a killed one's saved event is delivered by the flush.
        h = {"hooks": [{"type": "command", "command": " ".join(shlex.quote(a) for a in [*hook_cmd, event]), "timeout": 30}]}
        if matcher:
            h["matcher"] = matcher
        return [h]
    # PostToolUseFailure too: a rejected AskUserQuestion gets no PostToolUse, and its wait card
    # would otherwise stay open and swallow the corrected question.
    return {"hooks": {
        "Notification": hook("notification", ASK_NOTIFICATIONS),
        "PreToolUse": hook("notification", "AskUserQuestion"),
        "UserPromptSubmit": hook("prompt"), "PostToolUse": hook("prompt"), "PostToolUseFailure": hook("prompt"),
        "SessionEnd": hook("session-end"), "Stop": hook("stop"),
        # Waits for the channel's answer to a dialog, up to a day (bridge.wait). Claude Code reads exit 2 as a
        # deny, and argparse exits 2 on a usage error, so any failure exits 0 and leaves the dialog to decide.
        "PermissionRequest": [{"hooks": [{"type": "command", "timeout": 86400, "command":
            " ".join(shlex.quote(a) for a in [*hook_cmd, "permission"]) + " || exit 0"}]}],
    }}


ALWAYS_DENIED = ["WebFetch", "WebSearch", "Agent", "NotebookEdit"]


def role_settings(hook_cmd: list[str], contract: dict) -> dict:
    """hook_settings plus a role's wall (roles.resolve). Three layers, because each covers what the others miss:
    the sandbox walls shell commands; the permission rules wall Read, Grep, Glob, Edit and Write, which the sandbox
    does not see; --tools (launch_args) removes every tool the role does not have.

    Only path rules are allowed. A bare "Grep" or "Glob" in allow lets them read any file on disk (measured
    2026-11-28); Read(<path>) rules already cover both inside the path. A rule's absolute path is written
    `/` + path, hence the two slashes.
    """
    settings = hook_settings(hook_cmd)
    settings["sandbox"] = {
        "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False, "autoAllowBashIfSandboxed": True,
        "filesystem": {"denyRead": list(contract["hidden"]), "allowRead": list(contract["reads"]),
                       "allowWrite": list(contract["writes"]), "denyWrite": list(contract["locked"])},
        "network": {"allowedDomains": list(contract["network"]), "allowLocalBinding": bool(contract.get("loopback"))},
    }
    writing = bool({"Edit", "Write"} & set(contract["tools"]))
    edits = contract["writes"] if writing else []
    # A locked path is denied to the Edit and Write tools too (an Edit rule covers both): the sandbox's denyWrite
    # stops shell commands only. Deny wins over allow.
    locked = [rule for p in contract["locked"] for rule in (f"Edit(/{p})", f"Edit(/{p}/**)")]
    settings["permissions"] = {
        "allow": [f"Read(/{p}/**)" for p in contract["reads"]] + [f"Edit(/{p}/**)" for p in edits],
        # A role with neither file tool has both denied outright. One with either gets no bare deny: an Edit rule
        # covers Write too, and --tools already removes the tool it lacks.
        "deny": ALWAYS_DENIED + ([] if writing else ["Edit", "Write"]) + locked,
        # A role cannot ask: anything that would wait on a dialog is refused, whatever the mode (Claude Code 2.1.319+).
        "denyInsteadOfPrompting": True,
    }
    # No CLAUDE_CODE_SUBPROCESS_ENV_SCRUB: it forces the permission mode back to default, so an interactive pane
    # prompts and pages the human, and the Bash tool lost GIT_CONFIG_GLOBAL (seen live, Claude Code 2.1.332).
    return settings


def launch_args(model: str, settings_path: Path, tools: list[str] | None = None) -> list[str]:
    """tools: a role's tool list. Then nothing asks (dontAsk refuses what no rule allows), no user or project
    settings load (they could widen the wall) and no MCP server starts (they run outside the sandbox)."""
    if tools is None:
        return ["--model", model, "--permission-mode", "auto", "--settings", str(settings_path)]
    return ["--model", model, "--permission-mode", "dontAsk", "--settings", str(settings_path),
            "--setting-sources", "", "--strict-mcp-config", "--tools", ",".join(tools)]


def write(hook_cmd: list[str], settings, contract: dict | None = None, cwd=None) -> None:
    """The pane's settings file: muster's hooks, plus a role's wall when contract is given."""
    chosen = role_settings(hook_cmd, contract) if contract is not None else hook_settings(hook_cmd)
    Path(settings).write_text(json.dumps(chosen, indent=2))


def command(model: str, hook_cmd: list[str], settings, tools: list[str] | None = None, cwd=None) -> list[str]:
    """The whole command line. No model: opus, as before agent kinds. The hooks are in the settings file."""
    return ["claude", *launch_args(model or "opus", settings, tools)]


def env(hook_cmd: list[str]) -> list[str]:
    return []  # the hooks travel in the settings file


def ignore(event: str, payload: dict) -> bool:
    """A session-end with reason 'clear' is not an end; the agent keeps working."""
    return event == "session-end" and payload.get("reason") == "clear"


# The agent's own ask (ask-the-human-plain.md), on the command's first line: `<muster> hook [--card <card>] notification`, then a here-document, redirect, a pipe, a
# separator or the end. Not a word of it inside a quoted message, a search for it, or another hook command.
ASKED_BY_SHELL = re.compile(r"\bmuster['\"]?\s+hook(?:\s+--card\s+\S+)?\s+notification\s*(?:$|\d*[<>]|[|;&])")


def payload(event: str, raw: str) -> dict:
    """A hook's stdin: Claude Code's JSON object. For a notification, anything else is the agent's own question in
    plain text (`$hook notification <<'MUSTER_QUESTION'`, ask-the-human-plain.md), so it becomes the message claude.detail reads."""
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
            and isinstance(command, str) and bool(ASKED_BY_SHELL.search(command.split("\n", 1)[0])))


def detail(payload: dict) -> str:
    """The message, or an AskUserQuestion's first question; whitespace-normalized."""
    try:
        asked = payload["tool_input"]["questions"][0]["question"]
    except (KeyError, IndexError, TypeError):
        asked = ""
    return " ".join(str(payload.get("message") or asked).split())


APPROVAL = "Approval"  # the question header that marks a design-approval request


def ask(payload: dict) -> list | None:
    """An AskUserQuestion's questions (each a dict: question, options, ...), as the agent wrote them."""
    if payload.get("tool_name") != "AskUserQuestion":
        return None
    tool_input = payload.get("tool_input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list):
        return None
    return [q for q in questions if isinstance(q, dict)] or None


def approval(payload: dict) -> bool:
    """An AskUserQuestion the agent marked as a design-approval request: a question headed `Approval`."""
    return any(q.get("header") == APPROVAL for q in ask(payload) or [])


