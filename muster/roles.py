"""roles: what each kind of agent may touch. A contract is data; sandbox.py and claude.py turn it into the walls.

Places a contract may name: {worktree} the run's checkout, {git} the clone's git directory (read-only: muster makes
the commits), {scratch} and {cache} under the run's own directory. Home and muster's own folders are unreadable to
every role (hidden); `reads` re-opens exactly what is listed, plus the sandbox_reads setting. `locked` is denied for
writing even inside `writes`. `network` is a list of domains; empty is none. `loopback` allows this machine's own
ports.
"""

from pathlib import Path

from . import config, core, runs

ROLES = {
    "coder": {
        "tools": ["Bash", "Read", "Edit", "Write", "Glob", "Grep"],
        "reads": ["{worktree}", "{git}", "{cache}"],
        "writes": ["{worktree}", "{cache}"],
        # The worktree's .git file says where its git directory is. A coder that could replace it would aim
        # muster's own git at a directory with its own hooks and config (measured 2026-11-28).
        "locked": ["{worktree}/.git"],
        "network": [],
        "loopback": False,
        "outputs": [],
        "blocked": "{worktree}/BLOCKED.md",
        "done": "verify",  # the run's --verify command passes inside this same wall
        "prompt": "role-coder",
    },
    "debugger": {
        # Write, for its report: path rules let it reach only {scratch} and {cache} (claude.role_settings). A shell
        # write alone was not enough: Claude Code's command check can refuse one in dontAsk (seen live 2026-11-28).
        "tools": ["Bash", "Read", "Write", "Glob", "Grep"],
        "reads": ["{worktree}", "{git}", "{cache}", "{scratch}"],
        "writes": ["{scratch}", "{cache}"],
        "locked": ["{worktree}"],  # denied even to a process whose working directory it is
        "network": [],
        "loopback": False,
        "outputs": ["{scratch}/root-cause.md", "{scratch}/repro.sh"],
        "blocked": "{scratch}/BLOCKED.md",
        "done": "report",  # every output exists and is not empty
        "prompt": "role-debugger",
    },
    "reviewer": {
        # The debugger's wall, plus loopback (docs/decisions/2026-11-28-role-pipeline.md): it reads the tree and
        # git, writes only its findings under {scratch}. Its output file is named in its brief (pipeline.py).
        "tools": ["Bash", "Read", "Write", "Glob", "Grep"],
        "reads": ["{worktree}", "{git}", "{cache}", "{scratch}"],
        "writes": ["{scratch}", "{cache}"],
        "locked": ["{worktree}"],
        "network": [],
        "loopback": True,  # every loopback port, also a server outside the wall (measured 2026-11-28)
        "outputs": [],
        "blocked": "{scratch}/BLOCKED.md",
        "done": "findings",  # checked by pipeline.py, never by adhoc.finish
        "prompt": "role-reviewer",
    },
    "planner": {
        # Reads the tree, writes the plan and nothing else (docs/decisions/2026-11-28-role-pipeline.md, point 7).
        "tools": ["Bash", "Read", "Edit", "Write", "Glob", "Grep"],
        "reads": ["{worktree}", "{git}", "{cache}", "{scratch}"],
        "writes": ["{worktree}/docs/plans", "{scratch}", "{cache}"],
        "locked": ["{worktree}/.git"],
        "network": [],
        "loopback": False,
        "outputs": [],
        "blocked": "{scratch}/BLOCKED.md",
        "done": "plan",  # checked by pipeline.py (the plan parses), never by adhoc.finish
        "prompt": "role-planner",
    },
}


def get(name):
    if name not in ROLES:
        raise core.LaunchError(f"role {name!r} is not one of {sorted(ROLES)}")
    return ROLES[name]


def common_git_dir(git_dir):
    """The clone's git directory, given a checkout's own (a linked worktree's is <common>/worktrees/<name>)."""
    git_dir = Path(git_dir)
    return git_dir.parent.parent if git_dir.parent.name == "worktrees" and git_dir.name != ".git" else git_dir


def hidden():
    """What no role may read: the operator's home, muster's data (other runs, the outbox), its settings and the
    bot's gh login, wherever they live. A run's own cache and scratch are re-opened by its reads."""
    paths = [Path.home(), config.data_dir(), config.home() if config.standalone else core.hermes_home()]
    if config.settings["gh_config_dir"]:
        paths.append(core.gh_config_dir())
    return list(dict.fromkeys(str(p) for p in paths))


def resolve(run):
    """The run's contract with every place filled in, plus `hidden` and, for a Codex run, its `codex_home`: new lists,
    absolute paths as strings."""
    role, directory = get(run["role"]), runs.run_dir(run["card"])
    places = {"worktree": run["worktree"], "git": run["git_dir"],
              "scratch": str(directory / "scratch"), "cache": str(directory / "cache")}

    def fill(items):
        return [item.format(**places) for item in items]

    extra = [str(Path(p).expanduser()) for p in config.settings["sandbox_reads"]]
    return {**role, "tools": list(role["tools"]), "reads": fill(role["reads"]) + extra, "writes": fill(role["writes"]),
            "locked": fill(role["locked"]), "network": list(role["network"]), "outputs": fill(role["outputs"]),
            "blocked": role["blocked"].format(**places), "hidden": hidden(),
            **({"codex_home": run["codex_home"]} if run.get("codex_home") else {})}  # fixed at launch (codex.write)


def reviewer_model(repo):
    """The repo's reviewer_model entry, else sonnet."""
    for item in config.settings["reviewer_model"]:
        slug, _, model = item.partition("=")
        if slug.lower() == repo.lower():
            return model.strip()
    return "sonnet"


def tier(kind, model):
    """The model a role or pipeline session of kind gets for model: haiku, sonnet and opus are Claude Code's own
    names, so for another kind its model_tiers entry; any other name (or "", the harness's default) as given."""
    if kind == "claude" or model not in config.TIERS:
        return model
    for item in config.settings["model_tiers"]:
        name, _, value = item.partition("=")
        if name.strip() == model:
            return value.strip()
    raise core.LaunchError(f"model_tiers has no {model} entry: a {kind} role or pipeline needs one "
                           f"(model_tiers: [\"{model}=<a {kind} model>\"])")


def prepare_command(repo):
    """The repo's role_prepare command, or None."""
    for item in config.settings["role_prepare"]:
        slug, _, command = item.partition("=")
        if slug.lower() == repo.lower():
            return command.strip()
    return None
