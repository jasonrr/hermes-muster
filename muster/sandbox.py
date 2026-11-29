"""sandbox: run one command inside a role's wall with Anthropic's sandbox-runtime (`srt`, macOS Seatbelt).

Muster uses it for every command that executes what an agent wrote (a run's verify command) and for a repo's
role_prepare command. The pane's own shell commands are walled by Claude Code's sandbox settings (claude.role_settings),
which take the same contract.
"""

import shlex
import shutil
from pathlib import Path

from . import config, core

# The worktree's own tool folders (role_prepare installs them there), first on PATH for the verify command here and
# for the role pane's Claude (hosts.clean_env): a command finds the same program in both.
TOOLS = (".venv/bin", "node_modules/.bin")
SYSTEM = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def srt():
    """The runtime's absolute path. Found when a command runs, not at import: a flush has cron's short PATH."""
    found = shutil.which(config.settings["srt_bin"])
    if not found:
        raise core.CommandError(f"{config.settings['srt_bin']}: the sandbox runtime is not installed (docs/setup.md#roles)")
    return found


def profile(contract):
    """srt's settings: hidden paths unreadable, the contract's reads re-opened, writes only where it says (never
    where it locks), its domains only."""
    return {
        "network": {"allowedDomains": list(contract["network"]), "deniedDomains": [],
                    "allowLocalBinding": bool(contract.get("loopback"))},
        "filesystem": {"denyRead": list(contract["hidden"]), "allowRead": list(contract["reads"]),
                       "allowWrite": list(contract["writes"]), "denyWrite": list(contract["locked"])},
    }


def env(directory, cwd):
    """A sandboxed command's whole environment. Nothing is inherited: what muster can see, a coder could commit.
    PATH: the worktree's own tools first (role_prepare installs them there), then srt's and node's folders (srt is a
    node script), then the system's. Everything on it runs inside the wall."""
    cache = Path(directory) / "cache"
    for sub in ("home", "tmp"):
        (cache / sub).mkdir(parents=True, exist_ok=True)
    tools = [str(Path(found).parent) for found in (srt(), shutil.which("node")) if found]
    path = ":".join(dict.fromkeys([*(f"{cwd}/{tool}" for tool in TOOLS), *tools, *SYSTEM]))
    return {"PATH": path, "HOME": str(cache / "home"), "XDG_CACHE_HOME": str(cache),
            "npm_config_cache": str(cache / "npm"), "TMPDIR": str(cache / "tmp"), "LANG": "en_US.UTF-8",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GH_TOKEN": "", "GITHUB_TOKEN": ""}


def run(command, cwd, contract, directory, name):
    """stdout of `command`, run by bash in `cwd` inside the contract's wall. Raises CommandError as core.run does."""
    path = Path(directory) / f"{name}.srt.json"
    core.save_json(path, profile(contract))
    return core.run([srt(), "--settings", str(path), "--",
                     "bash", "-c", f"cd {shlex.quote(str(cwd))} && {command}"], env=env(directory, cwd))
