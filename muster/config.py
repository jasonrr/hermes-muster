import os
import re
import shutil
import string
import subprocess
import sys
from pathlib import Path

DEFAULTS = {
    "label": "agent-ready",  # the approving label
    "bug_label": "bug",  # issues with it are briefed as bugs
    "approver_login": "",  # REQUIRED: GitHub login whose label event authorizes work (compared case-insensitively)
    "approver_id": 0,  # REQUIRED: that account's numeric id (login can be renamed; id cannot)
    "auto_approvers": [],  # [{login, id, label?, repos}]: bots whose own label starts work (intake.automatic)
    "repos": [],  # REQUIRED: ["owner/name", "owner/name=/abs/clone/path", ...]
    "clone_root": "~/Code",  # clone = clone_root/<name> when no =path given
    "board": "muster",  # hermes kanban board slug; give muster its own board (idempotency keys are per board)
    "operating_profile": "",  # "" → the profile Hermes resolves; else it must name that profile (core.operating_profile)
    "agent_kind": "claude",  # claude, codex, pi or omp (KINDS); a run keeps the kind it was planned with
    "host": "herdr",  # terminal host for new runs: herdr, orca or herdr-core (muster.hosts)
    "agent_model": "",  # passed to the agent CLI; "" → its own default (Claude Code: opus)
    "branch_prefix": "muster/",  # issue branch = f"{branch_prefix}{number}"
    "notify_platform": "telegram",
    "notify_chat_id": "",  # "" → DM: TELEGRAM_HOME_CHANNEL from $HERMES_HOME/.env
    "notify_user_id": "",
    "notify_chat_type": "group",
    "notify_topics": False,  # True → one forum topic per run in the notify_chat_id group (muster.conversation)
    "coordinator_name": "Coordinator",  # who reviews in the human's messages: "Ella is reviewing"
    "button_hints": True,  # False → decision cards drop "what each button does" and the input's hint
    "gh_config_dir": "",  # "" → your own gh login; else GH_CONFIG_DIR for gh/git in the pane, GH_TOKEN/GITHUB_TOKEN blanked
    "notes_dir": "",  # "" → data_dir()/"repos"
    "workflow_prompt_file": "",  # "" → <plugin>/prompts/builder-workflow.md
    "worktrees": "~/.herdr/worktrees",
    "srt_bin": "srt",  # Anthropic's sandbox-runtime CLI; role runs only (muster.sandbox)
    "sandbox_reads": [],  # extra paths every role may read (a toolchain under your home); home is unreadable otherwise
    "role_prepare": [],  # ["owner/name=command"]: run once per worktree, inside the wall, before a role starts
    "role_prepare_domains": ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org"],  # all role_prepare may reach
    "reviewer_model": [],  # ["owner/name=model"]: the reviewer role's model for that repo; default sonnet
    "model_tiers": [],  # ["sonnet=gpt-6.2-sol"]: what haiku, sonnet, opus mean for a role or pipeline on another kind
    "project_owner": "",  # "" → no GitHub Project move; else with project_number: `gh project view <number> --owner <owner>`
    "project_number": 0,
    "project_status_field": "Status",  # the single-select field set on launch
    "project_status_value": "In Progress",  # the option it is set to
}
standalone = False  # True only in the `muster` console command (cli.standalone): files backend, no Hermes
settings = dict(DEFAULTS)  # module-level; cli.main fills it; tests assign into it
AUTO_LABEL = "automatic-approval"  # an auto_approvers entry's label when it names none
AUTO_KEYS = {"login", "id", "label", "repos"}
SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
KINDS = ("claude", "codex", "pi", "omp")  # one adapter module each, muster/<kind>.py (core.adapter)
TIERS = ("haiku", "sonnet", "opus")  # the model names plans and the pipeline write: Claude Code's own (roles.tier)


class ConfigError(Exception):
    pass


def load(ctx):
    for key, default in DEFAULTS.items():
        settings[key] = ctx.get_config(key, default)


def home() -> Path:
    """Standalone muster's home: $MUSTER_HOME, else ~/.muster."""
    return Path(os.environ.get("MUSTER_HOME") or "~/.muster").expanduser().absolute()


def load_file():
    """Standalone settings: <home>/config.toml, the same keys as plugin.yaml's config_schema."""
    import tomllib

    global standalone
    standalone = True
    path = home() / "config.toml"
    try:
        data = tomllib.loads(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"muster: no settings file at {path}; see docs/setup.md#standalone") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"muster: {path}: {error}") from None
    unknown = sorted(set(data) - set(DEFAULTS))
    if unknown:
        raise ConfigError(f"muster: {path}: unknown settings {unknown}")
    for key, default in DEFAULTS.items():
        settings[key] = data.get(key, default)
    settings["notify_topics"] = False  # no chat exists standalone


