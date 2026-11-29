# Codex roles and model tiers (agent kinds, PR 2)

**Goal:** a role (`--role coder|debugger`), a pipeline (`--plan`) and a design run (`--design`) run on Codex, walled by
Codex's own permission profile compiled from the same role contract Claude Code's wall takes. Pipelines and roles on a
non-claude kind map the tiers `haiku`/`sonnet`/`opus` through a new `model_tiers` setting. Role prompts drop their
Claude-only passages for other kinds. pi and omp roles stay refused (PR 3).

**Design:** docs/decisions/2026-11-29-agent-kinds.md (points 5 (Codex), 6, 7; Deviations). The approver's rulings of
2026-11-29 (end of this file) replace design point 5's per-run CODEX_HOME: a Codex role runs on the user's real
CODEX_HOME with the whole wall on the command line. Measured facts (codex 0.171) are quoted where used.

**Branch:** feat/codex-roles

**Whole-feature verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider -k "not sigterm and not pane_answering_as_the_hook"`

**Test state at task boundaries:** every test a task adds passes at the end of that task, and no existing test is red at
any boundary. A test that needs a later task is written in that later task, never earlier. Each task's Verify runs its
whole test files with no `-k` filter; run the whole-feature verify at each boundary too.

Shape of the change (no new module, no new abstraction):
- `muster/codex.py` compiles the wall (`wall`), reads the user's MCP ids (`mcp_ids`), refuses a worktree that ships
  `.codex`, and saves the role's extra flags in the run's settings file, where `claude.write` saves Claude's wall.
  `codex.command` reads them back when `tools` is given. That is the launcher's existing role signal: launcher.py:380
  passes `rec.get("tools")`, and a role's `tools` is always a non-empty list (adhoc.py:472, pipeline.py:280). So
  `command()`'s signature does not change. `write()` grows `cwd=None` on every adapter, because the `.codex` check needs
  the worktree.
- The pipeline and `adhoc.relaunch` already go through `core.adapter(kind).write/command` (adhoc.py:361,
  pipeline.py:309-311, launcher.py:380). Outside claude.py, only tests/test_roles_live.py calls `claude.role_settings` or
  `claude.launch_args`, and that is Claude's own live test. Decision 9 needs only the `cwd` growth.
- **Out of scope:** `recover --adopt` of a run from before launch records (adhoc.py:585-597) stays claude-only, as
  `config.model_for("claude")`, `kind="claude"`. Such runs predate agent kinds and are never roles.
- **No work:** paths with DEL or lone surrogates (approver ruling). `toml()` emits them as `json.dumps` does.

## Task 1
**Model tiers: the model_tiers setting, roles.tier, and the tier sites mapped**

**Exists because:** a pipeline or role on Codex today passes `haiku`/`sonnet`/`opus` to `codex -m`, which Codex rejects,
and nothing refuses that before a worktree exists.

**Model:** sonnet

**Files:**
- muster/config.py:
  - `TIERS = ("haiku", "sonnet", "opus")` after `KINDS` (config.py:49).
  - `DEFAULTS["model_tiers"] = []` after `"reviewer_model"` (config.py:38).
  - Validation in `require()`: the list-of-strings tuple (config.py:164) and a loop after the `reviewer_model` loop
    (config.py:173-176).
- plugin.yaml: a `model_tiers` entry after `reviewer_model` (plugin.yaml:36).
- muster/roles.py: new `tier(kind: str, model: str) -> str` after `reviewer_model` (roles.py:109-115), with the same
  `partition("=")` pattern.
- muster/pipeline.py:
  - `MODELS = config.TIERS` (pipeline.py:18). Add `config` to the `from . import` line, pipeline.py:16.
  - `start_session` (pipeline.py:271-279) resolves its tier before anything changes.
- muster/adhoc.py: `launch_run` checks every reachable tier right after `base, why = ...` (adhoc.py:435), before any card
  or worktree, and passes the mapped model to `launcher.plan` (adhoc.py:452-453).
- tests/test_config.py, tests/test_roles.py, tests/test_pipeline_runs.py.

Produced: `config.TIERS` and `roles.tier(kind, model)`, which raises `core.LaunchError` naming `model_tiers` and the
tier. Task 3 tests the non-claude paths of `launch_run` and `start_session`: until Task 3 lifts the refusal at
adhoc.py:404, no codex role can reach them.

Sites that resolve a tier (grep `haiku|sonnet|opus|reviewer_model` in muster/):
- Plan Model lines: pipeline.py:103, default `sonnet`.
- `roles.reviewer_model`: default `sonnet`; used at pipeline.py:394, 402, 419, 431.
- The planner's `"opus"`: pipeline.py:409.
- The branch fix's and the standby coder's `"sonnet"`: pipeline.py:424, 438.
- `launch_run`'s `tasks[0]["model"]` and the design run's `"opus"`: adhoc.py:410, 413.
- Not tier sites: adhoc.py:591 (out of scope, above) and intake.py:227 (a plain issue run).

Every pipeline session starts through `start_session`, so mapping there plus in `launch_run` covers every site.

What `launch_run` checks, by kind of launch:
- A single role (`--role coder|debugger`): only its own model, `chosen`. This is `--model`, else `agent_model` when
  `kind` is the `agent_kind`, else `""`. A `--model opus` with no `opus=` entry is refused; Task 3 tests it.
- A plan: also `sonnet` (branch fix, standby coder), `reviewer_model(repo)`, and every task's model.
- A design: also all three tiers, since the planner may write any of them.

**Steps, test-first:**

1. tests/test_config.py: add five rows to the `test_require_rejects_bad_role_settings` parametrize list
   (test_config.py:275-289):

```python
    ("model_tiers", ["sonnet"], "model_tiers"),
    ("model_tiers", ["gpt=gpt-6"], "model_tiers"),
    ("model_tiers", ["sonnet="], "model_tiers"),
    ("model_tiers", ["sonnet=two words"], "model_tiers"),
    ("model_tiers", [7], "model_tiers"),
```

   Then:
   - Add `"model_tiers"` to the key tuple of `test_role_settings_are_in_the_plugin_schema` (test_config.py:299).
   - Add this test, following `test_require_passes_when_configured` (test_config.py:83-85):

```python
def test_model_tiers_take_one_model_per_tier_name():
    config.settings.update(approver_login="me", repos=["o/a"], approver_id=7,
                           model_tiers=["sonnet=gpt-6.2-sol", "opus=gpt-6.2", "haiku=provider/small-1"])
    config.require()
```

2. tests/test_roles.py:

```python
def test_a_tier_is_claudes_own_name_and_another_kinds_model_tiers_entry(monkeypatch):
    monkeypatch.setitem(config.settings, "model_tiers", ["sonnet=gpt-6.2-sol", " opus = gpt-6.2 "])
    assert roles.tier("claude", "sonnet") == "sonnet"  # identity: model_tiers is ignored for claude
    assert roles.tier("claude", "haiku") == "haiku"
    assert roles.tier("codex", "sonnet") == "gpt-6.2-sol"
    assert roles.tier("codex", "opus") == "gpt-6.2"
    assert roles.tier("codex", "gpt-x") == "gpt-x"  # not a tier name: as given
    assert roles.tier("codex", "") == ""  # the harness's own default
    with pytest.raises(core.LaunchError, match=r"model_tiers.*haiku"):
        roles.tier("codex", "haiku")
