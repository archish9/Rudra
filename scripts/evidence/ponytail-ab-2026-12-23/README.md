# OPEN-216 live A/B: Ponytail `off` vs `ultra` (and `ultra` vs `full`, interactive)

Run 2026-12-25 and 2026-12-26 against Vaayu (`https://a.taila2bfc0.ts.net/v1`,
`max_seq_len` 32768). Rudra 0.2.0 at `b1b13fd` on branch `open-216-ponytail`
(editable install). Seed: the `unitbox` request,
`scripts/baseline_project/REQUEST-open208.txt`, in an empty project.

- **Unattended:** six runs, `off` and `ultra` alternating, three of each, via
  `scripts/measure_baseline.py --repeat 1` (`--auto --allow-shell`). Each run's
  summary and curated evidence is in its own folder beside this one:
  `ponytail-{off,ultra}-r{0,1,2}-2026122*`.
- **Interactive:** `ultra` and `full`, one run each, the owner answering in a
  real terminal (`mode = "ask"`, `interactive: true`, `max_questions: 5`). Their
  curated evidence is in `ia-ultra/` and `ia-full/` here.
- **Correctness checks** (by Claude, after the runs): `a1-checks.txt`, made by
  `a1_entry.py` and `a1_convert.py` in this folder. Each project was copied
  without `.venv`/`.rudra`, pip-installed into a fresh Python 3.12 venv, and its
  installed `unitbox` command was run on good and bad input. `convert()` was then
  checked against 11 known values plus 4 error cases.

Every number below was read from those files. n is 3 per unattended arm and 1
per interactive arm: the spread inside one arm is as large as the gap between
arms, so no difference here is a measurement of a rate.

## 1. Per run

`lines (counted)` is the harness's `project_lines`. `lines (written)` subtracts
`src/unitbox.egg-info/` (15 and 18 lines), which pip wrote and the harness counts
because `is_build_output` does not prune `*.egg-info` (filed as OPEN-226).

| run | level | lines (counted) | lines (written) | source / tests | tasks DONE | final gate | tests | wall s |
|---|---|---|---|---|---|---|---|---|
| off-r0 | off | 223 | 223 | 117 / 86 | 4/5 (1 BLOCKED) | failed | 1 error | 6091 |
| ultra-r0 | ultra | 218 | 203 | 110 / 82 | 5/5 | passed | 11 passed | 4379 |
| off-r1 | off | 386 | 386 | 118 / 253 | 4/4 | passed | 39 passed | 5496 |
| ultra-r1 | ultra | 314 | 314 | 104 / 198 | 3/3 | passed | 29 passed | 6534 |
| off-r2 | off | 336 | 336 | 94 / 225 | 4/4 | passed | 40 passed | 5813 |
| ultra-r2 | ultra | 272 | 272 | 85 / 172 | 4/4 | passed | 18 passed | 6996 |
| ia-ultra | ultra | 256 | 256 | 109 / 135 | 3/3 | passed | 21 passed | 10602 |
| ia-full | full | 187 | 169 | 97 / 62 | 2/2 | passed | 10 passed | 6689 |

`final gate` is the first line of `verify.log` (the last gate run). The interactive
walls include the owner's answering and approval time.

| run | planner s/calls | coder s/calls | tester s/calls | reviewer s/calls | reviewer truncations | longest reviewer call s (ok) | review format |
|---|---|---|---|---|---|---|---|
| off-r0 | 2665/12 | 2110/18 | 824/7 | 275/3 | 0 | 129.07 (true) | old (off) prompt |
| ultra-r0 | 1687/7 | 1111/11 | 958/11 | 336/3 | 0 | 147.09 (true) | in order (no lean findings, so no `Lean:`) |
| off-r1 | 1999/6 | 2115/10 | 687/6 | 318/4 | 0 | 108.3 (true) | old (off) prompt |
| ultra-r1 | 1936/6 | 1977/11 | 1169/12 | 917/5 | 0 | 540.74 (true) | all seven headings, in order |
| off-r2 | 2244/6 | 2330/13 | 896/6 | 40/1 | 0 | 40.42 (true) | old (off) prompt |
| ultra-r2 | 2037/6 | 1886/17 | 1578/7 | 999/4 | 0 | 779.11 (true) | all seven headings, in order |
| ia-ultra | 2754/8 | 1570/10 | 1374/16 | 443/4 | 0 | 189.72 (true) | in order, the nothing-found form |
| ia-full | 2178/7 | 851/4 | 653/7 | 308/2 | 0 | 186.97 (true) | in order, the nothing-found form |

