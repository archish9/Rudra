"""Three stages, three tool sets (Step 10b, C6.7).

A stage cannot do another stage's job because the tool is not registered
-- the enforcement S9b.3 used for the reviewer and S10a.5 for ask_user.
These tests assert the tool lists, because that is the mechanism; a
prompt saying "clarify first" is a hint, and Step 7's acceptance run
already watched a model route around one.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from rich.console import Console

from rudra.agent.planner_agent import STAGES, create_planner_agent, stage_thread_id
from rudra.facts import FactStore


def _capture(monkeypatch, tmp_path: Path, stage: str, **kwargs) -> dict:
    captured: dict = {}

    def fake_create_deep_agent(**call):
        captured.update(call)
        return object()

    monkeypatch.setattr("rudra.agent.planner_agent.create_deep_agent", fake_create_deep_agent)
    # OPEN-194: with the split on (the default) the mutable blocks ride the turn
    # message, so capture them too and expose `full_prompt` -- what the model
    # actually sees across the head and the turn -- for assertions about block
    # CONTENT (facts, structure), which must pass wherever the split puts it.
    box: list[str] = []
    create_planner_agent(
        task="build a web API",
        project_path=tmp_path,
        filesystem_backend=object(),
        checkpointer=None,
        console=Console(quiet=True),
        stage=stage,
        turn_blocks_out=box,
        **kwargs,
    )
    captured["turn_blocks"] = box[0] if box else ""
    captured["full_prompt"] = captured.get("system_prompt", "") + "\n\n" + captured["turn_blocks"]
    return captured


def _tool_names(monkeypatch, tmp_path: Path, stage: str, **kwargs) -> set[str]:
    return {tool.name for tool in _capture(monkeypatch, tmp_path, stage, **kwargs)["tools"]}


def test_the_stage_names_are_the_three_the_spec_names():
    assert STAGES == ("clarify", "architect", "breakdown")


def test_clarify_can_ask_and_record_but_not_plan(monkeypatch, tmp_path: Path):
    names = _tool_names(monkeypatch, tmp_path, "clarify")
    assert "ask_user" in names
    assert "record_fact" in names
    assert "add_tasks" not in names
    assert "drop_task" not in names


def test_architect_can_record_but_not_ask_or_plan(monkeypatch, tmp_path: Path):
    names = _tool_names(monkeypatch, tmp_path, "architect")
    assert "record_fact" in names
    assert "ask_user" not in names, "the questions are settled by now"
    assert "add_tasks" not in names


def test_breakdown_can_plan_but_not_ask_or_record(monkeypatch, tmp_path: Path):
    names = _tool_names(monkeypatch, tmp_path, "breakdown")
    assert {"add_tasks", "drop_task", "read_ledger"} <= names
    assert "ask_user" not in names
    assert "record_fact" not in names


@pytest.mark.parametrize("stage", ["clarify", "architect", "breakdown"])
def test_no_stage_can_mark_anything_done(monkeypatch, tmp_path: Path, stage: str):
    """S9c.1 is structural and stays that way."""
    names = _tool_names(monkeypatch, tmp_path, stage)
    assert not {"mark_done", "complete_task", "set_status"} & names


def test_an_unattended_clarify_has_no_ask_user(monkeypatch, tmp_path: Path):
    names = _tool_names(monkeypatch, tmp_path, "clarify", interactive=False)
    assert "ask_user" not in names
    assert "record_fact" in names


def test_an_unknown_stage_raises(monkeypatch, tmp_path: Path):
    """A typo must not silently produce a toolless agent."""
    with pytest.raises(ValueError, match="architcet"):
        _tool_names(monkeypatch, tmp_path, "architcet")


@pytest.mark.parametrize("stage", ["clarify", "architect", "breakdown"])
def test_every_stage_carries_the_permission_gate(monkeypatch, tmp_path: Path, stage: str):
    from rudra.config.loader import build_config, reset_config
    from rudra.permissions import build_gate

    captured: dict = {}

    def fake_create_deep_agent(**call):
        captured.update(call)
        return object()

    monkeypatch.setattr("rudra.agent.planner_agent.create_deep_agent", fake_create_deep_agent)
    reset_config()
    try:
        gate = build_gate(build_config(tmp_path), tmp_path)
        create_planner_agent(
            task="t",
            project_path=tmp_path,
            filesystem_backend=object(),
            checkpointer=None,
            console=Console(quiet=True),
            gate=gate,
            stage=stage,
        )
    finally:
        reset_config()

    assert captured["middleware"][0] is gate.middleware
    # The gate's DENY middleware is what every stage must carry; the
    # approval map is narrowed to the tools the stage holds, and no stage
    # holds a mutating one (OPEN-101). tests/test_planner_interrupts.py
    # pins the rule that produced this, and is the file to read before
    # changing it.
    assert captured["interrupt_on"] == {}


def test_a_fact_recorded_in_clarify_reaches_the_architect(monkeypatch, tmp_path: Path):
    """The store is the only channel between stages (S10b.1)."""
    store = FactStore()
    store.record("language", "Rust", "the user asked for Rust", "asked")

    captured = _capture(monkeypatch, tmp_path, "architect", facts=store)

    assert "Rust" in captured["full_prompt"]


# --- each stage's prompt states its own job and no other ---


def _prompt(tmp_path: Path, stage: str, **kwargs) -> str:
    from rudra.agent.planner_agent import build_planner_prompt

    return build_planner_prompt("build a web API", tmp_path, stage=stage, **kwargs)


def test_the_clarify_prompt_asks_for_facts_not_tasks(tmp_path: Path):
    prompt = _prompt(tmp_path, "clarify")
    assert "record_fact" in prompt
    assert "ask_user" in prompt
    assert "add_tasks" not in prompt, "clarify has no such tool; naming it invites a dead call"


def test_the_architect_prompt_asks_for_decisions_with_reasons(tmp_path: Path):
    prompt = _prompt(tmp_path, "architect")
    assert "record_fact" in prompt
    assert "ask_user" not in prompt
    assert "add_tasks" not in prompt
    for word in ("layout", "why"):
        assert word in prompt.lower()


def test_the_breakdown_prompt_is_the_task_one(tmp_path: Path):
    prompt = _prompt(tmp_path, "breakdown")
    assert "add_tasks" in prompt
    assert "record_fact" not in prompt
    assert "ask_user" not in prompt


# --- OPEN-168: active enrichment of the inlined brainstorming/writing-plans ---


def test_breakdown_keeps_the_open17_bad_examples(tmp_path: Path):
    """The OPEN-17 guardrails are load-bearing: enrichment must not drop them."""
    prompt = _prompt(tmp_path, "breakdown")
    assert "create the project structure" in prompt
    assert "understand the requirements through clarifying questions" in prompt
    assert "propose 2-3 architectural approaches" in prompt
    assert "present the detailed design for approval" in prompt


def test_clarify_prefers_a_correctable_guess_to_a_question(tmp_path: Path):
    """brainstorming: a guess they can correct often beats a question."""
    assert "a guess they can correct" in _prompt(tmp_path, "clarify").lower()


def test_architect_says_files_that_change_together_live_together(tmp_path: Path):
    """writing-plans: split by responsibility, not technical layer."""
    assert "change together" in _prompt(tmp_path, "architect").lower()


def test_breakdown_wants_each_task_testable_on_its_own(tmp_path: Path):
    """writing-plans: each task ends with an independently testable deliverable."""
    assert "independently testable" in _prompt(tmp_path, "breakdown").lower()


@pytest.mark.parametrize("stage", ["clarify", "architect", "breakdown"])
def test_no_stage_prompt_claims_it_can_finish_anything(tmp_path: Path, stage: str):
    """S9c.1: the gate decides done, and every stage must say so."""
    prompt = _prompt(tmp_path, stage).lower()
    assert "cannot mark" in prompt or "gate" in prompt


@pytest.mark.parametrize("stage", ["clarify", "architect", "breakdown"])
def test_no_stage_prompt_names_a_rudra_path(tmp_path: Path, stage: str):
    assert ".rudra" not in _prompt(tmp_path, stage)


@pytest.mark.parametrize("stage", ["clarify", "architect", "breakdown"])
def test_every_stage_prompt_says_where_the_project_root_is(tmp_path: Path, stage: str):
    """OPEN-9: every subagent gets a `## FILE PATH RULES` block
    (subagents/registry.py:34-36) and the planner got nothing, while
    holding ls, read_file, glob and grep. It guessed `/home/user`."""
    prompt = _prompt(tmp_path, stage)
    assert "project root" in prompt.lower()
    assert "virtual" in prompt.lower()


@pytest.mark.parametrize("stage", ["clarify", "architect", "breakdown"])
def test_every_stage_prompt_names_the_prefixes_models_hallucinate(tmp_path: Path, stage: str):
    """Named explicitly rather than left to inference, because these are the
    exact strings `compat/path_constants.py` records models inventing -- and
    `/home/user` is the one that was actually observed."""
    prompt = _prompt(tmp_path, stage)
    assert "/home/user" in prompt


def test_an_unattended_clarify_prompt_says_nobody_can_answer(tmp_path: Path):
    prompt = _prompt(tmp_path, "clarify", can_ask=False)
    assert "unattended" in prompt
    assert "ask_user" not in prompt


def test_an_unknown_stage_prompt_raises(tmp_path: Path):
    with pytest.raises(ValueError, match="architcet"):
        _prompt(tmp_path, "architcet")


def test_planner_middleware_carries_a_filesystem_middleware_with_a_limit():
    """A1.47: before Step 12a the planner had none, so it took 20000."""
    from deepagents.backends.filesystem import FilesystemBackend

    from rudra.agent.planner_agent import build_planner_middleware

    backend = FilesystemBackend(root_dir="/tmp", virtual_mode=True)
    middleware = build_planner_middleware("a task", backend=backend, evict_tokens=13107)

    filesystem = [m for m in middleware if type(m).__name__ == "FilesystemMiddleware"]
    assert len(filesystem) == 1
    assert filesystem[0]._tool_token_limit_before_evict == 13107


def test_planner_middleware_without_a_backend_is_unchanged():
    """Every existing caller and test passes no backend and must still work.

    RepeatGuardMiddleware joined the always-on set with OPEN-10,
    DelegationGuardMiddleware with OPEN-37, ModelRetryMiddleware with
    OPEN-41, MachinePathMiddleware with OPEN-91 and SpanDeadlineMiddleware
    with OPEN-114, and the ORDER is the
    assertion that matters: the repeat guard must sit after the param fixer
    so a repaired path is judged as the call it became, not as the one the
    model mistyped -- and the machine-path hint must sit BEFORE the repeat
    guard, so a hunt whose repeats the guard is deduping still gets the
    explanation rather than only the refusal."""
    from rudra.agent.planner_agent import build_planner_middleware

    middleware = build_planner_middleware("a task")
    assert [type(m).__name__ for m in middleware] == [
        "FixWriteParamsMiddleware",
        # OPEN-114, and it is FIRST of the `before_model` implementers, which
        # is the only thing its position decides: the hooks run in list order
        # and this one jumps to `end`, so a stage out of seconds pays for
        # neither the summarization nor the accounting of a call it is not
        # going to make. It reads no tool argument, so the front seat U.14
        # keeps for the param fixer is not in question.
        "SpanDeadlineMiddleware",
        # OPEN-100 option C. After the param fixer for the same reason the
        # repeat guard is: the refusal names the file the model meant, which
        # is the one `filename`/`path` -> `file_path` aliasing produced.
        "PlannerWriteMiddleware",
        "ModelRetryMiddleware",
        "MachinePathMiddleware",
        "RepeatGuardMiddleware",
        "DelegationGuardMiddleware",
    ]


def test_planner_with_no_declared_window_keeps_the_upstream_default():
    """Same omit-vs-None hazard as the subagents (see evict_kwargs)."""
    from deepagents.backends.filesystem import FilesystemBackend

    from rudra.agent.planner_agent import build_planner_middleware

    backend = FilesystemBackend(root_dir="/tmp", virtual_mode=True)
    middleware = build_planner_middleware("a task", backend=backend, evict_tokens=None)

    filesystem = [m for m in middleware if type(m).__name__ == "FilesystemMiddleware"][0]
    assert filesystem._tool_token_limit_before_evict == 20000


def test_planner_middleware_reports_its_usage():
    from rudra.agent.planner_agent import build_planner_middleware
    from rudra.context.usage import RunUsage

    usage = RunUsage()
    middleware = build_planner_middleware("a task", usage=usage)

    recorders = [m for m in middleware if type(m).__name__ == "UsageMiddleware"]
    assert len(recorders) == 1
    assert recorders[0].role == "planner"
    assert recorders[0].usage is usage


def test_the_planner_repeat_guard_reports_what_it_saved():
    """OPEN-39 Phase 2. The planner re-reads too -- 9 of run
    83f34f50210c's 41 -- and it is a different problem from a coder
    re-reading its own writes, so the two must not land in one row."""
    from rudra.agent.planner_agent import build_planner_middleware
    from rudra.context.usage import RunUsage

    usage = RunUsage()
    middleware = build_planner_middleware("a task", usage=usage)

    guard = next(m for m in middleware if type(m).__name__ == "RepeatGuardMiddleware")
    assert guard.role == "planner"
    assert guard.usage is usage


def test_the_planner_repeat_guard_can_confirm_a_belief_against_the_disk(tmp_path):
    """OPEN-62 6a. The planner builds a fresh agent PER STAGE, so it
    crosses the boundary this fixes without a subagent being involved --
    and a belief it inherits refuses nothing until the file agrees, which
    needs this path."""
    from rudra.agent.planner_agent import build_planner_middleware

    middleware = build_planner_middleware("a task", project_path=tmp_path)

    guard = next(m for m in middleware if type(m).__name__ == "RepeatGuardMiddleware")
    assert guard.project_path == tmp_path


def test_the_planner_repeat_guard_builds_without_accounting():
    """Counting is the optional half: `build_planner_middleware` is called
    with no usage by every caller that is not a full run."""
    from rudra.agent.planner_agent import build_planner_middleware

    middleware = build_planner_middleware("a task")

    guard = next(m for m in middleware if type(m).__name__ == "RepeatGuardMiddleware")
    assert guard.usage is None


def test_the_planner_repeat_guard_can_report_what_it_refused():
    """OPEN-57. The planner is where OPEN-10 was measured, so it is where a
    refusal was first mis-attributed to the user."""
    from rudra.agent.planner_agent import build_planner_middleware

    class _Sink:
        def notice(self, payload, *, role, name="", namespace=(), index=0, at=0.0):
            return None

    sink = _Sink()
    middleware = build_planner_middleware("a task", trace=sink)

    guard = next(m for m in middleware if type(m).__name__ == "RepeatGuardMiddleware")
    assert guard.trace is sink


def test_the_planner_repeat_guard_builds_without_a_trace():
    """Optional for the reason `usage` is: compat tests build this with
    neither, and a run that built no sink must still get its guard."""
    from rudra.agent.planner_agent import build_planner_middleware

    middleware = build_planner_middleware("a task")

    guard = next(m for m in middleware if type(m).__name__ == "RepeatGuardMiddleware")
    assert guard.trace is None


# --- OPEN-116: a greenfield stage holds no file tools ----------------------

_READ_TOOLS = {"ls", "read_file", "glob", "grep"}


def _file_tools(captured: dict) -> set[str]:
    """What the stage's FilesystemMiddleware registers. `tools=` carries only
    the stage's own tools; the file tools ride in on the middleware."""
    filesystem = [m for m in captured["middleware"] if type(m).__name__ == "FilesystemMiddleware"]
    assert len(filesystem) == 1, "never drop it: deepagents would add one with every tool"
    return {tool.name for tool in filesystem[0].tools}


