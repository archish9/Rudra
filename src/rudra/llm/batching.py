"""The hints a Vaayu server advertises, read once at startup from `/v1/models`.

`GET /v1/models` carries two numbers Rudra reads off the one probe:

- `data[0].batching.recommended_client_concurrency` -- how many requests a client
  should keep in flight. An older or non-Vaayu endpoint says nothing, and the
  answer is then 1 -- serial, which is what Rudra did before the hint existed.
- the server's derived `streaming` advert (`data[0].streaming`) -- whether it
  recommends streaming and at what keepalive cadence. An endpoint that publishes
  no such block advertises nothing and nothing changes (STREAM-ADVERT-T4).
- the server's advertised context ceiling (`max_seq_len`), searched through the
  ordered `CEILING_KEY_PATHS` because the path differs by server: vLLM's is
  `data[0].max_model_len`, checked against its source (OPEN-268), and the others
  are unverified across endpoints. `ceiling_source` records which path
  answered, or is None when the body parsed and no path did -- so a wrong guess
  is falsifiable from the first real run's `meta.json` rather than hiding behind
  a green suite (OPEN-188).

A startup probe must never end a run, so every failure (transport, status,
shape, value) reads as a serial fallback with no ceiling and `answered = False`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from rudra.config.schema import BUILTIN_ROLES
from rudra.llm.providers import PROVIDERS, effective_base_url

SERIAL = 1
"""The fallback: one request at a time."""

MAX_HINT_TIMEOUT = 5.0
"""Startup must not hang on a dead endpoint, whatever the role's own timeout."""

# The candidate paths for the advertised ceiling, searched in this order,
# relative to the parsed JSON body. `data.0.max_model_len` is vLLM's: its
# GET /v1/models puts the window on every base-model card, base models first
# (OPEN-268, read at vLLM commit 94b3c59:
# vllm/entrypoints/openai/models/serving.py:66-79 and :153-169, ModelCard at
# vllm/entrypoints/serve/engine/protocol.py:105-113). §11.8: no other path was
# checked against a server's source, so a wrong guess must be visible
# (ceiling_source) rather than silent. An int element indexes a list; a str
# indexes a dict.
CEILING_KEY_PATHS: tuple[tuple[Any, ...], ...] = (
    ("data", 0, "max_seq_len"),
    ("data", 0, "batching", "max_seq_len"),
    ("data", 0, "max_model_len"),
    ("max_seq_len",),
)

# The server's OWN computed safe window (OPEN-193, §22). Vaayu publishes
# `safe_prefix_chain.tokens` on both /v1/models (under data[0]) and /health
# (top level) -- the number it considers safe to serve RIGHT NOW given live pool
# capacity, distinct from the hard `max_seq_len`. Preferred over a fraction of
# max_seq_len as the clamp target; absent on other servers, which fall back.
# Searched defensively for the same reason CEILING_KEY_PATHS is.
SAFE_WINDOW_KEY_PATHS: tuple[tuple[Any, ...], ...] = (
    ("data", 0, "safe_prefix_chain", "tokens"),
    ("safe_prefix_chain", "tokens"),
)

# The engine's derived `streaming` advert (STREAM-ADVERT-T4). Vaayu publishes it
# under the same key on both surfaces -- `data[0].streaming` on /v1/models and
# `streaming` on /health -- with exactly three keys, always: `recommended`
# (bool, true iff the server's SSE keepalive is on), `keepalive_s` (float; 0.0
# means the keepalive is OFF, and the server then says recommended: false) and a
# derived `reason` string. This probe GETs /v1/models only, so the first path is
# the one it ever sees; the /health spelling is kept for the same reason
# SAFE_WINDOW_KEY_PATHS keeps its own -- a body from elsewhere still parses.
# An OLDER engine publishes no block at all, which reads as "advertised
# nothing": every field stays None and nothing downstream changes.
STREAMING_KEY_PATHS: tuple[tuple[Any, ...], ...] = (
    ("data", 0, "streaming"),
    ("streaming",),
)


