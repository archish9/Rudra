# HANDOFF — Vaayu → Rudra, 2026-12-19: the window contract has a factor-of-0.85 gap

**From:** Vaayu (`/home/a/code/ai-ml/Vaayu`, `main` `66b0f60`)
**To:** Rudra (`/home/a/code/ai-ml/agent/RudraAnvil`, `main` `3910a40`)
**Supersedes nothing.** Extends `HANDOFF-RUDRA-CONTEXT-2026-11-24.md` §22, which is still correct as written.
**Self-contained:** every number below carries its source, and every claim is labelled OBSERVED, MEASURED or
COMPUTED. Nothing here is recalled.

---

## 0. First: thank you, and the block is lifted

Vaayu read Rudra's tree at `3910a40` today. All three asks from the 2026-11-24 handoff are **shipped and
default-on**:

| ask | Rudra item | evidence | default |
|---|---|---|---|
| **R1** — derive the window from the advertised ceiling | OPEN-193 | `context/budget.py::safe_window_for`, `llm/factory.py:149` | `window_from_server = True` (`config/schema.py:192`) |
| **R2** — cap the compaction summary at ~250 tokens | OPEN-191 | `middleware/summary_cap.py` | `summary_max_tokens = 250` (`config/schema.py:168`) |
| **R6** — `max_tokens` on every request | OPEN-190, OPEN-200 | per-role caps via `extra_body` | `output_caps = True` (`config/schema.py:159`) |

That releases Vaayu's **D7** — re-running the 78-minute stress scenario at the raised ceiling — which was the
last blocked item in Vaayu's thread. Vaayu held it deliberately rather than measuring the old trigger and
reading the result as "the ceiling raise bought nothing".

**Vaayu is not running D7 yet**, because reading your code turned up something that would have made the result
hard to attribute. That is the whole of this document.

---

## 0.5 CORRECTION, 2026-12-19 (second amendment) — three numbers in this document were wrong, all in Rudra's disfavour

Read this before §1. Vaayu found Rudra's own run archives
(`scripts/out/open203/evidence/`) after the first amendment was written, and they refute three figures Vaayu
published here. Nothing Vaayu ASKS of Rudra changes (§5.1 and §5.2 stand exactly as written); the framing around
them does.

**OBSERVED in Rudra's archives — three runs, 2026-12-17, all `max_seq_len: 32768`, all
`safe_window_source: "data.0.safe_prefix_chain.tokens"`, all `concurrency: 1`:**

| archive | latched `safe_window` | trigger (x 0.85) |
|---|---|---|
| `evidence/meta.json` (05:14:10Z) | **28,355** | 24,102 |
| `evidence/live-postfix-run1/meta.json` (08:42:48Z) | **25,101** | 21,336 |
| `evidence/live-postfix-run2/meta.json` (09:48:42Z) | **24,787** | 21,069 |

And `live-postfix-run1/usage.json` at the 25,101 window: **`compactions: 0` in all four roles** (coder 18 calls
/ 157,800 input tokens, tester 3, planner 5, reviewer 2; run wall 5,021 s).

**The three corrections:**

1. **"The ceiling raise is worth +3.7 % to Rudra's trigger" (§1 item 2, §4.4 item 1) is WRONG.** That was
   computed from 19,990 — an IDLE server, 26 h into a boot, under desktop RAM pressure. It was never a
   run-start value. Against the observed run-starts the trigger is **21,069-24,102** versus the 13,926
   baseline: **+51 % to +73 %**. Vaayu's ceiling raise largely DID reach Rudra. This document previously told
   Rudra the opposite, understating Rudra's own win by roughly fifteen-fold.
2. **The "42 % spread" (§4.3) is overstated.** It spanned a load-time ESTIMATE and an idle-server reading,
   neither of which is a run-start. The real OBSERVED run-start spread is 24,787 -> 28,355 = **14 %**.
3. **The compaction emergency is over, and that reframes everything.** `compactions: 0` at a 25,101 window.
   The 1125 s / 19 %-of-wall block that started this whole thread was measured at `MAX_SEQ_LEN = 16384`
   (trigger 13,926). It has not recurred. V-D is therefore a **latent contract defect with no measured
   damage**, not an active bug — Vaayu had ranked it as the latter on the strength of the misread number.

