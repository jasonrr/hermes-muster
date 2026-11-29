"""runs: an ad-hoc run's hooks become verified, saved, acked kanban events; a turn end is not success."""

import argparse
import fcntl
import hashlib
import io
import json
import time

import pytest

import muster.adhoc as adhoc
import muster.claude as claude
import muster.config as config
import muster.core as core
import muster.hosts as hosts
import muster.intake as intake
import muster.launcher as launcher
import muster.progress as progress
import muster.runs as runs
from tests.fake_herdr import World

CARD = "t_run1"
RUN = {"card": CARD, "repo": "o/r", "clone": "/clone", "branch": "fix/x", "base": "main", "title": "T",
       "workspace": "w_1", "worktree": "/wt", "pane": "w_1:p2", "launched": True}
PR = {"url": "https://github.com/o/r/pull/7", "state": "OPEN", "headRefOid": "abc", "baseRefName": "main",
      "isDraft": False}


@pytest.fixture
def board(tmp_path, monkeypatch):
    """hermes, git, gh and herdr as the run sees them; hermes moves follow tests/test_kanban_contract.py."""
    state = {"cards": {}, "blocks": {}, "keys": {}, "calls": [], "fail": {}, "down": False, "mode": "notify+wake", "modes": {}, "events": {},
             "seq": 0, "cursor": 0, "head": "abc", "dirty": "", "prs": [], "gh_fail": 0, "agent": "working", "agent_seq": 1,
             "created_at": {}, "kinds": {}, "comments": {}, "bodies": {}}
    monkeypatch.setattr(runs, "last_event", lambda card: state["events"].get(card, 0))
    monkeypatch.setattr(launcher, "block_kind", lambda card: state["kinds"].get(card))

    def fake_run(argv):
        state["calls"].append(argv)
        if argv[:1] == ["git"]:
            if argv[3:] == ["rev-parse", "HEAD"]:
                return state["head"] + "\n"
            if argv[3:5] == ["status", "--porcelain"]:
                assert "--untracked-files=no" in argv, argv
                return state["dirty"]
            raise AssertionError(argv)
        if argv[:3] == ["gh", "pr", "list"]:
            assert argv[argv.index("--head") + 1] == "fix/x" and argv[argv.index("--state") + 1] == "all"
            assert "state" in argv[argv.index("--json") + 1].split(","), argv
            if state["gh_fail"]:
                state["gh_fail"] -= 1
                raise core.CommandError("gh pr list: exit 1\nHTTP 502")
            return json.dumps(state["prs"])
        if argv[:3] == ["herdr", "agent", "get"]:
            if state["agent"] is None:
                raise core.CommandError('herdr agent get: exit 1\n{"error":{"code":"agent_not_found"}}')
            if state["agent"] == "herdr-down":
                raise core.CommandError("herdr agent get: exit 1\nsocket not found")
            return json.dumps({"result": {"agent": {"agent": "claude", "agent_status": state["agent"],
                                                    "state_change_seq": state["agent_seq"]}}})
        assert argv[:4] == ["hermes", "kanban", "--board", "muster"], argv
        verb, cards = argv[4], state["cards"]
        if state["down"]:
            raise core.CommandError("hermes kanban --board: exit 1\ndatabase is locked")
        if state["fail"].get(verb):
            state["fail"][verb] -= 1
            raise core.CommandError(f"hermes kanban --board: exit 1\n{verb} failed")
        if verb == "show":  # as the real CLI (test_kanban_contract): the body and every comment, whole
            return json.dumps({"task": {"id": argv[5], "status": cards[argv[5]], "body": state["bodies"].get(argv[5])},
                               "comments": [{"author": "default", "body": b} for b in state["comments"].get(argv[5], [])]})
        if verb == "notify-list":
            if cards[argv[5]] == "archived" or state.get("no_subs"):
                return "[]"  # the notifier drops a card's subscriptions on archive
            return json.dumps([{"chat_id": "4242", "user_id": "4242", "chat_type": "dm", "notifier_profile": "default", "platform": "telegram",
                                "delivery_mode": state["modes"].get(argv[5], "notify+wake"),
                                "last_event_id": state["cursor"], "last_ping_event_id": state["cursor"]}])
        if verb == "create":
            key = argv[argv.index("--idempotency-key") + 1]
            # A design review card gets its own series, so the wait cards keep their numbers.
            series = "t_design" if key.startswith("design:") else "t_wait"
            card = state["keys"].setdefault(key, f"{series}{sum(c.startswith(series) for c in state['keys'].values()) + 1}")
            state["created_at"].setdefault(card, int(time.time()))
            cards.setdefault(card, "ready")
            state["bodies"].setdefault(card, argv[argv.index("--body") + 1])
            return json.dumps({"id": card, "status": cards[card], "created_at": state["created_at"][card]})
        if verb == "comment":
            text = argv[-1]  # `comment -- <card> <text>`, or the launch's links comment without "--"
            state["comments"].setdefault(argv[-2], []).append(text)
            return ""
        if verb == "notify-subscribe":
            state["mode"] = state["modes"][argv[5]] = argv[argv.index("--delivery-mode") + 1]
            return ""
        # unblock: only a recover, once, of a launch-failure block (see the contract test)
        assert verb in ("block", "archive", "complete", "unblock"), argv
        card = argv[-2] if verb == "block" else argv[5]  # block ... [--] <card> <reason>
        allowed = {"block": ("ready",), "archive": ("ready", "blocked", "done"), "complete": ("ready", "blocked"),
                   "unblock": ("blocked",)}
        if cards[card] not in allowed[verb]:
            raise core.CommandError(f"hermes kanban --board: exit 1\ncannot {verb} {card}")
        if verb == "block":
            state["blocks"][card] = state["blocks"].get(card, 0) + 1
            state["kinds"][card] = argv[6]
        if verb in ("block", "complete"):
            state["seq"] += 1
            state["events"][card] = state["seq"]
        cards[card] = {"block": "blocked", "archive": "archived", "complete": "done", "unblock": "ready"}[verb]
        return ""
    monkeypatch.setattr(core, "run", fake_run)
    return state


@pytest.fixture
def run1(board):
    core.save_json(runs.run_dir(CARD) / "run.json", RUN)
    board["cards"][CARD] = "ready"
    return runs.run_dir(CARD)


def fire(monkeypatch, event, raw=None, card=CARD, **payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(raw if raw is not None else json.dumps(payload)))
    return adhoc.hook(argparse.Namespace(card=card, event=event, url=None))


def recover(card, resend=False, adopt=False):
    return adhoc.recover(card, resend, adopt)


def calls(state, verb):
    return [c for c in state["calls"] if c[:2] == ["hermes", "kanban"] and c[4] == verb]


def block_text(state, card):
    return next(c[-1] for c in calls(state, "block") if c[-2] == card)


def files(run_dir, box):
    return sorted(p.name for p in (run_dir / box).glob("*.json"))


def test_blocked_an_ask_opens_one_subscribed_wait_card_and_waits_for_the_gateway_ack(board, run1, monkeypatch, capsys):
    assert fire(monkeypatch, "notification", message="Claude needs your permission") == 0
    assert board["cards"] == {CARD: "ready", "t_wait1": "blocked"}
    assert block_text(board, "t_wait1") == "Claude needs your permission"
    assert [c[5] for c in calls(board, "notify-subscribe")] == ["t_wait1"]
    body = calls(board, "create")[0]
    assert "| branch fix/x |" in body[body.index("--body") + 1] and core.PROVENANCE in body[body.index("--body") + 1]
    assert files(run1, "outbox") == [] and len(files(run1, "sent")) == 1
    runs.drain(CARD)  # the gateway has not pinged yet
    assert len(files(run1, "sent")) == 1
    board["cursor"] = board["seq"]
    runs.drain(CARD)
    assert files(run1, "sent") == []
    assert capsys.readouterr().out == ""


def test_a_turn_end_without_a_pull_request_is_not_success_and_pages_no_one(board, run1, monkeypatch):
    """A turn also ends while background work runs (issue #15): only the flush's idle page follows."""
    fire(monkeypatch, "stop", last_assistant_message="I think I am done.")
    assert board["cards"] == {CARD: "ready"} and calls(board, "complete") == []
    assert calls(board, "block") == [] and files(run1, "outbox") == [] and files(run1, "sent") == []


