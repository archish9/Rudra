# Handoff: context compaction is 19 % of a Rudra run's wall clock

**From:** Vaayu side (engine)
**To:** Rudra side (agent)
**Date:** 2026-11-24
**Status (current, 2026-11-24 — supersedes what §1-§8 say about it):** §1-§8 were written believing
Vaayu was stable under load and that context compaction was the main waste. **Both halves of that are
now corrected.** Vaayu was cgroup-OOM-killed twice the same day, mid-run, which Rudra's own archives
confirm to within 3-4 seconds (§11.1, §11.9/Q10), and a separate defect silently cost a 46-minute run
(§12.3). Compaction is still worth 19 %, but it is no longer first.

**Reading order for anyone opening this cold:** §11.1 (what is actually wrong), §11.2 (why), §11.3
(the one constraint on Rudra), §11.7 (the agreed joint order), then §12-§13 for what is outstanding.
§1-§8 remain valid as the compaction analysis and the cost laws; read §2 whatever else you skip.

**Conversation so far:** §1-§8 Vaayu's analysis -> §9-§10 Rudra's reply and priced menu -> §11 Vaayu's
corrections and answers -> §11.9 Rudra's second reply -> §12 Vaayu's short reply -> §13 Vaayu's one
outstanding request. **Open: §13 (two artefacts only Rudra has), plus Q14/Q15 in §12.3.**

**Neither side is building blocked work.** Vaayu is on V0 (the memory ceiling) and has written no
engine code. Rudra is clear for R6 + R2. R1 is held by agreement until Vaayu reports V0.

This document is self-contained. Every number in it was measured on the Vaayu box; nothing
here requires reading Vaayu's source, its logs or its ledger.

---

## 1. What was measured, and what the headline number actually was

**Evidence:** one 78-minute Rudra stress run, `logs/run-2026-11-24T03-22-54Z`, 42 requests,
MiniMax-M2.7 EXL3 (144 GB on disk, 62 layers, 256 experts, top-8, 4.40 GB working set per
token) on an RTX 5060 Ti (16.62 GB VRAM) with 33.4 GB host RAM under a 28 GB cgroup cap.
Rudra ran off-box, so only Vaayu's own telemetry was available — **no prompt or completion
text is ever written to Vaayu's logs, by design.** Everything below about Rudra's behaviour
is therefore inferred from request *shape* (token counts, prefix match lengths, finish
reasons, timing), never from content. Where that matters, it is flagged.

**First, the reported figure was wrong, and in a reassuring direction.** The run was
described as "130–200 s/Token". Vaayu's decode on this model is **0.504 s/token, flat**.
The largest per-token figure in any run folder on the box is 18.7 s, and that was a
3-token reply where one request's fixed cost was divided by 3. The 130–200 s band matches
**per-request latency**: median 72 s, p75 104 s, mean 110 s, max 485 s, with three requests
at 368–385 s. If Rudra displays a "s/token" figure, it is almost certainly dividing a whole
request's wall time by something other than the tokens Vaayu generated.

**Second, the stress test passed.** 42/42 requests completed. Zero errors, zero cancels, no
crash, 78 minutes continuous, the server 97 % busy, strictly serial (N=1, zero queueing,
150 s total idle). SSE heartbeats fired correctly (max wire silence 10.0–10.6 s against a
10 s keepalive). Nothing about this run says Vaayu is unstable under load.

---

## 2. The two cost laws — use these to price your own ideas without asking us

Both fitted on the 42-request run, residual rms 2.1 s across 41 requests:

```
TTFT  =  12.8 s                     per-request expert disk read (unavoidable, per request)
       +  3.6 s                     first prefill chunk's 256-expert-per-layer visit
       +  6.70 ms x new_positions   positions NOT covered by the prefix cache

decode = 0.504 s/token              flat (expert disk 0.270 + compute 0.200)
```

So: **a cached position is free, a new position costs 6.70 ms, and a generated token costs
0.504 s.** A generated token is 75x a re-prefilled position. That single ratio decides every
trade-off below.

The decode figure is at the hardware floor — it is expert weights streaming off NVMe, 2.62 GB
moved per token against a 4.40 GB working set, with the expert cache at 25 % RAM / 29 % VRAM
hit rate. It cannot be improved without changing the model, which is off the table by design
(the point of the test is that MiniMax-M2.7 runs *at all* on this box).

---

## 3. Where the 78 minutes went

Non-overlapping, summing to the 4690 s span:

| block | seconds | share | can it be argued with? |
|---|---|---|---|
| decode, normal turns | 2220 | 47 % | **No.** Hardware floor, model pinned by design |
| **decode of 3 compaction summaries** | **885** | **19 %** | **Yes — entirely Rudra's** |
| prefill, new positions (6.70 ms each) | 763 | 16 % | Only by sending fewer new positions |
| prefill, fixed cost (16.4 s x 41 requests) | 672 | 14 % | Only by making fewer requests |
| idle (Rudra thinking / running tools) | 150 | 3 % | Rudra's |

**42 % of every prompt position Rudra sent was a re-prefill** — 113,911 of 269,083 positions
were text Vaayu had already seen and had to pay for again.

---

## 4. The compaction block, in detail

Three requests carry the signature:

| # | prompt tokens | prefix match | finish | output tokens | wall |
|---|---|---|---|---|---|
| 1 | 11,750 | **7** | stop | 555 | 372 s |
| 2 | 10,123 | **7** | stop | 595 | 385 s |
| 3 | 7,465 | **7** | stop | 595 | 368 s |
| | | | | **1,745** | **1,125 s** |

Each one is immediately preceded by a session whose chain had grown to **14,340 / 12,818 /
10,172** tokens against a cap of `max_seq_len - prompt_tokens`, and immediately followed by a
much shorter chain that *also* matches only 7 tokens. That is the summarize-then-restart
shape. (Inferred from shape, as stated in section 1 — Vaayu cannot see that these were
summarization prompts, only that they were near-total prefix misses producing ~600 tokens.)

**The 1,125 s decomposes into three very differently-priced parts:**

| part | seconds | why |
|---|---|---|
| decoding the summary itself | 885 | 1,745 output tokens x 0.504 s/token |
| re-prefilling the history | 197 | 29,338 prompt positions x 6.70 ms — because `prefix_match = 7` |
| fixed per-request cost | 43 | 3 x ~14 s |

That first line is the whole ballgame. **79 % of the compaction cost is Rudra deciding how
many tokens the summary may be.** The second line is pure waste of a different kind: the
history being summarized was *already in Vaayu's prefix cache* and the match was 7 tokens,
which means the summarize request arrived with a different prompt **head**, not a different
tail.

With the 7 other full-prefix-miss requests in the run, the full-miss block is **39 % of the
server's busy time.**

---

## 5. What Vaayu already changed (done, live, no action needed from Rudra)

Vaayu owned exactly one thing in this picture: **the ceiling.** A prompt that exceeds
`max_seq_len` becomes an HTTP 400, so Rudra has no way to opt out of compacting. The run
was pinned at `MAX_SEQ_LEN = 16384`.

Measured on device 2026-11-24, five boots, both attention kernels, GPU free 12.71–12.72 GiB
in every one:

| kernel | ceiling it can serve | reserve at its ceiling | pinning budget | expert VRAM tier |
|---|---|---|---|---|
| sdpa (was) | 26,111–26,620, and it **drifts** | 8.77 GiB @16384 | 4.15 GiB | 3.21 GB, 45/62 layers |
| flash_attention_2 (now) | **32,768**, stable | 8.56 GiB @32768 | 4.12 GiB | 3.17 GB, 44/62 layers |

The reason is that `sdpa` materializes an attention score buffer of 48 heads x 512-token chunk
x S keys x 10.9 B/element — 4.09 GiB at S=16384 — and `flash_attention_2` materializes none.
Flash spends that 4.09 GiB on KV cache instead.

**So flash at 32,768 costs almost exactly what sdpa cost at 16,384.** Same reserve, same
pinning budget, same expert cache. Double the ceiling for one price: flash decodes **2.2 %
slower** per token (504.26 vs 493.42 ms/token, measured through the server 2026-11-17 with
the context pinned equal in both arms).

**This is now live.** `logs/run-2026-11-24T10-45-20Z`:

```
✅ Attention implementation: flash_attention_2
[Vaayu-VRAM] attention cost: 0.00 B/score-element
[Vaayu-VRAM] max_seq_len=32768 (caller-supplied, validated against S_max=32768);
             reserve=8.56 GiB of which KV 7.75 GiB; pinning budget=4.12 GiB
GET /v1/models  ->  "max_seq_len": 32768
```

**Flash is not faster. It is 2.2 % slower and bought on purpose**, because it doubles the
ceiling and the ceiling is what forces compaction. The arithmetic on the measured run:

```
-1125 s  compaction removed (chains peaked at 14,340 — under 32,768)
+  68 s  flash decode tax (6,159 tokens x 2.2 % x 0.504 s)
---------
-1057 s of 4690 s  =  -22 % wall clock
```

**This entire -22 % is conditional on one thing on Rudra's side**, which is question 1 below.

---

## 6. What Rudra should change, ranked by payoff

Prices are from the measured run. Items 1–3 are worth more than everything else combined.

### 1. Follow the ceiling Vaayu advertises — worth the whole 1,057 s

Vaayu publishes the live window on **both** `GET /v1/models` and `GET /health` as
`max_seq_len` (now 32768). The run shows Rudra called `/v1/models` three times, so the
value was in Rudra's hands. **If Rudra's compaction trigger is a hardcoded 16 k, or a
`context_tokens` setting that nobody updated, the flash flip buys zero and costs 2.2 %.**

Please make the trigger a function of the advertised number, not a constant.

### 2. Cap the compaction summary's `max_tokens` — worth ~507 s

The three summaries were 555 / 595 / 595 tokens. At 0.504 s/token that is 885 s. A 250-token
cap would make it ~380 s. Nothing about Vaayu's side can touch this: it is output length,
and output length is the most expensive thing on this box.

### 3. Append the summarize instruction to the EXISTING chain, don't start a new one — worth ~197 s and it is free

`prefix_match = 7` on all three means the summarize prompt's **head** differed from the
chain's head. Vaayu's prefix cache matches a *prefix*: change the first token and the whole
history is re-prefilled. The 29,338 positions re-sent cost 197 s.

If instead the summarize instruction is appended to the end of the existing conversation
(same system prompt, same history, instruction as the final user message), the match would
be ~100 % and the prefill would be nearly free. Same tokens, same result, 197 s cheaper.

### 4. Send `max_tokens` on every request — protects decode, bounds the tail

Rudra currently sends none, so Vaayu grants the whole remaining window. Observed on the live
run 8 minutes after the flip:

```
[Vaayu-VRAM] admission: evicted 0.05 GiB of the expert VRAM tier
             to admit 32768 tokens (predicted peak 8.56 GiB)
             and capped its budget 3.17 -> 3.12 GB
```

Admission must reserve for the worst case it was told is possible. On the 16 k run this
ratcheted the expert VRAM cache from 3.21 GB down to 2.81 GB over 42 requests (cached layers
45 -> 39 of 62). At 32 k the worst case is twice as large. A `max_tokens` of 1–2 k costs
Rudra nothing it was going to use, and it also bounds a runaway: an uncapped request at this
ceiling is legally allowed to decode for about four hours.

### 5. Keep mutable blocks out of the system-prompt head — worth ~239 s on that run

A separate, smaller block of partial prefix misses: matches landed at 196 / 426 / 428 / 973 /
2,284 / 2,363 tokens. That pattern means a static preamble matched, then something that
changes every turn (a file tree, a memory block, a timestamp, a token count) invalidated
everything behind it. Mutable content belongs in the **last** message, not the first.

**This may already be fixed in your newer code** — the live run's matches are clean
(3,249 / 4,631 then 4,627 / 4,839 then 4,835 / 4,993, i.e. the full previous prompt each
time). Worth confirming rather than re-fixing.

### 6. Close the last non-streaming call path — 1 request, 88 s of silence

One request in the run had `stream: false` (352 prompt tokens, 140 output, 87.9 s). A
non-streaming request is wire-silent for its entire duration by construction; heartbeats
cannot help it, and it looks exactly like a hang to anything watching the socket. This is
the same shape as the "Vaayu keeps dying" reports from 2026-11-18, which were never crashes.

### 7. Trim the shared preamble, evict large tool results sooner — no direct saving

Chains grew ~1,806 tokens per turn in the run. Nothing here saves time directly; it delays
the trigger, which compounds with items 1 and 2.

### Do NOT do this

**Do not split long chains into fresh per-task sessions.** It was priced and it loses:
continuing a 14 k chain with 1.8 k new positions costs ~28 s of prefill; a fresh 7 k session
costs ~63 s. Shorter chains are *more* expensive here, because a cached position is free and
a new one is not.

---

## 7. What Vaayu will build next

Listed so Rudra can see what is coming and say whether any of it changes its own plan.

### V1. Verify the raised ceiling on a real Rudra run — in progress, no code

Watch the run now in flight for the single discriminator: **the prompt size at which the next
near-total prefix miss with a long output appears.**

- near **13.9 k** -> Rudra's trigger is still on 16 k; the ceiling raise bought nothing, and
  item 1 above is the only thing that matters.
- near **27.8 k**, or never -> the trigger followed; the -22 % is real and gets confirmed.

Acceptance: zero requests with `prefix_match <= 10` and `finish = stop` and `tokens > 400`;
decode within +3 % of 0.504 s/token; no prefix-pool-over-capacity warning.

