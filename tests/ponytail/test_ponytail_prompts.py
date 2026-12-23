"""The subagent prompts at ponytail full and ultra (OPEN-216, design §5.2-§5.5, §6)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from rich.console import Console

from rudra.config.loader import build_config
from rudra.subagents import SubagentContext
from rudra.subagents.build import _static_prompt_for
from rudra.subagents.registry import REGISTRY
from rudra.verify.stubs import scan_stubs

# Upstream pins its rule copies the same way (scripts/check-rule-copies.js).
# Lesson 4: a comment saying the rules survived needs a test.
INVARIANTS = (
    "never about the change itself",
    "grep every caller",
    "correct on edge cases",
    "shortcut: <the limit>, <when to upgrade>",
    "data it would destroy or expose",
    "validation at trust boundaries",
    "prevents data loss",
    "security",
    "accessibility",
)
ON = ["full", "ultra"]


def _ctx(level):
    return SimpleNamespace(
        project_path="/p", cfg=SimpleNamespace(agent=SimpleNamespace(ponytail=level))
    )


def _head(name, level):
    return _static_prompt_for(REGISTRY[name], _ctx(level))


@pytest.mark.parametrize("level", ON)
def test_the_coder_carries_every_ponytail_invariant(level):
    # Whitespace flattened: a phrase pinned here must survive re-wrapping the prose.
    p = " ".join(_head("coder", level).split())
    for phrase in INVARIANTS:
        assert phrase in p, phrase


@pytest.mark.parametrize("level", ON)
def test_the_coder_keeps_the_root_cause_steps_and_no_run_order(level):
    p = _head("coder", level)
    assert "ROOT CAUSE" in p and "SMALLEST single change" in p
    assert "run the tests yourself" not in p.lower()


@pytest.mark.parametrize("level", ON)
def test_only_the_coder_is_told_to_open_with_left_out(level):
    assert "Left out:" in _head("coder", level)
    assert "Left out:" not in _head("tester", level)


@pytest.mark.parametrize("level", ON)
def test_the_tester_gets_the_quality_rule_and_nothing_contradicting_it(level):
    p = " ".join(_head("tester", level).split()).lower()
    assert "one good test per risky behaviour" in p
    assert "assert what the code returns" in p
    assert "never assert that something is absent or empty" in p  # the existing rule survives
    for bad in ("need no test", "needs no test", "assert the edge cases: empty"):
        assert bad not in p


def test_full_and_ultra_subagent_prompts_are_identical():
    for name in REGISTRY:
        assert _head(name, "full") == _head(name, "ultra"), name


def test_shortcut_comments_do_not_trip_the_stub_scan(tmp_path):
    (tmp_path / "store.py").write_text(
        "# shortcut: in-memory only, move to sqlite past 10k rows\nROWS = []\n",
        encoding="utf-8",
    )
    assert scan_stubs(tmp_path, ["store.py"]) == ()


def test_a_real_run_context_renders_ponytail(tmp_path):
    """Guards the getattr fallback: a misspelt attribute path would read "off"."""
    cfg = build_config(tmp_path)  # shipped default: ultra
    ctx = SubagentContext(
        project_path=tmp_path, backend=None, gate=None, console=Console(quiet=True), cfg=cfg
    )
    assert "never about the change itself" in _static_prompt_for(REGISTRY["coder"], ctx)


@pytest.mark.parametrize("level", ON)
def test_the_reviewer_puts_the_verdict_second_and_bounds_its_findings(level):
    flat = " ".join(_head("reviewer", level).split())
    assert flat.index("What this change does:") < flat.index("Verdict:") < flat.index("Must fix")
    assert "at most 20 findings" in flat.lower()
    for part in ("What this is:", "Problem:", "Fix:", "If we skip it:", "Not checked:"):
        assert part in flat, part


@pytest.mark.parametrize("level", ON)
def test_the_reviewer_is_named_no_tool_it_lacks(level):
    """Anti-goal A5: a prompt must not ask for what the agent has no tool for."""
    p = _head("reviewer", level)
    for tool in ("run_tests", "execute", "write_file", "edit_file"):
        assert tool not in p, tool
    assert REGISTRY["reviewer"].fs_tools == ("ls", "read_file", "glob", "grep")


@pytest.mark.parametrize("level", ON)
def test_the_coder_is_shown_the_left_out_line_unquoted_and_on_its_own(level):
    """OPEN-220: a quoted `"nothing"` in the prompt came back quoted, and
    says_nothing read it as a real omission on every task."""
    flat = " ".join(_head("coder", level).split())
    assert "`Left out: nothing`" in flat and "on its own line" in flat
    assert '"nothing"' not in flat
