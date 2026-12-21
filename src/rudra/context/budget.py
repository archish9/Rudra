"""Two budgets derived from one number: tool-result eviction, and recall.

deepagents evicts an oversized tool result to `<artifacts_root>/large_tool_results/`
and replaces it with a head+tail preview plus a `read_file` hint. The
threshold defaults to 20 000 tokens
(`deepagents/middleware/filesystem.py`, `tool_token_limit_before_evict`),
which is roughly a third of a 32B window (TODO.md D6) for one failing-pytest
transcript -- and Step 7 is what made pytest reachable.

The number is derived from the same `context_tokens` that C1.4a feeds to the
model profile's `max_input_tokens`, so the eviction threshold and the
summarization trigger cannot drift apart.

Pure by rule: nothing here imports from Rudra. See TODO.md A1.47 and
Step 12a's spec, section 3.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# One tool result may not exceed a tenth of the window.
TOOL_RESULT_FRACTION = 0.10

# ...but never so little that an ordinary read evicts. Ten percent of a 4k
# window is 400 tokens, which is smaller than a routine read_file result,
# and a threshold that evicts everything has replaced the context window
# with a round trip through the filesystem.
MIN_TOOL_RESULT_TOKENS = 2000

# A human message may cost more than a tool result, in the same proportion
# upstream's own defaults use (50 000 / 20 000), so the two thresholds keep
# their relative shape while both scale with the declared window.
HUMAN_MESSAGE_MULTIPLIER = 2.5


def execute_kwargs(cfg: Any) -> dict[str, int]:
    """`FilesystemMiddleware`'s command-timeout keyword, from Rudra's own.

    Upstream defaults `max_execute_timeout` to 3600, and nothing in the
    package set it -- so an agent `execute` call could hang for an hour
    while Rudra's own `[tools] test_timeout` was 600. An unattended
    `--auto --allow-shell` run that tripped an interactive or wedged
    command burned that hour per call, with no ceiling the user had
    configured. Derived from the one timeout the user does set, for the
    reason the eviction thresholds are derived from one window: two
    independently configured numbers drift (CR-F2).
    """
    tools = getattr(cfg, "tools", None)
    timeout = getattr(tools, "test_timeout", None)
    # Duck-typed like the rest of this module (see evict_limit's `cfg`
    # argument): a caller with no [tools] section leaves upstream's default
    # alone rather than being handed a guess.
    return {} if timeout is None else {"max_execute_timeout": int(timeout)}


def evict_limit(cfg: Any, role: str, *, advertised: int | None = None) -> int | None:
    """Tokens after which a tool result is offloaded, for one role.

    Args:
        cfg: Anything exposing `model_for(role)` -- Rudra's Config does
            (config/loader.py:293), and so falls back to the `default`
            role for an unknown one, which this function inherits rather
            than re-implements.
        role: A BUILTIN_ROLES member, or any string.
        advertised: this role's endpoint ceiling, switch-gated by the caller
            (OPEN-193). When given, the window is the DERIVED one -- the same
            number the compaction trigger reads -- so the eviction threshold and
            the trigger cannot drift (this function's whole reason to exist).
            `None` -- the switch off, or no run -- is byte-identical to the raw
            `context_tokens` read, because `effective_context_tokens(..., None)`
            returns exactly that.

    Returns:
        A token count, or None when the role has declared no context
        window. None means "leave upstream's default alone": guessing low
        for a model whose size we do not know evicts results it needed
        (spec S12.9).
    """
    declared = effective_context_tokens(cfg, role, advertised=advertised)
    if declared is None:
        return None
    return max(int(declared * TOOL_RESULT_FRACTION), MIN_TOOL_RESULT_TOKENS)


def evict_kwargs(cfg: Any, role: str, *, advertised: int | None = None) -> dict[str, int]:
    """`FilesystemMiddleware` keyword arguments for this role's budget.

    A dict rather than a plain value because **omitting the argument and
    passing None are different things**, and the difference is dangerous:
    the constructor defaults to 20 000, but every consumer guards with
    `if not self._tool_token_limit_before_evict`
    (`deepagents/middleware/filesystem.py:2738`, `:3147`, `:3464`), so an
    explicit None **switches eviction off entirely**. That is worse than
    the default it was meant to preserve.

    Measured 2026-08-19 while executing Step 12a's plan, which had the
    call sites passing None directly.
    Covers BOTH eviction thresholds. The human-message one was never set
    anywhere in the package, so every agent took upstream's fixed 50 000
    while its sibling was derived from `context_tokens` -- and for the
    32B/32k model D6 makes the design center, 50 000 exceeds the whole
    window, so that eviction path could never fire. That is exactly the
    drift "one number, two consumers" exists to prevent, on the knob it
    forgot (CR-F1).

    `advertised` is forwarded to `evict_limit` unchanged (OPEN-193): the dict
    the FilesystemMiddleware receives follows the derived window when the switch
    is on, and is byte-identical to today when nothing is advertised.
    """
    limit = evict_limit(cfg, role, advertised=advertised)
    if limit is None:
        return {}
    return {
        "tool_token_limit_before_evict": limit,
        # A user message may take more than a tool result -- it is the
        # user's actual words, not a transcript -- but still a bounded
        # share of the window rather than a fixed number larger than it.
        "human_message_token_limit_before_evict": max(
            int(limit * HUMAN_MESSAGE_MULTIPLIER), MIN_TOOL_RESULT_TOKENS
        ),
    }


# The whole recall block may take a fiftieth of the window. Set against
# TOOL_RESULT_FRACTION deliberately: one oversized tool result may cost a
# tenth, because it is transient and evictable, while this block is paid on
# every model call for the whole run and nothing sheds it.
#
# 0.02 is a starting number, not a measured one, and deliberately not a
# config key -- an unmeasured knob is worse than a constant somebody can
# change with evidence (S12.4, and MemoryConfig's docstring says the same).
# It becomes [memory] recall_fraction when a measurement says what it
# should be. At 32k this is 640 tokens, which lands independently on
# MemPalace's own wake_up() design point of 600-900 (layers.py:407).
RECALL_FRACTION = 0.02

# ...but never so little that no whole entry fits. Two percent of a 4k
# window is 80 tokens; a block that can only ever be truncated to nothing
# costs prompt space and delivers no memory.
MIN_RECALL_TOKENS = 300


# The share of the server's advertised ceiling a project may safely configure as
# its context window. INTERIM (§12.1): the final trigger is a number the server
# advertises directly (Vaayu's `safe_prefix_chain`, §22); 0.75 is the heuristic
# that holds until Rudra reads that field. It is not a round number someone
# liked: 0.75 * 32,768 = 24,576 is the largest window whose 3-session pooled KV
# still fits Vaayu's budget (the plan's arithmetic table), where 32,768 itself
# runs 0.12 GB over.
SAFE_WINDOW_FRACTION = 0.75


# The fraction deepagents' SummarizationMiddleware triggers compaction at:
# compute_summarization_defaults returns trigger ("fraction", 0.85) for any model
# whose profile carries an int max_input_tokens (summarization.py:34). The advertised
# chain is divided by this (OPEN-213, handoff 2026-12-19 §5.1) so that the 0.85 the
# trigger later multiplies by CANCELS and the trigger lands ON the advertised chain
# rather than at 0.85 of it. The 0.85 is Rudra's (deepagents'), applied once here, never
# pushed onto the server (D5 DECISION 1). Pinned to deepagents' live value by
# tests/context/test_effective_window.py::test_summary_trigger_fraction_matches_deepagents
# -- a bump that moves deepagents' fraction fails that test loudly rather than letting
# the division silently miss the chain (CLAUDE.md lesson 4).
SUMMARY_TRIGGER_FRACTION = 0.85


def safe_window_for(max_seq_len: int | None, safe_advertised: int | None) -> int | None:
    """The clamp target for one endpoint: the safe window Rudra will hold to.

    OPEN-193 Task 4: prefer the server's OWN computed safe window
    (`safe_prefix_chain.tokens`, §22) when it publishes one -- the number it
    considers safe to serve right now -- and fall back to a conservative fraction
    of the hard `max_seq_len` only for a server that advertises no safe window.
    `SAFE_WINDOW_FRACTION` is that fallback, not the primary path.

    OPEN-213 (handoff 2026-12-19 §5): what Vaayu advertises is a CHAIN cap, not a
    window, and deepagents triggers compaction at `SUMMARY_TRIGGER_FRACTION` of the
    window. So on the advertised path this returns a WINDOW whose 0.85 trigger lands
    ON the chain: divide the advertised chain by `SUMMARY_TRIGGER_FRACTION` (5.1), then
    cap at `max_seq_len` so the window never exceeds the hard ceiling.

    OPEN-214 (handoff 2026-12-19 STABLE-ADVERT §3): the interim
    `COLD_FIRST_REQUEST_TOKENS` clamp that used to apply before the division is GONE.
    Vaayu now advertises `safe_prefix_chain.tokens = max_seq_len`, a boot-stable
    capability it has MEASURED served cold (32,607 twice), and it clamps cold on its
    own side -- so the chain IS the cold limit, derived and read from the wire, and a
    literal on Rudra's side would only hold the window back for a limit that does not
    exist. The `min(window, max_seq_len)` cap is kept: it is now what binds (on the
    new advert `int(32768/0.85)=38,550` caps to 32,768). The fallback
    (`SAFE_WINDOW_FRACTION x max_seq_len`) is left exactly as it was -- it is already a
    window; the handoff is only about the advertised chain.

    The one place the two advertised numbers collapse into the single clamp
    target threaded onward. Pure: given two ints (or Nones) it returns a number
    or None, touching no config, environment or network.

    Returns `None` -- "nothing to clamp to" -- when neither number is a positive
    int; a non-positive value of either is treated as absent. `None` routed onward
    leaves every consumer byte-identical to the raw-key path.
    """
    if (
        isinstance(safe_advertised, int)
        and not isinstance(safe_advertised, bool)
        and safe_advertised > 0
    ):
        window = int(safe_advertised / SUMMARY_TRIGGER_FRACTION)
        if isinstance(max_seq_len, int) and not isinstance(max_seq_len, bool) and max_seq_len > 0:
            window = min(window, max_seq_len)
        return window
    if isinstance(max_seq_len, int) and not isinstance(max_seq_len, bool) and max_seq_len > 0:
        return int(max_seq_len * SAFE_WINDOW_FRACTION)
    return None


def window_source(declared: int | None, advertised: int | None, *, fallback: bool) -> str:
    """Which input decided the window a role ran with (item 2).

    A closed set of tags, so a baseline run's `meta.json` is self-describing --
    today the evidence records only that the `window_from_server` switch is on,
    not which ceiling bound (handoff §6). Mirrors `effective_context_tokens`'s own
    precedence so the tag and the number cannot disagree:

      - `user`         -- the user's `context_tokens` stood (not clamped, or
                          nothing advertised to clamp to);
      - `user-clamped` -- the user's value exceeded the advertised safe window
                          and was clamped down to it;
      - `advertised`   -- no user value; the server's advertised safe window;
      - `fallback`     -- no user value; the `SAFE_WINDOW_FRACTION x max_seq_len`
                          fraction, because the server advertised no safe window;
      - `none`         -- nothing declared and nothing advertised (deepagents
                          keeps its fixed trigger).

    `advertised` is the already-resolved clamp target (`resolve_advertised`'s
    output, switch-gated); `fallback` says whether that number came from the
    fraction rather than the server's own advert. Pure: three values in, a string
    out.
    """
    if advertised is None or advertised <= 0:
        return "user" if declared is not None else "none"
    if declared is None:
        return "fallback" if fallback else "advertised"
    return "user-clamped" if declared > advertised else "user"


def effective_context_tokens(cfg: Any, role: str, *, advertised: int | None) -> int | None:
    """The context window for one role, given its endpoint's safe window (OPEN-193).

    The one derivation, and the one place the safe window turns into the number a
    role runs with. Pure, like everything in this module: it reads a config and a
    number and touches no environment and no network.

    Args:
        cfg: Anything exposing `model_for(role)` -- Rudra's Config does, and
            falls back to the `default` role for an unknown one (this function
            inherits that rather than re-implementing it).
        role: A BUILTIN_ROLES member, or any string.
        advertised: the already-resolved SAFE WINDOW for this role's endpoint
            (`safe_window_for`'s output -- the server's advertised safe window, or
            a fraction of its max), `None` when nothing was advertised (or the
            endpoint was unreachable). This is the clamp target directly: the
            `SAFE_WINDOW_FRACTION` discount lives in `safe_window_for`, never here,
            so it is never applied twice.

    Returns:
        A token count, or `None`. Precedence, highest first:

        1. the user's own `context_tokens`, **clamped** to `advertised` when it
           exceeds that and `advertised` is a positive number;
        2. `advertised` itself when the user set nothing;
        3. `None` -- nothing advertised and nothing declared, i.e. exactly
           today's behaviour (deepagents keeps its fixed 170k trigger).

    `advertised=None` collapses this to "return the user's own `context_tokens`,
    whatever it is" -- which is byte-identical to the pre-OPEN-193 read. That is
    deliberate: it lets every caller route unconditionally through this function
    and makes the `window_from_server` switch a real A/B (callers pass the
    safe window only when the switch is on, `None` otherwise).
    """
    declared = cfg.model_for(role).context_tokens
    # A non-positive safe window is "nothing advertised": a server answering 0
    # must not clamp a window to nothing, and must not override a user's value.
    if advertised is None or advertised <= 0:
        return declared
    if declared is None:
        return advertised
    return min(declared, advertised)


def resolve_advertised(
    cfg: Any,
    role: str,
    advertised_windows: dict[str, int | None] | None,
    *,
    base_for: Callable[[Any], str | None] | None = None,
) -> int | None:
    """The safe window for one role's endpoint, gated by the switch (OPEN-193).

    The one place the per-endpoint safe windows (`safe_window_for` over OPEN-188's
    `endpoint_hints`, resolved at run start) plus `[agent] window_from_server`
    collapse into the single scalar threaded to `build_model`, `evict_limit` and
    `recall_limit`. Values in `advertised_windows` are already safe windows, so
    this is a lookup, not another derivation.
    Pure: `base_for` is injected the way `window_warning` takes it, so this module
    imports no provider resolver and stays Rudra-free.

    Returns `None` -- today's behaviour everywhere -- when the switch is off, when
    nothing was advertised for this role's endpoint, or when no window map was
    threaded in (a stand-in context, or a run before the hints existed). `None`
    routed onward leaves every consumer byte-identical to the raw-key path, which
    is what makes the switch a real A/B.
    """
    if not getattr(getattr(cfg, "agent", None), "window_from_server", False):
        return None
    if not advertised_windows:
        return None
    resolve = base_for or _default_base_for
    base = resolve(cfg.model_for(role))
    if base is None:
        return None
    return advertised_windows.get(base)


def _default_base_for(settings: Any) -> str | None:
    """The explicit endpoint a role declares, if any. The pure fallback resolver.

    Correct whenever a role sets `base_url` (every tested case, and the common
    real one). A role that relies on its provider's default endpoint needs the
    caller to inject `llm/providers.py::effective_base_url`, which this module
    may not import and stay pure.
    """
    return getattr(settings, "base_url", None)


def window_warning(
    cfg: Any,
    *,
    advertised: dict[str, int | None],
    base_for: Callable[[Any], str | None] | None = None,
) -> str | None:
    """One sentence when a role's `context_tokens` exceeds its server's safe window.

    Args:
        cfg: anything exposing `models` (role names) and `model_for(role)`.
        advertised: `{resolved base_url: safe window | None}`, the already-resolved
            clamp target per endpoint (`safe_window_for` over OPEN-188's probe) --
            the SAME number the clamp uses, so warn and clamp cannot disagree.
        base_for: how to resolve a role's endpoint; defaults to its declared
            `base_url`. main_agent injects `effective_base_url` so a role on a
            provider default is judged too.

    Returns:
        `None` when nothing is over the line, when no role declares
        `context_tokens`, or when no role's endpoint advertised a safe window. A
        warning, never a refusal (§15.5): a user with a reason may set a larger
        window, exactly as `committed_api_key_notice` warns and does not block.

    Each role is judged against the safe window of the endpoint IT reaches, so a
    role at a smaller server is warned while a sibling at a larger one is not.
    """
    resolve = base_for or _default_base_for
    over: dict[str, list[tuple[str, int]]] = {}
    for role in getattr(cfg, "models", {}):
        declared = cfg.model_for(role).context_tokens
        if declared is None:
            continue
        base = resolve(cfg.model_for(role))
        safe = advertised.get(base) if base is not None else None
        if safe is None:
            continue
        if declared > safe:
            over.setdefault(base, []).append((role, declared))
    if not over:
        return None
    clauses: list[str] = []
    for base in sorted(over):
        safe = advertised[base]  # type: ignore[assignment]
        roles = ", ".join(sorted(role for role, _ in over[base]))
        values = ", ".join(f"{value:,}" for value in sorted({value for _, value in over[base]}))
        clauses.append(f"{roles} (context_tokens {values}) exceed {base}'s safe window {safe:,}")
    # The consequence depends on whether Rudra will act on the overage. OPEN-193:
    # with window_from_server on, Rudra CLAMPS the window to the safe value, so the
    # old OPEN-188 consequence (compaction may never fire / HTTP 400) is now false
    # -- a clamped user must be told their number MOVED, not that they are in
    # danger (plan Task 1). With the switch off, nothing clamps and the warning
    # stays exactly as OPEN-188 wrote it.
    if getattr(getattr(cfg, "agent", None), "window_from_server", False):
        consequence = (
            ". Rudra is clamping the window to that safe value for this run "
            "-- set context_tokens at or below it to silence this, or raise the "
            "server's ceiling."
        )
    else:
        consequence = (
            ". Compaction may never trigger and a long request can take an HTTP 400 "
            "-- lower context_tokens, or raise the server's ceiling."
        )
    return "; ".join(clauses) + consequence


def recall_limit(cfg: Any, role: str, *, advertised: int | None = None) -> int:
    """Tokens the injected recall block may occupy, for one role.

    Args:
        cfg: Anything exposing `model_for(role)` -- Rudra's Config does
            (config/loader.py:293), and so falls back to the `default`
            role for an unknown one, which this function inherits rather
            than re-implements.
        role: A BUILTIN_ROLES member, or any string.
        advertised: this role's endpoint ceiling, switch-gated by the caller
            (OPEN-193). When given, the block is sized off the DERIVED window --
            the same number the trigger and eviction read -- so doubling the
            window roughly doubles the recall block, deliberately (plan Task 3).
            `None` -- the switch off, or no run -- is the raw-key read exactly.

    Returns:
        A token count, always. An undeclared window takes
        MIN_RECALL_TOKENS.

    This returned None on an undeclared window until OPEN-54, on the
    reading that S12.9's rule for evict_limit applied here unchanged.
    It does not, and the difference is which way each one fails:

      - evict_limit's None is *open*. evict_kwargs omits the argument
        (:79) so upstream's 20000-token default stands, and the agent
        keeps working with a documented number.
      - recall_limit's None was *closed*. recall_block returns "" on it
        (memory/render.py:41), `if block:` at subagents/build.py:181 is
        false, and the feature is off with nothing in any log saying so.

    Since `rudra init` ships context_tokens commented out
    (config/template.py:43), that was the shipped default: three runs
    reported recall_chars: 0 for all four roles against a palace that
    answers a search in 0.42s, and the feature had been presented as
    working since Step 14.

    S12.9's reasoning is about the cost of guessing wrong, and the two
    costs are not comparable. Guessing low for eviction throws away a
    tool result the agent needed; guessing low here spends 300 tokens of
    prompt. And 300 is not a guess: 0.02 * 15000 is exactly
    MIN_RECALL_TOKENS, so it is already what every declared window below
    15k receives. An undeclared model is handed the smallest supported
    model's budget, which is the conservative direction.
    """
    declared = effective_context_tokens(cfg, role, advertised=advertised)
    if declared is None:
        return MIN_RECALL_TOKENS
    return max(int(declared * RECALL_FRACTION), MIN_RECALL_TOKENS)