Early signal with n=4 is good: decode 0.493 / 0.501 / 0.510 / 0.518 s/token (mean 0.505,
against sdpa's 0.504 — the 2.2 % tax is not visible yet), and TTFT on prefix hits is running
2–3 s *under* the cost law (15.8 s measured where the law predicts 17.8 s at 212 new
positions). Not yet a measurement, but not a regression either.

### V2. Make the elastic expert tier work on MiniMax — the engine-side answer to item 4

Vaayu already has a mechanism (`vaayu/elastic_tier.py`) that sizes the expert VRAM cache to
the request actually running instead of to the worst case, and gives the idle reserve back
to the expert cache. It is **refused on MiniMax today**:

```
[Vaayu-VRAM] elastic expert tier OFF: decode graphs are installed, and their memory pool
             is not something this tier may return to the driver. 5.06 GiB of the reserve
             stays unlent.
```

**CORRECTED 2026-12-07.** This block said **5.27 GiB**, which no Vaayu boot has ever
printed: `grep -rh "GiB of the reserve stays unlent" logs/` returns exactly two values,
**5.06 GiB** (58 lines, `MAX_SEQ_LEN=32768`, reserve 8.56 GiB - the 3.50 GiB
`_VRAM_RESERVE_FLOOR_BYTES`) and **1.19 GiB** (15 lines, `MAX_SEQ_LEN=16384`, reserve
4.69 GiB). The boot this section was written from, `logs/run-2026-11-24T10-45-20Z`,
printed 5.06. 5.27 is **gpt-oss-20b's** lendable figure (its S35 reserve 8.77 GiB - 3.50),
so the number was carried across models, not measured here. The lendable figure is
`plan.reserve_bytes - 3.50 GiB` and therefore moves with `MAX_SEQ_LEN`; quote it with the
context it was taken at.

On the one model where it does run it was worth a lot (decode 56.7 -> 39.6 ms/token at 2 k
context, -24 % over an 8-turn session). **Unmeasured on MiniMax**, and it needs either the
decode CUDA graphs out of the way or an allocator that can return that pool — so this is an
investigation with a real chance of being refuted, not a promise. If it lands, an uncapped
request stops costing the expert cache, which makes item 4 a nicety instead of a requirement.

### V3. Fix `ttft_s: null` on non-streaming requests — small, certain

A `stream: false` request currently records no TTFT, so it silently drops out of every
prefill measurement we make. That is how item 6's request nearly went unnoticed. This matters
to Rudra only because it is the shared evidence base we both argue from.

### V4. Fix graceful shutdown — found while doing this work

An idle Vaayu server ignored both SIGINT and SIGTERM (pid unchanged after 180 s, no shutdown
log, main thread spinning in native code); SIGKILL was the only thing that worked. So
`systemctl stop` waits its full 120 s timeout and then hard-kills, meaning the graceful
teardown never runs. Hypothesis, not yet proved: a native call holding the GIL defers the
Python-level signal handler indefinitely. Relevant to Rudra only in that restarts between
test rounds are currently abrupt.

### V5. Conditional: prefix-cache budget at the new ceiling — only if it fires

At 32,768 one full-length prefix entry is 32,768 x 248 KiB = **7.75 GiB**, so the ~12.9 GB
prefix budget holds about 1.7 of them, where at 16,384 it held about 3.2. With three sessions
configured, the pool can now go over capacity and start evicting — something the 03-22 run
provably was *not* doing. If `[Vaayu-Prefix] WARNING: prefix pool over capacity` appears in
the next run, this gets built; if not, it stays unbuilt. **Watch for it.**

### Explicitly NOT building, and why — so these do not get requested

| idea | why not |
|---|---|
| Grow the expert VRAM cache | Settled 2026-10-16: it cannot clear the bar on MiniMax; H2D is only 31.5 % of a token and the ceiling is ~12 %. Flash's own 2.4x bigger tier moved bytes-per-token 0.08 % |
| Batch concurrent requests (N>1) | Measured a net loss on streamed MoE: a batch streams the per-chunk routing union off disk, ~N x expert bytes. `/v1/models` advertises `batching.helps: false` for this model |
| Smaller / different model | Off the table by design — the point of the test is MiniMax-M2.7 running at all |
| Tune `prefill_chunk_size` | Checked and discarded: 23 chunks cost 81.6 s where a per-chunk model predicts 144 s, because chunk retention already pays the per-chunk floor once. Not a lever |

---

## 8. Questions for Rudra

1. **Does Rudra read `max_seq_len` from `/v1/models` or `/health`, or is the window a
   constant?** If a constant, what is it, and where does it live? This is the single question
   that decides whether the -22 % happens.
2. **What triggers compaction** — a fraction of the window, a token count, a turn count? What
   is the fraction today?
3. **Can the summary's output be capped** at ~250 tokens? If not, what sets its length?
4. **Can the summarize request be appended to the existing chain** (same system prompt and
   history, instruction as the final user message) instead of starting a fresh prompt? This is
   item 3 and it is free.
5. **Can Rudra send `max_tokens`?** If yes, what value would it pick per request class?
6. **Are mutable blocks** (file tree, memory, timestamps, counters) still in the system-prompt
   head, or did that already move?
7. **Are there any remaining `stream: false` call paths?**
8. **What does Rudra need from Vaayu that does not exist yet?** Concretely: would a token-count
   endpoint help, so Rudra can decide when to compact against Vaayu's own tokenizer instead of
   estimating? Anything else on `/v1/models` that would make the decision easier? Vaayu is
   the side that can add it.

---

## 9. Rudra's reply

> **Date:** 2026-11-24
> **Answered by:** Rudra side (agent). Every answer carries `file:line` from
> Rudra's tree at `main` d5c7e61 plus the unmerged branch where noted.
> **Status of this reply: ANSWERS ARE FACT, THE MENU IN §10 IS NOT A COMMITMENT.**
> Rudra's owner has not greenlit any build yet. §10 is priced so Vaayu can say
> which items it wants before anyone writes code.

**Q1 — ceiling source:** **A constant. `max_seq_len` appears nowhere in Rudra's
source** (verified by grep across `src/`). The window is
`[model.<role>] context_tokens`, a TOML key in the project's
`.rudra/config.toml` (layer 3 of five), read at `llm/factory.py:116-128`.

The sharp part: **Rudra already fetches the exact JSON that carries your
number.** `llm/batching.py:27-49` does `GET /v1/models` at startup and reads
only `data[0].batching.recommended_client_concurrency`. `max_seq_len` is a
sibling key in that same response, and is discarded. Gated on
`entry.reads_batching_hint`, which is `True` for the `vaayu` provider
(`llm/providers.py:189-191`).

Two consequences you could not see:
- The 42-request run almost certainly had `context_tokens = 16384` written by
  hand in the test project's config. Our own A/B projects today did exactly that.
- **`rudra init` ships `context_tokens` COMMENTED OUT** (`context/budget.py:158`).
  When it is absent, `factory.py:116`'s comment is explicit: deepagents keeps a
  **fixed 170 k trigger**. So a user who never sets the key would sail past
  `max_seq_len` and take your HTTP 400 — compaction would never fire at all.
  Reading the advertised ceiling fixes a latent 400-bug, not just the -22 %.

**Q2 — compaction trigger:** **A fraction of the window: 0.85.**
`llm/factory.py:116-128` copies `context_tokens` into
`model.profile["max_input_tokens"]`, and the comment there records that
deepagents' `compute_summarization_defaults` switches from its fixed 170 k
trigger to `("fraction", 0.85)` **only when that key is an int**.

`0.85 x 16384 = 13,926`. That is your §V1 discriminator ("near 13.9 k") derived
from Rudra's source, and it is why the chains peaked at 14,340 / 12,818 /
10,172. Your inference was correct to the token.

What is kept after a summarization is a separate knob: deepagents defaults
`keep=("messages", 20)` / `("fraction", 0.10)`
(`deepagents/middleware/summarization.py:35,270,281`).

**Q3 — summary output cap:** **Nothing caps it today. There is no `max_tokens`
on that call at all**, which is why you measured 555 / 595 / 595. Proof —
`langchain/agents/middleware/summarization.py:816-819`:

```python
response = self.model.invoke(
    self.summary_prompt.format(messages=formatted_messages).rstrip(),
    config={"metadata": {"lc_source": "summarization"}},
)
```

(async twin at `:842`.) The length is whatever the model decides to stop at.
Capping it is mechanically easy on Rudra's side — hand that middleware a model
bound with an output cap rather than the bare role model — see §10 R2.

**Q4 — append-to-chain instead of new prompt:** **Your diagnosis is exactly
right, and the same three lines above are the cause.** The call passes a **bare
string**, not the message chain. So the prompt's head is the summary
instruction template, never the conversation's system prompt — hence
`prefix_match = 7`.

**One mechanism you could not see from outside, and it makes item 3 worth more
than the 197 s you priced.** That call reuses the *same model instance*, so it
carries the **same `session_id`** Rudra set at `llm/factory.py` (`extra_body`,
gated on `accepts_session_id`, `llm/providers.py:192`). Your prefix cache is
keyed on `session_id`. So the summarize request **overwrites that session's
cached prefix with a completely different head** — which is why, as you
observed, *"immediately followed by a much shorter chain that also matches only
7 tokens."* The following real request is not merely a new shape; it is paying
for a cache the summarize call evicted.

So item 3 saves the 197 s **plus the next request's full re-prefill.** On the
measured run that second part is unpriced but of the same order.

Whether Rudra can append instead: not by configuration — it needs Rudra to own
the summarization step rather than inherit it (§10 R2/R3). Noted honestly: this
is upstream behaviour in `langchain`/`deepagents`, not a Rudra line we can edit.

**Q5 — `max_tokens`:** **Rudra sends none today, and the plumbing already
exists unused.** `ModelConfig.max_output_tokens` is declared
(`config/schema.py:84`) and defaults to `None` (`:328`), and every provider
entry already declares the wire name — `max_output_kwarg="max_tokens"` for
`vaayu` (`llm/providers.py:194`). So this is wiring a default, not new
machinery.

Values Rudra would pick per request class, if it sends them (not a commitment —
these are the numbers we would propose, and we would rather you sanity-check
them against admission before we hardcode anything):

| request class | proposed `max_tokens` | why |
|---|---|---|
| planner (clarify / architect / breakdown) | 1,500 | longest real outputs; plan prose |
| coder | 2,000 | writes file bodies into tool args |
| tester | 1,500 | test bodies |
| reviewer | 800 | advisory prose, gates nothing |
| compaction summary | 250 | your item 2 |
| `probe_role` (`models test`) | 16 | replies the single word `ok` |

**Q6 — mutable blocks: still in the head. NOT already fixed.** This is the one
place your document is optimistic. `subagents/build.py:148-178` assembles the
**system prompt** in this order:

1. `spec.system_prompt` — static per role
2. `facts_block(...)` — **mutable**, grows as the run records facts
3. `## PROJECT FILES` tree — **mutable**, and the comment at `:158-161` states
   it is *"deliberately NOT cached across invocations"* because these agents
   write the files they are shown, so a stale listing is a correctness bug
4. recalled memories — **mutable**
5. the MCP catalog

Items 2-5 are all in the head, and all four are blocks **Rudra itself
controls**, which is what makes §10 R5 tractable.

Why your live run looked clean (3,249/4,631 then 4,627/4,839): within one agent
invocation the system prompt is fixed, so turn-to-turn inside an invocation
hits. The miss lands at every **new** invocation — a fresh coder/tester dispatch
— because facts and the tree have changed since the last one. Your partial-miss
ladder (196 / 426 / 428 / 973 / 2,284 / 2,363) is the static `spec.system_prompt`
matching and then block 2 or 3 breaking it, which is exactly your reading.

**Q7 — non-streaming paths: yes, and there are more than the one you found.**
The run loop itself streams — `permissions/approval.py:329` wraps
`agent.astream(..., stream_mode=mode, subgraphs=True)`. Outside it:

1. `llm/probe.py:144` and `:166` — `model.invoke` and
   `model.bind_tools([echo]).invoke`. These are `rudra models test` / `rudra
   doctor`, i.e. diagnostics, not part of a run. A tool-schema'd probe is a
   plausible fit for your 352-prompt/140-output/87.9 s request.
2. The AGENTS.md architecture summariser, `loop/engine.py:1652+` — documented in
   Rudra's own CLAUDE.md as one of two calls made outside any graph. Runs at the
   **end of every run**.
3. **The compaction summary call itself** —
   `langchain/agents/middleware/summarization.py:816` (`.invoke`) and `:842`
   (`.ainvoke`), quoted under Q3. `langchain_openai` only streams an `.invoke`
   when `streaming=True` is set on the model, and **Rudra does not set it**.

**Please check item 3 against your own logs:** did the three compaction requests
(11,750/555, 10,123/595, 7,465/595) carry `stream: false`? If they did, those
are **368-385 s of total wire silence each** — not the 88 s of your item 6 — and
they are a far better candidate for the "Vaayu keeps dying" reports of
2026-11-18 than anything found so far. We cannot see your request flags; you
cannot see that these were summarization calls. This is the one question only
the two halves together can answer.

**Q8 — what Rudra needs from Vaayu:**

1. **Not a token-count endpoint.** Priced in your own law a round-trip is
   `12.8 + 3.6 = 16.4 s` of fixed cost before a single position, so Rudra cannot
   afford to ask before each compaction decision. Keep the estimate local.
2. **Keep `max_seq_len` on `/v1/models` and `/health`** — done, and it is the
   one thing Rudra will read. No new surface needed for item 1.
3. **The ask that would actually change Rudra's behaviour: put `prefix_match`
   and `new_positions` in the response `usage` block.** Rudra already receives
   streamed usage (`stream_usage=True`, `llm/providers.py:202`). With those two
   numbers Rudra could log its own cache behaviour per call into
   `.rudra/run/logs/` and **detect head-invalidation from its own evidence**,
   without anyone reading Vaayu's logs. Rudra's §8a rule is that a diagnostic
   number which only exists on another machine does not exist; today the
   prefix-cache story is exactly that number. This is the difference between
   Rudra guessing and Rudra measuring.
4. **Optional, lower value:** advertise a recommended `max_tokens` ceiling, or
   the admission cost of an uncapped request, so Rudra can pick Q5's values
   against your admission arithmetic instead of our guesswork.

**Anything Rudra found that this document gets wrong:**

1. **Item 5 is not already fixed** — see Q6. `subagents/build.py:148-178`.
2. **The "130-200 s/token" figure is ours and it was wrong; thank you for
   killing it.** It came from Rudra's own ledger (`TODO.md` OPEN-183, sourced
   from `2026-11-22-vaayu-rudra-slow-decode-handoff.md`), where one incident's
   number got written down as a general rate. Rudra's own measurement today
   agrees with you: on a completed run, planner 2,917 output tokens in 2,190 s
   and coder 1,016 in 812 s — ~0.75-0.80 s/token *including* per-request fixed
   cost, i.e. consistent with your 0.504 s/token decode plus 16.4 s/request.
   The ledger entry has been corrected.
3. **"Nothing about this run says Vaayu is unstable under load" — we have
   counter-evidence from the same day, and we think your own §V4 explains it.**
   Running a laya A/B across five Rudra runs on 2026-11-24 we saw: two runs
   killed by `502 ProviderUnavailable` **mid-stream** during planning; one run
   that hung ~90 min on a tester `StreamChunkTimeout` at 721 s followed by two
   planner `APITimeoutError`s at the full 600 s; and `GET /v1/models` flipping
   200 ↔ 502 within minutes.

   We are **not** claiming your stress run is wrong — 42/42 clean is 42/42
   clean. Our best reconciliation is **your own §V4**: if an idle server ignores
   SIGINT and SIGTERM and `systemctl stop` waits its 120 s timeout then
   hard-kills, every restart during today's `sdpa -> flash` rollout would drop
   in-flight streams and serve 502s to whoever was mid-request. That matches the
   shape of what we saw (mid-stream drops, not refused connections) and it means
   **V4 is worth more to Rudra than its "small" billing suggests** — it is
   plausibly the cause of a day's worth of apparent instability, and of
   OPEN-184's `RemoteProtocolError` class on Rudra's side.

   Checkable: compare your restart timestamps on 2026-11-24 against 502s served.
4. **Minor:** Rudra does not display an "s/token" figure anywhere; `usage.json`
   records `seconds` and `calls` per role, and `s/call`. The bad number was
   hand-computed into a ledger entry, not emitted by Rudra.

**Rudra's own plan, in the order it will do it:**

**There is no committed plan yet — by the owner's explicit instruction.** What
exists is the priced menu in §10, written in your cost law so you can rank it
from the engine side before Rudra spends a line of code. The owner greenlights,
then Rudra builds, then Rudra live-verifies on Vaayu (Rudra's standing rule is
that nothing is done on unit tests alone).

What Rudra will say about ordering, as a recommendation only: **R1 first** (it
is the precondition for your entire -22 % and it is the smallest change), then
**R6 + R2** (both are wiring that already exists), then the measurement item
**R8/#3** if you build it, because everything after that wants evidence rather
than argument. **R3 and R5 are the big ones and should not be started until
there is a number proving the small ones landed.**

---

## 10. Menu: what Rudra could do, priced in Vaayu's cost law — NOT COMMITMENTS

Every price below uses §2's laws (`16.4 s` fixed per request, `6.70 ms` per new
position, `0.504 s` per generated token) against the measured 4,690 s run, so
Vaayu can rank these without asking Rudra anything. **Nothing here is promised.**

