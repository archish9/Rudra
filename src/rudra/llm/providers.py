"""Per-provider construction policy.

Why a policy table and not kwarg passthrough (A1.36): ChatOllama has no
`timeout` field and no alias, so `ChatOllama(model='q', timeout=42)`
constructs without error and drops the value — `getattr(m, 'timeout',
'ABSENT')` returns `ABSENT`. The other three providers accept `base_url`,
`api_key`, and `timeout` through pydantic aliases despite differing field
names (`anthropic_api_url`, `default_request_timeout`, `google_api_key`,
`openai_api_base`, `request_timeout`). Blanket passthrough would therefore
work on three providers and silently lose a setting on the fourth.

Adding a provider is one row in PROVIDERS, not a new code path.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rudra.config import ModelConfig


@dataclass(frozen=True)
class ProviderEntry:
    """How to turn a role's settings into constructor kwargs.

    This module deliberately avoids naming LangChain's model-construction
    entry point even in prose: tests/test_no_direct_provider_imports.py
    asserts that exactly one file in the package mentions it.
    """

    name: str
    lc_prefix: str
    """LangChain provider name used as the `provider:model` spec prefix."""

    max_output_kwarg: str | None
    """Provider's name for the output-token cap, or None if it has none."""

    needs_api_key: bool
    supports_timeout: bool
    """False only for ollama, which silently discards `timeout` (A1.36)."""

    context_kwarg: str | None = None
    """Server-side context-window kwarg. Ollama only: `num_ctx` tells the
    server how much context to allocate (it defaults to 4096 and truncates
    silently above that), which is a separate concern from
    profile["max_input_tokens"] telling deepagents when to summarize."""

    extra_kwargs: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    """Always-on kwargs for this provider."""

    default_base_url: str | None = None
    """Endpoint to use when the role declares none. Provider-specific, so it
    lives here and NOT in DEFAULTS: a value in DEFAULTS survives per-leaf
    merging that a user table cannot clear (TOML has no null), so an Ollama
    URL there reached every hosted provider and the documented Anthropic
    config talked to localhost:11434 (CR-D1)."""

    default_max_output_tokens: int | None = None
    """Output cap to use when the role declares none. Here for CR-D1's
    reason: 131072 is an Ollama `num_predict` value, and forwarding it as
    `max_tokens` exceeds every current Anthropic and OpenAI model's cap
    (CR-D2)."""

    role_max_output_tokens: Mapping[str, int] | None = None
    """Per-role output cap, consulted when the role declares none and before
    `default_max_output_tokens` (OPEN-190). Here and NOT in DEFAULTS for the
    same CR-D1/CR-D2 reason as `default_max_output_tokens`: these values were
    measured in Vaayu's cost law, and a DEFAULTS value cannot be cleared by a
    project TOML, so a Vaayu-tuned ceiling would stick on a hosted-provider
    user permanently (§11.4). On the entry it reaches only the providers it was
    measured against, and the user's own `max_output_tokens` still overrides
    it. Set only for `vaayu` and `openai_compatible`; None everywhere else."""

    no_client_retries: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    """Kwargs that switch the provider client's OWN retries off (OPEN-115).

    `ModelRetryMiddleware` is the retry layer: it logs, counts, and knows
    whether the endpoint has served this run. The client SDK retried inside
    each of its attempts, invisibly -- 12 requests per logical call, 24 on
    google, of which `usage.json` saw 4. `llm/retry.py::is_transient` and
    `retry_wait` carry what that layer did and the middleware did not: every
    5xx, `x-should-retry`, and `Retry-After`.

    A mapping rather than a number because the same word means different
    things: openai's and anthropic's `max_retries` counts RETRIES, so none
    is 0; google's builds `HttpRetryOptions(attempts=)`, so none is 1, and
    langchain_google_genai warns that 0 reads as Google's default. Empty for
    ollama, whose client has no retry layer."""

    chunk_timeout_kwarg: str | None = None
    """Provider's name for its bound on a STREAMED call's silence, or None if
    its client has none (OPEN-139).

    langchain_openai ends an async streamed call after `stream_chunk_timeout`
    seconds without a parsed chunk -- 120 by default, the wait for the FIRST
    chunk included -- and that is not httpx's read timeout, which `timeout`
    sets and which an SSE keepalive resets. So under `--stream` a call's real
    bound was 120 s, set by nothing here: run 654a00c7f546 hit it where the
    role said 300, and a local model whose prefill passes 120 s would fail
    every attempt. It is set to the role's `timeout`, so one number means
    "seconds a call may go without producing anything" with or without
    `--stream`. Never 0: on a server that sends keepalives it is the only
    bound a stalled stream has."""

    reads_batching_hint: bool = False
    """Whether to ask this endpoint's `/v1/models` how many concurrent requests
    it recommends (`llm/batching.py`). Only the OpenAI-wire providers can
    answer; an endpoint that does not simply reads as serial."""

    accepts_session_id: bool = False
    """Whether this provider accepts an `extra_body={"session_id": ...}` on the
    request (OpenAI-wire providers do; ollama/anthropic/google do not). Vaayu
    keys its prefix cache on it."""

    max_output_via_extra_body: bool = False
    """Whether to carry the output cap in `extra_body` under `max_output_kwarg`,
    instead of as a top-level client kwarg (OPEN-200).

    `langchain_openai` renames a payload `max_tokens` to the wire's
    `max_completion_tokens` (openai deprecated `max_tokens` for o1+;
    langchain_openai 1.4.2 `chat_models/base.py:3504-3507`). Vaayu HONOURS body
    `max_tokens` and IGNORES `max_completion_tokens`, so a cap set the ordinary
    way is sent under a field Vaayu never reads -- the wire carried
    `max_completion_tokens` on all of OPEN-190's first live run and bounded
    nothing. vLLM reads both and prefers `max_completion_tokens`, and has since
    v0.6.4 (OPEN-268, read at vLLM commit 94b3c59:
    `vllm/entrypoints/openai/chat_completion/serving.py:306-310`,
    `protocol.py:704-709`), so on vLLM either route bounds the reply, and this
    one is the route Vaayu needs. The openai SDK merges `extra_body` verbatim into the
    request body, so routing the cap there sends it as raw body `max_tokens`.
    True only for the self-hosted OpenAI-wire entries (vaayu,
    openai_compatible); anthropic/openai/google keep the cap on the client field
    their own SDK serialises correctly."""

    def build_kwargs(self, settings: ModelConfig, *, role: str = "default") -> dict[str, Any]:
        """Emit exactly the kwargs this provider accepts.

        A `None` setting emits no kwarg at all, so the provider's own default
        applies rather than an explicit `None` being sent over the wire.

        `role` is keyword-only with a default so every existing caller keeps
        working. It selects the output cap when the role declares none, in the
        precedence (highest first, §11.5): the user's own
        `settings.max_output_tokens` -> this entry's
        `role_max_output_tokens[role]` -> `default_max_output_tokens` -> emit
        nothing.
        """
        kwargs: dict[str, Any] = {}
        base_url = settings.base_url if settings.base_url is not None else self.default_base_url
        if base_url is not None:
            kwargs["base_url"] = base_url
        if settings.temperature is not None:
            kwargs["temperature"] = settings.temperature
        max_output = self._resolve_max_output(settings, role)
        if self.max_output_kwarg is not None and max_output is not None:
            if self.max_output_via_extra_body:
                # OPEN-200: into the raw request body, so it leaves as
                # `max_tokens`, not langchain's translated `max_completion_tokens`
                # that Vaayu ignores (vLLM reads both; see
                # `max_output_via_extra_body`). `session_id` is merged in later
                # (factory), after construction.
                extra_body = dict(kwargs.get("extra_body") or {})
                extra_body[self.max_output_kwarg] = max_output
                kwargs["extra_body"] = extra_body
            else:
                kwargs[self.max_output_kwarg] = max_output
        if self.context_kwarg is not None and settings.context_tokens is not None:
            kwargs[self.context_kwarg] = settings.context_tokens
        if self.supports_timeout and settings.timeout is not None:
            kwargs["timeout"] = settings.timeout
            if self.chunk_timeout_kwarg is not None:
                kwargs[self.chunk_timeout_kwarg] = settings.timeout
        kwargs.update(self.no_client_retries)
        kwargs.update(self.extra_kwargs)
        return kwargs

    def bind_output_cap(self, model: Any, max_tokens: int) -> Any:
        """Return a copy of `model` whose output cap is overridden to
        `max_tokens`, on the SAME wire field `build_kwargs` uses for this
        provider (OPEN-191).

        `extra_body[max_output_kwarg]` when `max_output_via_extra_body`
        (OPEN-200: Vaayu honours body `max_tokens` and ignores the
        `max_completion_tokens` langchain would translate a top-level one into;
        vLLM reads both, see `max_output_via_extra_body`), else the top-level
        `max_output_kwarg`.

        `model_copy`, never `.bind()`: a bound Runnable is not a
        `BaseChatModel`, and `create_summarization_middleware` type-checks for
        one (`deepagents/middleware/summarization.py:1663`); `model_copy` is
        also how `factory.py` already layers `session_id` and the role cap onto
        a model, so the existing extra_body (session_id, the role cap this call
        overrides) is merged, not clobbered. A provider with no output-cap wire
        name (`max_output_kwarg is None`) is returned unchanged.
        """
        if self.max_output_kwarg is None:
            return model
        if self.max_output_via_extra_body:
            extra_body = dict(getattr(model, "extra_body", None) or {})
            extra_body[self.max_output_kwarg] = max_tokens
            return model.model_copy(update={"extra_body": extra_body})
        return model.model_copy(update={self.max_output_kwarg: max_tokens})

    def _resolve_max_output(self, settings: ModelConfig, role: str) -> int | None:
        """The output cap for this role, highest-precedence first (§11.5).

        A `None` at every level means emit nothing, so the provider's own
        default applies rather than an explicit `None` crossing the wire.
        """
        if settings.max_output_tokens is not None:
            return settings.max_output_tokens
        if self.role_max_output_tokens is not None and role in self.role_max_output_tokens:
            return self.role_max_output_tokens[role]
        return self.default_max_output_tokens


