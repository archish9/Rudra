"""The subagent prompt splits into a stable static head and per-turn blocks.

OPEN-194: the Vaayu prefix cache keys on prompt bytes and borrows across
sessions, so a head that is byte-identical across dispatches is borrowable by
the next dispatch and a head that changes every dispatch is not. The static
head (`spec.system_prompt`, project path rendered) must therefore be stable
across *different* run state, while every mutable block (facts, the project
listing, recall, the MCP catalog, laya hints) rides the turn.

`_prompt_for` is kept as the composition of the two halves so every existing
caller and the byte-stability suite keep working.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rudra.config import ConfigError
from rudra.config.loader import build_config
from rudra.context.usage import RunUsage
from rudra.facts import FactStore
from rudra.subagents.build import (
    _prompt_for,
    _static_prompt_for,
    _system_prompt_for_dispatch,
    _turn_blocks_for,
    _turn_message_for,
)
from rudra.subagents.registry import REGISTRY


def _facts(mapping: dict[str, str] | None) -> FactStore | None:
    if mapping is None:
        return None
    store = FactStore()
    for key, value in mapping.items():
        store.record(key, value, why="test", source="inferred")
    return store


def _ctx(tmp_path, *, facts=None, mcp=False, usage=None, stable=None):
    """A duck-typed context like the real run builds, minus what each test omits.

    `stable` sets `cfg.agent.stable_prompt_head`; left None the context carries
    no cfg, so the switch reads its default (False)."""
    for rel in ("b/two.py", "a/one.py", "c.txt", "a/z.py"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n")
    cfg = (
        SimpleNamespace(agent=SimpleNamespace(stable_prompt_head=stable))
        if stable is not None
        else None
    )
    return SimpleNamespace(
        project_path=tmp_path,
        facts=_facts(facts),
        mcp=SimpleNamespace(servers=["mempalace"]) if mcp else None,
        usage=usage,
        cfg=cfg,
    )


def test_the_turn_blocks_carry_every_mutable_block(tmp_path):
    blocks = _turn_blocks_for(
        REGISTRY["coder"], _ctx(tmp_path, facts={"lang": "python"}, mcp=True), "task"
    )
    assert "## PROJECT FILES" in blocks
    assert "lang = python" in blocks  # the facts block
    assert "## MCP" in blocks  # the catalog


def test_the_two_halves_rejoin_to_exactly_todays_prompt(tmp_path):
    ctx = _ctx(tmp_path, facts={"lang": "python"}, mcp=True)
    spec = REGISTRY["coder"]
    joined = _static_prompt_for(spec, ctx) + "\n\n" + _turn_blocks_for(spec, ctx, "t")
    assert joined == _prompt_for(spec, ctx, "t")


def test_the_reviewer_has_no_tree_in_either_half(tmp_path):
    # wants_tree is False for the reviewer; the split must not grant it one.
    ctx = _ctx(tmp_path, facts={"lang": "python"}, mcp=True)
    assert "## PROJECT FILES" not in _static_prompt_for(REGISTRY["reviewer"], ctx)
    assert "## PROJECT FILES" not in _turn_blocks_for(REGISTRY["reviewer"], ctx, "t")


def test_usage_is_billed_once_not_twice(tmp_path):
    # record_tree must fire exactly once per assembly -- a split that leaves
    # both halves billing would double tree_chars for no reason and corrupt the
    # one number spec §5a uses to price the listing.
    usage = RunUsage()
    _prompt_for(
        REGISTRY["coder"],
        _ctx(tmp_path, facts={"lang": "python"}, usage=usage),
        "task",
    )
    assert usage.per_role["coder"].tree_injections == 1


# --- Task 2: the switch, and the turn blocks move onto the message ----------


def test_stable_prompt_head_defaults_to_true(tmp_path):
    # Default flipped to true after the live A/B kept it (OPEN-194 Task 3).
    # build_config, not get_config: the latter memoizes a process-wide Config,
    # so a sibling test's cached value would mask this one.
    assert build_config(tmp_path).agent.stable_prompt_head is True


def test_stable_prompt_head_false_in_toml_overrides_the_default(tmp_path):
    (tmp_path / ".rudra").mkdir()
    (tmp_path / ".rudra" / "config.toml").write_text(
        "[agent]\nstable_prompt_head = false\n", encoding="utf-8"
    )
    assert build_config(tmp_path).agent.stable_prompt_head is False


def test_stable_prompt_head_true_in_toml_propagates(tmp_path):
    # The switch must actually reach AgentConfig -- Task 3 flips it per arm, so
    # a value that is silently ignored would make the whole measurement vacuous.
    (tmp_path / ".rudra").mkdir()
    (tmp_path / ".rudra" / "config.toml").write_text(
        "[agent]\nstable_prompt_head = true\n", encoding="utf-8"
    )
    assert build_config(tmp_path).agent.stable_prompt_head is True


def test_stable_prompt_head_rejects_a_non_bool(tmp_path):
    (tmp_path / ".rudra").mkdir()
    (tmp_path / ".rudra" / "config.toml").write_text(
        '[agent]\nstable_prompt_head = "yes"\n', encoding="utf-8"
    )
    with pytest.raises(ConfigError):
        build_config(tmp_path)


def test_the_switch_off_sends_todays_prompt_byte_for_byte(tmp_path):
    ctx = _ctx(tmp_path, facts={"lang": "python"}, mcp=True, stable=False)
    spec = REGISTRY["coder"]
    assert _system_prompt_for_dispatch(spec, ctx, "t") == _prompt_for(spec, ctx, "t")
    assert _turn_message_for(spec, ctx, "t") == "t"


def test_the_switch_on_sends_only_the_static_head_as_system(tmp_path):
    ctx = _ctx(tmp_path, facts={"lang": "python"}, mcp=True, stable=True)
    spec = REGISTRY["coder"]
    assert _system_prompt_for_dispatch(spec, ctx, "t") == _static_prompt_for(spec, ctx)


def test_the_switch_on_prepends_the_turn_blocks_to_the_task_message(tmp_path):
    ctx = _ctx(tmp_path, facts={"lang": "python"}, mcp=True, stable=True)
    spec = REGISTRY["coder"]
    msg = _turn_message_for(spec, ctx, "do the task")
    assert msg.startswith(_turn_blocks_for(spec, ctx, "do the task"))
    assert msg.endswith("do the task")


def test_the_tree_is_still_rebuilt_every_dispatch_not_cached(tmp_path):
    # The listing's correctness requirement (OPEN-39): moving it onto the turn
    # must not cache it -- a file written between two dispatches must show up.
    spec = REGISTRY["coder"]
    first = _turn_message_for(spec, _ctx(tmp_path, facts={"lang": "python"}, stable=True), "t")
    (tmp_path / "new.py").write_text("z = 3\n")
    second = _turn_message_for(spec, _ctx(tmp_path, facts={"lang": "python"}, stable=True), "t")
    assert "new.py" not in first
    assert "new.py" in second


def test_the_task_text_is_still_last_in_the_message(tmp_path):
    ctx = _ctx(tmp_path, facts={"lang": "python"}, mcp=True, stable=True)
    msg = _turn_message_for(REGISTRY["coder"], ctx, "the brief")
    assert msg.rstrip().endswith("the brief")


def test_the_switch_on_still_bills_the_tree_once(tmp_path):
    # A dispatch calls both seams once (static head + turn message). With the
    # switch on only _turn_message_for bills, so the tree is priced exactly once.
    usage = RunUsage()
    ctx = _ctx(tmp_path, facts={"lang": "python"}, usage=usage, stable=True)
    spec = REGISTRY["coder"]
    _system_prompt_for_dispatch(spec, ctx, "t")
    _turn_message_for(spec, ctx, "t")
    assert usage.per_role["coder"].tree_injections == 1
