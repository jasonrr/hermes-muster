import shlex
from pathlib import Path

import pytest

from muster import claude, config


def test_eight_hooks():
    h = claude.hook_settings(["hermes", "muster", "hook"])["hooks"]
    assert set(h) == {"Notification", "PreToolUse", "UserPromptSubmit", "PostToolUse",
                      "PostToolUseFailure", "SessionEnd", "Stop", "PermissionRequest"}


def test_permission_request_has_no_matcher_a_day_timeout_and_never_exits_2():
    entry = claude.hook_settings(["/opt/my dir/hermes", "muster", "hook"])["hooks"]["PermissionRequest"][0]
    assert "matcher" not in entry
    cmd = entry["hooks"][0]
    assert cmd["timeout"] == 86400
    # argparse exits 2 on a usage error, and exit 2 from this hook is a deny
    assert cmd["command"] == "'/opt/my dir/hermes' muster hook permission || exit 0"


def test_notification_matcher_excludes_idle_prompt():
    h = claude.hook_settings(["x"])["hooks"]
    assert h["Notification"][0]["matcher"] == claude.ASK_NOTIFICATIONS
    assert "idle_prompt" not in claude.ASK_NOTIFICATIONS
    assert h["PreToolUse"][0]["matcher"] == "AskUserQuestion"


def test_commands_end_with_event_and_are_quoted():
    h = claude.hook_settings(["/opt/my dir/hermes", "muster", "hook"])["hooks"]
    expect = {"Notification": "notification", "PreToolUse": "notification", "UserPromptSubmit": "prompt",
              "PostToolUse": "prompt", "PostToolUseFailure": "prompt", "SessionEnd": "session-end",
              "Stop": "stop"}
    for key, event in expect.items():
        cmd = h[key][0]["hooks"][0]
        assert shlex.split(cmd["command"]) == ["/opt/my dir/hermes", "muster", "hook", event]
        assert cmd["timeout"] == 30


def test_launch_args():
    assert claude.launch_args("opus", Path("/w/s.json")) == [
        "--model", "opus", "--permission-mode", "auto", "--settings", "/w/s.json"]


def test_ignore():
    assert claude.ignore("session-end", {"reason": "clear"})
    assert not claude.ignore("session-end", {"reason": "logout"})
    assert not claude.ignore("stop", {"reason": "clear"})


def test_detail():
    assert claude.detail({"message": "  needs \n  you "}) == "needs you"
    q = {"tool_input": {"questions": [{"question": "Which  one?"}]}}
    assert claude.detail(q) == "Which one?"
    assert claude.detail({}) == ""


def test_ask_is_the_dict_questions_of_an_ask_user_question_and_nothing_else():
    questions = [{"question": "Which?", "header": "Approval"}, "junk", 7]
    asking = {"tool_name": "AskUserQuestion", "tool_input": {"questions": questions}}
    assert claude.ask(asking) == [{"question": "Which?", "header": "Approval"}]
    assert claude.ask({**asking, "tool_name": "Bash"}) is None
    assert claude.ask({"tool_name": "AskUserQuestion", "tool_input": {"questions": ["junk"]}}) is None
    assert claude.ask({"tool_name": "AskUserQuestion", "tool_input": "x"}) is None


def test_approval_is_only_a_question_headed_approval():
    def asking(*headers):
        return {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"header": h} for h in headers]}}
    assert claude.approval(asking("Scope", "Approval")) and not claude.approval(asking("Scope", "approval"))
    assert not claude.approval({"tool_name": "Bash", "tool_input": {"questions": [{"header": "Approval"}]}})


CODER = {"tools": ["Bash", "Read", "Edit", "Write", "Glob", "Grep"], "reads": ["/wt", "/clone/.git"],
         "writes": ["/wt"], "locked": ["/wt/.git"], "network": [], "hidden": ["/Users/me", "/data"]}
DEBUGGER = {"tools": ["Bash", "Read", "Glob", "Grep"], "reads": ["/wt", "/s"], "writes": ["/s"],
            "locked": ["/wt"], "network": [], "hidden": ["/Users/me", "/data"]}


def test_role_settings_keep_the_hooks_and_add_the_wall():
    got = claude.role_settings(["muster", "hook", "--card", "t1"], CODER)
    assert got["hooks"] == claude.hook_settings(["muster", "hook", "--card", "t1"])["hooks"]
    assert got["sandbox"] == {
        "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False, "autoAllowBashIfSandboxed": True,
        "filesystem": {"denyRead": ["/Users/me", "/data"], "allowRead": ["/wt", "/clone/.git"],
                       "allowWrite": ["/wt"], "denyWrite": ["/wt/.git"]},
        "network": {"allowedDomains": [], "allowLocalBinding": False},
    }
    # CLAUDE_CODE_SUBPROCESS_ENV_SCRUB forces the permission mode back to default (seen live, Claude Code 2.1.332):
    # an interactive role pane then prompts, and the Bash tool lost GIT_CONFIG_GLOBAL.
    assert "env" not in got
    assert got["permissions"]["denyInsteadOfPrompting"] is True


