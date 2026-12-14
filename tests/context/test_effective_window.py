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

import socket
from dataclasses import replace

from rudra.context.budget import (
    MIN_RECALL_TOKENS,
    MIN_TOOL_RESULT_TOKENS,
    RECALL_FRACTION,
    SAFE_WINDOW_FRACTION,
    TOOL_RESULT_FRACTION,
    effective_context_tokens,
    evict_kwargs,
    evict_limit,
    recall_limit,
    resolve_advertised,
)
from rudra.llm import build_model
from tests.test_llm_factory import make_config

URL = "http://localhost:8000/v1"
OTHER = "http://localhost:9000/v1"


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


# --- Task 2: the switch, and threading the advertised number into build_model ---


def _with_switch(cfg, on):
    return replace(cfg, agent=replace(cfg.agent, window_from_server=on))


def test_window_from_server_defaults_to_false():
    assert make_config().agent.window_from_server is False


def test_the_switch_off_uses_the_raw_key_exactly_as_today():
    # advertised 32768, context_tokens 32768, switch OFF -> profile says 32768
    cfg = _with_switch(make_config(context_tokens=32768), False)
    model = build_model("coder", cfg, advertised_window=32768)
    assert model.profile["max_input_tokens"] == 32768


def test_the_switch_on_clamps_a_user_value_over_the_safe_window():
    cfg = _with_switch(make_config(context_tokens=32768), True)
    model = build_model("coder", cfg, advertised_window=32768)
    assert model.profile["max_input_tokens"] == 24576


def test_the_switch_on_derives_an_undeclared_window():
    cfg = _with_switch(make_config(context_tokens=None), True)
    model = build_model("coder", cfg, advertised_window=32768)
    assert model.profile["max_input_tokens"] == 24576


def test_the_switch_on_without_an_advertised_number_is_todays_behaviour():
    # switch on but the server advertised nothing -> cannot derive -> raw key (None)
    cfg = _with_switch(make_config(context_tokens=None), True)
    model = build_model("coder", cfg, advertised_window=None)
    assert model.profile is None


def test_build_model_still_makes_no_network_call(monkeypatch):
    # build_model's contract is "no network call" -- threading the advertised
    # window must not tempt it to probe. Prove it by making any socket explode.
    def no_net(*args, **kwargs):
        raise AssertionError("build_model must make no network call")

    monkeypatch.setattr(socket.socket, "connect", no_net)
    monkeypatch.setattr(socket, "getaddrinfo", no_net)
    cfg = _with_switch(make_config(context_tokens=32768), True)
    model = build_model("coder", cfg, advertised_window=32768)
    assert model.profile["max_input_tokens"] == 24576


# --- Task 2: resolving a role's advertised ceiling (switch-gated, per endpoint) ---
#
# `resolve_advertised` is the one place the per-endpoint hints + the switch turn
# into the scalar threaded to build_model / evict_limit / recall_limit. Pure,
# with `base_for` injected the way window_warning takes it.


def _byurl(settings):
    return settings.base_url


def test_resolve_advertised_is_none_when_the_switch_is_off():
    cfg = _with_switch(_cfg(default_ctx=None), False)
    assert resolve_advertised(cfg, "coder", {URL: 32768}, base_for=_byurl) is None


def test_resolve_advertised_reads_the_roles_endpoint_ceiling_when_on():
    cfg = _with_switch(_cfg(default_ctx=None), True)
    assert resolve_advertised(cfg, "coder", {URL: 32768}, base_for=_byurl) == 32768


def test_resolve_advertised_is_none_when_no_window_was_advertised():
    cfg = _with_switch(_cfg(default_ctx=None), True)
    assert resolve_advertised(cfg, "coder", {}, base_for=_byurl) is None
    assert resolve_advertised(cfg, "coder", None, base_for=_byurl) is None
    assert resolve_advertised(cfg, "coder", {URL: None}, base_for=_byurl) is None


def test_resolve_advertised_picks_the_ceiling_of_the_endpoint_the_role_reaches():
    cfg = _with_switch(_cfg(default_ctx=None, planner={"base_url": OTHER}), True)
    windows = {URL: 32768, OTHER: 8192}
    assert resolve_advertised(cfg, "coder", windows, base_for=_byurl) == 32768
    assert resolve_advertised(cfg, "planner", windows, base_for=_byurl) == 8192


def test_a_subagent_contexts_advertised_windows_thread_through_switch_gated():
    # The context plumbing: build.py reads context.advertised_windows + the
    # switch and resolves the subagent's endpoint ceiling.
    from types import SimpleNamespace

    from rudra.subagents.build import _advertised_window_for
    from rudra.subagents.registry import REGISTRY

    spec = REGISTRY["coder"]
    base_cfg = make_config(provider="vaayu", base_url=URL, model="m", context_tokens=None)

    ctx_on = SimpleNamespace(cfg=_with_switch(base_cfg, True), advertised_windows={URL: 32768})
    assert _advertised_window_for(spec, ctx_on) == 32768

    ctx_off = SimpleNamespace(cfg=_with_switch(base_cfg, False), advertised_windows={URL: 32768})
    assert _advertised_window_for(spec, ctx_off) is None

    ctx_no_windows = SimpleNamespace(cfg=_with_switch(base_cfg, True), advertised_windows=None)
    assert _advertised_window_for(spec, ctx_no_windows) is None


# --- Task 3: eviction and recall follow the DERIVED window (the decision) ---
#
# The decision, with the arithmetic: evict_limit and recall_limit read the
# derived window, not the raw key, so the project's "one number, several
# consumers" rule holds -- clamping the compaction trigger clamps the eviction
# threshold and the recall block by the same ratio, and they cannot drift.


def test_evict_limit_follows_the_derived_window_not_the_raw_key():
    # user 32768, advertised 32768 -> derived 24576 -> eviction off 24576
    expected = max(int(24576 * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS)
    assert evict_limit(cfg_32768, "coder", advertised=32768) == expected


def test_recall_limit_follows_the_derived_window_too():
    assert recall_limit(cfg_32768, "coder", advertised=32768) == int(24576 * RECALL_FRACTION)


def test_eviction_and_recall_are_unchanged_when_no_window_is_advertised():
    # advertised=None is exactly the switch-off / today path: byte-identical to
    # the raw-key computation (the default keyword keeps every current caller).
    assert evict_limit(cfg_32768, "coder", advertised=None) == evict_limit(cfg_32768, "coder")
    assert recall_limit(cfg_32768, "coder", advertised=None) == recall_limit(cfg_32768, "coder")
    assert evict_limit(cfg_32768, "coder") == max(
        int(32768 * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS
    )
    assert recall_limit(cfg_32768, "coder") == max(int(32768 * RECALL_FRACTION), MIN_RECALL_TOKENS)


def test_eviction_and_summarization_cannot_drift_both_from_one_number():
    # the invariant evict_limit's docstring claims: the eviction threshold and the
    # compaction trigger both derive from the SAME effective window.
    window = effective_context_tokens(cfg_32768, "coder", advertised=32768)
    assert evict_limit(cfg_32768, "coder", advertised=32768) == max(
        int(window * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS
    )


def test_evict_kwargs_threads_the_advertised_window_into_the_middleware_dict():
    kw = evict_kwargs(cfg_32768, "coder", advertised=32768)
    assert kw["tool_token_limit_before_evict"] == max(
        int(24576 * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS
    )
    # and unchanged when nothing is advertised
    assert evict_kwargs(cfg_32768, "coder", advertised=None) == evict_kwargs(cfg_32768, "coder")
