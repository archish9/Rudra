# Baseline run (OPEN-196)

Rudra's own repeatable, archived **"before"** against Vaayu's current serving
configuration. Every later item in the Vaayu cost-reduction programme (plans
05–11) is measured against *this archive*, not against the design's §7
arithmetic — those prices were fitted on a 78-minute run taken before
`prefix_compress = 9` went live, and §4 of the design voids any A/B that
straddles that change.

This is a **measurement, not a feature**. The one testable unit is
`summarise()`; the run itself is the live verification.

## What it produces

    python scripts/measure_baseline.py --label <name> --repeat 3

- `scripts/out/baseline-<label>-<timestamp>.json` — the summary: one report per
  repeat, plus a `wall_seconds_spread`.
- `scripts/out/baseline-<label>-<timestamp>-run<i>-archive/` — a copy of each
  run's archive (`$XDG_STATE_HOME/rudra/runs/<slug>/<run>/`), the copy that
  outlives the temp project.
- `scripts/out/baseline-<label>-<timestamp>-run<i>.console.log` — each run's
  console output, written **outside** the project on purpose: the agent's
  virtual filesystem would otherwise read its own log as a project file.
- `scripts/evidence/<label>-<timestamp>/` — **the durable copy (OPEN-204).**
  `summary.json`, plus `run<i>/` holding that run's `meta.json`, `usage.json`,
  `ledger.json` and `debug-slice.jsonl` (the `model_call`, `notice` and `prompt`
  rows only, with each `prompt` row's ~10 k-char `system_text` dropped and the
  drop marked `system_text_omitted`). Small enough to keep forever —
  `scripts/out/open203/evidence/` is 256 KB for a whole item — and complete
  enough that `summarise()` re-run against `run<i>/` re-derives every number in
  `summary.json`.

