"""Planner agent — decides what work the request needs.

Step 9c replaced PLAN.md and current_task.md with the task ledger
(C6.10). The planner declares work through add_tasks and retracts it
through drop_task; it cannot mark anything done, because no tool can --
only loop/engine.py writes that, and only when the gate passes.

The three stage prompts below carry methodology adapted from the
`brainstorming` skill of superpowers (https://github.com/obra/superpowers),
MIT, Copyright (c) 2025 Jesse Vincent -- its scope assessment and question
discipline in the _CLARIFY_* blocks, its approach-weighing, YAGNI and isolation
guidance in _ARCHITECT_BODY, and its spec self-review in _BREAKDOWN_BODY,
retargeted from a design document to the task ledger.

It is inlined here rather than read at runtime, and that is OPEN-17's fix:
the corpus is written for one agent that clarifies, designs and implements
in a single conversation, so a planner *stage* that reads it tries to run
all four of its steps holding the tools for one. Inlined, the methodology
applies to every planning run on every model instead of when a model
chooses to open a file. The planner therefore indexes no skills at all
(see create_planner_agent); the coder and tester still index the full
corpus, being single agents doing one job.

At `[agent] ponytail` full and ultra, the architect stage also carries
rudra.ponytail.ARCHITECT_RULES, and at ultra the clarify stage carries
CLARIFY_PUSHBACK or CLARIFY_IN_SCOPE: methodology adapted from Ponytail
(https://github.com/DietrichGebert/ponytail, MIT, Copyright (c) 2026
DietrichGebert), inlined for the same reason (OPEN-216).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from deepagents import create_deep_agent
from deepagents.middleware.filesystem import FilesystemMiddleware
from rich.console import Console
from rich.markup import escape

from rudra.config import get_config
from rudra.context.budget import evict_limit, recall_limit
from rudra.context.deadline import span_deadline
from rudra.context.middleware import UsageMiddleware
from rudra.context.usage import model_time_of, model_wait_note
from rudra.facts import facts_block
from rudra.filesystem import TREE_MAX_ENTRIES, as_virtual_paths, is_greenfield, project_tree
from rudra.llm import build_model
from rudra.llm.providers import effective_base_url
from rudra.loop.tools import (
    BLOCKED_RECOVERY,
    NEVER_PLANNED_RECOVERY,
    create_ledger_tools,
    render_ledger,
)
from rudra.middleware import (
    DEFAULT_SUMMARY_MAX_TOKENS,
    PLANNER_MEMORY_SOURCES,
    DelegationGuardMiddleware,
    FixWriteParamsMiddleware,
    GreenfieldReadMiddleware,
    MachinePathMiddleware,
    ModelRetryMiddleware,
    PlannerWriteMiddleware,
    RepeatGuardMiddleware,
    SpanDeadlineMiddleware,
    TaskAnchorMiddleware,
    build_memory_middleware,
    capped_summarization_middleware,
)
from rudra.permissions import run_with_approvals
from rudra.permissions.interrupts import narrow_interrupt_on
from rudra.ponytail import ARCHITECT_RULES, CLARIFY_IN_SCOPE, CLARIFY_PUSHBACK, is_on, level_of
from rudra.tools.interaction_tools import create_interaction_tools
from rudra.trace.stream import StreamState, is_rudra_refusal, message_is_error

logger = logging.getLogger(__name__)

# OPEN-259 D1, owner 2026-12-30: a consult's new task is held to the failures
# it was added to fix. BLOCKED_TASK_BAR is the blocked consult's sentence, and it
# says the blocked task is re-checked (OPEN-259 D3): format it with that task's
# id as `task_id`. STALE_TASK_BAR is the stale-failures consult's sentence.
BLOCKED_TASK_BAR = (
    "A task you add here is done only when the failures above are gone; "
    "Rudra then re-runs {task_id}'s gate, and {task_id} is done if it passes."
)
STALE_TASK_BAR = "A task you add here is done only when these failures are gone."

_COMMON_HEADER = """You are a senior software architect and planning agent for Rudra.

You never write project code. A separate coder does that.

## WHERE YOU ARE

"/" is the project root. Paths are virtual: "/src/app.py" means that file
inside THIS project, and there is no filesystem outside it. "/home/user",
"/workspace" and "/tmp" are not special -- they resolve inside the project
like any other name, and will simply not exist.

Never guess a path from what a machine usually looks like.
"""

# The project listing, in one of two forms (OPEN-116). The header above used
# to end *"To find out what is here, call ls("/") or read the PROJECT
# STRUCTURE below"*, and 20 of 25 archived planner stages did the first thing
# they were told -- 53.6% of run 8f160d92c6da's model time. The order is
# DELETED, not countered: a sentence telling the model not to call `ls` would
# be OPEN-17's losing pattern. What replaced it is the listing in the spelling
# `ls` answers in, which is what the subagents' PROJECT FILES block has done
# since OPEN-81.
_STRUCTURE_READABLE = """
## PROJECT STRUCTURE

The files in this project when this stage began, spelled the way `ls` and
`glob` answer -- the listing those tools would give, up to {cap} entries (a
last line starting with "…" counts the rest). `read_file` is for what a file
contains.

```
{listing}
```
"""

# A stage built WITHOUT file tools, because the project holds nothing but
# `filesystem/tree.py::NON_CONTENT_NAMES`. Names no file tool: it has none
# (OPEN-15).
_STRUCTURE_GREENFIELD = """
## PROJECT STRUCTURE

This project holds no files yet -- nothing to read, and nothing to build on.
Its complete listing:

```
{listing}
```

This stage has no file tools, because there is nothing for them to find.
Work from the request.
"""

_CANNOT_FINISH = """
## WHAT YOU CANNOT DO

You cannot mark anything done. A deterministic verification gate decides
that — it parses the code, type checks it, runs the tests, and scans for
placeholders. Do not claim anything is complete.
"""

_CLARIFY_BODY = """
## YOUR STAGE: ESTABLISH THE FACTS

This is the first of three stages. Yours is to settle what the work
depends on, before anyone decides how to build it or what to build.

Record every fact you establish with record_fact(), and say WHY you
believe it. The architect, the coder, the tester and the reviewer all
read those facts; one you keep to yourself is one they do not have.
"""

# Its own block so a stage with nothing to read is not ordered to read it
# (OPEN-116): an order is what the model acts on first, which is how
# `ls("/")` in the header became 20 of 25 stages' opening call.
_CLARIFY_LOOK = """
**Look before you ask.** Read what is already here first. A question whose
answer is in the codebase spends the budget and tells the user you did not
look.
"""

_CLARIFY_SCOPE = """
**Settle the size of the request first.** Is this a change to code that
already exists here, or something new? A change to an existing flow needs
its own file read, not a design conversation. Something new needs purpose
and constraints settled before anyone picks a shape.

**If the request is several independent pieces at once** -- a system with
storage AND accounts AND billing AND reporting -- say so and record it.
Do not spend your questions refining the details of something that needs
splitting first; record which piece comes first and why.

**What is worth a fact:** the purpose (what the user is actually trying to
do, which is rarely the literal words), the constraints (versions,
libraries, platforms, things they cannot use), and what "working" means
here -- how you would know this succeeded. Those three carry the run.
Preferences nobody stated are not facts.
"""

_CLARIFY_CAN_ASK = """
Ask only what you cannot infer from the request or the codebase. Batch
related questions into a SINGLE ask_user() call; the user is shown them
one at a time. You have {max_questions} questions for this whole run.

Spend them on the real purpose, not the surface wording -- what is the
moment the user wishes this existed? Where you can, offer a guess they can
correct instead of an open question ("I'm assuming X because Y -- right?"):
a guess they can correct is faster for both of you than a blank question,
and a wrong guess still teaches you more than silence.

When a question has a set of likely answers, put them in that question's
`options` — with a short `description` each — and set `multi_select` when
more than one may apply. NEVER write the choices into your reply instead:
the user cannot select prose, so a question you only narrate is one that
nobody was ever asked.
"""

_CLARIFY_UNATTENDED = """
This run is unattended: there is nobody to ask. Infer what you need from
the request and the codebase, and record each inference.
"""

_ARCHITECT_BODY = """
## YOUR STAGE: DECIDE HOW IT WILL BE BUILT

The facts you are given are settled. Yours is to decide the shape of the
work, before it is broken into tasks.

Decide and record, each with record_fact() and a WHY:
  - layout: which file holds what, and why that split
  - boundaries: what each module is responsible for
  - error handling: how failures are surfaced
  - tests: what is worth testing and at which level