def muster_bin() -> str:
    return shutil.which("muster") or str(Path(sys.argv[0]).resolve())


def muster_cli() -> str:
    """The command a prompt tells an agent to type: `<muster>` standalone, `<hermes> muster` under Hermes."""
    return muster_bin() if standalone else f"{hermes_bin()} muster"


def muster_name() -> str:
    """The command a human types, for usage and error text."""
    return "muster" if standalone else "hermes muster"


def require():
    missing = [k for k in ("approver_login", "repos") if not settings[k]]
    if not is_id(settings["approver_id"]):
        missing.append("approver_id")
    missing += [k for k in ("label", "board", "branch_prefix")
                if not isinstance(settings[k], str) or not settings[k].strip()]
    number = settings["project_number"]
    if settings["project_owner"] or number:  # half a Project would print a gh error on every card
        if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
            missing.append("project_number")
        missing += [k for k in ("project_owner", "project_status_field", "project_status_value")
                    if not isinstance(settings[k], str) or not settings[k].strip()]
    topics = settings["notify_topics"]
    if not isinstance(topics, bool):
        missing.append("notify_topics")
    from . import channels

    missing += channels.get(settings["notify_platform"]).validate(settings)  # an unknown platform raises
    if missing:
        raise ConfigError(f"muster: set plugins.entries.muster.settings.{{{', '.join(missing)}}} in config.yaml")
    if settings["agent_kind"] not in KINDS:  # before any worktree or card exists
        raise ConfigError(f"muster: agent_kind {settings['agent_kind']!r} is not one of {', '.join(KINDS)}")
    from . import hosts

    hosts.get(settings["host"])  # raises ConfigError: fail before any worktree or card exists
    try:
        valid = subprocess.run(["git", "check-ref-format", "--branch", f"{settings['branch_prefix']}1"],
                               capture_output=True).returncode == 0
    except OSError:
        raise ConfigError("muster: cannot run git to check branch_prefix") from None
    if not valid:
        raise ConfigError(f"muster: branch_prefix {settings['branch_prefix']!r} does not make a valid branch name")
    names = {}
    for slug, (clone, _, base) in repos().items():  # repos() raises on a malformed slug
        if base and subprocess.run(["git", "check-ref-format", "--branch", base], capture_output=True).returncode:
            raise ConfigError(f"muster: repos entry {slug}: @{base} is not a valid base branch name")
        # every host lays worktrees out by the clone's directory name (hosts.*.worktree_path); lower: APFS ignores case.
        other = names.setdefault(clone.name.lower(), slug)
        if other != slug:
            raise ConfigError(f"repos {other} and {slug} share the clone directory name {clone.name}; "
                              f"give one a path with repos: owner/name=/other/dir")
    # plugin.yaml cannot type list entries: this is the only check of their shape.
    auto = settings["auto_approvers"]
    if not isinstance(auto, list):
        raise ConfigError("muster: auto_approvers must be a list of {login, id, label, repos}")
    known = {slug.lower() for slug in repos()}
    for i, entry in enumerate(auto):
        what = (
            "is not a mapping" if not isinstance(entry, dict)
            else f"has unknown keys {sorted(map(str, set(entry) - AUTO_KEYS))}" if set(entry) - AUTO_KEYS
            else "needs a login" if not isinstance(entry.get("login"), str) or not entry["login"].strip()
            else "needs an integer id" if not is_id(entry.get("id"))
            else "needs a non-empty list of repos" if not isinstance(entry.get("repos"), list) or not entry["repos"]
            else "names a repo not in repos" if not {str(r).lower() for r in entry["repos"]} <= known
            else "has an empty label" if "label" in entry and (not isinstance(entry["label"], str)
                                                               or not entry["label"].strip())
            else "reuses label: it needs a label of its own" if str(entry.get("label", AUTO_LABEL)).lower()
            == settings["label"].lower()
            else None)
        if what:
            raise ConfigError(f"muster: auto_approvers[{i}] {what}")
    if not isinstance(settings["srt_bin"], str) or not settings["srt_bin"].strip():
        raise ConfigError("muster: srt_bin must be a command name or path")
    for key in ("sandbox_reads", "role_prepare", "role_prepare_domains", "reviewer_model", "model_tiers"):
        if not isinstance(settings[key], list) or not all(isinstance(v, str) and v.strip() for v in settings[key]):
            raise ConfigError(f"muster: {key} must be a list of non-empty strings")
    if not all(Path(p).expanduser().is_absolute() for p in settings["sandbox_reads"]):
        raise ConfigError("muster: sandbox_reads entries must be absolute or start with ~")
    for item in settings["role_prepare"]:
        slug, eq, command = item.partition("=")
        if not eq or not SLUG.match(slug) or not command.strip():
            raise ConfigError(f"muster: role_prepare entry {item!r} is not owner/name=command")
    for item in settings["reviewer_model"]:
        slug, eq, model = item.partition("=")
        if not eq or not SLUG.match(slug) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model.strip()):
            raise ConfigError(f"muster: reviewer_model entry {item!r} is not owner/name=model")
    for item in settings["model_tiers"]:
        name, eq, model = item.partition("=")
        if not eq or name.strip() not in TIERS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", model.strip()):
            raise ConfigError(f"muster: model_tiers entry {item!r} is not tier=model (tier: {', '.join(TIERS)})")
    names = [item.partition("=")[0].strip() for item in settings["model_tiers"]]
    if len(set(names)) < len(names):
        raise ConfigError("muster: model_tiers names a tier twice")
    for domain in settings["role_prepare_domains"]:
        if not re.fullmatch(r"[A-Za-z0-9*][A-Za-z0-9.*-]*", domain):
            raise ConfigError(f"muster: role_prepare_domains entry {domain!r} is not a bare domain")
    wf = workflow_path()
    if not wf.is_file() or not wf.read_text().strip():
        raise ConfigError(f"muster: workflow prompt file missing or empty: {wf}")
    if not standalone and not shutil.which("hermes") and not (Path.home() / ".local/bin/hermes").exists():
        raise ConfigError("muster: cannot find the hermes executable on PATH or in ~/.local/bin")