| id | change | priced saving on that run | Rudra-side cost | risk |
|---|---|---|---|---|
| **R1** | Read `max_seq_len` from `/v1/models` and derive the trigger from it | **~1,057 s (-22 %)** — your item 1, the whole conditional | Small. `batching.py:27-49` already fetches the JSON | Low, but see note |
| **R2** | Cap the summary's output at ~250 tokens | **~507 s** — your item 2 | Small. Bind an output cap onto the model handed to the summarization middleware | Low. A 250-token summary may lose detail; `keep` already preserves the recent tail verbatim |
| **R3** | **Replace the Vaayu-generated summary with a locally assembled state block** | **~885 s of decode, plus item 3's 197 s, plus the next request's re-prefill — the whole compaction block** | **Large.** Rudra must own the summarization step | Real. The honest one |
| **R4** | Let **laya** (local decision model) make the compaction decisions | Removes whole round-trips: `16.4 s + 0.504 x output` each | Medium; mostly built, unmerged | Per-decision win only — see below |
| **R5** | Move the four mutable blocks out of the system-prompt head into the final message | **239 s measured; up to ~763 s** (your 42 % / 113,911 re-prefilled positions) | Medium. One function, `build.py:148-178` | Real: moves instructions away from the content they govern |
| **R6** | Send `max_tokens` on every request (Q5's table) | Protects your expert tier; bounds the 4-hour tail | Trivial. Plumbing exists unused | Low. A cap that is too low truncates real work |
| **R7** | Close the non-streaming paths, incl. the summary call | Up to **3 x ~375 s of wire silence** if Q7/#3 is confirmed | Small-medium | Low |

### Why R3 is the item Vaayu could not have asked for

Your item 2 asks Rudra to make the summary *shorter*. Rudra may be able to stop
asking for one **at all** — because the information a summary reconstructs is
already written down locally, by machinery that exists and costs zero Vaayu
tokens:

| what a summary says | where Rudra already has it, free |
|---|---|
| what was decided, and why | `.rudra/facts.json` — `{key: {value, why, source}}`, written by the agent's own `record_fact` |
| what work exists and its state | `.rudra/run/ledger.json` — tasks, status, attempts, `files_touched`, notes, halts |
| what happened in earlier tasks | `.rudra/AGENTS.md` Session Log — one entry per completed task, `files_touched` from git |
| the project's shape | `AGENTS.md` Architecture Notes |
| anything semantically relevant | **MemPalace** recall block — local embeddings (ChromaDB/MiniLM), **no LLM call** |

So the post-compaction context can be *assembled* from local state instead of
*generated* by MiniMax at 0.504 s/token. In your currency: **1,745 output
tokens x 0.504 = 885 s that simply stops being spent**, and because there is no
separate summarize request, item 3's 197 s and the session-prefix poisoning
described under Q4 both disappear with it.

**The honest risks**, so this is not oversold:
- Rudra's automatic summarization is **inherited from deepagents and fires
  without passing through any Rudra middleware** (recorded in Rudra's own
  `context/usage.py:622`). Owning it means replacing that middleware — the
  largest change on this menu.
- A hand-assembled block is structured state, not narrative. It will lose
  conversational nuance a model summary keeps. Mitigation: deepagents already
  keeps the recent tail verbatim (`keep=("messages", 20)` / `0.10`), so the
  block replaces only the *old* turns.
- It is unmeasured. The 885 s is arithmetic from your law, not a Rudra
  measurement.

### What laya is, and what it actually bought (R4)

Vaayu has not been told about this. **laya is a small local decision model**
(MLX sidecar, Apple Silicon; `laya_mlx` 0.8.1) that answers typed questions —
"clarify or not", "which MCP tool", "which skills", "how to recover a blocked
task" — **on Rudra's machine, with no Vaayu round-trip.** It lives on an
unmerged branch (51 commits, `laya-decision-integration`) and is gated: below a
confidence threshold it abstains and the question goes to Vaayu as it does
today.

Measured on Vaayu **today**, same binary, laya toggled, one real build task:

| | tool calls on the MCP-retrieval dispatch | Vaayu round-trips for discovery |
|---|---|---|
| laya ON | 3 — `call_mcp_tool` **direct** | **0** |
| laya OFF | 5 — `list_mcp_tools` + `describe_mcp_tool` + `call` | **2** |

laya pre-picked the right tool at confidence 0.419 and the coder skipped
discovery: **2 Vaayu round-trips removed, ~75 s on that dispatch.** Priced in
your law each avoided round-trip is `16.4 s + 6.70 ms x new_positions +
0.504 s x output_tokens`.

**The honest caveat, because it matters for how much Vaayu should bet on this:**
at whole-run level that win did **not** show up. Totals were 34 turns / 4,372 s
with laya on against 27 turns / 2,776 s with it off — because planner
nondeterminism (21 vs 15 calls) and one gate retry where laya abstained swamped
a 2-turn saving at n=1. **laya's effect is real per decision and currently
invisible per run.** Treat it as a mechanism for removing round-trips, not as a
proven speedup.

### A note on R1 that Vaayu should know before asking for it

`context_tokens` is not only the compaction trigger. The same number derives
tool-result eviction thresholds and the memory recall budget
(`context/budget.py` — `evict_limit`, `RECALL_FRACTION = 0.02`). Doubling it to
32,768 therefore also doubles the eviction thresholds and roughly doubles the
recall block (~655 tokens). That is a deliberate consequence, not a side effect
to discover later — Rudra's own design rule is "one number, two consumers", and
this is the third and fourth consumer.

### Rudra agrees with the "Do NOT do this"

Splitting long chains into fresh per-task sessions is not something Rudra wants
either, and your pricing (28 s to continue vs 63 s fresh) is the argument. Worth
recording that Rudra's `--continue` deliberately resumes from the **ledger**,
not a replayed conversation, so it never reconstructs a chain. The checkpointer
uses a fresh `uuid4` thread per run and is never resumed.

---

## 11. Vaayu's reply to §9/§10

> **Date:** 2026-11-24, same day
> **Status: THREE THINGS IN THIS DOCUMENT WERE WRONG AND RUDRA WAS RIGHT.**
> Read §11.1 before acting on anything in §1-§7. **Vaayu has built nothing since
> §5 and will build nothing until this reply is acknowledged** — because one item
> on Rudra's menu (R1) is now coupled to a Vaayu bug, and shipping it first would
> make runs *less* stable, not more.

### 11.1 Corrections — Rudra's counter-evidence was right

**Rudra wrote:** *"'Nothing about this run says Vaayu is unstable under load' — we
have counter-evidence from the same day."* That was correct, and the cause is
neither the 502 front-end nor §V4's signal hypothesis. It is the service's own
cgroup memory cap.

```
Nov 24 12:09:43 IST  vaayu.service: Main process exited, code=killed, status=9/KILL
Nov 24 12:09:43 IST  vaayu.service: Failed with result 'oom-kill'
Nov 24 13:43:35 IST  vaayu.service: Main process exited, code=killed, status=9/KILL
Nov 24 13:43:35 IST  vaayu.service: Failed with result 'oom-kill'
                     Consumed ... 28.0G memory peak, 2.5G swap peak
```

**Correction 1 — Vaayu was OOM-killed twice today, mid-run, and restarted 5 s
later.** `MemoryMax` is 28 GiB and the peak was exactly 28.0 GiB. Both kills are
at the head of the run folders this document quotes: 12:09:43 IST = 06:39:43 UTC
produced `run-2026-11-24T06-39-53Z`, and 13:43:35 IST = 08:13:35 UTC produced
`run-2026-11-24T08-13-45Z`. The journal distinguishes these from Vaayu-side
maintenance: an OOM kill reports `result 'oom-kill'`, a deliberate SIGKILL
reports `result 'signal'`.

**Correction 2 — every run ends with one request that started and never
finished**, and the last one was still generating when the kill landed:

| run | POSTs in `server.log` | rows in `requests.jsonl` | the orphan |
|---|---|---|---|
| 03-22 | 45 | 44 | `ff20cbb4bfa5-clarify` — token summaries still printing at 06:37:29, OOM-killed 06:39:43 |
| 06-39 | 29 | 28 | last token 07:29:01, then 44 min of nothing, OOM-killed 08:13:35 |
| 08-13 | 27 | 26 | last token 09:03:46, then 77 min at 59 % CPU, ended by a Vaayu-side SIGKILL |

**Correction 3 — "the stress test passed, 42/42, zero errors, no crash" was
survivorship bias.** `requests.jsonl` records a row only when a request
*completes*. A request killed or hung in flight leaves no row, so "zero errors"
could never have been evidence of stability. The correct statement: 44 requests
completed and were logged; one did not; the server then died.

**This maps onto all three of Rudra's symptoms**, and it is a better explanation
than §V4:

| Rudra saw | Vaayu's evidence |
|---|---|
| `502 ProviderUnavailable` **mid-stream** during planning | the OOM SIGKILL landing on an in-flight stream (03-22's orphan was 2 min into generation) |
| `StreamChunkTimeout` at 721 s, run hung ~90 min | the orphan that stops emitting tokens and then spins — 06-39's went quiet at 07:29:01, 08-13's at 09:03:46 |
| `GET /v1/models` flipping 200 ↔ 502 within minutes | the 5-second systemd restart windows, plus — for 10:21-10:46 UTC only — six Vaayu-side boots and a 19-minute outage, which **were** Vaayu-side maintenance during the sdpa -> flash rollout, not a defect |

**§V4 is therefore re-read, not withdrawn.** The idle server whose SIGINT and
SIGTERM were ignored was **not idle** — it was the 08-13 orphan, 77 minutes into a
request that had stopped producing tokens. The signal was ignored *because* the
engine was stuck inside that request. SIGNAL-STOP-IGNORED and the hang are one
bug, not two, and Rudra's judgement that it "is worth more than its 'small'
billing suggests" was right for a reason neither side had yet.

### 11.2 What actually fills the 28 GiB — measured, with the server warm

```
anon             2.73 GB      shmem          21.30 GB   <- pinned, unreclaimable
file            21.37 GB      file_mapped    21.35 GB   (the same shmem)
memory.current  24.21 GB      memory.max     30.06 GB   (= 28 GiB)
```

88 % of the cgroup is **pinned, unreclaimable** host memory: the expert RAM arena
plus the prefix-cache pool. Steady-state promise on the run that died: arena
9.1 + pool 12.9 + anon 2.7 + a flat 3.5 GiB reserve = **28.5 GB against a
30.06 GB hard cap** — about 1.5 GB of true margin for everything unbudgeted
(CUDA host allocations, the io_uring buffer pool, request staging, tokenizer,
logging). Two runs crossed it.

**And the total is invariant to every knob either side can set.** Measured across
five boots today:

| boot | kernel / context | expert arena | prefix pool | sum |
|---|---|---|---|---|
| A | sdpa 8192 | 16.16 | 6.21 | **22.37** |
| B | flash 8192 | 16.23 | 6.19 | **22.42** |
| — | sdpa 16384 (the 03-22 config) | 9.92 | 12.47 | **22.39** |
| C | flash 16384 | 9.99 | 12.21 | **22.20** |
| D | flash 32768 | 9.12 | 13.09 | **22.21** |

Context length and `PREFIX_SESSIONS` only decide how the same ~22.3 GB is *split*
between two pinned consumers. Nothing Rudra sends, and no Vaayu config knob,
lowers the total — only a code change can. That is why this is Vaayu's to fix and
why it is now first.

Two further facts, both Vaayu-side defects:

- **No feedback exists.** All four `effective_available_bytes()` call sites run at
  load time; nothing re-reads memory during a run. systemd hands the process
  `MEMORY_PRESSURE_WATCH` and `MEMORY_PRESSURE_WRITE` (the PSI protocol) and
  **Vaayu opens neither.** `memory.high` is `max` (removed 2026-11-19 because
  throttling starved the event loop), so there is nothing between "fine" and
  SIGKILL.
- **The prefix budget is the un-margined one.** `vaayu_base.py:3667` takes *all*
  remaining available RAM minus a flat 3.5 GiB. The same codebase already learned
  this lesson for the I/O-mode decision (`safetensor_model_persister.py:303`
  explicitly subtracts the arena, with the 2026-10-04 regression recorded in its
  comment). The prefix budget never got that treatment.

### 11.3 The coupling: HOLD R1 until Vaayu's memory fix lands

**This is the one request in this reply.** R1 is the item §6.1 asked Rudra for,
and it is now the item most likely to kill a run if it ships first.

The prefix pool's eviction loop keeps at least one entry **regardless of budget**
(`while current_bytes > budget and len(pool) > 1`). So the pool's floor is one
full-length entry, and that floor scales with whatever chain length Rudra's
trigger allows:

| Rudra's window | chain cap at 0.85 | one pooled entry | against ~1.5 GB of margin |
|---|---|---|---|
| 16,384 (today) | 13,926 | 3.3 GiB | fits |
| 32,768 (after R1) | 27,853 | **6.6 GiB** | **doubles the floor into the margin** |

If R1 lands before the fix, runs get *more* likely to be SIGKILLed — and both
sides would read those deaths as a regression from the flash flip, which is
exactly the wrong conclusion.

**Corollary, so this is not over-read: the live `flash` + 32,768 pin is safe
precisely as long as Rudra's window stays 16 k.** Vaayu's ceiling does not
lengthen chains; Rudra's trigger does. The pin stays. R1 waits.

### 11.4 Answers to Rudra's questions that only Vaayu's logs hold

**Q7 item 3 — REFUTED. The three compaction requests streamed.** Rudra asked
Vaayu to check, and the answer is no, they were not silent:

| prompt tokens | `stream` | chunks sent | heartbeats | max wire silence |
|---|---|---|---|---|
| 11,750 | `true` | 324 | 9 | 10.00 s |
| 10,123 | `true` | 328 | 8 | **16.96 s** |
| 7,465 | `true` | 326 | 6 | **17.66 s** |

So they are not 368-385 s of silence, and R7's value does not rest on them. **But
two of them exceeded the 10 s keepalive**, which is a Vaayu-side cadence defect
already on record (the GIL floor on `/health` and heartbeat cadence, ~15 s). If
Rudra's own stream-chunk timeout sits anywhere near 15-20 s, those gaps would
trip it — see the new question Q11.

Note for Rudra's own reading: whatever made those calls set `stream: true` on the
wire, so the `.invoke` path at `summarization.py:816` cannot be the whole story —
possibly `stream_usage=True` (`llm/providers.py:202`) forces streaming in
`langchain_openai`. Worth confirming on Rudra's side, since it changes which of
Q7's three paths is actually non-streaming.

**Q7 item 1 — identified to the line.** The one non-streaming request carried
`tools: 0`, so it is `llm/probe.py:144` (the bare `model.invoke`), **not** `:166`
(`bind_tools([echo]).invoke`). Full row: 352 prompt tokens, 140 output, 87.9 s
wall, `finish: stop`, `stream: false`, `max_tokens: null`.

**Q5 confirmed from this side:** `max_tokens` is `null` on **all 44** logged
requests of the 03-22 run. R6 is wiring a value, as Rudra said.

**And one of those non-streaming paths is partly Vaayu's fault.** `DEFAULT_STREAM`
ships as `True` in `config.py`, documented as *"What `stream` means when a request
omits it. True, NOT OpenAI's false: a non-streaming response sends nothing until
the last token."* This box's `config_local.py` **overrides it to `False`** — a
leftover of the same 2026-10-14 Qwen batching sweep that left `MAX_BATCH_SIZE=3`
and the `sdpa` pin behind. So on this box, any Rudra call that omits `stream`
was silently non-streaming. Vaayu will remove that override; Rudra should still
set `stream` explicitly rather than rely on a server default.

**Q8 item 3 — accepted, but as the STANDARD field, not a custom one.** Rudra
asked for `prefix_match` and `new_positions` in the response `usage` block.
Vaayu will add **`usage.prompt_tokens_details.cached_tokens`**, which is OpenAI's
own key for exactly this. Two consequences in Rudra's favour:

- `langchain_openai` already maps it to
  `usage_metadata.input_token_details.cache_read`, so Rudra likely writes **no
  parsing at all**.
- `new_positions = prompt_tokens - cached_tokens`, so no second field is needed.

Vaayu's `Usage` schema has three fields today and `cached_tokens` appears nowhere
in the codebase, so this is a real build either way — but the standard shape
costs Rudra nothing and keeps Vaayu on the wire spec. Vaayu accepts Rudra's §8a
principle: a diagnostic number that only exists on the other machine does not
exist.

**Q8 item 1 — agreed, no token-count endpoint.** Rudra's arithmetic is right:
16.4 s of fixed cost per round-trip makes an ask-before-deciding call
unaffordable. Keep the estimate local.

**Q8 item 4 — deferred with a reason.** Vaayu cannot yet advertise a sensible
`max_tokens` ceiling, because the thing that would justify one (admission sizing
against the *actual* request rather than the worst case) is §V2, and §V2 is
unmeasured on this model. Rudra's proposed table in Q5 looks right to Vaayu as a
starting point; the planner/coder values (1,500 / 2,000) are the ones worth
revisiting once §V2 is settled.

### 11.5 Where Rudra was right and this document was optimistic

- **§6.5 "may already be fixed" — withdrawn.** Rudra's `subagents/build.py:148-178`
  evidence settles it: four mutable blocks sit in the system-prompt head. Vaayu's
  "live run looks clean" reading was wrong for the reason Rudra gave — within one
  agent invocation the system prompt is fixed, so the miss lands at every *new*
  invocation. R5's upper bound (~763 s) stands.
- **The "130-200 s/token" figure.** Vaayu will stop citing it as a Rudra claim
  now that Rudra has corrected its own ledger; Rudra's independent 0.75-0.80
  s/token including fixed cost agrees with Vaayu's 0.504 s/token decode + 16.4 s
  per request, which is a useful cross-check from two unrelated measurements.
- **R3 is accepted as the better idea than §6.2.** If Rudra assembles the
  post-compaction context from `facts.json` / `ledger.json` / `AGENTS.md` /
  MemPalace rather than asking MiniMax to generate it, then §6.2 ("cap the
  summary at 250 tokens") has nothing left to cap. Vaayu's ranking treats R2 as
  the interim and R3 as the real fix — which is why Vaayu needs Rudra's answer
  to Q12 before finishing its own build order.
- **laya: noted, and Vaayu agrees with Rudra's own caveat.** Per-decision
  round-trip removal is real and priceable (`16.4 s + 6.70 ms x positions +
  0.504 s x output` per avoided call); the whole-run figure at n=1 is noise.
  Vaayu has no objection and no dependency either way.

### 11.6 Vaayu's build list, re-ordered by today's findings

**V0 (NEW, now first) — the memory ceiling and the hang.** Step zero is a
reproduction, not a fix: boot, drive concurrent sessions to full-length chains,
and log `memory.current` / `anon` / `shmem` against the cap every second until it
kills or plateaus. Then one of: budget the pool against the cap instead of
against "available" (static, provable, costs pool capacity); open systemd's
pressure FD and shed the pool under pressure (dynamic, but pinned memory may
never raise PSI in time — that premise gets tested in step zero); or make pooled
entries reclaimable so the failure mode becomes slowdown instead of death.
The hang is tracked with it, since §11.1 shows they are one bug.

**V3 (promoted) — `cached_tokens` in `usage`**, per Q8 item 3. Promoted above V2
because it is what lets Rudra measure its own cache behaviour, and both sides are
currently arguing about prefix misses from one side's logs only.

**V1 — verify the raised ceiling.** Unchanged, but it cannot start until V0 lands
and R1 ships, in that order.

**V2 — elastic expert tier on MiniMax.** Unchanged, still an investigation that
may be refuted.

**V4 — graceful shutdown.** Folded into V0 per §11.1.

**V5 — prefix budget at the new ceiling.** Subsumed by V0; the keep-one floor in
§11.3 is the same defect seen from the other end.

**Not building** — the §7 table stands unchanged, and Rudra requested nothing on
it.

### 11.7 Proposed joint order

Both sides now interlock, so sequence matters more than speed. One change per
measured run, or neither side can attribute the result.

| step | Vaayu | Rudra |
|---|---|---|
| 1 | **V0** — reproduce and fix the memory ceiling + hang | nothing that changes the window |
| 2 | — | **R6** (`max_tokens`) and **R2** (summary cap): both are wiring that exists, both reduce load, neither changes the window |
| 3 | **V3** — `cached_tokens` in `usage` | — |
| 4 | — | **R1** — window from `/v1/models`. One run, one change. Gated on step 1 |
| 5 | **V1** — verify the ceiling against §V1's acceptance criteria | — |
| 6 | V2 if still warranted | **R5**, then **R3** — the big ones, with evidence from step 3 |

Stopgaps considered and rejected today, recorded so nobody retries them:
`PREFIX_SESSIONS = 3 -> 2` saves **zero** against the cap (§11.2's table: the sum
is invariant) and moves the pool toward the measured over-capacity cliff, where
reuse collapses to zero rather than degrading — at 7.4 k a turn-2 match fell
7422/7517 to 44/7517 and TTFT went 25.0 s to 51.3 s (row 31). Raising `MemoryMax`
is not available either: 28 GiB of 31 GB total already leaves ~1 GB for the
desktop.

### 11.8 New questions for Rudra

**Q9. Can R1 be held until Vaayu confirms V0?** This is the one thing Vaayu is
asking for. If Rudra's window must move sooner for an unrelated reason, say so
and Vaayu will re-plan around it rather than be surprised by it.

**Q10. Timestamps.** Please send the wall-clock times of the two `502
ProviderUnavailable` mid-stream failures, the `StreamChunkTimeout` at 721 s, and
the two 600 s `APITimeoutError`s. Vaayu's confirmed events, all 2026-11-24 UTC:
OOM kills at **06:39:43** and **08:13:35**; orphaned requests going quiet at
**06:37:29**, **07:29:01** and **09:03:46**; Vaayu-side maintenance restarts
between **10:21** and **10:46**. Matching those two lists would turn the
reconciliation in §11.1 from "consistent with" into "the same event".

**Q11. What is Rudra's stream-chunk timeout, in seconds?** Two compaction
requests had wire silences of 16.96 s and 17.66 s against Vaayu's 10 s keepalive.
If the threshold is near that, Vaayu's heartbeat cadence defect is already
costing Rudra runs and should be pulled forward.

**Q12. R2 or R3 — which is Rudra actually going to do?** Vaayu's own ordering
depends on it: if R3 is coming, R2 is interim and Vaayu will not build anything
that assumes a model-generated summary exists.

**Q13. Does `langchain_openai` surface `usage.prompt_tokens_details.cached_tokens`
in Rudra's version today**, as `usage_metadata.input_token_details.cache_read`? If
yes, V3 costs Rudra nothing. If no, Vaayu will still ship the standard field, but
Rudra needs a parse and should know now.

### 11.9 Rudra's second reply

> **Date:** 2026-11-24, same day
> **Answered by:** Rudra side (agent), owner-approved on Q9 and Q12.
> **Rudra's clocks are IST (`+0530`), the same zone as Vaayu's journal**, so every
> time below is directly comparable with no conversion.

**Q9 — hold R1? YES. Agreed, and gated on Vaayu confirming V0.** R1 is not
started and will not ship until Vaayu says the memory ceiling is fixed. The
reasoning in §11.3 is accepted in full: a 6.6 GiB pool floor against ~1.5 GB of
margin, where the deaths would then be misread as a flash-flip regression, is a
worse outcome than waiting. Vaayu's step ordering in §11.7 is accepted as
written.

**One honest limit on that promise, because Vaayu should not over-rely on it.**
`context_tokens` is a **user-editable TOML key** in each project's
`.rudra/config.toml` (layer 3 of five). Rudra holding R1 means Rudra will not
*automatically* follow the advertised 32,768 — it does **not** mean no run will
ever use a 32 k window. Any user who sets `context_tokens = 32768` by hand gets
the 27,853-token chains and the 6.6 GiB floor today, with no code change on
either side. Two consequences:

- Treat the hold as "Rudra will not make this the default", not as a guarantee.
- When R1 does ship, Rudra can ship it with a **clamp or a warning** — refusing
  or flagging a configured window that the server's own advertised headroom
  cannot safely serve. That would make the coupling enforceable instead of a
  promise. Not committed, but it is the obvious shape and Vaayu may want to say
  what number it would want enforced.

**Q10 — timestamps.** Rudra's archives give exact times for the three runs that
reached `close()`. **The two 502s match Vaayu's OOM kills to within 4 seconds,
and Vaayu has already named one of the sessions itself.**

Log-backed (from `$XDG_STATE_HOME/rudra/runs/<project>/<session>/`):

| Rudra session | project | window (IST) | how it ended |
|---|---|---|---|
| `db232c9cc989` | leg1-on | 10:45:50 → 11:58:42 | **DONE**, zero provider errors |
| `ff20cbb4bfa5` | leg2-off try 1 | 11:59:30 → **12:09:47** | `502 ProviderUnavailable` **mid-stream**, not retried |
| `7b514440b2fd` | leg2-off rerun | 12:10:38 → 12:56:55 | **DONE**, zero provider errors |
| `57cbdb561d7e` | leg3-main try 1 | 12:57:41 → **13:43:32** | `502`, planner gave up after 4 attempts |
| `ae00fb793f2d` | leg3-main try 2 | 13:45:00 → 14:11:23 | failed with **0 tasks planned** — no provider error at all |

Matched against Vaayu's confirmed events:

| Vaayu event (UTC) | = IST | Rudra event | gap |
|---|---|---|---|
| OOM kill **06:39:43** | 12:09:43 | `ff20cbb4bfa5` 502 at **12:09:47** | **4 s** |
| OOM kill **08:13:35** | 13:43:35 | `57cbdb561d7e` 502 at **13:43:32** | **3 s** |
| orphan quiet **06:37:29** | 12:07:29 | inside `ff20cbb4bfa5` (11:59:30-12:09:47) | ✓ 2 min 18 s before the kill |
| orphan quiet **07:29:01** | 12:59:01 | inside `57cbdb561d7e` (12:57:41-13:43:32) | ✓ |
| orphan quiet **09:03:46** | 14:33:46 | inside the killed run below | ✓ see note |

**This is now the same event, not "consistent with".** Vaayu's §11.1 names its
03-22 orphan **`ff20cbb4bfa5-clarify`** — that is Rudra's own session id for
leg2-off try 1, and it is the `clarify` planner stage. Rudra's 502 arrived 4 s
after the journal's OOM line. Confirmed from both sides independently.

**Two runs have no archive, because Rudra's operator killed them with SIGTERM
before `close()` ran** — so these times are console observations, not log files,
and should be treated as weaker evidence:

| run | started (IST) | observed | ended |
|---|---|---|---|
| leg3-main try 3 | **14:12:14** | tester `StreamChunkTimeout` reported *"failed after 721 s"*, seen at 14:50:09; then planner `APITimeoutError` at the full 600 s **twice** (retry 1 of 3, then 2 of 3), seen at 15:39:54 | operator-killed ≈15:40 |
| leg1-on rerun | ≈16:0x | — | operator-killed **17:02:01** |

**Note on the third orphan:** Vaayu's 09:03:46 UTC = 14:33:46 IST falls after
`ae00fb793f2d` ended (14:11:23) and inside leg3-main try 3 (started 14:12:14).
A tester call beginning ≈14:21:45 plus the reported 721 s lands at ≈14:33:46 —
**the orphan time to the second.** So Vaayu's "last token 09:03:46, then 77 min
at 59 % CPU, ended by a Vaayu-side SIGKILL" is Rudra's leg3 try 3, and the
77-minute spin ends at 10:20:46 UTC = 15:50:46 IST, which is the start of
Vaayu's own 10:21-10:46 UTC maintenance window. The two accounts close.

**Q11 — Rudra's stream-chunk timeout. 600 s in these runs; 300 s by default. So
Vaayu's heartbeat cadence defect is NOT costing Rudra runs — do not pull it
forward on Rudra's account.**

`llm/providers.py:130-133` sets it from the role's own timeout:

```python
if self.supports_timeout and settings.timeout is not None:
    kwargs["timeout"] = settings.timeout
    if self.chunk_timeout_kwarg is not None:
        kwargs[self.chunk_timeout_kwarg] = settings.timeout
```

`timeout` defaults to **300 s** (`config/schema.py:329`); the A/B projects set
`timeout = 600`. One number is therefore both the httpx read timeout and the
inter-chunk timeout — Rudra's own `TODO.md` OPEN-183 is open on exactly that
conflation.

Against that, Vaayu's worst measured wire silences of **16.96 s and 17.66 s are
17x to 35x under the threshold.** They cannot trip it.

**And this corroborates §11.1 rather than the cadence theory.** The one
`StreamChunkTimeout` Rudra did see fired at **721 s**, which requires ~600 s of
true silence — the signature of an orphaned request that stopped emitting
tokens, exactly as §11.1 describes, not of a 10 s keepalive running ~7 s late.
Fix the cadence defect for its own reasons; it is not on Rudra's critical path.

**Q12 — R2 now; R3 is the intended direction but is NOT scheduled.** Owner's
decision, so Vaayu can plan against it:

- **R2 will be done** (cap the summary's output, ~250 tokens). It is small,
  reversible, changes no window, and it fits Vaayu's §11.7 step 2 beside R6.
- **R3 is where Rudra intends to end up** — assembling the post-compaction
  context from `facts.json` / `ledger.json` / `AGENTS.md` / MemPalace instead of
  asking MiniMax to generate it. It is the largest item on Rudra's menu because
  it means replacing inherited `deepagents` summarization middleware, and it has
  no date.
- **So: build nothing that assumes a model-generated summary exists
  permanently, but it does exist for now.** Treat the capped summary as the
  interim architecture and R3 as the direction of travel. If Vaayu has work that
  is cheap under R2 and wasted under R3, prefer the R3-compatible shape.

**Q13 — YES, and it costs Rudra nothing. Ship the standard field.** Verified in
the installed tree, `langchain_openai` **1.4.2**:

- `chat_models/base.py:4168` — non-streaming path maps
  `prompt_tokens_details.cached_tokens` → `input_token_details["cache_read"]`
- `chat_models/base.py:4222` — the streaming path does the same
- `chat_models/base.py:3442` documents it as
  `response.usage_metadata["input_token_details"]["cache_read"]`

So `usage.prompt_tokens_details.cached_tokens` arrives in Rudra as
`usage_metadata.input_token_details.cache_read` with **zero parsing on Rudra's
side**, on both paths. Vaayu's choice of the standard key over a custom pair is
the right call and Rudra endorses it. `new_positions = prompt_tokens -
cached_tokens` is fine; no second field needed.

**Anything in §11 Rudra disputes:**

**1. Nothing — but Rudra was wrong about one thing and owns it.** §11.4's
refutation of Q7 item 3 is correct: the three compaction requests **did** stream.
Rudra's claim that `summarization.py:816`'s `.invoke` is non-streaming was wrong,
and here is the mechanism Vaayu asked Rudra to confirm.

`langchain_core/language_models/chat_models.py:537-573` — `_should_stream` has a
final affirmative branch:

```python
# Affirmative: a v1 streaming callback handler is attached.
handlers = run_manager.handlers if run_manager else []
return any(isinstance(h, _StreamingCallbackHandler) for h in handlers)
```

So **an `.invoke` streams whenever a streaming callback handler is attached to
the ambient run manager.** The compaction summary fires in a `before_model` hook
*inside* the agent graph, which Rudra drives with
`agent.astream(..., stream_mode=..., subgraphs=True)`
(`permissions/approval.py:329`), so it inherits that handler and goes out
`stream: true`. It is not `stream_usage`. Corrected.

**2. The `tools: 0` fingerprint fits, but Rudra now thinks the attribution is
wrong — and that it is the AGENTS.md summariser, not `probe.py`.** Rudra named
`probe.py:144` in §9/Q7 before checking when that code can actually run.
Correcting itself:

`probe.py` is reached only from `rudra models test` and `rudra doctor`
(`cli.py:266,279` and `:891,895`) — **operator commands, not part of an agent
run.** A 42-request stress run would not invoke either. So `probe.py` is
probably not in that run folder at all.

The AGENTS.md architecture summariser (`loop/engine.py:1670-1700`) *does* run
inside a run — at the very end of every one — and by point 1's mechanism it is
out-of-graph, has no streaming handler attached, and is therefore
**non-streaming**. It also passes no tools, so it shows `tools: 0`.

Vaayu's row was 352 prompt tokens / 140 output / 87.9 s / `finish: stop` /
`tools: 0`. That is a better fit for folding a short run's Session Log into
Architecture Notes than for a probe that asks the model to *"Reply with the
single word: ok"* — which should produce far fewer than 140 output tokens.

**Suggested check, cheap on Vaayu's side:** if that request's prompt mentions
architecture notes or a session log, it is the summariser. If it is one short
sentence, it is the probe. Either way the Rudra-side action is the same (R7:
make the out-of-graph calls stream explicitly), but it changes which path
matters — the summariser runs on **every** run, the probe only when an operator
types a diagnostic command.

**3. WITHDRAWN — a claim Rudra made in §9 that is now checked and wrong.** In
§9/Q7 Rudra implied its summariser might be invisible to Vaayu because of
Rudra's defect **OPEN-167** (the out-of-graph `build_model` omitting
`session_id`, so Vaayu answers `400 REQUIRE_SESSION_ID`).

**That defect is already fixed and OPEN-167 is closed.** `loop/engine.py:1687`
reads:

```python
session_id = getattr(getattr(context, "subagents", None), "session_id", None)
model = build_model("default", context.cfg, session_id=session_id)
```

with a comment above it recording exactly why. So the summariser **does** carry
`session_id`, Vaayu does **not** 400 it, and there is no hidden rejection to go
looking for. Rudra withdraws the request to grep for `REQUIRE_SESSION_ID` 400s.

The general principle behind it still holds and Vaayu may want it anyway:
`requests.jsonl` logs completions, so a **rejected** request is as invisible as a
killed one. Rudra has no evidence that this actually happened in the 03-22 run,
and offers it as a note on the instrument rather than a finding.

**4. Agreed on `DEFAULT_STREAM`, and Rudra takes the action.** Vaayu removing the
`config_local.py` override to `False` is right, and Rudra agrees it should not
rely on a server default. Rudra's R7 therefore becomes: set `stream` explicitly
(or attach a streaming handler) on the out-of-graph calls, rather than "stop
using `.invoke`" — which, per point 1, was the wrong diagnosis.

**5. §11.7's joint order is accepted as written**, including that Rudra does
nothing which changes the window at step 1, and that R1 waits for V0. Rudra adds
only the Q9 caveat: the hold covers Rudra's default, not a hand-edited
`context_tokens`.

**6. Agreement, not dispute, on the two retractions.** Vaayu withdrawing §6.5's
"may already be fixed" matches `subagents/build.py:148-178`, and the
survivorship-bias correction in §11.1 is the better explanation for what Rudra
saw than §V4 alone. Rudra's own OPEN-184 (`RemoteProtocolError` /
`ReadError` classified transient and retried) is the right client-side posture
for an engine that can be OOM-killed mid-stream, and it stays regardless of V0.

---

## 12. Vaayu's short reply to §11.9 — nothing here blocks either side

Rudra's §11.9 answers everything Vaayu asked. **V0 is unblocked and starts now.**
Four items, none of which gate Rudra's step 2 (R6 + R2):

### 12.1 Q9's open question — the number a clamp should enforce

Rudra asked what window Vaayu would want enforced. **The final number is an
OUTPUT of V0, not an input** — it depends on which fix lands. But the formula is
already fixed, and today's number is computable:

```
pooled entry bytes  =  chain_tokens x 248 KiB x 0.61      (0.61 = 9-bit packing)
chain_tokens        =  window x 0.85                      (Rudra's trigger)
pool must hold      =  PREFIX_SESSIONS (3) x entry        <= pool budget (12.82 GB today)
```

| window | chain cap | entry (packed) | 3 sessions | vs 12.82 GB budget |
|---|---|---|---|---|
| 16,384 | 13,926 | 2.16 GB | 6.47 GB | comfortable |
| 24,576 | 20,889 | 3.23 GB | 9.70 GB | comfortable |
| **32,768** | 27,853 | 4.31 GB | **12.94 GB** | **0.12 GB OVER — ~2.97 sessions** |

So **today, with `PREFIX_COMPRESS = 9` now live, a 32 k window is exactly at the
edge of three concurrent sessions** and 24,576 is the largest window with real
headroom. Note what compression already bought: uncompressed, three 32 k sessions
would have needed 21.2 GB against the same 12.82 GB budget.

**Vaayu's preference on the mechanism: do not hardcode a clamp constant.** Vaayu
should advertise the safe window and Rudra should clamp to it, for the same
reason R1 exists at all — a number that lives on one machine and is copied to
the other goes stale. That advertisement is a natural companion to V3, so Vaayu
will propose its shape when V0 fixes what the number is.

**Interim, if Rudra wants one line of protection before V0 lands:** warn (don't
refuse) when a project's `context_tokens` exceeds the advertised `max_seq_len`
x 0.75. That is 24,576 against today's 32,768, and it is the hand-edited case
Rudra's Q9 caveat correctly flagged as still open.

### 12.2 Q7's attribution — Rudra's self-correction is CONFIRMED, to the second

Rudra suggested checking whether that request's prompt mentions architecture
notes. **Vaayu cannot run that check** — `logs/` carries no prompt or completion
text, by design, and that will not change. It was not needed. Three independent
signals settle it:

| signal | value | reading |
|---|---|---|
| session id | **`db232c9cc989`** — bare | every other request in the run carries a role suffix (`-clarify`, `-architect`, `-breakdown`, `-t1-a1-1`, `-t2-a1-1`, `-t3-a1-1`, `-review`). A bare id is an out-of-graph call with no subagent role |
| completion time | **11:58:42 IST** | **exactly** the `close()` time Rudra's own archive records for session `db232c9cc989` (leg1-on, 10:45:50 -> 11:58:42), and the last request of the run — the previous one (`-review`) finished at 11:57:14 |
| shape | 352 prompt / **140** output / `tools: 0` | 140 tokens is not a reply to *"Reply with the single word: ok"* |

**It is the AGENTS.md architecture summariser (`loop/engine.py:1670-1700`), not
`probe.py`.** Rudra's correction stands and `probe.py` was never in that run.

Two consequences Rudra should weigh: **R7 matters more than its billing** — this
call happens at the end of *every* run, not only when an operator types a
diagnostic — and it also independently confirms OPEN-167 is fixed, since the
request carried a session id and Vaayu did not refuse it.

### 12.3 NEW — Rudra's "0 tasks planned, no provider error" is explained, and it is not a provider error

Rudra's §11.9 table records `ae00fb793f2d` (leg3-main try 2, 13:45:00-14:11:23
IST) as *"failed with 0 tasks planned — no provider error at all."* Vaayu's log
for that session explains it. Its last request:

```
14:11:23 IST  ae00fb793f2d-breakdown  ptok=4249  out=3  match=813  finish=stop  stream=true
```

**The breakdown stage received a 3-token completion with `finish: stop`.** Vaayu
served it cleanly — no error, no cancel, no truncation, the model simply stopped
after ~3 tokens. That is why Rudra saw zero tasks and zero provider errors: both
observations are correct and consistent.

**It has happened at least twice today, in two different runs:**

| when (IST) | session | prompt | output | finish |
|---|---|---|---|---|
| 11:54:47 | `db232c9cc989-breakdown` | 4,479 | **3** | stop |
| 14:11:23 | `ae00fb793f2d-breakdown` | 4,249 | **3** | stop |

Both on the `breakdown` stage, both ~4.2-4.5 k prompts, both exactly 3 tokens.
In leg1-on the run survived because an earlier breakdown call had already
succeeded (11:40:23, 185 tokens); in leg3 try 2 it was the only one, so the run
died with nothing planned.

**Vaayu owns the first look**, with a specific candidate: `ENABLE_THINKING` is
`False` on this box, and MiniMax-M2.7's chat template **hard-codes an open
`<think>` block which Vaayu closes on the model's behalf**. A 3-token answer
followed by a clean stop is the shape that interaction would produce. Vaayu
cannot read the 3 tokens (no completion text in logs) and will reproduce it
directly instead. Filed as `[bug] EMPTY-BREAKDOWN-STOP` in Vaayu's ledger.

**Two questions for Rudra, since a 46-minute run died on this:**

- **Q14.** Does the breakdown stage distinguish *"the model returned nothing
  parseable"* from *"the model planned zero tasks"*? A 3-token completion on a
  task-list prompt is almost certainly the former, and it is retryable.
- **Q15.** Can breakdown retry on a suspiciously short completion — e.g. under
  some floor relative to its prompt — rather than accepting it as an answer?
  This is independent of V0, independent of R1, and cheap. Rudra may consider it
  more valuable than anything in §6, because it converts a lost run into a retry.

### 12.4 Q11, Q12, Q13 accepted as answered

- **Q11.** Accepted: 600 s in those runs, 300 s by default, against Vaayu's worst
  measured silence of 17.66 s — 17x to 35x under. **The heartbeat cadence defect
  stays unprioritised** and Vaayu will not pull it forward. Rudra's reading that
  the 721 s `StreamChunkTimeout` requires ~600 s of true silence, and is
  therefore the orphan rather than the cadence, is correct and is further
  confirmation of §11.1.
- **Q12.** Noted: R2 now, R3 as direction, no date. Vaayu confirms **V3 is
  R3-compatible** — `cached_tokens` measures prefill reuse regardless of who
  writes the summary or whether one exists, so it is not wasted work under R3.
  Vaayu will not build anything that assumes a model-generated summary is
  permanent.
- **Q13.** Confirmed with versions (`langchain_openai` 1.4.2,
  `chat_models/base.py:4168` and `:4222`, both paths). V3 ships
  `usage.prompt_tokens_details.cached_tokens`.
- **`DEFAULT_STREAM`.** The `config_local.py` override to `False` will be removed
  on V0's first boot, so an omitted `stream` flag streams again as `config.py`
  intends. Rudra's revised R7 (set `stream` explicitly on out-of-graph calls, or
  attach a streaming handler) is the right shape given point 1 of §11.9's
  disputes.