@dataclass(frozen=True)
class EndpointHints:
    """What one `/v1/models` probe told us about an endpoint.

    `answered` tells "replied without a ceiling" apart from "never replied":
    the first is a key-path suspect worth a NOTICE, the second is just an
    endpoint that was never going to advertise one.
    """

    concurrency: int = SERIAL
    max_seq_len: int | None = None
    ceiling_source: str | None = None
    # The server's own advertised SAFE window (OPEN-193), when it publishes one.
    # The preferred clamp target; None when the endpoint advertises only a max.
    safe_window: int | None = None
    safe_window_source: str | None = None
    # The server's derived streaming advert (STREAM-ADVERT-T4). None on every
    # field means the endpoint advertised no block -- an older Vaayu or any
    # other OpenAI-wire server -- which must read as today's behaviour.
    # `keepalive_s == 0.0` is the server saying its keepalive is OFF, a
    # different claim from None, so the two never collapse into one.
    stream_recommended: bool | None = None
    keepalive_s: float | None = None
    streaming_source: str | None = None
    answered: bool = False


def meta_batching_block(hints: dict[str, EndpointHints]) -> dict[str, dict[str, Any]]:
    """The `batching` block meta.json records: numbers and a source, never a key.

    One row per endpoint carrying the concurrency hint, the advertised ceiling
    (or null), and which candidate path answered (or null). A null `ceiling_source`
    on an endpoint that answered is the signal a reader looked and found nothing --
    `Documentation/06-troubleshooting.md` says to suspect the key path first.
    """
    return {
        base: {
            "concurrency": hint.concurrency,
            "max_seq_len": hint.max_seq_len,
            "ceiling_source": hint.ceiling_source,
            "safe_window": hint.safe_window,
            "safe_window_source": hint.safe_window_source,
            "stream_recommended": hint.stream_recommended,
            "keepalive_s": hint.keepalive_s,
            "streaming_source": hint.streaming_source,
        }
        for base, hint in hints.items()
    }


def ceiling_silence_notices(hints: dict[str, EndpointHints]) -> list[str]:
    """One message per endpoint that ANSWERED but advertised no ceiling.

    Review Focus item 3: a reader that always finds nothing must not be silent.
    `answered and ceiling_source is None` is the signal; `not answered` is just an
    endpoint that was never going to advertise one, so it is never flagged.
    """
    return [
        f"{base} answered but advertised no context ceiling (suspect the key path)"
        for base, hint in hints.items()
        if hint.answered and hint.ceiling_source is None
    ]


def _models_url(base_url: str) -> str:
    """`/models` under a base that already ends `/v1`, else `/v1/models`."""
    base = base_url.rstrip("/")
    return f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"


def _read_concurrency(body: Any) -> int:
    """The recommended client concurrency from a parsed body, or SERIAL."""
    try:
        value = int(body["data"][0]["batching"]["recommended_client_concurrency"])
    except Exception:  # noqa: BLE001 -- a startup probe never ends a run
        return SERIAL
    return value if value >= SERIAL else SERIAL


def _walk(body: Any, path: tuple[Any, ...]) -> Any:
    """Follow `path` into `body` (int indexes a list, str a dict), or None."""
    current = body
    for element in path:
        try:
            current = current[element]
        except (KeyError, IndexError, TypeError):
            return None
    return current


def _is_ceiling(value: Any) -> bool:
    """A usable ceiling is a positive int -- not a bool, float, or string."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _read_by_paths(body: Any, paths: tuple[tuple[Any, ...], ...]) -> tuple[int | None, str | None]:
    """The first positive-int value reachable by `paths`, and the path that answered."""
    for path in paths:
        value = _walk(body, path)
        if _is_ceiling(value):
            return int(value), ".".join(str(element) for element in path)
    return None, None


def _read_streaming(body: Any) -> tuple[bool | None, float | None, str | None]:
    """The streaming advert: `(recommended, keepalive_s, the path that answered)`.

    Built on `_walk` rather than `_read_by_paths`, because that helper returns
    only values passing `_is_ceiling` -- a positive int -- and these two are a
    bool and a float. `_is_ceiling` is not widened: its other callers depend on
    it rejecting non-ints.

    `recommended` is the load-bearing field and decides the source: a block
    whose `recommended` is not a real `bool` advertised nothing, whatever else
    it held. The cadence is read independently off that same block, so an
    unreadable `keepalive_s` costs the cadence and not the recommendation. The
    server's `reason` prose is deliberately not read: nothing consumes it, and
    meta.json's rows are numbers and a source.
    """
    for path in STREAMING_KEY_PATHS:
        block = _walk(body, path)
        if not isinstance(block, dict):
            continue
        recommended = block.get("recommended")
        if not isinstance(recommended, bool):
            continue
        return (
            recommended,
            _read_keepalive(block.get("keepalive_s")),
            ".".join(str(element) for element in path),
        )
    return None, None, None


def _read_keepalive(value: Any) -> float | None:
    """The advertised keepalive cadence in seconds, or None. `0.0` means OFF."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value >= 0 else None


