"""Per-role output caps on the self-hosted entries (OPEN-190).

Rudra sends `max_tokens` on every Vaayu / openai_compatible request so the
server can size its admission reservation and no reply can decode for hours.
The caps ride on the two self-hosted ProviderEntries, NOT in DEFAULTS: a
DEFAULTS value cannot be cleared by a project TOML (TOML has no null), so a
Vaayu-tuned ceiling would stick on a hosted-provider user permanently
(§11.4, CR-D1/CR-D2). These tests assert the caps reach only the two
measured providers, that the user's own value overrides them, and that no
other provider inherits anything.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage, HumanMessage

from rudra.config import AgentConfig
from rudra.config.loader import build_config
from rudra.context.middleware import MODEL_CALL_KIND, UsageMiddleware
from rudra.context.usage import RunUsage
from rudra.llm import build_model, output_cap_for
from rudra.llm.providers import PROVIDERS
from tests.test_llm_factory import make_config


@dataclass(frozen=True)
class _Settings:
    """Stand-in for ModelConfig — build_kwargs only reads attributes.

    `max_output_tokens` defaults to None (unlike the suite's other
    FakeSettings) so the entry's role cap / provider default is what the
    tests exercise; a non-None value here is the user's own override.
    """

    base_url: str | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    context_tokens: int | None = None
    timeout: int | None = None


def _settings(**overrides: Any) -> _Settings:
    return _Settings(**overrides)


def _emitted(kwargs: dict[str, Any], key: str = "max_tokens") -> Any:
    """The cap as `build_kwargs` emits it, wherever it put it.

    The self-hosted entries route it through `extra_body` so it reaches the
    wire as raw body `max_tokens` (OPEN-200); the others keep it a top-level
    client kwarg. Reading both keeps these tests about WHICH cap resolves for a
    role, not about the routing (which the OPEN-200 tests pin directly)."""
    extra_body = kwargs.get("extra_body") or {}
    if key in extra_body:
        return extra_body[key]
    return kwargs.get(key)


def test_vaayu_caps_the_coder_at_16384() -> None:
    """OPEN-258: a 5,174-token coder reply (reasoning, then the one edit that
    fixed the task) ran under 16,384 and would have been cut at the old 2,000.
    The cap is also the coder's input reserve, so the pre-send ceiling on a
    32,768 window is 16,384 (test_prompt_ceiling.py)."""
    kwargs = PROVIDERS["vaayu"].build_kwargs(_settings(), role="coder")
    assert _emitted(kwargs) == 16384


def test_vaayu_caps_the_planner_at_its_whole_window() -> None:
    """OPEN-223: the architect's reply was cut at the old 1,500 in 7 of 8 runs.
    Under 32,768 it wrote 2,409 tokens and its record_fact calls ran. Vaayu
    serves prompt + max_tokens over its window (every planner call in that run
    sent 32,768 and came back ok), and the planner moves no Rudra ceiling."""
    kwargs = PROVIDERS["vaayu"].build_kwargs(_settings(), role="planner")
    assert _emitted(kwargs) == 32768


@pytest.mark.parametrize("provider", ["vaayu", "openai_compatible"])
def test_the_reviewer_cap_fits_twenty_findings_on_both_self_hosted_providers(provider) -> None:
    """OPEN-216 reverses the old reviewer < coder pin on purpose (design §5.4).

    The audit-style review's four-part findings run ~80-110 words each, so the
    800 it had ended after three or four. Replies under the old prompt were 35-90
    output tokens, so 4000 does not bind at `ponytail = "off"`.
    """
    assert _emitted(PROVIDERS[provider].build_kwargs(_settings(), role="reviewer")) == 4000


def test_the_default_role_cap_is_generous_because_agents_md_outlives_the_run() -> None:
    assert _emitted(PROVIDERS["vaayu"].build_kwargs(_settings(), role="default")) >= 4000


@pytest.mark.parametrize(("role", "cap"), [("planner", 1500), ("coder", 2000)])
def test_openai_compatible_keeps_the_old_planner_and_coder_caps(role: str, cap: int) -> None:
    """OPEN-258 raised these on vaayu only, and the owner kept these on
    2026-12-30 after OPEN-268 read vLLM at commit 94b3c59. vLLM up to 0.31.x
    refuses prompt + max_tokens over its window with HTTP 400 (tag v0.31.0,
    vllm/renderers/params.py:496-508); since v0.32.0 it lowers max_tokens to
    fit. On every version it refuses a max_tokens larger than its whole window
    (vllm/renderers/params.py:347-359), so a whole-window planner cap would fail
    every call to a vLLM serving a smaller one."""
    assert _emitted(PROVIDERS["openai_compatible"].build_kwargs(_settings(), role=role)) == cap


@pytest.mark.parametrize("role", ["tester", "reviewer", "default"])
def test_the_two_self_hosted_entries_share_every_other_role_cap(role: str) -> None:
    assert _emitted(PROVIDERS["openai_compatible"].build_kwargs(_settings(), role=role)) == (
        _emitted(PROVIDERS["vaayu"].build_kwargs(_settings(), role=role))
    )


@pytest.mark.parametrize("name", ["ollama", "anthropic", "openai", "google"])
def test_no_other_provider_gains_a_role_cap(name: str) -> None:
    assert PROVIDERS[name].role_max_output_tokens is None


def test_ollama_still_emits_its_own_provider_default() -> None:
    assert PROVIDERS["ollama"].build_kwargs(_settings(), role="coder")["num_predict"] == 131072


def test_an_explicit_user_value_beats_the_role_cap() -> None:
    s = _settings(max_output_tokens=9999)
    assert _emitted(PROVIDERS["vaayu"].build_kwargs(s, role="coder")) == 9999


def test_an_unknown_role_falls_back_and_emits_nothing_for_vaayu() -> None:
    assert _emitted(PROVIDERS["vaayu"].build_kwargs(_settings(), role="weird")) is None


def test_the_old_positional_call_still_works() -> None:
    PROVIDERS["vaayu"].build_kwargs(_settings())  # must not raise


def test_no_cap_reaches_the_wire_as_an_explicit_none() -> None:
    kwargs = PROVIDERS["anthropic"].build_kwargs(_settings(), role="coder")
    assert "max_tokens" not in kwargs or kwargs["max_tokens"] is not None


# --- Task 2: the [agent] output_caps switch -------------------------------


def _vaayu_cfg(*, output_caps: bool, max_output_tokens: int | None = None) -> Any:
    """A Config whose coder role points at vaayu (no key needed), with the
    switch set. `max_output_tokens=None` lets Rudra's role cap apply; a value
    here is the user's own override."""
    cfg = make_config(
        provider="vaayu",
        model="vaayu",
        base_url="http://localhost:8000/v1",
        api_key_env=None,
        max_output_tokens=max_output_tokens,
    )
    return replace(cfg, agent=AgentConfig(verbose=False, output_caps=output_caps))


