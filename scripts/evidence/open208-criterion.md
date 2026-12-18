# OPEN-208 — comparison criterion, decided BEFORE any run

Written 2026-12-18, before the first Vaayu run (§2 rule 4 / README-baseline:137:
the criterion is not allowed to be chosen after seeing the plans).

## The question this row is about

Does moving the facts BELOW the "The facts above are settled" sentence (today's
`stable_prompt_head = true` default) degrade PLANNER PLAN QUALITY versus the
pre-OPEN-194 prompt where the sentence was true? Nothing else. `distinct_system_
digests` is NOT in scope — that was already re-derived and says nothing here.

## Arms (one change per run — §2 rule 6)

- **Control** = `RUDRA_BASELINE_STABLE_PROMPT_HEAD=off` — facts ABOVE the
  sentence, the words are true (byte-for-byte pre-OPEN-194 prompt).
- **Treatment** = `RUDRA_BASELINE_STABLE_PROMPT_HEAD=on` — today's shipped
  default, facts BELOW the sentence, the words are false.

## Repeats

n = 3 per arm (6 runs). n=1 is not a measurement; planner nondeterminism swamps
small effects (README-baseline:137). A `502`/`StreamChunkTimeout`/
`RemoteDisconnected` arm is discarded and re-run, never averaged in. An arm with
`files_touched: []` on a DONE task is suspect — inspect, do not average.

## Seed

`scripts/baseline_project/REQUEST-open208.txt` (multi-module pkg + CLI), NOT
tempconv — tempconv is a weak probe for subtle planner drift and stays reserved
for OPEN-196. The seed forces a real layout decision (affine temperature breaks a
naive factor-registry, so the architect must choose an abstraction) and a real
multi-unit decomposition.

## What is compared across arms (all read from run artifacts, not eyeballed)

Read from each run's archived `ledger.json`, `facts.json` / AGENTS.md
Architecture Notes, and `usage.json`:

1. **Task count + shape** — number of breakdown tasks, and whether any is a
   forbidden shape (`loop/decomposition.py`: a 3+ non-test list for a one-file
   deliverable, a task that only checks what the gate checks, "create the project
   structure", a run-the-tests-only task). A forbidden shape appearing in one arm
   and not the other is a plan-quality difference.
2. **Layout followed** — did the architect RECORD a layout, and do the breakdown
   tasks + resulting `files_touched` match it, or diverge?
3. **Facts integrity** — are the settled facts restated, contradicted, or ignored
   in the architect/breakdown stages (the exact failure mode a wrong spatial
   reference would cause)?
4. **Decomposition coherence** — does the breakdown cover all three categories +
   CLI + tests, or drop/merge units?

## Decision rule (set in advance)

- If the treatment arm shows WORSE plan quality on criteria 1–4 consistently
  across the 3 repeats (forbidden shapes, dropped layout, contradicted facts):
  apply a fix — reword both bodies ("the facts you are given are settled") or
  reorder REQUEST+facts — then re-measure the fixed prompt as a third arm and
  confirm it matches the control.
- If NO measurable difference across arms: the spatial claim is harmless in
  practice; record that as the finding and close with the evidence. Still apply
  the one-line reword for correctness, since it cannot hurt.
- If INCONCLUSIVE (noise > effect, or runs failed): re-run, or state plainly what
  is unsettled. An inconclusive run is NOT a close.

## Vaayu validity

Read `/v1/models` and `/health` live before and after (README-baseline:45/:137);
no Vaayu config change between arms. Hold max_seq_len/R1 (OOM history).
