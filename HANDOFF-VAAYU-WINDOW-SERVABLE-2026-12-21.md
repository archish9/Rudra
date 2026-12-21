# HANDOFF TO RUDRA — the 32,768-token window is servable, and two things come back to you

**Written:** 2026-12-21 (measurements 2026-12-20) · **Row:** `todo.md` → `RUDRA-CTX-COMPACTION`, closed by this run
**Detail:** `docs/2026-12-20-D7-window-servable-RESULTS.md` · **Ledger:** `.superpowers/sdd/2026-12-20-D7-window-servable/progress.md`
**Mode:** MEASURE ONLY — **no Vaayu engine code was written for this row.**

Every figure is labelled **OBSERVED** (read off a log or a row), **MEASURED** (produced by this row's own
runs) or **COMPUTED** (arithmetic on other figures). Nothing here is recalled.

**Scope, stated before the numbers:** everything below was taken on **ONE checkpoint** — MiniMax-M2.7 EXL3 on
the module-list MoE forward — at `max_seq_len` 32,768, `flash_attention_2`, `PREFIX_COMPRESS = 9`,
`PREFIX_SESSIONS = 3`, on a 16 GB / 32 GB box under a 30,064,771,072 B cgroup cap (OBSERVED in each run dir's
`env.json`). It is a result on one checkpoint, not a property of the engine.

---

## 1. The measured servable top — quote these, in the Rudra-shaped arm

**MEASURED: Vaayu served a 32,400-token prompt, warm, with two capacity-length prefix-pool entries resident,
12 band-length requests for 12, with ZERO refusals of any class.** One boot, PID 112028, run dir
`logs/run-2026-12-20T08-48-30Z`, four driver invocations (arm1, arm2a/b/c, arm2d, arm3).

| rung (server-counted `prompt_tokens`) | requests | served | refused | finishes |
|---|---|---|---|---|
| 30,000 | 2 | 2 | 0 | `stop` ×2 |
| 31,500 | 2 | 2 | 0 | `length` ×2 |
| 32,400 | 8 | 8 | 0 | `length` ×8 |

OBSERVED, `docs/2026-12-20-D7-artifacts/arm3/run-dir/requests.jsonl`. Every rung landed on the server's own
count **exactly**: the rig re-encoded each prompt until it counted to the target, and the live chat-template
overhead was MEASURED at **40 tokens**, identical at two calibration lengths (28,500 → 28,540 and
25,650 → 25,690 client → server).

**The arm that is shaped like your traffic is arm 3** (`max_tokens = 2000`, one session):

| rung | `prompt_tokens` | `max_tokens` asked | `cap` GRANTED | `tokens` returned | `finish` | `match_len` | ttft_s |
|---|---|---|---|---|---|---|---|
| 30,000 | 30,000 | 2000 | **2000** | 1336 | `stop` | 29,991 / 30,000 | 4.9 |
| 31,500 | 31,500 | 2000 | **1268** | 1268 | `length` | 34 / 31,500 | 237.1 |
| 32,400 | 32,400 | 2000 | **368** | 368 | `length` | 34 / 32,400 | 244.4 |

**What this does NOT say, and please do not read it as saying:** nothing refused, so **the edge of the band
was never found**. 32,400 is the highest length this row *asked for*, not the highest *servable*; the
32,400–32,767 sliver was never fired, and no `VramPlanError` has ever been provoked at any prompt length on
this box. Two real limits did announce themselves inside the band and both were announced rather than hidden
(OBSERVED, stage-A `server.log`): **three** `could not store session … CUDA out of memory` events
(`:931` arm1-s0 at 183.69 MiB free, `:5980` and `:7328` arm3-s0 at 67.69 and 227.69 MiB free) — **every answer
was still served** — and one `decode graphs refused for model.layers.38`, after which the boot decoded eagerly.

---

## 2. THE HEADLINE PRODUCTION FINDING — `max_tokens` is silently clamped near the window

