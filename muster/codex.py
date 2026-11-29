"""codex: OpenAI's Codex CLI as a muster agent (docs/decisions/2026-11-29-agent-kinds.md).

Its hooks carry Claude Code's payload field names (session_id, cwd, hook_event_name, prompt, tool_name, tool_input,
reason), so each runs `muster hook <event>` unchanged. They load per run from -c flags on top of the user's own
config, and run unattended only with --dangerously-bypass-hook-trust (measured 2026-11-29, codex 0.171). A plain run
is unconfined, as a Claude run in auto mode: Codex's own sandbox keeps a worktree's git directory read-only and the
network off, so a builder could not commit or push. The human's review of the pull request is the control. Codex has
no ask dialog muster can answer, so it asks by `hook notification <<'MUSTER_QUESTION'` (prompts/ask-the-human-plain.md).
A role is walled by Codex's own permission profile, given on the command line on the user's real CODEX_HOME (a per-run
CODEX_HOME cannot share the login: Codex saves auth.json by rename).
"""

import json
import os
import shlex
import tomllib
from pathlib import Path

from . import core

NAME = "Codex"
DIALOG = False
# Codex hook -> muster hook event, as claude.hook_settings maps Claude Code's. No SessionEnd: its reason is always
# "other", so /new or /clear in the TUI would read as the end of the session; the host check ends a run whose pane
# lost its agent (adhoc.reconcile, runs.issue_runs).
# No PermissionRequest either: a plain run bypasses approvals so it never fires, and registering it would replace the
# user's own hook for the run.
HOOKS = {"UserPromptSubmit": "prompt", "PostToolUse": "prompt", "Stop": "stop"}


PROFILE = "muster"  # the permission profile's name: -c default_permissions="muster" -c permissions.muster={...}
# What of the user's own Codex setup a role turns off (measured 2026-11-29, codex 0.171): plugins (and their hooks),
# the app connectors, computer and browser use, web search; MCP servers go in one -c mcp_servers={...} (write).
# image_gen and view_image stay (docs/setup.md).
# Cut test for NOT turning off the user's own hooks (approver's explicit yes, 2026-11-29): they run outside the wall,
# but they are the operator's own programs, and --disable hooks would stop muster's hooks too. Accepted risk.
OFF = ["--disable", "plugins", "--disable", "apps", "--disable", "computer_use", "--disable", "browser_use",
       "--disable", "in_app_browser", "-c", 'web_search="disabled"']


def toml(text):
    """A TOML basic string: JSON's string syntax is valid TOML (non-ASCII kept as is)."""
    return json.dumps(text, ensure_ascii=False)


def home():
    """The Codex home a role's Codex reads: $CODEX_HOME, else ~/.codex, absolute. The role pane gets the same value as
    its CODEX_HOME (adhoc.role_env), since its clean environment would otherwise drop it (hosts.BASICS)."""
    return Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser().resolve()


def mcp_ids():
    """Every MCP server id in the user's Codex config, to turn each off. A missing or unreadable file has none, and an
    entry that is not a table is no server. A file that does not parse refuses the role: its servers would start
    with no way for muster to turn them off."""
    path = home() / "config.toml"
    try:
        data = tomllib.loads(path.read_text())
    except OSError:
        return []
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise core.LaunchError(f"{path}: {error}. A Codex role cannot turn off the MCP servers of a Codex config muster "
                               f"cannot read; fix the file or run the role with --agent claude") from None
    servers = data.get("mcp_servers")
    return [name for name, value in servers.items() if isinstance(value, dict)] if isinstance(servers, dict) else []


