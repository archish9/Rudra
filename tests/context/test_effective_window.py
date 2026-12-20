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

from deepagents.middleware.summarization import compute_summarization_defaults

from rudra.context.budget import (
    MIN_RECALL_TOKENS,
    MIN_TOOL_RESULT_TOKENS,
    RECALL_FRACTION,
    SAFE_WINDOW_FRACTION,
    SUMMARY_TRIGGER_FRACTION,
    TOOL_RESULT_FRACTION,
    effective_context_tokens,
    evict_kwargs,
    evict_limit,
    recall_limit,
    resolve_advertised,
    safe_window_for,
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


# --- safe_window_for: the clamp target -- prefer the server's advertised safe
# window (DIVIDED so the 0.85 trigger lands on the chain, capped at max_seq_len),
# else a conservative fraction of max_seq_len (OPEN-193 Task 4; OPEN-213; OPEN-214). ---


def test_safe_window_for_prefers_the_servers_advertised_safe_window():
    # the server published safe_prefix_chain.tokens -> derive a WINDOW from it by
    # dividing by 0.85 (OPEN-213), capped at max_seq_len (OPEN-214: no cold clamp).
    # int(28355/0.85) = 33358 > 32768, so the max_seq_len cap binds.
    assert safe_window_for(32768, 28355) == 32768


def test_safe_window_for_falls_back_to_the_fraction_of_max_when_no_safe_window():
    assert safe_window_for(32768, None) == int(32768 * SAFE_WINDOW_FRACTION) == 24576


def test_safe_window_for_is_none_when_the_server_advertised_nothing():
    assert safe_window_for(None, None) is None


def test_safe_window_for_ignores_a_non_positive_safe_window_and_falls_back():
    assert safe_window_for(32768, 0) == 24576
    assert safe_window_for(32768, -1) == 24576


def test_safe_window_for_ignores_a_non_positive_max_when_there_is_no_safe_window():
    assert safe_window_for(0, None) is None
    assert safe_window_for(-1, None) is None


def test_safe_window_for_uses_the_safe_window_even_without_a_max():
    # no max_seq_len -> no ceiling cap; the division still applies (OPEN-214: no
    # cold clamp, so the full advert divides).
    assert safe_window_for(None, 28355) == int(28355 / SUMMARY_TRIGGER_FRACTION)


# --- OPEN-213 (5.1 division) + OPEN-214 (5.2 cold clamp DELETED). ---


def test_summary_trigger_fraction_matches_deepagents():
    # Pin to deepagents' LIVE value, never a restated literal (CLAUDE.md lesson 4):
    # the division must cancel the multiply deepagents applies at the trigger.
    class _M:
        profile = {"max_input_tokens": 32768}

    trigger = compute_summarization_defaults(_M())["trigger"]
    assert trigger[0] == "fraction"
    assert SUMMARY_TRIGGER_FRACTION == trigger[1]


def test_cold_clamp_constant_is_gone():
    # OPEN-214: COLD_FIRST_REQUEST_TOKENS was deleted when Vaayu's advert became a
    # boot-stable, cold-clamped-on-its-side capability. Guard against it returning.
    import rudra.context.budget as budget

    assert not hasattr(budget, "COLD_FIRST_REQUEST_TOKENS")


def test_division_lands_the_trigger_on_a_warm_advert():
    # advert below max_seq_len: no cap, 0.85 * window == the chain (trigger on chain).
    window = safe_window_for(32768, 19990)
    assert window == int(19990 / SUMMARY_TRIGGER_FRACTION)  # 23517
    assert round(SUMMARY_TRIGGER_FRACTION * window) == 19989  # on the chain


def test_boot_stable_advert_divides_and_caps_at_max_seq_len():
    # OPEN-214: the new boot-stable advert is tokens = max_seq_len. int(32768/0.85)
    # = 38550 > 32768, so the max_seq_len cap binds and the window is 32768; the
    # trigger (0.85 * 32768 = 27852) is the full advertised chain, not 0.85 of it.
    window = safe_window_for(32768, 32768)
    assert window == 32768
    assert int(SUMMARY_TRIGGER_FRACTION * window) == 27852


def test_divided_window_never_exceeds_max_seq_len():
    assert safe_window_for(32768, 28355) <= 32768


def test_fallback_branch_is_unchanged():
    # no advertised safe window -> 0.75 * max_seq_len, division NOT applied.
    assert safe_window_for(32768, None) == int(32768 * SAFE_WINDOW_FRACTION) == 24576
    assert safe_window_for(32768, 0) == 24576
    assert safe_window_for(None, None) is None


# --- effective_context_tokens: clamp the user's value to the (already-resolved)
# safe window; the fraction lives in safe_window_for, never applied twice. ---


def test_an_undeclared_window_takes_the_safe_window():
    assert effective_context_tokens(cfg_none, "coder", advertised=24576) == 24576


def test_a_user_value_under_the_safe_window_is_kept_exactly():
    assert effective_context_tokens(cfg_16384, "coder", advertised=24576) == 16384


def test_a_user_value_over_the_safe_window_is_clamped_to_it():
    assert effective_context_tokens(cfg_32768, "coder", advertised=24576) == 24576
    # and to the server's own advertised safe window when that is the target
    assert effective_context_tokens(cfg_32768, "coder", advertised=28355) == 28355


def test_nothing_advertised_and_nothing_declared_stays_none():
    # today's behaviour exactly -- deepagents keeps its fixed 170k trigger
    assert effective_context_tokens(cfg_none, "coder", advertised=None) is None


def test_nothing_advertised_keeps_the_users_own_value_unclamped():
    assert effective_context_tokens(cfg_32768, "coder", advertised=None) == 32768


def test_a_nonsense_advertised_value_is_ignored():
    for bad in (0, -1):
        assert effective_context_tokens(cfg_none, "coder", advertised=bad) is None
        # ...and a non-positive target must not clamp a user's own value either
        assert effective_context_tokens(cfg_32768, "coder", advertised=bad) == 32768


def test_roles_are_resolved_independently():
    # two roles, different context_tokens, same safe window: each resolves on its own
    cfg = _cfg(
        default_ctx=None,
        planner={"context_tokens": 8192},
        coder={"context_tokens": 32768},
    )
    assert effective_context_tokens(cfg, "planner", advertised=24576) == 8192
    assert effective_context_tokens(cfg, "coder", advertised=24576) == 24576
    # an unconfigured role falls back to `default` (None) -> takes the safe window
    assert effective_context_tokens(cfg, "reviewer", advertised=24576) == 24576


# --- Task 2: the switch, and threading the advertised number into build_model ---


def _with_switch(cfg, on):
    return replace(cfg, agent=replace(cfg.agent, window_from_server=on))


def test_window_from_server_defaults_to_true():
    # OPEN-193 Task 4 Step 3: the window is read from the server's advertised safe
    # window by default. Deriving nothing (no server, no advertised window) is
    # byte-identical to the old behaviour, so the default-on switch is safe.
    assert make_config().agent.window_from_server is True


def test_the_switch_off_uses_the_raw_key_exactly_as_today():
    # safe window 24576, context_tokens 32768, switch OFF -> profile says 32768
    cfg = _with_switch(make_config(context_tokens=32768), False)
    model = build_model("coder", cfg, advertised_window=24576)
    assert model.profile["max_input_tokens"] == 32768


def test_the_switch_on_clamps_a_user_value_over_the_safe_window():
    # advertised_window is the already-resolved safe window (24576 here)
    cfg = _with_switch(make_config(context_tokens=32768), True)
    model = build_model("coder", cfg, advertised_window=24576)
    assert model.profile["max_input_tokens"] == 24576


def test_the_switch_on_derives_an_undeclared_window():
    cfg = _with_switch(make_config(context_tokens=None), True)
    model = build_model("coder", cfg, advertised_window=24576)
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
    model = build_model("coder", cfg, advertised_window=24576)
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
    # user 32768, safe window 24576 -> eviction off the clamped 24576
    expected = max(int(24576 * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS)
    assert evict_limit(cfg_32768, "coder", advertised=24576) == expected


def test_recall_limit_follows_the_derived_window_too():
    assert recall_limit(cfg_32768, "coder", advertised=24576) == int(24576 * RECALL_FRACTION)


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
    window = effective_context_tokens(cfg_32768, "coder", advertised=24576)
    assert evict_limit(cfg_32768, "coder", advertised=24576) == max(
        int(window * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS
    )


def test_evict_kwargs_threads_the_advertised_window_into_the_middleware_dict():
    kw = evict_kwargs(cfg_32768, "coder", advertised=24576)
    assert kw["tool_token_limit_before_evict"] == max(
        int(24576 * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS
    )
    # and unchanged when nothing is advertised
    assert evict_kwargs(cfg_32768, "coder", advertised=None) == evict_kwargs(cfg_32768, "coder")