@pytest.mark.parametrize("change", [
    {"head": "def"}, {"dirty": " M a.py\n"}, {"prs": [PR | {"isDraft": True}]},
    {"prs": [PR | {"baseRefName": "dev"}]}, {"prs": [PR, PR | {"url": "https://github.com/o/r/pull/8"}]},
    {"prs": [PR | {"state": "CLOSED"}]},
], ids=["unpushed", "dirty", "draft", "wrong-base", "two-prs", "closed-unmerged"])
def test_each_unfinished_pr_shape_is_not_success(board, run1, monkeypatch, change):
    board.update({"prs": [PR]} | change)
    fire(monkeypatch, "stop")
    assert board["cards"] == {CARD: "ready"} and calls(board, "complete") == []


def test_a_merged_pr_whose_head_is_head_is_finished(board, run1, monkeypatch):
    board["prs"] = [PR | {"state": "MERGED"}, PR | {"state": "CLOSED", "url": "https://github.com/o/r/pull/6"}]
    fire(monkeypatch, "stop")
    assert board["cards"][CARD] == "done"
    # Merged is what gh said; deployed or live is not, so the summary does not claim it.
    assert calls(board, "complete")[0][7] == f"Merged: {PR['url']} (not checked live)"


def test_a_verified_pr_completes_the_ledger_with_run_pr_pane_links(board, run1, monkeypatch):
    fire(monkeypatch, "notification", message="Claude needs your permission")
    board["prs"] = [PR]
    fire(monkeypatch, "stop")
    assert board["cards"] == {CARD: "done", "t_wait1": "archived"}
    [complete] = calls(board, "complete")
    assert complete[5:7] == [CARD, "--summary"]
    assert complete[7] == progress.opened(PR["url"])
    assert not (run1 / "muster-wait").exists()


def moves(state, card):
    """The card's kanban moves in order, a subscription as its delivery mode."""
    return [c[c.index("--delivery-mode") + 1] if c[4] == "notify-subscribe" else c[4] for c in state["calls"]
            if c[:2] == ["hermes", "kanban"] and c[4] in ("notify-subscribe", "complete", "block") and card in c]


@pytest.mark.parametrize("state, want", [("OPEN", ["wake", "complete"]), ("MERGED", ["complete"])])
def test_an_open_pr_completes_the_ledger_without_a_ping(board, run1, monkeypatch, state, want):
    """"PR opened · is reviewing" would stay in the thread after the decision card; "Merged" is no review notice."""
    board["prs"] = [PR | {"state": state}]
    fire(monkeypatch, "stop")
    assert moves(board, CARD) == want


def test_a_session_end_block_after_a_wake_ledger_pings_again(board, run1, monkeypatch):
    board["modes"][CARD] = "wake"  # a completion that switched the ledger, then failed
    fire(monkeypatch, "session-end", reason="logout")
    assert moves(board, CARD) == ["notify+wake", "block"]


@pytest.mark.parametrize("mode, cursor, ping, want", [
    ("wake", 5, 0, True), ("wake", 4, 0, False), ("notify+wake", 5, 0, False), ("notify+wake", 5, 5, True)])
def test_a_wake_subscription_is_acked_without_a_ping(monkeypatch, mode, cursor, ping, want):
    monkeypatch.setattr(runs, "last_event", lambda card: 5)
    monkeypatch.setattr(core, "kanban", lambda *argv: json.dumps(
        [{"delivery_mode": mode, "last_event_id": cursor, "last_ping_event_id": ping}]))
    assert runs.acked(CARD) is want


def test_duplicate_delivery_completes_once(board, run1, monkeypatch):
    board["prs"] = [PR]
    fire(monkeypatch, "stop")
    fire(monkeypatch, "stop")
    fire(monkeypatch, "session-end", reason="logout")
    runs.drain(CARD)
    assert len(calls(board, "complete")) == 1 and calls(board, "block") == []
    assert files(run1, "outbox") == []


def test_a_kill_after_the_move_before_the_record_redelivers_without_a_second_move(board, run1, monkeypatch):
    board["prs"] = [PR]
    real, killed = core.save_json, []

    def save_json(path, data):
        if path.parent.name == "sent" and not killed:
            killed.append(path)
            raise KeyboardInterrupt  # the process dies between the kanban move and its record
        real(path, data)
    monkeypatch.setattr(core, "save_json", save_json)
    runs.enqueue(CARD, "stop", "")
    with pytest.raises(KeyboardInterrupt):
        runs.drain(CARD)
    assert board["cards"][CARD] == "done" and len(files(run1, "outbox")) == 1
    runs.drain(CARD)
    assert len(calls(board, "complete")) == 1
    assert files(run1, "outbox") == [] and len(files(run1, "sent")) == 1  # the completion's ack is still owed
    board["cursor"] = board["seq"]
    runs.drain(CARD)
    assert files(run1, "sent") == []


def test_unknown_fails_closed_and_is_retried(board, run1, monkeypatch):
    board.update(prs=[PR], gh_fail=1)
    fire(monkeypatch, "stop")
    assert board["cards"] == {CARD: "ready"} and calls(board, "complete") == []
    [saved] = (run1 / "outbox").glob("*.json")
    assert "HTTP 502" in json.loads(saved.read_text())["error"]
    runs.drain(CARD)
    assert board["cards"][CARD] == "done"


def test_crash_restart_a_saved_event_survives_a_kanban_outage(board, run1, monkeypatch):
    board["down"] = True
    assert fire(monkeypatch, "notification", message="Claude needs your permission") == 0
    assert len(files(run1, "outbox")) == 1 and calls(board, "create") == []
    board["down"] = False
    runs.drain(CARD)  # a fresh process: everything it needs is on disk
    assert board["cards"]["t_wait1"] == "blocked" and files(run1, "outbox") == []


def test_a_prompt_with_nothing_open_writes_nothing(board, run1, monkeypatch):
    assert fire(monkeypatch, "prompt") == 0
    assert board["calls"] == [] and not (run1 / "outbox").exists()


def test_a_prompt_closes_the_open_wait_silently_and_the_archive_acks_it(board, run1, monkeypatch):
    fire(monkeypatch, "notification", message="Claude needs your permission")
    fire(monkeypatch, "prompt")
    assert board["cards"]["t_wait1"] == "archived" and not (run1 / "muster-wait").exists()
    assert files(run1, "sent") == [] and board["blocks"] == {"t_wait1": 1}


def test_session_end_without_a_pr_blocks_the_ledger_once_and_clear_does_nothing(board, run1, monkeypatch):
    fire(monkeypatch, "session-end", reason="clear")
    assert board["calls"] == []
    fire(monkeypatch, "notification", message="Claude needs your permission")
    fire(monkeypatch, "session-end", reason="logout")
    fire(monkeypatch, "session-end", reason="logout")
    assert board["cards"] == {CARD: "blocked", "t_wait1": "archived"}
    assert board["blocks"][CARD] == 1
    assert block_text(board, CARD) == ("The agent's session ended without a finished pull request: there is no open pull request yet.")


def test_an_empty_wait_marker_left_by_a_killed_hook_does_not_swallow_the_next_wait(board, run1, monkeypatch):
    (run1 / "muster-wait").write_text("")  # claimed, then killed before the card id was recorded
    fire(monkeypatch, "notification", message="Claude needs your permission")
    assert board["cards"]["t_wait1"] == "blocked" and (run1 / "muster-wait").read_text() == "t_wait1"


def test_the_hook_never_raises_or_prints(board, run1, monkeypatch, capsys):
    assert fire(monkeypatch, "stop", raw="not json") == 0
    assert fire(monkeypatch, "stop", raw="[1]", card="t_nope") == 0
    monkeypatch.setattr(runs, "drain", lambda card: 1 / 0)
    assert fire(monkeypatch, "notification") == 0
    assert capsys.readouterr().out == ""
    log = runs.log_path().read_text()
    assert "t_nope hook stop: no run t_nope" in log and "division by zero" in log


def test_an_unacked_event_is_logged_once_after_15_minutes(board, run1, monkeypatch):
    fire(monkeypatch, "notification", message="Claude needs your permission")
    [path] = (run1 / "sent").glob("*.json")
    path.write_text(json.dumps(json.loads(path.read_text()) | {"moved_at": int(time.time()) - 16 * 60}))
    runs.drain(CARD)
    runs.drain(CARD)
    assert runs.log_path().read_text().count("has not acked card t_wait1 after 15 min") == 1