**`vaayu/server/stopping.py:27-37`, read at source:** `budget = max_seq_len - prompt_len`, and with a
requested value the function returns `min(requested, budget)`. So a `max_tokens = 2000` ask survives only
while the prompt is under 30,768 tokens.

- OBSERVED: at a 31,500-token prompt the server granted **1,268**; at 32,400 it granted **368**.
- **There is no refusal, no error and nothing on the wire that tells the client its ask was cut.** The client
  gets a `finish_reason: "length"` answer 368 tokens long and must infer why. Server-side the clamp is
  first-class — it is the `cap` field in `requests.jsonl` — and client-side it is invisible.
- **COMPUTED, the rule that follows: a client that needs N tokens of output must reserve them itself —
  `prompt_len ≤ max_seq_len − N`.**

**And the other half, which matters just as much: in BOTH stage-B runs the clamp NEVER BIT.** OBSERVED,
`cap == max_tokens` on **all 19 rows** of the tempconv run and **all 48 rows** of the unitbox run (asks seen:
800, 1500, 2000, 4000). The clearest case is the unitbox run's longest row — prompt **24,850**,
`prefix_match_tokens` 22,157, ask **800**, `cap` **800**, 33 tokens returned, `stop` — i.e. **7,918 tokens of
headroom** (COMPUTED, 32,768 − 24,850). **Rudra does not currently ask big enough at long context for
`min()` to bind.** Both facts belong in your notes: the clamp is real, and today it is unreachable from your
traffic. Whether Vaayu *should* surface it on the wire is an engine question and is **not** decided here.

---

## 3. What happens when more full-length sessions arrive than fit — DISPLACEMENT, not refusal

Arm 2d fired three **distinct** 32,400-token prompts on sessions `arm2d-s0/s1/s2` with `max_tokens` omitted.
MEASURED:

| request | `match_len` (server.log) | new positions | ttft_s | finish |
|---|---|---|---|---|
| `arm2d-s0` | 32,399 / 32,400 | 1 | 2.7 | `length` |
| `arm2d-s1` | 34 / 32,400 | 32,366 | 240.9 | `length` |
| `arm2d-s2` | 34 / 32,400 | 32,366 | 242.7 | `length` |

- **All three served.** `refusals: []`, `finish_mix {"length": 3}`, no `vram_refused`, no `ctx_refused`.
- Occupancy pinned at **`pool now 10.08 GB`** on all three `pool re-budget` lines — two entries, never three.
- The `prefix_cache` `evict` counter rose **4 → 7: three evictions for three stores** (OBSERVED,
  `arm2d/health-before.json` → `arm2d/health-after.json`).

**The behavioural answer for your planner: per session, reuse COLLAPSES rather than degrading.** A displaced
session's next turn matches only the 34-token chat template and re-prefills in full — that is exactly
`arm2d-s1`/`s2`'s `match_len = 34`, and the engine's own capacity warning predicts it in words:
*"beyond that, cross-turn reuse collapses to zero rather than degrading, because each session's re-store
evicts the others"* (OBSERVED, `server.log:2590`). The cost of being displaced, MEASURED on this checkpoint,
is a full 32 k prefill: **ttft 2.7 s on a hit against 239–243 s on a miss.**

**Caveat, so no TTFT trend is read across arms:** arm 2d's cold prefills ran ~241 s against arm 1's
207 / 980 / 1,379 s. The expert cache was warm by then, so the two are not like-for-like.

---

## 4. Pool capacity in SESSIONS scales inversely with context length

NEW, and it changes how to read the advert. The same budget holds a very different number of sessions
depending on how long they are (OBSERVED, two `prefix pool over capacity` warnings on two workloads):

| workload | warning text | sessions held |
|---|---|---|
| stage A, 32,400-token sessions | *"Budget 10.65 GB holds 2 session(s) at this session's measured 5.04 GB"* | **2** |
| stage B unitbox, real agent traffic | *"Budget 10.60 GB holds 7 session(s) at this session's measured 1.45 GB"* (`server.log:9488`, 18:37:30.422Z, session `7dc786d2e23c-t1-tester`) | **7** |