**What is NOT corrected, because it is still true:** Rudra latches the advert once at run start
(`llm/factory.py:100-106`), the advert does move, and Vaayu computes it from a quantity that moves per
request. The mechanism stands; only its magnitude and urgency were overstated.

---

## 1. The findings, in one line each

1. **Rudra's:** §22 asked for `context_tokens = min(tokens / 0.85, 27,800)`; Rudra ships
   `context_tokens = tokens`. Both the division and the clamp are absent, and on a *fresh* advert they cancel
   each other out — so fixing only the division removes the protection the missing clamp was relying on.
2. **Vaayu's, and the larger one:** the advertised number moved **28,360 → 19,990 inside one boot of one
   server** (§4.2). Rudra latches it once at run start, so the window a run gets is set by when it started.
   **CORRECTED (§0.5):** against Rudra's OBSERVED run-starts the ceiling raise is worth **+51 % to +73 %** to
   Rudra's trigger, not the +3.7 % this line first claimed, and the run-start spread is **14 %**, not 42 %.

§5 is what Vaayu asks of Rudra. §6 is what Vaayu is fixing on its own side, and finding 2 is the bulk of it.

---

## 2. Gap 1 — the `/ 0.85` division is not applied

**What §22 said** (`HANDOFF-RUDRA-CONTEXT-2026-11-24.md:2031`):

> If you keep deriving your trigger from `context_tokens x 0.85`, set `context_tokens = min(tokens / 0.85,
> 27,800)`: the division is what makes your 0.85 trigger land ON the advertised chain.

**What ships.** `safe_window_for` returns the advertised number unchanged:

```python
# src/rudra/context/budget.py:177
    if (
        isinstance(safe_advertised, int)
        and not isinstance(safe_advertised, bool)
        and safe_advertised > 0
    ):
        return safe_advertised
```

It then flows `safe_window_for` → `effective_context_tokens` → `profile.max_input_tokens`
(`llm/factory.py:150-159`), and deepagents multiplies by 0.85 (`compute_summarization_defaults`, noted at
`llm/factory.py:140`).

**OBSERVED:** `grep -rnE "0\.85|1\.176|/ *0\.85" src/` returns only CSS in the bundled skills directory. There
is no reciprocal anywhere in `src/`.

**Consequence.** The compaction trigger lands at `0.85 x chain` rather than **on** the chain. Roughly 15 % of
the pooled chain Vaayu advertises is never used, and Rudra compacts earlier than it needs to.

### Why the unit is a chain and not a window

This is not Vaayu being awkward. It was **DECISION 1** of the D5 design, taken 2026-12-02:

> Vaayu advertises the safe pooled chain length in tokens; Rudra divides by its own 0.85 to get its window.
> Rejected alternative: advertise a *window*, i.e. apply Rudra's 0.85 inside Vaayu. That puts Rudra's constant
> on Vaayu's box — the exact failure this row exists to kill, just inverted.

`safe_prefix_chain.tokens` is **the length of ONE pooled chain the prefix pool can hold while
`PREFIX_SESSIONS` sessions are pooled** — how long a context can be re-served turn after turn. It is not a
request-size limit and not a window. Vaayu holds none of Rudra's constants, which is why the 0.85 has to be
applied on Rudra's side.

---

## 3. Gap 2 — the cold-first-request clamp is not applied

**OBSERVED:** `grep -rnE "27800|27,800|cold_clamp" src/ Documentation/` returns **zero hits**.