def test_a_held_lock_leaves_the_event_for_the_flush(board, run1, monkeypatch):
    with open(run1 / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert fire(monkeypatch, "notification", message="m") == 0
    assert len(files(run1, "outbox")) == 1 and calls(board, "create") == []
    runs.flush()
    assert board["cards"]["t_wait1"] == "blocked" and files(run1, "outbox") == []


def test_a_prompt_behind_an_undelivered_wait_is_delivered_after_it(board, run1, monkeypatch):
    board["fail"]["create"] = 2
    fire(monkeypatch, "notification", message="Claude needs your permission")
    fire(monkeypatch, "prompt")  # the wait fails again: the prompt waits behind it, not run first
    assert len(files(run1, "outbox")) == 2 and board["cards"] == {CARD: "ready"}
    runs.drain(CARD)
    assert board["cards"]["t_wait1"] == "archived" and not (run1 / "muster-wait").exists()
    assert files(run1, "outbox") == []


# flush: the backstop for a hook that never ran, and the page for an agent that stopped unfinished


def test_missed_callback_an_idle_pane_with_a_finished_pr_completes_on_flush(board, run1):
    board.update(agent="idle", prs=[PR])
    runs.flush()
    assert board["cards"][CARD] == "done"
    assert json.loads((run1 / "run.json").read_text()).get("closed") is None  # its ack is still owed
    board["cursor"] = board["seq"]
    runs.flush()
    assert json.loads((run1 / "run.json").read_text())["closed"] is True
    board["calls"].clear()
    runs.flush()
    assert board["calls"] == []  # a closed run costs nothing


def test_a_design_wake_that_keeps_failing_leaves_the_backstop_on(board, run1):
    runs.enqueue(CARD, "design", "Proposal v9", proposal={"version": 9, "sha": "0" * 12})  # no v9.md: fails every try
    board.update(agent="idle", prs=[PR])
    runs.flush()
    assert board["cards"][CARD] == "done" and [p.name.split("-", 1)[1] for p in runs.pending(CARD)] == ["design.json"]


def test_an_idle_pane_without_a_pr_pages_once_after_ten_minutes(board, run1, monkeypatch):
    board["agent"] = "idle"
    runs.flush()
    runs.flush()
    assert board["cards"] == {CARD: "ready"} and calls(board, "block") == []
    idle = run1 / "idle.json"
    idle.write_text(json.dumps(json.loads(idle.read_text()) | {"since": int(time.time()) - 11 * 60}))
    runs.flush()
    runs.flush()
    assert board["cards"] == {CARD: "ready", "t_wait1": "blocked"} and board["blocks"] == {"t_wait1": 1}
    assert block_text(board, "t_wait1") == ("The agent has been idle for 10 minutes and is not finished: "
                                            "there is no open pull request yet.")
    (run1 / "muster-wait").unlink()  # the human closed the page; the agent is still idle: it is not paged again
    board["cards"]["t_wait1"] = "archived"
    runs.flush()
    runs.flush()
    assert board["cards"] == {CARD: "ready", "t_wait1": "archived"} and board["blocks"] == {"t_wait1": 1}


def test_an_agent_that_moves_restarts_the_idle_clock(board, run1):
    board["agent"] = "idle"
    runs.flush()
    idle = run1 / "idle.json"
    idle.write_text(json.dumps(json.loads(idle.read_text()) | {"since": int(time.time()) - 11 * 60}))
    board["agent_seq"] = 2  # it worked and went idle again between flushes
    runs.flush()
    assert calls(board, "block") == [] and json.loads(idle.read_text())["seq"] == 2
    board["agent"] = "working"
    runs.flush()
    assert not idle.exists()


def test_missed_callback_a_gone_pane_blocks_the_ledger(board, run1):
    board["agent"] = None
    runs.flush()
    assert board["cards"] == {CARD: "blocked"}
    assert block_text(board, CARD) == ("The agent's session ended without a finished pull request: there is no open pull request yet.")


def test_missed_callback_a_dialog_opens_a_wait(board, run1):
    board["agent"] = "blocked"
    runs.flush()
    runs.flush()
    assert board["blocks"] == {"t_wait1": 1}
    assert block_text(board, "t_wait1") == "The agent is waiting on a dialog."


@pytest.mark.parametrize("setup", ["working", "open-wait", "herdr-down", "not-launched", "ledger-blocked"])
def test_nothing_is_enqueued_when_there_is_nothing_to_catch(board, run1, setup):
    board["agent"] = "idle"
    if setup == "working":
        board["agent"] = "working"
    elif setup == "open-wait":
        (run1 / "muster-wait").write_text("t_wait9")
    elif setup == "herdr-down":
        board["agent"] = "herdr-down"
    elif setup == "not-launched":
        core.save_json(run1 / "run.json", RUN | {"launched": False})
    else:
        board["cards"][CARD] = "blocked"
    runs.flush()
    assert files(run1, "outbox") == [] and [c for c in board["calls"] if c[:1] == ["gh"]] == []
    assert board["cards"][CARD] in ("ready", "blocked") and len(board["cards"]) == 1


def test_flush_retries_a_failed_event(board, run1, monkeypatch):
    board.update(prs=[PR], gh_fail=1)
    fire(monkeypatch, "stop")
    assert board["cards"][CARD] == "ready"
    runs.flush()
    assert board["cards"][CARD] == "done"


# launch: the run is registered and subscribed before any worktree or pane exists


@pytest.fixture
def clone(board, tmp_path, monkeypatch):
    brief = tmp_path / "brief.md"
    brief.write_text("Fix the thing.\n")

    base_run = core.run
    world = board["world"] = World(tmp_path)
    world.on_submit = lambda text: None

    def fake_run(argv):
        if argv[:2] == ["git", "-C"] and argv[3:] == ["remote", "get-url", "origin"]:
            board["calls"].append(argv)
            return f"git@github.com:{board.get('origin', 'o/r')}.git\n"
        if argv[0] == "herdr" or (argv[0] == "git" and argv[3:] != ["rev-parse", "HEAD"]
                                  and "--untracked-files=no" not in argv):
            board["calls"].append(argv)
            return world.handle(argv)
        return base_run(argv)
    monkeypatch.setattr(core, "run", fake_run)
    return {"brief": brief, "path": tmp_path / "clone"}


def launch(clone, branch="fix/x"):
    return adhoc.launch_run(clone["path"], branch, "Fix the thing", clone["brief"])


def test_launch_registers_and_subscribes_before_any_herdr_call(board, clone):
    run = launch(clone)
    card = run["card"]
    verbs = [c[4] if c[:2] == ["hermes", "kanban"] else " ".join(c[:3]) for c in board["calls"]]
    first_herdr = next(i for i, v in enumerate(verbs) if v.startswith("herdr"))
    assert verbs.index("create") < verbs.index("notify-subscribe") < verbs.index("notify-list") < first_herdr
    create = calls(board, "create")[0]
    assert create[create.index("--idempotency-key") + 1] == "run:o/r:fix/x" and create[-1] == "Fix the thing"
    assert core.PROVENANCE in create[create.index("--body") + 1]
    saved = json.loads((runs.run_dir(card) / "run.json").read_text())
    worktree = str(launcher.worktree_path(clone["path"].resolve(), "fix/x"))
    assert saved == run and {k: v for k, v in run.items() if k != "launch"} == {
        "card": card, "repo": "o/r", "clone": str(clone["path"].resolve()), "branch": "fix/x", "base": "main",
        "title": "Fix the thing", "workspace": "w1", "worktree": worktree, "pane": "w1:p2", "launched": True,
        "state": "working"}
    assert run["launch"]["name"] == "run-r-x" and run["launch"]["prompt"]["state"] == "working"
    [comment] = calls(board, "comment")
    assert comment[5] == card and comment[6].startswith(core.LINKS_PREFIX)
    assert board["cards"][card] == "ready"


def test_launch_without_base_uses_origin_head_and_base_wins_when_given(board, clone):
    board["world"].origin_head = "master"
    run = launch(clone)
    assert run["base"] == run["launch"]["base"] == "master"
    create = next(c for c in board["calls"] if c[:3] == ["herdr", "worktree", "create"])
    assert create[create.index("--base") + 1] == "origin/master"
    other = adhoc.launch_run(clone["path"], "fix/y", "Fix another", clone["brief"], base="develop")
    assert other["base"] == "develop"


def test_launch_settings_hook_the_run_card_including_stop_and_session_end(board, clone):
    card = launch(clone)["card"]
    hooks = json.loads((runs.run_dir(card) / "settings.json").read_text())["hooks"]
    command = {name: entry[0]["hooks"][0]["command"] for name, entry in hooks.items()}
    assert command["Stop"].endswith(f"hook --card {card} stop")
    assert command["SessionEnd"].endswith(f"hook --card {card} session-end")
    assert command["PostToolUse"].endswith(f"hook --card {card} prompt")
    assert hooks["Notification"][0]["matcher"] == claude.ASK_NOTIFICATIONS
    assert hooks["PreToolUse"][0]["matcher"] == "AskUserQuestion"
    assert command["PermissionRequest"].endswith(f"hook --card {card} permission || exit 0")
    assert {name: entry[0]["hooks"][0]["timeout"] for name, entry in hooks.items()} == {
        **{name: 30 for name in hooks}, "PermissionRequest": 86400}
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--settings") + 1] == str(runs.run_dir(card) / "settings.json")


def test_launch_brief_is_the_callers_text_plus_the_run_footer(board, clone):
    card = launch(clone)["card"]
    brief = (runs.run_dir(card) / "brief.md").read_text()
    assert brief.startswith("Fix the thing.\n")
    assert f"## This run: {card}" in brief and "`fix/x`" in brief and "You never report it yourself" in brief
    assert f"`{config.hermes_bin()} muster hook --card {card} propose <file>`" in brief and "the header `Approval`" in brief
    assert "## Dependency setup" in brief  # the builder owns setup (prompts/dependency-setup.md)


def test_launch_opens_a_trusted_worktree_and_starts_claude_in_auto_mode(board, clone):
    launch(clone)
    create = next(c for c in board["calls"] if c[:3] == ["herdr", "worktree", "create"])
    assert "--trust-repository" in create
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--permission-mode") + 1] == "auto" and start[-2] == "--settings"
    assert "bypassPermissions" not in start and "--dangerously-skip-permissions" not in start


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


def test_a_role_on_pi_or_omp_is_refused_before_any_card(board, clone):
    for agent in ("pi", "omp"):
        with pytest.raises(core.LaunchError, match="claude and codex only"):
            adhoc.launch_run(clone["path"], "fix/x", "Fix", clone["brief"], role="coder", verify="true", agent=agent)
    assert calls(board, "create") == []


@pytest.mark.parametrize("given", [{"plan": "no-such-plan.md"}, {"design": "no-such-design.md"}])
def test_a_plan_or_design_on_pi_is_refused_before_its_file_is_read(board, clone, given):
    with pytest.raises(core.LaunchError, match="claude and codex only"):
        adhoc.launch_run(clone["path"], "fix/x", "Fix", None, agent="pi", **given)
    assert calls(board, "create") == []


def test_a_role_on_claude_is_not_refused_when_the_setting_names_another_kind(board, clone, monkeypatch):
    monkeypatch.setitem(config.settings, "agent_kind", "codex")
    monkeypatch.setitem(config.settings, "srt_bin", "no-such-srt")
    with pytest.raises(core.LaunchError, match="sandbox runtime"):  # past the kind check, at the next one
        adhoc.launch_run(clone["path"], "fix/x", "Fix", clone["brief"], role="coder", verify="true", agent="claude")


def test_launch_first_prompt_is_native_not_pasted_or_a_read_of_its_file(board, clone):
    card = launch(clone)["card"]
    [start] = [c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]
    [submit] = [c for c in board["calls"] if c[:3] == ["herdr", "agent", "prompt"]]
    brief = (runs.run_dir(card) / "brief.md").read_text()
    assert "Execute the authorized task" not in " ".join(start)  # start carries no task
    assert not any(ord(c) < 32 or ord(c) == 127 for c in submit[4])
    assert submit[4].startswith("Execute the authorized task")
    assert json.loads(submit[4].split("Task brief (JSON): ", 1)[1]) == brief
    assert board["calls"].index(start) < board["calls"].index(submit)


def test_a_failed_subscribe_blocks_the_card_and_opens_no_worktree(board, clone):
    board["fail"]["notify-subscribe"] = 1
    with pytest.raises(core.LaunchError, match="launch failed at subscribe"):
        launch(clone)
    assert board["cards"] == {"t_wait1": "blocked"}
    assert [c for c in board["calls"] if c[:1] == ["herdr"]] == []


def test_a_second_launch_on_the_same_branch_is_refused(board, clone):
    launch(clone)
    board["created_at"]["t_wait1"] = 0
    board["calls"].clear()
    with pytest.raises(core.LaunchError, match="already has run t_wait1"):
        launch(clone)
    assert [c for c in board["calls"] if c[:1] == ["herdr"]] == []


@pytest.mark.parametrize("branch", ["main", "feature/x", "fix/", "fix/X y"])
def test_a_bad_branch_is_refused_before_any_card(board, clone, branch):
    with pytest.raises(core.LaunchError, match="is not <feat"):
        launch(clone, branch)
    assert board["calls"] == []


def test_the_launch_entry_exits_one_on_a_refused_launch(board, clone, monkeypatch, capsys):
    monkeypatch.setattr(config, "require", lambda: None)
    args = argparse.Namespace(cwd="/c", branch="main", title="t", brief="/b", base="main", model=None)
    assert adhoc.launch(args) == 1
    assert "is not <feat" in capsys.readouterr().err


def test_the_launch_entry_prints_the_run_and_defaults_the_model(board, clone, monkeypatch, capsys):
    monkeypatch.setattr(config, "require", lambda: None)
    monkeypatch.setitem(config.settings, "agent_model", "sonnet")
    args = argparse.Namespace(cwd=str(clone["path"]), branch="fix/x", title="T", brief=str(clone["brief"]),
                              base="main", model=None)
    assert adhoc.launch(args) == 0
    assert json.loads(capsys.readouterr().out)["launch"]["model"] == "sonnet"


def test_a_done_hook_on_a_run_is_refused_without_reading_stdin_or_queueing(board, run1, capsys):
    assert adhoc.hook(argparse.Namespace(card=CARD, event="done", url=None)) == 1
    assert "pull request" in capsys.readouterr().err and not (run1 / "outbox").exists()


def test_launch_carries_the_pane_env_and_recover_refreshes_it(board, clone, monkeypatch, tmp_path):
    board["world"].start = "none"
    with pytest.raises(core.LaunchError):
        launch(clone)
    assert runs.load("t_wait1")["launch"]["env"] == launcher.pane_env()
    assert any(e.startswith("GH_CONFIG_DIR=") for e in launcher.pane_env())
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(tmp_path / "moved"))
    board["world"].start = "ready"
    assert recover("t_wait1") == 0
    assert "HERMES_KANBAN_HOME=" + str(tmp_path / "moved") in runs.load("t_wait1")["launch"]["env"]