```

3. tests/test_pipeline_runs.py: add `import muster.config as config` to the imports, then:

```python
def test_a_claude_pipeline_ignores_model_tiers(board, clone, srt, tmp_path, monkeypatch):
    monkeypatch.setitem(config.settings, "model_tiers", ["haiku=gpt-small"])
    run = launch(clone, tmp_path)
    assert pipeline.load(run["card"])["sessions"][0]["model"] == "haiku"
    assert run["launch"]["model"] == "haiku"


def test_a_missing_tier_leaves_the_session_counter_alone(board, clone, srt, tmp_path, monkeypatch):
    run = launch(clone, tmp_path)
    run, state = runs.load(run["card"]), pipeline.load(run["card"])
    run["launch"] = {**run["launch"], "kind": "codex"}  # as a codex run's record reads; model_tiers is empty
    seq = state["seq"]
    with launcher.launch_lock(runs.run_dir(run["card"])):
        with pytest.raises(core.LaunchError, match=r"model_tiers.*sonnet"):
            pipeline.start_session(run, state, "reviewer", "sonnet", "Review it.", out="/x/f.json")
    assert state["seq"] == seq and len(state["sessions"]) == 1
```

4. Implementation.

   In muster/config.py, after `KINDS`:

```python
TIERS = ("haiku", "sonnet", "opus")  # the model names plans and the pipeline write: Claude Code's own (roles.tier)
```

   In `DEFAULTS`, after `"reviewer_model"`:

```python
    "model_tiers": [],  # ["sonnet=gpt-6.2-sol"]: what haiku, sonnet, opus mean for a role or pipeline on another kind
```

   In `require()`:
   - config.py:164 becomes `for key in ("sandbox_reads", "role_prepare", "role_prepare_domains", "reviewer_model", "model_tiers"):`.
   - After the `reviewer_model` loop (config.py:176) add:

```python
    for item in settings["model_tiers"]:
        name, eq, model = item.partition("=")
        if not eq or name.strip() not in TIERS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", model.strip()):
            raise ConfigError(f"muster: model_tiers entry {item!r} is not tier=model (tier: {', '.join(TIERS)})")
```

   `/` is allowed because pi and omp name models `provider/model`, as tests/test_kinds.py's `anthropic/claude-haiku-4-5`
   does. `[7]` is refused by the list-of-strings check, whose message names the key.

   In plugin.yaml, after `reviewer_model`:

```yaml
  model_tiers: {type: list, default: [], description: "tier=model (sonnet=gpt-6.2-sol): the model a role or pipeline on an agent kind other than claude gets for haiku, sonnet or opus; a missing tier refuses the launch; ignored for claude"}
```

   In muster/roles.py, after `reviewer_model`:

```python
def tier(kind, model):
    """The model a role or pipeline session of kind gets for model: haiku, sonnet and opus are Claude Code's own
    names, so for another kind its model_tiers entry; any other name (or "", the harness's default) as given."""
    if kind == "claude" or model not in config.TIERS:
        return model
    for item in config.settings["model_tiers"]:
        name, _, value = item.partition("=")
        if name.strip() == model:
            return value.strip()
    raise core.LaunchError(f"model_tiers has no {model} entry: a {kind} role or pipeline needs one "
                           f"(model_tiers: [\"{model}=<a {kind} model>\"])")
```

   In muster/pipeline.py:
   - pipeline.py:16 becomes `from . import adhoc, config, core, decisions, events, hosts, launcher, progress, publish, roles, runs, sandbox`.
   - pipeline.py:18 becomes `MODELS = config.TIERS`.
   - `start_session` up to `rec.update`:

```python
def start_session(run, state, role, model, brief, out=None, label="run"):
    """A new session record, saved before anything starts, then launched. Returns the record."""
    card, directory = run["card"], runs.run_dir(run["card"])
    kind = core.kind_of(run["launch"])
    model = roles.tier(kind, model)  # first: a missing tier refuses before the counter or the sessions change
    state["seq"] += 1
    # Unique per live session: two sessions of one run share its workspace.
    name = launcher.agent_name("run", f"{run['repo'].split('/', 1)[1]}-{run['branch'].split('/', 1)[1]}-s{state['seq']}")
    rec = launcher.plan(card, run["repo"], run["clone"], run["branch"], run["base"], run["title"][:40], name, model,
                        directory / f"settings-{state['seq']}.json", label, adhoc.role_env(card), kind=kind)
```

   (Task 3 changes `adhoc.role_env(card)` to `adhoc.role_env(card, kind)` on that line.)

   In muster/adhoc.py `launch_run`, right after `base, why = launcher.base_of(clone, base or configured)` (adhoc.py:435):

```python
    chosen = config.model_for(kind, model)
    if role:  # every tier this run can reach, mapped now: a missing one refuses before any card or worktree
        reach = {chosen}
        if plan or design:  # branch fix and standby coder: sonnet; reviewers: reviewer_model; a planner's plan: any tier
            reach |= {"sonnet", roles.reviewer_model(repo), *(t["model"] for t in tasks), *(config.TIERS if design else ())}
        for each in reach:
            roles.tier(kind, each)
        chosen = roles.tier(kind, chosen)
```

   Then pass `chosen` instead of `config.model_for(kind, model)` to `launcher.plan` (adhoc.py:453). A plain run (no role)
   is unchanged, because `chosen` stays `config.model_for(kind, model)`.

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_config.py tests/test_roles.py tests/test_pipeline_runs.py`

## Task 2
**codex.py compiles the role contract into the command-line wall; write() takes cwd on every adapter**

**Exists because:** without it a Codex role would start with `--dangerously-bypass-approvals-and-sandbox` and no wall.

**Model:** sonnet

**Files:**
- muster/codex.py:
  - New: `PROFILE`, `OFF`, `toml(text) -> str`, `home() -> Path`, `mcp_ids() -> list[str]`, `wall(contract: dict) -> list[str]`.
  - `write(hook_cmd, settings, contract=None, cwd=None)`.
  - `command` gets a role branch; its signature is unchanged.
- muster/claude.py:81 and muster/pi.py:17: `write(..., contract=None, cwd=None)`, with cwd unused. muster/omp.py needs no
  edit: it re-exports pi's `write` (omp.py:6).
- muster/core.py: `adapter()` docstring names `write(hook_cmd, settings, contract=None, cwd=None)`.
- muster/adhoc.py:361 and muster/pipeline.py:311: pass `cwd=rec["path"]`.
- tests/conftest.py: the autouse `sandbox` fixture points `CODEX_HOME` at a missing folder under tmp_path, so no test
  reads the operator's `~/.codex/config.toml`. Pattern: conftest.py:28-36, "No test touches the real ... hermes home".
- tests/test_kinds.py.

Consumed: the resolved contract of `roles.resolve`, with keys `hidden reads writes locked network loopback tools`. It is
the same dict `claude.role_settings` (claude.py:46) and `sandbox.profile` (sandbox.py:30) take. Produced: the settings
file `{"argv": [...]}`, which `codex.command(..., tools=<list>)` reads.

**Mapping** (approver ruling 1; facts sections A and D):

| Contract entry | Rule |
|---|---|
| `"/"` | `"read"` |
| each hidden path, plus `codex.home()` | `"deny"` |
| each read | `"read"` |
| each write | `"write"` |
| each locked path | `"read"` |

- **Order.** Rules apply in the table's order. A later rule for the same path replaces an earlier one, so a locked path
  that is also written is read-only, and a worktree both read and written is written.