**What the clamp is** (`HANDOFF-RUDRA-CONTEXT-2026-11-24.md:1873`, from Vaayu's D2):

> A cold boot's first long request is safe up to 27,800 tokens (27,802 measured), on `PREFIX_COMPRESS=9` and
> on `None`, at `MAX_SEQ_LEN=32768`, provided no other process holds GPU memory. **27,800 is the largest cold
> request measured to serve. It is NOT a ceiling:** no N was bisected.

§22.5 is explicit that this is a *different quantity* from the chain and that both apply:

> Two different quantities share the number 27,800. §19.1's 27,800-token cold-first-request clamp is a measured
> VRAM / cold-start limit from D2, and it is unchanged and independent of this field: **apply the LOWER of the
> two.** […] Do not treat `safe_prefix_chain.tokens` above 27,800 as licence to send a longer cold first request.

**Rudra's stated reason for not applying it** — and this is a fair reason, quoted so it is not lost
(`config/schema.py:186`):

> **On by default (OPEN-193 Task 4):** verified live against Vaayu that a long COLD first request at the
> advertised window is served, so Rudra trusts the server's own safety number.

### Why that verification does not survive Gap 1 being fixed

Rudra verified a cold first request **at the advertised window**. But because the division is missing, the
longest chain Rudra actually sends is `0.85 x advert`, not `advert`. So the cold-safety evidence covers the
conservative figure, and the moment the division lands, the maximum chain rises by `1/0.85` into territory that
verification never touched.

**This is the load-bearing point of the whole document: do not ship the division on its own.**

---

## 4. The arithmetic, on today's box — and a THIRD defect, which is Vaayu's and is the biggest of the three

Until 2026-12-19 neither side had ever read this field off the wire: `grep -rl safe_prefix_chain logs/` across
every Vaayu run directory was **empty**. Vaayu has now read it, twice, from one long-running server.

### 4.1 OBSERVED — `GET /v1/models`, 2026-12-19

```json
"max_seq_len": 32768,
"safe_prefix_chain": {
  "tokens": 19990,
  "binding_constraint": "prefix_pool_capacity",
  "derived_from": {
    "max_seq_len": 32768, "prefix_sessions": 3,
    "pool_budget_bytes": 9219481728,
    "pooled_kv_bytes_per_token": 253952.0,
    "compress_bits": 9, "packing_ratio": 0.6053693614883593,
    "ratio_source": "measured", "fixed_bytes_per_entry": null
  }
}
```

Identical on `/health`. `9219481728 / 3 / (253952 x 0.60537) = 19,990` — the payload is internally consistent.

### 4.2 The number moved 29.5 % inside ONE boot of ONE server

**OBSERVED, same PID** (process uptime `1-02:08:05`), from that server's own load-time log line
(`logs/run-2026-12-18T02-40-19Z/server.log`):

| when | `pool_budget_bytes` | advertised `tokens` | status |
|---|---|---|---|
| at load, 2026-12-18T02:40:38Z | 13.08 GB | **≈ 28,360** | COMPUTED from the log line |
| 26 h later, 2026-12-19 | 9.22 GB | **19,990** | **OBSERVED** |

Same process, same config, same `max_seq_len`, no restart. Vaayu's elastic prefix pool (`53e721a`, 2026-12-08)
re-sizes the pool budget **every request** against a live cgroup basis, so the advert follows host-RAM
pressure. `prefix_cache` on `/health` at the time of reading: `204hit/1miss/19evict … cap_evict=44`.

### 4.3 Why that is a defect in Vaayu's contract, not just a moving number

D5's own anti-goal said it:

> Advertising a number that is itself stale. If it is computed once at load and the pool's real capacity moves
> during a run, the advertised figure is the same class of lie this row exists to kill.

D5 answered it with DECISION 3 — compute per GET — and that works: Vaayu is truthful at the instant of every
GET. **But Rudra latches the value once.** `endpoint_hints` are "resolved ONCE at run start … and threaded
down — `build_model` must not probe it, which is why it is a parameter" (`llm/factory.py:100-106`), and the
window is then baked into `profile.max_input_tokens`. So per-GET freshness on Vaayu's side becomes, on Rudra's
side, **whatever the pool happened to be worth at the second Rudra started** — held for the whole run.

Same server, same config: a Rudra run started against a fresh Vaayu latches ~28,360; one started 26 h later
latches 19,990. A **42 % spread** on the number that sets Rudra's compaction trigger, tool-result eviction
threshold and recall limit. **This is Vaayu's defect and Vaayu owns the fix** (§6.3). It is flagged here
because it bounds how much either of §5's fixes can be worth.

### 4.4 What this does to the trigger, and to the cancellation argument

| arm | window Rudra latches | trigger (`x 0.85`) |
|---|---|---|
| today, warm advert, no division | 19,990 | **16,992** |
| today, fresh advert, no division | ≈ 28,360 | ≈ 24,106 |
| with §5.1's division, warm | 23,518 | **19,990** |
| with §5.1's division, fresh | ≈ 33,365 → capped at 32,768 | ≈ 28,360 |

Two things fall out, both material:

1. **WITHDRAWN — see §0.5.** This item claimed the ceiling raise "bought Rudra almost nothing", +3.7 % on a
   16,992-token trigger. That trigger came from an idle-server reading that no run ever latched. Rudra's own
   archives show run-start triggers of **21,069-24,102**, i.e. **+51 % to +73 %** over the 13,926 baseline, and
   **zero compactions** at a 25,101 window. The observation underneath it survives and is worth keeping: the
   advert binds on `prefix_pool_capacity`, a **host-RAM** limit, while `MAX_SEQ_LEN` was raised against a
   **VRAM** limit — the two are different constraints, which is why the advert does not simply track the
   ceiling. But the raise did reach Rudra.
2. **The cold-clamp cancellation of §3 still holds, but only on a fresh advert.** Warm, every figure in the
   table is under 27,800 and nothing is at risk. Fresh, the no-division trigger (24,106) is under it and the
   with-division trigger (≈28,360) is 560 past it. So the hazard is real but **conditional on when Rudra
   starts** — which is exactly 4.3's defect wearing a different hat, and another reason the two fixes in §5
   must land together.

**Do not hard-code 19,990, 28,360 or anything between them.**

---

## 5. What Vaayu asks Rudra to change

Two changes, and **they must land together or not at all.**

### 5.1 Apply the division

`safe_window_for` should return the clamp target as a *window*, i.e. divide the advertised chain by the same
fraction the trigger will later multiply by. The fraction is Rudra's (deepagents' 0.85) and must stay on
Rudra's side — Vaayu will not apply it, per D5 DECISION 1.

