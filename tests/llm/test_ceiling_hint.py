"""The advertised context ceiling, read off the one `/v1/models` startup probe.

The sibling of `test_batching_hint.py`: the same single GET now also yields the
server's `max_seq_len`, through candidate key paths, while a startup probe still
never raises. `ok` / `_models_payload` are mirrored from that file; `boom` is the
dead-endpoint transport it does not define (it has `raising`, which this mirrors).
"""

from __future__ import annotations

import json

import httpx

from rudra.llm.batching import (
    CEILING_KEY_PATHS,
    SAFE_WINDOW_KEY_PATHS,
    STREAMING_KEY_PATHS,
    EndpointHints,
    ceiling_silence_notices,
    meta_batching_block,
    read_client_concurrency,
    read_endpoint_hints,
)

URL = "http://localhost:8000/v1"


def _models_payload(n):
    return {
        "data": [
            {
                "id": "m",
                "batching": {"recommended_client_concurrency": n, "helps": True, "reason": "dense"},
            }
        ]
    }


def ok(payload, status=200):
    return httpx.MockTransport(lambda request: httpx.Response(status, json=payload))


def boom():
    def handler(request):
        raise httpx.ConnectError("refused")

    return httpx.MockTransport(handler)


def test_a_ceiling_at_data0_top_level_is_found():
    body = {
        "data": [
            {"id": "m", "max_seq_len": 32768, "batching": {"recommended_client_concurrency": 1}}
        ]
    }
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.max_seq_len == 32768
    assert hints.ceiling_source == "data.0.max_seq_len"


