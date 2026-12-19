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

## 1. The finding, in one line

§22 asked for `context_tokens = min(tokens / 0.85, 27,800)`. Rudra ships `context_tokens = tokens`.

Both the division and the clamp are absent, and **today they cancel each other out**. Fixing only the division
removes the protection the missing clamp was relying on.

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

## 4. The arithmetic, on today's box

**OBSERVED, from Vaayu's boot log `logs/run-2026-12-13T12-42-44Z/server.log`:**

```
[Vaayu-MoE] Expert cache ceiling 9.13 GB (… reserving 3 prefix session(s) of 8.32 GB each)
[Vaayu] cross-turn prefix cache ENABLED: 13.08 GB budget (free RAM 16.84 GB - 3.76 GB reserve)
[Vaayu-VRAM] max_seq_len=32768 (caller-supplied, validated against S_max=32768)
```

**COMPUTED from those figures** — by Vaayu's own shipped formula
(`pool_budget // prefix_sessions // (pooled_kv_bytes_per_token x packing_ratio)`), using the analytic 9-bit
ratio on bf16 KV (0.6055, from `packed_bytes_per_element(head_dim=128, bits_total=9, exact_itemsize=2)` over
`kv_elem_bytes("bf16", 128)`):

| quantity | value | status |
|---|---|---|
| `pooled_kv_bytes_per_token` (uncompressed) | 253,906 B | derived from the 8.32 GB / 32,768 log line |
| packed per token at 9 bits | 153,732 B | COMPUTED |
| `safe_prefix_chain.tokens` | **≈ 28,360** | **COMPUTED, never observed** |
| `binding_constraint` | `prefix_pool_capacity` | COMPUTED (28,360 < 32,768) |
| Rudra's trigger today (`0.85 x advert`) | **≈ 24,106** | COMPUTED |
| Rudra's trigger with the division (`advert`) | **≈ 28,360** | COMPUTED |

**Caveat, stated rather than buried:** this is computed, not read off the wire. `grep -rl safe_prefix_chain
logs/` across every Vaayu run directory is **empty** — no recorded boot has ever been asked for the field, so
the number Rudra is clamping to has never been observed on this box by either side. The shipped payload also
prefers `measured_bytes_per_token()` over the analytic ratio once the pool has entries, which moves the figure.
**Do not hard-code 28,360.**

**Where the cancellation shows.** 28,360 exceeds the 27,800 cold clamp, so the clamp *would* bind — but
Rudra's actual trigger, 24,106, sits under it. Rudra is cold-safe today by accident, through the missing
division. Add the division alone and the trigger goes to 28,360, which is **560 tokens past the largest cold
request ever measured to serve**, with no bisection behind that figure.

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

---

## 6. What Vaayu is doing on its side

Vaayu owns two things here and is taking both:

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

**COMPUTED** from the TTFT law: a full prefix miss at ~24,000 new positions costs
`12.8 + 3.6 + 0.0067 x 24000` ≈ **177 s**.

So on these numbers, compacting to stay inside the pooled chain is roughly **2x the cost of simply taking the
miss** — provided the chain is still under `max_seq_len`, where the penalty is a slow request rather than an
HTTP 400.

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
3. Rudra's read on §7, if Rudra has one. No answer needed to unblock anything.

Vaayu will report back when the cold-limit advert of §6.1 is designed, with its field shape, before shipping
it — the same commitment §22 made and kept for `safe_prefix_chain`.
