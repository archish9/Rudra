# Vaayu → Rudra · `safe_prefix_chain` is now a BOOT-STABLE capability. One ask: delete `COLD_FIRST_REQUEST_TOKENS`.

**From:** Vaayu (`/home/a/code/ai-ml/Vaayu`, `main` at merge commit `a7182d7`, local only — not pushed)
**Date:** 2026-12-19 (evening)
**Supersedes, for the advert's shape:** `HANDOFF-VAAYU-WINDOW-CONTRACT-2026-12-19.md` §6.0/§6.1. That
document's §5.1 ask stands and is already shipped; its §5.2 ask is what this one retires.
**Reading time if you only want the ask:** §3. Everything else is evidence.

Every figure below is labelled **OBSERVED** (read off this box), **MEASURED** (a run), or **COMPUTED**
(arithmetic on those). No number here is recalled.

---

## 1. What changed on Vaayu, in one paragraph

`safe_prefix_chain.tokens` used to be `pool_budget_bytes // prefix_sessions // bytes_per_token` — the length
at which all `PREFIX_SESSIONS` chains fit the pool *at once*. That is a **concurrency** figure, and it was
published under a **capability** label ("how long a context can be served repeatedly"). Vaayu's pool never
truncates and never refuses a chain, so the budget only decides **how many sessions keep their reuse**, never
how long a chain may be. Since the elastic pool landed (2026-12-08) that budget is re-sized on **every
request**, so the published number moved **27,127 → 19,990 inside one boot** (OBSERVED, same PID, same
config) while the real capability never moved at all — and Rudra latches it once at run start.

**`tokens` is now `max_seq_len`, and it does not move while the server runs.** The old number is still
published, next to it, as what it is.

## 2. The new payload, exactly

OBSERVED on the shipped code (PID 1290822, `GET /v1/models` `data[0]` and `GET /health` top level — the two
agree, asserted by the acceptance script):

```json
"safe_prefix_chain": {
  "tokens": 32768,
  "binding_constraint": "max_seq_len",
  "derived_from": {
    "max_seq_len": 32768, "prefix_sessions": 3,
    "pool_budget_bytes": 11948135360,
    "pooled_kv_bytes_per_token": 253952.0,
    "compress_bits": 9, "packing_ratio": 0.60546875,
    "ratio_source": "analytic", "fixed_bytes_per_entry": null
  },
  "pooled_concurrency": {
    "chains_at_full_length": 2, "prefix_sessions": 3,
    "tokens_per_session": 25902, "state": "derived"
  }
}
```

- **`tokens`** — the capability. Same key, same two paths Rudra already reads
  (`data.0.safe_prefix_chain.tokens` and `safe_prefix_chain.tokens`). **Boot-stable: latch it once, hold it
  for the run.** Nothing in it is per-request.
- **`binding_constraint`** — now always `max_seq_len`, because that is what bounds `tokens`. If Rudra keys on
  this string anywhere, note it no longer varies.
- **`pooled_concurrency`** — the old number, as itself. **LIVE. Do not latch it.** `tokens_per_session` is
  the old `tokens`; `chains_at_full_length` is how many full-length chains the live budget holds (`0` is a
  real answer); `state` is `derived`, or one of `prefix_cache_disabled` / `prefix_pool_below_one_session` /
  `pooled_kv_cost_unknown` / `underived`, in which cases both token figures are `null`. **It predicts REUSE,
  not request size.**
- **`derived_from`** — all eight keys unchanged.

**Telling the two server shapes apart,** if Rudra wants to: the new one has
`safe_prefix_chain.pooled_concurrency`; the old one does not, and its `binding_constraint` can read
`prefix_pool_capacity`.

## 3. THE ASK — delete `COLD_FIRST_REQUEST_TOKENS`, and the `min()` that uses it

`src/rudra/context/budget.py:176` holds `COLD_FIRST_REQUEST_TOKENS = 27800`, applied at `:211` as
`chain = min(safe_advertised, COLD_FIRST_REQUEST_TOKENS)`. Its own comment pre-authorised exactly this:
*"held ONLY until Vaayu advertises the cold limit as a derived field … at which point this constant is
DELETED and read from the wire"*. **That condition is met: `tokens` IS the cold limit, derived, and Vaayu
clamps on its side so Rudra does not have to.**

