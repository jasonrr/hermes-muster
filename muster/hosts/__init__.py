"""hosts: the terminal host a run lives in, one module per host, picked by name (`host` setting).

herdr is the default; orca and herdr-core are options (docs/decisions/2026-11-12-orca-host.md,
docs/decisions/2026-11-19-herdr-core-host.md). A host module is a peer of the
others; the contract is this docstring, no base class (the muster/channels pattern). Every host speaks herdr's dict
shapes and fills only the fields it really has. A record made before this seam names no host: it is herdr's.

- `NAME`: the module's name, as records store it.
- `worktree_path(clone, branch) -> str`: where a new checkout of branch goes.
- `worktrees(clone) -> [{"path", "branch", "open_workspace_id", "is_linked_worktree"}]`: every git worktree of
  the clone; branch is short (no refs/heads/); open_workspace_id is None when the host has none open.
- `create_worktree(clone, branch, base, path, label) -> {"workspace", "path"}`: a checkout of branch from
  origin/<base>; path is where it really is (the caller records it).
- `open_worktree(clone, path, label) -> workspace`: the host's workspace for an existing checkout.
- `panes(workspace) -> [{"pane_id", "workspace_id", "terminal_id", "agent"}]`: agent is the kind, or None.
- `pane(pane) -> {"pane_id", "workspace_id"} | None`: None only when the pane is gone.
- `open_tab(workspace, path, label, env, title) -> pane`: a shell tab in the checkout; title names the agent.
- `close_tab(pane)`: end and remove one pane muster opened (open_tab); one already gone counts as closed.
- `agent(target) -> {"agent", "name", "cwd", "foreground_cwd", "agent_status", "state_change_seq",
  "completion_seq", "pane_id", "workspace_id"} | None`: target is a pane or an agent name. None only when there is
  none; raises core.CommandError when the host cannot tell (try again later). agent_status is idle, working,
  blocked or done; anything else is neither ready nor delivered. A host that can say why its agent waits adds
  "reason" (herdr-core: hc's status kind and msg, "auth: Login reached its time limit · Please run /login").
- `start_agent(name, kind, pane, argv, env, clean=False)`: start the agent's whole command line (the adapter's
  command, muster/<kind>.py) in the pane, returning once it is ready or shows a dialog; raises core.CommandError otherwise (the caller then reads `agent(pane)` itself). clean (a
  role run): the agent starts with nothing inherited from the pane's shell but `clean_env`'s names, then env's pairs.
- `prompt(pane, text) -> agent_status`: send one prompt; raises Blocked when refused before anything was sent,
  core.CommandError when delivery is unproven.
- `quiet(workspace) -> list`: each pane's evidence, JSON-serialisable; raises NotReady when one is busy or unknown.
- `remove_argv(workspace, path, force) -> argv`: the command that removes the checkout and its workspace.
- `open_workspace(cwd, label) -> {"workspace", "terminal", "pane"}`: an analysis workspace.
- `analysis_gone(rec) -> bool`: an analysis record's workspace was closed by hand.
- `analysis_check(rec)`: raises NotReady unless the record still names what is there.
- `close_argv(rec) -> argv`: closes an analysis workspace; raises NotReady when it cannot be named now.
"""

import importlib
import re
import shlex

from .. import config, core
from ..config import ConfigError

NAMES = ("herdr", "orca", "herdr-core")
READY = ("idle", "done")
DELIVERED = ("working", "blocked", "done")
SHELLS = {"zsh", "bash", "sh", "fish"}
# The only foreground processes a pane without an agent may run.
# The herdr layout's own tools: herdr-reviewr and herdr-file-view only show files; lazygit keeps
# nothing but the repository, and a change it has not committed still fails `clean`.
QUIET = SHELLS | {"herdr-reviewr", "herdr-file-view", "lazygit"}
# Long-lived helpers an agent keeps under it while idle: MCP servers and language servers, named by
# the program or its first argument (`tally mcp`, `pyright-langserver`, `node .../langserver.index.js`),
# never by a path or word further along. An MCP server named otherwise keeps the workspace (safe side).
# What a role pane's agent inherits from the pane's shell; everything else it gets is its own env pairs. PATH finds
# the agent and the tools. HOME holds Claude Code's settings and is where it looks up its sign-in (the macOS
# Keychain; no exported key is needed, checked 2026-11-28). TERM and LANG draw the screen.
BASICS = ("PATH", "HOME", "TERM", "LANG")
HELPER = re.compile(r"mcp|.+-mcp|mcp-.+|.*langserver.*|.+-language-server|.+-lsp", re.I)