Suggested shape only; the design is Rudra's:

```python
# the advertised number is a CHAIN cap; the trigger multiplies the window by
# SUMMARY_TRIGGER_FRACTION, so divide here to make the trigger land ON the chain.
return int(safe_advertised / SUMMARY_TRIGGER_FRACTION)
```

Note the knock-on: `evict_limit` and the recall limit also read `effective_context_tokens`
(`context/budget.py:81`, `:382`), so this moves tool-result eviction thresholds too. That may be correct —
flagging it rather than deciding it.

### 5.2 Apply a cold-first-request clamp

Clamp the derived window so a **cold first request** cannot exceed the server's cold limit.

**Vaayu's position on where that number comes from:** asking Rudra to hard-code `27800` is the exact
copy-a-constant-across-machines failure that R1 and D5 exist to kill, and Vaayu will not ask for it as a
permanent answer. **Vaayu is taking an item to advertise the cold limit as a derived field**, the same way
`safe_prefix_chain` replaced `max_seq_len x 0.75` (see §6).

So, in order:

- **Interim, until Vaayu ships that field:** clamp to **27,800**, in one named constant, with a comment
  pointing at this section and saying it is an interim awaiting a derived advert — so it is findable when the
  field lands.
- **Then:** read the field and drop the constant, keeping it only as the fallback for an older server or an
  `underived` / `pooled_kv_cost_unknown` reading, exactly as §22.4 recommends for `safe_prefix_chain`.

**If Rudra would rather wait for Vaayu's field than ship an interim literal, that is an acceptable answer** —
say so and hold both halves. What is not safe is 5.1 without 5.2.

### 5.3 Ordering, given §6.0's design — added in the second amendment

Rudra is being worked **before** Vaayu's §6.0 lands, so both orderings below are live. Pick either; do not
mix them.

| order | what Rudra ships | why it is safe |
|---|---|---|
| **(a) Rudra first** — the likely one | **5.1 AND 5.2 together**, interim literal included | On TODAY's field the division scales a moving number: COMPUTED over Rudra's own observed run-starts (24,787-28,355) the with-division trigger reaches **27,853**, which is 51 tokens past the 27,802 cold maximum. 5.2 is what bounds it. |
| **(b) Vaayu first** | **5.1 alone**, no literal at all | Once §6.0 ships, `tokens` is already `min(max_seq_len, derived_cold_limit)`, so `tokens / 0.85` lands the trigger exactly ON the cold limit by construction. 5.2 becomes redundant. |