def effective_base_url(settings: ModelConfig) -> str | None:
    """The endpoint this role will actually reach.

    `settings.base_url` alone is not the answer: a provider may supply its
    own default when the role declares none (see ProviderEntry), so anything
    that reports or groups by endpoint must resolve it the same way
    `build_kwargs` does.
    """
    if settings.base_url is not None:
        return settings.base_url
    entry = PROVIDERS.get(settings.provider)
    return entry.default_base_url if entry is not None else None


# OPEN-190: per-role output caps for the two OpenAI-wire self-hosted providers
# (vaayu, openai_compatible). Measured in Vaayu's cost law and reviewed in
# §11.4 as "right as a starting point". `default` is deliberately generous, not
# tight (§11.5): the AGENTS.md architecture summariser runs as
# build_model("default", ...) at the end of every run, and a cap set too low
# there truncates Architecture Notes that every later planner call re-reads --
# damage that outlives the run. A cut reply is not cheap either: it makes no
# tool call at all, so the coder's write and the architect's facts in it are
# lost (OPEN-258, OPEN-223). This mapping is openai_compatible's;
# _VAAYU_ROLE_CAPS below raises two of its roles for vaayu alone.
_SELF_HOSTED_ROLE_CAPS: Mapping[str, int] = MappingProxyType(
    {
        "planner": 1500,
        "coder": 2000,
        "tester": 1500,
        # OPEN-216 (design §5.4): 800 until the audit-style review. Its four-part
        # findings run ~80-110 words each, so 800 ended after three or four; 4000
        # fits its 20-finding bound. Replies under the old prompt were 35-90
        # output tokens (archived runs ab-v2-A-m13-run0, ab-v2-B-m13-run2), so
        # this does not bind at `ponytail = "off"` and the A/B stays one-variable.
        "reviewer": 4000,
        "default": 4000,
    }
)

