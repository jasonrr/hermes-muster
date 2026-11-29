import json
import shlex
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
        assert shlex.split(hooks[name]["command"].removesuffix(" || exit 0")) == [*HOOK, event]
    assert hooks["PermissionRequest"]["command"].endswith(" || exit 0")
    assert set(codex.HOOKS) == {"UserPromptSubmit", "PostToolUse", "Stop", "PermissionRequest"}  # no SessionEnd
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


def test_the_extension_maps_each_harness_event_to_a_muster_hook():
    text = pi.EXTENSION.read_text()
    for name in ("input", "before_agent_start", "tool_result", "agent_settled", "session_stop", "session_shutdown",
                 "prompt", "stop", "session-end", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"):
        assert f'"{name}"' in text, name
    for snippet in ("process.env.MUSTER_HOOK", "TIMEOUT_MS = 30_000", 'e.reason === "quit"', "process.kill(-child.pid"):
        assert snippet in text, snippet