def test_output_caps_defaults_to_true(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg = build_config(proj)
    assert cfg.agent.output_caps is True


def test_output_caps_false_in_toml_is_honoured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    proj = tmp_path / "proj"
    (proj / ".rudra").mkdir(parents=True)
    (proj / ".rudra" / "config.toml").write_text("[agent]\noutput_caps = false\n")
    cfg = build_config(proj)
    assert cfg.agent.output_caps is False


def test_output_caps_true_emits_the_role_cap() -> None:
    model = build_model("coder", _vaayu_cfg(output_caps=True))
    assert _wire_max_tokens(model) == 16384


def test_output_caps_false_emits_no_role_cap() -> None:
    model = build_model("coder", _vaayu_cfg(output_caps=False))
    assert _wire_max_tokens(model) is None


def test_output_caps_false_still_honours_an_explicit_user_value() -> None:
    # The switch turns off RUDRA's defaults, not the user's own setting.
    model = build_model("coder", _vaayu_cfg(output_caps=False, max_output_tokens=9999))
    assert _wire_max_tokens(model) == 9999


# --- OPEN-200: the cap must reach the WIRE as body-level max_tokens -------


def _wire_max_tokens(model: Any) -> int | None:
    """The body-level `max_tokens` the openai client will send.

    `langchain_openai` serialises a constructor `max_tokens` as the wire's
    `max_completion_tokens` (openai deprecated `max_tokens` for o1+), and this
    Vaayu build HONOURS `max_tokens` but IGNORES `max_completion_tokens`. So the
    self-hosted entries route the cap through `extra_body`, which the openai SDK
    merges verbatim into the request body — it leaves as raw body `max_tokens`.
    Asserting the client attribute (`model.max_tokens`) is exactly what let the
    gap through; these tests assert the wire.
    """
    payload = model._get_request_payload([HumanMessage("hi")], stop=None)
    extra_body = payload.get("extra_body") or {}
    return extra_body.get("max_tokens", payload.get("max_tokens"))


def test_the_vaayu_cap_reaches_the_wire_as_max_tokens_not_max_completion_tokens() -> None:
    model = build_model("coder", _vaayu_cfg(output_caps=True))
    payload = model._get_request_payload([HumanMessage("hi")], stop=None)
    body_max_tokens = (payload.get("extra_body") or {}).get("max_tokens", payload.get("max_tokens"))
    assert body_max_tokens == 16384
    # The field this Vaayu build ignores must NOT be the sole carrier.
    assert payload.get("max_completion_tokens") is None


def test_the_openai_compatible_cap_rides_extra_body_not_a_translated_kwarg() -> None:
    # Same routing as vaayu, checked at the kwargs level (openai_compatible has
    # no placeholder key to construct a client with). The cap must be in
    # extra_body, NOT the top-level max_tokens langchain would translate.
    kwargs = PROVIDERS["openai_compatible"].build_kwargs(_settings(), role="coder")
    assert (kwargs.get("extra_body") or {}).get("max_tokens") == 2000
    assert "max_tokens" not in kwargs


def test_a_real_openai_provider_still_uses_the_client_field_not_extra_body() -> None:
    # OPEN-200 is self-hosted-only: anthropic/openai/google keep the cap on the
    # client field their own SDK serialises correctly, never in extra_body.
    kwargs = PROVIDERS["anthropic"].build_kwargs(_settings(max_output_tokens=777), role="coder")
    assert kwargs["max_tokens"] == 777
    assert "extra_body" not in kwargs


# --- OPEN-258: the cap a run records is the cap it sent ---------------------


@pytest.mark.parametrize(
    ("output_caps", "user_value", "sent"),
    [
        (True, None, 16384),  # Rudra's own coder cap on vaayu
        (False, None, None),  # caps off: nothing on the wire
        (True, 9999, 9999),  # the user's own value wins over the role cap
        (False, 9999, 9999),  # ...and survives the caps-off switch
    ],
)
def test_output_cap_for_names_the_cap_build_model_sends(
    output_caps: bool, user_value: int | None, sent: int | None
) -> None:
    """meta.json records `output_cap_for`, so it must agree with the wire.

    Before OPEN-258 no run recorded its caps, and an archive showed which cap
    was in force only when a reply hit it. A record that reads the role cap
    while `--no-output-caps` sends nothing would be a false claim, so each case
    checks the wire and the record against the same literal."""
    cfg = _vaayu_cfg(output_caps=output_caps, max_output_tokens=user_value)
    assert _wire_max_tokens(build_model("coder", cfg)) == sent
    assert output_cap_for("coder", cfg) == sent


def test_output_cap_for_reads_a_provider_default_on_its_own_field() -> None:
    """Ollama has no role caps; it sends its own `num_predict` default."""
    cfg = make_config(max_output_tokens=None)  # the suite's ollama role
    assert build_model("coder", cfg).num_predict == 131072
    assert output_cap_for("coder", cfg) == 131072


# --- Task 3: a truncation must be visible, not silent ---------------------


class _Trace:
    """Collects the NOTICEs the middleware emits, mirroring TraceSink.notice."""

    def __init__(self) -> None:
        self.notices: list[tuple[str, str]] = []

    def notice(self, payload: str, *, role: str = "", name: str = "", **kwargs: Any) -> None:
        self.notices.append((name, payload))


class _CaptureHandler(logging.Handler):
    """Collects the promoted `event` dict off each log record."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def emit(self, record: logging.LogRecord) -> None:
        event = getattr(record, "event", None)
        if event is not None:
            self.events.append(event)


def _run_call(
    usage: RunUsage, trace: _Trace | None, *, finish_reason: str | None, output_tokens: int = 180
) -> dict[str, Any]:
    """Drive one coder model call through UsageMiddleware and return its
    model_call debug record (empty dict if none was written)."""
    middleware = UsageMiddleware("coder", usage, trace=trace)
    meta = {
        "input_tokens": 100,
        "output_tokens": output_tokens,
        "total_tokens": 100 + output_tokens,
    }
    response_metadata = {"finish_reason": finish_reason} if finish_reason is not None else {}
    response = ModelResponse(
        result=[AIMessage(content="x", usage_metadata=meta, response_metadata=response_metadata)]
    )
    logger = logging.getLogger("rudra.context.usage")
    handler = _CaptureHandler()
    logger.addHandler(handler)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        middleware.wrap_model_call(object(), lambda request: response)
    finally:
        logger.setLevel(old_level)
        logger.removeHandler(handler)
    calls = [e for e in handler.events if e.get("kind") == MODEL_CALL_KIND]
    return calls[0] if calls else {}


def test_a_length_finish_is_counted_and_logged() -> None:
    usage = RunUsage()
    trace = _Trace()
    record = _run_call(usage, trace, finish_reason="length")
    assert usage.per_role["coder"].truncations == 1
    assert record["truncated"] is True
    assert any("output was truncated" in payload for _name, payload in trace.notices)


def test_the_truncation_notice_names_the_role_and_is_named_truncated() -> None:
    usage = RunUsage()
    trace = _Trace()
    _run_call(usage, trace, finish_reason="length")
    assert [name for name, _ in trace.notices] == ["truncated"]
    assert "coder" in trace.notices[0][1]


def test_max_tokens_is_accepted_as_the_same_signal() -> None:
    # Some providers spell it max_tokens rather than length.
    usage = RunUsage()
    _run_call(usage, _Trace(), finish_reason="max_tokens")
    assert usage.per_role["coder"].truncations == 1


def test_a_normal_stop_counts_nothing() -> None:
    usage = RunUsage()
    trace = _Trace()
    record = _run_call(usage, trace, finish_reason="stop")
    assert usage.per_role["coder"].truncations == 0
    assert record.get("truncated") in (False, None)
    assert trace.notices == []


def test_a_missing_response_metadata_does_not_raise() -> None:
    usage = RunUsage()
    _run_call(usage, _Trace(), finish_reason=None)
    assert usage.per_role["coder"].truncations == 0


def test_truncations_is_emitted_in_the_usage_dict() -> None:
    usage = RunUsage()
    _run_call(usage, _Trace(), finish_reason="length")
    assert usage.as_dict()["coder"]["truncations"] == 1
