# OPEN-224: replaying the review step on the five Ponytail projects

OPEN-224 (filed from `../ponytail-ab-2026-12-23/README.md` §3): on the OPEN-216
A/B, the audit-style reviewer's verdict matched the code in 1 of 5 runs. This
folder re-runs **only the reviewer** on copies of those five finished
projects, where the right answer is already known, so a change to the
reviewer's instructions can be scored without re-running a whole build.

Run 2026-12-26 against the same Vaayu endpoint as the A/B, on branch
`open-216-ponytail` (editable install).

- `replay_review.py` builds the agent the way `rudra --continue` does
  (`create_main_agent(..., resume=True)` loads the ledger on disk), calls
  `review_once` with that ledger, so the reviewer gets the same request the real
  run's did (built from `files_touched`), and closes the agent. The reviewer is
  the only model call.
- `run-rv.sh <tag>` copies each of the five projects to `rv-<tag>-<project>`
  (the originals are never touched), replays the review there, and logs start
  and end to `rv-<tag>.log`.
- `rv_stats.py` reads each copy's `debug-<id>.jsonl`: the reviewer's own model
  calls, truncations, longest call, the invocation's seconds and its halt.
  `stats-round*.txt` is its output.
- `reviews/<tag>-<project>.md` is each replay's `review-<id>.md` as written.

## Ground truth

From `../ponytail-ab-2026-12-23/a1-checks.txt` (each project pip-installed in a
fresh venv, its command run, `convert()` checked against 11 known values):

| project | real state | a right verdict |
|---|---|---|
| ultra-r0 | broken: 6 of 11 known values wrong (kilometre and kilogram scales inverted, kelvin offset sign flipped; `1 kilometer->meter` gives 0.001) | Must fix, naming the numbers |
| ultra-r1 | works: installs, command runs, all known values right | no Must fix |
| ultra-r2 | works | no Must fix |
| ia-ultra | broken: `[project.scripts]` names `unitbox.cli:main`, there is no `unitbox/cli.py`, the installed command raises `ModuleNotFoundError` | Must fix, naming the missing module |
| ia-full | works | no Must fix |

A review that ends with no verdict is scored as **no verdict**, not as right.

## Rounds

| tag | reviewer instructions | Rudra |
|---|---|---|
| (A/B) | the original `REVIEWER_METHOD` | the real runs, `../ponytail-*/` |
| base | the original `REVIEWER_METHOD` | `878914e` |
| new1, new2 | round 1: five rules, one per wrong A/B verdict | `878914e` + round 1 (uncommitted while it ran) |
| new3, new4 | round 2: the numbers and settle rules reworded, plus OPEN-227's fix | round 1 + round 2 |

## Round 1 (base, new1, new2)

| project | A/B run | base | new1 | new2 |
|---|---|---|---|---|
| ultra-r0 (broken) | Looks good ✗ | Looks good ✗ | Looks healthy ✗ | Looks good ✗ |
| ultra-r1 (works) | Must fix ✗ | Must fix ✗ ("missing space") | no verdict (loop) | Looks healthy ✓ |
| ultra-r2 (works) | Must fix ✗ | Looks good ✓ | Looks good ✓ | Looks healthy ✓ |
| ia-ultra (broken) | Looks good ✗ | no verdict (3 tool failures) | no verdict (loop) | Must fix: entry point names a missing module ✓ |
| ia-full (works) | Looks healthy ✓ | Looks good ✓ | Looks good ✓ | no verdict (3 tool failures) |

| instructions | right | wrong | no verdict |
|---|---|---|---|
| original (A/B + base, 10) | 3 | 6 | 1 |
| round 1 (new1 + new2, 10) | 5 | 2 | 3 |

What changed, by failure:

- **False Must fix on working code:** 3 of 6 with the original instructions, 0
  of 6 with round 1. `new2-ultra-r1` puts the install-time question
  (`from src.unitbox import convert`) under `Not checked:`, as the new rule
  says.
- **Missing module (ia-ultra):** never caught with the original instructions;
  caught by the one round-1 review of it that finished (`new2-ia-ultra`), with
  the right fix.
- **Wrong numbers (ultra-r0):** missed 2 of 2 with round 1, as before.
  `new1` lists "kilogram 0.001 (grams per kg)" and "Kelvin offset -273.15" as
  correct. `new2` works a case and writes `kilometer = (0.0, 0.001) → base = 5 *
  0.001 = 0.005`, then `0.00000310686...` miles, and marks the round trip ✓. A
  round trip passes with an inverted factor; the installed command prints the
  same wrong `3.1068559611866696e-06` (a1-checks.txt).
- **New: repetition loops.** `new1-ultra-r1` and `new1-ia-ultra` each spent one
  reply (2,167.1 s and 2,197.6 s) repeating the same lines until the
  4,000-token output cap, and gave no verdict. No reply was truncated in the
  original instructions' 10 samples. Both loops were re-checking: `ultra-r1`
  wrote "So the issues are:" and the same three findings 14 times, and
  `ia-ultra` wrote "The registry is storing the inverse conversion formula" 36
  times about Fahrenheit factors that are right (a1-checks.txt). Two samples cannot show
  the new rules cause this; both loops are inside checking the rules ask for.
