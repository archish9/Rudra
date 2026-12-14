"""OPEN-193: the context window derived from the server's advertised ceiling.

`effective_context_tokens(cfg, role, *, advertised)` is pure, like the rest of
`context/budget.py`. Precedence, highest first:

1. the user's own `context_tokens`, clamped to `int(advertised * SAFE_WINDOW_FRACTION)`
   when it exceeds that and `advertised` is a positive number;
2. `int(advertised * SAFE_WINDOW_FRACTION)` when the user set nothing;
3. `None` -- nothing advertised and nothing declared, i.e. exactly today's behaviour.

A non-positive `advertised` is treated as "nothing advertised", so a server that
answers `0` cannot clamp a window to nothing.
"""

from __future__ import annotations

from dataclasses import replace

from rudra.context.budget import SAFE_WINDOW_FRACTION, effective_context_tokens
from tests.test_llm_factory import make_config

URL = "http://localhost:8000/v1"


def _cfg(default_ctx=None, **role_overrides):
    """A Config whose `default` role carries `default_ctx`, plus named roles."""
    cfg = make_config(provider="vaayu", base_url=URL, model="m", context_tokens=default_ctx)
    models = {"default": cfg.model_for("default")}
    for name, overrides in role_overrides.items():
        models[name] = replace(cfg.model_for("default"), **overrides)
    return replace(cfg, models=models)


cfg_none = _cfg(default_ctx=None)
cfg_16384 = _cfg(default_ctx=16384)
cfg_32768 = _cfg(default_ctx=32768)


def test_an_undeclared_window_is_derived_from_the_advertised_ceiling():
    assert effective_context_tokens(cfg_none, "coder", advertised=32768) == 24576


def test_a_user_value_under_the_safe_window_is_kept_exactly():
    assert effective_context_tokens(cfg_16384, "coder", advertised=32768) == 16384


def test_a_user_value_over_the_safe_window_is_clamped_to_it():
    assert effective_context_tokens(cfg_32768, "coder", advertised=32768) == 24576


def test_nothing_advertised_and_nothing_declared_stays_none():
    # today's behaviour exactly -- deepagents keeps its fixed 170k trigger
    assert effective_context_tokens(cfg_none, "coder", advertised=None) is None


def test_nothing_advertised_keeps_the_users_own_value_unclamped():
    assert effective_context_tokens(cfg_32768, "coder", advertised=None) == 32768


def test_a_nonsense_advertised_value_is_ignored():
    for bad in (0, -1):
        assert effective_context_tokens(cfg_none, "coder", advertised=bad) is None
        # ...and a non-positive ceiling must not clamp a user's own value either
        assert effective_context_tokens(cfg_32768, "coder", advertised=bad) == 32768


def test_the_clamp_target_uses_the_safe_window_fraction():
    # not a magic 24576: it is int(advertised * SAFE_WINDOW_FRACTION)
    assert effective_context_tokens(cfg_none, "coder", advertised=32768) == int(
        32768 * SAFE_WINDOW_FRACTION
    )


def test_roles_are_resolved_independently():
    # two roles, different context_tokens, same endpoint: each resolves on its own
    cfg = _cfg(
        default_ctx=None,
        planner={"context_tokens": 8192},
        coder={"context_tokens": 32768},
    )
    assert effective_context_tokens(cfg, "planner", advertised=32768) == 8192
    assert effective_context_tokens(cfg, "coder", advertised=32768) == 24576
    # an unconfigured role falls back to `default` (None) -> derived
    assert effective_context_tokens(cfg, "reviewer", advertised=32768) == 24576