def _greenfield(tmp_path: Path) -> Path:
    """Run `8f160d92c6da`'s project, as `ls /` answers it since OPEN-117."""
    (tmp_path / ".DS_Store").write_bytes(b"\0")
    (tmp_path / ".mcp.json").write_text('{"mcpServers": {}}\n')
    return tmp_path


@pytest.mark.parametrize("stage", STAGES)
def test_a_greenfield_stage_registers_no_file_tool(monkeypatch, tmp_path: Path, stage: str):
    """Absence is the enforcement (OPEN-17). On that run all six exploration
    calls -- 2191.3 of 4088.0 model seconds -- were to these four tools."""
    captured = _capture(monkeypatch, _greenfield(tmp_path), stage)

    assert _file_tools(captured) == set()
    assert "holds no files yet" in captured["full_prompt"]


@pytest.mark.parametrize("extra", ["README.md", ".gitignore"])
@pytest.mark.parametrize("stage", STAGES)
def test_a_project_with_content_keeps_every_read_tool(
    monkeypatch, tmp_path: Path, stage: str, extra: str
):
    """The other side, pinned as hard (OPEN-99's `.json` discipline). An
    EMPTY `.gitignore` still counts: it is the user's file, not litter."""
    (_greenfield(tmp_path) / extra).write_text("")

    captured = _capture(monkeypatch, tmp_path, stage)

    assert _file_tools(captured) == _READ_TOOLS
    assert "holds no files yet" not in captured["full_prompt"]


