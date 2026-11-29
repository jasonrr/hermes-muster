"""adhoc: the ad-hoc route. An ad-hoc herdr coding run gets a subscribed ledger card before it launches. Its waits, its
session end and a turn end with a finished pull request become verified kanban events that ping the
human and wake the agent.

  launch --cwd <clone> --branch <type>/<name> --title <t> --brief <file> [--base <branch>] [--model m] [--role coder|debugger] [--verify <command>] [--agent claude|codex|pi|omp]
      [--plan <file> | --design <file>]   a pipeline run instead of a brief (muster.pipeline)
      (--base defaults to the repos entry's @base, else origin's default branch, else main)
      the ledger card (key run:<repo>:<branch>), then <data dir>/runs/<card>/run.json, then the
      notify+wake subscription, then launcher.ensure: a trusted herdr worktree, an agent pane (its own
      --settings carry the hooks) started with no task, then its brief as the first prompt (brief.md
      keeps a copy for audit; run.json's "launch" is the resumable record)
  recover <card> [--resend] [--adopt]   resume a failed launch where its record stops
  hook --card <card> <event>            the pane's hooks: save the event to the run's outbox, then deliver it
  flush                                 cron, every minute: deliver or ack every saved event; find missed hooks

A turn end is not success. `stop` completes the ledger only when exactly one open or merged,
non-draft pull request from the run's branch into its base has the worktree's HEAD as its head and
no tracked file is changed; otherwise it pages no one, because a turn also ends while background
work runs. The human is paged when the agent asks (a permission prompt or AskUserQuestion, as in
events), when its session ends unfinished, and when herdr shows it idle for IDLE_AFTER with no
finished pull request (the flush). Unknown (a failed gh, git or hermes call) moves nothing: the event
stays in outbox/ and the next hook or flush tries it again. A delivered event is kept in sent/ until
every notify+wake subscription of the card it moved has pinged the human and claimed the wake past
that card's newest blocked or completed event. The claim is the gateway's, before the wake runs: it
proves the human was told, not that the agent's turn ran.

A role run (--role) is walled by its contract (muster.roles). Its hooks only save events; the flush runs
finish(): a coder's verify command inside the wall, then muster's own commit, push and pull request
(muster.publish); a debugger's two report files. The role itself never holds a login.

Its saved events are delivered by muster.runs, which calls deliver() and reconcile() here.
"""

import contextlib
import fcntl
import json
import re
import shlex
import shutil
import sys
import time
from pathlib import Path

from . import bridge, claude, codex, config, core, decisions, events, hosts, launcher, progress, publish, roles, runs, sandbox

IDLE_AFTER = 10 * 60
BRANCH = re.compile(r"(feat|fix|chore|deps)/[a-z0-9][a-z0-9._-]*")
ORIGIN = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
DESIGN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.md")


def verify(run):
    """(pull request, None) when the run's pull request is its finished result, else (None, why).

    Raises CommandError when git or gh cannot answer: unknown is never success.
    """
    tree = run["worktree"]
    # A role worktree is asked through the git directory recorded at launch, never through its own .git file.
    git = publish.git_of(run) if run.get("role") else ["git", "-C", tree]
    head = core.run([*git, "rev-parse", "HEAD"]).strip()
    dirty = core.run([*git, "status", "--porcelain", "--untracked-files=no"]).strip()
    prs = [pr for pr in json.loads(core.run(
        ["gh", "pr", "list", "-R", run["repo"], "--head", run["branch"], "--state", "all",
         "--json", "url,state,headRefOid,baseRefName,isDraft"])) if pr["state"] in ("OPEN", "MERGED")]
    if len(prs) != 1:
        return None, ("there is no open pull request yet" if not prs
                      else f"{len(prs)} pull requests are open from this branch")
    pr = prs[0]
    if pr["baseRefName"] != run["base"]:
        return None, f"{pr['url']} targets {pr['baseRefName']}, not {run['base']}"
    if pr["isDraft"]:
        return None, f"{pr['url']} is still a draft"
    if pr["headRefOid"] != head:
        return None, f"the newest commits are not pushed to {pr['url']}"
    if dirty:
        return None, "some changes are not committed"
    return pr, None


def complete(run, pr):
    card = run["card"]
    if events.status(card) != "done":
        # One line (the board keeps a completion's first summary line only), stating only what gh said.
        # Provenance stays on the card's links comment and in run.json.
        summary = (f"Merged: {pr['url']} (not checked live)" if pr["state"] == "MERGED"
                   else progress.opened(pr["url"]))
        if pr["state"] != "MERGED":  # no ping: the status message says the review started (as events.move done)
            core.switch_mode(card, "notify+wake", "wake")
        core.kanban("complete", card, "--summary", summary)
        events.expect(card, "done", "complete")
    events.close_wait(runs.run_dir(card), "complete")
    if pr["state"] != "MERGED":  # merged is no longer waiting for a review
        progress.touch(card, "review", pr["url"])
    return card


