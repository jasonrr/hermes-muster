import threading
import time
import types

import pytest

from muster import config, conversation, core, decisions, launcher

from tests import fake_hermes as fh


@pytest.fixture(autouse=True)
def topics(monkeypatch):
    monkeypatch.setitem(config.settings, "notify_topics", True)
    monkeypatch.setitem(config.settings, "notify_chat_id", "-100123")
    monkeypatch.setitem(config.settings, "notify_user_id", "42")
    monkeypatch.setattr(conversation, "WAIT", 1)
    monkeypatch.setattr(conversation, "POLL", 0.01)
    monkeypatch.setattr(decisions, "gateway_up", lambda: True)


def test_off_makes_no_reference(monkeypatch):
    monkeypatch.setitem(config.settings, "notify_topics", False)
    assert conversation.request("led1", "app#1 Title") is None
    assert conversation.load("led1") is None


def test_gateway_down_falls_back_at_once(monkeypatch):
    monkeypatch.setattr(decisions, "gateway_up", lambda: False)
    start = time.monotonic()
    ref = conversation.request("led1", "app#1 Title")
    assert time.monotonic() - start < 0.5
    assert ref["state"] == "fallback" and "gateway" in ref["why"] and ref["noticed"] is False  # still to be said
    assert conversation.target("led1")["thread_id"] is None


def test_the_gateway_fills_it_and_the_request_returns_the_thread():
    def gateway():
        end = time.monotonic() + 5  # bounded and daemon: a broken request must fail the test, not hang the run
        while (conversation.load("led1") or {}).get("state") != "pending" and time.monotonic() < end:
            time.sleep(0.01)
        conversation.swap("led1", ("pending",), state="open", thread_id="77")
    threading.Thread(target=gateway, daemon=True).start()
    ref = conversation.request("led1", "app#1 Title")
    assert ref["state"] == "open" and ref["thread_id"] == "77"
    assert ref["chat_id"] == "-100123" and ref["user_id"] == "42" and ref["platform"] == "telegram"
    assert conversation.target("led1") == {"chat_id": "-100123", "user_id": "42", "chat_type": "group",
                                           "thread_id": "77"}


def test_a_timeout_falls_back_and_a_late_create_cannot_overwrite_it():
    ref = conversation.request("led1", "app#1 Title")
    assert ref["state"] == "fallback" and "no topic" in ref["why"]
    _, ok = conversation.swap("led1", ("pending", "creating"), state="open", thread_id="9")
    assert not ok and conversation.load("led1")["state"] == "fallback"


def test_a_timeout_while_the_gateway_is_creating_the_topic_still_falls_back():
    threading.Timer(0.2, conversation.swap, ("led1", ("pending",)), {"state": "creating"}).start()
    ref = conversation.request("led1", "app#1 Title")
    assert ref["state"] == "fallback" and "no topic" in ref["why"]


def test_an_existing_reference_is_returned_unchanged():
    conversation.update("led1", state="open", thread_id="5", cards=["led1"], name="n")
    assert conversation.request("led1", "other name")["thread_id"] == "5"
    assert conversation.load("led1")["cards"] == ["led1"]


def test_request_never_raises(monkeypatch):
    def boom():
        raise OSError("disk")
    monkeypatch.setattr(decisions, "gateway_up", boom)
    assert conversation.request("led1", "n") is None


def test_target_without_a_reference_is_the_main_chat():
    assert conversation.target("nope") == {"chat_id": "-100123", "user_id": "42", "chat_type": "group",
                                           "thread_id": None}


def test_name_is_the_short_title_and_issue_or_branch_without_the_ledger(monkeypatch):
    monkeypatch.setitem(config.settings, "repos", ["o/app"])
    assert conversation.name("o/app", "Fix it", issue=4) == "Fix it · #4"
    assert conversation.name("o/app", "Thing", branch="feat/x") == "Thing · feat/x"
    assert conversation.name("o/app", "", branch="feat/x") == "feat/x"
    assert conversation.name("o/app", "app: Fix it", issue=4) == "Fix it · #4"  # the repo tag is not repeated
    assert conversation.name("o/app", "[muster] Fix it", issue=4) == "Fix it · #4"
    long = conversation.name("o/app", "Show confirmed build start and lightweight agent activity status", issue=46)
    assert long == "Show confirmed build start and lightweight… · #46"
    assert "t_" not in long and len(conversation.name("o/app", "x" * 300, issue=4)) <= 128
    assert len(conversation.name("o/app", "Fix", branch="b" * 300)) == 128  # the cap bites where the tag is long
    monkeypatch.setitem(config.settings, "repos", ["o/app", "o/web"])
    assert conversation.name("o/app", "Fix it", issue=4) == "Fix it · app#4"  # two repos: the number needs its repo


def test_unique_keeps_two_live_runs_apart():
    conversation.update("t_a", name="Fix · #4", state="open")
    assert conversation.unique("t_a", "Fix · #4") == "Fix · #4"  # its own name
    assert conversation.unique("t_b", "Fix · #4") == "Fix · #4 (2)"
    conversation.update("t_b", name="Fix · #4 (2)", state="open")
    assert conversation.unique("t_c", "Fix · #4") == "Fix · #4 (3)"
    conversation.update("t_a", state="deleted")
    assert conversation.unique("t_c", "Fix · #4") == "Fix · #4"  # a deleted topic's name is free again
    conversation.update("t_d", name="x" * 128, state="open")
    assert conversation.unique("t_e", "x" * 128) == "x" * 122 + " (2)"  # the suffix still fits the limit


