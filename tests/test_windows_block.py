"""`_windows_block`: the per-role window record main_agent writes to meta.json.

item 2. The tag and the effective number come from the SAME advertised_windows
the clamp uses, so a baseline run's meta.json records which window it ran with
and why -- not merely that the window_from_server switch was on (handoff §6).
"""

from __future__ import annotations

from dataclasses import replace

from rudra.agent.main_agent import _windows_block
from rudra.config import AgentConfig
from rudra.context.budget import safe_window_for
from rudra.llm.batching import EndpointHints
from tests.test_llm_factory import make_config

BASE = "http://localhost:8000/v1"


def _cfg(context_tokens, *, window_from_server=True):
    cfg = make_config(provider="vaayu", base_url=BASE, context_tokens=context_tokens)
    return replace(cfg, agent=AgentConfig(verbose=False, window_from_server=window_from_server))


def test_an_advertised_server_window_with_no_user_value_reads_advertised():
    hints = {
        BASE: EndpointHints(
            max_seq_len=32768,
            safe_window=32768,
            safe_window_source="data.0.safe_prefix_chain.tokens",
            answered=True,
        )
    }
    advertised = {BASE: safe_window_for(32768, 32768)}  # 32768
    block = _windows_block(_cfg(None), hints, advertised)
    assert block["coder"]["declared_context_tokens"] is None
    assert block["coder"]["effective_context_tokens"] == 32768
    assert block["coder"]["window_source"] == "advertised"


def test_a_user_value_over_the_advert_is_recorded_clamped():
    hints = {
        BASE: EndpointHints(
            max_seq_len=32768,
            safe_window=32768,
            safe_window_source="data.0.safe_prefix_chain.tokens",
            answered=True,
        )
    }
    advertised = {BASE: safe_window_for(32768, 32768)}
    block = _windows_block(_cfg(40000), hints, advertised)
    assert block["coder"]["declared_context_tokens"] == 40000
    assert block["coder"]["effective_context_tokens"] == 32768  # clamped down
    assert block["coder"]["window_source"] == "user-clamped"


def test_a_server_without_a_safe_window_reads_fallback():
    hints = {
        BASE: EndpointHints(
            max_seq_len=32768, safe_window=None, safe_window_source=None, answered=True
        )
    }
    advertised = {BASE: safe_window_for(32768, None)}  # 0.75 * 32768 = 24576
    block = _windows_block(_cfg(None), hints, advertised)
    assert block["coder"]["effective_context_tokens"] == 24576
    assert block["coder"]["window_source"] == "fallback"


def test_the_switch_off_records_the_users_value_as_the_source():
    """With window_from_server off, nothing is advertised to the role, so the
    effective window is the user's own value and the source is `user`."""
    hints = {
        BASE: EndpointHints(
            max_seq_len=32768, safe_window=32768, safe_window_source="x", answered=True
        )
    }
    advertised = {BASE: safe_window_for(32768, 32768)}
    block = _windows_block(_cfg(16384, window_from_server=False), hints, advertised)
    assert block["coder"]["effective_context_tokens"] == 16384
    assert block["coder"]["window_source"] == "user"


def test_the_block_carries_no_api_key():
    """§8a: meta.json is attached to public issues -- numbers and a tag only."""
    hints = {BASE: EndpointHints(max_seq_len=32768, safe_window=32768, answered=True)}
    advertised = {BASE: safe_window_for(32768, 32768)}
    block = _windows_block(_cfg(None), hints, advertised)
    for row in block.values():
        assert set(row) == {
            "declared_context_tokens",
            "effective_context_tokens",
            "window_source",
        }
