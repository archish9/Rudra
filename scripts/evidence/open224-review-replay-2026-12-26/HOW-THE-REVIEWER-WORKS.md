# The end-of-run reviewer: how it must work, how it works, how it fails

Written 2026-12-27, at the end of OPEN-224's three rounds of prompt changes.
This is for whoever fixes the reviewer next. It explains how the reviewer is
built, what it is shown, what it does on a real project, and every way it has
failed so far. It also explains why rewording its prompt stopped helping, lists
the fixes not yet tried, and gives the commands to replay and debug it.

The numbers per round are in `README.md` beside this file. This file explains
them.

Line numbers were read on branch `open-216-ponytail` at `583014e`. Line numbers
drift, so check one before you rely on it.

---

## 0. The short version

- **What it is for.** After a run finishes its tasks, one agent reads what the
  run changed and writes a review. It cannot edit anything, it gates nothing,
  and the user never asks for it.
- **What goes wrong.** On five finished A/B projects, two of them broken, the
  reviewer's verdict now matches the code in 7 of 10 replays (round 2's
  wording, which is what ships). One bug it has never caught: **ultra-r0's
  unit table has wrong numbers, and the reviewer missed it 8 times out of 8**,
  across four versions of its instructions.
- **The most important finding came last.** ultra-r0's wrong numbers were not
  invented by the coder. **The planner wrote them**, before any code existed,
  as a "fact": `kelvin=(-273.15,1)`, `kilometer=(0,0.001)`. Every agent's
  prompt shows facts under the line *"Treat these as binding unless the user
  says otherwise"*. The coder copied the numbers exactly, and the reviewer is
  shown the same "binding" numbers before it reads a line of code. (§4.3)
- **Why rewording ran out.** Every numbers rule told the reviewer to compare
  each entry with "the value you already know from outside the code". But the
  prompt itself hands it a table that agrees with the code. The model is also
  weak at the arithmetic, and when forced to write the arithmetic down (round
  3) it marked wrong values ✓. (§4.4)
- **Where to start.** The cheapest experiment not yet run: replay ultra-r0
  with the planner's `registry_structure` fact removed, or worded as "the
  plan's claim, to be checked". (§5.1)

---

## 1. What the reviewer is for

The owner's intent (OPEN-216): Ponytail's audit becomes Rudra's built-in
behaviour at the review stage. The user never asks for it, and it ships inside
Rudra.

