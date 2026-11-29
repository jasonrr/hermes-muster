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


def test_every_kind_has_an_adapter_with_the_contract(tmp_path):
    for kind in config.KINDS:
        adapter = core.adapter(kind)
        assert isinstance(adapter.NAME, str) and isinstance(adapter.DIALOG, bool)
        assert adapter.command("", HOOK, Path("/r/settings.json"))[0] == kind
        assert all(isinstance(pair, str) and "=" in pair for pair in adapter.env(HOOK))
        adapter.write(HOOK, tmp_path / f"{kind}.json", None, cwd=str(tmp_path))  # every adapter takes cwd
        assert (tmp_path / f"{kind}.json").exists() == (kind == "claude")  # only Claude's hooks live in a file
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


CONTRACT = {"tools": ["Bash", "Read"], "hidden": ["/Users/me", "/data"],
            "reads": ["/Users/me/wt", "/Users/me/clone/.git", "/data/runs/t_1/cache"],
            "writes": ["/Users/me/wt", "/data/runs/t_1/cache"], "locked": ["/Users/me/wt/.git"],
            "network": [], "loopback": False}


def flags(argv):
    """-c values by key: {"permissions.muster": "{...}", ...}."""
    return dict(v.split("=", 1) for f, v in zip(argv, argv[1:]) if f == "-c")


def profile_of(argv):
    return tomllib.loads(f"v = {flags(argv)['permissions.' + codex.PROFILE]}")["v"]


def role_argv(tmp_path, contract=CONTRACT, model=""):
    wt = tmp_path / "wt"
    wt.mkdir(exist_ok=True)
    settings = tmp_path / "settings.json"
    codex.write(HOOK, settings, contract, cwd=str(wt))
    return codex.command(model, HOOK, settings, contract["tools"], cwd=str(wt))


def test_a_codex_role_compiles_the_contract_into_one_permission_profile(tmp_path):
    argv = role_argv(tmp_path)
    got = flags(argv)
    assert tomllib.loads(f"v = {got['default_permissions']}")["v"] == codex.PROFILE
    assert profile_of(argv) == {
        "filesystem": {"/": "read", "/Users/me": "deny", "/data": "deny", str(codex.home()): "deny",
                       "/Users/me/wt": "write", "/Users/me/clone/.git": "read", "/data/runs/t_1/cache": "write",
                       "/Users/me/wt/.git": "read"},
        "network": {"enabled": False}}
    assert got["approval_policy"] == '"never"'
    assert "features.network_proxy" not in got and "mcp_servers" not in got  # conftest's CODEX_HOME has no config


def test_codex_home_is_denied_even_outside_home_and_a_relative_one_is_resolved(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "opt-codex"))  # tmp_path is not under the home folder
    assert profile_of(role_argv(tmp_path))["filesystem"][str((tmp_path / "opt-codex").resolve())] == "deny"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CODEX_HOME", "rel")
    assert codex.home() == (tmp_path / "rel").resolve()


def test_a_symlinked_rule_path_is_also_ruled_by_its_real_path(tmp_path):
    real = tmp_path / "real-hidden"
    real.mkdir()
    link = tmp_path / "hidden-link"
    link.symlink_to(real)
    fs = profile_of(role_argv(tmp_path, {**CONTRACT, "hidden": [str(link)]}))["filesystem"]
    assert fs[str(link)] == fs[os.path.realpath(real)] == "deny"


def test_a_symlinked_write_path_gets_one_rule_by_its_real_path(tmp_path):
    real = tmp_path / "real-run"
    real.mkdir()
    link = tmp_path / "run-link"
    link.symlink_to(real)
    fs = profile_of(role_argv(tmp_path, {**CONTRACT, "writes": [str(link / "out")]}))["filesystem"]
    assert fs[os.path.realpath(real / "out")] == "write" and str(link / "out") not in fs