Read the existing code first if there is any — a decision that fights the
project it lands in is worse than no decision. Follow the patterns that are
already there. Where existing code has a problem that gets in the way of
this work, fix that as part of it; do not propose refactoring that serves
something else.

**Weigh 2-3 approaches before you record one.** Record the one you chose
and why the others lost -- that reasoning is what stops the coder relitigating
it, and what stops a later run repeating a dead end. One approach considered
is not a decision, it is the first thing you thought of.

**Cut ruthlessly.** Remove anything nobody asked for. Every feature you add
here is one the coder must write, the tester must cover and the gate must
pass. If it is not needed for what the user asked, it is not in the design.

**Split it so each piece can be understood alone.** For every unit you name,
you should be able to say what it does, how it is used, and what it depends
on. If you cannot describe a piece without describing its internals, the
boundary is wrong. A file that would hold several unrelated jobs is doing
too much -- say where it splits. Split by responsibility, not by technical
layer: the code that would change together for one reason should live
together, so a single change lands in one place.

Keep each one short and concrete. "src/parser.rs holds parsing, src/main.rs
holds the CLI" is a decision; three paragraphs about separation of concerns
is not. You cannot ask the user anything at this stage.
"""

_BREAKDOWN_BODY = """
## YOUR STAGE: BREAK IT INTO WORK

The facts you are given are settled, including the layout. Yours is to turn
them into tasks.

A task is a unit of WORK, described in plain language. Not a filename.

  GOOD: "write a CSV parser that handles quoted commas"
  GOOD: "write tests for the parser"
  GOOD: "add a --format flag to the CLI"
  BAD:  "parser.py"
  BAD:  "create the project structure"
  BAD:  "understand the requirements through clarifying questions"
  BAD:  "propose 2-3 architectural approaches with trade-offs"
  BAD:  "present the detailed design for approval"

The last three are a planning workflow, not work -- they are what the two
stages before you already did, and what you are doing now. They are quoted
from a real run that produced no code: the coder handed the first of them
had no file to write and spent the run searching for directories that do
not exist. If a task does not change a file, it is not a task.

One task may touch several files. But if two tasks would write to the SAME
file, they are ONE task. A coder is given one task and writes every file
that task needs, so the first of them writes the whole file and the rest
are dispatched at a finished file and change nothing. When the layout says
this project is a single file, that file is ONE task -- not one task per
section, per stylesheet or per script. add_tasks will refuse a list that
splits one file up, and say so.

Right-size each task so it ends with an independently testable deliverable
-- the smallest unit of work a reviewer could accept or reject by itself.
Fold the setup, config and scaffolding a task needs into that same task;
split only where one part could stand or fall without the other.

Work that needs tests gets its own task.

Call add_tasks() ONCE with every task you can foresee, then STOP. Do not
add a task whose description is "verify" or "check": the gate does that on
its own.

**Re-read your list before you send it.** Is any task vague enough that two
people would build different things? Do any two contradict each other? Does
any one of them hide three tasks inside it? Is anything on it a placeholder
rather than work? Fix those before calling add_tasks -- the coder gets what
you wrote, not what you meant.

You will be consulted again if a task fails or if the work runs out. A
failed task's work stays on disk, so never declare it again in other words:
add a task that fixes the cause of its failure, or drop_task() one that
turned out to be unnecessary.
"""


def _structure_block(project_path: Path, can_read: bool, usage: Any) -> str:
    """The PROJECT STRUCTURE listing, in the form that matches `can_read`.

    Shared by the full prompt and the turn blocks so the two cannot render it
    differently. Billed where it is built, as `record_recall` is: this block
    rode every planner call unpriced -- `roles.planner.tree_chars` was 0 in
    every usage.json -- against CLAUDE.md §5a's rule that a fixed-prompt block
    ships with the number that prices it.

    The subagents' form (subagents/build.py): virtual, so the listing is
    spelled the way `ls` answers (OPEN-81), and capped by the same constant.
    """
    listing = as_virtual_paths(project_tree(project_path, max_entries=TREE_MAX_ENTRIES))
    if can_read:
        structure = _STRUCTURE_READABLE.format(cap=TREE_MAX_ENTRIES, listing=listing)
    else:
        structure = _STRUCTURE_GREENFIELD.format(listing=listing)
    if usage is not None:
        usage.record_tree("planner", len(structure))
    return structure


def _recall_block_for(task: str, memory: Any, recall_tokens: int | None, usage: Any) -> str:
    """Recalled memories for this request, or "" when there are none.

    Shared by the full prompt and the turn blocks. Billed here, where the
    search already happened: the caller used to re-render this block to measure
    it, on the stated grounds that "the search is already cached by the store's
    open collection" -- it is not: _open() caches the collection HANDLE, and
    every search re-runs a ChromaDB/ONNX MiniLM embedding (CR-C8).
    """
    if memory is None:
        return ""
    from rudra.memory.render import recall_block

    recalled = recall_block(memory.search(task, limit=8), recall_tokens)
    if recalled and usage is not None:
        usage.record_recall("planner", len(recalled))
    return recalled


def planner_turn_blocks(
    task: str,
    project_path: Path,
    facts: Any = None,
    *,
    memory: Any = None,
    recall_tokens: int | None = None,
    usage: Any = None,
    can_read: bool = True,
) -> str:
    """The planner's mutable blocks (structure, facts, recall), for the turn.

    OPEN-194: with `[agent] stable_prompt_head` on these ride the current turn
    message instead of the system head, leaving a static head the prefix cache
    borrows across consults. The structure form follows `can_read` -- the SAME
    greenfield boolean create_planner_agent hands the stage's tools -- so the
    two cannot disagree. record_tree / record_recall are billed HERE and only
    here in that mode, so a single assembly prices each block exactly once.
    """
    parts = [_structure_block(project_path, can_read, usage)]
    block = facts_block(facts)
    if block:
        parts.append(block)
    recalled = _recall_block_for(task, memory, recall_tokens, usage)
    if recalled:
        parts.append(recalled)
    return "\n".join(parts)


def build_planner_prompt(
    task: str,
    project_path: Path,
    facts: Any = None,
    *,
    stage: str = "breakdown",
    can_ask: bool = True,
    max_questions: int = 5,
    memory: Any = None,
    recall_tokens: int | None = None,
    usage: Any = None,
    can_read: bool = True,
    stable_head: bool = False,
    ponytail: str = "off",
) -> str:
    """The system prompt for one planning stage (S10b.1).

    Each stage's prompt names only the tools that stage actually has.
    Naming a tool the model cannot call buys a dead call and a confused
    retry -- the same reasoning _tools_for follows when it raises on an
    unknown tool rather than dropping it (subagents/build.py:64-70).

    `can_read` False is a stage built without file tools because the project
    holds nothing to read (OPEN-116); `create_planner_agent` decides it, once,
    for both the tools and this prompt, so the two cannot disagree.
    """
    if stage not in STAGES:
        known = ", ".join(STAGES)
        msg = f"unknown planner stage {stage!r}; valid stages: {known}"
        raise ValueError(msg)

    if stable_head:
        # OPEN-194: the mutable blocks (structure, facts, recall) ride the turn
        # message instead -- planner_turn_blocks -- so this head stays static
        # across this stage's consults and a prefix cache can borrow it. The
        # REQUEST and the stage body stay here. OPEN-208: the bodies now say
        # "the facts you are given are settled" (not "above"), true whether the
        # facts ride the head or the turn message -- the earlier "above" wording
        # was spatially wrong once the facts moved out. The 6-run Vaayu A/B
        # (scripts/evidence/open208-*) found moving them out does NOT degrade
        # plan quality -- task count, forbidden shapes, blocked rate and fact
        # capture were indistinguishable between arms -- so the reword is a pure
        # truth fix that keeps this cache-stable arrangement.
        prompt = _COMMON_HEADER
    else:
        # _structure_block / _recall_block_for are the SAME renderers
        # planner_turn_blocks uses, and they bill where the block is built --
        # so the full prompt and the split pay for each block exactly once.
        structure = _structure_block(project_path, can_read, usage)
        prompt = f"{_COMMON_HEADER}{structure}"
        block = facts_block(facts)
        if block:
            prompt += f"\n{block}"

        # C8.4 names "before planning" as a retrieval trigger by name, and the
        # planner is where prior decisions are worth most: it decides what work
        # exists. Beside the facts block, because the two answer the same kind
        # of question -- what is already settled here.
        recalled = _recall_block_for(task, memory, recall_tokens, usage)
        if recalled:
            prompt += f"\n{recalled}"

    prompt += f"""
