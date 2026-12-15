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

from rudra.context.usage import RunUsage
from rudra.facts import FactStore
from rudra.subagents.build import _prompt_for, _static_prompt_for, _turn_blocks_for
from rudra.subagents.registry import REGISTRY


def _facts(mapping: dict[str, str] | None) -> FactStore | None:
    if mapping is None:
        return None
    store = FactStore()
    for key, value in mapping.items():
        store.record(key, value, why="test", source="inferred")
    return store


def _ctx(tmp_path, *, facts=None, mcp=False, usage=None):
    """A duck-typed context like the real run builds, minus what each test omits."""
    for rel in ("b/two.py", "a/one.py", "c.txt", "a/z.py"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n")
    return SimpleNamespace(
        project_path=tmp_path,
        facts=_facts(facts),
        mcp=SimpleNamespace(servers=["mempalace"]) if mcp else None,
        usage=usage,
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