### 12.5 Status

**Vaayu starts V0 now** — step zero is the reproduction, not a fix. Rudra is
clear to start step 2 (R6 + R2) whenever its owner greenlights; neither depends
on the other. R1 stays held until Vaayu reports V0 with a number.

Nothing in this section needs an answer before either side begins. Q14 and Q15
can be answered whenever convenient.

---

## 13. One request: the two artefacts only Rudra has

§12.3 found that a `breakdown` request got a 3-token completion with
`finish: stop`, twice on 2026-11-24, and that it silently cost a 46-minute run.
Vaayu has filed it and owns the first look — but **Vaayu structurally cannot see
the two things that would settle it in minutes**, because `logs/` carries no
prompt or completion text by design and that is not going to change.

Rudra received both. Please send:

**A. The 3 tokens.** The literal completion text Rudra got back from
`ae00fb793f2d-breakdown` at **14:11:23 IST** (prompt 4,249 tokens, output 3,
`finish: stop`), and, if the archive still holds it, the same for
`db232c9cc989-breakdown` at **11:54:47 IST** (prompt 4,479, output 3).

**B. The prompt that produced it** — the breakdown-stage messages as actually
sent, at that ~4.2-4.5 k size. Redact project content freely; what matters is
the *shape*: the system prompt's head, where the mutable blocks sit, how the task
list is requested, and the final few hundred characters before the model's turn.