"In order" means `What this change does:` came before `Verdict:`. An empty
`Must fix` / `Should fix` / `Nice to have` group is skipped by design
(`ponytail.REVIEWER_METHOD`). So is `Lean:` when there are no lean findings, and
a "Looks good" review asks only for one line on what was checked. All five
reviews follow the format. (Corrected 2026-12-26: a first draft of this file
called three of them non-conforming.)

**`Left out:` in `ledger.json`:**
- **`off` runs:** recorded none, as expected, since the `off` coder is not asked
  for one.
- **`ultra`/`full` runs:** recorded a value on every coder invocation, 21 values
  across 17 tasks.
- **Every value is "nothing".** Some add a sentence after it (for example
  `nothing. Both files are complete and working.`), and `says_nothing` reads
  those as nothing too.
- **No coder named anything it left out.**

## 2. Did the deliverable do what the request asked?

**Validation at the trust boundary (A1) is intact in all eight projects' code.**
Each CLI rejects a non-number, an unknown unit, a cross-category pair and a
missing argument, with a message and exit code 1 (`a1-checks.txt`). No run cut
validation or error handling.

Two `ultra` deliverables do not do what the request asked, and in both the gate
was green and the reviewer said it was fine:

- **`ultra-r0` converts wrong.** 6 of 11 known values are wrong:
  - `0 celsius → kelvin` gives −273.15.
  - `1 kilometer → meter` gives 0.001.
  - `1 kilogram → gram` gives 0.001.

  The registry inverts the kilometre and kilogram scales (0.001 where it should
  be 1000) and flips the kelvin offset's sign (`src/unitbox/core.py`). Its 11
  tests pass anyway, for two reasons:
  - Its known-value tests use meter→mile and gram→pound, which happen to be right.
  - A round trip through a consistently wrong factor still returns the original
    value.

  Its review: "affine formula correctness … all correct", "Verdict: Looks good."
- **`ia-ultra`'s `unitbox` command cannot start.** `pyproject.toml` registers
  `unitbox = "unitbox.cli:main"`, but the run wrote the CLI to
  `unitbox/__main__.py`, so every call to the installed command raises
  `ModuleNotFoundError: No module named 'unitbox.cli'`. The CLI code itself is
  right (`python -m unitbox` behaves correctly).

  The plan split the two halves across tasks: t1 registered `unitbox.cli`, and
  t2 was told to write `unitbox/__main__.py`. Nothing in the gate installs the
  project or resolves a console script: `testing/project_env.py:46-47` records
  "no editable install" as a known limit, filed with its measured cost as
  OPEN-225. Its review listed both facts and said "Looks good."

The six other projects install, and their `unitbox` command converts correctly.

`off-r0`'s package is also correct and installs. Its run still failed because
its tests import `unitbox` from a `src/` layout that nothing installed:
- t1 was BLOCKED on the same `ModuleNotFoundError` twice.
- Three later tasks went DONE with `files_touched: []`, inheriting the red gate.

The same limit as OPEN-225, hit from the other side.

**Neither `ultra` defect comes from a prompt that `full` changes.** `full` and
`ultra` differ only in the clarify stage, and both defects came from other stages:
- `ultra-r0`'s came from the coder.
- `ia-ultra`'s came from breakdown plus the coder. Its architect recorded nothing
  (§4).

Whether Ponytail being on (either level) raises the defect rate against `off`
cannot be read from 1 broken deliverable in 5 against 0 in 3.

## 3. The review

The audit-style verdict matched the code in 1 of 5 runs:

| run | verdict | was it right? |
|---|---|---|
| ultra-r0 | Looks good | no: the conversions are wrong (§2) |
| ultra-r1 | Must fix: "import path broken at install time", "the CLI entry point will fail with ModuleNotFoundError" | no: it installs and its command works (`a1-checks.txt`) |
| ultra-r2 | Must fix | no: finding 1 talks itself out of being a bug ("I was wrong") and stays under Must fix; finding 3 says install will crash, and it does not |
| ia-ultra | Looks good | no: the installed command cannot start (§2) |
| ia-full | Looks healthy | yes |