def stream_advert(hint: Any) -> bool | None:
    """What one endpoint RECOMMENDS about streaming, or None if nothing usable.

    The reduction of T4's three read fields to the one bit a caller acts on
    (STREAM-ADVERT-T5). `None` is "advertised nothing", which must read as
    today's behaviour: an older engine, or any other OpenAI-wire server.

    **`recommended: true` with a dead cadence is DISCARDED, not honoured.** A
    correct engine never publishes that pair -- it does not advertise a
    heartbeat it cannot send, and answers `recommended: false` when its
    keepalive is off -- so the pair is incoherent, and the one safe reading of
    an incoherent advert is to ignore the advert. `recommended: false` with
    `keepalive_s: 0.0` is the coherent spelling of the same server and IS
    honoured: it is the engine saying a non-streamed reply is wire-silent and
    it has no heartbeat to offer either way.

    Read defensively (`getattr`) for the reason `_wants_token_stream` is: a
    stand-in hint built by hand must not be the thing that raises.
    """
    recommended = getattr(hint, "stream_recommended", None)
    if not isinstance(recommended, bool):
        return None
    if recommended:
        keepalive = getattr(hint, "keepalive_s", None)
        usable = (
            isinstance(keepalive, int | float) and not isinstance(keepalive, bool) and keepalive > 0
        )
        if not usable:
            return None
    return recommended


def resolve_stream_tokens(
    cfg: Any,
    role: str,
    stream_adverts: Mapping[str, bool | None] | None,
    *,
    base_for: Callable[[Any], str | None] | None = None,
) -> bool:
    """One role's effective `stream_tokens`: the configured value, or the advert.

    The one place `[agent] stream_tokens` and the server's `recommended` bit
    collapse into the single boolean handed to `run_with_approvals`
    (STREAM-ADVERT-T5). Values in `stream_adverts` are already `stream_advert`
    reductions, so this is a lookup and not a second interpretation.

    **The user wins; the advert decides the silent case.** The branch is on
    PROVENANCE, not on the value: a `stream_tokens` set in the user or project
    config, in the environment, or by `--stream` / `--no-stream` is honoured as
    written, because a flag the user typed is an instruction and not a
    preference to be overridden by a server. Only the builtin layer -- nobody
    said anything -- lets the advert decide. This is the one place the two
    differ from `window_from_server`, whose server number clamps a user value
    down: a window is a capacity claim the server alone knows, while whether to
    stream is a client's choice the server can only recommend.

    Returns the configured value -- today's behaviour everywhere -- when the
    user set the key, when no advert map was threaded in (a stand-in context, or
    a run before the advert existed), when this role's endpoint is unknown, and
    when that endpoint advertised nothing. Never raises, for the reason a
    startup probe never ends a run.
    """
    configured = bool(getattr(getattr(cfg, "agent", None), "stream_tokens", False))
    layer = (getattr(cfg, "provenance", None) or {}).get("agent.stream_tokens")
    if layer and layer != "builtin":
        return configured
    if not stream_adverts:
        return configured
    resolve = base_for or effective_base_url
    try:
        base = resolve(cfg.model_for(role))
    except Exception:  # noqa: BLE001 -- a hint read never ends a run
        return configured
    if base is None:
        return configured
    advert = stream_adverts.get(base)
    return configured if advert is None else advert