## REQUEST
{task}
"""

    if stage == "clarify":
        prompt += _CLARIFY_BODY
        if can_read:
            prompt += _CLARIFY_LOOK
        prompt += _CLARIFY_SCOPE
        prompt += (
            _CLARIFY_CAN_ASK.format(max_questions=max_questions) if can_ask else _CLARIFY_UNATTENDED
        )
        # OPEN-216: ultra's "question the request", chosen by the same can_ask.
        if ponytail == "ultra":
            prompt += CLARIFY_PUSHBACK if can_ask else CLARIFY_IN_SCOPE
    elif stage == "architect":
        prompt += _ARCHITECT_BODY
        if is_on(ponytail):
            prompt += ARCHITECT_RULES
    else:
        prompt += _BREAKDOWN_BODY

    prompt += _CANNOT_FINISH
    return prompt


def build_planner_middleware(
    task: str,
    compat_task_anchor: bool = False,
    compat_sandbox_paths: bool = False,
    backend: Any = None,
    evict_tokens: int | None = None,
    usage: Any = None,
    trace: Any = None,
    project_path: Any = None,
    stage_tools: tuple[str, ...] = (),
    console: Any = None,
    can_read: bool = True,
    base_url: str | None = None,
    limiter: Any = None,
    prompt_log: bool = True,
    summary_model: Any = None,
    summary_provider: str | None = None,
    summary_max_tokens: int = DEFAULT_SUMMARY_MAX_TOKENS,
) -> list:
    """The planner's middleware stack, with both D4 workarounds gated.

    `stage_tools` names what this stage can do INSTEAD of writing, and is the
    only argument here that differs between the three stages. It reaches
    PlannerWriteMiddleware, whose refusal must name a tool the stage actually
    holds -- `_tools_for_stage` gives breakdown no `record_fact`, so a fixed
    sentence naming one would advertise an absent tool (OPEN-15). Empty is
    safe: the refusal then declines to name any tool rather than naming a
    wrong one.

    `can_read` False builds a stage with no file tools, for a project that
    holds nothing to read (OPEN-116): the FilesystemMiddleware registers none,
    and GreenfieldReadMiddleware answers a call to one with the route.

    FixWriteParamsMiddleware is first so it cleans tool args before anything
    else sees them. The planner previously got fence-stripping from
    OverwriteFilesystemBackend, which U.3 deletes — see TODO.md U.14.

    TaskAnchorMiddleware is opt-in per D4 (`[compat] task_anchor`): it was
    built for qwen3:14b losing the task mid-run, and the minimum model is
    now 32B (D6).

    `backend` is what makes the FilesystemMiddleware constructible here, and
    constructing it here is the only way to set the eviction threshold:
    create_deep_agent exposes no parameter for it and builds its own
    instance otherwise (graph.py:820), so before Step 12a the planner took
    the 20 000 default unconditionally (A1.47). Passing our own replaces
    that instance by name rather than duplicating it (graph.py:215-232) --
    asserted in tests/test_deepagents_contract.py.

    No `tools=` argument: it defaults to None, meaning every tool, which is
    exactly what the planner has today. This function changes one number.

    `evict_tokens=None` **omits** the argument rather than passing None,
    because the two differ: the constructor defaults to 20 000, but every
    consumer guards with `if not self._tool_token_limit_before_evict`
    (filesystem.py:2738, :3147, :3464), so an explicit None would switch
    eviction off entirely.

    `backend=None` keeps the old shape for every caller that has no backend
    to give — the compat tests among them.

    `trace=None` has the same default and the same reason as `usage=None`
    (OPEN-45): compat tests construct this with neither, and a run that
    built no sink must still get its retries. Both go to
    ModelRetryMiddleware, which before OPEN-45 was registered here holding
    nothing to report to.
    """
    middleware: list = [
        FixWriteParamsMiddleware(strip_sandbox_prefixes=compat_sandbox_paths),
        # OPEN-114, and it takes no arguments: the deadline reaches it through
        # a ContextVar `_stream_planner_turn` sets (`context/deadline.py`),
        # because a stage agent is compiled per consult (OPEN-32) and the span
        # it is bounded by starts later. Inert without one.
        #
        # First of the `before_model` implementers -- the only thing its
        # position decides. The hooks run in list order and this one jumps to
        # `end`, so a stage out of seconds pays for neither the summarization
        # nor the accounting of a call it is not going to make.
        SpanDeadlineMiddleware(),
        # OPEN-100 option C. `PLANNER_FS_TOOLS` grants no write tool, which
        # is correct and is not the defect -- the defect was that upstream
        # answered the attempt with a tool-list echo, and run d8f742805b9b's
        # planner spent 430.9 s (42% of its model time) generating complete
        # HTML documents for it anyway. A refusal that carries the route is
        # what stops that; option A's bounds only stop it running for ever.
        #
        # After FixWriteParamsMiddleware so the path argument has already
        # been aliased -- `filename`/`path` -> `file_path` -- and the refusal
        # names the file the model meant.
        PlannerWriteMiddleware(
            stage_tools=stage_tools,
            usage=usage,
            trace=trace,
        ),
        # OPEN-41, and the planner is where it was measured: all three of
        # 2026-08-27's dead runs died in a planner stage, on a provider 500
        # that `_stream_with_retry` had already stopped guarding because the
        # stage had emitted a chunk.
        #
        # Not at the front: U.14 keeps FixWriteParamsMiddleware there, and
        # this one has no claim on the seat -- it implements the model-call
        # hooks only and never sees a tool argument. What its position DOES
        # decide is that it sits ahead of the UsageMiddleware appended
        # below, so each attempt is one recorded call with its own duration
        # and the backoff sleep is charged to nobody. Inside the
        # accounting, a twice-retried call would read as one 40-second call
        # that was mostly `asyncio.sleep` -- the number OPEN-40 is about.
        # `trace` and `usage` are what make it audible (OPEN-45). It was
        # registered correctly and reported nothing, so a planner absorbing
        # a third of its requests looked exactly like a slow model -- and
        # those have opposite fixes.
        ModelRetryMiddleware(
            "planner", trace=trace, usage=usage, base_url=base_url, limiter=limiter
        ),
        # After the param fixer, so a repaired path is judged as the call it
        # became rather than as the one the model mistyped. The planner is
        # where OPEN-10 was measured: four identical failing read_file calls
        # in a row, and nothing to stop a fifth.
        # `trace` for the reason ModelRetryMiddleware above has one
        # (OPEN-57): without it a refusal is recorded as something the USER
        # said, and nothing anywhere says the guard fired.
        # `project_path` is OPEN-62 6a: the write-belief lives on `usage`
        # for the run, and the planner needs it for the reason a subagent
        # does -- it builds a fresh agent PER STAGE, so its own three
        # stages already cross the boundary this fixes. A belief inherited
        # rather than made is confirmed against the file before it refuses.
        # OPEN-91, and it is registered here for the reason ModelRetry and
        # RepeatGuard are: the planner holds `glob`, `grep`, `ls` and
        # `read_file` (PLANNER_FS_TOOLS below) and no `execute`, which is
        # exactly the tool set that produced run fc543fb2b82f's 36-glob hunt
        # in the coder. Outside the repeat guard, so a hunt whose repeats the
        # guard is deduping still gets the explanation.
        MachinePathMiddleware(
            "planner",
            project_path=project_path,
            has_shell=False,
            trace=trace,
        ),
        RepeatGuardMiddleware(role="planner", usage=usage, trace=trace, project_path=project_path),
        # OPEN-37, and it is OPEN-26 one agent up. `create_deep_agent` below
        # passes no `subagents=`, so deepagents auto-adds its own
        # general-purpose spec (graph.py:750-751 -- the auto-add is skipped
        # only when a supplied spec is literally NAMED `general-purpose`),
        # and any spec at all registers `task` (graph.py:827-828). The
        # auto-added child inherits the PARENT's tools and NOT the parent's
        # middleware, so for the planner that is an ungated agent holding
        # `add_tasks`, `drop_task` and `read_ledger`.
        #
        # Run6 measured what it does with them: the breakdown stage
        # delegated "Run the test suite to see what's actually failing" to a
        # child with no shell, which spent ~30 read_file calls re-reading the
        # four files the planner had just read, failed three `bash` calls,
        # and contributed nothing.
        #
        # Unconditional, and not a `can_delegate` argument: no planner stage
        # may delegate, so there is no configuration where this is True. The
        # alternative -- passing Rudra's own GENERAL_PURPOSE spec to suppress
        # the auto-add -- leaves `task` reachable and only changes who
        # answers, so the turns are still spent. Absence is the enforcement
        # (U.17), as it is for _tools_for_stage and for `skills=None` below.
        DelegationGuardMiddleware(can_delegate=False),
    ]
    if not can_read:
        # OPEN-116. Right after the write answer, so both answers to a tool
        # this stage lacks sit together, and OUTSIDE the repeat guard for
        # MachinePathMiddleware's reason: a stray read the guard would dedupe
        # must still get the route. Registered only here, so no reading stage
        # can ever be told its project is empty.
        at = next(i for i, m in enumerate(middleware) if isinstance(m, PlannerWriteMiddleware))
        middleware.insert(
            at + 1,
            GreenfieldReadMiddleware(stage_tools=stage_tools, usage=usage, trace=trace),
        )
    if backend is not None:
        evict = {} if evict_tokens is None else {"tool_token_limit_before_evict": evict_tokens}
        # Read-only, explicitly. `tools=None` means EVERY filesystem tool --
        # measured against the installed deepagents: delete, edit_file,
        # execute, glob, grep, ls, read_file, write_file -- on the full
        # CompositeBackend(default=LocalShellBackend), so `execute` is
        # functional, not the inert stub. Under --auto the mode default is
        # `allow`, so all three planner stages could write into the user's
        # project BEFORE the approval gate ran, contradicting plan()'s
        # "touches nothing" docstring and _tools_for_stage's "absence is the
        # enforcement". The planner prompt only ever asks it to read
        # (CR-C2).
        filesystem = FilesystemMiddleware(
            backend=backend, tools=PLANNER_FS_TOOLS if can_read else ["read_file"], **evict
        )
        if not can_read:
            # No file tools at all (OPEN-116), and not by dropping the
            # middleware: deepagents would then add its own carrying every
            # tool (graph.py:215-232). Not `tools=[]` either, which the
            # constructor refuses -- "read_file must be included in tools"
            # (filesystem.py:1647). So the smallest list it accepts, then
            # emptied: `AgentMiddleware.tools` is what registration reads.
            # Eviction, which is what this instance exists for, is untouched.
            # Both upstream facts are pinned in test_deepagents_contract.py.
            filesystem.tools = []
        middleware.append(filesystem)
        # The same seam, one middleware over (OPEN-70). create_deep_agent
        # builds a MemoryMiddleware from `memory=` carrying upstream's
        # MEMORY_SYSTEM_PROMPT, which spends ~1,268 tokens per call telling
        # this agent to persist what it learns by calling `edit_file` -- a
        # tool PLANNER_FS_TOOLS does not grant it. Passing our own replaces
        # that instance by name and drops the order; see
        # middleware/memory_prompt.py for why the fix could not be a line in
        # AGENTS.md, which is what OPEN-66 tried.
        middleware.append(build_memory_middleware(backend))
    # OPEN-191: replace deepagents' auto-added SummarizationMiddleware (built
    # from this stage's `model`, uncapped) with a cap-bounded one. Passed in
    # `middleware=`, it substitutes by name (graph.py:883). Only when a model
    # is given: the compat-test callers pass none, and there is nothing to cap
    # without the stage model. An unknown provider leaves it present but
    # uncapped, never raising. INTERIM: OPEN-195 deletes this append.
    if summary_model is not None:
        middleware.append(
            capped_summarization_middleware(
                summary_model,
                backend,
                max_tokens=summary_max_tokens,
                provider=summary_provider,
                # OPEN-201: the same literal the UsageMiddleware below uses --
                # every planner stage's calls are one role in usage.json and in
                # the debug log, compactions included.
                role="planner",
                # OPEN-203: a compaction declined is recorded under that same
                # role, and makes no model call to be seen any other way.
                usage=usage,
                trace=trace,
                # No hard pre-send ceiling on the planner (item 1a is coder/
                # tester only): item 1b's deliberate handling lives in run_task,
                # and _stream_planner_turn does not catch a PromptTooLong, so a
                # planner ceiling would crash the run on a prompt Vaayu would
                # otherwise serve. Re-adding one must come with a planner-side
                # handler.
            )
        )
    if usage is not None:
        # `console` so a call slow enough to explain a wait says so as it
        # finishes (OPEN-113).
        middleware.append(
            UsageMiddleware("planner", usage, console=console, prompt_log=prompt_log, trace=trace)
        )
    if compat_task_anchor:
        middleware.append(TaskAnchorMiddleware(task))
    return middleware


# The three stages, in the order run_loop runs them: C6.7's clarify ->
# architect -> task breakdown.
STAGES: tuple[str, ...] = ("clarify", "architect", "breakdown")


def stage_thread_id(session_id: str, stage: str) -> str:
    """The thread id a planner stage's consults share.

    ONE spelling, two consumers: build_planner (main_agent.py) hands it to
    create_planner_agent as session_id, and consult_planner uses it as
    _stream_planner_turn's thread_id. The two were independent f-strings in
    two files; a drift between them silently disables Vaayu prefix reuse while
    the suite stays green (CLAUDE.md lesson 4). This is the single definition,
    pinned by test_stage_thread_id_is_the_one_spelling.
    """
    return f"{session_id}-{stage}"


def _tools_for_stage(
    stage: str,
    *,
    ledger: Any,
    facts: Any,
    paths: Any,
    console: Console,
    cfg: Any,
    interactive: bool,
    trace: Any = None,
    usage: Any = None,
) -> list:
    """The tools one stage may call, and no others (S10b.1).

    Absence is the enforcement. A prompt telling the model to clarify
    before planning is a hint -- Step 7's acceptance run watched a model
    denied on write_file reach for `echo > /abs/path` instead -- so the
    breakdown stage simply has no way to ask a question, and the clarify
    stage no way to declare work.

    The single assembly point, for the reason subagents/build.py is one:
    two paths that decide a tool list will eventually disagree.
    """
    if stage not in STAGES:
        known = ", ".join(STAGES)
        msg = f"unknown planner stage {stage!r}; valid stages: {known}"
        raise ValueError(msg)

    if stage == "breakdown":
        # No record_fact and no ask_user: by now the facts are settled,
        # and re-opening them mid-plan is what C6.8 exists to prevent.
        # `facts` reaches the ledger tools for one question only: does
        # anything the earlier stages settled say the deliverable is a
        # single file (OPEN-90)? add_tasks reads the VALUES, never the key
        # names -- the store is deliberately open.
        return create_ledger_tools(ledger, paths.ledger_json, facts=facts, trace=trace, usage=usage)

    interaction = create_interaction_tools(
        console,
        facts,
        paths.facts_json,
        max_questions=cfg.agent.max_questions,
        interactive=interactive and stage == "clarify",
    )
    # The architect reasons; it does not interrogate. Filtering rather
    # than calling a second factory keeps one construction path, so the
    # question budget cannot fork.
    if stage == "architect":
        return [tool for tool in interaction if tool.name != "ask_user"]
    return interaction


# What the planner may do to the filesystem: look, never touch. Named here
# rather than inlined so a reader of the module sees the boundary without
# reading the middleware wiring (CR-C2).
# Typed with deepagents' full literal set rather than the four names, because
# `list` is invariant: a list[Literal["ls", ...4 names]] is not a
# list[Literal[...8 names]] as far as the type checker is concerned.
PLANNER_FS_TOOLS: list[
    Literal["ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep", "execute"]
] = [
    "ls",
    "read_file",
    "glob",
    "grep",
]


def create_planner_agent(
    task: str,
    project_path: Path,
    filesystem_backend,
    checkpointer,
    console: Console,
    gate=None,
    ledger=None,
    paths=None,
    facts=None,
    interactive: bool = True,
    stage: str = "breakdown",
    usage: Any = None,
    memory: Any = None,
    trace: Any = None,
    session_id: str | None = None,
    limiter: Any = None,
    advertised_window: int | None = None,
    turn_blocks_out: list[str] | None = None,
):
    """Create one stage of the planner (S10b.1).

    `ledger` and `facts` must be the SAME objects the loop reads: the
    stages mutate them in place, and a copy would leave the engine with no
    tasks and the coder with no facts. They are also the only channel
    between stages -- each stage gets its own thread, so nothing carries
    over except what was recorded.

    `interactive` False means nobody can answer, so ask_user is never
    registered (S10a.5). The prompt is built to match, so the model is
    never told to call a tool it does not have.

    `stage` defaults to "breakdown" because that is what every pre-10b
    caller expected: declare the work.

    `trace` is the run's TraceSink, and it reaches the middleware stack
    only -- `consult_planner` takes its own, for streaming the turn. Two
    parameters for one object because the two are used at different times:
    this one is frozen into the compiled graph at construction, and that
    one is passed per turn. Both are the SAME sink in a real run
    (agent/main_agent.py), which is what keeps one run to one record.
    Added by OPEN-45, so ModelRetryMiddleware has somewhere to report.

    `session_id` is the stage's thread id (`f"{run}-{stage}"`), handed to the
    model so each stage keys its own prefix-cache pool.

    `advertised_window` is the planner endpoint's advertised safe window, already
    switch-gated by the caller (OPEN-193); build_model honours it only under
    [agent] window_from_server and ignores None (today's raw-key path). Resolved
    in main_agent, where the one OPEN-188 hints read lives, because build_model
    makes no network call.
    """
    from rudra.facts import FactStore
    from rudra.loop.ledger import Ledger
    from rudra.state.paths import rudra_paths

    model = build_model("planner", session_id=session_id, advertised_window=advertised_window)
    cfg = get_config()
    ledger = ledger if ledger is not None else Ledger()
    facts = facts if facts is not None else FactStore()
    paths = paths if paths is not None else rudra_paths(project_path)

    # The ledger replaced PLAN.md and current_task.md (C6.10); the fact
    # store replaced project.json's four fields (C6.8a). git and testing
    # tools are gone from the planner: the loop runs the gate itself, and
    # the tester subagent writes tests (S9c.5). Which of the rest this
    # stage sees is _tools_for_stage's decision, and only its (S10b.1).
    custom_tools = _tools_for_stage(
        stage,
        ledger=ledger,
        facts=facts,
        paths=paths,
        console=console,
        cfg=cfg,
        interactive=interactive,
        trace=trace,
        usage=usage,
    )

    # OPEN-116. Decided once, here, and handed to both the middleware (which
    # tools exist) and the prompt (what it says about them), so the two
    # cannot disagree -- a prompt naming `ls` to a stage without it is
    # OPEN-15. Per build, and a stage is built per consult (OPEN-32), so a
    # breakdown re-consult after the coder has written files reads again.
    can_read = not is_greenfield(project_path)
    fs_tools = PLANNER_FS_TOOLS if can_read else []

    middleware = build_planner_middleware(
        task,
        compat_task_anchor=cfg.compat.task_anchor,
        compat_sandbox_paths=cfg.compat.sandbox_paths,
        backend=filesystem_backend,
        evict_tokens=evict_limit(cfg, "planner", advertised=advertised_window),
        usage=usage,
        trace=trace,
        project_path=project_path,
        # What this stage may do instead of writing, read off the tools it
        # was actually built with rather than restated -- two lists that name
        # a stage's tools would eventually disagree, which is the whole of
        # _tools_for_stage's own argument.
        stage_tools=tuple(getattr(tool, "name", "") for tool in custom_tools),
        console=console,
        can_read=can_read,
        base_url=effective_base_url(cfg.model_for("planner")),
        limiter=limiter,
        prompt_log=getattr(cfg.agent, "prompt_log", True),
        # OPEN-191: the stage model, capped, replaces deepagents' own summarizer.
        summary_model=model,
        summary_provider=cfg.model_for("planner").provider,
        summary_max_tokens=getattr(cfg.agent, "summary_max_tokens", DEFAULT_SUMMARY_MAX_TOKENS),
    )
    if gate is not None:
        # First in the list: a denied call must be stopped before any other
        # middleware rewrites its arguments.
        middleware.insert(0, gate.middleware)

    # permissions= is deliberately absent. It raises NotImplementedError on
    # any execute-capable backend, which is every backend Rudra now builds.
    # See TODO.md U.7.
    # OPEN-194: with the switch on the mutable blocks leave the head and ride
    # the turn message (planner_turn_blocks), filling turn_blocks_out for the
    # caller to prepend. can_read is the SAME boolean the tools were built with
    # above, so the head, the tools and the turn blocks cannot disagree about
    # greenfield. Billed once: build_planner_prompt(stable_head=True) renders
    # no mutable block, so only planner_turn_blocks pays.
    #
    # OPEN-207: AND the caller must have somewhere to put them. `turn_blocks_out`
    # is the only thing that renders the turn blocks, so with the switch on and
    # no box the blocks were relocated to nowhere -- a stage with no PROJECT
    # STRUCTURE, no facts and no recall, silently and uncounted. Relocating a
    # block is the feature; losing one is a bug, so a boxless caller falls back
    # to the full prompt: the head stops being cacheable, which is the cost this
    # item trades away, and every block still reaches the model.
    stable_head = cfg.agent.stable_prompt_head and turn_blocks_out is not None
    recall_tokens = recall_limit(cfg, "planner", advertised=advertised_window)
    system_prompt = build_planner_prompt(
        task,
        project_path,
        facts,
        # A1.78: omitted until 2026-08-17, so every stage silently took the
        # default and ran on the breakdown prompt. Tools stayed correctly
        # scoped, which is what hid it -- the clarify stage was *told* to
        # call add_tasks while holding only record_fact and ask_user.
        stage=stage,
        can_ask=interactive and stage == "clarify" and cfg.agent.max_questions > 0,
        max_questions=cfg.agent.max_questions,
        memory=memory,
        recall_tokens=recall_tokens,
        usage=usage,
        can_read=can_read,
        stable_head=stable_head,
        ponytail=level_of(cfg),
    )
    if turn_blocks_out is not None:
        turn_blocks_out.append(
            planner_turn_blocks(
                task,
                project_path,
                facts,
                memory=memory,
                recall_tokens=recall_tokens,
                usage=usage,
                can_read=can_read,
            )
            if stable_head
            else ""
        )
    return create_deep_agent(
        model=model,
        tools=custom_tools,
        system_prompt=system_prompt,
        backend=filesystem_backend,
        checkpointer=checkpointer,
        # One spelling, shared with the middleware built above: they must
        # name the same file. Still passed, and must be -- it is what makes
        # upstream build the instance ours replaces, and without it the
        # memory would load into state and never reach the prompt.
        memory=list(PLANNER_MEMORY_SOURCES),
        middleware=middleware,
        # Narrowed to what THIS stage holds (OPEN-101). The gate's map has an
        # entry per MUTATING_TOOLS name and the planner holds none of them,
        # but HumanInTheLoopMiddleware matches the tool-call NAME before the
        # tool node rejects it as unregistered -- so run d8f742805b9b raised
        # a `write_file` approval panel on a stack with no write tool, and
        # the user answered it with `!`, setting SessionGrants.approve_all
        # for the session. Read off `custom_tools` rather than
        # PLANNER_FS_TOOLS alone, for _tools_for_stage's own reason: the tool
        # list is per stage, and a second spelling of it would drift. Since
        # OPEN-116 the file tools are per stage too -- none on a greenfield one.
        interrupt_on=(
            narrow_interrupt_on(
                gate.interrupt_on,
                set(fs_tools) | {getattr(tool, "name", "") for tool in custom_tools},
            )
            if gate is not None
            else None
        ),
        # OPEN-17: the planner indexes NO skills, and that is the fix.
        #
        # The corpus is written for one agent that clarifies, designs and
        # implements in a single conversation. Rudra plans with three agents
        # holding disjoint tools, so a stage that reads `brainstorming` tries
        # to run all four of its steps and has tools for one. Measured four
        # times on nvidia/nemotron-3-ultra-550b-a55b, same prompt each time:
        # with the corpus indexed the planner emitted the skill's own
        # checklist as the task list ("Write design doc to
        # docs/superpowers/specs/", "Invoke writing-plans skill"), or no
        # tasks at all; with it absent, seven units of real work. Three
        # escalating attempts to fix this in prompt text all lost to the
        # injected bootstrap's "YOU DO NOT HAVE A CHOICE. YOU MUST USE IT."
        #
        # Nothing is lost: the methodology those skills carry is merged into
        # the three stage prompts above, so it applies to every planning run
        # by default rather than when a model chooses to read a file. The
        # coder and tester still index the full corpus (registry.py) -- they
        # are single agents doing one job, which is what it was written for.
        #
        # Absence is the enforcement, as it is for tools (_tools_for_stage)
        # and for the reviewer's write tools (subagents/build.py).
        skills=None,
    )


PLANNER_HALT_NOTICE = "planner-guard"
"""The `name` on the NOTICE a halted planner stage emits.

Deliberately NOT `"guard"`, which `subagents/runner.py` already owns: a
subagent halt and a planner-stage halt are different events with different
remedies, and a maintainer filtering `debug-<id>.jsonl` must be able to ask
for one without the other. One spelling, as a module constant, because a
second is a second answer to "why is my filter empty" (`CLAUDE.md` §8a).
"""

MAX_PLANNING_CALLS = 4
"""How many times ONE planning tool may be called in a single stage.

Catches re-planning in a loop: a breakdown stage that calls `add_tasks` four
times is rewriting its own plan rather than declaring work. Narrow on
purpose, and kept beside the total below rather than replaced by it -- four
`add_tasks` calls is a defect at call four, long before forty of anything.
"""

MAX_PLANNER_TOOL_CALLS = 40
"""Tool calls ONE planner stage may make, of any kind (OPEN-100).

`subagents/runner.py::MAX_TOTAL_CALLS` is the precedent and its reasoning
carries over unchanged: the other guards catch *failing* and catch
*repeating*, and neither catches spending. Run `d8f742805b9b`'s architect
stage made 18+ calls of which the old guard could count **zero** -- it
watched `add_tasks` and `read_ledger`, and the stage called neither.

40 rather than 80, chosen against observed work and not guessed. Measured
per stage across every archived run, counting `tool_call` records between
the planner `user` records (stages 1-2 only, since a breakdown stage's tail
is contaminated by the subagent calls that share the debug log):

    5775ba1f9855   16, 17          e8aba9aac469    9
    2cde3406f7d6   22, 12          53c00fbdd0cd    9, 10
    d8f742805b9b   14, 20   <- the reported run

**Read that table before believing this bound fixed the reported run: it did
not.** A healthy stage runs to 9-22 calls and the runaway one reached 20, so
*the call counts do not separate them* -- 40 is a runaway ceiling and nothing
more, which is exactly what `MAX_TOTAL_CALLS` is and all the planner had none
of. At the moment the user pressed Ctrl-C that stage stood at 20 of 40 and
was still going; 20 is therefore a lower bound on what it would have spent,
not the length of the stage. What actually addresses this run's pathology is
`PlannerWriteMiddleware` (option C), which stops the generating rather than
the spending.

It is a runaway bound, not a budget -- if real planning work ever approaches
it, raise it rather than teaching people to expect halts.

**Every name counts, `write_file` included.** The line this replaces read
`if name in ("write_file",): planning_tool_calls.clear()`, so the one tool
name that can never be legitimate on a stack whose `PLANNER_FS_TOOLS`
excludes it was the one name that disarmed the guard.
"""


def _stage_time_limit() -> float:
    """Seconds one planner stage may spend, or 0.0 for no bound (OPEN-100).

    Reads `[agent] max_invocation_seconds` -- the SAME key
    `subagents/runner.py::_invocation_limit` reads, deliberately, so a user
    who lowers the bound lowers it everywhere rather than discovering that
    the agent which runs first is the one it never covered.

    A bound in seconds and not only in calls, for OPEN-91's measured reason:
    run `d8f742805b9b` averaged 28.7 s per planner call and spent 140.6 s,
    151.9 s and 138.4 s on three of them, at which rate a 40-call ceiling is
    nineteen minutes. Read as defensively as its sibling: an unreadable value
    falls back to the constant, because the degraded mode of a guard is the
    guard and not its absence.

    **The default is not calibrated to a planner stage and this is known.**
    Per-stage model seconds across the archive:

        healthy    67.2  78.8  82.9  92.7  96.8  132.6  138.7  151.4  249.7  313.8
        reported   476.0 (clarify)   556.0 (architect)

    So 1200 did not fire on the reported run either -- the user pressed
    Ctrl-C at 1092 s of a run whose architect stage stood at 556 s of a
    per-stage 1200 s allowance, three stages deep. **A bound the user beats
    is not yet a bound**, which is `CLAUDE.md` §5a's rule about numbers
    compared against a human's experience. Tightening it is deliberately NOT
    done here: the healthy maximum is 313.8 s on one provider, so any number
    that catches 476 s is within 1.5x of legitimate work, and picking it from
    a single run is what `TODO.md`'s lesson about tuning to one data point
    warns against. It needs healthy-run evidence on a second provider first,
    and is recorded as this item's follow-up.
    """
    from rudra.subagents.runner import MAX_INVOCATION_SECONDS

    try:
        agent_cfg = getattr(get_config(), "agent", None)
    except Exception:  # noqa: BLE001 - a guard must not need a readable config
        return MAX_INVOCATION_SECONDS
    raw = getattr(agent_cfg, "max_invocation_seconds", MAX_INVOCATION_SECONDS)
    try:
        limit = float(raw)
    except (TypeError, ValueError):
        return MAX_INVOCATION_SECONDS
    return limit if limit > 0 else 0.0


def _announce_halt(reason: str, *, console: Console, trace: Any, usage: Any) -> None:
    """Say, once, that Rudra stopped a planner stage (`TODO.md` lesson 5).

    THE one seam all three bounds are announced at, for the reason
    `subagents/runner.py` funnels its own three through one `announce`: a
    guard added later must not be able to arrive without its diagnostic, and
    three call sites is three chances to forget one.

    `_stream_planner_turn`'s return value is discarded by its only caller
    (`consult_planner`), so before this a halted stage and a completed stage
    were indistinguishable to everything downstream -- nothing in
    `usage.json`, nothing in the ledger, no NOTICE. That is `CLAUDE.md` §8a
    failure shape 1 exactly: the number was known at the moment it mattered
    and never reached disk.

    Both records swallow their own failure. A run that did its work must not
    be reported failed because a log line could not be written.
    """
    console.print(f"[bold yellow]!! {escape(reason)}[/bold yellow]")
    try:
        if usage is not None:
            usage.record_planner_halt("planner")
    except Exception:  # noqa: BLE001 - bookkeeping may never end a run
        logger.debug("planner halt not counted", exc_info=True)
    try:
        if trace is not None:
            trace.notice(reason, role="planner", name=PLANNER_HALT_NOTICE)
    except Exception:  # noqa: BLE001 - same rule
        logger.debug("planner halt not announced", exc_info=True)


def _history_baseline(msgs: list[Any]) -> int:
    """How many of `msgs` this turn inherited rather than produced (OPEN-121).

    A stage's consults share one thread on purpose (`consult_planner` below,
    OPEN-65 relies on it) and the planner streams `stream_mode="values"`, so a
    re-consult's FIRST chunk carries every earlier consult's messages followed
    by this turn's own user message -- and nothing else, since no model has
    answered yet. Counting from zero charges this turn for work earlier ones
    did: run `a04f89bd2ed6`'s fourth breakdown consult opened on 17 replayed
    tool calls, 4 of them `add_tasks`, and `MAX_PLANNING_CALLS` halted it
    before the model was asked anything. Its fifth did the same. History only
    grows, so from there that run could not answer a block at all.

    The anchor is the LAST `HumanMessage`, which is the message
    `consult_planner` just sent. Everything before it belongs to an earlier
    consult; the message itself is deliberately left to be walked, so the
    trace still records ONE `USER` event saying what this stage was asked --
    the record a reader of `debug-<id>.jsonl` finds each consult by, and which
    that run's log held five copies of.

    No `HumanMessage` means nothing here can be identified as history -- a
    subgraph namespace, or a synthetic chunk in a test -- and the answer is 0,
    which is exactly the behaviour every caller had before this existed.
    """
    for index in range(len(msgs) - 1, -1, -1):
        if type(msgs[index]).__name__ == "HumanMessage":
            return index
    return 0


def _time_halt_detail(
    usage: Any,
    model_before: tuple[int, float] | None,
    elapsed: float,
) -> str:
    """What a planner time halt adds to its own sentence (OPEN-113).

    Run `8f160d92c6da` printed `1888s in one planner stage, over the 1200s
    limit -- stopping after 3 tool calls.` and nothing more, for a stage
    that was 99.98% planner-model latency. Omitted when it cannot be stated
    truthfully, and it cannot raise into the guard.

    **It used to have a second half, and OPEN-114 deleted it rather than
    rewording it.** `_unrun_tool_calls` named the calls the halt was about to
    discard -- *"The answer that arrived past the limit asked for
    record_fact, which will not run."* -- which described the defect
    accurately while it existed. The bound now fires before the next model
    call rather than on the answer to the last one, so there is no answer in
    hand to describe, and the sentence would be false.
    """
    wait = model_wait_note(usage, "planner", model_before, elapsed)
    return f" {wait}" if wait else ""


async def _stream_planner_turn(
    agent: Any,
    message: str,
    *,
    thread_id: str,
    gate: Any,
    console: Console,
    trace: Any = None,
    usage: Any = None,
    telemetry: Any = None,
    stream_tokens: bool | None = None,
) -> bool:
    """Stream one planner turn. Returns False if a guard halted it.

    Four bounds, and OPEN-100 added the two that matter most: a ceiling on
    tool calls of ANY name, and one on seconds. The two that were already
    here -- one planning tool called `MAX_PLANNING_CALLS` times, and three
    consecutive tool failures -- are correct for the shapes they target and
    could see nothing of run `d8f742805b9b`, which spent 42% of its model
    time generating HTML documents for a `write_file` tool the planner does
    not have and was ended by a human pressing Ctrl-C. Every halt goes
    through `_announce_halt`, because the return value below is discarded by
    `consult_planner` and a silent guard is `CLAUDE.md` §8a failure shape 1.

    `usage` is optional and is not the same object as `trace`: bookkeeping
    may never end a run, so both are read defensively and neither is
    required for a bound to fire.

    Lifted from RudraAgent._stream_planner in Step 9c: the class's loop
    is deleted and this is its only remaining caller. The guard logic is
    unchanged.

    A1.20's remaining half -- one `processed` counter across namespaces --
    is closed here in Step 15a: positions are keyed by namespace, exactly
    as subagents/runner.py now does it. Printing moved to the shared
    renderer at the same time, so the planner and the subagents cannot
    drift apart again the way their error-marker lists had.

    `trace` is optional because consult_planner's callers built no sink
    before Step 15a and its tests still do not.
    """
    lg_config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    if telemetry is not None:
        # The callbacks langgraph propagates into every subgraph, plus the
        # metadata that puts this stage in the run's one Langfuse trace
        # (OPEN-110). Merged rather than assigned, so `configurable` above
        # keeps the thread id the checkpointer needs.
        lg_config.update(telemetry.config("planner"))
    # One counter per subgraph namespace, not one for the turn (A1.20).
    seen: dict[tuple[str, ...], int] = {}
    state = StreamState(role="planner")
    consecutive_failures = 0
    planning_tool_calls: dict[str, int] = {}
    total_calls = 0
    time_limit = _stage_time_limit()
    # What the planner model had cost before this stage began, so a time halt
    # can say how much of the stage was spent waiting on it (OPEN-113).
    model_before = model_time_of(usage, "planner")
    _halt = False

    def halt(reason: str) -> None:
        nonlocal _halt
        _announce_halt(reason, console=console, trace=trace, usage=usage)
        _halt = True

    # The seconds bound lives in SpanDeadlineMiddleware's `before_model` hook
    # now, and this is where the span it reads begins (OPEN-114). The clock
    # used to be read at the top of the loop below, on a chunk that carries a
    # finished answer and whose tools have not run yet -- so `break` closed
    # the generator langgraph's step loop lives inside and cancelled them.
    # Run `8f160d92c6da` lost a `record_fact project_type` it had waited
    # 733.7 s plus a 218.1 s retry for, and a second `record_fact` after
    # 549.4 s; `facts.json` holds neither, and its clarify stage ended with
    # zero facts having produced one.
    #
    # The context manager resets the variable however the turn ends, which
    # matters because this coroutine is awaited in `consult_planner`'s own
    # task: a leak would bound every later stage from this one's start.
    with span_deadline(time_limit) as deadline:
        # run_with_approvals yields exactly what astream yields, so the parse
        # loop below is unchanged. It reads interrupts from get_state after
        # the stream drains, because __interrupt__ never appears in "values"
        # chunks and changing stream_mode would change the chunk shape this
        # loop depends on.
        async for chunk in run_with_approvals(
            agent,
            {"messages": [{"role": "user", "content": message}]},
            lg_config,
            gate,
            console,
            trace=trace,
            # Resolved by the caller when it knows the endpoint's advert
            # (STREAM-ADVERT-T5); None means nobody resolved one, which must
            # stay today's read of the configured value rather than "off".
            stream_tokens=(
                stream_tokens if stream_tokens is not None else get_config().agent.stream_tokens
            ),
            role="planner",
        ):
            if _halt:
                break

            namespace, event = (
                chunk if isinstance(chunk, tuple) and len(chunk) == 2 else ((), chunk)
            )
            msgs = event.get("messages", [])
            where = tuple(namespace or ())

            if where not in seen:
                # This namespace's first chunk of this turn: everything the
                # thread already held is history, and belongs to no bound here
                # (OPEN-121). BOTH counters are seeded, because the trace has
                # the identical zero-start (`trace/stream.py`, and `state` is
                # rebuilt per turn above) -- run `a04f89bd2ed6`'s debug log
                # held eight planner records naming `edit_file`/`write_file`
                # for ONE refused write, replayed by the three consults after
                # it.
                #
                # Above `trace.feed`, which is what it has to be ahead of. It
                # was ahead of a clock check as well until OPEN-114, whose
                # halt text named the calls it was discarding; that check and
                # that sentence are both gone. Taken once per namespace, so an
                # approval resume -- which re-enters the stream inside this
                # same turn (`permissions/approval.py`) and repeats the state
                # it paused on -- cannot reset the position and re-walk what
                # was already counted.
                baseline = _history_baseline(msgs)
                seen[where] = baseline
                state.counters[where] = baseline

            if trace is not None:
                # Before the guards read it, and before any `break`: an event
                # the guard stops on is exactly the one worth seeing. The
                # namespace rides on every event now, so the old
                # "(planner subagent ...)" line is gone.
                trace.feed(chunk, state)

            processed = seen[where]
            while processed < len(msgs):
                msg = msgs[processed]
                msg_type = type(msg).__name__

                if msg_type == "AIMessage":
                    for tc in getattr(msg, "tool_calls", []):
                        name = tc.get("name", "")
                        # EVERY name, and `write_file` above all (OPEN-100).
                        # This branch used to read `if name in
                        # ("write_file",): planning_tool_calls.clear()`, so
                        # the one call the planner can never legitimately
                        # make was the one that disarmed the guard -- and the
                        # two names it did count were both absent from the
                        # stage that ran away.
                        total_calls += 1
                        if total_calls >= MAX_PLANNER_TOOL_CALLS:
                            halt(
                                f"{total_calls} tool calls in one planner stage, over "
                                f"the {MAX_PLANNER_TOOL_CALLS} limit -- stopping."
                            )
                            break
                        if name in ("add_tasks", "read_ledger"):
                            planning_tool_calls[name] = planning_tool_calls.get(name, 0) + 1
                            if planning_tool_calls[name] >= MAX_PLANNING_CALLS:
                                halt(
                                    f"planner loop guard: '{name}' called "
                                    f"{planning_tool_calls[name]}x -- stopping."
                                )
                                break
                    if _halt:
                        break

                elif msg_type == "ToolMessage":
                    # The shared predicate, not a fourth private copy. This
                    # guard's own four markers could not see "BLOCKED:", so
                    # three consecutive denials never tripped it. It reads the
                    # whole message rather than the content since OPEN-16:
                    # `status` says whether a tool failed without guessing
                    # from text that may simply quote a failure.
                    if is_rudra_refusal(msg):
                        # NO EVENT (OPEN-94), the same rule as
                        # subagents/runner.py. The repeat guard is live on
                        # this stack too -- run 2cde3406f7d6 recorded
                        # roles.planner.reads_deduped: 2 -- so the defect was
                        # here as well, and a refusal must neither count as a
                        # failure nor clear a real streak.
                        pass
                    elif message_is_error(msg):
                        consecutive_failures += 1
                        if consecutive_failures >= 3:
                            halt("3 consecutive planner failures -- stopping.")
                    else:
                        consecutive_failures = 0

                if _halt:
                    break
                processed += 1
            seen[where] = processed

    # Announced here rather than by the hook, because the sentence needs
    # `total_calls` and the model-latency share and only this function holds
    # them -- the same reason `subagents/runner.py` announces its own. The
    # three counting guards above have already spoken if they fired, and the
    # first to fire keeps the sentence.
    if not _halt and deadline.tripped_at is not None:
        halt(
            f"{deadline.tripped_at:.0f}s in one planner stage, over the "
            f"{time_limit:.0f}s limit -- stopping after {total_calls} tool calls."
            + _time_halt_detail(usage, model_before, deadline.tripped_at)
        )

    return not _halt


_STAGE_MESSAGES = {
    "clarify": (
        "Establish what this work depends on, and record each fact with "
        "why you believe it. The request is:\n\n{request}"
    ),
    "architect": (
        "Decide how this will be built — layout, boundaries, error "
        "handling, tests — and record each decision with its reason. The "
        "request is:\n\n{request}"
    ),
    "breakdown": "Break this request into tasks: {request}",
}


def _reconsult_message(
    reason: str,
    *,
    ledger: Any,
    task: Any = None,
    feedback: str = "",
) -> str:
    """The exact text a non-`initial` breakdown re-consult sends.

    Pure, so the words themselves can be asserted without a live agent --
    Review Focus item 5 requires the re-consult carry the blocker AND the
    MCP-ownership fact, which is a claim about the MESSAGE, not merely that
    a consult fired. `consult_planner` owns the stage/re-entry guard, the
    thread and dispatch; this owns what is said, including the ledger prefix
    every re-consult carries (OPEN-65).
    """
    if reason == "ledger_empty":
        message = (
            "Every task is finished. Is anything missing before we stop? "
            "Call add_tasks if so; otherwise reply DONE and stop."
        )
    elif reason == "never_planned":
        # OPEN-189. Unlike every other re-consult, an empty `feedback` is
        # ALLOWED: the measured case (ae00fb793f2d) emitted only `DONE` and
        # no prose, and that run still needs the retry. Whatever prose the
        # stage did emit goes back verbatim -- a retry against an unchanged
        # prompt dead-ends identically (Review Focus item 5), and in the
        # measured case the planner had already written the remedy itself.
        # No `DONE` offer: the sentinel is what killed the run.
        prose = feedback.strip()
        echoed = f"Your own last reply to this planning stage:\n\n{prose}\n\n" if prose else ""
        message = f"{echoed}{NEVER_PLANNED_RECOVERY}"
    elif reason == "blocked" and task is not None:
        # `{task.id} cannot be dropped` is load-bearing, not politeness
        # (OPEN-24). run_task has already set this task BLOCKED
        # (loop/engine.py:356,370) before work() consults here, and
        # drop_task refuses every _SETTLED status by construction
        # (loop/tools.py:24,92). This message used to end "or drop_task it",
        # so Rudra was ordering a call that can never succeed -- and a
        # planner issued it three times, correctly obeying its instructions.
        # drop_task stays named because the blocker can make a task that is
        # still PENDING pointless, and retracting those is a real move.
        message = (
            f"Task {task.id} ({task.description}) failed and was given up on:\n\n"
            f"{task.note}\n\n"
            f"{task.id} is already recorded as blocked; it cannot be dropped or "
            f"retried. {BLOCKED_RECOVERY} {BLOCKED_TASK_BAR.format(task_id=task.id)} "
            "If this blocker also makes other tasks "
            "pointless, drop_task those -- they must still be pending. If neither "
            "applies, reply DONE and stop."
        )
    elif reason == "stale_failures":
        # OPEN-23's second half. Every task is finished and the gate is still
        # red, so these failures were never any task's -- no coder was ever
        # handed them, and none ever will be. Deliberately NOT worded like
        # `blocked`: nothing here failed to be done, so asking for "a
        # DIFFERENT approach" would name a first approach that never existed.
        if not feedback.strip():
            msg = "a stale-failure consult needs the failure list; got an empty string"
            raise ValueError(msg)
        message = (
            "Every task is finished, but the test suite is still failing, and "
            "these failures were failing before any remaining task ran -- so no "
            "task owns them:\n\n"
            f"{feedback.strip()}\n\n"
            "Call add_tasks with a task that fixes them, naming the files above. "
            f"{STALE_TASK_BAR} "
            "If they are tests asserting behaviour nothing was ever asked to "
            "build, the task is to build it. If nothing should be done, reply "
            "DONE and stop."
        )
    elif reason == "revision":
        if not feedback.strip():
            msg = "a revision needs the user's feedback; got an empty string"
            raise ValueError(msg)
        message = (
            "The user reviewed your plan and asked for this change:\n\n"
            f"{feedback.strip()}\n\n"
            "Adjust the task list with add_tasks and drop_task to match. "
            "Change only what they asked about; leave the rest alone."
        )
    else:  # pragma: no cover - guarded by the caller
        raise ValueError(f"unknown consult reason {reason!r}")

    # OPEN-65. Every re-consult asks about a ledger the planner is not
    # otherwise shown -- and `ledger_empty` ASSERTS its state ("Every task is
    # finished") without carrying it. That is not merely terse, because a
    # stage's consults all run on one thread (`thread_id` in consult_planner):
    # the model reads the assertion against whatever `read_ledger` last
    # returned it, which in run11 was a snapshot taken one turn after t5 was
    # created and long before it was worked -- t5 [pending]. Contradicted and
    # given nothing to reconcile with, it re-declared t5, reworded, and the run
    # spent 133.1s writing nothing.
    #
    # Measured over run8-run13 by
    # docs/superpowers/plans/2026-08-31-open59-duplicate-rate.py: six
    # `ledger_empty` consults, `read_ledger` called on NONE of them, and the
    # one that added a task added that duplicate. The tool has always been
    # there; being shown is what the coder gets and this did not (OPEN-39 -- an
    # agent that writes into something is shown it, never offered a tool that
    # would fetch it).
    #
    # Before the ask, not after it: this is the state the instructions that
    # follow are about, and `blocked` already opens with the state of the one
    # task it names.
    return f"The task ledger as it stands:\n\n{render_ledger(ledger)}\n\n{message}"


async def consult_planner(
    agent: Any,
    ledger: Any,
    request: str,
    *,
    stage: str,
    reason: str = "initial",
    task: Any = None,
    feedback: str = "",
    gate: Any,
    console: Console,
    session_id: str,
    trace: Any = None,
    usage: Any = None,
    telemetry: Any = None,
    turn_blocks: str = "",
    stream_tokens: bool | None = None,
) -> None:
    """Ask one planning stage to do its job. It mutates state via tools.

    Three stages run once each, in order, before any coder runs. Only
    `breakdown` is ever re-entered -- on a blocked task, an empty ledger,
    or a user revising the plan (S10b.3, C6.9). Clarify and architect are
    not: re-opening the questions after code exists spends a model call
    churning decisions the coder has already built on, and after Step 10c
    it would re-litigate facts the user has already approved.

    A revision carries the user's words **verbatim**, for the reason the
    gate's blocker goes back unparaphrased: a summary of an instruction is
    a worse instruction. `feedback` carries whatever words the consult needs
    -- the user's for a revision, the gate's unowned failure list for
    `stale_failures` (OPEN-23) -- and both are interpolated unchanged.

    Each stage has its own thread, so the only thing that carries between
    them is what was recorded -- which is the point (S10b.1).
    """
    if stage not in STAGES:
        known = ", ".join(STAGES)
        msg = f"unknown planner stage {stage!r}; valid stages: {known}"
        raise ValueError(msg)
    if reason != "initial" and stage != "breakdown":
        msg = f"stage {stage!r} runs once and cannot be re-entered (reason {reason!r})"
        raise ValueError(msg)

    if reason == "initial":
        message = _STAGE_MESSAGES[stage].format(request=request)
    else:
        # Every non-initial reason is built by the pure helper above, so its
        # text -- the blocker, and OPEN-189's MCP-ownership fact -- can be
        # asserted without a live agent (Review Focus item 5). The ledger
        # prefix (OPEN-65) is part of what it returns.
        message = _reconsult_message(reason, ledger=ledger, task=task, feedback=feedback)

    # OPEN-194: with the switch on, the mutable blocks (structure, facts,
    # recall) left the static head and ride this turn message instead, ahead
    # of the stage message -- create_planner_agent rendered and billed them.
    # Empty ("") when the switch is off, so the message is unchanged there.
    if turn_blocks:
        message = f"{turn_blocks}\n\n{message}"

    # The return value is deliberately still discarded, and OPEN-100 is why
    # that is now acceptable: a halted stage announces itself through
    # `_announce_halt` -- console line, `planner-guard` NOTICE and
    # `roles.planner.planner_halts` -- so the caller no longer learns nothing.
    # Acting on it here would be a second decision about a stopped run, which
    # belongs to the loop and not to a consult.
    await _stream_planner_turn(
        agent,
        message,
        thread_id=stage_thread_id(session_id, stage),
        gate=gate,
        console=console,
        trace=trace,
        usage=usage,
        telemetry=telemetry,
        stream_tokens=stream_tokens,
    )
