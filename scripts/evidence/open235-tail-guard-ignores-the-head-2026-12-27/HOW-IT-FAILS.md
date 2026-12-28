# OPEN-235: the tail guard measures the tail, the ceiling measures the whole request

Written 2026-12-27, after checking the OPEN-222 fix (`a68bb3a`). Line
numbers were read at `91a7d3a` and in the installed packages; the `07489d6`
merge into `main` left `src/` unchanged. Re-check them before editing. Third-party paths
below are under `.venv/lib/python3.12/site-packages/` (deepagents 0.7.4,
pinned).

**Where things live.** The code, this folder and the OPEN-235 `TODO.md` row
are all on `main` since the `07489d6` merge (2026-12-27). Fix it on a branch
off `main`.

**Words used here.** *Ceiling*: `max_seq_len − output_reserve`, the largest
request Rudra will send. *Trigger*: the token count at which compaction
starts. *The band*: requests over the ceiling but under the 0.85 trigger,
which OPEN-222 was about. *Head*: the system prompt plus the tool schemas,
which are part of every request and which compaction cannot shed. *Tail*:
the recent messages a compaction keeps verbatim.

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
   fires at `total >= threshold` (`langchain/agents/middleware/summarization.py:594-603`),
   and any clause met returns True (`:621-622`).
2. **Cutoff and tail guard.** deepagents picks a cutoff (`:1521`). Rudra
   overrides `_determine_cutoff_index` (`summary_cutoff.py:303-321`): it
   counts the **preserved tail alone** (`_tail_tokens`, `:294-301`, messages
   only) and returns 0 ("can't summarize", `:1522-1524`) if that tail is at
   or over `_trigger_token_threshold()` (`:273-292`), the smallest trigger
   clause, which is now `ceiling + 1`. The kept tail can be large because a
   cutoff never splits one turn's parallel tool calls from their results
   (langchain's `_find_safe_cutoff_point`, reached from `:684`; the OPEN-203
   docstring at the top of `summary_cutoff.py` explains it). So keeping the
   newest turn can mean keeping all of its results.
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

**Not measured on a live run.** On Vaayu (`max_seq_len` 32,768) the
reviewer's ceiling is 28,768. The derived window is capped at `max_seq_len`,
so the 0.85 trigger is at most 27,852, below the ceiling. There, only the
above-trigger form described next can occur.

**What it looks like in a user's logs** (by code reading):
- In `debug-<id>.jsonl`, a `{"kind": "model_call", "summary": true}` record
  for the role (OPEN-201, `middleware/summary_cap.py:191-194`), with no
  model call of the agent's own after it.
- For the coder: a `context-overflow` NOTICE and
  `usage.json roles.coder.context_overflows` (`loop/engine.py:1258-1259`,
  the only call site).
- For the reviewer: no counter. `review.md` ends with
  `Review incomplete: Assembled prompt for reviewer is N tokens, over the
  M-token ceiling …` (`loop/engine.py:1749-1757`, message text at
  `summary_cutoff.py:133-137`).
- The summary record's `seconds` is what the wasted call cost.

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
visible in `awrap_model_call` and its sync twin `wrap_model_call`
(`summary_cutoff.py:240-261`, deepagents `:1324` and `:1458`; fix both), so
the head could be counted there and held for the cutoff call. The summary budget is
`[agent] summary_max_tokens` (default 250, `config/schema.py:187`). Keep the refusal's NOTICE and
`summaries_refused` counter (`_announce_refusal`, `:323`), so a refusal for
this reason is visible too.

Tests to write first, in `tests/middleware/test_prompt_ceiling.py`, reusing its
`_reviewer` (`:287`) and `_task_prompt` helpers, as `probe.py` does: this
table's second row (expect 0 summary calls and `PromptTooLong`), and its first
row as a guard (still sent). Count summary calls by replacing
`mw._acreate_summary`, as `probe.py` and the OPEN-222 test do. Then run
`tests/middleware` and `tests/test_context_overflow.py`, and all three gates
(CLAUDE.md §8; never `uv run pytest`).

## Replay

    PYTHONPATH="$PWD" PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open235-tail-guard-ignores-the-head-2026-12-27/probe.py

For the "before" column, put the pre-fix file in place, rerun, and restore it:

    git show 781b782:src/rudra/middleware/summary_cutoff.py > src/rudra/middleware/summary_cutoff.py
    PYTHONPATH="$PWD" PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open235-tail-guard-ignores-the-head-2026-12-27/probe.py
    git checkout -- src/rudra/middleware/summary_cutoff.py   # always restore

`output.txt` holds both runs as recorded on 2026-12-27.

## Fixed (2026-12-28, branch `open-235-tail-guard-counts-the-head`)

`TailAwareSummarizationMiddleware._determine_cutoff_index` now also refuses a
cutoff, for a request over the ceiling, when head + a summary message with an
**empty** summary + kept tail is still over the ceiling
(`_cannot_fit`). `awrap_model_call` and `wrap_model_call` hand the request's
system message and tools to the cutoff through the `_REQUEST_HEAD`
ContextVar. The refusal is counted in `summaries_refused` and announced
with a `summary-cutoff` NOTICE that names the request, the ceiling, the head
and the smallest request the cutoff could send.

Two choices differ from the direction above:
- **No summary budget is added.** `[agent] summary_max_tokens` is in model
  tokens and the counter is `count_tokens_approximately`. Adding 250 would
  turn a lower bound into a guess and could refuse a compaction whose real
  summary is short enough to fit, which turns a wasted call into a wrong
  outcome. So a compaction that fails only because of its summary text
  still pays for the call, as before.
- **Never for a request already under the ceiling.** The only way such a
  request reaches the cutoff is deepagents' `ContextOverflowError` fallback,
  and that path clips the kept tail after the cutoff
  (`_aclip_overflow_tail`), so the tail counted at the cutoff is not the
  tail sent. `test_on_the_overflow_path_the_tail_is_not_judged_final` pins
  this; removing the restriction fails it.

After the fix, `probe.py` prints:

    ceiling 12384, 0.85 trigger 13926
      fits after compaction : request 13412 (in the band), head 5405, kept tail 2063 -> summary calls 1, SENT
      cannot fit            : request 13662 (in the band), head 5405, kept tail 7063 -> summary calls 0, PromptTooLong