# OPEN-258 + OPEN-223 (owner, 2026-12-29): vaayu's planner and coder caps. Two
# live runs under these caps cut nothing; at the old caps three replies would
# have been cut: the architect's 2,409 tokens (its record_fact calls ran) and
# coder replies of 5,174 (reasoning, then the edit that fixed its task) and
# 2,022 (both files of a task in one reply). The planner's is Vaayu's whole
# 32,768 window: Vaayu serves prompt + max_tokens over its window (every
# planner call in that run sent 32,768 and came back ok), and the planner
# passes no max_seq_len, so it moves no Rudra ceiling. The coder's is also its
# input reserve (subagents/build.py::_output_reserve_for), so on a 32,768
# window its pre-send ceiling is 16,384, under the 0.85 compaction trigger, and
# OPEN-222's clause compacts the coder from 16,385 tokens. openai_compatible
# keeps the mapping above (owner, 2026-12-30, after OPEN-268 read vLLM at commit
# 94b3c59). vLLM up to 0.31.x refuses prompt + max_tokens over its window with
# HTTP 400 (tag v0.31.0: vllm/renderers/params.py:209-214, :496-508); since
# v0.32.0 (vLLM commit 1a3a7a8f01) it lowers max_tokens to fit instead
# (vllm/entrypoints/serve/utils/api_utils.py:245-267). On every version it
# refuses a max_tokens larger than its whole window
# (vllm/renderers/params.py:347-359), so a 32,768 planner cap would fail every
# call to a vLLM serving a smaller window.
_VAAYU_ROLE_CAPS: Mapping[str, int] = MappingProxyType(
    {**_SELF_HOSTED_ROLE_CAPS, "planner": 32768, "coder": 16384}
)