@pytest.mark.parametrize("stage", STAGES)
def test_a_greenfield_stage_answers_a_stray_read(monkeypatch, tmp_path: Path, stage: str):
    """The coder, shown a listing and never told to `ls`, still opened with
    one in 18 of 46 invocations. On a stage without the tool that call gets
    langgraph's echo unless something answers it -- and three echoes in a row
    halt a planner stage."""
    from rudra.middleware import GreenfieldReadMiddleware

    greenfield = _capture(monkeypatch, _greenfield(tmp_path), stage)["middleware"]
    assert sum(isinstance(m, GreenfieldReadMiddleware) for m in greenfield) == 1

    (tmp_path / "README.md").write_text("hi\n")
    readable = _capture(monkeypatch, tmp_path, stage)["middleware"]
    assert not any(isinstance(m, GreenfieldReadMiddleware) for m in readable)


def test_the_greenfield_decision_is_made_per_build(monkeypatch, tmp_path: Path):
    """A stage is built when consulted (OPEN-32), so a breakdown re-consult
    after the coder has written files gets its read tools back -- which is
    where run `a04f89bd2ed6`'s re-consults legitimately read `src/models.py`."""
    first = _capture(monkeypatch, _greenfield(tmp_path), "breakdown")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "models.py").write_text("x = 1\n")
    second = _capture(monkeypatch, tmp_path, "breakdown")

    assert _file_tools(first) == set()
    assert _file_tools(second) == _READ_TOOLS