def clear_dead_claim(directory):
    """An empty wait marker is a claim whose creator died before recording its card. Under the run
    lock no other hook can be mid-create, so clear it; the entry's fixed key finds that card."""
    path = directory / core.WAIT_KIND
    if path.is_file() and not path.read_text().strip():
        path.unlink()


def deliver(run, entry):
    """One saved event's kanban moves, each read back. Returns the card whose notifier event must be
    acked, or None when the move raised none. Safe to repeat: every move reads state first."""
    card, event, directory = run["card"], entry["event"], runs.run_dir(run["card"])
    ledger = events.status(card)
    if ledger == "archived":
        return None
    if run.get("pipeline") and ledger != "done" and event in ("stop", "idle", "session-end"):
        return None  # the flush advances a pipeline run (pipeline.advance)
    if event == "proposal":
        events.post_proposal(card, entry["proposal"])
        return None  # a comment is no notifier event: nothing to ack
    if event == "design":
        events.review(card, entry["proposal"], run.get("title"))
        return None  # wake only: Hermes retries the wake itself, and there is no ping to ack
    if event == "prompt":
        if not run.get("pipeline"):  # a pipeline owns its wait card (pipeline.page, answered)
            events.close_wait(directory, event)
        return None
    clear_dead_claim(directory)
    if event == "notification":
        events.open_wait(directory, run, entry["detail"], entry["key"], entry.get("ask"),
                          entry.get("proposal"), entry.get("bridged", False))
        card = runs.wait_card(directory)
        # A wait muster pages itself has no subscription, so no notifier event to ack.
        return card if card and json.loads(core.kanban("notify-list", card, "--json")) else None
    role = run.get("role")
    if ledger == "done":
        if role:
            # A coder's revision after a send-back is published the same way, then re-reviewed as any run's.
            result, why = finish(run)
            if not result or "report" in result:
                return card
        # A late hook, or a redelivery after a kill: its completion still needs its ack. After a delivered
        # send-back a verified revision is a new review card, and that card is the one to ack.
        review, why = decisions.rereview(card, run)
        if why:
            runs.log(f"{card} {event}: no re-review yet: {why}")  # a Stop with a dirty tree is normal mid-work
        return review or card
    pr, why = finish(run) if role else verify(run)
    if pr:
        return complete_report(run, pr) if "report" in pr else complete(run, pr)
    if event == "stop":
        return None  # a turn end is not success, and not a wait: the flush pages if it stays idle
    if event == "idle":
        events.open_wait(directory, run, f"{entry['detail']} and is not finished: {why}.", entry["key"])
        return runs.wait_card(directory)
    # session-end: the agent is gone without a finished pull request.
    events.close_wait(directory, event)
    if ledger == "ready":
        core.switch_mode(card, "wake", "notify+wake")  # a completion that switched it, then failed: this block pings
        core.kanban("block", "--kind", "needs_input", card,
                    f"The agent's session ended without a finished pull request: {why}.")
        events.expect(card, "blocked", event)
    return card


def reconcile(run):
    """The backstop for a hook that never ran, and the page for an agent that stopped unfinished.

    Only while the ledger is ready, nothing is queued and no wait card is open but one runs.host_block opened. The
    host shows the pane's agent: gone -> session-end; blocked -> runs.host_block; newly idle -> stop (completes it
    if its pull request is finished, else silent); idle and unchanged for IDLE_AFTER -> idle (pages).
    """
    card, directory = run["card"], runs.run_dir(run["card"])
    if not run.get("launched") or runs.owned(card):
        return
    if (directory / core.WAIT_KIND).exists() and not run.get("host_blocked"):  # a hook's wait: the hook closes it
        return
    if events.status(card) != "ready":
        return
    agent = hosts.of(run.get("launch")).agent(run["pane"])  # a host failure raises: unknown, try at the next flush
    if agent is None:
        runs.enqueue(card, "session-end", "the pane's agent is gone")
        return
    kind = core.kind_of(run.get("launch"))
    if agent.get("agent") != kind:
        runs.enqueue(card, "session-end", f"the pane runs {agent.get('agent')}, not {kind}")
        return
    state, idle_file = agent.get("agent_status"), directory / "idle.json"
    if state == "blocked" or run.get("host_blocked"):
        idle_file.unlink(missing_ok=True)

        def flag(on):
            with launcher.launch_lock(directory):  # a recover saves run.json under it
                core.save_json(directory / "run.json", {**runs.load(card), "host_blocked": on})
        runs.host_block(card, directory, agent, run.get("host_blocked"), flag)
        return
    if state not in launcher.READY:
        idle_file.unlink(missing_ok=True)
        return
    # herdr keeps no idle-since time: the first flush that sees this state change starts the clock.
    try:
        idle = json.loads(idle_file.read_text()) if idle_file.is_file() else {}
    except ValueError:  # cut short by a crash: restart the clock
        idle = {}
    if not isinstance(idle, dict):
        idle = {}
    if idle.get("seq") != agent.get("state_change_seq"):
        core.save_json(idle_file, {"seq": agent.get("state_change_seq"), "since": int(time.time())})
        runs.enqueue(card, "stop", "the agent is idle")
    elif time.time() - idle["since"] >= IDLE_AFTER and not idle.get("paged"):
        runs.enqueue(card, "idle", f"The agent has been idle for {IDLE_AFTER // 60} minutes")
        core.save_json(idle_file, {**idle, "paged": True})  # after: a crash between the two pages twice, not never