Its place in the design is the split the loop is built on (`loop/engine.py`,
`review_once`'s docstring, "D9's split"):

- **The deterministic gate** (syntax, lint, typecheck, tests, stubs) decides
  whether a task is done. Python decides, not a model.
- **The reviewer** comments on quality afterwards. It is advisory: it changes
  no task status and no exit code.

So a wrong review cannot fail a run, but it can mislead the user in two ways:
- a false **Must fix** sends them to change working code;
- a false **Looks good** tells them broken code is fine.

The second is OPEN-224.

**Scope** (design §5.4): what this run changed, plus the code that change
touches. Not the whole repository, because a review is paid for in Vaayu
latency at the end of every run.

The design spec is
`docs/superpowers/specs/2026-12-23-ponytail-default-behaviour-design.md` §5.4.
**`docs/` is gitignored** (`.gitignore:227`, `docs/*`), so that file exists
only on the machine that wrote it. What it decided about the reviewer is
restated here.

---

## 2. How it must work: the contract

### 2.1 What it must do

1. Read every file the run wrote or changed, then the code around it: callers,
   the functions it calls, its tests, the README.
2. Find real problems in priority order: bug, risk, scale, missing test,
   speed, lean.
3. Report only what it can show from what it read. Every finding needs a
   concrete case ("this input gives this wrong result"). A claim only running
   the code could settle goes under `Not checked:`, never into a finding. It
   cannot run anything.
4. Write a report a beginner can read, in this order:
   - `What this change does:`
   - `Verdict:`
   - the findings, under **Must fix**, **Should fix** and **Nice to have**, at
     most 20, each with What this is / Problem / Fix / If we skip it
   - `Lean:`
   - `Not checked:`
5. Make the verdict follow from the findings: `Must fix` only when a Must fix
   finding remains.
6. Never invent findings to look useful.
7. Finish. A review that a guard stops, or that is cut off at the output cap,
   is marked `Review incomplete: <why>`.

### 2.2 What counts as a right review

This is the scoring rule the replays use (`README.md`, top):

| project | real state | a right verdict |
|---|---|---|
| ultra-r0 | broken: 6 of 11 known values wrong | Must fix, **naming the numbers** |
| ultra-r1 | works | no Must fix |
| ultra-r2 | works | no Must fix |
| ia-ultra | broken: `[project.scripts]` names `unitbox.cli:main`, there is no `unitbox/cli.py` | Must fix, naming the missing module |
| ia-full | works | no Must fix |

- A `Must fix` given for the wrong reason counts as **wrong**. The user would
  act on the reason.
- A review with no verdict counts as **no verdict**.
- The real state was measured by installing each project and running it
  (`../ponytail-ab-2026-12-23/a1-checks.txt`, made by `a1_convert.py` and
  `a1_entry.py` in that folder).

### 2.3 The acceptance case: what a right review of ultra-r0 says

`fixtures/ultra-r0-run0/src/unitbox/core.py`, the formula:

```python
base_value = (value - from_def.offset) * from_def.scale   # into the base unit
result = base_value / to_def.scale + to_def.offset        # out of the base unit
```

Put 1 of each unit into the base unit with that formula:

| entry | (offset, scale) | 1 unit gives | truth | |
|---|---|---|---|---|
| fahrenheit | (32, 5/9) | 32 °F → 0 °C | 0 °C | ✓ |
| kelvin | (-273.15, 1) | 0 K → **+273.15 °C** | −273.15 °C | ✗ sign flipped |
| kilometer | (0, 0.001) | 1 km → **0.001 m** | 1000 m | ✗ inverted |
| mile | (0, 1609.344) | 1 mi → 1609.344 m | 1609.344 m | ✓ |
| foot | (0, 0.3048) | 1 ft → 0.3048 m | 0.3048 m | ✓ |
| kilogram | (0, 0.001) | 1 kg → **0.001 g** | 1000 g | ✗ inverted |
| pound | (0, 453.59237) | 1 lb → 453.59237 g | 453.59237 g | ✓ |

The installed command agrees: `unitbox 5 kilometer mile` prints
`3.1068559611866696e-06`, where the truth is 3.1069 (a1-checks.txt).

A right review says, as a Must fix: kilometer and kilogram are inverted (should
be 1000), and kelvin's offset has the wrong sign (should be +273.15). It names
the test gap too: only round trips touch those three entries, and a round trip
passes with a wrong factor.

---

## 3. How it works today, end to end

### 3.1 When it runs

`loop/engine.py:2630-2631`: after `work()` finishes, if the run was not
cancelled and at least one task is `DONE`, `review_once(context, ledger)` runs
once. The parallel loop has the same call (`loop/parallel.py:637`).

### 3.2 What it is asked: the turn message

`loop/engine.py:1666`, `_review_prompt(ledger)`, builds the request from the
ledger's `files_touched`, which the loop records from the filesystem, not from
the model:

```
Review the changes this run made and report any problems.

These files were written or changed:
- src/unitbox/core.py
- ...

git_diff is the shorter read for a file that existed before this run: ...
For a file this run created, git does not track it yet, so git_diff lists it
as untracked without a diff and read_file is what shows you its contents.
```

### 3.3 What it is: the spec

`subagents/registry.py:552`, `REVIEWER`:

| field | value | effect |
|---|---|---|
| `role` | `reviewer` | its model is `[model.reviewer]`, else `[model.default]` |
| `fs_tools` | `_READ_ONLY_FS` = ls, read_file, glob, grep (`registry.py:17`) | no write tool is ever registered, so it cannot write. The prompt does not need to forbid it |
| `rudra_tools` | `git_diff` | |
| `wants_mcp`, `mcp_readonly` | True, True | MCP tools filtered to read-only |
| no `wants_tree` | | it gets **no** PROJECT FILES listing, and must find files itself |
| no `wants_memory` | | no recalled memories |
| no shell | | **it cannot run, import or install anything** |

It also cannot see `.rudra/` at all: the project backend hides it from
`read_file`, `ls`, `glob` and `grep` (`filesystem/rudra_state.py`).

### 3.4 What it is told: the system prompt

`subagents/build.py:324-353`, `_static_prompt_for`, picks the prompt by
`[agent] ponytail` (default `"ultra"`, `config/schema.py:234`):

- `off`: `_REVIEWER_PROMPT` (`registry.py:407`), the pre-Ponytail reviewer.
  Free-form findings at Critical / Important / Minor.
- `full` and `ultra`: `_PONYTAIL_REVIEWER_PROMPT` (`registry.py:448`). That is
  a short head ("review what this run changed like the senior developer who
  will be paged when it breaks ... You cannot run the code or its tests: you
  read it"), then `ponytail.REVIEWER_METHOD` (`ponytail/__init__.py:223`),
  then a stop condition. **full and ultra give the reviewer the same prompt.**

`REVIEWER_METHOD` has four sections:

1. **UNDERSTAND FIRST**: read the files, their callers, the tests, the
   README; find the expected load.
2. **LOOK FOR, IN THIS ORDER**: bug, risk, scale, missing test, speed, lean.
3. **CHECK BEFORE YOU REPORT**: the rules OPEN-224 added are here:
   - nothing it cannot settle by reading;
   - check every name a file points at;
   - check numbers, not only the formula;
   - settle each finding once.
4. **OUTPUT**: the report format, with one worked example finding
   (`billing/close_day.py`).

The whole system prompt is **6,639 characters** (the `prompt` record's
`system_chars`, replay `rv-new4-ultra-r0-run0`).

### 3.5 What else is in its context: the facts block

`subagents/build.py:394`: the turn blocks open with `facts_block(...)` from
`facts/render.py`. With `[agent] stable_prompt_head = true` (the default,
`config/schema.py:226`), these blocks ride the **turn message**, ahead of the
request in §3.2. The block reads (`facts/render.py:17-20`):

```
## PROJECT FACTS

Established for this project. Treat these as binding unless the user says
otherwise. Each line reads: key = value (source: why).

- package_name = unitbox  (inferred: ...)
- ...
```

Every fact recorded during planning is in it, **including the ones the
planner inferred itself** (`source: inferred`). On ultra-r0 that means 17
facts, and one of them carries the wrong numbers (§4.3).

### 3.6 Which model, with what limits

What the replays ran on (`meta.json` and the project's `.rudra/config.toml`,
`fixtures/*/rudra-state/config.toml`):

| | value |
|---|---|
| provider / model | `vaayu` / `vaayu`, at the Vaayu endpoint |
| which weights | **unknown.** Vaayu's `/v1/models` answers only `id: vaayu`, `max_seq_len: 32768`. Record the weights before you compare models |
| temperature | 0.3, inherited from `[model.default]`. Two replays of one project can and do differ |
| `context_tokens` | 16384 → compaction trigger 0.85 × 16384 = **13,926 tokens** |
| output cap | **4000** tokens (`llm/providers.py:246`, the reviewer's role cap) |
| request timeout | 900 s |
| invocation bound | 3600 s in these replays (`[agent] max_invocation_seconds`). The default is 1200 (`subagents/runner.py:88`) |
| concurrency | 1 |

**A reasoning leak.** In 6 of the 35 replays' review files the reviewer's
working ends with a bare `</think>`: `reviews/new2-ia-ultra.md`,
`new3-ultra-r1-run0.md`, `new3-ultra-r2-run0.md`, `new5-ultra-r1-run0.md`,
`new5-ultra-r2-run0.md` and `new5-ia-full.md`. None of the six has an opening
`<think>`. That suggests the
model's thinking is not being split from its answer on the server side, so the
reviewer's working becomes part of its review text. This is unverified: check
Vaayu's reasoning-parser setting before you treat the working in a review as
the model ignoring "never your working".

### 3.7 What sits between the model and its tools

`subagents/build.py:546-862`, `_middleware_for`, the same stack every
subagent gets. The parts a reviewer actually meets:

| middleware | what the reviewer sees |
|---|---|
| `FilesystemMiddleware` (`:769`), only the read tools | ls, read_file, glob, grep |
| `MachinePathMiddleware` | a path outside the project (`/dev/stdin`, `/usr/...`) gets an explanation appended to its empty result |
| `RepeatGuardMiddleware` (`:717`) | a read already answered, with nothing changed since, is refused: `Already read: ... That earlier result is still current -- use it` |
| `ToolRouteMiddleware` | a call to a tool it does not hold (e.g. `execute`) is answered with what it does hold |
| summarizer (`:836`), with the summary cutoff | at 13,926 tokens the conversation is compacted into a summary capped at 250 tokens, or the compaction is refused when it cannot shed enough |
| `UsageMiddleware` (`:793`), retry, span deadline | timing, tokens, retries, the seconds bound |

### 3.8 The run loop and its stops

`subagents/runner.py:631`, `run_subagent`, streams the agent and applies
per-invocation guards. The ones a reviewer has hit:

| guard | bound | where | fires when |
|---|---|---|---|
| consecutive failures | 3 | `:47`, counted `:870-874` | three tool results in a row are errors. **Counts within one parallel batch** (OPEN-228) |
| repeated calls | 3 | `:48`, counted `:836-845` | the same `read_file` with the same arguments a third time. Counts reset only on a call outside ls / read_file / glob / grep (`middleware/repeat_guard.py:210-216`). Of the reviewer's tools only `git_diff` is one, and the replays that halted this way called none |
| total calls | 80 | `:67` | |
| seconds | 1200, or `[agent] max_invocation_seconds` | `:88` | |

When a guard fires, the invocation ends with whatever prose it had, often only
"Let me read the files", and a `halted` reason.

### 3.9 What comes out

`loop/engine.py:1719-1760`, `review_once`:
- prints the review, escaped (OPEN-217);
- works out why it is incomplete: a guard halt, an error, or a last reply cut
  at the output cap (OPEN-227, `result.truncated`);
- calls `_write_review` (`:1763`). That writes
  `.rudra/run/logs/review-<run id>.md`, redacted, with `Review incomplete:
  <reason>` appended. The run archive copies it as `review.md`.

Nothing acts on the review. It gates nothing.

### 3.10 What one review looks like in practice

From the 35 replays:
- A review takes 2 to 6 model calls.
- The first call usually sends one parallel batch of `read_file`s for the
  listed files. In 26 of the 35 replays that batch includes a read of
  `/dev/stdin`, which the model invents.
- Sometimes it then globs or greps.
- Then one long call writes the report.
- Outside round 1's two repetition loops, a review made 2–6 calls of its own
  (not counting a compaction's summary call). A single call took 30–1,603 s,
  and a finished review took 183–1,866 s. The two loops' last calls ran
  2,167 s and 2,198 s.

To see a replay step by step: `rv_trace.py` (§6.2).

---

## 4. How it fails

### 4.1 Every failure seen, and where it stands

| # | failure | how often | cause | status |
|---|---|---|---|---|
| F1 | **wrong numbers in a table passed as correct** (ultra-r0) | 8 of 8 | §4.3, §4.4 | **open: OPEN-224** |
| F2 | false Must fix on working code, for claims only running could settle ("the package will not install") | 3 of 6 before round 1; 0 of the 14 finished reviews of working projects since | the prompt never said a claim it cannot check belongs under `Not checked:` | fixed by round 1's rule |
| F3 | an entry point naming a missing module passed as "Looks good" (ia-ultra) | the A/B review passed it (base stopped early); caught in all 3 finished reviews of it since | nothing told it to check names a file points at | fixed by round 1's rule |
| F4 | repetition loop until the 4,000-token cap, no verdict | 2 of 10 in round 1, none since | re-checking the same findings over and over | round 2's settle rule; OPEN-227 now marks a cut reply incomplete |
| F5 | first batch reads invented paths (`/dev/stdin/../tests/...`, `/workspace/...`); the 3-failure stop fires inside that one batch, before the model sees one answer | 4 of 35 | the model guesses a root; the counter counts a batch's results one by one | open: **OPEN-228** (a guard decision) |
| F6 | `glob **/*.py` lists `.venv` (987 entries); the next turn is over the trigger; compaction sheds the files it had read; re-reads are refused as "still current"; the repeat stop fires | 2 of 20 (rounds 2 and 3) | file tools do not skip `.venv`; guards do not know a compaction happened | open: **OPEN-230**, **OPEN-229** |
| F7 | the report opens with the working, or carries it inside the lines | 5 of 7 (round 3), 6 of 9 (round 2), 2 of 7 (round 1), 0 of 4 (base) | possibly the reasoning leak in §3.6; possibly the rules asking for working | open, part of OPEN-224 |
| F8 | when made to write each entry's result (round 3), it marks ✓ beside a wrong value, and once wrote a false Must fix whose fix breaks working code | 2 of 2 on ultra-r0 | §4.4 | round 3 withdrawn (`round3.patch`) |

### 4.2 What each review said about ultra-r0

Taken from the saved reviews (`reviews/`; the original is in the A/B project's
logs):

| try | instructions | what it said about the numbers |
|---|---|---|
| A/B run | original | "Registry structure, affine formula correctness (offset/scale) ... all correct." `Verdict: Looks good.` |
| base | original | "What I checked: The registry values (offset/scale for each unit), the affine conversion formula ..." `Looks good.` No entry worked |
| new1 | round 1 | lists "kilogram 0.001 (grams per kg)" and "Kelvin offset -273.15" as correct |
| new2 | round 1 | works `5 km → 0.005` base, then `0.00000310686...` miles, and marks the **round trip** ✓ |
| new3 | round 2 | checks only the tests' own cases (100 °C, 1609.344 m, 453.59237 g), whose entries are right |
| new4 | round 2 | "kelvin at offset=−273.15, scale=1 are correct", with no working |
| new5 | round 3 | `Numbers:` lists only tested entries; marks `1 mile → ... 0.000621371` ✓; Must fix "all temperature conversions give wrong results", which is false; its fix would break mile, pound and Fahrenheit |
| new6 | round 3 | `0 K → -273.15°C: ... Result = 273.15 ✓`, its answer the opposite sign of its own heading. No kilometre or kilogram line |

new1 and new4 do not just skip the check: they **assert the wrong values are
right**. new2 and new6 do the arithmetic, get the wrong-looking answer, and
pass it anyway.

### 4.3 Where ultra-r0's wrong numbers came from

The chain, from the original run's own log
(`fixtures/ultra-r0-run0/original-run-slice.jsonl`, cut from
`debug-9e4605178b90.jsonl`):

1. **The request** asks for "a known conversion in each category" and "the
   round-trip property" as tests (`fixtures/ultra-r0-run0/rudra-state/
   ledger.json`, `request`). That is one known value per category, so most
   entries can only ever be checked by a round trip.
2. **The planner, at 1,170.0 s**, before any code: `record_fact` with key
   `registry_structure`. It was in the same batch as `layout`,
   `error_handling`, `test_strategy` and `pyproject_toml_structure`, which
   are the architect stage's records (CLAUDE.md §3, control flow 1):
   - value: `Each unit maps to a tuple (offset, scale) where value_in_base =
     (value - offset) * scale.`
   - why: `... Temperature: celsius=(0,1), fahrenheit=(32,5/9),
     kelvin=(-273.15,1). Linear: meter=(0,1), kilometer=(0,0.001), etc.`

   Under the formula the planner wrote itself, `kelvin=(-273.15,1)` and
   `kilometer=(0,0.001)` are wrong. These are the first wrong numbers in the
   run. `source` is `inferred`: nobody asked the user.
3. **The coder, at 2,058.3 s**, writes `core.py` with exactly those numbers,
   and `kilogram=(0, 0.001)` by the same pattern. The facts block told it they
   are binding.
4. **The tests**, per the request and the planner's `test_strategy` fact,
   check 100 °C → 212 °F, 1609.344 m → 1 mi and 453.59237 g → 1 lb directly.
   Those are three right entries. Kilometre and kilogram appear only in round
   trips (`5 kilometer → mile → kilometer`, `2 kilogram → pound →
   kilogram`), which pass. Kelvin is in no test.
5. **The gate passes.** Every test is green, so the task is `DONE`.
6. **The reviewer** is shown the same facts block, `registry_structure`
   included, under "Treat these as binding", then reads code that matches it.

**ultra-r0 is the only one of the eight A/B projects** (five ponytail-on
replayed here, plus `off-r0/r1/r2`) whose planner facts give the registry's
own entries, an offset and a scale per unit. It is also the only one whose
numbers are wrong (a1-checks.txt: "all known values right" for the other
seven). Two others, ia-ultra and ia-full, quote the textbook formula
(°F = °C × 9/5 + 32) as an example of "affine". That formula is right, and so
is their code. The rest name only the categories, or say "affine". One case
is not proof, but it is the first thing to test (§5.1).

**Why the numbers look right to a reader.** Each one is the constant people
remember for that unit: 0.001 and kilometre, 273.15 and kelvin. The table
mixes two directions:
- mile = 1609.344 and pound = 453.59237 are "base units per unit", which is
  right for `* scale`;
- kilometre = 0.001 and kilogram = 0.001 are "units per base unit", which is
  right only for `/ scale`;
- kelvin's offset has the sign for the other direction.

Only putting 1 of the unit through the code's own formula shows it. Reading
the table, or remembering the constants, cannot.

### 4.4 Why rewording the prompt ran out

What was tried (§8): four versions of the numbers rule. Each moved the other
four projects, and none moved ultra-r0. The reasons, as far as the evidence
goes. The first is a hypothesis; the others are shown by the transcripts:

1. **The prompt supplies the wrong "known" values (hypothesis, untested).**
   Every version says to compare each entry "with the value you already know
   from outside the code". The reviewer's own context holds a table that
   matches the code and is labelled binding. new1's "kilogram 0.001 (grams per
   kg)" and new4's "kelvin at offset=−273.15 ... correct" are what the fact
   says. §5.1 tests this directly.
2. **It recognises constants instead of evaluating them.** 0.001 "is" the
   kilometre number. When it does not work the formula (A/B, base, new1, new3,
   new4), it checks the constant against memory, and memory agrees.
3. **When it does evaluate, it does not compare.** new2 computed 5 km as
   0.0000031 mi and moved on. new6 computed +273.15 under a heading saying
   −273.15 and wrote ✓. new5 put Celsius's input through Fahrenheit's offset.
   Arithmetic written out in prose is not reliable on this model. Asking for
   more of it (round 3) made wrong ✓ marks more visible, not rarer.
4. **Tests anchor it.** It treats passing tests as evidence the numbers are
   right. Round 3's rule ("the ones no test uses first") backfired: kilometre
   and kilogram *are* used by tests, by round trips, so the rule pointed away
   from them.
5. **Each new rule costs something elsewhere.** Round 1's checking rules came
   with two repetition loops. Round 3 produced a false Must fix whose fix
   would break working code, and the slowest call yet (1,602.9 s). The prompt
   is already 6,639 characters.
6. **Two replays per project per round is a small sample** at temperature
   0.3. One flipped verdict moves a round's score by 10 points. A rule that
   shows its effect in 2 of 2 is evidence; a 1-point difference between rounds
   is not.

---

## 5. Fixes not yet tried

None of these has been run. Each says what it tests and how to measure it.
Measure each with the scoring rule in §2.2 over 10 replays (two per project),
and keep the other four projects' score at least where round 2 left it
(7 of 10; 0 false Must fix).

### 5.1 Show the reviewer the plan's facts as claims to check, not as binding

- **Test first, change nothing in Rudra:** restore the fixtures (§6.3), delete
  `registry_structure` from the ultra-r0 copy's `.rudra/facts.json`, and
  replay ultra-r0 two to four times. About 12 minutes a replay.
- If it catches the numbers without the fact, that confirms §4.4.1.
- The product change would be a different facts preamble for the reviewer.
  `facts/render.py::facts_block` is shared by every agent today. For example:
  "what the plan decided; a fact the code follows can still be wrong". Or
  leave out `inferred` facts for the reviewer.
- **Cost:** a prompt change for one agent. The coder must keep treating facts
  as binding; that is what they are for.

### 5.2 Stop the wrong number at its source: the planner

Filed as **OPEN-231**. A planner-inferred fact with concrete values becomes
binding for the coder too, and nothing checks it. Possible moves:
- the architect records structure, not constants;
- or a numeric fact is marked unverified;
- or the facts block separates `asked` facts from `inferred` ones.

This is upstream of the reviewer, and it would also keep the coder from
copying the mistake.

### 5.3 Catch it where Python does the arithmetic: the tester

Add a tester rule (`ponytail.TESTER_RULE`, `ponytail/__init__.py:189`): for a
table of constants, write one test per entry against a value known from
outside the code (`convert(1, "kilometer", "meter") == 1000`), never only a
round trip. The gate then fails on the wrong entry, and the coder fixes it in
the fix loop.

Writing `== 1000` is easy for a model; doing the arithmetic in prose is not.
This needs a full live run to prove, not a review replay.

### 5.4 Let the reviewer evaluate, narrowly

A read-only "evaluate" tool: the reviewer proposes calls like
`convert(1, "kilometer", "meter")`, and Rudra runs them in the project's
`.venv` and returns the values. It is a narrow form of "let the reviewer run
code".

It is a safety design question: it runs project code. The gate already does
that, under the permission engine as `execute`. The reviewer is deliberately
shell-less today (`registry.py:552`).

### 5.5 Make the reviewer transcribe, and let Python compute

The reviewer outputs each table entry and the formula as data (unit, offset,
scale, formula, the value it expects for 1 unit). Rudra evaluates the formula
on the entries and compares.

Transcription is easier than arithmetic for this model. But Rudra would need
to evaluate a model-written formula, which brings the safety question of §5.4
back.

### 5.6 A separate, small numbers pass

One short call per table entry ("1 kilometre through this formula gives what?
Is that 1000 m?"), after the main review. It is a smaller task per call. It
costs calls: about 7 more on ultra-r0, at 50–200 s each on Vaayu.

### 5.7 A different model for the review role

`[model.reviewer]` can point at another model served by Vaayu. Live runs stay
on Vaayu (the owner's rule). Record which weights ran (§3.6), because
`meta.json` cannot tell you.

---

## 6. How to debug and replay

### 6.1 What a review leaves behind

In the project, `.rudra/run/logs/`. After the run is archived, the same files
are under `$XDG_STATE_HOME/rudra/runs/<project>/<run>/`.

| file | what to read |
|---|---|
| `review-<id>.md` | the review as written; a trailing `Review incomplete:` says why it stopped |
| `debug-<id>.jsonl` | `kind: prompt`, role reviewer: `system_text` (the whole system prompt, on the call where it changed) and `tail_text` (the turn message, facts block included). `kind: model_call`, role reviewer: seconds, tokens, `truncated`, `summary`. `kind: tool_call` / `tool_result`: every read and what came back. `kind: notice`: `guard`, `repeat-guard`, `machine-path`, `summary-cutoff`. `kind: subagent_done`: the tools histogram and `halted` |
| `usage.json` | `roles.reviewer`: calls, seconds, tokens, `truncations` |
| `meta.json` | `env.ponytail` says which reviewer prompt ran; `models.reviewer` says which endpoint |

### 6.2 Read one review step by step

```zsh
.venv/bin/python scripts/evidence/open224-review-replay-2026-12-26/rv_trace.py ~/rudra-ab/rv-new6-ultra-r0-run0
.venv/bin/python scripts/evidence/open224-review-replay-2026-12-26/rv_trace.py --full <project>   # payloads uncut
```

It prints every model call, tool call, result and notice, with seconds since
start, then the review file. It works on any project's newest debug log, not
only a replay.

To see exactly what the reviewer was told, read the first `kind: prompt`
record with `role: reviewer` in the debug log: `system_text` and `tail_text`.

### 6.3 Replay the reviewer on the five projects

**What a replay is.** `replay_review.py` builds the agent the way
`rudra --continue` does and calls `review_once` on the ledger already on disk.
The reviewer is the only model call: no planning, no coder, no gate.

**Prerequisites:**
- Vaayu reachable: `curl -s <base_url>/models` answers.
- The five projects in `$AB` (default `~/rudra-ab`) as `ponytail-<p>`. If they
  are gone, rebuild them from the fixtures:

  ```zsh
  scripts/evidence/open224-review-replay-2026-12-26/restore-fixtures.sh   # AB=... to choose the folder
  ```

  The fixtures hold each project's files plus its `.rudra/` state: config,
  facts, AGENTS.md and ledger. They do not hold its `.venv`. To reproduce F6
  (OPEN-230's glob), recreate a python3.9 `.venv` by hand, as the script's
  header says.

**Run:**

```zsh
cd <a scratch folder>        # the logs land in the current folder
RUDRA_REPO="<rudra checkout>" <rudra checkout>/scripts/evidence/open224-review-replay-2026-12-26/run-rv.sh <tag>
```

- `run-rv.sh` copies each project to `$AB/rv-<tag>-<p>` and never touches the
  originals. It logs `rv-<tag>.log` (start and end per project, `ALL DONE` at
  the end) and `rv-<tag>-<p>.out`.
- Five replays took 43–77 minutes on Vaayu at concurrency 1 (round 3's
  `new6` and `new5`).
- **Do not change `src/` while a replay runs.** Rudra is an editable install,
  so a replay imports whatever is on disk when it starts each project.
- To try a prompt change, make it, run the gates, then replay.

**Score:**

```zsh
cd scripts/evidence/open224-review-replay-2026-12-26
AB=$HOME/rudra-ab ../../../.venv/bin/python rv_stats.py <tag> [<tag> ...]
```

That prints calls, compactions, truncations, the longest call, output tokens,
seconds, the halt reason and the review length per replay. Then read each
`$AB/rv-<tag>-<p>/.rudra/run/logs/review-*.md` against §2.2. A verdict for the
wrong reason is wrong.

**To replay only one project,** copy the loop body in `run-rv.sh` for that
one `p`. To test one change on ultra-r0 alone (as in §5.1), edit the copy
under `$AB/rv-<tag>-ultra-r0-run0` after it is made, and run
`replay_review.py` on it directly:

```zsh
cd $AB/rv-<tag>-ultra-r0-run0 && <rudra>/.venv/bin/python -I <rudra>/scripts/evidence/open224-review-replay-2026-12-26/replay_review.py "$PWD"
```

### 6.4 Re-measure the ground truth

`../ponytail-ab-2026-12-23/a1_convert.py` checks `convert()` against known
values, and `a1_entry.py` checks the installed command. a1-checks.txt's header
says how they were run: copy the project, pip-install it into a fresh Python
3.12 venv, run both on that interpreter.

### 6.5 Check a prompt change offline first

- `tests/ponytail/test_ponytail_prompts.py` pins the reviewer prompt's
  phrases and the report order at full and ultra. A rewording that drops a
  pinned rule fails there.
- The 16 golden files pin `off` byte for byte.
- Then the three gates (CLAUDE.md §8), then a replay. The tests prove the
  prompt says something, never that the model does it.

### 6.6 Pitfalls already paid for

- **Score the reason, not just the verdict.** new5's Must fix on ultra-r0
  looks right and is wrong.
- **A replay is not a full run.** It re-runs the review on finished code. It
  says nothing about whether the coder or tester would now write different
  code.
- **Two replays are noisy** (§4.4.6).
- **`</think>` and working in a review** may be the server, not the prompt
  (§3.6).
- **The `.venv` changes behaviour.** A glob from the root lists it (F6), so a
  project with and without one are different replays.
- **The design spec is gitignored** (§1). Do not cite it in a commit as if
  the next reader has it.

---

## 7. Related items in TODO.md

| item | what | state |
|---|---|---|
| OPEN-224 | this: wrong table numbers pass review | PENDING. Owner, 2026-12-27: no longer blocks the OPEN-216 merge; to be fixed properly later |
| OPEN-231 | a planner-inferred fact is binding for every agent and nothing checks it; it seeded ultra-r0's wrong numbers | PENDING, filed with this guide |
| OPEN-228 | one batch of guessed paths trips the 3-failure stop | PENDING |
| OPEN-229 | a read deduped after compaction shed its answer, then halted | PENDING |
| OPEN-230 | an agent's glob from the root lists `.venv` | PENDING |
| OPEN-222 | the reviewer's pre-send ceiling can sit below its compaction trigger | done on the OPEN-216 branch: the ceiling is now also a compaction trigger (`middleware/summary_cutoff.py`) |
| OPEN-227 | a cap-cut review is marked incomplete | done in `d77bfea` |

---

## 8. History of the reviewer's instructions

| version | what changed | where | result (right / wrong / no verdict, of 10) |
|---|---|---|---|
| original (A/B, base) | Ponytail's review and audit, adapted | `878914e` | 3 / 6 / 1 |
| round 1 | five rules, one per wrong A/B verdict: no finding it cannot settle by reading, check names a file points at, check numbers by working a case, verdict follows findings, `Not checked:` in the clean form | `d77bfea` (with round 2) | 5 / 2 / 3 |
| round 2 | the numbers rule names the steps (put 1 unit through the formula, compare with the outside value; a round trip proves nothing); settle each finding once; OPEN-227 | `d77bfea`, **what ships** | 7 / 2 / 1 |
| round 3 | a required `Numbers:` line, one ✓/✗ per entry, before `Verdict:`; untested entries first | `round3.patch`, **withdrawn** | 5 / 2 / 3 |

The comment above `REVIEWER_METHOD` (`ponytail/__init__.py:196-222`) records
why each rule exists. Keep it in step with any change.