def test_only_a_loopback_contract_may_bind_a_local_port():
    assert claude.role_settings(["h"], {**DEBUGGER, "loopback": True})["sandbox"]["network"]["allowLocalBinding"] is True
    assert claude.role_settings(["h"], DEBUGGER)["sandbox"]["network"]["allowLocalBinding"] is False


def test_a_coder_may_read_its_reads_and_edit_its_writes_and_nothing_is_allowed_bare():
    allow = claude.role_settings(["h"], CODER)["permissions"]["allow"]
    assert allow == ["Read(//wt/**)", "Read(//clone/.git/**)", "Edit(//wt/**)"]
    assert not {"Glob", "Grep", "Read", "Edit", "Write", "Bash"} & set(allow)  # bare Grep reads the whole disk


def test_a_role_without_edit_gets_no_edit_rule_and_edit_is_denied():
    permissions = claude.role_settings(["h"], DEBUGGER)["permissions"]
    assert permissions["allow"] == ["Read(//wt/**)", "Read(//s/**)"]
    assert permissions["deny"] == ["WebFetch", "WebSearch", "Agent", "NotebookEdit", "Edit", "Write",
                                   "Edit(//wt)", "Edit(//wt/**)"]


def test_a_planner_may_edit_only_the_plans_folder():
    planner = {**CODER, "writes": ["/wt/docs/plans", "/s"]}
    allow = claude.role_settings(["h"], planner)["permissions"]["allow"]
    assert "Edit(//wt/docs/plans/**)" in allow and "Edit(//wt/**)" not in allow


def test_the_edit_tool_is_denied_on_what_the_contract_locks():
    # The sandbox's denyWrite covers shell commands only; Edit and Write follow permission rules, and deny wins.
    assert claude.role_settings(["h"], CODER)["permissions"]["deny"] == [
        "WebFetch", "WebSearch", "Agent", "NotebookEdit", "Edit(//wt/.git)", "Edit(//wt/.git/**)"]


def test_role_launch_args_wall_the_session_off_from_user_settings_and_mcp():
    assert claude.launch_args("opus", Path("/w/s.json"), ["Bash", "Read"]) == [
        "--model", "opus", "--permission-mode", "dontAsk", "--settings", "/w/s.json",
        "--setting-sources", "", "--strict-mcp-config", "--tools", "Bash,Read"]


def test_a_role_with_write_but_not_edit_writes_only_where_it_may():
    # The debugger: a shell write can be refused by Claude Code's command check in dontAsk (seen live), so its
    # report goes through the Write tool. A bare "Edit" deny would cover Write too, so none is added.
    permissions = claude.role_settings(["h"], {**DEBUGGER, "tools": ["Bash", "Read", "Write", "Glob", "Grep"]})["permissions"]
    assert permissions["allow"] == ["Read(//wt/**)", "Read(//s/**)", "Edit(//s/**)"]
    assert permissions["deny"] == ["WebFetch", "WebSearch", "Agent", "NotebookEdit", "Edit(//wt)", "Edit(//wt/**)"]


ASK = "/Users/x/.local/bin/hermes muster hook --card t_1 notification <<'MUSTER_QUESTION'\nWhich file?\nMUSTER_QUESTION"


@pytest.mark.parametrize("command, asked", [
    (ASK, True),
    ("/opt/bin/muster hook notification < /tmp/q.txt", True),
    ("'/opt/a b/muster' hook --card t_1 notification <<'X'\nWhy?\nX", True),
    ('"/opt/a b/muster" hook notification <<\'X\'\nWhy?\nX', True),
    ("echo hi\nmuster hook notification <<'X'\nWhy?\nX", False),
    ("muster hook --card t_1 notification", True),
    ("muster hook notification 2>/dev/null < /tmp/q.txt", True),
    ("cd /wt && muster hook --card t_1 notification <q.txt; echo asked", True),
    ('git commit -m "hook notification"', False),
    ('git commit -m "muster hook notification"', False),
    ("rg hook | rg notification", False),
    ("muster hook propose notification-design.md", False),
    ("muster hook notifications", False),
    ("ls", False),
])
def test_asked_by_shell_matches_only_the_ask_commands_shape(command, asked):
    payload = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": command}}
    assert claude.asked_by_shell("prompt", payload) is asked


def test_asked_by_shell_is_only_a_tool_result_of_a_prompt_event():
    payload = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": ASK}}
    assert not claude.asked_by_shell("prompt", {**payload, "hook_event_name": "UserPromptSubmit"})
    assert not claude.asked_by_shell("notification", payload)
    assert not claude.asked_by_shell("prompt", {**payload, "tool_input": "x"})
    assert not claude.ignore("prompt", payload)  # ignore is unchanged: the handlers check the kind first


@pytest.mark.parametrize("event, raw, payload", [
    ("notification", "Which file: hello.txt or greeting.md?\n", {"message": "Which file: hello.txt or greeting.md?"}),
    ("notification", '{"message": "m", "notification_type": "idle_prompt"}', {"message": "m", "notification_type": "idle_prompt"}),
    ("notification", "42", {"message": "42"}),
    ("notification", "", {}),
    ("prompt", "not json", {}),
    ("prompt", '["a"]', {}),
])
def test_payload_reads_plain_text_as_a_notifications_message_only(event, raw, payload):
    assert claude.payload(event, raw) == payload
