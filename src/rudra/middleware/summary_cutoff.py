"""Refuse a compaction that sheds nothing worth a model call (OPEN-203).

**The measured failure.** A subagent invocation whose first turn fans out N
parallel tool calls is already over the trigger before its SECOND model call,
and the only cutoff available then sheds the opening task prompt and nothing
else. Run `77e3d0440c40` (Arm A of `scripts/out/open193-ab/gen_and_run_v2.py`,
Vaayu, 2026-12-17) paid for four such compactions -- 148.33 / 153.52 / 150.66 /
157.23 s, ~610 s of a 4,249 s run -- each shedding ~4 % of the conversation and
leaving the tail still over the trigger, so the next turn did it again. One of
them replaced the tester's verbatim task request with a <=250-token summary of
it: `scripts/out/open203/evidence/77e3d0440c40-t1-tester.md`, 1,440 bytes, one
message.

**Why it happens, traced to the line.** `_find_token_based_cutoff`
(`langchain/agents/middleware/summarization.py:637`) binary-searches for the
earliest message index whose suffix fits the `keep` budget. When the whole tail
is one `AIMessage` plus its N `ToolMessage` replies, every candidate index
lands inside that batch, and `_find_safe_cutoff_point` (`:763`) then walks the
index BACKWARD to the `AIMessage` that owns the matching `tool_calls` -- so a
cutoff chosen to retain 1,638 tokens becomes a cutoff that retains all 20,548
of them. `messages[:1]` is the opening `HumanMessage`, so that is the entire
offload.

**`keep` is not the lever.** Any landing index inside a single fan-out batch
collapses to the same owning `AIMessage`, whatever `keep` is set to. Raising it
changes which index the search picks and not which index the walk returns.

**The rule.** A compaction exists to bring the request back under the trigger.
If the tail it would preserve is STILL over the trigger, it has not done that,
the next turn will summarize again, and the model call bought nothing -- so it
does not happen. Returning 0 is deepagents' own "can't summarize" branch
(`awrap_model_call`: `if cutoff_index <= 0: return await handler(...)`), which
calls the model with the messages untouched, so the verbatim task prompt
survives and no summary is decoded.

**What this does NOT do.** It does not pin the task prompt against a
compaction that sheds the conversation along with it; that one is compaction
working as designed. The boundary is pinned by
`test_a_real_compaction_does_still_shed_the_task_prompt`, which also records
why a durable pin is out of scope here (it needs OPEN-202's two summarizer
paths unified first).

**The overflow path is unchanged.** When `should_summarize` is true,
`awrap_model_call` reaches the handler with no `ContextOverflowError` guard
around it, and a refused cutoff sends the same ~25 k conversation the
unrefused one would have sent after shedding ~4 % of it. So a genuinely
over-budget request raises exactly as it did before -- this guard neither
rescues nor worsens it.

**Why the tail is counted without provider-reported scaling.** The obvious
spelling -- ask `_should_summarize` whether the tail would still trigger --
is wrong, and measurably so. `_should_summarize_based_on_reported_tokens`
(`:561`) reads the last `AIMessage`'s `usage_metadata["total_tokens"]`, which
is what the provider billed for the call made BEFORE compaction; on a REAL
compaction the preserved tail is 153 tokens and carries a reported 26,219, so
that path refuses the very compaction this guard must allow. The counter used
here is `_partial_token_counter`, the one the binary search itself uses, with
`use_usage_metadata_scaling=False`. Pinned by
`test_the_guard_reads_the_tail_without_provider_reported_scaling`.

**Why Rudra builds the class rather than calling the factory.**
`create_summarization_middleware` (`deepagents/middleware/summarization.py:1601`)
takes no `trigger`/`keep` and exposes no seam for the cutoff, so there is
nothing to pass; the public `SummarizationMiddleware` class does take them.
This module therefore constructs that class with exactly the arguments the
factory would have chosen -- every one of them read from upstream's own
`compute_summarization_defaults`, never restated as a literal -- and
`test_the_guarded_summarizer_keeps_every_upstream_default` compares a
Rudra-built instance field by field against a factory-built one, so the two
cannot drift (CLAUDE.md lesson 4).

**The one addition: the pre-send ceiling is a trigger clause too (OPEN-222).**
Where the endpoint advertised a `max_seq_len`, `_enforce_ceiling` refuses any
request over `max_seq_len - output_reserve`, and upstream's trigger is 0.85 x
window. A reserve over 0.15 x window puts that ceiling BELOW the trigger, so a
request between the two skipped compaction and was then refused -- a
`PromptTooLong` on a prompt compaction could have fixed. The constructor
therefore OR-s `("tokens", ceiling + 1)` onto upstream's trigger. Above the
0.85 line the clause never fires first and changes nothing; below it, it also
lowers the bar `_determine_cutoff_index` judges a tail against, so a compaction
whose tail would still be over the ceiling is refused rather than paid for.
With no advertised ceiling, upstream's trigger is passed through untouched.
Pinned in `tests/middleware/test_prompt_ceiling.py`.

**The cutoff is judged the way the ceiling judges it (OPEN-235).** The tail
rule counts the kept messages alone; `_enforce_ceiling` counts system prompt
+ messages + tool schemas. So a compaction whose kept tail was under the
ceiling but whose head plus that tail was over it paid for a summary call
and was then refused anyway (measured: a 5,405-token head and a 7,063-token
kept tail against a 12,384 ceiling). When the request as it stands is over
the ceiling, the cutoff is therefore refused if the smallest request it
could send -- the head, a summary message with an EMPTY summary, and the
kept tail, counted by `_count_tokens` -- is still over it. A lower bound,
not an estimate: a real summary only adds, so this never refuses a
compaction that could fit; one whose summary text alone tips it over still
pays, as before. It never fires on a request already under the ceiling,
because the only way there is deepagents' `ContextOverflowError` fallback,
which clips the kept tail AFTER this cutoff is chosen (`_aclip_overflow_tail`),
so the tail counted here is not the one sent. `_determine_cutoff_index`
receives only messages, so `awrap_model_call` / `wrap_model_call` hand it
the request's head through `_REQUEST_HEAD`.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any

from deepagents.middleware.summarization import (
    DEEPAGENTS_DEFAULT_SUMMARY_PROMPT,
    SummarizationMiddleware,
    compute_summarization_defaults,
)
from langchain_core.messages.utils import count_tokens_approximately

logger = logging.getLogger(__name__)

_REQUEST_HEAD: ContextVar[tuple[Any, Any] | None] = ContextVar(
    "rudra_summary_request_head", default=None
)
"""The system message and tools of the request being compacted (OPEN-235).