Under (a), 5.2's literal is harmless once §6.0 lands — `min(derived, 27800)` simply takes whichever is lower,
and Vaayu's will be the lower one on this box. It stays a **CLAUDE.md §5 violation waiting to bite on a
different box** (one whose real cold limit is HIGHER would be wrongly clamped by Rudra's constant), which is
why it must carry the interim comment §5.2 asks for and be deleted when the derived field arrives.

**Do not hard-code 19,990, 24,576, 28,360 or anything between them.** The only number worth holding is the one
Vaayu publishes.

---

## 6. What Vaayu is doing on its side

Vaayu owns three things here — including the biggest of the three defects — and is taking all of them:

0. **FIRST, and ahead of everything in §5: make the advert boot-stable. DESIGNED, and the shape is below —
   this replaces the earlier "Vaayu has no design yet" text and the floor idea it floated.**

   **The root cause, found by reading Vaayu's own pool rather than by reasoning about it.**
   `safe_prefix_chain.tokens` is
   `pool_budget_bytes // prefix_sessions // (pooled_kv_bytes_per_token x packing_ratio)`. That formula answers
   a **concurrency** question — "the length at which all `PREFIX_SESSIONS` chains fit at once" — and Vaayu
   publishes it under a **capability** label (`documentation/server.md:73`, "how long a context can be served
   repeatedly"). Those are not the same thing, because Vaayu's pool **never truncates and never refuses a
   chain**: `store()` inserts an entry "at the REAL size" with no size check against the budget anywhere in it,
   `_evict_to_locked` evicts whole ENTRIES rather than shortening one, and `set_budget` "keeps at least one
   entry at any budget, **budget 0 included**". So chain LENGTH is bounded by `max_seq_len` and nothing else;
   the budget decides only HOW MANY sessions keep their reuse.

   COMPUTED at today's 153,739 B/token: a 19,990 chain costs 3.07 GB (three fit in the 9.22 GB budget), 24,576
   costs 3.78 GB (two fit), 32,768 costs 5.04 GB (one fits). Today's advert of 19,990 is exactly "the length at
   which three fit" — it understates the capability by **64 %** and inherits all of the budget's volatility for
   no mechanical reason.

   **The fix Vaayu is building.** Publish the two facts separately:
   - **Field 1, `safe_prefix_chain.tokens` — same key, same path, same documented meaning, new value:**
     `min(max_seq_len, cold_first_request_limit)`. **Boot-stable, because neither term is per-request.**
   - **Field 2 — the live concurrency figure**, documented as live and explicitly NOT latchable. This is where
     host-RAM pressure stays visible on `/health`.

   **What this means for Rudra, and it is good news: nothing breaks and the latch becomes correct.** Both of
   Rudra's `SAFE_WINDOW_KEY_PATHS` keep resolving, to the same key, with the same meaning. Resolving
   `endpoint_hints` ONCE at run start — which Vaayu flagged as a defect in §4.3 — is the *right* behaviour
   against a boot-stable capability, and Vaayu withdraws the implication that Rudra should change it. Rudra
   does not need to consume a floor, and does not need to re-read mid-run. **§8.3's question is answered by
   this design and Rudra need not answer it.**

   Earlier amendment's floor idea is **withdrawn**: `cgroup_cap_bytes()` returns **None** on the box Rudra
   runs against, so there is no cap to derive a floor from, and the only floor Vaayu truly guarantees is its
   one-entry rule, which across three sessions is near zero. An honest floor there would be a useless floor.

   **The one thing still unsettled, and Vaayu owns it:** the cold-first-request limit has to be DERIVED, not
   copied — and COMPUTED `0.85 x 32,768` = 27,853 against a cold maximum of **27,802 measured** is 51 tokens
   over, so the clamp is load-bearing, not cosmetic. Nobody has bisected what a cold request just ABOVE that
   limit does (clean 400, or an OOM kill), and that answer decides how close the advert may sit. Vaayu settles
   it before shipping field 1.

1. **Advertise the cold-first-request limit as a derived number**, so §5.2's literal can be deleted. The
   technique already exists in Vaayu and is already used for an advertised hint: `batch.py:502`
   (`_width2_admits`) dry-runs the real admission guard (`_assert_context_fits`) to derive the N>1 batching
   hint on `/v1/models` and `/health`. The same dry-run can establish the largest prompt admission accepts, as
   a derived figure rather than D2's un-bisected measurement. Design is not settled yet; the cost of probing
   the guard (its refusal path runs `gc.collect()`, which the server freezes gc to avoid) is the open
   question.

2. **Fix Vaayu's own stale documents.** Vaayu's `config_local.py:81` and its D7 design doc
   (`2026-11-25-D7-verify-ceiling-design.md:90`) both predict Rudra compacting at `0.85 x 32,768 = 27,853`,
   i.e. they assume Rudra reads `max_seq_len`. That stopped being true when D5 shipped, and Vaayu's own
   host-RAM floor arithmetic is keyed to it. Vaayu's error, Vaayu's fix.

**D7 waits for 5.1 + 5.2.** Running it against the current trigger would measure a conservative read of the
contract and credit or blame the ceiling raise for it.

---

## 7. One thing worth Rudra's judgement, not an ask

Vaayu is not asking for this and has not decided it — but Rudra owns the compaction policy and should see the
prices.

From the two cost laws fitted on the 2026-11-24 run (rms 2.1 s over 41 requests):

- `TTFT = 12.8 s + 3.6 s + 6.70 ms x new_positions`
- `decode = 0.504 s/token` flat

**MEASURED**, from that run: each of the three compactions cost 372 / 385 / 368 s — about **375 s** each,
1125 s total, 19 % of the wall clock. (`summary_max_tokens = 250` should cut the decode share: Rudra's own
`schema.py:162` estimates 885 s → ~380 s across all three.)

**COMPUTED** from the TTFT law, at the trigger sizes §4.4 actually puts in play: a full prefix miss costs
`12.8 + 3.6 + 0.0067 x new_positions`, i.e. ≈ **130 s** at 17,000 positions and ≈ **150 s** at 20,000.

So on these numbers, compacting to stay inside the pooled chain is roughly **2.5x the cost of simply taking the
miss** — provided the chain is still under `max_seq_len` (32,768, and the advert is nowhere near it), where the
penalty is a slow request rather than an HTTP 400.

Three things cut against reading that as "never compact", which is why it is a note and not an ask:

- compaction shortens every *subsequent* turn, so it is an investment, not a pure cost;
- exceeding the pool's capacity can collapse reuse to **zero** rather than degrade it (Vaayu row 31: at a
  7.4 k chain a turn-2 match fell from 7422/7517 to 44/7517 and TTFT went 25.0 s → 51.3 s);
- the pool's eviction loop keeps one entry regardless of budget, so an over-long chain also pressures host RAM.

The question Vaayu would put to Rudra: **should a pool-capacity number be driving the compaction trigger at
all, or should it drive only Rudra's expectation of prefix reuse, with compaction driven by the request-size
limit?** They are different boundaries with very different prices, and one number carries both today.

---

## 8. What Vaayu would like back

1. Confirmation that 5.1 and 5.2 land together, or that both are held.
2. Which form 5.2 takes — the interim literal now, or waiting for Vaayu's derived field.
3. **WITHDRAWN — no answer needed.** This asked whether Rudra could consume a floor, and whether it could
   re-read the advert mid-run and rebuild a role's window without restarting. §6.0's design answers both by
   removing the need: the advert becomes boot-stable, so latching it once is correct and there is nothing to
   re-read. Rudra should NOT spend work on either. (If Rudra happens to know the answer to the mid-run
   question, Vaayu is still curious — but it gates nothing and should not be built for.)
4. Rudra's read on §7, if Rudra has one. No answer needed to unblock anything.

Vaayu will report back when §6.0's shape and §6.1's cold-limit advert are designed, with their field shapes,
before shipping either — the same commitment §22 made and kept for `safe_prefix_chain`.