@pytest.mark.parametrize("gap", ["no-event-in-the-db", "subscription-gone-on-a-live-card"])
def test_an_ack_that_cannot_be_read_is_not_an_ack(board, run1, monkeypatch, gap):
    fire(monkeypatch, "notification", message="Claude needs your permission")
    board["cursor"] = 99
    if gap == "no-event-in-the-db":
        board["events"].clear()
    else:
        board["no_subs"] = True
    runs.drain(CARD)
    assert len(files(run1, "sent")) == 1


def test_a_failed_links_comment_leaves_the_running_pane_unblocked(board, clone):
    board["fail"]["comment"] = 1
    run = launch(clone)
    assert run["launched"] and board["cards"][run["card"]] == "ready"
    assert "links comment failed" in runs.log_path().read_text()


def test_an_unverifiable_stop_does_not_hold_up_a_later_ask(board, run1, monkeypatch):
    board["gh_fail"] = 99
    fire(monkeypatch, "stop")
    fire(monkeypatch, "notification", message="Claude needs your permission")
    assert board["cards"]["t_wait1"] == "blocked"
    assert [json.loads(p.read_text())["event"] for p in (run1 / "outbox").glob("*.json")] == ["stop"]


def test_a_pane_that_no_longer_runs_claude_ends_the_session(board, run1, monkeypatch):
    real = core.run

    def run(argv):
        if argv[:3] == ["herdr", "agent", "get"]:
            return json.dumps({"result": {"agent": {"agent_status": "unknown"}}})
        return real(argv)
    monkeypatch.setattr(core, "run", run)
    runs.flush()
    assert board["cards"] == {CARD: "blocked"}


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


def test_queued_prompts_collapse_to_one(board, run1, monkeypatch):
    board["down"] = True
    fire(monkeypatch, "notification", message="m")
    for _ in range(5):
        fire(monkeypatch, "prompt")
    assert [p.name.split("-", 1)[1] for p in runs.pending(CARD)] == ["notification.json", "prompt.json"]


def test_a_killed_launch_still_blocks_its_card(board, clone, monkeypatch):
    real = core.run

    def run(argv):
        if argv[:3] == ["herdr", "agent", "start"]:
            raise KeyboardInterrupt
        return real(argv)
    monkeypatch.setattr(core, "run", run)
    with pytest.raises(KeyboardInterrupt):
        launch(clone)
    assert board["cards"] == {"t_wait1": "blocked"}
    assert block_text(board, "t_wait1") == ("The coding agent did not start (the agent step failed). This is setup "
                                            "trouble, not a product decision.\nDetails: KeyboardInterrupt")