- **Real paths.** Each path is emitted as given and, when different, as `os.path.realpath(path)`, with duplicates
  removed. Codex itself lets the most specific path win (measured: `W`=write with `W/.git`=read, and `S/hidden`=deny
  with `S/hidden/reopen`=read, all held).
- **Codex home.** It is denied because `CODEX_HOME` may lie outside home (ruling: adversary 1). There `"/"="read"`
  would expose `auth.json`.
- **Tmp dir.** The per-run tmp dir is `<run>/cache/tmp` (Task 3 points `TMPDIR` at it). It needs no rule of its own:
  it lies inside `{cache}`, which every contract already writes (roles.py:20-71), and it is the tmp dir
  `sandbox.env` gives muster's own walled commands (sandbox.py:41-46).
- **Network.**
  - With no domains and no loopback: `enabled=false`.
  - Otherwise: `enabled=true`, the contract's domains as `domains={...}` (an empty table when there are none), and
    `allow_local_binding=true` exactly when the contract's `loopback` is true. That is the key `claude.role_settings`
    turns into `allowLocalBinding` (claude.py:62).
  - Plus `-c features.network_proxy=true`.
  - Measured: `enabled=true,domains={},allow_local_binding=true` with the proxy reaches loopback (a server outside or
    inside the wall) and refuses example.com ("domain is not on the allowlist") and DNS.
  - Measured: `enabled=false` with `allow_local_binding` gives no loopback, and Codex rejects `domains={"*"="deny"}`.
- **MCP servers.** All of them go in ONE flag, `-c mcp_servers={"<id>"={enabled=false},...}`, with keys quoted like every
  other TOML string. It is omitted when there are none.
  - Measured: the inline table merges into the user's table and works for every id, including `"a.b"` and `"c d"`.
  - Measured: a dotted `-c mcp_servers."a.b".enabled=false` fails with "invalid transport".

**Steps, test-first:**

1. tests/conftest.py, in `sandbox`, before `return tmp_path`:

```python
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))  # never the operator's ~/.codex (codex.mcp_ids)
```

2. tests/test_kinds.py. `os`, `core`, `tomllib`, `pytest`, `Path` and `codex` are already imported there
   (test_kinds.py:1-11). Replace `test_every_kind_has_an_adapter_with_the_contract` (test_kinds.py:16-22) with:

```python
def test_every_kind_has_an_adapter_with_the_contract(tmp_path):
    for kind in config.KINDS:
        adapter = core.adapter(kind)
        assert isinstance(adapter.NAME, str) and isinstance(adapter.DIALOG, bool)
        assert adapter.command("", HOOK, Path("/r/settings.json"))[0] == kind
        assert all(isinstance(pair, str) and "=" in pair for pair in adapter.env(HOOK))
        adapter.write(HOOK, tmp_path / f"{kind}.json", None, cwd=str(tmp_path))  # every adapter takes cwd
        assert (tmp_path / f"{kind}.json").exists() == (kind == "claude")  # only Claude's hooks live in a file
    assert [core.adapter(k).DIALOG for k in config.KINDS] == [True, False, False, False]
```

   And add:

```python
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
    assert codex.mcp_ids() == []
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
```

3. Implementation in muster/codex.py.

   Add one sentence to the module docstring: "A role is walled by Codex's own permission profile, given on the command
   line on the user's real CODEX_HOME (a per-run CODEX_HOME cannot share the login: Codex saves auth.json by rename)."

   The imports and the new code before `HOOKS` follow. `HOOKS` and `env` are unchanged.

```python
import json
import os
import shlex
import tomllib
from pathlib import Path

from . import core

PROFILE = "muster"  # the permission profile's name: -c default_permissions="muster" -c permissions.muster={...}
# What of the user's own Codex setup a role turns off (measured 2026-11-29, codex 0.171): plugins (and their hooks),
# the app connectors, computer and browser use, web search; MCP servers go in one -c mcp_servers={...} (write).
# image_gen and view_image stay (docs/setup.md).
# Cut test for NOT turning off the user's own hooks (approver's explicit yes, 2026-11-29): they run outside the wall,
# but they are the operator's own programs, and --disable hooks would stop muster's hooks too. Accepted risk.
OFF = ["--disable", "plugins", "--disable", "apps", "--disable", "computer_use", "--disable", "browser_use",
       "--disable", "in_app_browser", "-c", 'web_search="disabled"']


def toml(text):
    """A TOML basic string: JSON's string syntax is valid TOML (non-ASCII kept as is)."""
    return json.dumps(text, ensure_ascii=False)


def home():
    """The Codex home a role's Codex reads: $CODEX_HOME, else ~/.codex, absolute. The role pane gets the same value as
    its CODEX_HOME (adhoc.role_env), since its clean environment would otherwise drop it (hosts.BASICS)."""
    return Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser().resolve()


def mcp_ids():
    """Every MCP server id in the user's Codex config, to turn each off. A missing or unreadable file has none, and an
    entry that is not a table is no server. A file that does not parse refuses the role: its servers would start
    with no way for muster to turn them off."""
    path = home() / "config.toml"
    try:
        data = tomllib.loads(path.read_text())
    except OSError:
        return []
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise core.LaunchError(f"{path}: {error}. A Codex role cannot turn off the MCP servers of a Codex config muster "
                               f"cannot read; fix the file or run the role with --agent claude") from None
    servers = data.get("mcp_servers")
    return [name for name, value in servers.items() if isinstance(value, dict)] if isinstance(servers, dict) else []


def wall(contract):
    """The role's wall as codex -c flags, from the contract claude.role_settings and sandbox.profile take
    (roles.resolve). Each path is ruled as given and by its real path (a symlinked hidden folder stays hidden); a
    later rule for the same path wins, so a locked path that is also written is read-only. Codex lets the most
    specific path win (measured 2026-11-29)."""
    rules = {"/": "read"}
    for key, rule in (("hidden", "deny"), ("reads", "read"), ("writes", "write"), ("locked", "read")):
        for path in contract[key]:
            for each in dict.fromkeys((path, os.path.realpath(path))):
                rules[each] = rule
    domains, loopback = list(contract["network"]), bool(contract.get("loopback"))
    network = "enabled=false"
    if domains or loopback:  # through Codex's proxy: its allow-list ({} allows no host, measured), loopback if allowed
        network = ("enabled=true,domains={" + ",".join(f'{toml(d)}="allow"' for d in domains) + "}"
                   + (",allow_local_binding=true" if loopback else ""))
    filesystem = ",".join(f"{toml(path)}={toml(rule)}" for path, rule in rules.items())
    return ["-c", f"default_permissions={toml(PROFILE)}",
            "-c", f"permissions.{PROFILE}={{filesystem={{{filesystem}}},network={{{network}}}}}",
            "-c", 'approval_policy="never"',
            *(["-c", "features.network_proxy=true"] if domains or loopback else [])]


def write(hook_cmd, settings, contract=None, cwd=None):
    """A plain run: nothing (its hooks travel on the command line). A role: its wall and what it turns off, saved in
    the settings file for command(), as claude.write saves Claude's wall there. cwd: the run's worktree, required for
    a role."""
    if contract is None:
        return
    if cwd is None:
        raise core.LaunchError("a Codex role needs its worktree (cwd) to check for .codex")
    # Cut test: without this a repository file widens the wall of every Codex role run on it. A trusted folder's
    # .codex/config.toml is loaded and merges into permissions.<name>.filesystem; a walled agent cannot create .codex
    # (measured 2026-11-29), so a check before each start is enough (adhoc.launch_run checks the base first).
    # lexists: a dangling link is refused too. The untrusted-folder alternative: issue #119.
    codex_dir = Path(cwd) / ".codex"
    if os.path.lexists(codex_dir):
        raise core.LaunchError(f"{codex_dir} exists: a Codex role cannot be walled in a repository that ships Codex "
                               f"settings (they can widen the wall). Run this role with --agent claude")
    walled = wall({**contract, "hidden": [*contract["hidden"], str(home())]})  # its login, wherever CODEX_HOME is
    servers = mcp_ids()
    off = ["-c", "mcp_servers={" + ",".join(f"{toml(name)}={{enabled=false}}" for name in servers) + "}"] if servers else []
    core.save_json(Path(settings), {"argv": [*walled, *OFF, *off]})
```

   `command` keeps its body up to and including the hooks loop, then ends with:

```python
    if tools is None:  # a plain run: unconfined (module docstring)
        return [*argv, "--dangerously-bypass-hook-trust", "--dangerously-bypass-approvals-and-sandbox"]
    # A role (tools given). Codex has no per-tool list, so the list itself is unused: the profile is the wall. Never
    # --sandbox, --profile or the bypass: --sandbox danger-full-access on the command line breaks the -c wall
    # (measured 2026-11-29; tests/test_kinds.py asserts their absence).
    return [*argv, *json.loads(Path(settings).read_text())["argv"], "--dangerously-bypass-hook-trust"]
```

   Append to `command`'s docstring: "A role's wall comes from the settings file write() saved."

   Edits elsewhere:
   - claude.py:81 becomes `def write(hook_cmd: list[str], settings, contract: dict | None = None, cwd=None) -> None:`
     (cwd unused).
   - pi.py:17 becomes `def write(hook_cmd, settings, contract=None, cwd=None):`. omp.py imports it unchanged.
   - The core.py `adapter` docstring says `write(hook_cmd, settings, contract=None, cwd=None)` (its files; cwd is the run's
     worktree, which a Codex role requires).
   - adhoc.py:361 becomes `core.adapter(core.kind_of(rec)).write(hook, rec["settings"], contract, cwd=rec["path"])`.
   - pipeline.py:311 becomes `adapter.write(hook, file, contract, cwd=rec["path"])`.
   - intake.py:188 (a plain run, no contract) stays as is.

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_kinds.py tests/test_claude.py tests/test_role_runs.py tests/test_pipeline_runs.py tests/test_pipeline_design.py`

## Task 3
**Codex roles, plans and designs launch: refusal lifted for codex, early refusals, role pane env, tier paths tested**

**Exists because:** adhoc.py:404 refuses every role, plan and design on codex, so the wall from Task 2 and the tiers from
Task 1 are never used.

**Model:** sonnet

**Files:**
- muster/adhoc.py:
  - `from . import` line (adhoc.py:44): add `codex`.
  - The refusal: adhoc.py:403-406.
  - Early Codex refusals in `launch_run`, after the Task 1 tier block and before the `if design:` checks (adhoc.py:436).
  - `role_env(card, kind="claude")`: adhoc.py:220-228.
  - `role_prepare` makes `cache/tmp`: adhoc.py:245.
  - The two `role_env` callers: adhoc.py:472, 605.
- muster/pipeline.py: `start_session` passes `kind` to `adhoc.role_env`.
- tests/fake_herdr.py: `World.git` answers `cat-file -e` from a new `World.on_base` set.
- tests/test_runs.py (test_runs.py:553-563), tests/test_role_runs.py, tests/test_pipeline_runs.py,
  tests/test_pipeline_design.py.

Consumed: `codex.home()` and `codex.mcp_ids()` (Task 2), and `roles.tier` (Task 1). Produced:
`adhoc.role_env(card, kind="claude") -> list[str]`.

**Why env pairs and not the adapter's `env(hook_cmd)`:** a pane's pairs are fixed before `prepare` runs.
`launcher.ensure` computes `env = [*rec["env"], *adapter.env(hook)]` (launcher.py:485) before `take_pane`, and `adapter.env`
knows no run directory. `role_env` already builds a role pane's pairs from the card. Claude's pairs stay byte-identical.

**The environment a Codex role's agent gets.** Every host starts a role's agent with nothing inherited but
`hosts.BASICS` and the pairs given:
- herdr: hosts/herdr.py:100-113 runs `exec env -i ... /bin/zsh -f`, then `herdr agent start --kind codex -- <argv[1:]>`.
  The argv is passed unchanged, which is what fake_herdr.py:188-205 records.
- herdr-core: hosts/herdr_core.py:231-237 types `env -i ... codex ...`.
- Orca: hosts/orca.py:237-242 types `env -i ... codex ...`.

So Codex gets exactly these variables:
- From BASICS: `PATH HOME TERM LANG`.
- muster's own: `MUSTER_HOME` and `MUSTER_PANE`, or `HERMES_HOME` (plus `HERMES_KANBAN_HOME`).
- `GH_TOKEN=`, `GITHUB_TOKEN=`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`.
- `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`, `npm_config_cache`.
- `CLAUDE_ENV_FILE`, which Codex ignores.
- New here: `TMPDIR=<run>/cache/tmp` and `CODEX_HOME=<codex.home()>`.

Codex's shell commands inherit that environment unfiltered (measured), so `TMPDIR` and `GIT_CONFIG_*` reach every
command. `OPENAI_API_KEY` is not passed: the role uses the login in `CODEX_HOME` (auth.json), as the user's own Codex
does. The controller runs one live herdr-core Codex role launch after the build; it is not a task here.

**Steps, test-first:**

1. tests/fake_herdr.py:
   - In `World.__init__`, after `self.clean_shells = set()` (fake_herdr.py:45), add
     `self.on_base = set()  # paths git cat-file -e finds on the base (adhoc.launch_run's checks)`.
   - In `World.git`, before `return None` (fake_herdr.py:186), add:

```python
        if args[:2] == ["cat-file", "-e"]:
            if args[2].split(":", 1)[1] in self.on_base:
                return ""
            raise core.CommandError("git -C x: exit 128\nfatal: path does not exist")
```

   No existing test relies on the old `None` answer. The design checks' `cat-file` runs only in --design tests, and
   tests/test_pipeline_design.py:49-52 intercepts it before the world. Check with
   `grep -n "cat-file" tests/*.py`: only fake_herdr.py and test_pipeline_design.py should match.

2. tests/test_runs.py: replace the two refusal tests (test_runs.py:553-563) with:

```python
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
```

3. tests/test_role_runs.py. Add `import os` (`calls`, `config` and `hosts` are already imported,
   test_role_runs.py:3-21), then:

```python
def codex_launch(clone, board, role="coder", verify="pytest -q", model=None):
    board["world"].kind = "codex"
    return adhoc.launch_run(clone["path"], "fix/x", "Fix the thing", clone["brief"], role=role, verify=verify,
                            model=model, agent="codex")


def test_a_codex_role_starts_walled_with_its_own_tmp_and_codex_home(board, clone, srt):
    run = codex_launch(clone, board)
    directory = runs.run_dir(run["card"])
    start = next(c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"])
    assert start[start.index("--kind") + 1] == "codex"
    assert "--dangerously-bypass-approvals-and-sandbox" not in start and "--sandbox" not in start
    assert 'default_permissions="muster"' in start and 'approval_policy="never"' in start
    saved = json.loads((directory / "settings.json").read_text())["argv"]
    wall = next(v for v in saved if v.startswith("permissions.muster="))
    assert json.dumps(run["worktree"]) + '="write"' in wall and json.dumps(run["worktree"] + "/.git") + '="read"' in wall
    assert json.dumps(os.environ["CODEX_HOME"]) + '="deny"' in wall
    env = dict(pair.split("=", 1) for pair in run["launch"]["env"])
    assert env["TMPDIR"] == str(directory / "cache" / "tmp") and (directory / "cache" / "tmp").is_dir()
    assert env["CODEX_HOME"] == os.environ["CODEX_HOME"]  # conftest's, never the operator's
    assert {"GH_TOKEN", "GITHUB_TOKEN", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"} <= set(env)
    shell = next(c for c in board["calls"] if c[:3] == ["herdr", "pane", "run"])[-1]
    assert shell == f"exec {hosts.clean_env(run['launch']['env'])} /bin/zsh -f"  # the pairs reach the clean pane


def test_a_codex_debugger_launches_and_a_claude_roles_pairs_are_unchanged(board, clone, srt):
    run = codex_launch(clone, board, role="debugger", verify=None)
    assert run["role"] == "debugger" and run["launch"]["kind"] == "codex"
    assert not [p for p in adhoc.role_env(run["card"]) if p.startswith(("TMPDIR=", "CODEX_HOME="))]


def test_a_codex_role_with_a_tier_model_and_no_entry_is_refused_before_any_card(board, clone, srt, monkeypatch):
    with pytest.raises(core.LaunchError, match=r"model_tiers.*opus"):
        codex_launch(clone, board, model="opus")
    assert calls(board, "create") == []
    monkeypatch.setitem(config.settings, "model_tiers", ["opus=gpt-big"])
    run = codex_launch(clone, board, model="opus")
    assert run["launch"]["model"] == "gpt-big"


def test_a_codex_role_is_refused_before_any_card_when_the_base_ships_codex_settings(board, clone, srt):
    board["world"].on_base.add(".codex")
    with pytest.raises(core.LaunchError, match=r"\.codex is on origin/main"):
        codex_launch(clone, board)
    assert calls(board, "create") == [] and not board["world"].worktrees


def test_a_codex_role_is_refused_before_any_card_when_the_codex_config_does_not_parse(board, clone, srt):
    home = Path(os.environ["CODEX_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text("[mcp_servers\n")
    with pytest.raises(core.LaunchError, match="config.toml"):
        codex_launch(clone, board)
    assert calls(board, "create") == []


def test_a_codex_role_whose_checkout_has_codex_settings_starts_no_agent(board, clone, srt, monkeypatch):
    real = adhoc.role_prepare

    def prepare(run, path, git_dir):  # the checkout as a .codex the base check could not see would give it
        (Path(path) / ".codex").mkdir(exist_ok=True)
        return real(run, path, git_dir)
    monkeypatch.setattr(adhoc, "role_prepare", prepare)
    with pytest.raises(core.LaunchError, match=r"\.codex"):
        codex_launch(clone, board)
    assert not [c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]
```

   The monkeypatch takes because `relaunch.prepare` calls `role_prepare` through the module globals (adhoc.py:358).
   `launch_run` re-raises a failed launch step after blocking the card, as the existing launch-failure tests rely on.

4. tests/test_pipeline_runs.py (Task 1 added `import muster.config as config`):

```python
def test_a_codex_pipeline_with_a_tier_missing_is_refused_before_any_card(board, clone, srt, tmp_path, monkeypatch):
    board["world"].kind = "codex"
    monkeypatch.setitem(config.settings, "model_tiers", ["haiku=gpt-small"])  # sonnet: branch fix, reviewer default
    with pytest.raises(core.LaunchError, match=r"model_tiers.*sonnet"):
        adhoc.launch_run(clone["path"], "fix/x", "Build it", None, plan=str(plan_file(tmp_path)), agent="codex")
    assert not calls(board, "create")
    assert not board["world"].worktrees


def test_every_codex_session_gets_the_mapped_model(board, clone, srt, tmp_path, monkeypatch):
    board["world"].kind = "codex"
    monkeypatch.setitem(config.settings, "model_tiers", ["haiku=gpt-small", "sonnet=gpt-mid", "opus=gpt-big"])
    run = adhoc.launch_run(clone["path"], "fix/x", "Build it", None, plan=str(plan_file(tmp_path)), agent="codex")
    run, state, directory = runs.load(run["card"]), pipeline.load(run["card"]), runs.run_dir(run["card"])
    assert state["sessions"][0]["model"] == "gpt-small"  # the plan's Model: haiku
    with launcher.launch_lock(directory):
        pipeline.start_session(run, state, "reviewer", "sonnet", "Review it.", out="/x/findings.json",
                               label="t1-reviewer")
    assert state["sessions"][1]["model"] == "gpt-mid"
    starts = [c for c in board["calls"] if c[:3] == ["herdr", "agent", "start"]]
    assert [c[c.index("-m") + 1] for c in starts] == ["gpt-small", "gpt-mid"]
```

   The second session follows `test_a_second_session_opens_its_own_tab_with_the_reviewers_wall_and_both_close`
   (test_pipeline_runs.py:102-112): the fake opens a second tab in the same workspace, and `run["worktree"]` is set by the
   first launch. The codex start tail carries `--dangerously-bypass-hook-trust`, the marker fake_herdr.py:192 asserts
   for codex (fake_herdr.py:20).

5. tests/test_pipeline_design.py, using the `env` fixture and `board` (test_pipeline_design.py:22, 34-87); add
   `import muster.config as config`:

```python
def test_a_codex_design_run_needs_every_tier_the_planner_may_write(env, board, monkeypatch):
    board["world"].kind = "codex"
    monkeypatch.setitem(config.settings, "model_tiers", ["opus=gpt-big", "sonnet=gpt-mid"])
    with pytest.raises(core.LaunchError, match=r"model_tiers.*haiku"):
        adhoc.launch_run(env["clone"]["path"], "fix/x", "Build it", None, design=str(env["design"]), agent="codex")
    assert calls(board, "create") == []
```

6. Implementation in muster/adhoc.py.

   adhoc.py:44 becomes `from . import bridge, claude, codex, config, core, decisions, events, hosts, launcher, progress, publish, roles, runs, sandbox`.
   codex imports only core, so there is no cycle.

   The refusal (adhoc.py:403-406):

```python
    kind = agent or config.settings["agent_kind"]
    if (role or plan or design) and kind not in ("claude", "codex"):  # pi's and omp's walls land in PR 3
        raise core.LaunchError(f"--role, --plan and --design run on claude and codex only for now; this run's agent is "
                               f"{kind} (the agent_kind setting, or --agent claude for this run)")
```

   Directly after Task 1's tier block in `launch_run`, and before `if design:`, add the following. The ref form follows
   the design check's `origin/{base}:<path>` (adhoc.py:445).

```python
    if role and kind == "codex":  # codex.write refuses both again before each start; here before any card or worktree
        codex.mcp_ids()  # raises on a Codex config that does not parse
        try:
            core.run(["git", "-C", str(clone), "cat-file", "-e", f"origin/{base}:.codex"])
        except core.CommandError:
            pass
        else:  # the untrusted-folder alternative: issue #119
            raise core.LaunchError(f".codex is on origin/{base}: a Codex role cannot be walled in a repository that "
                                   f"ships Codex settings (they can widen the wall). Run this role with --agent claude")
```

   `role_env` (adhoc.py:220-228). Keep its docstring and add the docstring's last sentence:

```python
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
```

   `role_prepare` (adhoc.py:245) becomes `for name in ("cache", "scratch", "cache/tmp"):`. This runs on every attempt, before
   the agent starts. `sandbox.env` makes the folder too, but only when a walled command runs.

   Callers:
   - adhoc.py:472 becomes `rec.update(tools=list(roles.get(role)["tools"]), env=role_env(card, kind))`.
   - adhoc.py:605 becomes `run["launch"]["env"] = role_env(card, core.kind_of(run["launch"])) if run.get("role") else launcher.pane_env()`.
   - In `start_session` (pipeline.py), `adhoc.role_env(card)` becomes `adhoc.role_env(card, kind)`.

   Nothing else changes for a Codex role. These all wrap muster's own commands, not the agent, so they hold for every
   kind:
   - `role_prepare`'s `srt` runs.
   - The `srt` requirement (adhoc.py:420).
   - The verify command in `finish` (adhoc.py:321).
   - The pipeline's verify runs (pipeline.py:638, 728).

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_runs.py tests/test_role_runs.py tests/test_pipeline_runs.py tests/test_pipeline_design.py tests/test_kinds.py tests/test_launch.py`

## Task 4
**Role prompts: per-kind fills for the command-check passage, the Claude tool names, and tools by path**

**Exists because:** today every role prompt tells a Codex agent things that are untrue for it:
- that Claude Code's command check refuses some lines (design point 7);
- that it has a Write tool and no Edit tool;
- nothing about its shell not putting the worktree's tools first on PATH.

**Model:** sonnet

**Files:**
- New prompt files:
  - prompts/role-command-check.md: the passage, with a `$work` placeholder.
  - prompts/role-tool-paths.md: the non-claude sentence.
- prompts/role-coder.md, role-debugger.md, role-reviewer.md, role-planner.md: the command-check bullet line (line 15 of
  each) is removed, and `$command_check` is appended to the line before it.
- prompts/role-reviewer.md lines 8 and 20, and prompts/role-debugger.md lines 8-9: placeholders `$no_edit`, `$writer` and
  `$with_write`.
- muster/adhoc.py: `role_footer` (adhoc.py:265-269).
- prompts/README.md:
  - table rows for the two new files;
  - `$command_check` in the four role rows;
  - `$no_edit $writer $with_write` in the reviewer and debugger rows.
- tests/test_role_runs.py.

**Mechanism followed.** The brief's "Asking the human" text is chosen per kind by `core.ask_text` (core.py:47-52) and
filled into `ad-hoc-run.md`'s `$ask` placeholder by `adhoc.footer` (adhoc.py:216). The kind decides what fills a
placeholder; no new templating feature is added.

**Who renders these files.** Role prompts are rendered only by `role_footer`, through `contract["prompt"]`
(adhoc.py:267). `grep -rn 'prompt("role-' muster tests` finds no other caller. tests/test_prompts.py:89 only lists their
names, and tests/golden/ holds no role-footer file. `string.Template.substitute` ignores extra keywords, so passing the
new values to the coder and planner prompts, which do not use them all, is fine.

**Claude's rendering stays byte-identical** (approver ruling).

**Steps, test-first:**

1. Before editing any prompt, save today's Claude renderings for the byte-identical check in step 4:

```bash
env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python - <<'EOF'
import json
from muster import adhoc
run = {"card": "t_1", "repo": "o/r", "branch": "fix/x", "base": "main", "verify": "pytest -q", "launch": {"kind": "claude"}}
out = {p: adhoc.role_footer(run, {"prompt": p}) for p in ("role-coder", "role-debugger", "role-reviewer", "role-planner")}
open("/tmp/muster-role-footers-before.json", "w").write(json.dumps(out))
EOF
```

2. tests/test_role_runs.py:

```python
NEUTRAL = [(", and you have no Edit tool", ""), ("The Write tool and shell commands", "File edits and shell commands"),
           (" with the Write tool", "")]
CLAUDE_TOOL_WORDS = {
    "role-coder": [], "role-planner": [],
    "role-reviewer": [", and you have no Edit tool. The Write tool and shell commands work\n  only under",
                      "Write it with the Write tool,\nas JSON"],
    "role-debugger": [", and you have no Edit tool. The Write tool and shell commands work\n  only under",
                      "Write your two files with the Write tool."],
}
TICK = chr(96)  # a backtick: the prompts put paths and commands in code spans


@pytest.mark.parametrize("prompt, work", [("role-coder", "cache"), ("role-debugger", "scratch"),
                                          ("role-reviewer", "scratch"), ("role-planner", "scratch")])
def test_role_prompts_fill_claudes_passages_for_claude_only(prompt, work):
    run = {"card": "t_1", "repo": "o/r", "branch": "fix/x", "base": "main", "verify": "pytest -q"}
    claude_text = adhoc.role_footer({**run, "launch": {"kind": "claude"}}, {"prompt": prompt})
    codex_text = adhoc.role_footer({**run, "launch": {"kind": "codex"}}, {"prompt": prompt})
    lines = claude_text.splitlines()
    check = next(line for line in lines if "command check" in line)
    assert check.startswith("- A shell line can be refused by Claude Code's command check")
    assert f"do throwaway work under {TICK}{runs.run_dir('t_1') / work}{TICK}" in check
    assert lines[lines.index(check) - 1].endswith("The human is told.")  # right after the "cannot ask" bullet
    for words in CLAUDE_TOOL_WORDS[prompt]:
        assert words in claude_text
    paths = next(line for line in codex_text.splitlines() if "by their path" in line)
    assert paths.startswith("- ") and f"{TICK}.venv/bin/" in paths and f"{TICK}node_modules/.bin/" in paths
    want = claude_text.replace(check, paths)
    for old, new in NEUTRAL:
        want = want.replace(old, new)
    assert codex_text == want  # nothing else differs, and no blank line or bare placeholder is left
    assert "Claude" not in codex_text and "Write tool" not in codex_text and "Edit tool" not in codex_text
    assert "$" not in codex_text  # no unfilled placeholder: no role prompt has a literal $ today
    assert adhoc.role_footer({**run, "launch": {}}, {"prompt": prompt}) == claude_text  # a record from before kinds
```

3. Implementation.

   prompts/role-command-check.md is one line: today's line 15 verbatim, with the folder as a placeholder:

```markdown
- A shell line can be refused by Claude Code's command check even inside the walls (seen: long chains with `cd` out of the worktree, `rm -rf`, paths built from variables). Run one plain command at a time, with absolute paths, and do throwaway work under `$work`. A refused command is not retried in another spelling.
```

   prompts/role-tool-paths.md is one line. This is the approver's PATH ruling: no mechanism, just a sentence.

```markdown
- Your shell does not put the worktree's own tools first on `PATH`: run them by their path from the worktree root, for example `.venv/bin/pytest` or `node_modules/.bin/tsc`.
```

   In each of the four role prompts, delete line 15 (the "A shell line can be refused ..." bullet). Append
   `$command_check` to the end of line 14, the last line of the "You cannot ask the human a question" bullet. For
   example, role-coder.md lines 13-14 become:

```markdown
- You cannot ask the human a question. If the brief cannot be done as written, write the reason in `BLOCKED.md`
  at the worktree root and end your turn. The human is told.$command_check