def footer(run):
    return "\n" + config.prompt("ad-hoc-run", card=run["card"], repo=run["repo"], branch=run["branch"],
                                base=run["base"], workflow=config.workflow_text(),
                                production=config.production_note(run["repo"]),
                                setup=config.prompt("dependency-setup"),
                                ask=core.ask_text(core.kind_of(run.get("launch")),
                                                  f"{config.muster_cli()} hook --card {run['card']}")) + "\n"


def role_env(card, kind="claude"):
    """A role pane's env pairs: no gh login at all (muster publishes), git blind to the unreadable home (its config
    and its ignore file, $XDG_CONFIG_HOME/git/ignore), caches in the run's own folder, and env.sh (role_prepare)
    sourced by Claude Code before each Bash command. For Codex also TMPDIR, inside the run's cache (the macOS default
    is outside the wall, and xcrun and clang need one, measured 2026-11-29), and CODEX_HOME, so the Codex the clean
    pane starts reads the config whose MCP servers muster turned off (codex.mcp_ids)."""
    cache = runs.run_dir(card) / "cache"
    pairs = [p for p in launcher.pane_env() if not p.startswith(("GH_CONFIG_DIR=", "GH_TOKEN=", "GITHUB_TOKEN="))]
    own = [f"TMPDIR={cache / 'tmp'}", f"CODEX_HOME={codex.home()}"] if kind == "codex" else []
    return [*pairs, "GH_TOKEN=", "GITHUB_TOKEN=", "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1",
            f"XDG_CACHE_HOME={cache}", f"XDG_CONFIG_HOME={cache / 'config'}", f"npm_config_cache={cache / 'npm'}",
            f"CLAUDE_ENV_FILE={runs.run_dir(card) / 'env.sh'}", *own]


def role_prepare(run, path, git_dir):
    """A role run's files before its agent starts; returns its resolved contract. Safe to repeat.

    Where git lives is recorded on the first call, before the agent has run, and never read from the worktree
    again: muster's own git commands on this worktree use the record (publish.git_of), not the worktree's .git file.
    The repo's role_prepare command and the list of what is untracked run once, marked by `prepared`: a later run
    would execute what the agent wrote, with a network.
    """
    directory = runs.run_dir(run["card"])
    pointer = Path(path) / ".git"
    run.setdefault("tree_git_dir", str(git_dir))
    run.setdefault("git_dir", str(roles.common_git_dir(run["tree_git_dir"])))
    run.setdefault("git_pointer", pointer.read_text() if pointer.is_file() else "")
    contract = roles.resolve(run)
    for name in ("cache", "scratch", "cache/tmp"):
        (directory / name).mkdir(parents=True, exist_ok=True)
    # The role's shell commands find the worktree's tools first, as the verify command does (sandbox.env). Through
    # Claude Code's CLAUDE_ENV_FILE, not the pane's PATH: that would let a repo's node_modules/.bin/claude replace
    # Claude itself, outside the wall. Muster's folder: the role cannot change it.
    tools = ":".join(f"{path}/{tool}" for tool in sandbox.TOOLS)
    (directory / "env.sh").write_text(f'export PATH={shlex.quote(tools)}:"$PATH"\n')
    if not (directory / "prepared").exists():
        command = roles.prepare_command(run["repo"]) or ""
        if command:
            sandbox.run(command, path, {**contract, "writes": [str(path), str(directory / "cache")],
                                        "locked": [f"{path}/.git"],
                                        "network": list(config.settings["role_prepare_domains"])}, directory, "prepare")
        # What is untracked before the agent starts (a .venv, node_modules) is never published (publish.stage).
        listed = sandbox.run("git status --porcelain -z --untracked-files=normal", path, contract, directory, "untracked")
        core.save_json(directory / "untracked.json", publish.untracked(listed))
        (directory / "prepared").write_text(command)
    return contract


