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


def _review_rules(level):
    return " ".join(_head("reviewer", level).split())


@pytest.mark.parametrize("level", ON)
def test_a_claim_only_running_could_settle_goes_under_not_checked(level):
    """OPEN-224: ultra-r1 and ultra-r2 filed "will crash after install" as
    Must fix. It installs and runs; the reviewer cannot run anything."""
    flat = _review_rules(level)
    assert "You cannot run, install or import anything" in flat
    assert "is never a finding: name it under `Not checked:`" in flat


@pytest.mark.parametrize("level", ON)
def test_the_reviewer_checks_every_name_a_file_points_at(level):
    """OPEN-224: ia-ultra registered `unitbox.cli:main` with no cli.py; the
    review listed both facts and said "Looks good"."""
    flat = _review_rules(level)
    assert "Check every name a file points at" in flat
    assert "`[project.scripts]`" in flat
    assert "points at no file or function in the project" in flat


@pytest.mark.parametrize("level", ON)
def test_the_reviewer_works_a_known_case_for_every_table_entry(level):
    """OPEN-224: ultra-r0 inverted two factors; the review called the
    formula correct. Round 2: told only to "work one case", both replays still
    passed it -- one computed 5 km as 0.0000031 miles and checked only that
    the round trip came back. The examples are deliberately units the A/B
    task does not have, so a pass is the procedure, not a copied answer."""
    flat = _review_rules(level)
    assert "Check numbers, not only the formula" in flat
    assert "put 1 of that unit through the code's own formula" in flat
    assert "an hour is 3600 seconds" in flat
    assert "A round trip proves nothing" in flat


@pytest.mark.parametrize("level", ON)
def test_the_report_holds_conclusions_and_the_verdict_follows_them(level):
    """OPEN-224: ultra-r2 wrote "I was wrong" inside a Must fix finding and
    kept the Must fix verdict."""
    flat = _review_rules(level)
    assert "never your working" in flat
    assert "`Must fix` only when a Must fix finding remains" in flat


@pytest.mark.parametrize("level", ON)
def test_the_reviewer_settles_each_finding_once(level):
    """OPEN-224 round 2: two replays re-checked the same findings until the
    4,000-token cap (2,167 s and 2,198 s, one reply each) and gave no verdict.
    A check gets one pass; what one pass cannot settle is not checked."""
    flat = _review_rules(level)
    assert "Settle each finding once" in flat
    assert "do not come back to it" in flat
    assert "one check cannot settle goes under `Not checked:`" in flat
    assert "never list your findings twice" in flat


@pytest.mark.parametrize("level", ON)
def test_a_clean_review_still_says_what_it_could_not_check(level):
    flat = _review_rules(level)
    clean = flat[flat.index("Nothing found:") :]
    assert "`Verdict: Looks good.`" in clean
    assert "`Not checked:`" in clean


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