def test_a_second_launch_in_the_same_second_is_refused(board, clone):
    launch(clone)  # the fake hands the same card back with the same created_at
    with pytest.raises(core.LaunchError, match="already has run t_wait1"):
        launch(clone)


# recover: resume a failed launch from its record, never sending the brief twice on a guess


def test_an_unconfirmed_brief_blocks_as_unknown_and_recover_needs_a_person_to_resend(board, clone, capsys):
    world = board["world"]
    world.prompt = "lost"
    with pytest.raises(core.LaunchError, match="launch failed at prompt"):
        launch(clone)
    text = block_text(board, "t_wait1")
    assert text.startswith("The coding agent started, but its first prompt may not have arrived. Nothing was resent.")
    assert "did not start" not in text and len(world.submitted) == 1
    assert recover("t_wait1") == 1
    assert "--resend" in capsys.readouterr().err and len(world.submitted) == 1
    assert board["cards"]["t_wait1"] == "blocked" and board["blocks"]["t_wait1"] == 1  # commented, not re-blocked
    assert calls(board, "comment")[-1][6].startswith("Recovery failed again.")
    world.prompt = "working"
    assert recover("t_wait1", resend=True) == 0
    assert len(world.submitted) == 2 and len(world.agents) == 1
    assert board["cards"]["t_wait1"] == "ready" and len(calls(board, "unblock")) == 1
    run = runs.load("t_wait1")
    assert run["launched"] and run["launch"]["prompt"]["state"] == "working" and "resend" not in run["launch"]
    assert recover("t_wait1") == 0  # delivered: nothing more is sent
    assert len(world.submitted) == 2


def test_recover_resumes_a_launch_whose_agent_never_became_ready(board, clone):
    world = board["world"]
    world.start = "blocked"
    with pytest.raises(core.LaunchError):
        launch(clone)
    assert "did not become ready" in block_text(board, "t_wait1") and world.submitted == []
    world.agents["w1:p2"]["agent_status"] = "idle"
    assert recover("t_wait1") == 0
    assert len(world.submitted) == 1 and len(calls(board, "unblock")) == 1
    assert len([c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]) == 1


def test_recover_refuses_a_run_with_a_pull_request(board, clone, capsys):
    board["world"].start = "none"
    with pytest.raises(core.LaunchError):
        launch(clone)
    board["prs"] = [PR]
    assert recover("t_wait1") == 1
    assert "already open or merged" in capsys.readouterr().err
    assert board["cards"]["t_wait1"] == "blocked" and not calls(board, "unblock")


def test_recover_refuses_while_another_recover_holds_the_run(board, clone, capsys):
    board["world"].start = "none"
    with pytest.raises(core.LaunchError):
        launch(clone)
    before = len(board["calls"])
    with launcher.launch_lock(runs.run_dir("t_wait1")):
        assert recover("t_wait1") == 1
    assert "another launch or recover" in capsys.readouterr().err
    assert board["calls"][before:] == []


def test_recover_refuses_a_session_that_ended_after_its_launch(board, run1, capsys):
    core.kanban("block", "--kind", "needs_input", CARD, "The agent's session ended")
    assert recover(CARD) == 1
    assert "only a ready card or one blocked by a launch failure" in capsys.readouterr().err


def test_a_run_from_before_launch_records_needs_adopt_and_reuses_its_worktree(board, clone, capsys):
    world = board["world"]
    path, _ = world.worktree(clone["path"].resolve(), "fix/x", path=clone["path"].parent / "old-wt")
    old = {"card": "t_old", "repo": "o/r", "clone": str(clone["path"].resolve()), "branch": "fix/x", "base": "main",
           "title": "Old run", "workspace": world.worktrees[path]["workspace"], "worktree": path, "pane": "w9:p9"}
    core.save_json(runs.run_dir("t_old") / "run.json", old)
    (runs.run_dir("t_old") / "brief.md").write_text("Old brief.\n\n## This run: t_old\nfooter\n")
    board["cards"]["t_old"], board["kinds"]["t_old"] = "blocked", "capability"
    world.dirty[path] = ["wip.py"]
    assert recover("t_old") == 1
    assert "predates launch records" in capsys.readouterr().err and world.submitted == []
    assert recover("t_old", adopt=True) == 0
    assert not [c for c in board["calls"] if c[:3] == ["herdr", "worktree", "create"]]
    brief = json.loads(world.submitted[0].split("(JSON): ", 1)[1])
    assert brief.startswith("Old brief.\n") and "1 uncommitted or untracked files" in brief
    assert runs.load("t_old")["worktree"] == path and board["cards"]["t_old"] == "ready"


def test_a_run_from_before_launch_records_is_planned_on_herdr_whatever_the_host_setting(board, clone, monkeypatch):
    path = str(clone["path"].parent / "old-wt")
    old = {"card": "t_old", "repo": "o/r", "clone": str(clone["path"].resolve()), "branch": "fix/x", "base": "main",
           "title": "Old run", "workspace": "w9", "worktree": path, "pane": "w9:p9"}
    core.save_json(runs.run_dir("t_old") / "run.json", old)
    (runs.run_dir("t_old") / "brief.md").write_text("Old brief.\n\n## This run: t_old\nfooter\n")
    board["cards"]["t_old"], board["kinds"]["t_old"] = "blocked", "capability"
    monkeypatch.setitem(config.settings, "host", "orca")
    planned = []
    monkeypatch.setattr(launcher, "ensure", lambda rec, *a, **k: planned.append(dict(rec)) or "working")
    assert recover("t_old", adopt=True) == 0
    herdr_path = hosts.get("herdr").worktree_path(old["clone"], "fix/x")
    assert (planned[0]["host"], planned[0]["path"], planned[0]["planned"]) == ("herdr", herdr_path, herdr_path)


def test_the_same_branch_in_two_repos_launches_two_agents(board, clone):
    first = launch(clone, "feat/docs")
    board["origin"] = "o/s"
    second = adhoc.launch_run(clone["path"].parent / "other", "feat/docs", "Docs too", clone["brief"])
    assert (first["launch"]["name"], second["launch"]["name"]) == ("run-r-docs", "run-s-docs")
    assert second["state"] == "working"


def test_a_long_or_dotted_branch_gets_a_valid_agent_name(board, clone):
    run = launch(clone, "fix/v1.2-a-really-long-branch-name-for-the-agent")
    assert launcher.AGENT_NAME.fullmatch(run["launch"]["name"])


def test_the_run_hook_records_the_submitted_prompt_for_the_launcher(board, run1, monkeypatch):
    fire(monkeypatch, "prompt", prompt="the brief", session_id="s1")
    assert launcher.seen(run1, __import__("hashlib").sha256(b"the brief").hexdigest())
    assert board["calls"] == []  # nothing open, nothing queued: still no kanban call


def test_core_recover_dispatches_to_runs(board, run1, monkeypatch):
    monkeypatch.setattr(config, "require", lambda: None)
    monkeypatch.setattr(core, "board_exists", lambda: None)
    seen = []
    monkeypatch.setattr(adhoc, "recover", lambda card, resend, adopt: seen.append((card, resend, adopt)) or 0)
    monkeypatch.setattr(intake, "recover_card", lambda card, resend, adopt: seen.append(("core", card)) or 0)
    assert intake.recover(argparse.Namespace(card=CARD, resend=True, adopt=False)) == 0
    (runs.run_dir("t_issue") / "outbox").mkdir(parents=True)  # an issue card's hook outbox is not a run
    assert intake.recover(argparse.Namespace(card="t_issue", resend=False, adopt=False)) == 0
    assert seen == [(CARD, True, False), ("core", "t_issue")]


# A file cut short by a crash, or not an event at all, is dropped with a log line: it never wedges the card.


@pytest.mark.parametrize("raw", ['{"ev', "[]", '{"detail": "no event"}'])
def test_an_unreadable_outbox_entry_is_dropped_and_the_next_is_delivered(board, run1, monkeypatch, raw):
    (run1 / "outbox").mkdir()
    (run1 / "outbox" / "1-notification.json").write_text(raw)
    runs.enqueue(CARD, "notification", "Which repo?")
    runs.flush()
    assert board["cards"]["t_wait1"] == "blocked" and files(run1, "outbox") == []
    assert "1-notification.json: unreadable, dropped" in runs.log_path().read_text()


def test_an_unreadable_sent_entry_is_dropped(board, run1):
    (run1 / "sent").mkdir()
    (run1 / "sent" / "1-notification.json").write_text('{"ev')
    runs.flush()
    assert files(run1, "sent") == [] and "unreadable, dropped" in runs.log_path().read_text()


