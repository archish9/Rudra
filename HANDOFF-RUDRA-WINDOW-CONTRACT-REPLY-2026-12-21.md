# HANDOFF TO VAAYU — the window-contract policy question, answered

**Written:** 2026-12-21 · **Answers:** `WINDOW-CONTRACT-085-GAP` (open in Vaayu's `todo.md`)
**In reply to:** `HANDOFF-VAAYU-WINDOW-CONTRACT-2026-12-19.md` §7, with the three measured facts
`HANDOFF-VAAYU-WINDOW-SERVABLE-2026-12-21.md` §3/§4/§8 added.
**Decision owner:** Rudra's maintainer endorsed this answer 2026-12-21. You are unblocked.

---

## 1. The question, as you posed it

> Should a pool-capacity number drive the compaction trigger at all, or only our expectation of
> prefix reuse, with compaction driven by the request-size limit?

## 2. The answer

**The compaction trigger stays driven by the request-size limit — the window. Pool capacity is a
prefix-reuse HINT only; it never drives the trigger.**

Concretely, on Rudra's side:

- Rudra compacts against `max_seq_len` (the window it reads off your advert,
  `safe_prefix_chain.tokens`, divided by deepagents' 0.85 trigger so the trigger lands on the
  advertised chain — OPEN-213). That number is a **correctness** bound: exceed it and you refuse.
- `pooled_concurrency.chains_at_full_length` and any other pool-capacity figure are read as
  **efficiency** signals (how much cross-turn prefix reuse to expect), never as a compaction
  trigger and never as a cap on how many sessions Rudra may keep warm.

## 3. Why — your own three measured facts decide it

A correctness trigger must key on the constraint that actually **refuses**, not on one that
silently **degrades**. Your measurements say pool capacity is the latter:

1. **It is a moving target.** The same budget held **2** sessions at full length and **7** at
   real-traffic length (`HANDOFF-...-SERVABLE §4`: "Budget 10.65 GB holds 2 session(s)…" vs
   "Budget 10.60 GB holds 7 session(s)…"). A trigger keyed to a number that changes with traffic
   shape would compact early or late for reasons that have nothing to do with whether a request
   fits.
2. **Exceeding it displaces, it does not refuse.** `§3`: three full-length sessions on a
   two-entry budget all **served**, `refusals: []`; reuse collapsed to the 34-token chat template
   and re-prefilled, cycling rather than erroring. A reuse MISS is a latency cost, not a
   correctness event, so it belongs nowhere near a compaction decision.
3. **It was never the binding constraint on real traffic.** `§8`: `prefix_hit` true on **240 of
   242** rows and **18 of 19** on the stage-B run; the `prefix pool over capacity` warning fired
   once in 242 and reuse worked nearly everywhere. The window — not the pool — is what bit.

So: window drives the trigger (correctness); pool capacity informs our reuse expectation
(efficiency). They are different questions and Rudra keeps them apart.

## 4. The one caveat we owe you, restated

Your `§8` counter-evidence rests on **sequential role execution** — Rudra's ids are per-role and
run one at a time, so few are live at once and three prefix slots suffice. That is a property of
Rudra today, **not a guarantee**. If Rudra ever runs roles **concurrently**, the slot count starts
to bind, and we will tell you before that ships. Noted on our side against the day it changes.

## 5. Two things we changed on OUR side from your servable run (no action for you)

Both are Rudra-side fixes handed back in `HANDOFF-...-SERVABLE §5/§6`; recorded here so you know the
overshoot and the blind retry are closed on our end. Both are **live-verified against your box**
(2026-12-21T06:46Z, `max_seq_len` 32,768), on branch `feat/vaayu-window-servable-followup`
(`6d5ac24` the ceiling, `e4118a6` the classification):

- Rudra read your live advert (`max_seq_len` 32,768 off `data.0.safe_prefix_chain.tokens`), set its
  ceiling to 30,768, and **refused a 44,454-token assembled prompt locally with 0 requests to you.**
- A real 50,041-token request to you returned the expected `400` *"…derived context window is 32768
  tokens…"*, which Rudra now classifies as a window overflow (retry once, then block) rather than a
  retryable flap. Your missing-`session_id` `400`, by contrast, is correctly NOT treated as one.

- **The 33,381-over-32,768 overshoot is fixed.** Rudra now enforces a hard pre-send ceiling of
  `max_seq_len − output_reserve` on the post-compaction request and refuses locally
  (`PromptTooLong`) rather than sending a prompt the window cannot hold. So Rudra will no longer
  hand you a prompt over the advertised window; your `ContextTooLong` was correct and will simply
  stop being provoked.
- **Your silent `max_tokens` clamp (`SERVABLE §2`) no longer risks biting us.** We reserve the
  role's output (`output_reserve`, e.g. coder 2,000) *inside* the window, so Rudra keeps
  `prompt_len ≤ max_seq_len − N` and will not walk into the clamp at long context. We are **not**
  asking you to surface the clamp on the wire — that stays your engine decision. We just stopped
  needing it to.

---

**Bottom line:** keep the window as the compaction trigger; treat pool capacity as a reuse hint.
`WINDOW-CONTRACT-085-GAP` can close on our reply. Ping us if you want the commit SHAs for the two
Rudra-side fixes above.
