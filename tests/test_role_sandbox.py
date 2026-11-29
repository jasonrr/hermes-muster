"""sandbox: a resolved contract becomes srt's settings, and a command runs inside them with a clean environment."""

import json
import shutil

import pytest

from muster import config, core, sandbox

CONTRACT = {"reads": ["/wt", "/clone/.git"], "writes": ["/wt"], "locked": ["/wt/.git"], "network": [],
            "hidden": ["/Users/me", "/data"]}


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    monkeypatch.setitem(config.settings, "srt_bin", "srt")
    monkeypatch.setattr(shutil, "which", lambda name: {"srt": "/n/bin/srt", "node": "/n/bin/node"}.get(name))


def test_profile_hides_what_the_contract_hides_and_opens_only_its_reads():
    got = sandbox.profile(CONTRACT)
    assert got == {
        "network": {"allowedDomains": [], "deniedDomains": [], "allowLocalBinding": False},
        "filesystem": {"denyRead": ["/Users/me", "/data"], "allowRead": ["/wt", "/clone/.git"],
                       "allowWrite": ["/wt"], "denyWrite": ["/wt/.git"]},
    }


def test_only_a_loopback_contract_may_bind_a_local_port():
    assert sandbox.profile({**CONTRACT, "loopback": True})["network"]["allowLocalBinding"] is True
    assert sandbox.profile(CONTRACT)["network"]["allowLocalBinding"] is False


def test_env_is_built_from_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "ghp_secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("GH_CONFIG_DIR", "/bot")
    got = sandbox.env(tmp_path, "/wt")
    assert set(got) == {"PATH", "HOME", "XDG_CACHE_HOME", "npm_config_cache", "TMPDIR", "LANG",
                        "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GH_TOKEN", "GITHUB_TOKEN"}
    assert got["HOME"] == str(tmp_path / "cache" / "home") and (tmp_path / "cache" / "home").is_dir()
    assert got["TMPDIR"] == str(tmp_path / "cache" / "tmp") and (tmp_path / "cache" / "tmp").is_dir()
    assert got["GH_TOKEN"] == "" and got["GITHUB_TOKEN"] == ""
    assert got["GIT_CONFIG_GLOBAL"] == "/dev/null" and got["GIT_CONFIG_NOSYSTEM"] == "1"
    assert "secret" not in json.dumps(got)


def test_the_worktrees_tools_are_the_ones_a_role_pane_has_first():
    assert sandbox.TOOLS == (".venv/bin", "node_modules/.bin")


def test_path_finds_the_worktrees_tools_then_the_runtime_then_the_system(tmp_path):
    assert sandbox.env(tmp_path, "/wt")["PATH"] == ("/wt/.venv/bin:/wt/node_modules/.bin:/n/bin:/opt/homebrew/bin:"
                                                    "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")


def test_a_missing_runtime_is_a_command_error(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(core.CommandError, match="srt"):
        sandbox.run("true", "/wt", CONTRACT, tmp_path, "verify")


def test_run_writes_the_profile_and_calls_srt_with_bash_c(tmp_path, monkeypatch):
    seen = {}

    def fake(argv, env=None):
        seen.update(argv=argv, env=env)
        return "out\n"
    monkeypatch.setattr(core, "run", fake)
    assert sandbox.run("pytest -q", "/w t", CONTRACT, tmp_path, "verify") == "out\n"
    profile = tmp_path / "verify.srt.json"
    assert json.loads(profile.read_text()) == sandbox.profile(CONTRACT)
    assert seen["argv"] == ["/n/bin/srt", "--settings", str(profile), "--", "bash", "-c", "cd '/w t' && pytest -q"]
    assert seen["env"] == sandbox.env(tmp_path, "/w t")