def _read_ceiling(body: Any) -> tuple[int | None, str | None]:
    """The first advertised ceiling and the path that answered, or (None, None)."""
    return _read_by_paths(body, CEILING_KEY_PATHS)


def read_endpoint_hints(
    base_url: str,
    *,
    timeout: float,
    api_key: str | None = None,
    _transport: httpx.BaseTransport | None = None,
) -> EndpointHints:
    """Read an endpoint's startup hints in one GET. Never raises.

    The default `EndpointHints()` (serial, no ceiling, `answered=False`) is the
    answer whenever the endpoint is unreachable, answers non-200, or hands back a
    body that will not parse. `_transport` is a test seam (an `httpx.MockTransport`);
    None means a real one.
    """
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(transport=_transport, timeout=timeout) as client:
            response = client.get(_models_url(base_url), headers=headers)
            response.raise_for_status()
            body = response.json()
    except Exception:  # noqa: BLE001 -- a startup probe never ends a run
        return EndpointHints()
    max_seq_len, ceiling_source = _read_ceiling(body)
    safe_window, safe_window_source = _read_by_paths(body, SAFE_WINDOW_KEY_PATHS)
    stream_recommended, keepalive_s, streaming_source = _read_streaming(body)
    return EndpointHints(
        concurrency=_read_concurrency(body),
        max_seq_len=max_seq_len,
        ceiling_source=ceiling_source,
        safe_window=safe_window,
        safe_window_source=safe_window_source,
        stream_recommended=stream_recommended,
        keepalive_s=keepalive_s,
        streaming_source=streaming_source,
        answered=True,
    )


def read_client_concurrency(
    base_url: str,
    *,
    timeout: float,
    api_key: str | None = None,
    _transport: httpx.BaseTransport | None = None,
) -> int:
    """Return the server's recommended client concurrency, or 1. Never raises.

    A thin wrapper over `read_endpoint_hints` so the one GET serves both reads.
    """
    return read_endpoint_hints(
        base_url, timeout=timeout, api_key=api_key, _transport=_transport
    ).concurrency


def resolve_endpoint_hints(
    cfg: Any,
    *,
    fetch: Callable[..., EndpointHints] = read_endpoint_hints,
) -> dict[str, EndpointHints]:
    """`{resolved base_url: EndpointHints}` over the endpoints the roles use.

    The hint is read once per distinct resolved base_url (first role in
    BUILTIN_ROLES order wins its timeout and key). A provider that does not
    advertise the hint contributes a serial, unanswered `EndpointHints` without a
    call. A role with no resolvable endpoint is skipped. Never raises: an
    unresolvable key is sent as None and `fetch` itself reads failure as serial.
    """
    from rudra.llm.factory import _resolve_api_key

    hints: dict[str, EndpointHints] = {}
    for role in BUILTIN_ROLES:
        settings = cfg.model_for(role)
        base_url = effective_base_url(settings)
        if not base_url or base_url in hints:
            continue
        entry = PROVIDERS.get(settings.provider)
        if entry is None or not entry.reads_batching_hint:
            hints[base_url] = EndpointHints()
            continue
        try:
            api_key: str | None = _resolve_api_key(role, settings)
        except Exception:  # noqa: BLE001 -- a hint read never ends a run
            api_key = None
        timeout = min(settings.timeout or MAX_HINT_TIMEOUT, MAX_HINT_TIMEOUT)
        hints[base_url] = fetch(base_url, timeout=timeout, api_key=api_key)
    return hints


def resolve_endpoint_concurrency(
    cfg: Any,
    *,
    fetch: Callable[..., int] = read_client_concurrency,
) -> dict[str, int]:
    """`{resolved base_url: concurrency}` -- a thin wrapper over the hints.

    Kept so callers and tests that only want the concurrency keep their
    int-returning `fetch` contract while the real work lives in
    `resolve_endpoint_hints`.
    """

    def hints_fetch(base_url: str, *, timeout: float, api_key: str | None = None) -> EndpointHints:
        return EndpointHints(concurrency=fetch(base_url, timeout=timeout, api_key=api_key))

    return {
        base: h.concurrency for base, h in resolve_endpoint_hints(cfg, fetch=hints_fetch).items()
    }
