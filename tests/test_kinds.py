import json
import os
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from muster import claude, codex, config, core, omp, pi

HOOK = ["/opt/my dir/muster", "hook", "--card", "t_1"]


def test_every_kind_has_an_adapter_with_the_contract():
    for kind in config.KINDS:
        adapter = core.adapter(kind)
        assert isinstance(adapter.NAME, str) and isinstance(adapter.DIALOG, bool)
        assert adapter.command("", HOOK, Path("/r/settings.json"))[0] == kind
        assert all(isinstance(pair, str) and "=" in pair for pair in adapter.env(HOOK))
    assert [core.adapter(k).DIALOG for k in config.KINDS] == [True, False, False, False]


def test_an_unknown_kind_is_a_config_error():
    with pytest.raises(config.ConfigError, match="gemini"):
        core.adapter("gemini")


def test_a_record_without_a_kind_is_claudes():
    assert core.kind_of({}) == core.kind_of(None) == "claude"
    assert core.kind_of({"kind": "pi"}) == "pi"


def test_claude_keeps_opus_when_no_model_is_given_and_writes_its_settings(tmp_path):
    settings = tmp_path / "s.json"
    assert claude.command("", HOOK, settings) == [
        "claude", "--model", "opus", "--permission-mode", "auto", "--settings", str(settings)]
    assert claude.command("sonnet", HOOK, settings)[1:3] == ["--model", "sonnet"]
    claude.write(HOOK, settings)
    assert json.loads(settings.read_text()) == claude.hook_settings(HOOK)
    contract = {"tools": ["Bash"], "reads": ["/wt"], "writes": ["/wt"], "locked": [], "network": [], "hidden": []}
    claude.write(HOOK, settings, contract)
    assert json.loads(settings.read_text()) == claude.role_settings(HOOK, contract)
    assert claude.env(HOOK) == []


def test_codex_trusts_the_runs_worktree_so_no_trust_dialog_blocks_the_launch():
    argv = codex.command("", HOOK, Path("/r/s.json"), cwd="/a b/wt")
    [value] = [v for f, v in zip(argv, argv[1:]) if f == "-c" and v.startswith("projects=")]
    assert tomllib.loads(value) == {"projects": {"/a b/wt": {"trust_level": "trusted"}}}
    assert not any(v.startswith("projects=") for v in codex.command("", HOOK, Path("/r/s.json")))
    for adapter in (claude, pi, omp):
        assert adapter.command("", HOOK, "/r/s.json", cwd="/a b/wt") == adapter.command("", HOOK, "/r/s.json")


def test_codex_emoji_in_the_worktree_path_survives_as_toml():
    cwd = "/a 😀/wt"
    argv = codex.command("", HOOK, Path("/r/s.json"), cwd=cwd)
    [value] = [v for f, v in zip(argv, argv[1:]) if f == "-c" and v.startswith("projects=")]
    assert tomllib.loads(value) == {"projects": {cwd: {"trust_level": "trusted"}}}


def test_codex_hooks_parse_as_toml_and_each_runs_muster_hook():
    argv = codex.command("gpt-6-sol", HOOK, Path("/r/s.json"))
    assert argv[:5] == ["codex", "-m", "gpt-6-sol", "-c", "check_for_update_on_startup=false"]
    assert argv[-2:] == ["--dangerously-bypass-hook-trust", "--dangerously-bypass-approvals-and-sandbox"]
    hooks = {}
    for flag, value in zip(argv, argv[1:]):
        if flag == "-c" and value.startswith("hooks."):
            name, toml = value[len("hooks."):].split("=", 1)
            [entry] = tomllib.loads(f"v = {toml}")["v"]
            [hooks[name]] = entry["hooks"]
    assert {name: h["type"] for name, h in hooks.items()} == dict.fromkeys(codex.HOOKS, "command")
    for name, event in codex.HOOKS.items():
        assert shlex.split(hooks[name]["command"]) == [*HOOK, event]
    assert set(codex.HOOKS) == {"UserPromptSubmit", "PostToolUse", "Stop"}  # no SessionEnd, no PermissionRequest
    assert codex.command("", HOOK, Path("/r/s.json"))[1:3] == ["-c", "check_for_update_on_startup=false"]
    assert codex.env(HOOK) == []


