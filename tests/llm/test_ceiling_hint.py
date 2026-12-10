"""The advertised context ceiling, read off the one `/v1/models` startup probe.

The sibling of `test_batching_hint.py`: the same single GET now also yields the
server's `max_seq_len`, through candidate key paths, while a startup probe still
never raises. `ok` / `_models_payload` are mirrored from that file; `boom` is the
dead-endpoint transport it does not define (it has `raising`, which this mirrors).
"""

from __future__ import annotations

import httpx

from rudra.llm.batching import (
    CEILING_KEY_PATHS,
    EndpointHints,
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