def test_a_write_path_through_a_worktree_link_that_leaves_the_worktree_is_refused(tmp_path):
    wt, outside = tmp_path / "wt", tmp_path / "outside"
    (wt / "docs").mkdir(parents=True)
    outside.mkdir()
    (wt / "docs" / "plans").symlink_to(outside)
    (wt / "docs" / "inner").mkdir()
    (wt / "docs" / "fine").symlink_to(wt / "docs" / "inner")
    with pytest.raises(core.LaunchError, match="docs/plans"):
        codex.write(HOOK, tmp_path / "s.json", {**CONTRACT, "writes": [str(wt / "docs/plans/x")]}, cwd=str(wt))
    assert not (tmp_path / "s.json").exists()
    codex.write(HOOK, tmp_path / "s.json", {**CONTRACT, "writes": [str(wt / "docs/fine/x")]}, cwd=str(wt))  # stays inside


def test_a_write_path_that_is_a_link_is_refused_and_a_linked_parent_is_ruled_by_its_real_path(tmp_path):
    run, target = tmp_path / "run", tmp_path / "elsewhere"
    (run / "cache" / "tmp").mkdir(parents=True)
    target.mkdir()
    contract = {**CONTRACT, "writes": [str(run / "cache")]}
    settings = tmp_path / "s.json"
    (run / "cache" / "tmp").rmdir()
    (run / "cache" / "tmp").symlink_to(target)  # (b) the TMPDIR inside the cache
    with pytest.raises(core.LaunchError, match="must not be a link"):
        codex.write(HOOK, settings, contract, cwd=str(tmp_path / "wt"))
    (run / "cache" / "tmp").unlink()
    (run / "cache").rmdir()
    (run / "cache").symlink_to(target)  # (a) the cache swapped by agent-written code
    with pytest.raises(core.LaunchError, match="must not be a link"):
        codex.write(HOOK, settings, contract, cwd=str(tmp_path / "wt"))
    assert not settings.exists()
    parent = tmp_path / "linked-home"
    parent.symlink_to(tmp_path / "real-home")
    (tmp_path / "real-home" / "cache").mkdir(parents=True)
    fs = profile_of(role_argv(tmp_path, {**CONTRACT, "writes": [str(parent / "cache")]}))["filesystem"]
    assert fs[os.path.realpath(parent / "cache")] == "write" and str(parent / "cache") not in fs  # (c)


def test_a_contract_that_names_its_codex_home_uses_it_not_the_environment(tmp_path, monkeypatch):
    home = tmp_path / "launch-home"
    home.mkdir()
    (home / "config.toml").write_text('[mcp_servers.exa]\ncommand = "exa"\n')
    argv = role_argv(tmp_path, {**CONTRACT, "codex_home": str(home)})  # the environment's CODEX_HOME is conftest's
    assert profile_of(argv)["filesystem"][str(home.resolve())] == "deny"
    assert str(codex.home()) not in profile_of(argv)["filesystem"]
    assert flags(argv)["mcp_servers"] == '{"exa"={enabled=false}}'


def test_a_locked_path_that_is_also_written_stays_read_only_and_odd_paths_survive_as_toml(tmp_path):
    odd = '/a "q" \\ 😀/wt'
    contract = {**CONTRACT, "hidden": [], "reads": [odd], "writes": [odd, odd + "/out"], "locked": [odd + "/out"]}
    assert profile_of(role_argv(tmp_path, contract))["filesystem"] == {
        "/": "read", str(codex.home()): "deny", odd: "write", odd + "/out": "read"}


def test_a_codex_roles_network_is_off_or_an_allowlist_through_codexs_proxy(tmp_path):
    def network(**kw):
        argv = role_argv(tmp_path, {**CONTRACT, **kw})
        return profile_of(argv)["network"], flags(argv).get("features.network_proxy")
    assert network() == ({"enabled": False}, None)
    assert network(network=["pypi.org"]) == ({"enabled": True, "domains": {"pypi.org": "allow"}}, "true")
    assert network(loopback=True) == ({"enabled": True, "domains": {}, "allow_local_binding": True}, "true")