@pytest.mark.parametrize("adapter", [pi, omp])
def test_pi_and_omp_load_the_one_extension_and_carry_the_hook_as_env(adapter, tmp_path):
    assert adapter.command("", HOOK, "/r/s.json") == [adapter.NAME, "-e", str(pi.EXTENSION)]
    assert adapter.command("anthropic/claude-haiku-4-5", HOOK, "/r/s.json")[1:3] == [
        "--model", "anthropic/claude-haiku-4-5"]
    pairs = dict(pair.split("=", 1) for pair in adapter.env(HOOK))
    assert shlex.split(pairs["MUSTER_HOOK"]) == HOOK and pairs["MUSTER_AGENT"] == adapter.NAME
    adapter.write(HOOK, tmp_path / "s.json")
    assert not (tmp_path / "s.json").exists()


DRIVER = """
const mod = await import(process.argv[2]);
const handlers = {};
mod.default({ on: (name, fn) => { handlers[name] = fn; } });
const omp = process.env.MUSTER_AGENT === "omp";
const ctx = { cwd: process.argv[3], sessionManager: { getSessionId: () => "sess1" }, agent: { kind: "main" } };
await handlers[omp ? "before_agent_start" : "input"]({ prompt: "hello", text: "hello" }, ctx);
await handlers.tool_result({ toolName: "bash", input: { command: "ls" } }, ctx);
await handlers[omp ? "session_stop" : "agent_settled"]({ last_assistant_message: "done" }, ctx);
await handlers.session_shutdown({ reason: "quit" }, ctx);
await handlers.session_shutdown({ reason: "new" }, ctx);
const sub = { ...ctx, agent: { kind: "sub" } };
for (const fn of Object.values(handlers)) await fn({ prompt: "x", text: "x", reason: "quit" }, sub);
"""


def node_strips_types():
    node = shutil.which("node")
    if not node:
        return None
    out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v").split(".")
    return node if (int(out[0]), int(out[1])) >= (22, 6) else None


@pytest.mark.skipif(node_strips_types() is None, reason="node is missing or too old to strip types")
@pytest.mark.parametrize("agent", ["pi", "omp"])
def test_the_extension_sends_each_harness_event_to_the_hook_in_claudes_shape(agent, tmp_path):
    out = tmp_path / "out.txt"
    hook = tmp_path / "hook.sh"
    hook.write_text('#!/bin/sh\nprintf "%s %s\\n" "$1" "$(cat)" >> "$OUT"\n')
    hook.chmod(0o755)
    (tmp_path / "driver.mjs").write_text(DRIVER)
    subprocess.run([node_strips_types(), "--experimental-strip-types", str(tmp_path / "driver.mjs"), str(pi.EXTENSION),
                    str(tmp_path)], check=True, timeout=60, capture_output=True,
                   env={**os.environ, "MUSTER_HOOK": str(hook), "MUSTER_AGENT": agent, "OUT": str(out)})
    sent = [(line.split(" ", 1)[0], json.loads(line.split(" ", 1)[1])) for line in out.read_text().splitlines()]
    base = {"session_id": "sess1", "cwd": str(tmp_path)}
    assert sent == [  # nothing from the subagent's context at the end
        ("prompt", {"hook_event_name": "UserPromptSubmit", "prompt": "hello", **base}),
        ("prompt", {"hook_event_name": "PostToolUse", "tool_name": "bash", "tool_input": {"command": "ls"}, **base}),
        ("stop", {"hook_event_name": "Stop", "last_assistant_message": "done", **base}),
        ("session-end", {"hook_event_name": "SessionEnd", "reason": "quit", **base}),
        ("session-end", {"hook_event_name": "SessionEnd", "reason": "quit" if agent == "omp" else "clear", **base}),
    ]