def wall(contract):
    """The role's wall as codex -c flags, from the contract claude.role_settings and sandbox.profile take
    (roles.resolve). Each path is ruled as given and by its real path (a symlinked hidden folder stays hidden); a
    later rule for the same path wins, so a locked path that is also written is read-only. Codex lets the most
    specific path win (measured 2026-11-29)."""
    rules = {"/": "read"}
    for key, rule in (("hidden", "deny"), ("reads", "read"), ("writes", "write"), ("locked", "read")):
        for path in contract[key]:
            for each in dict.fromkeys((path, os.path.realpath(path))):
                rules[each] = rule
    domains, loopback = list(contract["network"]), bool(contract.get("loopback"))
    network = "enabled=false"
    if domains or loopback:  # through Codex's proxy: its allow-list ({} allows no host, measured), loopback if allowed
        network = ("enabled=true,domains={" + ",".join(f'{toml(d)}="allow"' for d in domains) + "}"
                   + (",allow_local_binding=true" if loopback else ""))
    filesystem = ",".join(f"{toml(path)}={toml(rule)}" for path, rule in rules.items())
    return ["-c", f"default_permissions={toml(PROFILE)}",
            "-c", f"permissions.{PROFILE}={{filesystem={{{filesystem}}},network={{{network}}}}}",
            "-c", 'approval_policy="never"',
            *(["-c", "features.network_proxy=true"] if domains or loopback else [])]


def write(hook_cmd, settings, contract=None, cwd=None):
    """A plain run: nothing (its hooks travel on the command line). A role: its wall and what it turns off, saved in
    the settings file for command(), as claude.write saves Claude's wall there. cwd: the run's worktree, required for
    a role."""
    if contract is None:
        return
    if cwd is None:
        raise core.LaunchError("a Codex role needs its worktree (cwd) to check for .codex")
    # Cut test: without this a repository file widens the wall of every Codex role run on it. A trusted folder's
    # .codex/config.toml is loaded and merges into permissions.<name>.filesystem; a walled agent cannot create .codex
    # (measured 2026-11-29), so a check before each start is enough (adhoc.launch_run checks the base first).
    # lexists: a dangling link is refused too. The untrusted-folder alternative: issue #119.
    codex_dir = Path(cwd) / ".codex"
    if os.path.lexists(codex_dir):
        raise core.LaunchError(f"{codex_dir} exists: a Codex role cannot be walled in a repository that ships Codex "
                               f"settings (they can widen the wall). Run this role with --agent claude")
    walled = wall({**contract, "hidden": [*contract["hidden"], str(home())]})  # its login, wherever CODEX_HOME is
    servers = mcp_ids()
    off = ["-c", "mcp_servers={" + ",".join(f"{toml(name)}={{enabled=false}}" for name in servers) + "}"] if servers else []
    core.save_json(Path(settings), {"argv": [*walled, *OFF, *off]})


def command(model, hook_cmd, settings, tools=None, cwd=None):
    """codex [-m model] with no update dialog, muster's hooks, hook trust given, and no approvals or Codex sandbox.
    cwd (the run's worktree) is trusted, or Codex shows a "Trust this folder?" dialog the host reports no status for.
    Each -c value is TOML; a JSON string is a valid TOML basic string. Only the hook keys measured live are used.
    A role's wall comes from the settings file write() saved."""
    argv = ["codex", *(["-m", model] if model else []), "-c", "check_for_update_on_startup=false"]
    if cwd:
        argv += ["-c", f'projects={{{json.dumps(cwd, ensure_ascii=False)}={{trust_level="trusted"}}}}']
    for name, event in HOOKS.items():
        line = shlex.join([*hook_cmd, event])
        argv += ["-c", f'hooks.{name}=[{{hooks=[{{type="command",command={json.dumps(line, ensure_ascii=False)}}}]}}]']
    if tools is None:  # a plain run: unconfined (module docstring)
        return [*argv, "--dangerously-bypass-hook-trust", "--dangerously-bypass-approvals-and-sandbox"]
    # A role (tools given). Codex has no per-tool list, so the list itself is unused: the profile is the wall. Never
    # --sandbox, --profile or the bypass: --sandbox danger-full-access on the command line breaks the -c wall
    # (measured 2026-11-29; tests/test_kinds.py asserts their absence).
    return [*argv, *json.loads(Path(settings).read_text())["argv"], "--dangerously-bypass-hook-trust"]


def env(hook_cmd):
    return []