def test_a_codex_role_never_passes_sandbox_profile_or_the_bypass_and_keeps_the_plain_runs_flags(tmp_path):
    argv = role_argv(tmp_path, model="gpt-6-sol")
    plain = codex.command("gpt-6-sol", HOOK, tmp_path / "settings.json", cwd=str(tmp_path / "wt"))
    for banned in ("--sandbox", "-s", "--profile", "-p", "--dangerously-bypass-approvals-and-sandbox",
                   "--full-auto", "--yolo"):
        assert banned not in argv
    assert not any(a.startswith(("--sandbox=", "--profile=")) for a in argv)
    assert argv[-1] == "--dangerously-bypass-hook-trust"
    assert argv[:len(plain) - 2] == plain[:-2]  # model, update check, trusted folder and hooks exactly as a plain run
    assert plain[-1] == "--dangerously-bypass-approvals-and-sandbox"  # a plain run is unchanged


def test_a_codex_role_turns_off_every_mcp_server_in_one_table_and_apps_plugins_and_web_search(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    home.mkdir()
    (home / "config.toml").write_text('model = "x"\n[mcp_servers.exa]\ncommand = "exa"\n'
                                      '[mcp_servers."a.b"]\ncommand = "ab"\n[mcp_servers."c d"]\ncommand = "cd"\n')
    monkeypatch.setenv("CODEX_HOME", str(home))
    argv = role_argv(tmp_path)
    for feature in ("plugins", "apps", "computer_use", "browser_use", "in_app_browser"):
        assert any(f == "--disable" and v == feature for f, v in zip(argv, argv[1:]))
    got = flags(argv)
    assert got["web_search"] == '"disabled"'
    assert [v for f, v in zip(argv, argv[1:]) if f == "-c" and v.startswith("mcp_servers")] == [
        f"mcp_servers={got['mcp_servers']}"]  # one flag, never a dotted key
    assert tomllib.loads(f"v = {got['mcp_servers']}")["v"] == {
        "exa": {"enabled": False}, "a.b": {"enabled": False}, "c d": {"enabled": False}}


def test_mcp_ids_none_without_a_config_skip_what_is_not_a_server_and_refuse_a_malformed_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "none"))
    assert codex.mcp_ids() == [] == codex.mcp_ids(codex.home())
    home = tmp_path / "codex"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    (home / "config.toml").write_text('mcp_servers = "x"\n')
    assert codex.mcp_ids() == []
    (home / "config.toml").write_text('[mcp_servers]\nodd = 1\n[mcp_servers.exa]\ncommand = "exa"\n')
    assert codex.mcp_ids() == ["exa"]
    (home / "config.toml").write_text("[mcp_servers\n")
    with pytest.raises(core.LaunchError, match="config.toml"):
        codex.mcp_ids()
    (home / "config.toml").write_bytes(b"\xff\xfe")
    with pytest.raises(core.LaunchError, match="config.toml"):
        codex.mcp_ids()


@pytest.mark.parametrize("make", [lambda p: p.mkdir(), lambda p: p.write_text("x"), lambda p: p.symlink_to("/nowhere")])
def test_a_codex_role_is_refused_in_a_worktree_that_ships_codex_settings(tmp_path, make):
    wt = tmp_path / "wt"
    wt.mkdir()
    make(wt / ".codex")
    with pytest.raises(core.LaunchError, match=r"\.codex.*Codex settings"):
        codex.write(HOOK, tmp_path / "settings.json", CONTRACT, cwd=str(wt))
    assert not (tmp_path / "settings.json").exists()


def test_a_codex_role_without_its_worktree_is_refused_and_a_plain_run_writes_nothing(tmp_path):
    with pytest.raises(core.LaunchError, match="worktree"):
        codex.write(HOOK, tmp_path / "s.json", CONTRACT)
    codex.write(HOOK, tmp_path / "s.json", None)
    codex.write(HOOK, tmp_path / "s.json", None, cwd=str(tmp_path))
    assert not (tmp_path / "s.json").exists()