PROVIDERS: Mapping[str, ProviderEntry] = MappingProxyType(
    {
        "ollama": ProviderEntry(
            name="ollama",
            lc_prefix="ollama",
            max_output_kwarg="num_predict",
            needs_api_key=False,
            supports_timeout=False,
            context_kwarg="num_ctx",
            extra_kwargs=MappingProxyType({"reasoning": True}),
            default_base_url="http://localhost:11434",
            default_max_output_tokens=131072,
        ),
        "openai_compatible": ProviderEntry(
            name="openai_compatible",
            reads_batching_hint=True,
            accepts_session_id=True,
            lc_prefix="openai",
            max_output_kwarg="max_tokens",
            needs_api_key=True,
            supports_timeout=True,
            chunk_timeout_kwarg="stream_chunk_timeout",
            role_max_output_tokens=_SELF_HOSTED_ROLE_CAPS,
            max_output_via_extra_body=True,  # OPEN-200
            # A1.38: this path maps to the `openai` prefix and would otherwise
            # inherit deepagents' ProviderProfile(use_responses_api=True).
            # LM Studio, Groq, Together, and OpenRouter serve /chat/completions,
            # not OpenAI's /responses (not re-checked by OPEN-268). vLLM serves
            # both: /v1/responses since v0.10.0 (vLLM commit 94b3c59,
            # vllm/entrypoints/openai/responses/api_router.py:45-46), so
            # /chat/completions is the route every one of them answers.
            #
            # OPEN-137: `stream_usage` because langchain_openai leaves it off
            # whenever a base_url is set -- always, here -- and `--stream`
            # makes every model call stream, so no call asked for
            # `stream_options.include_usage` and run e1a57a3e3791 recorded no
            # token count for any role. Only a streamed request carries it; a
            # run without `--stream` sends what it always sent.
            extra_kwargs=MappingProxyType({"use_responses_api": False, "stream_usage": True}),
            no_client_retries=MappingProxyType({"max_retries": 0}),
        ),
        "vaayu": ProviderEntry(
            name="vaayu",
            reads_batching_hint=True,
            accepts_session_id=True,
            lc_prefix="openai",
            max_output_kwarg="max_tokens",
            needs_api_key=False,
            supports_timeout=True,
            chunk_timeout_kwarg="stream_chunk_timeout",
            role_max_output_tokens=_VAAYU_ROLE_CAPS,
            max_output_via_extra_body=True,  # OPEN-200
            default_base_url="http://localhost:8000/v1",
            # Placeholder: ChatOpenAI refuses to construct without a key, and a
            # local Vaayu server needs none.
            extra_kwargs=MappingProxyType(
                {"use_responses_api": False, "stream_usage": True, "api_key": "vaayu-local"}
            ),
            no_client_retries=MappingProxyType({"max_retries": 0}),
        ),
        "openai": ProviderEntry(
            name="openai",
            # Canonical api.openai.com never advertises the Vaayu batching
            # field, so probing it is a pointless startup GET /v1/models to a
            # hosted provider. Only vaayu/openai_compatible (self-hosted
            # OpenAI-wire servers) can carry it.
            reads_batching_hint=False,
            lc_prefix="openai",
            max_output_kwarg="max_tokens",
            needs_api_key=True,
            supports_timeout=True,
            chunk_timeout_kwarg="stream_chunk_timeout",
            # OPEN-137, for the same reason, and so it does not hang on
            # whether a base_url is set. Inert on today's path: deepagents'
            # profile sends this prefix to /responses, which reports usage
            # unasked and never reads `stream_usage`.
            extra_kwargs=MappingProxyType({"stream_usage": True}),
            no_client_retries=MappingProxyType({"max_retries": 0}),
        ),
        "anthropic": ProviderEntry(
            name="anthropic",
            lc_prefix="anthropic",
            max_output_kwarg="max_tokens",
            needs_api_key=True,
            supports_timeout=True,
            no_client_retries=MappingProxyType({"max_retries": 0}),
        ),
        "google": ProviderEntry(
            name="google",
            lc_prefix="google_genai",
            max_output_kwarg="max_output_tokens",
            needs_api_key=True,
            supports_timeout=True,
            no_client_retries=MappingProxyType({"max_retries": 1}),
        ),
    }
)