@pytest.mark.parametrize("raw", ['{"se', "[]"])
def test_an_unreadable_idle_file_restarts_the_idle_clock(board, run1, raw):
    board["agent"] = "idle"
    (run1 / "idle.json").write_text(raw)
    runs.flush()
    assert json.loads((run1 / "idle.json").read_text())["seq"] == board["agent_seq"]


def test_a_torn_prompt_seen_line_neither_hides_nor_swallows_evidence(run1):
    sha = __import__("hashlib").sha256(b"the brief").hexdigest()
    (run1 / "prompt-seen.jsonl").write_text('{"sha256": "x", "at"')  # a crash mid-append
    launcher.prompt_seen(run1, {"prompt": "the brief"})
    assert launcher.seen(run1, sha)
    (run1 / "prompt-seen.jsonl").write_text(json.dumps({"sha256": sha}) + "\n" + '[1]\n{"sha2')
    assert launcher.seen(run1, sha)


def pasted(text, open_id="ef30", close_id="ef30"):
    """The prompt as Claude Code hands a long paste to UserPromptSubmit (seen in session 43300d37)."""
    return f'\n\n<pasted_content id="{open_id}">\n{text}\n</pasted_content id="{close_id}">\n'


def test_a_prompt_claude_wrapped_as_a_paste_is_seen_as_the_exact_text_sent(run1):
    sha = lambda text: __import__("hashlib").sha256(text.encode()).hexdigest()  # noqa: E731
    brief = "the brief\nwith a second line"
    launcher.prompt_seen(run1, {"prompt": pasted(brief)})
    assert launcher.seen(run1, sha(brief)) and launcher.seen(run1, sha(pasted(brief)))
    assert not launcher.seen(run1, sha(brief + " "))
    assert not launcher.seen(run1, None) and not launcher.seen(run1, "")


@pytest.mark.parametrize("prompt", [pasted("the brief", close_id="ab12"), "note " + pasted("the brief"),
                                    pasted("the brief") + "more", pasted("the brief")[2:]])
def test_anything_but_the_exact_paste_wrapper_is_not_the_text_inside_it(run1, prompt):
    launcher.prompt_seen(run1, {"prompt": prompt})
    assert not launcher.seen(run1, __import__("hashlib").sha256(b"the brief").hexdigest())


def test_save_json_syncs_before_it_replaces(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr(core.os, "fsync", lambda fd: synced.append(fd))
    core.save_json(tmp_path / "a.json", {"x": 1})
    assert synced and json.loads((tmp_path / "a.json").read_text()) == {"x": 1}


def test_flush_marks_a_run_closed_only_under_its_launch_lock(board, run1):
    """relaunch saves run.json under launch.lock: a flush must not write over a record saved meanwhile."""
    board.update(agent="idle", prs=[PR])
    runs.flush()
    board["cursor"] = board["seq"]
    with launcher.launch_lock(run1):
        runs.flush()
    assert json.loads((run1 / "run.json").read_text()).get("closed") is None
    assert "another launch or recover" in runs.log_path().read_text()
    runs.flush()
    assert json.loads((run1 / "run.json").read_text())["closed"] is True


def test_an_ad_hoc_proposal_is_a_ledger_comment_and_the_next_ask_carries_it(board, run1, monkeypatch, tmp_path, capsys):
    design = tmp_path / "design.md"
    design.write_text("## Approach\nOne propose hook.")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))  # the agent's shell: no hook payload
    assert adhoc.hook(argparse.Namespace(card=CARD, event="propose", url=str(design))) == 0
    head = f"Proposal v1 {hashlib.sha256(design.read_bytes()).hexdigest()[:12]}"
    assert capsys.readouterr().out == f"proposal: {head} on ledger {CARD}\n"
    assert board["comments"][CARD] == [f"{head}\n\n## Approach\nOne propose hook."]
    assert files(run1, "outbox") == [] and files(run1, "sent") == []  # a comment and a wake: no ping to ack
    assert board["cards"]["t_design1"] == "done" and f"| {head}" in board["bodies"]["t_design1"]
    fire(monkeypatch, "notification", message="", tool_name="AskUserQuestion",
         tool_input={"questions": [{"question": "Approve?", "header": "Approval",
                                 "options": [{"label": "Yes", "description": "build"}]}]})
    body = board["bodies"]["t_wait1"]
    assert "| branch fix/x |" in body and f"# {head}" in body and "- Yes: build" in body
    assert block_text(board, "t_wait1") == f"Approve?\n{head}: full text on this card and ledger {CARD}."


def test_an_ad_hoc_propose_without_a_run_fails_loudly(board, tmp_path, capsys):
    design = tmp_path / "design.md"
    design.write_text("plan")
    assert adhoc.hook(argparse.Namespace(card="t_nope", event="propose", url=str(design))) == 1
    assert "no run t_nope" in capsys.readouterr().err and not runs.run_dir("t_nope").exists()


def test_an_ad_hoc_approval_request_without_a_saved_proposal_is_denied(board, run1, monkeypatch, capsys):
    fire(monkeypatch, "notification", message="", tool_name="AskUserQuestion",
         tool_input={"questions": [{"question": "Approve?", "header": "Approval", "options": []}]})
    why = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert why.startswith("No proposal is saved") and f"muster hook --card {CARD} propose <file>" in why
    assert "t_wait1" not in board["cards"] and files(run1, "outbox") == []


def test_an_ad_hoc_approval_requests_posttooluse_closes_its_wait(board, run1, monkeypatch, tmp_path, capsys):
    design = tmp_path / "design.md"
    design.write_text("plan")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    adhoc.hook(argparse.Namespace(card=CARD, event="propose", url=str(design)))
    ask = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": "Approve?", "header": "Approval"}]}}
    fire(monkeypatch, "notification", message="", **ask)
    capsys.readouterr()
    fire(monkeypatch, "prompt", **ask)  # PostToolUse: the same payload, the human answered
    assert capsys.readouterr().out == "" and board["cards"]["t_wait1"] == "archived"


def test_an_ad_hoc_approval_request_whose_outbox_save_fails_is_denied_and_keeps_its_proposal(board, run1, monkeypatch, tmp_path, capsys):
    design = tmp_path / "design.md"
    design.write_text("plan")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    adhoc.hook(argparse.Namespace(card=CARD, event="propose", url=str(design)))
    capsys.readouterr()
    real = runs.enqueue

    def full_disk(card, event, *a, **k):
        if event == "notification":
            raise OSError(28, "No space left on device")
        return real(card, event, *a, **k)
    monkeypatch.setattr(runs, "enqueue", full_disk)
    ask = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": "Approve?", "header": "Approval"}]}}
    assert fire(monkeypatch, "notification", message="", **ask) == 0
    decision = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"].startswith("muster could not save this approval request")
    assert "stays saved" in decision["permissionDecisionReason"]
    assert "t_wait1" not in board["cards"] and files(run1, "outbox") == []
    assert (runs.run_dir(CARD) / "proposals" / "armed").is_file()


# -- re-review after a send-back (#17 task 7) ------------------------------------------------------

import muster.decisions as decisions  # noqa: E402


def sent_back(ledger, head, cycle=1, build=None):
    """A delivered send-back (a feedback request done with "Sent ✓") that reviewed `head`."""
    rid = decisions.create("feedback", ledger, head=head, cycle=cycle)["id"]
    decisions.transition(rid, ("open",), "done", outcome="Sent ✓")
    return rid


@pytest.fixture
def revised(board, tmp_path):
    """A done ad-hoc run whose worktree exists, its first review at head 'old', and its PR pushed at 'abc'."""
    core.save_json(runs.run_dir(CARD) / "run.json", {**RUN, "worktree": str(tmp_path)})
    board["cards"][CARD] = "done"
    board["prs"] = [PR]
    sent_back(CARD, "old")
    return board


def review_cards(board):
    return {c: s for c, s in board["cards"].items() if c != CARD}