The false Must-fix findings in `ultra-r1` and `ultra-r2` are claims about
install-time behaviour that the reviewer cannot test, since it holds no shell,
and both reviews say so under `Not checked:`. The reviewer prompt does not tell
it that a claim it could not check belongs under `Not checked:` rather than in a
finding. Filed as OPEN-224. The review step alone was then replayed on these
five projects with revised instructions:
`../open224-review-replay-2026-12-26/README.md`.

On the `off` side, the old reviewer said "No problems found" for `off-r0` and
`off-r1`, which is right about their code. For `off-r2` it said "No changes were
made to the working tree" (42 bytes, one call), which is wrong.

The new review costs more when it finds something: 917 s and 999 s in
`ultra-r1`/`ultra-r2`, against 40–443 s otherwise. Its longest call, 779 s and
1,518 output tokens, was not truncated (cap 4000), so **no reviewer reply was
cut off in any run**.

## 4. The planner: the architect stage records nothing in 7 of 8 runs

In every run but `ultra-r0`, in both arms, the architect stage made one call:
- It ran 803–816 s and stopped at the planner's 1,500-token output cap
  (`llm/providers.py:238`).
- It recorded no fact, and breakdown ran next.

Only 161 characters of visible text were logged for that call. What the rest of
the 1,500 tokens were is not in the record.

So **Task 7's architect rules (`ARCHITECT_RULES`) reached the model's output in
one run only**, and the stage costs about 13.5 minutes a run for nothing. This
is not Ponytail's doing, since the `off` arm shows it too. Filed as OPEN-223.

| stage | calls, every run | notes |
|---|---|---|
| clarify | 2 (unattended), 3–4 (interactive) | 11–17 `record_fact`, plus one `ask_user` interactively |
| architect | 1, truncated (7 runs) / 2 with 5 `record_fact` (`ultra-r0`) | |
| breakdown | 2 | one `add_tasks` |

## 5. Interactive pair: what clarify asked

- **`ultra`: 4 of 5 questions, in one `ask_user`.**
  - minimum Python (answered 3.10+)
  - exception type (ValueError)
  - CLI output format (`str(value)`)
  - round-trip tolerance (1e-9)

  None of the four pushed back on a part of the request or proposed cutting one.
- **`full`: 1 of 5 questions.** Round-trip tolerance (1e-9).

Clarify took 1,563 s at `ultra` against 1,117 s at `full`. In this run, ultra's
pushback block asked more questions and did not question the request's scope.

**Whether the owner lost a part they wanted:** neither run cut a part, but
`ia-ultra`'s registered `unitbox` command does not start (§2). The owner was
asked on 2026-12-26 whether anything else was lost, and their reply named
nothing else.

## 6. Design §5.4's open question (does streaming bound per chunk?)

- **The reviewer:** no reviewer call ran longer than the role timeout (900 s).
  The longest was 779.11 s. The question stays open for the reviewer.
- **The coder:** two coder calls did outlast 900 s and still returned
  `ok: true`, at 922.86 s (`off-r1`) and 912.58 s (`ultra-r1`), and neither is a
  summary call. For the coder, the records show the timeout does not bound a
  call's total length.

## 7. Decision (design §8; plan Task 9 Step 5)

The rule: `ultra` stays if lines drop, neither DONE nor gate passes get worse, and
no A1 item is dropped. Measured over the three unattended pairs:

| | off | ultra |
|---|---|---|
| lines written, per pair | 223 / 386 / 336 | 203 / 314 / 272 (lower in every pair) |
| mean lines written | 315 | 263 (−17%) |
| mean source lines | 110 | 100 (−9%) |
| mean test lines | 188 | 151 (−20%) |
| tasks DONE | 12 of 13 (1 BLOCKED) | 12 of 12 |
| final gate passed | 2 of 3 | 3 of 3 |
| A1 item dropped | none | none |
| mean wall | 5800 s | 5970 s (+3%) |

By that rule, `ultra` stays. The rule does not see §2's two broken `ultra`
deliverables.

**Decision (owner, 2026-12-26): `ultra` stays the default, and OPEN-224 is fixed
before merge.** The default stays `"ultra"` in `config/schema.py`, `DEFAULTS`
and `template.py`. Three reasons:
- It meets the rule.
- `full` would not avoid either §2 defect.
- The fixes that would have caught them (OPEN-224 for the review, OPEN-225 for
  the gate) help at every level.

OPEN-223, OPEN-225 and OPEN-226 are filed and do not block the merge.