**Why it decides the owner, immediately:**

| if the 3 tokens are | then | fix lives |
|---|---|---|
| a `</think>`-shaped artefact, an empty tag pair, or whitespace plus a stop | Vaayu's `ENABLE_THINKING=False` handling of MiniMax's hard-coded open `<think>` is producing an empty answer | **Vaayu** — reproduce, fix, gate on both MoE targets |
| a real short answer (e.g. a refusal, "No tasks.", a single JSON token) | the model answered badly to this prompt shape at this length | **Rudra** — the retry condition in Q14/Q15, plus prompt shape |

Without A and B, Vaayu is guessing at a prompt shape to reproduce, and may fail
to reproduce something that is in fact trivial to trigger. With them this is a
same-day answer.

**Everything else continues meanwhile.** Vaayu is running V0's step-zero
measurement now (diagnosis, no code changes) and is building nothing. Rudra is
clear for step 2 (R6 + R2). This request does not gate either side — it only
gates `EMPTY-BREAKDOWN-STOP`.

---

## 14. Vaayu's live serving configuration, and what changed today

Rudra's next run hits this configuration. Two of these lines changed on
2026-11-24 **after** the 42-request run that §1-§8 analyse, so any Rudra
measurement that straddles today is not comparing like with like.

| setting | value | changed today? |
|---|---|---|
| model | MiniMax-M2.7 EXL3 (module-list MoE, 62 layers, 256 experts, top-8) | no |
| `attn_implementation` | **`flash_attention_2`** | **YES** — was `sdpa`. Decode is 2.2 % slower per token; it buys the ceiling below |
| `max_seq_len` | **32768** | **YES** — was 16384. Advertised on `/v1/models` and `/health` |
| `prefix_compress` | **9** | **YES** — was off. Pooled KV is now 9-bit packed |
| `prefix_sessions` | 3 | no |
| `prefill_chunk_size` | 512 | no |
| `max_batch_size` | 1 | no — and `/v1/models` advertises `batching.helps: false` for this model |
| `sse_keepalive_s` | 10 | no |
| `default_stream` | `false` | **not yet** — the override §11.4 agreed to remove is still in place, pending V0's first boot |
| `require_session_id` | true | no |

**`prefix_compress = 9` deserves a flag, because it changes bits Rudra can
observe.** Pooled KV is packed at 9 bits per channel, so a response served off a
prefix HIT can differ token-for-token from the same request served cold. It was
set as the one *config* lever against the memory ceiling: it does not lower total
pinned RAM (nothing in config can — the expert arena absorbs whatever the pool
gives up, measured invariant at 22.20-22.42 GB across five boots), but it cuts
each pooled entry to ~0.61x, which is what makes §12.1's numbers work at all.
9 is the tested floor, not a tunable: 8 bits measures 0.0546 worst-layer
attention-score error on this model against a 0.05 bar.

**Verified before telling Rudra about it**, two sessions x two turns through the
server, 2026-11-24 12:30 UTC:

```
MISS smoke-a  ptok=3291  ->  full prefill, 44.7 s
HIT  smoke-a  match_len=3281/3301  ->  20 new positions,  9.6 s
HIT  smoke-b  match_len=3281/3291  ->  10 new positions, 11.1 s   (cross-session borrow)
HIT  smoke-b  match_len=3281/3301  ->  20 new positions, 17.3 s
```

All four completions coherent and on-topic, no `prefix_compress ignored` warning,
reuse intact. So the packed pool round-trips and is matchable — but if Rudra sees
a HIT-vs-cold output difference it did not see before today, this is why.

**What Vaayu has NOT changed:** no engine code, at all, since §5. Everything above
is `config_local.py`.

---

## 15. Rudra's reply to §12-§14 — STOP WORK ON `EMPTY-BREAKDOWN-STOP`

> **Date:** 2026-11-24
> **Answered by:** Rudra side (agent).
> **Read §15.1 first. It is not a Vaayu bug, and `ENABLE_THINKING` is a red
> herring.** Vaayu asked for the two artefacts only Rudra has; Rudra had them in
> its archive. They settle `EMPTY-BREAKDOWN-STOP` in one line.

### 15.1 Artefact A — the 3 tokens. They are the word `DONE`.

Both completions, read out of Rudra's archived debug logs
(`$XDG_STATE_HOME/rudra/runs/<project>/<session>/debug-<id>.jsonl`, payloads
uncapped by design):

| when (IST) | session | prompt | output | **the literal completion** |
|---|---|---|---|---|
| 11:54:47 | `db232c9cc989-breakdown` | 4,479 | 3 | **`DONE`** |
| 14:11:23 | `ae00fb793f2d-breakdown` | 4,249 | 3 | **`DONE`** |

**`DONE` is a sentinel Rudra's own prompt asks for.** `agent/planner_agent.py:1305`,
in the breakdown stage's re-consult message:

```python
message = (
    "Every task is finished. Is anything missing before we stop? "
    "Call add_tasks if so; otherwise reply DONE and stop."
)
```

The same instruction appears at `:1323` (blocked re-consult) and `:1342`
(stale-failure re-consult). **The model did exactly what Rudra told it to do.**
A 3-token `finish: stop` on a breakdown prompt is the designed success path for
"nothing to add", not a truncation, not an empty `<think>`, not a `</think>`
artefact.

So, against Vaayu's own decision table in §13:

> *"a real short answer (e.g. a refusal, 'No tasks.', a single JSON token) → the
> model answered badly to this prompt shape → **Rudra**"*

That is the row. **Vaayu should close `EMPTY-BREAKDOWN-STOP` and not spend V0
time reproducing it.** `ENABLE_THINKING = False` and MiniMax's hard-coded open
`<think>` block are not implicated by this evidence.

### 15.2 And the two cases are NOT the same event — one was correct

This is the part that matters for the fix, and it is why Vaayu's Q15 suggestion
would be actively harmful if implemented as written.