def test_a_revised_pull_request_after_a_send_back_makes_a_ready_for_re_review_card(revised, monkeypatch):
    open_build = decisions.create("build", CARD, head="old")["id"]
    fire(monkeypatch, "stop")
    assert review_cards(revised) == {"t_wait1": "done"}
    create = calls(revised, "create")[0]
    assert create[create.index("--idempotency-key") + 1] == f"review:{CARD}:abc"
    assert create[-1] == "T: PR #7 revised" and create[create.index("--created-by") + 1] == "muster"
    body = create[create.index("--body") + 1]
    assert CARD in body and PR["url"] in body and "abc" in body and "cycle 2" in body and core.PROVENANCE in body
    assert [c[5:] for c in calls(revised, "complete")] == [["t_wait1", "--summary",
                                                           f"🔍 PR #7 updated · Coordinator is re-reviewing it. Nothing "
                                                           f"to decide yet; nothing is merged or deployed. {PR['url']}"]]
    assert revised["modes"]["t_wait1"] == "wake"  # no ping: the status message says the re-review started
    assert revised["cards"][CARD] == "done" and calls(revised, "block") == [] and revised["comments"] == {}
    assert decisions.load(open_build)["status"] == "stale"
    assert [json.loads(p.read_text())["ack"] for p in runs.sent(CARD)] == ["t_wait1"]


def test_the_same_head_never_notifies_twice(revised, monkeypatch):
    for _ in range(3):
        fire(monkeypatch, "stop")
        runs.flush()
    assert len(calls(revised, "create")) == 3 and len(calls(revised, "complete")) == 1
    assert review_cards(revised) == {"t_wait1": "done"}


def test_a_repeated_stop_keeps_the_recommendation_for_the_current_head(revised, monkeypatch):
    fire(monkeypatch, "stop")
    current = decisions.create("build", CARD, head="abc")["id"]  # the coordinator recommends on the new head
    fire(monkeypatch, "stop")
    runs.flush()
    assert decisions.load(current)["status"] == "open"


def test_a_card_left_ready_by_a_killed_hook_is_finished_once(revised, monkeypatch):
    revised["fail"]["complete"] = 1
    fire(monkeypatch, "stop")
    assert review_cards(revised) == {"t_wait1": "ready"}
    runs.drain(CARD)
    runs.drain(CARD)
    assert review_cards(revised) == {"t_wait1": "done"} and len(calls(revised, "complete")) == 2


def test_two_send_back_cycles_make_two_cards_with_two_keys(revised, monkeypatch):
    fire(monkeypatch, "stop")
    sent_back(CARD, "abc", cycle=2)
    for prs in ({**PR, "headRefOid": "def"},):
        revised["prs"], revised["head"] = [prs], "def"
    fire(monkeypatch, "stop")
    keys = [c[c.index("--idempotency-key") + 1] for c in calls(revised, "create")]
    assert keys == [f"review:{CARD}:abc", f"review:{CARD}:def"]
    assert review_cards(revised) == {"t_wait1": "done", "t_wait2": "done"}
    assert "cycle 3" in calls(revised, "create")[1][calls(revised, "create")[1].index("--body") + 1]


def test_no_send_back_means_no_review_card_and_no_git_or_gh_call(board, run1, monkeypatch):
    board["cards"][CARD] = "done"
    board["prs"] = [PR]
    decisions.create("feedback", CARD, head="old")  # offered, never sent
    fire(monkeypatch, "stop")
    assert [c[0] for c in board["calls"] if c[0] in ("git", "gh")] == []
    assert calls(board, "create") == []


def test_the_head_that_was_reviewed_is_not_a_revision(revised, monkeypatch):
    sent_back(CARD, "abc")
    fire(monkeypatch, "stop")
    assert calls(revised, "create") == []


@pytest.mark.parametrize("fault", ["dirty", "unpushed", "draft"])
def test_unfinished_work_is_not_ready_and_a_stop_only_logs_it(revised, monkeypatch, fault):
    if fault == "dirty":
        revised["dirty"] = " M x.py"
    elif fault == "unpushed":
        revised["head"] = "newer"
    else:
        revised["prs"] = [{**PR, "isDraft": True}]
    assert fire(monkeypatch, "stop") == 0
    assert calls(revised, "create") == [] and revised["cards"][CARD] == "done"
    assert "no re-review yet" in runs.log_path().read_text()


def test_a_missing_worktree_is_logged_and_nothing_is_made(revised, monkeypatch, tmp_path):
    core.save_json(runs.run_dir(CARD) / "run.json", {**RUN, "worktree": str(tmp_path / "gone")})
    fire(monkeypatch, "stop")
    assert calls(revised, "create") == [] and "worktree gone" in runs.log_path().read_text()


def test_a_stale_build_request_cannot_merge(revised, monkeypatch):
    stale = decisions.create("build", CARD, head="old", status="open")["id"]
    fire(monkeypatch, "stop")
    decisions.execute(stale)
    assert decisions.load(stale)["status"] == "stale"
    assert not [c for c in revised["calls"] if c[:3] == ["gh", "pr", "merge"]]


def test_launch_asks_for_the_runs_topic_before_subscribing_in_it(board, clone, monkeypatch):
    order = []
    monkeypatch.setattr(launcher, "topic", lambda card, repo, title, issue=None, branch=None:
                        order.append(("topic", card, repo, title, branch)))
    real = core.subscribe
    monkeypatch.setattr(core, "subscribe", lambda card, ledger=None: (order.append(("subscribe", card, ledger)),
                                                                      real(card, ledger)))
    card = launch(clone)["card"]
    assert order[:2] == [("topic", card, "o/r", "Fix the thing", "fix/x"), ("subscribe", card, card)]


def test_the_run_hook_settles_a_question_answered_in_the_pane(board, run1, monkeypatch):
    rid = decisions.create("permission", CARD, card={"command": "ls", "why": "x"})["id"]
    fire(monkeypatch, "prompt", hook_event_name="UserPromptSubmit", prompt="carry on")
    assert decisions.load(rid)["outcome"] == "Ended: the builder moved on in the pane. Nothing was sent."
    assert board["calls"] == []


def test_hooks_and_a_verified_pr_leave_observations_for_the_status_message(board, run1, monkeypatch):
    progress.launched(CARD, run1, "sha")
    fire(monkeypatch, "prompt", hook_event_name="UserPromptSubmit", prompt="hi")
    fire(monkeypatch, "prompt", hook_event_name="PostToolUse", tool_name="Bash")
    fire(monkeypatch, "stop", hook_event_name="Stop")  # no pull request yet: not review-ready
    assert sorted(p.name for p in progress.activity(CARD).iterdir()) == ["launched", "prompt", "stop", "tool"]
    board["prs"] = [PR]
    fire(monkeypatch, "stop", hook_event_name="Stop")  # adhoc.complete: the ad-hoc run's verified completion
    assert board["cards"][CARD] == "done"
    assert (progress.activity(CARD) / "review").read_text() == PR["url"]


def test_a_merged_pr_is_not_called_ready_for_review(board, run1, monkeypatch):
    progress.launched(CARD, run1, "sha")
    board["prs"] = [PR | {"state": "MERGED"}]
    fire(monkeypatch, "stop", hook_event_name="Stop")
    assert board["cards"][CARD] == "done" and not (progress.activity(CARD) / "review").exists()


# host_block (#96): the host shows a block no hook reported, as a logged-out agent runs no hooks

AUTH = {"app": "claude-code", "state": "blocked", "kind": "auth", "msg": "Login reached its time limit · Please run /login"}


@pytest.fixture
def issue_run(board, monkeypatch, tmp_path):
    """An issue run on herdr-core whose terminal shows board["hc"] as its status; its links file in a git dir."""
    git_dir, worktree = tmp_path / "gitdir", tmp_path / "wt220"
    git_dir.mkdir()
    worktree.mkdir()
    link = {"card": "t_220", "repo": "o/r", "issue": 220, "title": "T", "pane": "muster-r-220", "workspace": str(worktree),
            "worktree": str(worktree), "branch": "muster/220", "base": "main", "host": "herdr-core"}
    (git_dir / core.CARD_FILE).write_text(json.dumps(link))
    record = core.intake_dir() / "t_220" / "launch.json"
    core.save_json(record, {"card": "t_220", "repo": "o/r", "issue": 220, "launch": {
        "pane": "muster-r-220", "path": str(worktree), "host": "herdr-core", "name": "muster-r-220"}})
    board["cards"]["t_220"] = "ready"
    board["hc"] = AUTH
    monkeypatch.setattr(core, "display", lambda text, prose=False: text)  # Hermes's redaction: not importable here
    inner = core.run

    def run(argv):
        if argv[:2] == ["hc", "get"]:
            board["calls"].append(argv)
            if board["hc"] is None:  # the pane closed
                raise core.CommandError('hc get: exit 1\n{"error": {"kind": "not_found"}}')
            return json.dumps({"address": "t1", "name": "muster-r-220", "state": "live", "status": board["hc"],
                               "status_ms": 5, "labels": {}, "foreground": {"argv": ["claude"], "cwd": str(worktree)}})
        if argv[:1] == ["git"] and argv[-1] == "--absolute-git-dir":
            return f"{git_dir}\n"
        return inner(argv)
    monkeypatch.setattr(core, "run", run)
    return {"git_dir": git_dir, "record": record}


