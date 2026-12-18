"""OPEN-194 Task 4: the planner's mutable blocks ride the turn message.

Mirrors the subagent split (tests/subagents/test_prompt_split.py) for the three
planner stages: the static head (header + REQUEST + stage body + CANNOT_FINISH)
stays byte-identical across dispatches, and the mutable blocks (the project
structure listing, facts, recall) move onto the turn message so a prefix cache
can borrow the head.

The stage bodies say "The facts you are given are settled" (OPEN-208 reworded
them from "above", which the OPEN-194 split had made spatially wrong once the
facts moved onto the turn message). The 6-run Vaayu A/B in scripts/evidence/
open208-* found moving the facts out does NOT degrade plan quality, so the
reword is a pure truth fix that keeps this cache-stable arrangement.
"""

from __future__ import annotations

import pytest
from rich.console import Console

from rudra.agent.planner_agent import (
    STAGES,
    build_planner_prompt,
    consult_planner,
    create_planner_agent,
    planner_turn_blocks,
)
from rudra.context.usage import RunUsage
from rudra.facts import FactStore


@pytest.fixture
def coded_defaults(tmp_path, monkeypatch):
    """get_config() reads the shipped defaults (ollama, no network), not the
    developer's .env -- same as test_no_direct_provider_imports."""
    from rudra.config import reset_config

    monkeypatch.chdir(tmp_path)
    reset_config()
    yield
    reset_config()


def _facts(mapping: dict[str, str] | None) -> FactStore | None:
    if mapping is None:
        return None
    store = FactStore()
    for key, value in mapping.items():
        store.record(key, value, why="test", source="inferred")
    return store


@pytest.mark.parametrize("stage", STAGES)
def test_stable_head_omits_mutable_blocks_but_keeps_request_and_body(tmp_path, stage):
    (tmp_path / "app.py").write_text("x = 1\n")
    head = build_planner_prompt(
        "build a web API", tmp_path, _facts({"lang": "python"}), stage=stage, stable_head=True
    )
    assert "## PROJECT STRUCTURE" not in head  # listing moved out
    assert "## PROJECT FACTS" not in head  # facts moved out
    assert "## REQUEST" in head  # the request stays with the methodology
    assert "build a web API" in head
    assert "## YOUR STAGE" in head  # the stage body stays
    assert "## WHAT YOU CANNOT DO" in head  # CANNOT_FINISH stays


@pytest.mark.parametrize("stage", STAGES)
def test_stable_head_is_identical_across_changed_state(tmp_path, stage):
    a = build_planner_prompt(
        "build a web API", tmp_path, _facts({"lang": "python"}), stage=stage, stable_head=True
    )
    (tmp_path / "new.py").write_text("y = 2\n")
    b = build_planner_prompt(
        "build a web API", tmp_path, _facts({"lang": "rust"}), stage=stage, stable_head=True
    )
    assert a == b


def test_stable_head_off_is_todays_full_prompt(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\n")
    default = build_planner_prompt("build a web API", tmp_path, _facts({"lang": "python"}))
    off = build_planner_prompt(
        "build a web API", tmp_path, _facts({"lang": "python"}), stable_head=False
    )
    assert default == off  # off is the default, byte-for-byte today
    assert "## PROJECT STRUCTURE" in default
    assert "## PROJECT FACTS" in default


def test_turn_blocks_carry_structure_and_facts(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\n")
    blocks = planner_turn_blocks(
        "build a web API", tmp_path, _facts({"lang": "python"}), can_read=True
    )
    assert "## PROJECT STRUCTURE" in blocks
    assert "## PROJECT FACTS" in blocks
    assert "lang = python" in blocks


def test_turn_blocks_respect_greenfield(tmp_path):
    # The greenfield boolean must reach the turn blocks' structure form, the same
    # one create_planner_agent hands the tools -- they must not disagree.
    readable = planner_turn_blocks("x", tmp_path, None, can_read=True)
    greenfield = planner_turn_blocks("x", tmp_path, None, can_read=False)
    assert "when this stage began" in readable
    assert "holds no files yet" in greenfield


def test_billing_fires_once_when_split(tmp_path):
    (tmp_path / "app.py").write_text("x = 1\n")
    usage = RunUsage()
    build_planner_prompt("x", tmp_path, _facts({"a": "b"}), stable_head=True, usage=usage)
    planner_turn_blocks("x", tmp_path, _facts({"a": "b"}), can_read=True, usage=usage)
    assert usage.per_role["planner"].tree_injections == 1


def test_create_planner_agent_default_on_splits_and_fills_the_box(
    tmp_path, monkeypatch, coded_defaults
):
    captured: dict = {}

    def fake_create_deep_agent(**call):
        captured.update(call)
        return object()

    monkeypatch.setattr("rudra.agent.planner_agent.create_deep_agent", fake_create_deep_agent)
    (tmp_path / "app.py").write_text("x = 1\n")
    box: list[str] = []
    create_planner_agent(
        task="build a web API",
        project_path=tmp_path,
        filesystem_backend=object(),
        checkpointer=None,
        console=Console(quiet=True),
        stage="breakdown",
        turn_blocks_out=box,
    )
    # default stable_prompt_head is True -> head is static, blocks in the box
    assert "## PROJECT STRUCTURE" not in captured["system_prompt"]
    assert box and "## PROJECT STRUCTURE" in box[0]


async def test_consult_planner_prepends_the_turn_blocks(tmp_path, monkeypatch):
    sent: dict = {}

    async def fake_stream(agent, message, **kwargs):
        sent["message"] = message

    monkeypatch.setattr("rudra.agent.planner_agent._stream_planner_turn", fake_stream)

    from rudra.loop.ledger import Ledger

    await consult_planner(
        object(),
        Ledger(),
        "build a web API",
        stage="breakdown",
        gate=None,
        console=Console(quiet=True),
        session_id="s1",
        turn_blocks="## PROJECT STRUCTURE\n\n<listing>",
    )
    assert sent["message"].startswith("## PROJECT STRUCTURE")
    assert sent["message"].rstrip().endswith("build a web API")


# --- OPEN-207: the switch must never DROP a block ---------------------------


def test_no_box_under_the_switch_keeps_the_blocks_in_the_head(
    tmp_path, monkeypatch, coded_defaults
):
    """A caller that omits `turn_blocks_out` must still get the mutable blocks.

    OPEN-207: `stable_head` relocates the blocks onto the turn message, and the
    only thing that renders them there is the `turn_blocks_out` box. With the
    switch on (the default) and no box, `build_planner_prompt(stable_head=True)`
    emitted no structure/facts/recall and nothing else rendered them either --
    so the stage ran with no PROJECT STRUCTURE, no facts and no recall at all,
    silently. Relocating a block is the feature; losing one is the bug.
    """
    captured: dict = {}

    def fake_create_deep_agent(**call):
        captured.update(call)
        return object()

    monkeypatch.setattr("rudra.agent.planner_agent.create_deep_agent", fake_create_deep_agent)
    (tmp_path / "app.py").write_text("x = 1\n")
    create_planner_agent(
        task="build a web API",
        project_path=tmp_path,
        filesystem_backend=object(),
        checkpointer=None,
        console=Console(quiet=True),
        stage="architect",
        facts=_facts({"lang": "python"}),
        # turn_blocks_out deliberately omitted -- the degenerate case.
    )
    assert "## PROJECT STRUCTURE" in captured["system_prompt"]
    assert "## PROJECT FACTS" in captured["system_prompt"]
    assert "lang = python" in captured["system_prompt"]