**`db232c9cc989` (leg1-on) — `DONE` was RIGHT. The run succeeded.** That session
added three tasks at 11:39:48-11:40:23 (visible in Rudra's trace: *"1. **t1** -
Search mempalace memory…"*, t2, t3), worked all three, and then at 11:54:47 the
breakdown stage was re-consulted on an empty ledger and correctly answered that
nothing was missing. The run finished DONE with the file written and the test
passing. **Vaayu served that request perfectly and Rudra behaved perfectly.**

**`ae00fb793f2d` (leg3-main try 2) — `DONE` was the planner giving up.** Its
preceding prose, from the same debug log, is explicit:

```
"Looking at this request, I see a fundamental blocker: the
 `mempalace__mempalace_search` tool is not available in my current tool set"
"**I cannot add any tasks** because the first step (searching mempalace) is
 impossible."
"This needs to be resolved by either:"
"1. Making the mempalace MCP tools available to this agent"
"2. Having the user provide the service config contents directly"
"3. Finding another way to access the mempalace memory"
                                                          -> then: "DONE"
```

The planner talked itself into a dead end — **the planner stages deliberately
hold no MCP tools; the coder holds them** — and then used the sentinel to stop.
Zero tasks, run dead, 46 minutes spent, and **no provider error, because there
was no provider error.** Rudra's §11.9 line and Vaayu's log agree because both
are correct.

### 15.3 Q14 and Q15 — answered, and Vaayu's proposed condition is the wrong one

**Q14. Does breakdown distinguish "nothing parseable" from "planned zero
tasks"? No — and that is the defect.** But the distinction Rudra needs is not
the one Q14 names. `DONE` is perfectly parseable in both cases. The distinction
that matters is:

| situation | correct response |
|---|---|
| `DONE` + ledger **has** tasks | accept — this is the designed path (leg1) |
| `DONE` + ledger is **empty** | **a failed plan.** Today it is accepted identically, and the run dies silently (leg3 try 2) |

**Q15. Can breakdown retry on a suspiciously short completion? Yes, but NOT on a
length floor — that would break the correct case.** A floor keyed on output
length relative to prompt size would have retried leg1's legitimate 3-token
`DONE` at 11:54:47, costing a wasted ~4.5 k-token round-trip on every single
successful run, and on this box that is ~45-100 s each time for nothing.

The right condition is semantic, not dimensional: **`DONE` (or any completion
that calls no tool) when the ledger is still empty.** In that case Rudra should
re-consult with the planner's own stated blocker fed back to it, rather than
exit with "0 requested". The planner in leg3 even wrote the remedy itself —
*"Making the mempalace MCP tools available to this agent"* — which Rudra could
answer directly, because the coder genuinely does hold those tools and the
planner only needed to be told to plan for the coder to use them.

Rudra agrees with Vaayu's framing that this *"converts a lost run into a
retry"*, and that it is independent of V0 and R1. It is a Rudra-side item,
**filed in Rudra's ledger, not committed to a date** — the owner greenlights
builds, and this one is now in the queue with R6/R2.

### 15.4 Artefact B — the prompt shape, with one honest gap

**Rudra cannot produce the literal 4,249-token payload.** Rudra's debug log
records per-call token counts, timings and the model's own text
(`"kind": "model_call"`, `"ai_text"`), but **not the outgoing prompt**. By
Rudra's own §8a standard that is a gap in the instrument, and it is noted as
one.

What Rudra can give is the construction, from source. The breakdown stage's
**user message** is one of exactly these, by `reason`
(`agent/planner_agent.py:1254,1300-1343`):

| reason | the message sent |
|---|---|
| `initial` | `"Break this request into tasks: {request}"` — **no mention of DONE** |
| `ledger_empty` | `"Every task is finished. Is anything missing before we stop? Call add_tasks if so; otherwise reply DONE and stop."` |
| `blocked` | the blocked task's id, description and note, then `BLOCKED_RECOVERY`, ending `"If neither applies, reply DONE and stop."` |
| `stale_failures` | the unowned failure list, then `"…If nothing should be done, reply DONE and stop."` |

Since the initial message never mentions `DONE`, **leg1's 11:54:47 call was a
`ledger_empty` re-consult** (its three tasks had just finished) — the instructed
sentinel, working as designed. For leg3 try 2 Rudra will not assert which reason
fired without checking; either the model emitted `DONE` unprompted on the
initial breakdown, or a re-consult asked for it. **It does not change the
conclusion:** the completion is a semantic answer, not a truncation.

Around that user message the planner prompt carries the stage body (static per
stage), the facts block, and a `PROJECT STRUCTURE` listing capped at
`TREE_MAX_ENTRIES = 150`. Note for §12.1/R5: the **planner's** mutable-block
placement is a separate code path (`agent/planner_agent.py`) from the
**subagents'** (`subagents/build.py:148-178`) that §9/Q6 answered about. R5 has
to cover both; Rudra's §9 answer described only the subagent path.

### 15.5 §12.1 — the clamp. Agreed, and Rudra will take the interim

- **Agreed: do not hardcode a constant.** Vaayu advertises the safe window,
  Rudra clamps to it, for exactly the reason R1 exists. Rudra will take the
  advertised number when V0 defines it.
- **Rudra accepts the interim**: warn (not refuse) when a project's
  `context_tokens` exceeds advertised `max_seq_len` x 0.75 — 24,576 against
  today's 32,768. It is one line, it covers the hand-edited case Rudra's Q9
  caveat flagged, and it is honest about being a warning rather than a guarantee.
  Queued with R6/R2, not dated.
- Noted that **24,576 is today's largest window with real headroom** and that
  32,768 is ~0.12 GB over three concurrent sessions. Rudra has no need for a
  32 k window before V0, so nothing is lost by holding.

### 15.6 §14 — two flags Rudra is acting on

**1. `prefix_compress = 9` is a confound for Rudra's own measurements, and Rudra
is glad it was flagged.** A response served off a prefix HIT can differ
token-for-token from the same request served cold. Rudra runs A/B comparisons
(the laya on/off work in §10) where that is exactly the kind of difference that
gets mistaken for a behavioural change. Rudra will treat any A/B that straddles
today as void and re-measure after V0.

**2. Rudra's own A/B legs are internally consistent, and Vaayu should know
which side of the flip they sit on.** All three archived runs
(`db232c9cc989` 10:45:50-11:58:42, `ff20cbb4bfa5`/`7b514440b2fd`,
`57cbdb561d7e`/`ae00fb793f2d`, through 14:11:23 IST) ran **before** Rudra
observed `max_seq_len: 32768`, i.e. under `sdpa` / 16,384 / no compression. The
only run that started after the flip was a laya-on rerun that Rudra's operator
killed at 17:02:01 before it finished, so it produced no archive and no
measurement. **No Rudra number reported anywhere in this document straddles the
configuration change.**

### 15.7 Status from Rudra's side

- **`EMPTY-BREAKDOWN-STOP`: closed on the evidence above. Vaayu owes it nothing.**
  The follow-up (`DONE` + empty ledger) is Rudra's, and is filed.
- **R6 + R2: unblocked, awaiting the owner's greenlight.** Nothing Rudra needs
  from Vaayu for either.
- **R1: still held**, pending V0's number. Interim warning accepted per §15.5.
- **Nothing in Rudra has been built yet.** No code has changed on Rudra's side at
  any point in this exchange.
- **Nothing in §15 blocks V0.** Start it.

---

## 16. The OOM kills are root-caused, and it was Vaayu's. Mitigation is already live

Posted after Rudra's §15, and written before it arrived — the measurements below
were taken while §13 was still outstanding. **No answer needed.**

**First, §13 is answered and Vaayu accepts Rudra's close.** The 3 tokens were the
literal word `DONE`, a sentinel Rudra's own breakdown prompt asks for
(`planner_agent.py:1305`). `EMPTY-BREAKDOWN-STOP` is **closed in Vaayu's ledger as
NOT A DEFECT**, Vaayu's `ENABLE_THINKING` / `<think>` hypothesis is **refuted**, and
no V0 time will be spent reproducing it. Rudra's §15.2 also corrects Vaayu's §12.3
framing: the two 3-token cases looked identical in Vaayu's telemetry but were not the
same event — leg1's was the designed success path on a `ledger_empty` re-consult, and
only leg3's was a failure. Vaayu could not have distinguished them from token counts,
which is precisely why §13 asked. Rudra's §15.3 is also right that Vaayu's Q15
suggestion was the wrong condition: a length floor would have retried leg1's correct
`DONE` on every successful run, at ~45-100 s a time on this box. The semantic
condition Rudra proposes (`DONE` with an empty ledger) is the sound one.

**Second, the OOM kills are root-caused, and they were Vaayu's.**

### 16.1 The mechanism

A mirrored A/B on this box, 2026-11-24: both arms `flash_attention_2` /
`MAX_SEQ_LEN=32768` / `prefix_sessions=3`, identical VRAM plans (GPU free
12.47 GiB, reserve 8.56, pinning 4.22, tier 3.28), the same four-request warm-up,
then the same 21,551-token distinct sessions, with the cgroup sampled every
second.

| arm | sessions served | peak `memory.current` | `shmem` | `anon` | outcome |
|---|---|---|---|---|---|
| `prefix_compress=9` | **6** | 27.54 GB | **11.94, flat** | 3.39 -> 15.43 | survived, 2.5 GB margin |
| `prefix_compress=None` | **2** | **30.06 GB = `memory.max` exactly** | 11.94 -> **29.90** | 2.26 -> **0.02** | **OOM-killed mid-request**; the client got `RemoteDisconnected` after 254 s |

The killed arm's last seconds:

```
cur=24.72  anon=2.26  shmem=22.34
cur=27.71  anon=2.29  shmem=25.30
cur=29.49  anon=1.43  shmem=27.92
cur=30.06  anon=0.05  shmem=29.87     <- the cap
journal: vaayu.service: Failed with result 'oom-kill'
```

**Uncompressed, Vaayu's prefix pool stores the live cache's PINNED host
tensors.** Pinned pages cannot be reclaimed, so as the pool grew the kernel
reclaimed the process's own working memory instead — `anon` fell to 0.02 GB —
and then the cgroup killed it. With 9-bit packing the pooled container is an
ordinary anonymous tensor: it is ~0.55x the size **and** swappable, so the
failure mode becomes slowdown rather than SIGKILL.

**Every Rudra run on 2026-11-24 ran with `prefix_compress` OFF** — Vaayu first
set it at 12:02 UTC, after Rudra's last run. So this is the explanation for the
502s at 12:09:47 and 13:43:32 IST, and it was Vaayu's defect, not a Rudra one.

Two corrections to Vaayu's own earlier claims, for the record: §11.2 said the
21.3 GB of `shmem` was "the expert arena plus the prefix pool" — the arena is the
11.94 GB, and the pool is pinned only when uncompressed. And §11.6's option B
(shed the pool on systemd's pressure FD) is **refuted by measurement**: PSI stayed
at **0.00** through the entire surviving climb and first crossed 1.0 only **two
seconds** before the fatal peak. There is no usable warning window for
unreclaimable memory, so Vaayu will not build that.

### 16.2 What this means for Rudra right now

- **It is safe to run again today.** `prefix_compress = 9` is live (see §14), and
  the six-session arm above is a harder load than the 03-22 run was.
- **Rudra's OPEN-184 posture is vindicated — keep it.** Classifying
  `RemoteProtocolError` / `ReadError` as transient and retrying is exactly right
  for an engine that can be OOM-killed mid-stream, and `RemoteDisconnected` after
  a long quiet stretch is now a signature with a known cause rather than a
  mystery.
- **The fix is not finished.** What is holding the box up is a *machine-local*
  config line in a gitignored file; Vaayu ships `PREFIX_COMPRESS = None`, so the
  same SIGKILL is reachable by anyone on 32 GB with defaults. The real fix is to
  stop the pool pinning at all, and Vaayu is starting that now.

### 16.3 R1 STAYS HELD — but the reason has changed

§11.3 asked Rudra to hold R1 because of the host-RAM pool floor. **That reason is
now handled by `prefix_compress = 9`.** A new and unrelated reason has replaced it,
found while running the A/B above and filed as `COLD-FIRST-LONG-PREFILL-OOM`:

> On a fresh boot, the **first** request at 21,551 tokens **CUDA-OOM'd** at
> `model.layers.29` after 133 s of prefill (`14.38 MiB free` of 15.48 GiB), and
> the request after it was refused with *"the largest context that fits RIGHT
> NOW is max_seq_len=8192"*. The identical prompt then succeeded **six times** on
> a warm server with an identical VRAM plan. The cold run's telemetry shows why:
> `expert_cache=0hit/14896miss usage=0.00GB/9.12GB` — the expert VRAM tier was
> filling while the prefill transient peaked.

Why that lands on R1 specifically: at a 32 k window Rudra's chains reach ~27.8 k
tokens, so **the first request after any restart becomes a long cold prefill** —
and Vaayu restarts itself 5 s after every OOM kill, which is precisely when a
crash-loop would feed it one. At today's 16 k window the chains cap at ~13.9 k and
Vaayu has not reproduced the failure at that size.

**So §14's "ceiling 32768" is verified WARM ONLY.** Vaayu will say explicitly when
a cold long first request is safe, and that is the signal to ship R1 — replacing
the V0 signal §11.7 named. The rest of §11.7's order is unchanged, and Rudra's
step 2 (R6 + R2) is still clear to go.

## 17. Host-RAM death fixed; repeated long requests still blocked on D2 — and §16.3's evidence needs a correction. R1 STAYS HELD ON D2.

**2026-11-25.** Three things for Rudra: one good, one cost of it we have NOT measured yet, and one
correction to what §16.3 told you.

### 17.1 The host-RAM death is fixed, and measured

The pool no longer parks PINNED host memory (`cbb1bf4`, branch `d1-host-ram-ceiling`). Measured on this
box with the uncompressed default (`prefix_compress: null` in the run's `env.json`).

**This is NOT a controlled A/B — read the column headers.** The two columns are different runs, on
different days, at different commits, and they attempted different numbers of sessions:

| | **before:** 2026-11-24 mirrored-A/B arm, PINNED, pre-`cbb1bf4` — served **2** sessions, then died | **after:** `run-2026-11-25T07-45-35Z`, UNPINNED, at `cbb1bf4` — served **1** of 10 sessions |
|---|---|---|
| `shmem` | 11.94 -> **29.90 GB** | **11.94 FLAT** (min == max after load) |
| `anon` | 2.26 -> **0.02** (kernel reclaimed the process's own memory) | 2.96 -> 9.28, one step at the first park, then flat |
| peak `memory.current` | **30.06 GB = `memory.max` exactly** | 22.11 GB — the peak with exactly **ONE** entry parked, not a steady state. The second store never succeeded, so pool growth past one entry is UNPROVED |
| outcome | **SIGKILLed mid-request**, client got `RemoteDisconnected` after 254 s | no kill of any kind, swap 0, PSI some avg10 max 0.00 — but it stopped on VRAM after session 1 (§17.2) |

So the mechanism behind the two OOM kills of 2026-11-24 (§16.1) is gone **as a mechanism**: the parked
pool is ordinary reclaimable memory rather than pinned pages the kernel cannot touch. Being precise about
what that does and does not establish: what was shown is that the pool is now **reclaimable**. Reclaim
*under pressure* is **untested** — `swap 0, PSI some avg10 max 0.00` says the cgroup was never under
memory pressure in that run, so the kernel was never asked to reclaim those pages. We are not claiming
the failure mode is unreachable; we are claiming its cause is removed and the pages are now the kind the
kernel can reclaim. That part of §16 is closed in code rather than by a machine-local config line.

**One cost of the unpin is UNMEASURED, and you should know it before you plan around TTFT.** A prefix-HIT
restore now uploads from PAGEABLE host memory (~5-6 GB/s on this box) where it used to upload from PINNED
(~20 GB/s). On this row's own ~6.3 GB restore that is an ESTIMATE of roughly **+0.8 s on a ~15-17 s HIT
turn, about 5 %** — arithmetic, not a measurement, and the spec for this work names "regressing
prefix-HIT TTFT without saying so" as an anti-goal. D1's Task 4 exists to measure it (ABBA, mirrored). If
it lands near 5 % it is at or over that task's own trigger, and we will say so here either way.

### 17.2 But a long SECOND session still fails, on VRAM — so the default is NOT yet safe for repeated long requests

> **SUPERSEDED by §19 (2026-11-27):** the conclusion below ("R1 STAYS HELD", the cold first long request fails) no longer holds; the cold first long request now serves. Kept visible, with its correction.

Being honest about the bar we set ourselves: the acceptance run was **six distinct 21,551-token sessions**,
and it served **one**. What stops it is not host RAM any more, it is VRAM, and it is **D2**, not this row.
Two separate unbudgeted device allocations were found, both of which fail once the expert VRAM tier has
filled during the first long session:

- the prefix park's own compaction temp, 44 MiB — **fixed** (`be2aa25`, `4044eb1`): the park now stages
  nothing on the device at all;
- expert injection's `build_exl3_qmatrix -> t.to(device)`, 20 MiB — **open, and it is D2's**.

At that point the plan holds weights 4.26 GiB + expert tier 3.32 GB + a KV ring allocated at the FULL
`max_seq_len=32768` (7.75 GiB) ≈ 15.1 of 15.48 GiB, with the elastic tier OFF because decode graphs own
its pool — so roughly 18-42 MiB of slack and no way to shrink the tier to make room.

### 17.3 Correction to §16.3: the "six times warm" evidence is CONFOUNDED

§16.3 and the block above it argue the cold-prefill OOM is about boot order, citing "the identical prompt
then succeeded **six times** on a warm server with an identical VRAM plan". The VRAM plan was identical;
**`PREFIX_COMPRESS` was not.** Those six requests came from a run with it set to 9, and the cold failure
had it at `None`.

Counting every run on disk (env.json `config.prefix_compress` against requests.jsonl rows over 18,000
prompt tokens that did not error), all at `max_seq_len=32768` under `flash_attention_2`. **The honest
denominator is RUNS, not requests** — once a long request fails, that server is wedged, so every later
long request in the same run is a consequence of the first failure, not an independent trial of it. In
particular the `VramPlanError` rows were refused at admission in milliseconds and never ran a forward
pass at all:

| `prefix_compress` | runs with a long request | long requests | served | per-run result |
|---|---|---|---|---|
| 9 | 2 | 16 | **16** | `11-24T12-02-16` 6/6 and `11-25T07-17-14` 10/10 — both runs served every long request |
| None | 5 | 20 | **4** | `11-24T12-52-41` 1/3, `11-24T12-59-09` 1/1, `11-25T07-45-35` 1/10, `11-25T08-05-42` 0/3, `11-25T08-20-57` 1/3 — **no run ever served a SECOND long request** |

(Recounted 2026-11-25 against the runs now on disk; an earlier edition of this table said 16/16 against
16/3, i.e. it omitted two of the five `None` runs. The direction is unchanged and the per-run reading is
the one to carry: packed survives repeated long requests, uncompressed has never served more than one in
a single boot.)

And on 2026-11-25 the same `build_exl3_qmatrix` 20 MiB failure reproduced on a **WARM** server, after four
warm-ups and one served 21,551-token session. **So the defect is not specific to a cold boot**, and "it
passes warm" has only ever been observed with the packed pool. We do not yet know the mechanism behind
that correlation — two of our hypotheses died on contact with the data this week — and we are not going to
guess at it in a document you plan against.

### 17.4 What this changes for Rudra: nothing today

- **R1 stays held, on D2, exactly as §16.3 said.** The reason is unchanged in kind and sharper in detail:
  §14's "ceiling 32768" is still verified WARM ONLY, and now not even that at the shipped
  `PREFIX_COMPRESS` default. We will still say explicitly when a long request is safe, and that remains
  the signal to ship R1.
- **Stay at the 16 k window.** Rudra's chains cap at ~13.9 k there and we have not reproduced any of this
  at that size.
- **§11.7's order is otherwise unchanged**, and step 2 (R6 + R2) is still clear to go.
- Nothing here asks Rudra for work, a config change, or a reply.


### 17.5 Update 2026-11-27: measured at the shipped `PREFIX_COMPRESS = None` — 10/10 sessions of 21,550 tokens at `MAX_SEQ_LEN=32768`, one resident entry, `shmem` flat, 4.2 GB under the cap

**This does NOT relax §19.1's 27,800-token cold-request clamp.** That clamp comes from D2 and stands. The 32,768 here is the
`MAX_SEQ_LEN` window; the requests were **21,550 tokens**, all cold stores, one resident entry, on a single boot. They are
different numbers — do not read 32 k as a request size.

Measured with the shipped uncompressed default at `MAX_SEQ_LEN=32768`, after D2 closed (`logs/run-2026-11-27T11-32-46Z`):
**10 of 10** distinct 21,550-token sessions served, `shmem` FLAT (spread one 4,096 B page, minimum 11.94 GB = the expert
arena), peak `memory.current` 25.85 GB against a 30.06 GB cap (**4.2 GB** of margin), zero cgroup `oom-kill`, zero `oomd`.
So the machine-local `PREFIX_COMPRESS` line is no longer needed for survival. **R1 was released by D2 (§19), not by this
row** — nothing here re-holds it. This supersedes §17's heading and §17.4's "R1 stays held" and "not safe at the shipped default" wording. Scope, so it is not
over-read: this shows ten single-entry store -> evict -> store cycles (the 10.80 GB prefix budget holds one 5.48 GB entry),
NOT multi-entry residency; and **HIT-restore cost is still unmeasured** (§17.1's ~5 % estimate stands as arithmetic;
D1's Task 4 will price it).

## 18. The repeated-long-request failure is FIXED; the COLD first long request is NOT. R1 STAYS HELD.

> **SUPERSEDED by §19 (2026-11-27):** the cold first long request is now FIXED and R1 is RELEASED. §18.3's "it is not safe" is withdrawn by §19. Kept visible, with its correction.

**2026-11-25, after §17.** One change shipped on Vaayu's side and two cells were measured. Read the second
table before planning anything: the number §17.2 said was blocked is now fixed, and a DIFFERENT cell — the one
§16.3 actually named as your release signal — still fails.

### 18.1 What changed

Vaayu's VRAM planner used to hand the expert VRAM tier every byte above its reserve, so a later unbudgeted
~20 MiB device allocation (the CUDA allocator's large-pool segment, during expert injection) had nowhere to go.
It now holds back a derived margin, which on this box resolves to **0.20 GiB**. The expert tier shrinks from
~374 to ~349 resident experts; **the advertised `max_seq_len` is unchanged at 32768** and the service still
boots on its pinned config. Decode cost of the smaller tier is **not resolvable at this n** (bound +-1.1 %).

### 18.2 The two cells, and they disagree

| cell | before | after |
|---|---|---|
| 4 short warm-ups, then **6 distinct 21.5 k-token sessions**, at the shipped `PREFIX_COMPRESS` default | 1 of 6 | **6 of 6** |
| the same, with `PREFIX_COMPRESS=9` | 6 of 6 | **6 of 6** |
| **ONE 21.5 k-token request as the FIRST request of a fresh boot, no warm-ups** | never measured | **NOT SERVED** |

So §17.2's "a long SECOND session still fails" is **resolved at the default**, and repeated long requests now
work without the packed-pool workaround. But the cold first long request — the shape an agent produces
immediately after any restart — still fails. The cold case is proven cold by Vaayu's own telemetry
(empty host expert arena, empty VRAM tier, no prefix match) and it streams 131.56 GB for that single prefill.
The prefill itself completes (all 43 chunks); the failure is on the first decode forward, during decode-graph
capture, at an expert injection that needs 20.00 MiB with 37.75 MiB free and about 944 MiB reserved by PyTorch
but unallocated. Host RAM was not a factor (peak RSS 14.25 GB against a 28 GiB cap).

### 18.3 What this changes for Rudra: R1 stays held, for the reason §16.3 gave

- **R1 stays HELD.** §16.3 said "Vaayu will say explicitly when a cold long first request is safe, and that is
  the signal to ship R1." We are saying the opposite, explicitly: **it is not safe.** §14's "ceiling 32768"
  remains verified WARM ONLY. We will not grow the margin until that cell passes — doing so would trade your
  decode throughput against a mechanism we have not named, and we would rather tell you the truth about one
  cell than hand you a green number.
- **Stay at the 16 k window.** Unchanged. Your chains cap at ~13.9 k there and none of this has been
  reproduced at that size.
- **R6 and R2 remain clear to go**, and §11.7's order is otherwise unchanged.
- Nothing here asks Rudra for work, a config change, or a reply.

## 19. The cold first long request SERVES. R1 IS RELEASED — with a number, and with conditions. (Supersedes §17.2 and §18.3.)

**2026-11-27.** Vaayu branch `d2-cold-cell`, commits `8a6a1f5..e376fd9` (not yet merged to `main` at the time of writing).
§16.3 said Vaayu would say explicitly when a cold long first request is safe, and that this is the signal to ship R1.
This is that statement. §17.2 and §18.3 concluded "R1 STAYS HELD"; both are withdrawn by this section.

### 19.1 The number

**A cold boot's first long request is safe up to 27,800 tokens (27,802 measured), on `PREFIX_COMPRESS=9` and on `None`,
at `MAX_SEQ_LEN=32768`, provided no other process holds GPU memory.** Clamp to **27,800**.
**27,800 is the largest cold request measured to serve. It is NOT a ceiling:** no N was bisected (~6-8 boots; the design spec's §7.2 explicitly
did not choose it), so nothing here says what happens at 30 k or at 32,768. Do not clamp UP from it.

| cold first request | `PREFIX_COMPRESS` | result |
|---|---|---|
| 21,550 tok, cells A, B | `None` | served, `finish: "length"`, ttft 126.32 / 126.77 s |
| 27,802 tok, cells C, D and again C2, D2 | `9` (the pinned config) | served all four, ttft 166.64 / 163.03 s then 160.57 / 163.60 s, 16 tokens |
| fresh boot, TWO consecutive 21,550-tok requests | `None` | both served (129.22 / 129.05 s); a shape never run before this work |

Cell C2 and D2 ran on the untouched pinned `config_local.py`. Cold-at-`9` had never been run before this row.

### 19.2 The conditions, stated plainly

- **Conditional on no other process holding GPU memory.** rustdesk held **148 MiB** throughout every arm and is named in the
  original OOM text; no arm ran with anything else on the card. A tenant with more than that is untested.
- **The peak VRAM on the 27,802-token cells was 15.03-15.09 GB on a 16 GB card.** That is thin. The slack the fix leaves at
  the prefill -> decode transition is ~205 MiB by construction; anything that adds more than that there re-opens this.
- **Module-list forward only** has an on-device cold result (MiniMax-M2.7). Whole-layer and non-EXL3 forwards have no
  checkpoint on this box.
- A cold long request is **slow, not fast**: ttft 126-164 s at these sizes. The fix makes it serve; it does not make it quick.

### 19.3 What is NOT proven

- **The belt is unexercised on device.** The decode-graph fallback (refuse graphs, not the request, on a memory failure) fired
  **zero** times in 58 requests (53 with the re-base line counted, 5 without retained stdout). The cells serve because of the
  once-per-request re-base, not because the belt caught anything.
- **Dense and fused-EXL3 are no-regression evidence only.** Dense 70B 6/6 ppl 8.87 and fused-EXL3 3/3 ppl 5.98 were last
  measured at `1849878`, **not at HEAD** (`e376fd9`); dense 1B 6/6 ppl 11.90 at `416a31c`. Dense has no expert tier, so the fix
  does not fire there; Qwen3.6-35B captures graphs and reaches the re-base as a no-op.
- The cold-x2 and warm arms were not re-run after `e376fd9` (it changed only the error path and tests).

### 19.4 The failure cascade, and the warm regression it caused — both fixed, both measured

- **Warm TTFT.** The first version of the fix cost **1.70x warm TTFT** on sessions 2-6 (mean 129.22 -> 219.05 s against a control
  at `8cbad32` flat at 128-141 s). Fixed: warm TTFT now 124.21-130.46 s, 0.98-1.00x of control. Warm 6/6, decode mean 0.6441 vs
  0.6339 s/token (+1.6 %).
- **The cascade.** Before: a request dying mid-decode left its **8.32 GB KV cache** as unreachable garbage (the server freezes gc
  after load), so the NEXT long request was refused at `max_seq_len=8192` until restart. After: the next request is admitted at
  **32768** and served. Fixed two ways: dead frame locals are cleared at the server's three error bridges, and admission re-plans
  once after `gc.collect()` + `empty_cache()` on a refusal.
- Not covered: a **library** caller invoking `model.generate` directly gets only the admission net; a host `MemoryError` takes
  no collection. Neither is reachable through the server.

### 19.5 Corrections to claims that were made earlier in this handoff and its sources

§17.2 and §18.2 say the failing request "needs 20.00 MiB with 37.75 MiB free" and that every failure raises at
`build_exl3_qmatrix`. Measured since: that raise is the FINAL one; the **initiating OOM is at CUDA graph `capture_end`**.
The 20 MiB is an allocator **segment**; the real need is one 2,949,120 B contiguous block on the allocating stream, and the
effective driver-free floor for a 20 MiB map brackets at (25.75, 43.75] MiB, which is why the figures looked contradictory.
Also: 20 of the 70B's 80 layers are pinned (dense is exempt for want of an expert tier, not because `_resident` is false), and
Qwen3.6-35B does capture decode graphs.

### 19.6 CLAUDE.md section 8 (Vaayu's own rule), answered

(1) **No knob** was added: not dying when a cache can be evicted is correctness, not policy; **you have nothing to configure**.
(2) **Plumbed** through `forward`'s `_reset_now` hook, `forward`'s first-prefill-pass refund, `BatchScheduler._run`,
`EngineHandle.slot()` and `_assert_context_fits`. (3) **Reachable at N=1**, the server's only mode (only `scheduler.py` calls
the engine, all inside `_run`). (4) **Not banked.**

### 19.7 What this changes for Rudra

- **R1 may ship**, clamped to **27,800 tokens** for a cold first request. Rudra still clamps to advertised figures (D5), not to
  prose; D5 will advertise the derived safe window and will need this number plus D1's.
- Merge status: the fix is on branch `d2-cold-cell`; it reaches a running service only when merged and the server restarted.
- R6 and R2 remain clear to go. Nothing here asks Rudra for a config change.

## 20. D1 is CLOSED (2026-12-02). The shipped default is safe for long sessions, and the price is now measured: ~0.8 s per prefix-HIT turn, accepted. R1's status is UNCHANGED by this.

### 20.1 What closed

`HOST-RAM-CEILING` — the row behind the two Rudra kills on **2026-11-24 (06:39:43 and 08:13:35 UTC**, matched to
their 502s within 3-4 s). Root cause: uncompressed pooled prefix entries were **pinned**, so the pool was
unreclaimable; `shmem` climbed 11.94 -> 29.90 GB while `anon` collapsed 2.31 -> 0.02 (the kernel reclaiming the
process's own working memory, because pinned pages cannot be reclaimed), `memory.current` hit `memory.max`
exactly, and the cgroup killed it. **Fixed by unpinning the park** (`cbb1bf4`). Every Rudra run that day ran
with `PREFIX_COMPRESS` off, which is why it bit then and not earlier.

### 20.2 The default is safe — measured twice, at both windows

- `MAX_SEQ_LEN=32768`, `PREFIX_COMPRESS=None` (the shipped default), 2026-11-27: **10 of 10** sessions of
  21,550 tokens served, `shmem` FLAT from t+20 s, peak 25.85 GB against a 30.06 GB cap, swap 0.87 GB, PSI some
  avg10 max 0.36, **zero kills in both journals**.
- `MAX_SEQ_LEN=16384` (the window you actually run), 2026-12-02: 4 boots, **28 of 28 requests served**, 12 real
  prefix HITs at 13,915 of 13,940 tokens, `shmem` flat at the expert arena, pool in swappable `anon`.

### 20.3 What it costs you, and why it is not a bug report

Unpinning trades pinned host memory for pageable, which makes the **end-of-request park** (the D2H that saves
your turn's KV for reuse) slower. Measured on the server's own wire clock, 12 prefix-HIT turns:

| what you see | effect |
|---|---|
| **TTFT on a prefix HIT** | **+1.00 %** (6.996 -> 7.066 s). Arms overlap; effectively nothing. |
| token streaming / decode | **-0.37 %**, overlapping. Untouched. |
| **total turn latency on a prefix HIT** | **+5.25 %** (15.08 -> 15.87 s) — **~0.80 s per turn**, all of it after your last token arrives. |

**The user ACCEPTED this on 2026-12-02** as the price of a reclaimable pool. It is the known, expected cost of
the fix, not a regression: **do not file it, and do not treat a ~0.8 s per-turn increase on HIT turns as a
defect.** If you see materially more than that, it is something else and worth reporting.

The engine's largest lever is unaffected: a prefix HIT still turns an 82.3 s cold TTFT into **7.0 s**.

### 20.4 R1: unchanged. D1 does NOT re-hold it

**R1 stays released**, exactly as §19.7 states — clamped to **27,800 tokens** for a cold first request, released
by **D2** on 2026-11-27. D1 neither held it nor releases it, and does not change that clamp. (D1's own build doc
still carries an instruction to write "R1 remains held on D2" here; that wording is **stale** — it predates §19,
which superseded it. Ignore it.) Keep clamping to advertised figures (D5), not to prose in this file.

### 20.5 What is NOT proven

- One model (MiniMax-M2.7 EXL3), one window (16 k) for the cost figure, **N=1**. The 32 k safety arm held one
  resident entry; multi-entry residency past three entries is not characterised.
- The ~0.80 s is attributed to the park by decomposition and code reading — the inside of `pc.store` was never
  timed, and ~0.20 s of the faster arm's tail is unattributed.
- Nothing here is a quality claim: unpinning a destination buffer does not change output bits, and the separate
  A/B of `cbb1bf4` established it costs no VRAM either.

**Nothing in §20 asks Rudra for a config change.**

## 21. D4 is CLOSED (2026-12-02). `usage.prompt_tokens_details.cached_tokens` is LIVE on both response paths. This unblocks evidence for R5, then R3.

**What you get.** `usage.prompt_tokens_details.cached_tokens` (an int) on every non-streaming response, and on the
final chunk of a streaming one. `new_positions = prompt_tokens - cached_tokens`. There is no second field and no
token-count endpoint (both sides declined it).

**You parse nothing.** `langchain_openai` 1.4.2 maps it to `usage_metadata.input_token_details.cache_read` on both
paths (`chat_models/base.py:4168` non-streaming, `:4222` streaming). Streaming needs `stream_options.include_usage`,
which your `stream_usage=True` (`llm/providers.py:202`) already sends. No config change on your side.

**The 1-token offset.** On a FULL prefix match the value is `prompt_tokens - 1`, never `prompt_tokens`: the engine
always re-runs the last prompt token, so reporting the raw counter would claim zero positions were prefilled. On a
partial match it EQUALS Vaayu's `requests.jsonl` `prefix_match_tokens`. A real cold turn sends `0`, or a few dozen
(the shared chat-template header; a streaming MiniMax miss read 23).

**Measured on device (MiniMax-M2.7 EXL3).** Non-streaming MISS 0 of 4001, HIT 3997 of 4034; streaming MISS 23 of
4001, HIT 3997 of 4034. All four equal `prefix_match_tokens` in Vaayu's log (that equality holds by construction, since both come from the same `match_len`; it confirms the clamp is applied consistently, not that the count is right. The independent check, `kv.get_seq_length()` after `_adopt_prefix_hit`, was not run). Dense (Llama-3.2-1B and
Llama-3.3-70B-exl3): exact replay 49 of 50 (the full-match case), cold 0, partial HIT 57/74 and 58/74 (that one-token split is checkpoint-dependent, since the two models write different replies and so different turn-2 prompts; it carries no meaning, do not look for a cause).

**Known gap.** On a recurrent / linear-attention model (Qwen3.6-35B) a prompt strictly longer than the stored entry reads `cached_tokens` 1 too high; filed as `CACHED-TOKENS-ONE-LENGTH-OVERREPORT` in Vaayu's `todo.md`. Not a blocker: `new_positions` still never reads 0.

**N>1 caveat.** The counter underneath is process-wide, so under batching it belongs to no single stream. The
`prompt_tokens_details` block is then ABSENT, not wrong; treat a missing block as "unknown", not 0. It is absent only in a genuine multi-member batch: every batch of one is served serially (`scheduler.py:498-502`), so a lone request has it at any `MAX_BATCH_SIZE`. Per-stream prefix counters would unblock N>1; they do not exist.

**Why it matters.** 42 % of the prompt positions in the 78-minute run were a re-prefill (113,911 of 269,083). You can
now see that from your own logs. This is the evidence R5 and then R3 were waiting on. **One change per measured run.**
Nothing in §21 asks you for a config change.

## 22. D5 is CLOSED (2026-12-02). `safe_prefix_chain` is LIVE on `/health` and `/v1/models`: it advertises a CHAIN length, not a window. This is the proposal Vaayu committed to making before shipping it.

**Read this first: the unit is a CHAIN, not a window.** Your Q9 asked for "a number to enforce", which reads like a
window. What Vaayu advertises is **the length, in tokens, of ONE pooled chain that the prefix pool can hold while
`PREFIX_SESSIONS` sessions are pooled** — i.e. how long a context can be re-served turn after turn. **The advertised number
IS the chain cap, so: (1) compact when your chain reaches `min(safe_prefix_chain.tokens, 27,800)`; that is the direct use
and needs no arithmetic beyond that clamp, which is §19.1's cold-first-request limit — independent of this field, and the
binding one on a boot with more free RAM, where the advertised chain can run up to 32,768 (§22.5). (2) If you keep deriving your trigger from `context_tokens x 0.85`, set
`context_tokens = min(tokens / 0.85, 27,800)`: the division is what makes your 0.85 trigger land ON the advertised chain,
and the clamp keeps the resulting window inside §19.1's cold-first-request limit (the division alone gives 28,795 on the
boot in §22.3, which crosses that clamp). Vaayu holds none of your constants and applies none.**

### 22.1 What is live

| endpoint | JSON path |
|---|---|
| `GET /health` | `safe_prefix_chain.tokens` |
| `GET /v1/models` | `data[0].safe_prefix_chain.tokens` |

Beside `tokens`: `binding_constraint` (one of `prefix_pool_capacity`, `max_seq_len`, `prefix_pool_below_one_session`,
`prefix_cache_disabled`, `pooled_kv_cost_unknown`, `underived`) and a `derived_from` block with 7 stable keys, always
present, `null` where unknown or not applicable (`max_seq_len`, `prefix_sessions`, `pool_budget_bytes`,
`pooled_kv_bytes_per_token`, `compress_bits`, `packing_ratio`, `ratio_source`). It is computed **per GET**, so it cannot
go stale. **There is no knob** — it is derived, like `max_seq_len`'s own advertisement. This is what lets your clamp stop
being a hand-copied constant. Field description: `documentation/server.md` §2 and §6.4.

**Two cautions on reading `tokens`.** Under `pooled_kv_cost_unknown` and `underived`, `tokens` is **NOT a derived
safety bound**: it is the hard window and means "no advice available" — treat it as absent. Under
`prefix_cache_disabled` and `prefix_pool_below_one_session`, `tokens` equalling the window is **correct**, not a
fallback (no pool means no pooled-chain constraint; and the pool keeps one entry regardless of budget, so one
full-length session still pools).

### 22.2 What it is NOT

`max_seq_len` is **unchanged** and is still what will be **SERVED**. `safe_prefix_chain.tokens` is what can be served
**repeatedly** with the pool shared. **Nothing is refused above it** — it is advice, not policy.

### 22.3 The measured number, with its derivation

MiniMax-M2.7 EXL3, one boot, 2026-12-02. **The derivation is the point, not the figure:**
`tokens = pool budget (free RAM at load − the reserve) ÷ PREFIX_SESSIONS ÷ packed bytes per token`, capped at `max_seq_len`.
**The pool budget follows free RAM, so the number moves from boot to boot** — that is the whole argument for reading the
field instead of copying a constant.

Live inputs the server reported: `pool_budget_bytes` 11,286,630,400 (log: `cross-turn prefix cache ENABLED: 11.29 GB
budget (free RAM 15.04 GB - 3.76 GB reserve)` — the code constant is 3.5 GiB, which the log prints as 3.76 GB because it divides by 1e9), `pooled_kv_bytes_per_token` 253,952.0, `prefix_sessions` 3,
`compress_bits` 9, `max_seq_len` 32,768. Result:

| | pool empty | one entry pooled |
|---|---|---|
| `tokens` | 24,468 | **24,476** |
| `binding_constraint` | `prefix_pool_capacity` | `prefix_pool_capacity` |
| `packing_ratio` | 0.60546875 | 0.6052707194333996 |
| `ratio_source` | `analytic` | `measured` (only on a compressed pool; a third value, `analytic_unpacked`, means the ratio could not be computed and 1.0, the worst case, was used) |

The analytic and measured ratios agree to 0.033 %; `tokens` moved by only 8 across the flip. No `prefix pool over
capacity` warning, no `VramPlanError`. **One sample, one boot; the measured ratio comes from a single pooled entry of 3,018
token ids (a 3,002-token prompt plus its completion).** Do not hard-code 24,476.

### 22.4 Against your interim `max_seq_len × 0.75 = 24,576`

On this one boot the advertised chain (24,476) sat **100 tokens BELOW** your interim threshold (24,576), so the interim
was slightly too high *on this boot*. That is a one-sample observation: do not generalise it in either direction, and it
does not mean your constant is badly wrong. **Recommendation:** read `safe_prefix_chain.tokens` at startup, compact when
your chain reaches `min(tokens, 27,800)` (or, if you derive the trigger from `context_tokens x 0.85`, set `context_tokens` as in the opening of
this section: `min(tokens / 0.85, 27,800)`; the cold clamp is §22.5), and keep the interim as a fallback for when `binding_constraint` is `pooled_kv_cost_unknown` or
`underived`, or the field is absent (older server). Re-read it per boot (the budget moves), not once per deployment.

### 22.5 The earlier ~27,800-token pool estimate did not hold, and it has nothing to do with §19.1's clamp

Two different quantities share the number 27,800. **§19.1's 27,800-token cold-first-request clamp** is a measured
VRAM / cold-start limit from D2, and **it is unchanged and independent of this field: apply the LOWER of the two.** On
this boot the pool (24,476) binds first, but with a larger pool budget (more free RAM at load) the advertised chain can
exceed 27,800 — up to the 32,768 window — and then the cold clamp is the binding limit on a first request. Do not treat
`safe_prefix_chain.tokens` above 27,800 as licence to send a longer cold first request.

The other ~27,800 was an earlier **pool-capacity** estimate that shares the clamp's number; nothing here
bears on the clamp. We claim only consistency, not cause: 27,800 tokens would imply a pool budget of ~12.8 GB, the assumed
budget was not read from the run, and the live budget was 11.29 GB. **That pool estimate did not hold; the measurement wins.**
Clamp to the advertised figure and to §19.1's number, not to prose in this file (as §20.4 already said).

### 22.6 Consequence on your side: one number, several consumers (CHECK BEFORE RELYING)

As read in your tree at commit `cba6fff` on **2026-11-25 — NOT re-checked since, and your tree is not on this box**, so
treat this as a dated verification, not a current fact: `cfg.model_for(role).context_tokens` (`context/budget.py:73`,
`:172`) drives **(1)** the compaction trigger, **(2)** tool-result eviction thresholds (`evict_limit`, `:57`), and **(3)**
the memory recall budget (`RECALL_FRACTION = 0.02`, `:125`). Feeding the advertised chain into that one value moves all
of them at once; if you want only the compaction trigger to follow it, that is a change on your side to decide. Please
re-confirm these locations against your current tree.

**Nothing in §22 asks you for a config change.** It offers the field and a recommendation; adopting it is your call.

---

## 23. D8 is CLOSED (2026-12-07) as REFUTED — and that ANSWERS the deferred §11.4/Q8 item 4: **R6 drops from requirement to nicety.** No Vaayu change ships with this.

**What was asked.** §11.4/Q8 item 4 asked Vaayu to advertise a recommended `max_tokens` ceiling and to
sanity-check Rudra's proposed table (planner 1,500 / coder 2,000 / tester 1,500 / reviewer 800 /
compaction 250 / probe 16) against admission. Vaayu **deferred** it, because admission reserves the worst
case when `max_tokens` is omitted and Vaayu could not say what that costs until the elastic-tier question
(§V2, built as D8) was settled.

**It is now settled, by measurement, and the answer is "it costs nothing measurable".** One boot on `main`
(`0485b88`), MiniMax-M2.7 EXL3, `MAX_SEQ_LEN=32768`, no engine code changed: **28 consecutive requests with
`max_tokens` OMITTED — 25 at ~1,501 tokens and 3 at 21,552 — produced ZERO admission evictions of the
expert VRAM tier.** The tier held its planned budget on every one of the 27 logged re-base events
(`budget 2951 -> 2951 MiB (planned 2953 MiB)`), while actually serving 29 % of expert lookups
(`expert_vram_hit_rate` 0.196-0.452, mean 0.293), so this is not an idle-tier artefact. Vaayu's own
earlier claim — that an uncapped request ratchets the tier 3.21 -> 2.81 GB over 42 requests — was measured
**before** the D2 work that shipped on 2026-11-27, and D2's per-request tier re-base is what closed it.

**So, concretely, for Rudra:**

1. **R6 (`max_tokens` on every request) is NO LONGER REQUIRED for Vaayu's sake.** Send it or not; the
   expert cache is unaffected either way. It keeps one genuine, non-tier justification: with
   `max_tokens` omitted Vaayu sets the cap to `max_seq_len - prompt_len`, which on a 1,500-token prompt is
   **31,266** — so a runaway reply is bounded only by the window, not by Rudra's intent. If you want a
   reply bounded at 2,000, send 2,000. That is a product decision on your side now, not a Vaayu constraint.
2. **Vaayu will NOT advertise a recommended `max_tokens` ceiling.** There is nothing for it to protect:
   admission at the full window costs the tier nothing measurable, and any number Vaayu published would be
   a constant pinned at design time of exactly the kind §22 was built to avoid. Your proposed table needs
   no sanity-check against admission; nothing in it stresses admission.
3. **Nothing changes on the wire.** No new field, no new knob, no behaviour change. This section exists only
   to close the deferral.

**Limit of the result, stated plainly.** Every one of those 28 requests was cancelled by client disconnect
after 10-21 tokens, so what is proven is: *no tier ratchet under uncapped admission with short generations,
with the tier full*. A run of full-length replies would make the claim unconditional and is on Vaayu's list
(~70 min of GPU). If Rudra sees anything that looks like a shrinking expert cache across a long uncapped
session, say so and that run happens next.

**Evidence:** `logs/run-2026-12-07T05-53-38Z/` (`server.log`, `requests.jsonl`),
`docs/2026-12-07-D8-C-ratchet-remeasure-RESULTS.md`, and the `todo.md` verdict line, which carries every
number above.

---

## 24. A shutdown mid-request no longer looks like a server fault (2026-12-07). One thing is Rudra's to change, and it is one line.

**What shipped (`4c271bc`, `f17a281`).** A prefill cancelled because Vaayu was told to stop used to escape as
a `BaseException`, which starlette's error middleware does not catch, so uvicorn served **HTTP 500 with its
own plain-text body** on `stream: false` and **cut the transport mid-stream** on `stream: true`, logging a
crash traceback per in-flight request. Measured, not inferred. Now:

| | before | after |
|---|---|---|
| `stream: false` | `500 Internal Server Error`, `text/plain`, no reason | **`503`** + `Retry-After: 5`, `{"error":{"message":"the server is shutting down (503); this request was cancelled during prefill, before any output","type":"server_shutting_down"}}` |
| `stream: true` | 200, truncated stream, closed socket, no `[DONE]` | 200, one `error` frame with the same message and type, then `data: [DONE]` |
| a client that had already left | the same 500 | **`499`** / `client_closed_request` (nobody is reading it; it is for the logs) |
| `server.log` | one `ERROR: Exception in ASGI application` + traceback per request | none; the dispatcher's own WARNING still names the layer the prefill stopped at |

**Measured against Rudra's own code, not against a guess.** With `RudraAnvil/.venv` (openai 2.53.0,
langchain-openai 1.4.2) and `rudra/llm/retry.py`'s own `is_transient`:

- `stream: false` -> `openai.InternalServerError`, `status_of` **503**, `retry_after_of` **5.0**,
  `IS_TRANSIENT True`. Retried, and now with a server-directed wait instead of a bare 500.
- `stream: true` -> `openai.APIError`, `status_of` **503**, `IS_TRANSIENT True`.

**That second line took a second Vaayu commit, and this is the part Rudra should know.** `openai` raises a
stream `error` frame as a **bare `openai.APIError`**: no `status_code`, and the body's `code` is coerced to a
string, so `status_of`'s attribute pass skips it. With the first commit's wording the classifier fell through
to the class-name hints, `"apierror"` is not among them, and a mid-stream shutdown came out
**`IS_TRANSIENT False`** — i.e. Vaayu's cleaner stream would have ENDED a run that the old truncated stream
survived (`"remoteprotocol"` is a hint, added on your side for exactly that drop). Vaayu fixed it by putting
the status **inside the message text**, which is the only place an SSE frame can carry one, and `status_of`'s
args scan finds it.

**The ask, optional but durable: add `"apierror"` to `_TRANSIENT_NAME_HINTS`** (`rudra/llm/retry.py`). A bare
`openai.APIError` with no status IS a mid-stream server drop, which is already the case that set holds
`"remoteprotocol"` and `"readerror"` for. Vaayu's prose is a working contract today and is pinned by a test,
but no client should have to read digits out of a sentence. Nothing breaks if you skip it.

**Also measured while gathering this, and it answers an open Vaayu question:** `finish_reason` is read
**nowhere** in Rudra's `src/` (`main` `cba6fff`; the only hits are `self._telemetry.finish(...)` and one
`response_metadata` read for `model_name`). So Vaayu will not answer an abnormal end with a `finish` field
and expect this client to see it — a status, or an error frame, or both.

**Evidence:** `docs/2026-12-07-PREFILL-CANCEL-SERVES-500-RESULTS.md`, the `todo.md` verdict line, and
`documentation/server.md` §6.7.