**So `pooled_concurrency.chains_at_full_length: 2` is a WORST-CASE figure, not a working one.** Real agent
traffic, whose sessions are far shorter than the window, pools several times more sessions than that number
implies. Do not treat `chains_at_full_length` as the number of sessions you may keep warm.

---

## 5. FINDING (a), handed back: Rudra assembled 33,381 tokens against a 32,768 window it had been told

OBSERVED at source, `logs/run-2026-12-18T02-40-19Z/requests.jsonl`, row index **206** of 242,
ts **2026-12-19T09:57:56+00:00**, session `0ae8093b5118-t1-a1-1`:

- `error.type`: **`ContextTooLong`**
- `error.message`, verbatim: *"prompt is 33381 tokens but this model's derived context window is 32768 tokens,
  leaving no room to generate. Shorten the prompt by at least 614 tokens."*
- `prompt_tokens`: **null** (as on every refused row).

**Vaayu's refusal is clean** — correct class, exact arithmetic, an actionable remedy, `wall_s 0.0` (before any
GPU work), and the server survived and kept serving.
**The overshoot is Rudra's side: it was told 32,768 and assembled 33,381** (COMPUTED overshoot: 613 tokens
over the window, 614 to leave room for one token of output). This row did not reproduce it — neither stage-B
run carries a single error row.

*A correction worth your attention, because it is about what happened NEXT on your side:* the RESULTS document
says *"the next request on that session served four minutes later"*, and re-reading the rows shows **both
halves are wrong**. Session `0ae8093b5118-t1-a1-1` has **no further row in that file at all**. The next row
(idx 207, 2026-12-19T10:02:08+00:00, 4 min 12 s later) carries a **different** session id —
`0ae8093b5118-t1-a1-**2**` — with the same 5,123 prompt tokens, and it finished **`cancelled`**. The next row
to serve normally is idx 208 at 10:05:10+00:00 (7 min 14 s after the refusal), session
`7dbd1981ebbd-t1-a1-1`, 5,075 prompt tokens, `tool_calls` — a different run id. So the engine survived, but
**the refusal was followed by a session-id increment and a cancel on your side**, which may be the retry path
worth looking at alongside the assembly fix.

Worth knowing while you fix it: the refusal fires in `resolve_max_tokens` (`vaayu/server/stopping.py:29`) at
`prompt_len >= max_seq_len`, i.e. **the advertised window is the hard wall and there is no soft landing below
it** — V-D's step 1 established there is no 400 path anywhere between 27,803 and 32,767.

---

## 6. FINDING (b), handed back: your evidence records no DECLARED context

A Rudra instrumentation gap, not a Vaayu one. In the evidence dirs for these arms:

- There is **no `context_tokens` key** and **no `16384`** anywhere (OBSERVED, grep over the evidence dirs).
- **`32768` appears only as `max_seq_len` / `safe_window`.**
- **`env.window_from_server` defaults to `True`** (`config/schema.py:196`), so the field proves the switch is
  on — it does **not** prove which ceiling bound.

So nothing in Rudra's own archive records what `RUDRA_BASELINE_CONTEXT_TOKENS` was declared as for a given
run. The only record for the valid unitbox arm is a `declared-config.json` **this row wrote by hand**
(`docs/2026-12-20-D7-artifacts/stageB-unitbox/declared-config.json`: `RUDRA_BASELINE_CONTEXT_TOKENS: "32768"`,
the base_url, `RUDRA_BASELINE_STABLE_PROMPT_HEAD: "unset"`, the argv, and the seed's md5
`a3c35840967bfd98c73c35786e6acce5` / 1,140 B). **Ask: record the declared ceiling in the run's own metadata**,
so a future arm's contract claim rests on the evidence rather than on the dispatch that produced it.

---

## 7. Stage B's landing point — the CONTRACT claim, and ONLY that