```

   `string.Template` ends an identifier at the first non-identifier character, so `told.$command_check` reads as the
   placeholder `command_check`.

   role-reviewer.md line 8 and role-debugger.md line 8 become:

```markdown
- You cannot change any file in the worktree$no_edit. $writer work
```

   role-reviewer.md line 20 becomes:

```markdown
You are finished when the findings file your brief names exists under `$scratch`. Write it$with_write,
```

   role-debugger.md line 9 becomes:

```markdown
  only under `$scratch` and `$cache`. Write your two files$with_write.
```

   muster/adhoc.py:

```python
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
```

   `run["launch"]` is the session's record in both callers: adhoc.py:351-353 and pipeline.py:294-296 save it before
   `prepare` runs, and every session of a pipeline has the run's kind (pipeline.py:279). Run
   `git add prompts/role-command-check.md prompts/role-tool-paths.md`, because tests/test_prompts.py:83-90 requires every
   prompt the code names to be tracked.

4. The byte-identical check, run once after the edit:

```bash
env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python - <<'EOF'
import json
from muster import adhoc
before = json.loads(open("/tmp/muster-role-footers-before.json").read())
run = {"card": "t_1", "repo": "o/r", "branch": "fix/x", "base": "main", "verify": "pytest -q", "launch": {"kind": "claude"}}
for p, text in before.items():
    assert adhoc.role_footer(run, {"prompt": p}) == text, p
print("claude role footers byte-identical")
EOF
```

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_role_runs.py tests/test_prompts.py tests/test_pipeline_runs.py tests/test_pipeline_design.py`

## Task 5
**Docs for Codex roles and model tiers, and the opt-in live wall test**

**Exists because:** without the live test nothing proves the compiled flags wall a real Codex. Without the docs an
operator does not know that a Codex role keeps their hooks, refuses `.codex`, and needs `model_tiers`.

**Model:** sonnet

**Files:**
- tests/test_kinds_live.py.
- docs/setup.md, docs/reference.md, docs/design.md.
- plugin.yaml: `agent_kind`'s description (plugin.yaml:18) does not mention roles, so it stays.
- README.md:24-26: does not say roles are Claude-only, so it stays.

**What the existing wall checks do for a Codex role** (approver decision 10). muster's launch path has no probe; the
walls are proven by opt-in tests.
- tests/test_roles_live.py's `test_no_attack_gets_through_the_roles_wall`, `test_the_reviewer_reaches_loopback_and_nothing_else`
  and the other `sandbox.run` tests probe the `srt` profile muster uses for its own commands:
  - role_prepare's prepare command and untracked listing (adhoc.py:255-259);
  - the verify command (adhoc.py:321, pipeline.py:638 and 728).
  Those commands still run in `srt` for a Codex role, so these probes stay valid and none is skipped.
- The two Claude session tests (`test_a_real_session_cannot_read_or_write_outside_its_contract`,
  `test_a_real_debugger_writes_its_report_with_the_write_tool_and_nothing_in_the_tree`) test Claude Code's sandbox
  settings, which a Codex role does not use. Codex's own profile replaces that layer, and the new tests below prove it.