# What a role prompt says about the agent's own tools: Claude Code's words, or plain ones for a kind without them.
ROLE_WORDS = {True: {"no_edit": ", and you have no Edit tool", "writer": "The Write tool and shell commands",
                     "with_write": " with the Write tool"},
              False: {"no_edit": "", "writer": "File edits and shell commands", "with_write": ""}}


def role_footer(run, contract):
    directory = runs.run_dir(run["card"])
    claude_kind = core.kind_of(run.get("launch")) == "claude"
    work = directory / ("cache" if contract["prompt"] == "role-coder" else "scratch")
    # Claude Code's command check refuses some shell lines even inside the wall (design point 7); another kind's shell
    # puts the worktree's tools first on no PATH muster controls (measured 2026-11-29), so it is told to use their paths.
    check = "\n" + (config.prompt("role-command-check", work=work) if claude_kind else config.prompt("role-tool-paths"))
    return "\n" + config.prompt(contract["prompt"], card=run["card"], repo=run["repo"], branch=run["branch"],
                                base=run["base"], cache=directory / "cache", scratch=directory / "scratch",
                                verify=run.get("verify") or "", command_check=check, **ROLE_WORDS[claude_kind]) + "\n"


def said(text, limit=300):
    """Agent-written text on its way to a person: one line, whitespace collapsed, capped."""
    return " ".join(str(text).split())[:limit]


def last_line(error):
    return said((str(error).strip().splitlines() or ["no output"])[-1])


def blocked_reason(contract):
    """The first line of the role's blocked note ("(no reason given)" when empty), or None without one. Never
    through a symlink: muster can read what the role cannot, and this text reaches a chat."""
    blocked = Path(contract["blocked"])
    if not blocked.is_file() or blocked.is_symlink():
        return None
    with open(blocked, errors="replace") as note:
        lines = note.read(4096).strip().splitlines()
    return said(lines[0]) if lines else "(no reason given)"  # an empty note is still a block


def finish(run):
    """A role run's end check: (result, None) once its contract's `done` holds, else (None, why).

    report: every output exists and is not empty; result is {"report": <the first output>}.
    verify: stage what the role changed, run the run's verify command inside the role's own wall, then publish
    (commit, push, pull request) and check the pull request as any run's (verify).

    What will not fix itself is a why (the event is delivered, the idle page tells the human). Only git or gh not
    answering before the verify command raises, as verify does: unknown is never success, and the flush retries.
    """
    contract = roles.resolve(run)
    reason = blocked_reason(contract)
    if reason is not None:
        return None, f"the {run['role']} is blocked: {reason}"
    if contract["done"] == "report":
        missing = []
        for path in map(Path, contract["outputs"]):
            if path.is_symlink() or not path.is_file() or not path.open(errors="replace").read(4096).strip():
                missing.append(path.name)
        if missing:
            return None, f"not written yet: {', '.join(missing)}"
        return {"report": contract["outputs"][0]}, None
    try:
        publish.guard(run)  # before any git command of muster's own runs on this worktree
        publish.refuse_merged(run)
        publish.stage(run)  # before the verify command: what the check writes is not published
    except core.LaunchError as error:
        return None, said(error)  # it can name a path the role made
    try:
        sandbox.run(run["verify"], run["worktree"], contract, runs.run_dir(run["card"]), "verify")
    except (core.CommandError, OSError) as error:
        publish.exclude_untracked(run)
        return None, f"the verify command failed: {last_line(error)}"
    publish.exclude_untracked(run)  # what the check wrote stays out of this commit and any later one
    try:
        publish.publish(run)
    except core.LaunchError as error:  # nothing to publish
        return None, str(error)
    except core.CommandError as error:  # a refused push will be refused again in a minute: tell the human instead
        return None, f"publishing failed: {last_line(error)}"
    return verify(run)


def complete_report(run, result):
    """A run that ends in a report, not a pull request: the card completes with the report's path, and pings."""
    card = run["card"]
    if events.status(card) != "done":
        core.kanban("complete", card, "--summary", f"Root cause written: {result['report']} "
                                                   f"(the agent wrote repro.sh: read it before you run it)")
        events.expect(card, "done", "complete")
    events.close_wait(runs.run_dir(card), "complete")
    return card


