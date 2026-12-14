"""The window warning: a project's context_tokens against the server's SAFE window.

Pure, like the rest of `context/budget.py`. Each role is judged against the safe
window of the endpoint IT reaches, so a role pointed at a smaller server is warned
even when a sibling at a bigger one is fine (OPEN-188). The safe window itself is
resolved by `safe_window_for` (OPEN-193: the server's advertised safe_prefix_chain,
else 0.75 x max_seq_len); window_warning receives that resolved number and compares
against it directly -- the same number the clamp uses, so warn and clamp agree.
"""

from __future__ import annotations

from dataclasses import replace

from rudra.context.budget import SAFE_WINDOW_FRACTION, window_warning
from tests.test_llm_factory import make_config

URL = "http://localhost:8000/v1"
OTHER = "http://localhost:9000/v1"


def _cfg(default_ctx=None, default_base=URL, **role_overrides):
    """A Config whose `default` role sits at `default_base`, plus named roles."""
    cfg = make_config(
        provider="vaayu", base_url=default_base, model="m", context_tokens=default_ctx
    )
    models = {"default": cfg.model_for("default")}
    for name, overrides in role_overrides.items():
        models[name] = replace(cfg.model_for("default"), **overrides)
    return replace(cfg, models=models)


def test_safe_window_fraction_is_three_quarters():
    assert SAFE_WINDOW_FRACTION == 0.75


def test_a_window_over_the_safe_window_warns():
    # context_tokens = 32768, safe window 24576 -> over the line
    msg = window_warning(_cfg(default_ctx=32768), advertised={URL: 24576})
    assert msg is not None
    assert "24,576" in msg


def test_a_window_at_the_safe_number_exactly_does_not_warn():
    assert window_warning(_cfg(default_ctx=24576), advertised={URL: 24576}) is None


def test_no_advertised_safe_window_means_no_warning():
    assert window_warning(_cfg(default_ctx=32768), advertised={URL: None}) is None


def test_an_undeclared_context_tokens_means_no_warning():
    # the rudra-init default: the key is commented out
    assert window_warning(_cfg(default_ctx=None), advertised={URL: 24576}) is None


def test_the_warning_names_every_role_over_the_line_sorted():
    cfg = _cfg(
        default_ctx=None,
        planner={"context_tokens": 32768},
        coder={"context_tokens": 32768},
    )
    msg = window_warning(cfg, advertised={URL: 24576})
    assert msg is not None
    assert "coder, planner" in msg


def test_a_role_pointed_at_a_different_endpoint_is_judged_against_that_one():
    # Two endpoints with safe windows 24576 and 6144. Both roles ask for 16384 --
    # fine against the big one, over against the small one.
    cfg = _cfg(
        default_ctx=None,
        planner={"context_tokens": 16384, "base_url": URL},
        coder={"context_tokens": 16384, "base_url": OTHER},
    )
    msg = window_warning(cfg, advertised={URL: 24576, OTHER: 6144})
    assert msg is not None
    assert "coder" in msg
    assert "planner" not in msg
    assert "6,144" in msg


def test_with_the_switch_off_the_warning_says_it_may_400_and_to_lower_it():
    # OPEN-188 behaviour: with window_from_server OFF nothing clamps, so the long
    # request really can 400, and the remedy is the user's to apply. The switch
    # defaults ON (OPEN-193 Task 4), so this test turns it off explicitly.
    cfg = _cfg(default_ctx=32768)
    cfg = replace(cfg, agent=replace(cfg.agent, window_from_server=False))
    msg = window_warning(cfg, advertised={URL: 24576})
    assert msg is not None
    assert "HTTP 400" in msg
    assert "lower context_tokens" in msg


def test_with_the_switch_on_the_warning_says_the_window_was_clamped():
    # OPEN-193: window_from_server on means Rudra CLAMPS, so the old consequence
    # (compaction may never trigger / HTTP 400) is false and must not be shown --
    # a clamped user is told their number moved, not that they are in danger.
    cfg = _cfg(default_ctx=32768)
    cfg = replace(cfg, agent=replace(cfg.agent, window_from_server=True))
    msg = window_warning(cfg, advertised={URL: 24576})
    assert msg is not None
    assert "24,576" in msg
    assert "clamp" in msg.lower()
    assert "HTTP 400" not in msg


def test_the_warning_contains_no_api_key():
    cfg = _cfg(default_ctx=32768)
    cfg = replace(cfg, models={"default": replace(cfg.model_for("default"), api_key="sk-secret")})
    msg = window_warning(cfg, advertised={URL: 24576})
    assert msg is not None
    assert "sk-" not in msg