def flag_of(issue_run):
    return json.loads(issue_run["record"].read_text()).get("host_blocked")


def test_a_logged_out_issue_run_is_blocked_with_the_hosts_reason_on_the_second_flush_and_unblocked_after(board,
                                                                                                         issue_run):
    runs.flush()
    assert calls(board, "create") == [] and flag_of(issue_run) == "seen"  # one sighting: a late hook may still come
    runs.flush()
    assert board["cards"] == {"t_220": "ready", "t_wait1": "blocked"}
    assert block_text(board, "t_wait1") == "The agent is blocked: auth: Login reached its time limit · Please run /login."
    assert flag_of(issue_run) is True
    runs.flush()
    assert board["blocks"] == {"t_wait1": 1}  # still blocked: reported once
    board["hc"] = {"app": "claude-code", "state": "working"}
    runs.flush()
    assert board["cards"] == {"t_220": "ready", "t_wait1": "archived"}
    assert flag_of(issue_run) is False and not (issue_run["git_dir"] / core.WAIT_KIND).exists()


@pytest.mark.parametrize("kind, after", [("codex", "blocked"), ("claude", "ready")])
def test_an_issue_run_on_codex_whose_agent_left_is_ended_by_the_host_check(board, issue_run, kind, after):
    record = json.loads(issue_run["record"].read_text())
    core.save_json(issue_run["record"], {**record, "launch": {**record["launch"], "kind": kind}})
    board["hc"] = None
    runs.flush()
    assert board["cards"] == {"t_220": after}  # claude: its own SessionEnd hook reports an end, as before
    if kind == "codex":
        assert block_text(board, "t_220") == "The agent's session ended before it opened a pull request."


def test_an_open_wait_holds_off_the_codex_gone_agent_check(board, issue_run):
    record = json.loads(issue_run["record"].read_text())
    core.save_json(issue_run["record"], {**record, "launch": {**record["launch"], "kind": "codex"}})
    (issue_run["git_dir"] / core.WAIT_KIND).write_text("t_wait9")  # the hook's own wait: the hook closes it
    board["hc"] = None
    runs.flush()
    assert board["cards"] == {"t_220": "ready"}


@pytest.mark.parametrize("after", [None, {"app": "claude-code", "state": "error"}])
def test_a_gone_pane_or_an_unknown_status_is_no_news_the_block_card_stays(board, issue_run, after):
    runs.flush()
    runs.flush()
    board["hc"] = after
    runs.flush()
    runs.flush()
    assert board["cards"]["t_wait1"] == "blocked" and calls(board, "archive") == [] and flag_of(issue_run) is True


def test_a_hook_one_flush_late_opens_its_own_card_and_the_sighting_is_dropped(board, issue_run):
    runs.flush()
    (issue_run["git_dir"] / core.WAIT_KIND).write_text("t_wait9")  # the hook's own wait, with its question
    board["cards"]["t_wait9"] = "blocked"
    runs.flush()
    runs.flush()
    assert calls(board, "create") == [] and flag_of(issue_run) is False


def test_a_block_the_human_closed_while_the_host_still_shows_it_is_not_paged_again(board, issue_run):
    runs.flush()
    runs.flush()
    (issue_run["git_dir"] / core.WAIT_KIND).unlink()  # the human typed: the prompt hook archived it
    board["cards"]["t_wait1"] = "archived"
    runs.flush()
    runs.flush()
    assert len(calls(board, "create")) == 1 and flag_of(issue_run) is True
    board["hc"] = {"app": "claude-code", "state": "working"}
    runs.flush()
    assert flag_of(issue_run) is False and runs.pending("t_220") == [] and len(calls(board, "create")) == 1


def test_the_hosts_reason_is_one_capped_displayed_line_without_a_doubled_stop(board, issue_run, monkeypatch):
    monkeypatch.setattr(core, "display", lambda text, prose=False: "<" + text + ">")
    board["hc"] = AUTH | {"msg": "Login expired.\n\nRun /login " + "x" * 400 + "."}
    runs.flush()
    runs.flush()
    text = block_text(board, "t_wait1")
    assert text.startswith("The agent is blocked: <auth: Login expired. Run /login x") and "\n" not in text
    assert text.endswith(">.") and len(text) < 340


def test_a_recover_keeps_the_host_check_flag(board, issue_run, monkeypatch):
    record = json.loads(issue_run["record"].read_text())  # loaded before the host check flags it
    record["title"] = "T"
    record["launch"].update(branch="muster/220", workspace="w", base="main")
    runs.flush()
    runs.flush()
    monkeypatch.setattr(launcher, "pull_requests", lambda repo, branch: [])
    monkeypatch.setattr(launcher, "ensure", lambda rec, save, *rest, **kw: save(rec) or "working")
    monkeypatch.setattr(core, "kanban", lambda *args: "")
    intake.relaunch(record, issue_run["record"].parent, {})
    assert flag_of(issue_run) is True


def test_a_block_a_hook_reported_is_not_reported_twice_nor_closed_by_the_host_check(board, issue_run):
    (issue_run["git_dir"] / core.WAIT_KIND).write_text("t_wait9")
    board["cards"]["t_wait9"] = "blocked"
    runs.flush()
    board["hc"] = {"app": "claude-code", "state": "idle"}
    runs.flush()
    assert calls(board, "create") == [] and calls(board, "archive") == [] and board["cards"]["t_wait9"] == "blocked"


@pytest.mark.parametrize("why", ["retired", "ledger-done", "worktree-gone"])
def test_the_host_check_skips_an_issue_run_that_is_not_live(board, issue_run, why):
    if why == "retired":
        core.save_json(issue_run["record"], json.loads(issue_run["record"].read_text()) | {"retired": {"reason": "x"}})
    elif why == "ledger-done":
        board["cards"]["t_220"] = "done"
    else:
        (issue_run["git_dir"].parent / "wt220").rmdir()
    runs.flush()
    assert calls(board, "create") == [] and not [c for c in board["calls"] if c[:1] == ["hc"]]


def test_an_adhoc_runs_host_block_closes_its_own_wait_when_the_agent_leaves_blocked(board, run1):
    board["agent"] = "blocked"
    runs.flush()
    runs.flush()
    assert board["blocks"] == {"t_wait1": 1} and runs.load(CARD)["host_blocked"] is True
    runs.flush()
    assert board["blocks"] == {"t_wait1": 1}
    board["agent"] = "working"
    runs.flush()
    assert board["cards"]["t_wait1"] == "archived" and runs.load(CARD)["host_blocked"] is False


def test_standalone_a_logged_out_run_shows_under_blocked_in_decisions_list(standalone_home, tmp_path, monkeypatch,
                                                                           capsys):
    import muster.cli as cli
    import muster.ledger as ledger

    assert cli.standalone(["decisions", "list", "--json"]) == 0  # loads the files backend's config
    assert "blocked" in json.loads(capsys.readouterr().out)
    card = json.loads(core.kanban("create", "--json", "--", "T"))["id"]
    git_dir, worktree = tmp_path / "gitdir", tmp_path / "wt220"
    git_dir.mkdir()
    worktree.mkdir()
    (git_dir / core.CARD_FILE).write_text(json.dumps({"card": card, "repo": "o/r", "issue": 220, "title": "T",
                                                      "pane": "p", "workspace": "w", "worktree": str(worktree)}))
    core.save_json(core.intake_dir() / card / "launch.json", {"card": card, "repo": "o/r", "issue": 220, "launch": {
        "pane": "p", "path": str(worktree), "host": "herdr-core", "name": "p"}})

    def run(argv):
        if argv[:2] == ["hc", "get"]:
            return json.dumps({"address": "t1", "name": "p", "state": "live", "status": AUTH, "status_ms": 5,
                               "labels": {}, "foreground": {"argv": ["claude"], "cwd": str(worktree)}})
        assert argv[:1] == ["git"] and argv[-1] == "--absolute-git-dir", argv
        return f"{git_dir}\n"
    monkeypatch.setattr(core, "run", run)
    runs.flush()
    runs.flush()
    assert cli.standalone(["decisions", "list", "--json"]) == 0
    [blocked] = json.loads(capsys.readouterr().out)["blocked"]
    assert blocked["reason"] == "The agent is blocked: auth: Login reached its time limit · Please run /login."
    assert ledger.load(config.settings["board"], card)["status"] == "ready"


ASKED = f"/bin/muster hook --card {CARD} notification <<'MUSTER_QUESTION'\nWhich file name?\nMUSTER_QUESTION"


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