def is_id(value):
    """A GitHub account id: an int. A quoted YAML id or a float is a typo, not an id."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def data_dir() -> Path:
    if standalone:
        p = home() / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p
    try:
        from plugins.plugin_storage import plugin_data_dir

        return plugin_data_dir("muster")
    except ImportError:
        p = Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser() / "plugin-data" / "muster"
        p.mkdir(parents=True, exist_ok=True)
        return p


def repos() -> dict[str, tuple[Path, str, str | None]]:
    """slug -> (clone, name, base branch or None when origin's default decides)."""
    out = {}
    for item in settings["repos"]:
        entry, at, base = str(item).rpartition("@")
        if not at or entry.endswith("/"):  # no suffix; "/@" starts a path segment (node_modules/@scope)
            entry, base = str(item), None
        elif not base:
            raise ConfigError(f"muster: repos entry {item!r} has an empty @base")
        slug, _, path = entry.partition("=")
        if not SLUG.match(slug):
            raise ConfigError(f"muster: repos entry {item!r} is not owner/name[=path][@base]")
        name = slug.split("/", 1)[1]
        out[slug] = (Path(path).expanduser() if path else Path(settings["clone_root"]).expanduser() / name, name, base)
    return out


def model_for(kind, given=None):
    """The model a run of kind gets: the one given (--model); else agent_model, which names a model of the agent_kind
    setting's kind, when kind is that kind; else "" (the harness's own default)."""
    if given:
        return given
    return settings["agent_model"] if kind == settings["agent_kind"] else ""


def notes_dir() -> Path:
    return Path(settings["notes_dir"]).expanduser() if settings["notes_dir"] else data_dir() / "repos"


PROMPTS = Path(__file__).resolve().parent.parent / "prompts"


def prompt(name, **values) -> str:
    """prompts/<name>.md, outer blank lines trimmed, with its $placeholders filled once with data (never re-read
    as template). A missing file or placeholder raises, so nothing is sent with part of its instructions."""
    return string.Template((PROMPTS / f"{name}.md").read_text().strip("\n")).substitute(values)


def workflow_path() -> Path:
    if settings["workflow_prompt_file"]:
        return Path(settings["workflow_prompt_file"]).expanduser()
    return PROMPTS / "builder-workflow.md"


def workflow_text() -> str:
    return workflow_path().read_text().strip()


def production_note(repo):
    """This repository's production note from the notes directory (or the line that says there is none), then the
    rule for the pull request's activation handoff."""
    path = notes_dir() / (repo.replace("/", "__") + ".md")
    note = path.read_text().strip() if path.is_file() else prompt("no-production-note")
    return note + "\n\n" + prompt("activation-handoff")


def hermes_bin() -> str:  # call AFTER core.prepare_env() so PATH is extended
    return shutil.which("hermes") or str(Path.home() / ".local/bin/hermes")
