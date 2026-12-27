# OPEN-235: the tail guard measures the tail, the ceiling measures the whole request

Written 2026-12-27, after checking the OPEN-222 fix (`a68bb3a`, branch
`open-216-ponytail`). Line numbers were read at `91a7d3a`
(`open-215-rudra-audit`, which carries the same `summary_cutoff.py`) and in
the installed deepagents 0.7.4. Re-check them before editing.

## How it must work

A subagent request goes to the server only if it fits under the pre-send
ceiling, `max_seq_len − output_reserve` (`summary_cutoff.py:140-155`). If it
doesn't fit, compaction should shed old turns so that it does. If no
compaction can make it fit, Rudra raises `PromptTooLong` ("Review
incomplete" for the reviewer), and it should do so **without paying for a
summary call that cannot help**.

## How it works today

One middleware, `TailAwareSummarizationMiddleware`, wraps deepagents'
summarizer (`deepagents/middleware/summarization.py`, `awrap_model_call` at
`:1458`):

1. **Trigger.** deepagents counts the request once:
   `_count_tokens(messages, system_message, tools)` (`:1498`, recounted at
   `:1508`), then asks `_should_summarize` (`:1509`). Since OPEN-222 the
   trigger list is upstream's `("fraction", 0.85)` OR
   `("tokens", ceiling + 1)` (`summary_cutoff.py:206`). A `tokens` clause
   fires at `total >= threshold` (`langchain/agents/middleware/summarization.py:592-602`).
2. **Cutoff and tail guard.** deepagents picks a cutoff (`:1521`). Rudra
   overrides `_determine_cutoff_index` (`summary_cutoff.py:303-321`): it
   counts the **preserved tail alone** (`_tail_tokens`, `:294-301`, messages
   only) and returns 0 ("can't summarize", `:1522-1524`) if that tail is at
   or over `_trigger_token_threshold()` (`:273-292`), the smallest trigger
   clause, which is now `ceiling + 1`.
3. **Summary call.** Otherwise deepagents makes the summary model call
   (`_acreate_summary`, `:1549`) and builds summary + tail.
4. **Ceiling.** The handler Rudra wraps runs `_enforce_ceiling`
   (`summary_cutoff.py:225-237`). It counts **system + messages + tools**
   (`:236`) and raises `PromptTooLong` if that is over the ceiling.

## How it fails

Steps 2 and 4 measure different things. The tail guard ignores the system
prompt and the tool schemas. The ceiling includes them. So when

    tail < ceiling + 1        (the guard lets the compaction through)
    head + summary + tail > ceiling   (the ceiling refuses the result)

Rudra pays for a summary call and then refuses anyway. Measured with
`probe.py` (reviewer, window 16,384, reserve 4,000, a 5,400-token head):

| request | kept tail | before the fix (`781b782`) | after it (`a68bb3a`) |
|---|---|---|---|
| 13,412, fits after compaction | 2,063 | refused, 0 summary calls | **sent**, 1 summary call |
| 13,662, cannot fit (5,405 + 7,063 > 12,384) | 7,063 | refused, 0 summary calls | refused, **1 wasted summary call** |

The first row is OPEN-222 working. The second is this bug. The outcome is
never wrong, but on a local model a summary call takes seconds to minutes
(the 250-token cap bounds its output, not its prompt).

**Not new in kind.** Above the 0.85 trigger the same mismatch existed before
OPEN-222: the guard compared the tail with 13,926, the ceiling the whole
request with 12,384. OPEN-222 lowered the guard's bar to the ceiling and so
extended the wasted call into the band between the two.

## What has been tried

Nothing beyond the probe. The OPEN-222 tests (`tests/middleware/test_prompt_ceiling.py`)
all send `system_message=None, tools=[]`, so they cannot see this.

## A direction, not a decision

When a ceiling exists, the guard should judge what the ceiling will judge:
refuse the cutoff (return 0) when `head + summary budget + tail > ceiling`,
where `head` is `_count_tokens([], system_message, tools)`. The catch:
`_determine_cutoff_index(messages)` receives only messages. The request is
visible in `awrap_model_call`/`wrap_model_call`, so the head could be counted
there and held for the cutoff call. The summary budget is
`[agent] summary_max_tokens` (default 250). Keep the refusal's NOTICE and
`summaries_refused` counter (`_announce_refusal`, `:323`), so a refusal for
this reason is visible too.

Tests to write first: this table's second row (expect 0 summary calls,
`PromptTooLong`), and its first row as a guard (still sent). Then
`tests/middleware` and `tests/test_context_overflow.py`.

## Replay

    PYTHONPATH="$PWD" PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open235-tail-guard-ignores-the-head-2026-12-27/probe.py

For the "before" column, put the pre-fix file in place, rerun, and restore it:

    git show 781b782:src/rudra/middleware/summary_cutoff.py > src/rudra/middleware/summary_cutoff.py
    # rerun probe.py
    git checkout -- src/rudra/middleware/summary_cutoff.py

`output.txt` holds both runs as recorded on 2026-12-27.