class NotReady(Exception):
    """A check failed; the message says which."""


class Blocked(core.CommandError):
    """The host refused a prompt before sending anything: the agent shows a dialog."""


def clean_env(env):
    """`env -i` with BASICS from the shell the line is typed into (`NAME="$NAME"`, which that shell expands), then
    env's pairs: what follows starts with nothing else, so nothing the operator's shell exports needs scrubbing."""
    return " ".join(["env -i", *(f'{name}="${name}"' for name in BASICS), *(shlex.quote(pair) for pair in env)])


def get(name):
    if name not in NAMES:
        raise ConfigError(f"muster: host {name!r} is not one of {', '.join(NAMES)}")
    return importlib.import_module(f"{__name__}.{name.replace('-', '_')}")


def git_worktrees(clone):
    """Every git worktree of the clone, from `git worktree list --porcelain`: [{"path", "branch",
    "is_linked_worktree"}], branch short (no refs/heads/), the main checkout first and not linked."""
    found, entry = [], None
    for line in core.run(["git", "-C", str(clone), "worktree", "list", "--porcelain"]).splitlines() + [""]:
        if line.startswith("worktree "):
            entry = {"path": line[len("worktree "):], "branch": None}
        elif line.startswith("branch ") and entry:
            entry["branch"] = line[len("branch "):].removeprefix("refs/heads/")
        elif not line and entry:
            found.append(entry)
            entry = None
    for n, wt in enumerate(found):
        wt["is_linked_worktree"] = n > 0  # git lists the main checkout first
    return found


def of(record):
    """The host a record names: its own "host", else its launch's; neither (made before this seam) is herdr."""
    record = record or {}
    launch = record.get("launch") if isinstance(record.get("launch"), dict) else {}
    return get(record.get("host") or launch.get("host") or "herdr")


def configured():
    return get(config.settings["host"])


def processes():
    """pid -> (parent pid, command) of every process on this machine."""
    table = {}
    for line in core.run(["ps", "-A", "-o", "pid=,ppid=,command="]).splitlines():
        pid, ppid, *command = line.split(None, 2)
        table[int(pid)] = (int(ppid), command[0] if command else "")
    return table


def helper(command):
    """True when the program or its first argument is an MCP or language server."""
    return any(HELPER.fullmatch(word.rsplit("/", 1)[-1]) for word in command.split()[:2])


def under(shell, table):
    """(pid, depth below the shell, command) of every process the pane's shell started, however deep."""
    found = []
    for pid, (_, command) in table.items():
        up, depth = pid, 0
        while up in table and up != shell and up > 1 and depth < 64:
            up, depth = table[up][0], depth + 1
        if up == shell and pid != shell:
            found.append((pid, depth, command))
    return sorted(found)


def program(command):
    """A command line's program name: `-/bin/zsh -l` -> zsh, `/usr/local/bin/claude --model x` -> claude."""
    return (command.split() or [""])[0].lstrip("-").rsplit("/", 1)[-1]


INTERPRETERS = re.compile(r"node|bun|python[0-9.]*")  # programs that run an agent's script: `node …/bin/pi`


def runs(argv, kind):
    """True when a command is kind's agent: its program is kind (`claude …`, `/opt/homebrew/bin/codex …`); or its
    program is an interpreter whose script is kind or a script named for it (`node /opt/homebrew/bin/pi`,
    `bun …/omp.js`); or, for an interpreter or `srt`, the word right after a literal `--` is kind (a wrapper:
    `node …/srt --settings x.json -- pi …`). Any other word is an argument (`vim pi`, `git log -- codex`), never the agent."""
    if not argv:
        return False
    first = argv[0].rsplit("/", 1)[-1]  # not program(): a path may hold a space
    if first == kind:
        return True
    if INTERPRETERS.fullmatch(first) and len(argv) > 1 and program(argv[1]).split(".", 1)[0] == kind:
        return True
    return (INTERPRETERS.fullmatch(first) or first == "srt") and any(
        word == "--" and i + 1 < len(argv) and program(argv[i + 1]) == kind for i, word in enumerate(argv))