def test_stage_thread_id_is_the_one_spelling():
    """build_planner (main_agent) hands the stage thread id to
    create_planner_agent as session_id; consult_planner uses the same id as
    _stream_planner_turn's thread_id. They were independent f-strings in two
    files, and a drift silently disables Vaayu prefix reuse while the suite
    stays green (CLAUDE.md lesson 4). stage_thread_id is now the single
    definition; this pins its format and forbids a second inline copy."""
    for stage in STAGES:
        assert stage_thread_id("run-abc", stage) == f"run-abc-{stage}"

    # No caller may reintroduce the raw f-string -- that is exactly the drift
    # this helper exists to remove. The ONE allowed occurrence is the helper's
    # own return in planner_agent; main_agent must hold none.
    import rudra.agent.main_agent as main_agent
    import rudra.agent.planner_agent as planner_agent

    needle = "{session_id}-{stage}"
    planner_src = Path(planner_agent.__file__).read_text()
    main_src = Path(main_agent.__file__).read_text()
    assert planner_src.count(needle) == 1, (
        "the stage thread id must be built in exactly one place "
        "(stage_thread_id); a second copy is the lesson-4 drift"
    )
    assert needle not in main_src, (
        "main_agent rebuilds the stage thread id inline; call stage_thread_id"
    )