def test_add_card_is_idempotent_and_a_no_op_without_a_reference():
    conversation.add_card("nope", "c1")
    assert conversation.load("nope") is None
    conversation.update("led1", state="open", thread_id="5", cards=[])
    conversation.add_card("led1", "c1")
    conversation.add_card("led1", "c1")
    assert conversation.load("led1")["cards"] == ["c1"]


def test_finish_closes_only_an_open_topic():
    conversation.update("led1", state="open", thread_id="5")
    conversation.finish("led1")
    assert conversation.load("led1")["state"] == "closing"
    conversation.update("led2", state="fallback")
    conversation.finish("led2")
    assert conversation.load("led2")["state"] == "fallback"
    conversation.finish("nope")
    assert conversation.load("nope") is None


def test_active_skips_deleted_and_settled_fallbacks():
    conversation.update("a", state="open", thread_id="1")
    conversation.update("b", state="deleted", thread_id="2")
    conversation.update("h", state="closed", thread_id="4")  # its ledger may be archived later
    conversation.update("c", state="fallback", noticed=True, previous=[])
    conversation.update("d", state="fallback", noticed=False)
    conversation.update("e", state="fallback", noticed=True, previous=["3"], repaired="main")
    conversation.update("f", state="fallback", noticed=True, previous=["3"])
    (config.data_dir() / "runs" / "g").mkdir(parents=True)
    (config.data_dir() / "runs" / "g" / "conversation.json").write_text("{not json")
    conversation.update("i", state="deleted", thread_id="5", unsubscribed=False)  # its cards still to be unsubscribed
    conversation.update("j", state="deleted", thread_id="6", unsubscribed=True)
    assert sorted(r["ledger"] for r in conversation.active()) == ["a", "d", "f", "h", "i"]


def test_two_runs_subscribe_their_cards_in_their_own_topics(monkeypatch):
    subs = fh.Subs()
    monkeypatch.setattr(core, "kanban", subs)
    conversation.update("ledA", state="open", thread_id="11", cards=[])
    conversation.update("ledB", state="open", thread_id="22", cards=[])
    core.subscribe("ledA", "ledA")
    core.subscribe("waitA", "ledA")
    core.subscribe("ledB", "ledB")
    assert {c: [r["thread_id"] for r in rows] for c, rows in subs.rows.items()} == {
        "ledA": ["11"], "waitA": ["11"], "ledB": ["22"]}
    assert all(r["chat_type"] == "group" and r["chat_id"] == "-100123" for rows in subs.rows.values() for r in rows)
    assert conversation.load("ledA")["cards"] == ["ledA", "waitA"]


def test_without_a_topic_the_subscription_is_unchanged(monkeypatch):
    subs = fh.Subs()
    monkeypatch.setattr(core, "kanban", subs)
    core.subscribe("c1")
    core.subscribe("c2", "no-ref")
    conversation.update("fb", state="fallback")
    core.subscribe("c3", "fb")
    assert all("--thread-id" not in argv for argv in subs.calls)


def test_a_fallback_is_said_once_on_the_ledger(monkeypatch):
    subs = fh.Subs()
    monkeypatch.setattr(core, "kanban", subs)
    monkeypatch.setattr(decisions, "gateway_up", lambda: False)
    launcher.topic("led1", "o/app", "Fix", issue=3)
    launcher.topic("led1", "o/app", "Fix", issue=3)
    comments = [argv for argv in subs.calls if argv[0] == "comment"]
    assert comments == [("comment", "led1", "topic: not created: the Hermes gateway is not running; this run stays "
                                            "in the main chat")]
    assert conversation.load("led1")["name"] == "Fix · app#3"


def test_topics_off_a_subscription_writes_no_file(monkeypatch):
    monkeypatch.setitem(config.settings, "notify_topics", False)
    monkeypatch.setattr(core, "kanban", fh.Subs())
    core.subscribe("c1", "c1")
    assert not (config.data_dir() / "runs").exists()


def test_a_request_that_fails_after_pending_falls_back(monkeypatch):
    def broken(_seconds):
        raise OSError("interrupted")
    monkeypatch.setattr(conversation, "time", types.SimpleNamespace(monotonic=time.monotonic, sleep=broken))
    assert conversation.request("led1", "n") is None
    ref = conversation.load("led1")
    assert ref["state"] == "fallback" and "interrupted" in ref["why"]


def test_a_thread_of_another_platform_is_not_lent(monkeypatch):
    conversation.update("led1", platform="telegram", chat_id="-100123", thread_id="77", state="open")
    assert conversation.target("led1")["thread_id"] == "77"
    for state in ("closing", "closed"):
        conversation.update("led1", state=state)
        assert conversation.target("led1")["thread_id"] == "77"
    for state in ("pending", "creating", "retiring", "deleted", "fallback"):
        conversation.update("led1", state=state)
        assert conversation.target("led1")["thread_id"] is None
    conversation.update("led1", state="open")
    for key, value in {"notify_platform": "slack", "notify_chat_id": "C1", "notify_user_id": "U1"}.items():
        monkeypatch.setitem(config.settings, key, value)
    assert conversation.target("led1")["thread_id"] is None
    calls = []
    monkeypatch.setattr(core, "kanban", lambda *a: calls.append(a) or ("[]" if a[0] == "notify-list" else ""))
    with pytest.raises(core.LaunchError):  # the fake keeps no subscription to read back
        core.subscribe("t_card", "led1")
    assert "--thread-id" not in calls[0] and calls[0][calls[0].index("--chat-id") + 1] == "C1"
