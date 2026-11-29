import argparse
import re
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from muster import cli, config

ROOT = Path(__file__).resolve().parent.parent


class StubCtx:
    def get_config(self, key, default):
        return default


def parse(argv):
    parser = argparse.ArgumentParser()
    cli.setup(parser)
    return parser.parse_args(argv)


@pytest.mark.parametrize(
    "argv",
    [
        ["tick", "--dry-run"],
        ["recover", "c1", "--adopt"],
        ["hook", "notification"],
        ["hook", "done", "https://github.com/o/r/pull/1"],
        ["hook", "duplicate", "494", "same"],
        ["launch", "--cwd", ".", "--branch", "feat/x", "--title", "t", "--brief", "b"],
        ["launch", "--cwd", ".", "--branch", "feat/x", "--title", "t", "--plan", "p"],
        ["launch", "--cwd", ".", "--branch", "feat/x", "--title", "t", "--design", "d.md"],
        ["open", "--cwd", ".", "--label", "x"],
        ["recommend", "t_1", "--pr", "u", "--head", "h", "--choice", "send-back", "--review", "r", "--feedback", "f",
         "--activation", "a"],
    ],
)
def test_parser_accepts(argv):
    assert parse(argv).muster_command == argv[0]


@pytest.fixture
def stub_intake(monkeypatch):
    stub = types.SimpleNamespace(tick=lambda args: 7)
    monkeypatch.setitem(sys.modules, "muster.intake", stub)
    return stub


def test_main_returns_stub_exit_code(stub_intake):
    assert cli.main(parse(["tick"]), StubCtx()) == 7


@pytest.mark.parametrize(
    "argv, module, expected",
    [(["hook", "stop"], "events", 0), (["hook", "done"], "events", 1), (["tick"], "intake", 2)],
)
def test_main_config_error(monkeypatch, argv, module, expected):
    def boom(args):
        raise config.ConfigError("nope")

    stub = types.SimpleNamespace(tick=boom, hook=boom)
    monkeypatch.setitem(sys.modules, f"muster.{module}", stub)
    assert cli.main(parse(argv), StubCtx()) == expected


@pytest.mark.parametrize("argv, expected", [(["hook", "notification"], 0), (["hook", "done"], 1),
                                            (["hook", "duplicate", "494", "different"], 1)])
def test_main_hook_bug_never_fails_the_agent_but_done_says_so(monkeypatch, argv, expected):
    def boom(args):
        raise AttributeError("bug")

    monkeypatch.setitem(sys.modules, "muster.events", types.SimpleNamespace(hook=boom))
    assert cli.main(parse(argv), StubCtx()) == expected


def test_a_bug_in_a_subcommand_reaches_the_caller_not_swallowed(monkeypatch):
    def boom(args):
        raise AttributeError("bug")

    monkeypatch.setitem(sys.modules, "muster.intake", types.SimpleNamespace(tick=boom))
    with pytest.raises(AttributeError, match="bug"):  # only a hook swallows a bug (test above)
        cli.main(parse(["tick"]), StubCtx())


WIRED = {"tick": "intake.tick", "recover": "intake.recover", "launch": "adhoc.launch", "flush": "runs.flush",
         "hook": "events.hook", "cleanup": "cleanup.cleanup", "open": "cleanup.open_workspace",
         "recommend": "decisions.recommend", "recommend-design": "decisions.recommend_design",
         "decisions": "inbox.main", "ledger": "inbox.ledger_cmd"}


def test_every_subcommand_is_wired_to_its_own_function():
    assert {name: ".".join(target) for name, target in cli.SUBCOMMANDS.items()} == WIRED
    for target in WIRED.values():
        module, fn = target.split(".")
        assert callable(getattr(importlib.import_module(f"muster.{module}"), fn))


def test_root_loads_as_package_and_dispatches(monkeypatch):
    name = "hermes_plugins.muster_x"
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "hermes_plugins", types.ModuleType("hermes_plugins"))
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    calls = {}

    class Ctx(StubCtx):
        def register_cli_command(self, **kw):
            calls.update(kw)

        def register_skill(self, name, path, description=""):
            calls.setdefault("skills", {})[name] = path
            calls.setdefault("descriptions", {})[name] = description

    ctx = Ctx()
    module.register(ctx)
    # The skills are the prompt files themselves, and Hermes reads each one's name from its frontmatter.
    assert calls["skills"] == {"escalation": ROOT / "prompts" / "escalation.md", "dispatch": ROOT / "prompts" / "dispatch.md",
                               "review-standard": ROOT / "prompts" / "review-standard.md"}
    for skill, path in calls["skills"].items():
        assert path.read_text().startswith(f"---\nname: {skill}\ndescription: ")
        assert calls["descriptions"][skill] == re.search(r"^description: (.+)$", path.read_text(), re.M).group(1)
    monkeypatch.setitem(
        sys.modules, f"{name}.muster.intake", types.SimpleNamespace(tick=lambda args: 9)
    )
    try:
        assert calls["handler_fn"](parse(["tick"])) == 9
    finally:
        for key in [k for k in sys.modules if k.startswith(f"{name}.")]:
            sys.modules.pop(key, None)


def test_recommend_needs_a_valid_choice():
    with pytest.raises(SystemExit):
        parse(["recommend", "t_1", "--pr", "u", "--head", "h", "--choice", "ship", "--review", "r"])


def test_recommend_dispatches_to_decisions(monkeypatch):
    monkeypatch.setitem(sys.modules, "muster.decisions", types.SimpleNamespace(recommend=lambda args: 1))
    args = parse(["recommend", "t_1", "--pr", "u", "--head", "h", "--choice", "merge", "--review", "r",
                  "--activation", "a"])
    assert cli.main(args, StubCtx()) == 1


def test_recommend_design_takes_its_choices_and_dispatches_to_decisions(monkeypatch):
    with pytest.raises(SystemExit):
        parse(["recommend-design", "t_1", "--proposal", "v1:abc", "--choice", "merge", "--review", "r"])
    monkeypatch.setitem(sys.modules, "muster.decisions", types.SimpleNamespace(recommend_design=lambda args: 7))
    args = parse(["recommend-design", "t_1", "--proposal", "v1:abc", "--choice", "revise", "--review", "r",
                  "--feedback", "f"])
    assert (args.proposal, args.feedback) == ("v1:abc", "f") and cli.main(args, StubCtx()) == 7


def test_launch_takes_an_agent_kind_for_one_run():
    base = ["launch", "--cwd", ".", "--branch", "feat/x", "--title", "t", "--brief", "b"]
    assert parse(base).agent is None
    assert parse([*base, "--agent", "omp"]).agent == "omp"
    with pytest.raises(SystemExit):
        parse([*base, "--agent", "gemini"])


def test_hook_duplicate_takes_only_same_or_different():
    assert parse(["hook", "duplicate", "494", "different"]).verdict == "different"
    with pytest.raises(SystemExit):
        parse(["hook", "duplicate", "494", "maybe"])