def test_a_ceiling_nested_under_batching_is_found():
    body = {"data": [{"batching": {"recommended_client_concurrency": 1, "max_seq_len": 32768}}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.max_seq_len == 32768
    assert hints.ceiling_source == "data.0.batching.max_seq_len"


def test_max_model_len_is_accepted_as_a_third_spelling():
    body = {"data": [{"max_model_len": 8192}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.max_seq_len == 8192
    assert hints.ceiling_source == "data.0.max_model_len"


def test_the_first_matching_path_wins():
    body = {"data": [{"max_seq_len": 32768, "max_model_len": 8192}]}
    assert read_endpoint_hints(URL, timeout=2, _transport=ok(body)).max_seq_len == 32768


def test_a_body_with_no_ceiling_anywhere_yields_none_and_no_source():
    body = {"data": [{"batching": {"recommended_client_concurrency": 3}}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.max_seq_len is None
    assert hints.ceiling_source is None
    assert hints.answered is True  # it replied; it just said nothing
    assert hints.concurrency == 3  # the sibling read still works


def test_a_nonsense_ceiling_is_ignored_not_propagated():
    for bad in ("lots", 0, -1, None, 1.5, True):
        body = {"data": [{"max_seq_len": bad}]}
        hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
        assert hints.max_seq_len is None, f"{bad!r} should not count as a ceiling"
        assert hints.ceiling_source is None


def test_a_dead_endpoint_still_yields_serial_and_no_ceiling():
    hints = read_endpoint_hints(URL, timeout=2, _transport=boom())
    assert hints == EndpointHints(
        concurrency=1, max_seq_len=None, ceiling_source=None, answered=False
    )
    assert hints.safe_window is None


# --- OPEN-193: the server's own advertised SAFE window (safe_prefix_chain) ---


def test_the_advertised_safe_window_is_read_from_safe_prefix_chain():
    body = {
        "data": [
            {
                "id": "m",
                "max_seq_len": 32768,
                "safe_prefix_chain": {"tokens": 28355, "binding_constraint": "prefix_pool"},
            }
        ]
    }
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.max_seq_len == 32768
    assert hints.safe_window == 28355
    assert hints.safe_window_source == "data.0.safe_prefix_chain.tokens"


def test_a_body_with_a_ceiling_but_no_safe_window_yields_none_safe_window():
    body = {"data": [{"max_seq_len": 32768}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.max_seq_len == 32768
    assert hints.safe_window is None
    assert hints.safe_window_source is None


def test_a_nonsense_safe_window_is_ignored_not_propagated():
    for bad in ("lots", 0, -1, None, 1.5, True):
        body = {"data": [{"max_seq_len": 32768, "safe_prefix_chain": {"tokens": bad}}]}
        hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
        assert hints.safe_window is None, f"{bad!r} should not count as a safe window"
        assert hints.safe_window_source is None


def test_safe_window_key_paths_are_the_documented_candidates():
    assert SAFE_WINDOW_KEY_PATHS == (
        ("data", 0, "safe_prefix_chain", "tokens"),
        ("safe_prefix_chain", "tokens"),
    )


def test_one_http_request_is_made_not_two():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"data": [{"max_seq_len": 32768}]})

    read_endpoint_hints(URL, timeout=2, _transport=httpx.MockTransport(handler))
    assert len(calls) == 1


def test_the_old_entry_points_still_answer_as_before():
    assert read_client_concurrency(URL, timeout=2, _transport=ok(_models_payload(3))) == 3


def test_ceiling_key_paths_are_the_documented_candidates():
    assert CEILING_KEY_PATHS == (
        ("data", 0, "max_seq_len"),
        ("data", 0, "batching", "max_seq_len"),
        ("data", 0, "max_model_len"),
        ("max_seq_len",),
    )


# --- Task 2: the ceiling reaches meta.json, and silence is audible ---


def test_meta_batching_block_carries_the_advertised_ceiling():
    hints = {
        URL: EndpointHints(
            concurrency=1,
            max_seq_len=32768,
            ceiling_source="data.0.max_seq_len",
            safe_window=28355,
            safe_window_source="data.0.safe_prefix_chain.tokens",
            answered=True,
        )
    }
    assert meta_batching_block(hints)[URL] == {
        "concurrency": 1,
        "max_seq_len": 32768,
        "ceiling_source": "data.0.max_seq_len",
        "safe_window": 28355,
        "safe_window_source": "data.0.safe_prefix_chain.tokens",
        "stream_recommended": None,
        "keepalive_s": None,
        "streaming_source": None,
    }


def test_meta_batching_block_records_an_absent_ceiling_as_null():
    hints = {
        URL: EndpointHints(concurrency=3, max_seq_len=None, ceiling_source=None, answered=True)
    }
    assert meta_batching_block(hints)[URL] == {
        "concurrency": 3,
        "max_seq_len": None,
        "ceiling_source": None,
        "safe_window": None,
        "safe_window_source": None,
        "stream_recommended": None,
        "keepalive_s": None,
        "streaming_source": None,
    }


def test_a_server_that_answered_without_a_ceiling_emits_a_notice():
    hints = {URL: EndpointHints(concurrency=1, ceiling_source=None, answered=True)}
    notices = ceiling_silence_notices(hints)
    assert any("advertised no context ceiling" in n for n in notices)
    assert any(URL in n for n in notices)


def test_a_dead_endpoint_emits_no_such_notice():
    # unreachable != answered-without-a-ceiling; do not cry wolf at a provider
    # that was never going to advertise one.
    hints = {URL: EndpointHints(answered=False)}
    assert not any("advertised no context ceiling" in n for n in ceiling_silence_notices(hints))


def test_an_answered_endpoint_with_a_ceiling_is_not_flagged():
    hints = {
        URL: EndpointHints(max_seq_len=32768, ceiling_source="data.0.max_seq_len", answered=True)
    }
    assert ceiling_silence_notices(hints) == []


# --- STREAM-ADVERT-T4: the engine's derived `streaming` advert block ---------
#
# Three keys, always, whatever the server's configuration: `recommended` (bool),
# `keepalive_s` (float; 0.0 means the keepalive is OFF) and `reason` (prose).
# An OLDER engine publishes no block at all, so an absent block must read as
# "advertised nothing" and change nothing.


def _streaming_block(recommended=True, keepalive=10.0):
    return {
        "recommended": recommended,
        "keepalive_s": keepalive,
        "reason": (
            "streamed: a heartbeat chunk every 10 s of silence, including through the "
            "queue and prefill windows. Non-streaming: the reply is one JSON body, "
            "which cannot carry a heartbeat, so the whole wall time is wire-silent."
        ),
    }


def test_the_streaming_advert_is_read_from_data0():
    body = {"data": [{"id": "m", "max_seq_len": 32768, "streaming": _streaming_block()}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.stream_recommended is True
    assert hints.keepalive_s == 10.0
    assert hints.streaming_source == "data.0.streaming"


def test_a_keepalive_of_zero_is_read_as_off_not_as_absent():
    # 0.0 is the server saying the keepalive is OFF -- a different claim from
    # "advertised no cadence", and the two must not collapse to one None.
    body = {"data": [{"streaming": _streaming_block(recommended=False, keepalive=0.0)}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.stream_recommended is False
    assert hints.keepalive_s == 0.0
    assert hints.streaming_source == "data.0.streaming"


def test_a_body_with_no_streaming_block_advertises_nothing():
    body = {"data": [{"max_seq_len": 32768}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.stream_recommended is None
    assert hints.keepalive_s is None
    assert hints.streaming_source is None
    assert hints.answered is True  # an older engine still answered


def test_a_nonsense_recommended_is_ignored_not_propagated():
    # The contract says bool. 1/0/"true" are a different server, not this one.
    for bad in (1, 0, "true", "yes", None, [], {}):
        body = {"data": [{"streaming": {"recommended": bad, "keepalive_s": 10.0}}]}
        hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
        assert hints.stream_recommended is None, f"{bad!r} should not count as a recommendation"
        assert hints.streaming_source is None


def test_a_nonsense_keepalive_does_not_sink_the_recommendation():
    # The two keys are read independently off the located block: an unreadable
    # cadence must not discard the bool that decides anything.
    for bad in ("ten", True, -1, None, [], {}):
        body = {"data": [{"streaming": {"recommended": True, "keepalive_s": bad}}]}
        hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
        assert hints.keepalive_s is None, f"{bad!r} should not count as a cadence"
        assert hints.stream_recommended is True
        assert hints.streaming_source == "data.0.streaming"


def test_an_int_cadence_is_accepted_as_a_float():
    body = {"data": [{"streaming": _streaming_block(keepalive=10)}]}
    hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
    assert hints.keepalive_s == 10.0
    assert isinstance(hints.keepalive_s, float)


def test_a_streaming_block_that_is_not_a_mapping_advertises_nothing():
    for bad in ("on", 1, True, [{"recommended": True}]):
        body = {"data": [{"streaming": bad}]}
        hints = read_endpoint_hints(URL, timeout=2, _transport=ok(body))
        assert hints.stream_recommended is None, f"{bad!r} should not count as a block"
        assert hints.keepalive_s is None
        assert hints.streaming_source is None


def test_a_dead_endpoint_advertises_no_streaming():
    hints = read_endpoint_hints(URL, timeout=2, _transport=boom())
    assert hints.stream_recommended is None
    assert hints.keepalive_s is None
    assert hints.streaming_source is None


def test_streaming_key_paths_are_the_documented_candidates():
    # The probe GETs /v1/models only, so `data.0.streaming` is the one it sees;
    # the top-level spelling is the /health shape, kept for the same reason
    # SAFE_WINDOW_KEY_PATHS keeps it -- a body from elsewhere still parses.
    assert STREAMING_KEY_PATHS == (
        ("data", 0, "streaming"),
        ("streaming",),
    )


def test_the_streaming_advert_reaches_meta_batching_block():
    hints = {
        URL: EndpointHints(
            concurrency=1,
            max_seq_len=32768,
            ceiling_source="data.0.max_seq_len",
            safe_window=28355,
            safe_window_source="data.0.safe_prefix_chain.tokens",
            stream_recommended=True,
            keepalive_s=10.0,
            streaming_source="data.0.streaming",
            answered=True,
        )
    }
    row = meta_batching_block(hints)[URL]
    assert row["stream_recommended"] is True
    assert row["keepalive_s"] == 10.0
    assert row["streaming_source"] == "data.0.streaming"


def test_meta_batching_block_carries_no_server_prose():
    # meta.json's rows are numbers and a source, never a key -- and never the
    # server's derived `reason` string either: nothing here consumes it.
    body = {"data": [{"streaming": _streaming_block()}]}
    hints = {URL: read_endpoint_hints(URL, timeout=2, _transport=ok(body))}
    assert "heartbeat" not in json.dumps(meta_batching_block(hints))