def relaunch(run, prepare_text):
    """Every launch step after the card and its subscription, safe to repeat: the run with its pane."""
    card, directory = run["card"], runs.run_dir(run["card"])
    hook = [*core.hook_cmd(), "--card", card]

    def save(rec):
        run["launch"] = rec
        run.update(workspace=rec["workspace"], worktree=rec["path"], pane=rec["pane"])
        core.save_json(directory / "run.json", run)

    def prepare(rec, git_dir):
        run.update(workspace=rec["workspace"], worktree=rec["path"], pane=rec["pane"])
        contract = role_prepare(run, rec["path"], git_dir) if run.get("role") else None
        prompt = prepare_text.rstrip() + "\n" + (role_footer(run, contract) if contract else footer(run))
        (directory / "brief.md").write_text(prompt)  # the audit copy of what the agent was told
        core.adapter(core.kind_of(rec)).write(hook, rec["settings"], contract, cwd=rec["path"])
        return prompt

    def known(git_dir):
        """A run record from before launch records names its own worktree: that checkout is this run's."""
        old = run.get("worktree")
        if old and Path(old).is_dir() and launcher.owner_of(old)[0] == Path(git_dir):
            return f"run {card}"
        return None

    run["state"] = launcher.ensure(run["launch"], save, directory, prepare, known, hook=hook)
    run["launched"] = True
    save(run["launch"])
    # The pane runs now: a failed comment must not block it. run.json holds the same links.
    try:
        core.kanban("comment", card, f"{core.LINKS_PREFIX} " + json.dumps(
            {**{k: run[k] for k in ("card", "repo", "branch", "pane", "workspace", "worktree")},
             "host": run["launch"].get("host") or "herdr"}))
    except runs.ERRORS as error:
        runs.log(f"{card} launch: links comment failed: {error}")
    return run