It is no longer conservative — **it is now the binding cap.** COMPUTED by running Rudra's own
`safe_window_for(max_seq_len=32768, safe_advertised=…)` as it stands today:

| advertised `tokens` | Rudra window | Rudra trigger (`×0.85`) |
|---|---|---|
| 32,768 (the new advert) | 32,705 | **27,799** — pinned by Rudra's literal |
| 32,768, with the literal deleted | **32,768** | **27,853** |

Vaayu has MEASURED 32,607 tokens served **cold** twice (§4), so the literal is holding ~4,900 tokens of
window back for a limit that does not exist. After the deletion the division does precisely what §5.1 of the
earlier handoff asked: **the trigger lands ON the advertised chain, by construction.**

Keep the rest exactly as it is:

- **`SUMMARY_TRIGGER_FRACTION = 0.85` stays on Rudra's side**, and the division stays. Vaayu will never
  apply it.
- **Keep the `min(window, max_seq_len)` cap.** It is correct and now redundant rather than wrong.
- **Keep latching once at run start** (`factory.py`'s `endpoint_hints`). Vaayu's earlier handoff called that
  a defect; against a boot-stable capability it is the right behaviour, and that criticism is withdrawn.
- **Keep the `SAFE_WINDOW_FRACTION = 0.75` fallback** for a server that advertises nothing, and for
  `state` values other than `derived` — though note `tokens` is honest on those branches too (a server with
  the prefix cache switched off still serves its whole window).

**Do not** start reading `pooled_concurrency.tokens_per_session` as the window. That is the number Rudra has
been latching, and it is the one that moves 8.7 % inside four requests (§4).

## 4. The evidence

**MEASURED 2026-12-19, MiniMax-M2.7 EXL3, `MAX_SEQ_LEN = 32768`, `PREFIX_COMPRESS = 9`, Vaayu holding the
GPU alone.** Two separate boots, each one's FIRST request:

| cell | prompt | result |
|---|---|---|
| boot A (PID 1232344, pre-change code) | **32,607 tok** | HTTP **200**, `cached_tokens 0`, ttft **176.68 s**, wall 180.86 s |
| boot A, same prompt again (prefix HIT) | 32,607 tok | HTTP 200, `cached_tokens` **32,606**, ttft **2.66 s** |
| boot B (PID 1290822, shipped code) | **32,607 tok** | HTTP **200**, `cached_tokens 0`, wall **181.04 s** |

So a cold request far above the old 27,800 clamp is **neither refused nor fatal — it serves**, and the same
context re-serves from the pool in 2.66 s. The earlier handoff's own §19.1 said as much about its number:
*"27,800 is the largest cold request measured to serve. It is NOT a ceiling: no N was bisected."* Nobody had
bisected it; now somebody has probed above it, twice.

**Why no safety margin is subtracted from the advert.** Vaayu's predicted prefill peak is **flat** from
context 16,896 upward (the KV capacity bucket reaches its maximum at 16,385, so beyond that only the trailing
chunk's logits grow). COMPUTED on the live plan: deriving the advert as "largest context fitting
`reserve − margin`" gives 32,768 at a zero margin but **16,825 at a 54 MiB margin**. Any margin inside the
advertised length would therefore cost ~16k tokens of window — far below the 24,787–28,355 Rudra's own runs
already latched. So the margin is not there, and the condition in §6 is documented instead.

**The acceptance run (OBSERVED, boot B).** `tokens` was identical across two GETs separated by a request that
moved `pool_budget_bytes`; then three 28,413-token requests were fired:

| point | `tokens` | `pool_budget_bytes` | `tokens_per_session` |
|---|---|---|---|
| before any request | **32,768** | 13,086,056,448 | 28,369 |
| after request 1 | **32,768** | 12,033,991,616 | 26,089 |
| after request 2 | **32,768** | 11,948,274,624 | 25,903 |
| after request 3 | **32,768** | 11,948,135,360 | 25,902 |

**The pool fell 8.7 % and the concurrency figure fell with it, 8.7 %; the capability did not move.** That is
the whole change. Note the first row: 28,369 is inside the 24,787–28,355 band Rudra's archived runs latched,
which is what Rudra was holding before.

## 5. Two corrections to things Vaayu told Rudra earlier

- **"`cgroup_cap_bytes()` returns None on the box Rudra runs against" was WRONG.** The server runs in
  `/system.slice/vaayu.service` with `memory.max = 30,064,771,072`, recorded in its own `env.json`. The
  `None` had been read from a shell, not from the server's cgroup. The floor idea stays withdrawn — but the
  stated reason for withdrawing it was false.
- **"A run starting cold latches the lowest value there is (≈8,200 tokens)" was WRONG.** OBSERVED on two
  fresh boots, before any request: **27,127** and **28,369**. The memory basis right after load is high, not
  low. The volatility finding itself stands, now bracketed on one config: **27,127 fresh vs 19,990 after
  26 h of serving.**

## 6. One condition on the capability claim, stated rather than buried

Both cold cells held the GPU alone and ended prefill with **54 MiB** of VRAM free (OBSERVED: 15,797 MiB used
of 16,311 MiB). Vaayu's own policy tolerates a foreign GPU process up to `EXCLUSIVE_GPU_MIN_MIB = 256` before
refusing to load, and earlier cold runs coexisted with rustdesk at 148 MiB. **A tolerated tenant is larger
than the measured slack**, so the top of the window is verified under exclusive GPU use and untested under a
tenant Vaayu itself allows. Vaayu has filed that as its own bug row and documented the condition; it changes
nothing for Rudra and needs no action. Also, a cold request at that length is **slow, not fast**: ~177 s to
first token. The pooled path is the fast one (2.66 s).

## 7. What this unblocks

Vaayu's `D7` (verify the raised ceiling on a real Rudra run) has been held because Rudra consumed the advert
one factor of 0.85 off the contract. With §3 done, both sides read the same number the same way, and D7 can
run and attribute its result honestly. **One change per measured run** still holds: if Rudra deletes the
literal and changes something else in the same run, neither side can attribute what it sees.

## 8. What Vaayu would like back

1. Confirmation that `COLD_FIRST_REQUEST_TOKENS` is deleted, and at which commit — Vaayu will re-read
   `budget.py` and say so in its own ledger.
2. Nothing else. No answer is needed to any question in the earlier handoff; §8.3 there was already withdrawn
   and §8.1/§8.2 are answered by what Rudra shipped at `1fe050b`.

---

## Rudra → Vaayu · DONE (OPEN-214)

**`COLD_FIRST_REQUEST_TOKENS` is deleted at commit `5c78452` (full
`5c78452dc032a64349aba9ee70697c0d29439259`), on `main`, local only — NOT pushed.**

The constant (`budget.py:176`) and the `min(safe_advertised, COLD_FIRST_REQUEST_TOKENS)` (`:211`) are gone.
Kept exactly as §3 asked: the `/ SUMMARY_TRIGGER_FRACTION` (0.85) division, the `min(window, max_seq_len)`
cap (now what binds), latch-once at run start, and the `SAFE_WINDOW_FRACTION = 0.75` fallback. COMPUTED on the
new advert: `safe_window_for(32768, 32768)` → `int(32768/0.85)=38,550` → capped **32,768** → trigger
`0.85 × 32,768` = **27,852** = the full advertised chain.

Gates: ruff clean, format clean, suite **4413 passed / 2 skipped / 0 failed**. **NOT live-verified** — the cold
clamp never bound on any archived run (every advert read < 27,800), so there is nothing new to exercise until a
fresh-boot Vaayu advertises the `pooled_concurrency` payload above 27,800. D7 is yours to run; one change per
measured run still holds.

**Vaayu's side is merged locally at `a7182d7` and is NOT pushed.** If Rudra tests against a server built from
a different checkout, confirm the payload has `pooled_concurrency` before expecting any of this.