Everything under `scripts/out/` is **gitignored** (`.gitignore:229`) and is
working state only. **`scripts/evidence/` is not** — a finished measurement
shows up as untracked in `git status`, and **it is committed with the row that
cites it.** That is the whole of OPEN-204: three measured items (OPEN-196's
`pre-r6` arms, OPEN-193-AB's six summaries + `REPORT.md` + `ab_final.json`,
OPEN-194's two baselines) lost their raw evidence to this directory being
silent, so each of those rows now carries its own numbers as claims with
nothing behind them. The headline numbers still go into the design spec's
"Baseline (measured)" section and the `TODO.md` row, because every later plan
cites them — but the row is no longer the only copy.

## The Vaayu configuration this baseline is valid against

Copied from the programme master (`docs/superpowers/plans/2026-11-25-vaayu-cost-reduction/00-master.md`):

| setting | value |
|---|---|
| model | MiniMax-M2.7 EXL3 (62 layers, 256 experts, top-8) |
| `attn_implementation` | `flash_attention_2` |
| `max_seq_len` | 32768, advertised on `/v1/models` and `/health` |
| `prefix_compress` | 9 (9-bit packed pooled KV) |
| `prefix_sessions` | 3 |
| `max_batch_size` | 1 — `/v1/models` advertises `batching.helps: false` |
| `sse_keepalive_s` | 10 |
| `require_session_id` | true |

**A run taken against a different `prefix_compress`, `attn_implementation`,
`max_seq_len` or `prefix_sessions` is not comparable to this one.** A response
served off a prefix HIT under one `prefix_compress` can differ token-for-token
from the same request served under another.

**Read the live values back, do not trust this table.** Before a baseline, and
again when comparing against it:

    curl -s https://<vaayu>/v1/models   # data[0]: max_seq_len, batching, safe_prefix_chain
    curl -s https://<vaayu>/health      # max_seq_len, safe_prefix_chain, batching_hint

What the endpoints actually expose (verified 2026-12-11):

- `max_seq_len` sits at `data[0].max_seq_len` on `/v1/models` and top-level on
  `/health`. It is what OPEN-188's reader records in `meta.json`'s `batching`
  block, as `max_seq_len` + `ceiling_source`.
- `prefix_compress` and `attn_implementation` are **not** published as their own
  keys. The live-readable truth for the compression is
  `safe_prefix_chain.derived_from.compress_bits` (= 9 here) and
  `safe_prefix_chain.derived_from.prefix_sessions` (= 3). `attn_implementation`
  (`flash_attention_2`) is a `config_local` value the endpoints do not advertise
  — record it from the box's own config, and treat it as part of what voids a
  comparison even though no GET returns it.
- `safe_prefix_chain.tokens` varies per GET (it tracks live pool capacity);
  record the value at run time, do not expect it to be stable.

The run's summary carries the `batching` block Rudra read, so the archive itself
records the `max_seq_len` / `ceiling_source` that run saw.

## How to read the summary

**Read `flags` before any of it (OPEN-205).** `flags.stable_prompt_head` and
`flags.window_from_server` are the arms the RUN recorded in its own `meta.json`;
`stable_prompt_head_requested` beside them is what the harness asked for. The
first decides whether the mutable blocks sat in the cacheable system head or on
the turn message, so **no cache ratio and no digest count below means anything
without it**; the second decides the window every "of the window" number is
measured against. `null` means an archive older than OPEN-205 — which is *not*
the same claim as `false`. **The two disagreeing means the flag never reached
the product**, which is the class of defect OPEN-207 was.

Then the reading order is `CLAUDE.md` §8a's own — follow it in this order:

1. **`run.suspended_seconds` first.** It is the only true wall clock in the
   project; every other number is blind to suspension (laptop asleep, process
   paused). A large value means no other clock can be believed.
2. **`run.wall_seconds`.** The real elapsed time, once you have weighed
   `suspended_seconds` against it.
3. **`roles.<role>.seconds / calls`** — the per-call latency, per role. If one
   role's `seconds` is ~100 % of `run.counted_seconds`, the run is
   model-latency bound and the only lever is **fewer calls**.
4. **`roles.<role>.failure_rate` = `(retries + exhaustions) / calls`** — provider
   health. **Never `retries` alone:** an exhaustion is a call that paid the full
   wait and bought nothing. `None` means the role made no calls (a rate with no
   denominator is not 0).
5. **`roles.<role>.cache_reads` before `cached_input_tokens`.** `cache_reads`
   counts the calls that reported the prefix-cache field; `0` means the server
   never reported it, **not** that nothing was cached. A summed `None` and a
   summed `0` are different claims — the summary preserves the distinction.
6. **`roles.<role>.distinct_system_digests`** — OPEN-194's whole metric: how many
   distinct system-prompt heads a role sent. One per invocation is today's
   expectation; driving it toward one per run is what 10/11 are for.
7. **`files_touched_empty_on_done`** — *the single highest-signal line.* Any
   value > 0 means a coder invocation was dispatched, paid for, and wrote
   nothing. Read the plan, not the loop.

## Which arm ran

    RUDRA_BASELINE_STABLE_PROMPT_HEAD=false python scripts/measure_baseline.py ...

**Unset is the PRODUCT default** (`stable_prompt_head = true`), read off the
`AgentConfig` field itself rather than copied as a literal — a copied literal is
exactly what drifted: until OPEN-205 an unset variable rendered `false`, so a
baseline that forgot the variable silently measured the non-default product.
An unrecognised spelling **raises before the first model call** rather than
becoming an arm.

`RUDRA_BASELINE_PONYTAIL=off|full|ultra` picks OPEN-216's `[agent] ponytail`
arm the same way: unset is the product default (`ultra`), and anything else
raises. Each run's report carries `ponytail_requested` beside `flags.ponytail`
(what the run recorded), and `project_lines`, the lines the run left in the
project outside `.rudra/` and `.venv/`.

## What voids a baseline

- **Any Vaayu config change between the two arms.** `prefix_compress`,
  `attn_implementation`, `max_seq_len`, `prefix_sessions` — read them live before
  and after; a change anywhere voids the comparison.
- **`n = 1`.** One run is not a measurement — planner nondeterminism swamps a
  small saving at n=1 (design §10). Run `--repeat 3` or more, and **state the
  number of repeats every time** a later plan compares against this.
- **`files_touched: []` on a `DONE` task** (`files_touched_empty_on_done > 0`).
  A task that was paid for and wrote nothing. Read the plan, not the loop; the
  arm is suspect.
- **Any `502`, `StreamChunkTimeout` or `RemoteDisconnected`.** Vaayu can be
  cgroup-OOM-killed mid-stream (a known Vaayu-side defect). A killed arm is not
  a slow arm — **discard it and re-run**, do not average it in.

## Checking the design's arithmetic against a baseline

`CLAUDE.md` lesson 2: *a plan document's recommended number is not evidence —
check its arithmetic against the archived run.* The two cost laws (design §2)
are `decode = 0.504 s/token` and a per-request fixed cost of ≈ 16.4 s
(`TTFT = 12.8 + 3.6 + 6.70 ms × new_positions`). For each role:

    implied_fixed_per_call ≈ (seconds − output_tokens × 0.504) / calls

If that residual is far from ~16.4 s, **say so wherever the baseline numbers are
recorded** — the laws were fitted on a different Vaayu configuration, and every
price in every later plan inherits them.

## Holding the comparison fixed

The harness pins, in the seed `config.toml.template` and the invocation,
everything a comparison needs constant: the request text
(`scripts/baseline_project/REQUEST.txt`), the project seed, `context_tokens`,
`timeout`, `max_parallel_tasks = 1`, `[decide] enabled`, and the
`--auto --allow-shell` invocation. The endpoint, model and key-var name come
from the environment (`RUDRA_BASELINE_BASE_URL`, `RUDRA_BASELINE_MODEL`,
`RUDRA_BASELINE_API_KEY_ENV`, defaulting to Vaayu), so one checkout can point
the baseline at any OpenAI-wire server **without editing a committed file**. The
project is configured the way a user would — its own `.rudra/config.toml`, with
`api_key_env` naming a variable — and **never** by copying this repo's
development `.env`.