def launch_run(clone, branch, title, brief, base=None, model=None, role=None, verify=None, plan=None, design=None,
               agent=None):
    """Register the run (card, run.json, subscription), then open its pane. Returns run.json's content.

    plan: a plan file run as a pipeline (muster.pipeline) instead of a brief: a walled coder, the plan's first task.
    design: an approved design a walled planner turns into the plan first; then as plan.
    Raises LaunchError. After the card exists, a failed step blocks it, which pings the human and wakes the agent.
    """
    from . import pipeline  # lazy: pipeline imports adhoc at module level

    clone = Path(clone).expanduser().resolve()
    if not BRANCH.fullmatch(branch):
        raise core.LaunchError(f"branch {branch!r} is not <feat|fix|chore|deps>/<name>")
    if not title.strip():
        raise core.LaunchError("the title is empty")
    if role == "reviewer":
        raise core.LaunchError("--role reviewer runs only inside a pipeline (--plan)")
    if role == "planner":
        raise core.LaunchError("--role planner runs only inside a pipeline (--design)")
    kind = agent or config.settings["agent_kind"]
    if (role or plan or design) and kind not in ("claude", "codex"):  # pi's and omp's walls land in PR 3
        raise core.LaunchError(f"--role, --plan and --design run on claude and codex only for now; this run's agent is "
                               f"{kind} (the agent_kind setting, or --agent claude for this run)")
    if plan:
        plan_text = (clone / Path(plan).expanduser()).read_text()
        tasks = pipeline.parse(plan_text)  # a refused plan creates nothing
        role, verify, model = "coder", tasks[0]["verify"], tasks[0]["model"]
    elif design:
        design_name, design_text = read_design(clone, design)
        tasks, role, verify, model = [], "coder", "true", "opus"  # verify: unused until the plan names one
    if role:
        contract = roles.get(role)  # raises before any card, like a bad branch
        if contract["done"] == "verify" and not (verify or "").strip():
            raise core.LaunchError(f"--role {role} needs --verify: the command that must pass before muster publishes")
        if contract["done"] != "verify" and verify:
            raise core.LaunchError(f"--role {role} takes no --verify")
        if not shutil.which(config.settings["srt_bin"]):
            raise core.LaunchError(f"--role needs the sandbox runtime: {config.settings['srt_bin']} is not on PATH "
                                   f"(docs/setup.md#roles)")
    elif verify:
        raise core.LaunchError("--verify needs --role")
    text = (pipeline.coder_brief(tasks[0]) if plan else pipeline.planner_brief(design_name) if design
            else Path(brief).read_text())
    if not text.strip():
        raise core.LaunchError(f"the brief {brief} is empty")
    origin = core.run(["git", "-C", str(clone), "remote", "get-url", "origin"]).strip()
    match = ORIGIN.search(origin)
    if not match:
        raise core.LaunchError(f"{clone}: origin {origin} is not a GitHub repository")
    repo = match.group(1)
    configured = next((b for slug, (_, _, b) in config.repos().items() if slug.lower() == repo.lower()), None)
    base, why = launcher.base_of(clone, base or configured)
    chosen = config.model_for(kind, model)
    if role:  # every tier this run can reach, mapped now: a missing one refuses before any card or worktree
        reach = {chosen}
        if plan or design:  # branch fix and standby coder: sonnet; reviewers: reviewer_model; a planner's plan: any tier
            reach |= {"sonnet", roles.reviewer_model(repo), *(t["model"] for t in tasks), *(config.TIERS if design else ())}
        for each in reach:
            roles.tier(kind, each)
        chosen = roles.tier(kind, chosen)
    if role and kind == "codex":  # codex.write refuses both again before each start; here before any card or worktree
        codex.mcp_ids()  # raises on a Codex config that does not parse
        try:
            core.run(["git", "-C", str(clone), "cat-file", "-e", f"origin/{base}:.codex"])
        except core.CommandError:
            pass
        else:  # the untrusted-folder alternative: issue #119
            raise core.LaunchError(f".codex is on origin/{base}: a Codex role cannot be walled in a repository that "
                                   f"ships Codex settings (they can widen the wall). Run this role with --agent claude")
    if design:  # the worktree is cut from the base: the planner would read the base's copy
        try:
            published = core.run(["git", "-C", str(clone), "show", f"origin/{base}:docs/decisions/{design_name}"])
        except core.CommandError:
            published = None  # not on the base yet: muster's first commit carries it
        if published is not None and published != design_text:
            raise core.LaunchError(f"docs/decisions/{design_name} on origin/{base} differs from the file given: "
                                   f"push the approved version first")
        try:  # a plan of that name already there: the planner's file would collide with it
            core.run(["git", "-C", str(clone), "cat-file", "-e", f"origin/{base}:docs/plans/{design_name}"])
        except core.CommandError:
            pass
        else:
            raise core.LaunchError(f"docs/plans/{design_name} is already on origin/{base}: use --plan with it")
    # Every input is checked before the card: the plan refuses a bad branch or agent name.
    name = launcher.agent_name("run", f"{repo.split('/', 1)[1]}-{branch.split('/', 1)[1]}")  # one branch, two repos
    rec = launcher.plan(None, repo, clone, branch, base, title[:40], name,
                        chosen, "", "run", launcher.pane_env(), kind=kind)
    if why:
        launcher.note(rec, why)
    runs.runs_dir().mkdir(parents=True, exist_ok=True)
    with open(runs.runs_dir() / "launch.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # hermes' idempotency check is not atomic
        before = int(time.time())
        task = json.loads(core.kanban(
            "create", "--body", f"ad-hoc run {repo} {branch}\n{core.PROVENANCE}",
            "--idempotency-key", f"run:{repo}:{branch}", "--created-by", core.CREATED_BY, "--json", "--", title))
        card, directory = task["id"], runs.run_dir(task["id"])
        # A card made before this call, or in the same second by a launch that already registered it.
        if task["created_at"] < before or (directory / "run.json").exists():
            raise core.LaunchError(f"{repo} {branch} already has run {card} ({task.get('status')}); "
                                   f"use a new branch, or `{config.muster_name()} recover {card}`")
        rec.update(owner=card, settings=str(directory / "settings.json"))
        run = {"card": card, "repo": repo, "clone": str(clone), "branch": branch, "base": base, "title": title,
               "launch": rec}
        if role:
            rec.update(tools=list(roles.get(role)["tools"]), env=role_env(card, kind))
            run.update(role=role, verify=verify)
        if plan or design:  # before run.json, the commit point: a pipeline run never exists without its state
            run["pipeline"] = True
            pipeline.save(card, pipeline.new_state(tasks, design=design_name if design else None))
            if plan:
                (directory / "plan.md").write_text(plan_text)  # audit copy
            else:
                (directory / "design.md").write_text(design_text)  # what pipeline.place_design writes to the worktree
        core.save_json(directory / "run.json", run)
        (directory / "caller-brief.md").write_text(text)  # what a recover rebuilds the brief from
    step = "subscribe"
    try:
        with launcher.launch_lock(directory):
            launcher.topic(card, repo, title, branch=branch)  # never raises; the subscription names the topic
            core.subscribe(card, card)
            step = "launch"
            if plan or design:
                pipeline.begin(run, pipeline.load(card))
                run = runs.load(card)
            else:
                run = relaunch(run, text)
    except BaseException as error:  # a killed launch (Ctrl-C, a caller's timeout) still blocks its card
        step = run["launch"].get("phase") or step if step == "launch" else step
        reason = f"launch failed at {step}: {' '.join(str(error).split()) or type(error).__name__}"
        try:
            launcher.report_failure(card, step, error)
        except runs.ERRORS as block_error:
            reason += f"; could not block {card}: {' '.join(str(block_error).split())}"
        if not isinstance(error, runs.ERRORS):
            raise
        raise core.LaunchError(reason) from None
    return run


def read_design(clone, design):
    """(file name, text) of a design file, or LaunchError: checked before any card."""
    from . import pipeline  # lazy: pipeline imports adhoc at module level

    source = clone / Path(design).expanduser()
    if not DESIGN_NAME.fullmatch(source.name):
        raise core.LaunchError("the design's file name must be plain and end in .md")
    try:
        text = source.read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise core.LaunchError(f"the design {design} cannot be read: {error}") from None
    if not text.strip():
        raise core.LaunchError(f"the design {design} is empty")
    if len(text.encode()) > pipeline.PLAN_MAX:
        raise core.LaunchError(f"the design {design} is over 256 KB")
    return source.name, text


def launch(args):
    plan, design = getattr(args, "plan", None), getattr(args, "design", None)
    given = "--plan" if plan else "--design" if design else None
    why = ("give one of --brief, --plan or --design" if len([x for x in (args.brief, plan, design) if x]) != 1
           else f"{given} takes no --role, --verify or --model: the plan names them"
           if given and (getattr(args, "role", None) or getattr(args, "verify", None) or args.model) else None)
    if why:
        print(f"muster launch: {why}", file=sys.stderr)
        return 1
    core.prepare_env()
    config.require()
    try:
        run = launch_run(args.cwd, args.branch, args.title, args.brief, args.base,
                         args.model, getattr(args, "role", None), getattr(args, "verify", None), plan, design,
                         getattr(args, "agent", None))
    except runs.ERRORS as error:
        print(f"muster launch: {' '.join(str(error).split())}", file=sys.stderr)
        return 1
    print(json.dumps(run))
    return 0


def caller_brief(directory):
    """The caller's own brief: saved at launch, or for an older run the audit copy without its footer."""
    if (directory / "caller-brief.md").is_file():
        return (directory / "caller-brief.md").read_text()
    return (directory / "brief.md").read_text().split("\n## This run: ", 1)[0]


def recover(card, resend=False, adopt=False):
    """Resume a failed launch of one run. 0 once its brief is delivered; the reason on stderr otherwise."""
    directory = runs.run_dir(card)
    if not (directory / "run.json").is_file():
        print(f"recover {card}: no run {directory}", file=sys.stderr)
        return 1
    step = "record"
    try:
        with launcher.launch_lock(directory):
            run = runs.load(card)
            step = "card"
            status = launcher.recoverable(card)
            if run.get("pipeline"):
                from . import pipeline  # lazy: pipeline imports adhoc at module level

                step = "launch"  # a launch that failed before its first session: launched is false, the flush waits
                pipeline.begin(run, pipeline.load(card))
                state = pipeline.load(card)
                for rec in state["sessions"]:  # launcher.ensure reads these keys, as for any run
                    if (rec.get("prompt") or {}).get("state") not in hosts.DELIVERED:
                        rec["resend"] = rec.get("resend", False) or resend
                        rec["adopt"] = rec.get("adopt", False) or adopt
                pipeline.ensure_sessions(run, state)
                run["launched"] = True  # a crash between "prompt delivered" and this save left nothing to advance it
                core.save_json(directory / "run.json", run)
                if status == "blocked":
                    core.kanban("unblock", card)
                print(json.dumps({"card": card, "state": "resumed; the flush advances the pipeline"}))
                return 0
            if "launch" not in run:
                # A run from before launch records: what it delivered is not recorded. Only a person may
                # adopt it, and a live agent in its pane then counts as an unknown delivery. Such a run was
                # named before names carried the repo.
                if not adopt:
                    raise launcher.LaunchFailure("refused", f"run {card} predates launch records. Check its "
                                                        f"worktree and pane, then recover with --adopt")
                plan = launcher.plan(card, run["repo"], run["clone"], run["branch"], run["base"], run["title"][:40],
                                 launcher.agent_name("run", run["branch"].split("/", 1)[1]), config.model_for("claude"),
                                 directory / "settings.json", "run", launcher.pane_env(), kind="claude")
                plan["host"] = "herdr"  # a run from before launch records lives in herdr, whatever the setting says now
                plan["path"] = plan["planned"] = hosts.get("herdr").worktree_path(run["clone"], run["branch"])
                live = hosts.of(plan).agent(run["pane"]) if run.get("pane") else None
                plan.update(workspace=run.get("workspace"), pane=run.get("pane") if live else None,
                            prompt={"state": "unknown", "at": None, "seq": None} if live else None)
                run["launch"] = plan
            step = "pull requests"
            prs = launcher.pull_requests(run["repo"], run["branch"])
            if prs:
                raise launcher.LaunchFailure("refused", f"{prs[0]} is already open or merged from {run['branch']}; "
                                                    f"nothing to relaunch")
            # The recorded env pairs were fixed at launch; the hermes homes may have moved since.
            run["launch"]["env"] = role_env(card, core.kind_of(run["launch"])) if run.get("role") else launcher.pane_env()
            if resend:
                run["launch"]["resend"] = True
            if adopt:
                run["launch"]["adopt"] = True
            step = "launch"
            text = caller_brief(directory)
            run = relaunch(run, text)
            if status == "blocked":
                core.kanban("unblock", card)  # once: recover never blocks again (report_failure)
    except runs.ERRORS as error:
        if step == "launch":
            step = run["launch"].get("phase") or step
        print(f"recover {card}: failed at {step}: {' '.join(str(error).split())}", file=sys.stderr)
        if step not in ("record", "card") and getattr(error, "kind", None) != "busy":
            with contextlib.suppress(*runs.ERRORS):
                launcher.report_failure(card, step, error)
        return 1
    print(json.dumps({k: run.get(k) for k in ("card", "pane", "worktree", "state")}))
    return 0


def hook(args):
    """A hook of the run's pane. Never fails the agent; prints only a denied approval request's decision."""
    card, event = args.card, args.event
    if event == "done":  # an ad-hoc run finishes by its pull request; reading stdin here would hang
        print("done: an ad-hoc run is finished by its pull request, nothing to report", file=sys.stderr)
        return 1
    if event == "propose":  # run by the agent from its shell: no hook payload on stdin
        if not (runs.run_dir(card) / "run.json").is_file():
            print(f"propose card {card}: no run {card}", file=sys.stderr)
            return 1
        core.prepare_env()
        return events.propose(card, args.url)
    try:
        payload = claude.payload(event, sys.stdin.read())
        if claude.ignore(event, payload):
            return 0  # /clear ends a session, but the agent keeps working in the same pane
        if claude.asked_by_shell(event, payload) and not core.adapter(core.kind_of(runs.load(card).get("launch"))).DIALOG:
            return 0  # the agent's own ask command finished: no answer, its wait card stays open
        progress.hooked(card, event, payload)  # the status message's evidence; never raises
        if event == "permission":  # before the gate and the outbox: it waits, and prints only a decision
            core.prepare_env()
            return bridge.wait(runs.run_dir(card), runs.load(card), payload)
        if event == "prompt":
            try:  # before the early return: the pane may have ended a dialog muster still holds open
                bridge.settle(card, payload)
            except Exception as error:  # noqa: BLE001 - a hook never fails the agent
                runs.log(f"{card} hook settle: {error}")
            launcher.prompt_seen(runs.run_dir(card), payload)  # the launch's evidence that its brief arrived
        if event == "prompt" and not (runs.run_dir(card) / core.WAIT_KIND).exists() and not runs.pending(card):
            return 0  # every PostToolUse lands here: nothing open, nothing queued, nothing to do
        core.prepare_env()
        try:
            pin, why = events.gate(card, runs.run_dir(card), event, payload,
                                   f"{config.muster_cli()} hook --card {card} propose <file>")
        except Exception as error:  # noqa: BLE001 - fail closed, and say why
            pin, why = None, f"muster could not check this approval request: {' '.join(str(error).split())}"
        if why:
            runs.log(f"{card} hook {event}: approval request denied: {why}")
            return events.deny(why)
        if event == "notification" and claude.ask(payload) is not None:
            with contextlib.suppress(OSError):
                bridge.write_pin(runs.run_dir(card), pin)  # the bridge's request for this question carries it
        queued = runs.pending(card)
        if not (event == "prompt" and queued and queued[-1].name.endswith("-prompt.json")):
            try:
                events.enqueue(card, event, claude.detail(payload), payload, pin)  # one queued prompt is enough
            except Exception as error:
                if not pin:
                    raise
                why = events.unsaved(pin, error)  # an unsaved approval dialog would be one no card tracks
                runs.log(f"{card} hook {event}: approval request denied: {why}")
                return events.deny(why)
        if runs.load(card).get("role"):
            return 0  # saved, not delivered: the finish runs the verify command, which no 30 s hook can wait for
        runs.drain(card)
    except Exception as error:  # a hook must never crash the agent; the flush retries what was saved
        with contextlib.suppress(Exception):
            runs.log(f"{card} hook {event}: {error}")
    return 0