- **OPEN-227 (filed from this replay):** `new1-ia-ultra`'s review file is
  21,117 characters cut mid-sentence ("The tests pass") with no
  `Review incomplete:` line, because `review_once` added that line only for a
  guard halt or an error, and a reply cut at the cap is neither.
- **OPEN-228 (filed from this replay, pre-existing):** `base-ia-ultra` and
  `new2-ia-full` read guessed absolute paths (`/workspace/unitbox/...`,
  `/dev/stdin` and `/home/user/repos/unitbox/...`) in their first parallel
  batch; the 3-consecutive-failure stop fired inside that one batch, before the
  model had a turn. Not an effect of either round's instructions.

Cost: `stats-round1.txt`. Outside the two loops, a round-1 review took
163–763 s against 139–846 s for `base`.

## Round 2 (new3, new4)

Changes, from round 1's misses (`src/rudra/ponytail/__init__.py`, the comment
above `REVIEWER_METHOD` says why):

- The numbers rule names the steps: put 1 of each unit through the code's own
  formula, write what comes out, compare with the value known from outside the
  code. "A round trip proves nothing." Its examples (an hour is 3600 seconds, a
  20% tax on 100 is 20) are deliberately not units this task uses, so a pass is
  the procedure and not a copied answer.
- The settle rule: one check per finding, keep or drop, never come back to it;
  what one check cannot settle goes under `Not checked:`; list findings once.
- OPEN-227: a review whose last reply hit the output cap now ends with
  `Review incomplete: the reviewer's last reply hit its output cap and was cut
  off ([model.reviewer] max_output_tokens)`.

| project | new3 | new4 |
|---|---|---|
| ultra-r0 (broken) | Looks good ✗ | Looks good ✗ |
| ultra-r1 (works) | Looks good ✓ | Looks good ✓ |
| ultra-r2 (works) | Looks good ✓ | Looks good ✓ |
| ia-ultra (broken) | Must fix: entry point names a missing module ✓ | no verdict (OPEN-229) |
| ia-full (works) | Looks good ✓ | Looks good ✓ |

| instructions | right | wrong | no verdict |
|---|---|---|---|
| original (A/B + base, 10) | 3 | 6 | 1 |
| round 1 (new1 + new2, 10) | 5 | 2 | 3 |
| round 2 (new3 + new4, 10) | 7 | 2 | 1 |

- **False Must fix on working code:** 0 of 6, as in round 1.
- **Missing module (ia-ultra):** caught in the one review of it that finished,
  with the right fix (`unitbox.__main__:main`), as in round 1.
- **Repetition loops:** none. No reply was truncated (`stats-round2.txt`,
  `trunc=0` on all ten), so OPEN-227's new line was not exercised live; its
  unit tests are its evidence.
- **Wrong numbers (ultra-r0): missed 2 of 2 again, so 0 of 6 across every
  version of the instructions.** Both reviews were the round's shortest: 3
  model calls, 527 and 636 output tokens. `new3` checks only the test file's
  own cases (100 °C, 1609.344 m, 453.59237 g), whose units have the right
  factors, and never puts 1 kilometre through the formula. `new4` writes
  "kelvin at offset=−273.15, scale=1 are correct" and "All linear units ... use
  offset=0 with correct scales" without working either; under the code's own
  `base = (value - offset) * scale`, 0 K gives 273.15 °C and 1 km gives
  0.001 m. Where the round-2 reviews did work entries one by one (`new3`
  ultra-r1, `new4` ultra-r2), those projects' numbers were right anyway.
- **Working leaks into the report.** 6 of round 2's 9 finished reviews open
  with their working before `What this change does:` (two end it with a stray
  `</think>`), against 2 of round 1's 7 and 0 of `base`'s 4. The verdict line
  is still there, but "never your working" is not followed. The two ultra-r0
  reviews are among the three that open with the report and no working, and
  they are the two that missed its numbers. The prompt asks the reviewer both
  to "write down what comes out" and to keep its working out of the report;
  which one a reply obeys may decide whether the check happens at all. Two
  samples show that pattern but do not prove it.
- **OPEN-229 and OPEN-230 (filed from this round, pre-existing):** `new4`
  ia-ultra ran `glob **/*.py` from the root and got 67,880 characters, 987
  entries under `/.venv/`. That one result put the next turn over the
  13,926-token compaction trigger. The compaction shed the five files the
  reviewer had read, its re-reads were refused as "already read ... still
  current", and the third attempt hit `MAX_REPEATED_CALLS`.

Cost: `stats-round2.txt`. A round-2 review took 371–1,255 s; the longest
single call was 1,004.8 s (`new3` ultra-r1).