Set by `awrap_model_call` / `wrap_model_call` around deepagents' compaction
and reset after it, so `_determine_cutoff_index` can count the head that
`_enforce_ceiling` will count. A ContextVar, not an attribute: concurrent
invocations sharing one instance run in different asyncio tasks, each with
its own value, and deepagents awaits the model between setting it and the
cutoff on its overflow path. None outside a model call, where the head is
unknown and the check does not run.
"""

SUMMARY_CUTOFF_NOTICE = "summary-cutoff"
"""The NOTICE name a refused compaction is announced under (CLAUDE.md §8a)."""

DEFAULT_OUTPUT_RESERVE = 1024
"""Tokens held back from `max_seq_len` for output when the role declares no cap.

The hard ceiling is `max_seq_len - output_reserve`, and `output_reserve` is the
output the role will actually ask for (`ProviderEntry._resolve_max_output`). When
that resolves to nothing -- an unknown provider, or a provider with no default --
this floor stands in, so the ceiling still leaves the server room to generate
rather than sitting at the wall where `prompt_len >= max_seq_len` refuses
(`vaayu/server/stopping.py:29`, handoff §5). A backstop value, not a tuned one: in
the common path the role's own cap is used instead: on vaayu coder 16,384 and
planner 32,768 (OPEN-258), on openai_compatible coder 2,000 and planner 1,500;
tester 1,500 and reviewer 4,000 (OPEN-216) on both.
"""


class PromptTooLong(RuntimeError):
    """The assembled prompt would exceed the endpoint's window; not sent.

    Raised locally, before the wire, when compaction has already run and the
    request still exceeds `max_seq_len - output_reserve`. It converts the
    server-side `ContextTooLong` (handoff §5) into a labelled local event the
    loop classifies (`llm/retry.py::is_context_overflow`) instead of a raw 400.

    Carries the three numbers a reader needs: the counted `size`, the `ceiling`
    it crossed, and the `role` whose prompt it was.
    """

    def __init__(self, *, size: int, ceiling: int, role: str) -> None:
        self.size = size
        self.ceiling = ceiling
        self.role = role
        super().__init__(
            f"Assembled prompt for {role} is {size:,} tokens, over the "
            f"{ceiling:,}-token ceiling (the endpoint window minus reserved "
            f"output). Compaction could not shed enough, so it was not sent."
        )


def _hard_ceiling_for(max_seq_len: Any, output_reserve: Any) -> int | None:
    """`max_seq_len - output_reserve`: the largest prompt that still leaves the
    server room to generate.

    None when there is no wall to hold to (no advertised ceiling) or the reserve
    would swallow the whole window. A missing reserve falls back to
    `DEFAULT_OUTPUT_RESERVE`. A module function because the constructor needs it
    before the instance holds either number (OPEN-222's trigger clause).
    """
    if not isinstance(max_seq_len, int) or isinstance(max_seq_len, bool) or max_seq_len <= 0:
        return None
    reserve = output_reserve
    if not isinstance(reserve, int) or isinstance(reserve, bool) or reserve <= 0:
        reserve = DEFAULT_OUTPUT_RESERVE
    ceiling = max_seq_len - reserve
    return ceiling if ceiling > 0 else None


SUMMARY_MIDDLEWARE_NAME = "SummarizationMiddleware"
"""The name deepagents matches on when it replaces its own summarizer.

Declared here as well as in `summary_cap.py` because this class is the reason
it is load-bearing: `_DeepAgentsSummarizationMiddleware.name` returns
`type(self).__name__` for a SUBCLASS (`summarization.py:495-506`), so without
the override below a Rudra summarizer stops matching and
`_apply_custom_middleware` JOINS deepagents' own instead of replacing it --
two summarizers, every conversation summarized twice.
"""


class TailAwareSummarizationMiddleware(SummarizationMiddleware):
    """deepagents' summarizer, minus the compactions that shed nothing.

    Overrides exactly one decision -- the cutoff index -- and leaves the
    trigger, the keep budget, the summary prompt, the offload and the
    arg-truncation pass as upstream built them.
    """

    def __init__(
        self,
        model: Any,
        *,
        backend: Any,
        role: str,
        usage: Any = None,
        trace: Any = None,
        max_seq_len: int | None = None,
        output_reserve: int | None = None,
        **kwargs: Any,
    ) -> None:
        # OPEN-222: the ceiling is also a trigger clause, OR-ed with upstream's.
        # The 0.85 trigger alone sits ABOVE the ceiling whenever the reserve is
        # over 0.15 x window, and a request between the two then skipped
        # compaction and raised PromptTooLong. `ceiling + 1` because
        # `_enforce_ceiling` refuses `size > ceiling`: the smallest request it
        # refuses is the smallest one that compacts. Above the 0.85 trigger the
        # clause never fires first, so it changes nothing there.
        ceiling = _hard_ceiling_for(max_seq_len, output_reserve)
        if ceiling is not None:
            trigger = kwargs.get("trigger")
            if trigger is None:
                clauses = []
            elif isinstance(trigger, list):
                clauses = list(trigger)
            else:
                clauses = [trigger]
            kwargs["trigger"] = [*clauses, ("tokens", ceiling + 1)]
        super().__init__(model, backend=backend, **kwargs)
        self.role = role
        self.usage = usage
        self.trace = trace
        # The endpoint's HARD wall (raw max_seq_len, not the 0.85-derived
        # window) and the output the role reserves within it. Both None off a
        # stand-in context or an endpoint that advertised no ceiling -> the
        # guard is inert (`_hard_ceiling` returns None), byte-identical to today.
        self.max_seq_len = max_seq_len
        self.output_reserve = output_reserve

    def _hard_ceiling(self) -> int | None:
        """The largest prompt that still leaves the server room to generate.

        See `_hard_ceiling_for`.
        """
        return _hard_ceiling_for(self.max_seq_len, self.output_reserve)

    def _enforce_ceiling(self, request: Any) -> None:
        """Raise `PromptTooLong` when this request, counted the way the trigger
        counts it (system + messages + tools), is over the hard ceiling.

        Called on the request AFTER compaction has run, so reaching here over
        the ceiling means compaction could not fix it -- raising is correct, not
        premature. Inert when there is no ceiling to enforce.
        """
        ceiling = self._hard_ceiling()
        if ceiling is None:
            return
        size = self._count_tokens(request.messages, request.system_message, request.tools)
        if size > ceiling:
            raise PromptTooLong(size=size, ceiling=ceiling, role=self.role)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        """deepagents' compaction, then the hard-ceiling guard on what it sends.

        The guard wraps the handler super() calls, so it sees the FINAL
        post-compaction request on every branch (refused cutoff, successful
        compaction, or arg-truncation) -- the one that would reach the wire.
        """

        async def guarded(req: Any) -> Any:
            self._enforce_ceiling(req)
            return await handler(req)

        token = _REQUEST_HEAD.set((request.system_message, request.tools))
        try:
            return await super().awrap_model_call(request, guarded)
        finally:
            _REQUEST_HEAD.reset(token)

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        """The sync twin of `awrap_model_call`; same guard, same placement."""

        def guarded(req: Any) -> Any:
            self._enforce_ceiling(req)
            return handler(req)

        token = _REQUEST_HEAD.set((request.system_message, request.tools))
        try:
            return super().wrap_model_call(request, guarded)
        finally:
            _REQUEST_HEAD.reset(token)

    @property
    def name(self) -> str:
        """Still `SummarizationMiddleware`, so the replace-by-name seam holds.

        See `SUMMARY_MIDDLEWARE_NAME` -- the base class deliberately reports
        `type(self).__name__` for subclasses, which would turn Rudra's
        replacement into a second summarizer.
        """
        return SUMMARY_MIDDLEWARE_NAME

    def _trigger_token_threshold(self) -> int | None:
        """The smallest token count that would trigger a compaction, or None.

        Clauses are OR-ed (`_normalize_trigger`), so the smallest threshold
        across them is the one that fires first. A clause carrying any
        condition other than `tokens`/`fraction` is skipped rather than
        guessed at: its token bound is gated on something this method cannot
        evaluate, and over-reading it would refuse real compactions. None
        means "no token-shaped trigger", and the guard then does nothing.
        """
        limit = self._get_profile_limits()
        thresholds: list[int] = []
        for clause in self._lc_helper._trigger_clauses:
            if set(clause) - {"tokens", "fraction"}:
                continue
            if "tokens" in clause:
                thresholds.append(int(clause["tokens"]))
            if "fraction" in clause and limit is not None:
                thresholds.append(max(1, int(limit * clause["fraction"])))
        return min(thresholds) if thresholds else None

    def _tail_tokens(self, messages: list[Any]) -> int:
        """`messages` counted the way the cutoff search counts them.

        `_partial_token_counter` is `token_counter` with
        `use_usage_metadata_scaling=False`; see this module's docstring for
        why the scaled counter cannot be used here.
        """
        return self._lc_helper._partial_token_counter(messages)

    def _determine_cutoff_index(self, messages: list[Any]) -> int:
        """Upstream's cutoff, unless shedding at it would buy nothing."""
        cutoff = super()._determine_cutoff_index(messages)
        if cutoff <= 0:
            return cutoff
        kept = len(messages) - cutoff
        threshold = self._trigger_token_threshold()
        if threshold is not None:
            tail = self._tail_tokens(messages[cutoff:])
            if tail >= threshold:
                shed = self._tail_tokens(messages[:cutoff])
                self._announce_refusal(
                    f"declined a compaction: the safe cutoff sheds only "
                    f"{cutoff} message(s) / {shed} tokens and leaves "
                    f"{kept} message(s) / {tail} tokens, still over "
                    f"the {threshold}-token trigger, so the next turn would "
                    f"summarize again -- nothing was summarized and nothing "
                    f"was offloaded"
                )
                return 0
        unfit = self._cannot_fit(messages, cutoff)
        if unfit is not None:
            size, smallest, head, ceiling = unfit
            self._announce_refusal(
                f"declined a compaction: the request is {size} tokens, over "
                f"the {ceiling}-token ceiling, and the smallest one this "
                f"cutoff could send -- the {head}-token head (system prompt "
                f"and tool schemas), an empty summary and the {kept} kept "
                f"message(s) -- is {smallest} tokens, still over it, so it "
                f"would be refused anyway -- nothing was summarized and "
                f"nothing was offloaded"
            )
            return 0
        return cutoff

    def _cannot_fit(self, messages: list[Any], cutoff: int) -> tuple[int, int, int, int] | None:
        """`(size, smallest, head, ceiling)` when no compaction at `cutoff` can
        bring an over-ceiling request under the ceiling, else None (OPEN-235).

        `smallest` is the request with the shed messages replaced by a
        summary message holding an empty summary: a lower bound on what
        `_enforce_ceiling` will count after any real summary. None off a
        model call (no head to count), with no ceiling, and for a request
        already under it (see the module docstring: the overflow path).
        """
        ceiling = self._hard_ceiling()
        request_head = _REQUEST_HEAD.get()
        if ceiling is None or request_head is None:
            return None
        system, tools = request_head
        size = self._count_tokens(messages, system, tools)
        if size <= ceiling:
            return None
        summary = self._build_new_messages_with_path("", None)
        smallest = self._count_tokens([*summary, *messages[cutoff:]], system, tools)
        if smallest <= ceiling:
            return None
        return size, smallest, self._count_tokens([], system, tools), ceiling

    def _announce_refusal(self, text: str) -> None:
        """Count and say that a compaction was declined (CLAUDE.md §8a).

        Each caller's `text` carries the token counts and the bound they were
        judged against (the trigger, or the ceiling), because the count alone
        cannot be checked: a false
        positive here is a REFUSED REAL COMPACTION, and the only way to see
        one is to read what it would have shed against what it would have
        left. Both halves swallow their own failure -- a run that did its
        work must not be reported failed because a log line could not be
        written.
        """
        try:
            if self.usage is not None:
                self.usage.record_summary_refused(self.role)
        except Exception:  # noqa: BLE001 - bookkeeping may never end a run
            logger.debug("summary refusal not counted", exc_info=True)
        try:
            if self.trace is not None:
                self.trace.notice(text, role=self.role, name=SUMMARY_CUTOFF_NOTICE)
        except Exception:  # noqa: BLE001 - same rule
            logger.debug("summary refusal not announced", exc_info=True)


def build_summarizer(
    model: Any,
    backend: Any,
    *,
    role: str,
    usage: Any = None,
    trace: Any = None,
    max_seq_len: int | None = None,
    output_reserve: int | None = None,
) -> TailAwareSummarizationMiddleware:
    """A `TailAwareSummarizationMiddleware` with upstream's own defaults.

    The stand-in for `create_summarization_middleware`: same model, same
    backend, same `trigger`/`keep`/`truncate_args_settings` from
    `compute_summarization_defaults`, same summary prompt, and the same
    `trim_tokens_to_summarize=None` that factory passes (its parameter
    default, which disables the pre-summary trim the CLASS default would
    apply). Nothing here is a restated literal. The one difference: given a
    `max_seq_len`, the class adds the pre-send ceiling to that trigger
    (OPEN-222, see the module docstring).
    """
    defaults = compute_summarization_defaults(model)
    return TailAwareSummarizationMiddleware(
        model,
        backend=backend,
        role=role,
        usage=usage,
        trace=trace,
        max_seq_len=max_seq_len,
        output_reserve=output_reserve,
        trigger=defaults["trigger"],
        keep=defaults["keep"],
        token_counter=count_tokens_approximately,
        summary_prompt=DEEPAGENTS_DEFAULT_SUMMARY_PROMPT,
        trim_tokens_to_summarize=None,
        truncate_args_settings=defaults["truncate_args_settings"],
    )


__all__ = [
    "DEFAULT_OUTPUT_RESERVE",
    "SUMMARY_CUTOFF_NOTICE",
    "SUMMARY_MIDDLEWARE_NAME",
    "PromptTooLong",
    "TailAwareSummarizationMiddleware",
    "build_summarizer",
]