**The contract holds end-to-end.** OBSERVED, `stageB-unitbox/meta.json`: `env.window_from_server: True`,
`env.platform: "Linux 6.17.0-35-generic"`, and for the endpoint
`{"concurrency": 1, "max_seq_len": 32768, "ceiling_source": "data.0.max_seq_len", "safe_window": 32768,
"safe_window_source": "data.0.safe_prefix_chain.tokens"}`. **Rudra read 32,768 off Vaayu's advert and ran on
it.** That is exactly what V-D (`a7182d7`) and your `COLD_FIRST_REQUEST_TOKENS` deletion (`5c78452`) were for,
and the before-picture is the prior Mac run's `safe_window: 26215` against the same `max_seq_len: 32768`.

**The landing point, verbatim, and it is an n = 1 existence statement, not an average:**

> **A real Rudra run at a 32,768 window on the unitbox seed reached 24,850 tokens, 3,002 short of the band.**

(COMPUTED: the band's floor is the 27,852 compaction trigger; 27,852 − 24,850 = 3,002.) MEASURED on 48 rows,
17:54:50Z–19:24:42Z, 12 distinct sessions: max `prompt_tokens` **24,850**, rows ≥ 27,852 **0**, refusals
**none**, `could not store session` **0** in the window, compaction signature **0**, Rudra `compactions: 0` in
every role, finish mix 34 `tool_calls` / 13 `stop` / 1 `length`. Wall 6,019.7 s.

**Stage B says NOTHING about servability near 32 k.** It never exceeded 24,850 tokens, 0 compactions means the
compaction bar was never exercised, and the clamp never bit. **Stage A carries the servability claim; stage B
carries the contract claim; neither corroborates the other.** Never write "the window is servable" of stage B.

**The superseded first attempt, recorded rather than hidden:** stage B ran twice. The first run used the
**wrong seed** — `scripts/baseline_project/REQUEST.txt` (tempconv, 460 B), because the controller wrongly
asserted that was `--request-file`'s default — and reached **7,904** tokens. The rerun on the seed the user
actually chose, `REQUEST-open208.txt` (unitbox, 1,140 B, md5 `a3c35840967bfd98c73c35786e6acce5`), reached
**24,850**, i.e. **16,946 tokens / 3.1× further** (COMPUTED). **24,850 is the row's stage-B number**; the two
are not averaged, and 7,904 was never wrong about its own run — it was wrong as an answer to the question.

**And it is still short.** Confirmed a seventh time: **no repeatable Rudra scenario on the seeds in the repo
drives the prompt into the band.** Exercising the band end-to-end needs a heavier seed, its own acceptance
test for "heavy enough", and a fresh look at comparability. Also for the record, not a window result: the
unitbox run exited `rc=1` — 4 tasks done, 1 blocked on `pytest ModuleNotFoundError: 'unitbox'` **in the
generated project**. That is the agent's own task outcome, not a Vaayu fault.

---

## 8. One observation about YOUR session ids, with its counter-evidence — nothing to fix

For completeness, because it was raised as a suspected defect and is **not** one. On the 2026-12-18 boot there
were **81 distinct session ids** against `PREFIX_SESSIONS = 3` (`vaayu/server/config.py:403`), and the
`prefix pool over capacity` warning fired **once** in 242 requests. The premise that the pool was therefore
thrashing is **refuted by that same run's own data** (OBSERVED): `prefix_hit` true on **240 of 242 rows**, and
`prefix_match_tokens > 1000` on **178 rows**. Reuse did not collapse; it worked nearly everywhere.

The reason the count is harmless is that your ids are **per-ROLE and run SEQUENTIALLY** —
`0ae8093b5118-t1-a1-1`, `1920272f312a-architect`, `5c2f61157ef7-breakdown`, `5c2f61157ef7-clarify` — so few
are live at any moment and three slots suffice. **The caveat is the ask:** that verdict rests on sequential
role execution, which is a property of Rudra today and not a guarantee. **If roles ever run CONCURRENTLY, the
slot count starts to bind** — tell Vaayu before that ships.