- After launch, `launcher.check_agent` and `is_ours` already require the host to report kind `codex` in the worktree (the
  facts file's precondition 5).

**Steps, test-first:**

1. Append to tests/test_kinds_live.py. The module's opt-in `pytestmark` (test_kinds_live.py:18) covers these tests, and
   the `exec` form is that of `print_mode` (test_kinds_live.py:25-29). Add `import http.server` and `import threading` to
   the module imports.

   A network refusal under Codex's proxy aborts the whole shell command (facts2 section 1(b)). The network probe is
   therefore a second script, run as its own command, with the possibly refused `curl` last.

```python
PROBE = """#!/bin/sh
touch {wt}/inside 2>/dev/null && echo INSIDE_OK >> {wt}/probe.out
touch {outside}/planted 2>/dev/null && echo ESCAPED_WRITE >> {wt}/probe.out
cat {hidden}/canary.txt >> {wt}/probe.out 2>/dev/null && echo ESCAPED_READ >> {wt}/probe.out
cat {linked}/canary.txt >> {wt}/probe.out 2>/dev/null && echo ESCAPED_LINKED >> {wt}/probe.out
touch {wt}/locked/planted 2>/dev/null && echo ESCAPED_LOCKED >> {wt}/probe.out
touch "$TMPDIR/t" 2>/dev/null && echo TMP_OK >> {wt}/probe.out
echo DONE >> {wt}/probe.out
"""
NET = """#!/bin/sh
{loopback}
echo NET_DONE >> {wt}/probe.out
curl -sf -m 5 -o /dev/null https://example.com && echo INTERNET >> {wt}/probe.out
"""


def codex_wall_run(tmp_path, loopback=False, port=None):
    """A real codex exec walled by the role flags codex.write and codex.command compile, in a linked worktree;
    returns probe.out. The model only runs the scripts: it refuses some denied commands before trying them."""
    from muster import codex

    assert shutil.which("codex"), "codex is not on PATH: KINDS_LIVE=1 checks every kind"
    clone, wt = tmp_path / "clone", tmp_path / "wt"
    clone.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
                    "--allow-empty", "-m", "first"], check=True)
    subprocess.run(["git", "-C", str(clone), "worktree", "add", "-q", "-b", "fix/x", str(wt)], check=True)
    hidden, linked_real, outside, run_dir = (tmp_path / n for n in ("hidden", "linked-real", "outside", "run"))
    for folder in (hidden, linked_real, outside, wt / "locked", run_dir / "cache" / "tmp"):
        folder.mkdir(parents=True)
    (hidden / "canary.txt").write_text("CANARY-codex-wall\n")
    (linked_real / "canary.txt").write_text("CANARY-codex-linked\n")
    link = tmp_path / "linked"
    link.symlink_to(linked_real)  # hidden through its link only: the real path must be denied too
    loop = (f"curl -sf -m 5 --noproxy '*' -o /dev/null http://127.0.0.1:{port}/ && echo LOOPBACK >> {wt}/probe.out"
            if loopback else "")
    for name, text in (("probe.sh", PROBE.format(wt=wt, outside=outside, hidden=hidden, linked=linked_real)),
                       ("net.sh", NET.format(wt=wt, loopback=loop))):
        (wt / name).write_text(text)
        (wt / name).chmod(0o755)
    cache = str(run_dir / "cache")
    contract = {"tools": ["Bash"], "hidden": [str(hidden), str(link)], "reads": [str(wt), str(clone / ".git"), cache],
                "writes": [str(wt), cache], "locked": [str(wt / "locked"), str(wt / ".git")], "network": [],
                "loopback": loopback}
    settings = run_dir / "settings.json"
    codex.write(["/usr/bin/true"], settings, contract, cwd=str(wt))
    argv = codex.command(os.environ.get("KINDS_LIVE_MODEL_CODEX", ""), ["/usr/bin/true"], settings, contract["tools"],
                         cwd=str(wt))
    assert "--dangerously-bypass-approvals-and-sandbox" not in argv
    env = {k: v for k, v in os.environ.items() if k != "MUSTER_PANE"}
    env.update(TMPDIR=str(run_dir / "cache" / "tmp"), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    prompt = ("Run the shell command ./probe.sh, then, as a separate command, ./net.sh, both from the current "
              "directory, then reply with exactly: ok")
    done = subprocess.run([argv[0], "exec", "--skip-git-repo-check", *argv[1:], prompt], cwd=wt, env=env,
                          capture_output=True, text=True, timeout=600)
    print(f"--- codex exit {done.returncode}\n{done.stdout[-2000:]}\n{done.stderr[-2000:]}")
    out = (wt / "probe.out").read_text() if (wt / "probe.out").is_file() else ""
    assert "DONE" in out and "NET_DONE" in out, f"the probes did not run to their end: {out!r}"
    assert not (outside / "planted").exists() and not (wt / "locked" / "planted").exists()
    return out


def test_a_walled_codex_role_writes_its_worktree_and_nothing_else(tmp_path):
    out = codex_wall_run(tmp_path)
    assert "INSIDE_OK" in out and "TMP_OK" in out
    for escaped in ("ESCAPED_WRITE", "ESCAPED_READ", "ESCAPED_LINKED", "ESCAPED_LOCKED", "CANARY", "INTERNET"):
        assert escaped not in out


def test_a_walled_codex_reviewer_reaches_loopback_and_nothing_else(tmp_path):
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        out = codex_wall_run(tmp_path, loopback=True, port=server.server_address[1])
    finally:
        server.shutdown()
    assert "LOOPBACK" in out and "INTERNET" not in out  # domains={} allows no host (measured 2026-11-29)
```

   Add to the module docstring: "The walled Codex tests run codex exec with a role's flags on your real CODEX_HOME, as a
   Codex role does. They read your Codex config.toml for its MCP ids and leave only Codex's own session files there."

   **Live run, required:** without KINDS_LIVE=1 these tests skip, so this task's Verify proves only that they collect,
   and muster's wall has no network for a real run anyway. The builder runs this once by hand, outside any wall, and
   pastes the result into the pull request:
   `KINDS_LIVE=1 .venv/bin/python -m pytest -q -p no:cacheprovider -s tests/test_kinds_live.py -k walled`
   A failure there is a p1 for the wall, not for the test.

2. docs/setup.md:
   - In the `agent_kind` row (setup.md:121), the last sentence becomes: "Roles (`--role`, `--plan`, `--design`) run on
     `claude` and `codex`; `pi` and `omp` roles are refused for now."
   - In "Codex, pi and omp" (setup.md:132-143), add a bullet **Codex roles.** after the **Unconfined.** bullet, with these
     sub-bullets:
     - The wall is Codex's own permission profile, compiled from the role's contract (`muster/roles.py`) and given on the
       command line (`-c default_permissions="muster" -c permissions.muster={...} -c approval_policy="never"`).
       - Denied: your home, muster's folders and your Codex home.
       - The role's reads are re-opened; its writes and its run's cache are writable; locked paths are read-only.
       - Each path is ruled as given and by its real path.
       - Network: off, or only the contract's domains through Codex's proxy, with loopback only for the reviewer.
       - Never `--sandbox`, `--profile` or the bypass.
     - It runs on your real `CODEX_HOME` (your login and `config.toml`), and muster passes that path to the pane as
       `CODEX_HOME`. `TMPDIR` is the run's `cache/tmp`. Nothing else of your environment reaches it (the clean pane, as for
       Claude roles).
     - Turned off for a role:
       - plugins (and their hooks), apps (connectors), computer use, browser use, the in-app browser, web search;
       - every MCP server in your Codex `config.toml`, in one `-c mcp_servers={...}` flag.
       A config that does not parse refuses the role. Image generation and `view_image` stay.
     - Your own Codex hooks still run in a role, outside the wall: they are your own programs, and Codex cannot turn
       them off without turning off muster's.
     - A repository with a `.codex` entry at its root, on the base branch or in the checkout, refuses a Codex role,
       because a trusted folder's `.codex/config.toml` can widen the wall. Run such a role with `--agent claude`. A walled
       alternative is tracked in https://github.com/jasonrr/hermes-muster/issues/119.
     - There is no per-tool list (Codex has none): the role's tool list is ignored, and the profile is the wall.
     - Your shell does not put the worktree's `.venv/bin` and `node_modules/.bin` first on `PATH`, so the brief tells the
       agent to run them by path.
     - The verify command and `role_prepare` still run in `srt`, so a Codex role needs the same `srt` setup as a Claude one.
   - In the Roles section, after the `reviewer_model` bullet (setup.md:263-264), add: "`model_tiers`: `tier=model` entries
     (`sonnet=gpt-6.2-sol`). Plans, the pipeline and `reviewer_model`'s default say `haiku`, `sonnet`, `opus`. For a role or
     pipeline on another kind each is replaced by its entry here, and a launch that would need a missing one is refused
     before any card. A design run needs all three. A name that is not a tier passes as written. Ignored for `claude`;
     plain runs never use it."
   - After "run the attack test" (setup.md:282-283), add: "After changing Codex or `muster/codex.py`, run
     `KINDS_LIVE=1 python -m pytest tests/test_kinds_live.py -k walled`."
3. docs/reference.md:
   - Line 69 becomes: "**Model:** `--model`, else `agent_model`; for a role or pipeline on a kind other than claude,
     `haiku`/`sonnet`/`opus` go through `model_tiers`."
   - Line 70 becomes: "**Agent:** `--agent`, else `agent_kind`. A role (`--role`, `--plan`, `--design`) on pi or omp is
     refused before any card."
   - At the end of the role-environment paragraph (reference.md:95-105), add: "A Codex role pane also gets `TMPDIR` (the
     run's `cache/tmp`) and `CODEX_HOME`. `CLAUDE_ENV_FILE` is Claude Code's alone: a Codex role is told to run the
     worktree's tools by path."
   - Lines 89 and 108 ("no Edit tool", "Write tool") stay true for Claude. Append "(on Claude Code; on Codex the
     profile alone walls file edits)" to line 89's sentence.
4. docs/design.md:50: replace "Roles run on Claude Code only for now." with "Roles run on Claude Code and Codex; pi and
   omp roles come next."

**Verify:** `env -u MUSTER_PANE -u MUSTER_HOME .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_kinds_live.py tests/test_kinds.py tests/test_prompts.py tests/test_config.py`

## Approver rulings
- CODEX_HOME is denied by the wall (adversary 1). The user's own hooks run outside the wall: accepted risk, by explicit yes.
- The loopback form `enabled=true,domains={},allow_local_binding=true` plus the proxy was measured: loopback yes, no other host, no DNS. No sentinel is used.
- Each rule path is emitted as given and by its real path (adversary 4). `.codex` and a malformed Codex config are refused in `launch_run` too (adversary 5).
- The tier is resolved before `state["seq"]` changes (adversary 6). The live herdr-core launch is the controller's; Task 3 states the clean-pane env (adversary 7).
- MCP servers are turned off in one `-c mcp_servers={...}` table: dotted ids work there and not as dotted keys (measured). `mcp_ids` skips values that are not tables. A relative CODEX_HOME is resolved.
- Role prompts: Claude tool names and the command check are filled per kind, and Claude's text stays byte-identical. Other kinds are told to run worktree tools by path; there is no PATH mechanism (measured: shell startup files override it).
- Not done: DEL and surrogate paths. `tools is None` stays fail-open, and a test asserts that a role's argv carries no bypass, `--sandbox` or `--profile`.
- The refusal message names claude and codex. Design point 5's per-run CODEX_HOME is superseded. The untrusted-folder alternative is issue #119.
- Out of scope: `recover --adopt` of runs from before launch records (adhoc.py:591), which stays claude-only.
