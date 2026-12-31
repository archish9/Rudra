"""Run setup for Rudra. The loop itself lives in rudra.loop (Step 9c)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from rich.console import Console
from rich.markup import escape

from rudra.config import get_config
from rudra.context.budget import (
    effective_context_tokens,
    resolve_advertised,
    safe_window_for,
    window_source,
    window_warning,
)
from rudra.decide.engine import DecisionEngine
from rudra.decide.gate import LOAD_NOTICE_NAME, laya_load_notice, require_laya
from rudra.decide.gates import clarify_label_row
from rudra.decide.log import record_label
from rudra.facts import FactStore, facts_block
from rudra.filesystem import is_greenfield
from rudra.git.core import auto_branch
from rudra.llm.batching import (
    ceiling_silence_notices,
    meta_batching_block,
    resolve_endpoint_hints,
    resolve_stream_tokens,
    stream_advert,
)
from rudra.llm.concurrency import EndpointLimiter
from rudra.llm.factory import output_cap_for
from rudra.llm.providers import effective_base_url
from rudra.llm.retry import ProviderUnavailable
from rudra.loop import plan, work
from rudra.loop.plan_view import (
    PlanAnswer,
    PlanDecision,
    ask_approval,
    auto_approve,
    render_plan,
)
from rudra.state import ensure_layout
from rudra.state.archive import (
    archive_home,
    env_facts,
    model_facts,
    project_slug,
    write_run_meta,
)
from rudra.telemetry import build_telemetry
from rudra.ui.prompt import ask_off_loop

if TYPE_CHECKING:  # pragma: no cover - the import is lazy at runtime
    from rudra.permissions.grants import SessionGrants

# How many times a user may send the plan back before Rudra stops
# offering. Someone revising a fourth time wants to change the request,
# not the plan (S10c.4). Deliberately not configurable: an inert config
# key is worse than no key.
MAX_REVISIONS = 3

# The artifacts route is fixed; skill routes depend on which sources a run
# resolves (Step 11c), so the full set is computed by route_prefixes().
ARTIFACTS_PREFIX = "/artifacts/"


def route_prefixes(sources=()) -> tuple[str, ...]:
    """Every prefix the backend mounts, for the path normalizer.

    One function because two things need this and must not disagree:
    build_backend mounts these, and install_path_normalizer must be told to
    leave them alone. A route the normalizer does not know about used to get
    its path trimmed to the last two segments, so the model could list the
    files and never read one (A1.79). A test asserts the two agree.

    OPEN-12 narrowed that trimming to paths whose leading component is a
    container's own directory, which no route is, so this list is now belt
    and braces rather than the only thing standing between `/skills/` and a
    truncated path. It stays because it states the intent -- a route is a
    real mount point, not a hallucination -- and because the trimming rule
    is a heuristic that may be widened again.
    """
    from rudra.skills.sources import routes_for

    return (ARTIFACTS_PREFIX, *routes_for(sources))


@dataclass
class AgentContext:
    """Context passed to the agent during execution."""

    project_path: Path
    task: str
    console: Console

    verbose: bool = False
    stop_on_error: bool = True

    command: str = "auto"

    planner_model: str = ""
    coder_model: str = ""


@dataclass
class AgentResult:
    """Result of an agent execution."""

    success: bool
    message: str
    files_created: list[str] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    iterations: int = 0
    # The run's token tally (C7.5). None when nothing recorded one, which
    # is every programmatic caller that builds an AgentResult by hand.
    usage: Any = None


class ResumeRefused(Exception):
    """`--continue` cannot proceed, and the message says why.

    Refusing beats guessing here: every failure mode is one where doing
    the work anyway produces something the user did not ask for.
    """


def check_resumable(ledger_path: Path, prompt: str | None):
    """Load the ledger a resume would work, or refuse with a reason.

    Pure apart from the read, so the CLI can call it before building an
    agent and before any model is constructed.
    """
    from rudra.loop.ledger import Ledger

    if not ledger_path.exists():
        raise ResumeRefused("no previous run to continue — .rudra/run/ledger.json does not exist.")

    ledger = Ledger.load(ledger_path)

    if prompt and ledger.request and prompt.strip() != ledger.request.strip():
        raise ResumeRefused(
            "that is a different request from the one this plan was built for.\n"
            f"  planned for: {ledger.request}\n"
            f"  you asked:   {prompt}\n"
            "Run it without --continue to plan afresh, or drop the prompt to "
            "continue the original."
        )

    if not ledger.resumable():
        counts = ledger.counts()
        if counts["blocked"]:
            raise ResumeRefused(
                f"nothing pending — {counts['done']} done, {counts['blocked']} blocked. "
                "A blocked task failed the same way twice, so continuing would "
                "repeat it; change the request instead."
            )
        raise ResumeRefused(
            f"nothing pending — {counts['done']} of {counts['requested']} task(s) "
            "finished. There is nothing left to continue."
        )

    return ledger


class RudraAgent:
    """Owns one run's setup and hands the work to the loop (Step 9c).

    The file-by-file orchestration this class used to carry is gone: the
    ledger, the fix loop and the gate live in `rudra.loop`. What remains
    here is assembly -- the branch, the trace header, and the checkpointer
    to close.
    """

    def __init__(
        self,
        context: AgentContext,
        session_id: str,
        db_conn,
        loop_context,
        planner_callback,
        ledger,
        planner_agent=None,
        gate=None,
        facts=None,
        approve=None,
        resume: bool = False,
        mcp=None,
        transcript=None,
        archive_paths=None,
        archive_models=None,
        archive_env=None,
        archive_batching=None,
        archive_windows=None,
        debug_handler=None,
        telemetry=None,
    ):
        self.context = context
        # Kept for callers that pass one; a real run does not. Since
        # OPEN-32 every planning stage is built inside `planner_callback`
        # at the moment it is consulted, so there is no single planner
        # agent to hold -- holding one is what let a stage answer with a
        # prompt rendered before the facts existed.
        self.planner_agent = planner_agent
        self.session_id = session_id
        self.console = context.console
        self._db_conn = db_conn
        self._loop_context = loop_context
        self._planner_callback = planner_callback
        # The same Ledger object the planner's tools mutate. A copy would
        # leave the loop with no tasks.
        self._ledger = ledger
        # The permission gate. None streams ungated, which only a caller
        # constructing RudraAgent by hand can produce.
        self.gate = gate
        # The run's fact store, for presenting the plan. The same object
        # the stages recorded into.
        self._facts = facts
        # How approval is obtained. Injected and defaulting to
        # auto-approve, so every existing caller and every test runs
        # without a prompt (S10c.3).
        self._approve = approve or auto_approve
        # The run's MCP client, or None. Held so close() can release it and
        # so a caller can see what was configured without re-reading disk.
        self.mcp = mcp
        # The run's TranscriptWriter, or None. Held so close() can flush
        # and release it: an unflushed handle keeps the file locked on
        # Windows, and a record nobody closed is one somebody finds empty.
        self._transcript = transcript
        # This run's debug-log handler, or None. Held so close() can detach
        # it: the `rudra` logger tree is process-global, so a handler left
        # attached writes the NEXT run's records into this run's file
        # (OPEN-75).
        self._debug_handler = debug_handler
        # Where this run's evidence was written, so close() can copy it out
        # of the project (OPEN-68). None means do not archive, and that is
        # the default deliberately: a RudraAgent built by hand -- every test
        # that does not go through create_main_agent -- must not write into
        # the developer's home directory. A real run gets it from
        # `[agent] run_archive`.
        self._archive_paths = archive_paths
        # {role: {provider, model, base_url}} for that archive's meta.json,
        # built at construction because close() has no config. Never the
        # api_key -- see archive.model_facts.
        self._archive_models = archive_models or {}
        # What machine and what settings produced this run (OPEN-78).
        self._archive_env = archive_env or {}
        # The advertised context ceiling per endpoint for that archive's
        # meta.json (OPEN-198). Held at construction for the same reason as
        # models/env: close() has no config, and the archived copy is the
        # only one OPEN-193 can read once the project is deleted. The
        # start-time meta.json already carries it (write_run_meta); this
        # keeps the archive's copy from dropping it (OPEN-188's block).
        self._archive_batching = archive_batching or {}
        # The per-role declared/effective window and its source tag for that
        # archive's meta.json (item 2). Held at construction for the same reason
        # as batching: close() has no config, and the archived copy is the only
        # one a future window measurement can read once the project is deleted.
        self._archive_windows = archive_windows or {}
        # This run's Langfuse client, or None when it is not configured
        # (OPEN-110). Held so close() can post the verdict and flush --
        # the same moment the archive copies the local instruments out,
        # and for the same reason: it is the last point at which the
        # numbers still exist.
        self._telemetry = telemetry
        # A resume works the ledger already on disk and never plans (C7.2).
        self.resume = resume
        # What the run concluded, filled in by run(). close() reports it to
        # telemetry and runs after run() has returned or raised.
        self._last_message = ""
        self.iterations = 0
        # OPEN-176 label accrual. `_greenfield_at_start` is captured in run()
        # BEFORE any write (a greenfield project stops being one once the run
        # builds in it); `_run_succeeded` is the run's own verdict. close()
        # folds both into one needs_clarification training row.
        self._greenfield_at_start = False
        self._run_succeeded = False

    def _record_clarify_label(self) -> None:
        """Emit one needs_clarification training row at run end (OPEN-176).

        The label -- was clarification needed? -- is a run OUTCOME, so it is
        recorded here, not when the clarify gate fired. Only for a run that
        worked a task (a plan-only / no-work run has no outcome). Reads facts
        and the ledger defensively because a hand-built RudraAgent carries
        either as anything; never raises (CLAUDE.md 8a).
        """
        try:
            tasks = getattr(self._ledger, "tasks", []) or []
            attempted = any(getattr(t, "attempts", 0) for t in tasks)
            asked = any(f.source == "asked" for _, f in self._facts.items())
            row = clarify_label_row(
                greenfield=self._greenfield_at_start,
                asked=asked,
                questions_n=get_config().agent.max_questions,
                run_succeeded=self._run_succeeded,
                attempted=attempted,
            )
            if row is not None:
                record_label(**row)
        except Exception:  # noqa: BLE001 - instrumentation may never end a run
            pass

    async def _maybe_auto_fit(self) -> None:
        """Refresh laya calibration from the run archive at run end (OPEN-182).

        Automatic where the fit can run (the torch build has torch); a no-op
        where it cannot (the MLX build ships none -> Documentation/16-laya.md).
        Runs off-thread so the torch fit never blocks teardown, and never raises
        (CLAUDE.md 8a). The `decide_fit` diagnostic is logged by the fitter.
        """
        try:
            from rudra.decide.fit import maybe_auto_fit

            report = await asyncio.to_thread(maybe_auto_fit, get_config())
            if report is not None and getattr(report, "calibration_written", False):
                self._notice("laya calibration refreshed from the run archive", "decide-autofit")
        except Exception:  # noqa: BLE001 - auto-fit may never end a run
            pass

    def _write_usage_log(self) -> None:
        """This run's tally, whatever way the run ended (OPEN-79).

        Nothing here may raise -- `write_usage_log` follows that rule
        itself, and the paths are read defensively because a hand-built
        RudraAgent carries a `loop_context` that several tests set to
        `object()`.
        """
        context = self._loop_context
        usage = getattr(context, "usage", None)
        paths = getattr(context, "paths", None)
        if usage is None or paths is None:
            return
        from rudra.loop.engine import write_usage_log

        write_usage_log(Path(paths.logs) / "usage.json", usage)

    async def close(self) -> None:
        if self._transcript is not None:
            self._transcript.close()
        if self.mcp is not None:
            await self.mcp.aclose()
        if self._db_conn is not None:
            await self._db_conn.close()
            self._db_conn = None
        # Accrue the needs_clarification training row while the debug log is
        # still attached (close() detaches it below) and before the archive
        # copies it out (OPEN-176).
        self._record_clarify_label()

        # Before the archive, because the archive copies it (OPEN-79).
        # work() writes this as its last statement, so a run that declined
        # the plan, died in a planner stage or crashed wrote none at all --
        # and that is precisely the failure class with a bug report. Two
        # call sites, one function, deliberately: work()'s is the normal
        # end, where `summarise` reads the same object immediately after;
        # this is the backstop for every end it cannot reach.
        self._write_usage_log()

        # The run's verdict and cost to Langfuse, then flush (OPEN-110).
        # After `_write_usage_log` so the numbers it reports are the ones
        # on disk, and before the archive so the "archiving run ..." line
        # is not the last thing a remote reader sees.
        if self._telemetry is not None:
            self._telemetry.finish(
                usage=getattr(self._loop_context, "usage", None),
                ledger=self._ledger,
                message=self._last_message,
            )

        # LAST, and the order is OPEN-69. This used to run right after the
        # transcript closed, reasoning that "what is copied must be complete"
        # -- but every step above only ever APPENDS to the debug log, so
        # archiving first copied strictly less and the stated reason argued
        # for the wrong end. It cannot raise (archive_run follows
        # write_usage_log's rule), so it needs no guard of its own.
        if self._archive_paths is not None:
            from rudra.state.archive import archive_run

            archive_run(
                project_path=self.context.project_path,
                session_id=self.session_id,
                paths=self._archive_paths,
                models=self._archive_models,
                env=self._archive_env,
                batching=self._archive_batching,
                windows=self._archive_windows,
            )
        # Refresh laya calibration from the archive (incl. this run, just
        # archived) where the fit can run -- OPEN-182. After the archive so this
        # run's rows count; before the debug detach below so the decide_fit
        # event and the NOTICE land in this run's own log.
        await self._maybe_auto_fit()

        # After the archive, and that ordering is OPEN-69's: archive_run
        # logs the line naming where it copied this run to, and detaching
        # first would keep that line out of the file it describes.
        #
        # The console recorder comes off first of the two: it reports a
        # trailing line that never got its newline, and that report has to
        # reach a handler that is still attached (OPEN-76).
        from rudra.trace.console_log import remove_console_recorder
        from rudra.trace.debug import detach_debug_logging

        remove_console_recorder(self.console)
        detach_debug_logging(self._debug_handler)
        self._debug_handler = None

    def _log_always(self, message: str, style: str = "") -> None:
        if style:
            self.console.print(f"[{style}]{message}[/{style}]")
        else:
            self.console.print(message)

    def _status(self, message: str) -> None:
        self.console.print(f"[dim]→ {message}[/dim]")

    def _notice(self, payload: str, name: str) -> None:
        """One NOTICE, or nothing when this agent has no sink.

        Reached the way loop/engine.py reaches its sink, because a
        hand-built RudraAgent carries no subagent context at all -- and
        several tests build one. Emitted through `TraceSink.notice`, never
        by hand: it is the only path that redacts.
        """
        trace = getattr(getattr(self._loop_context, "subagents", None), "trace", None)
        if trace is None:
            return
        trace.notice(payload, role="rudra", name=name)

    async def run(self) -> AgentResult:
        """Plan, work, verify, fix, and report, and say so at both ends.

        The record of the two ends is OPEN-77. Nothing marked either
        before it, so a log that stops mid-stage was indistinguishable
        from a cancel, a crash, a declined plan and a completed run -- and
        the run this was filed on stopped for a reason no file recorded.

        The end record is emitted for EVERY exit, including the two that
        leave by raising: `RudraAgent.run` re-raises an unhandled
        exception and a cancelled turn leaves as `CancelledError`, which
        is a BaseException and so needs catching by name. Those are the
        two ends that most need a record and the two a plain `else` would
        miss.

        It also carries `result.message`, which is otherwise printed by
        cli.py in a panel AFTER `close()` has already detached the log --
        so the run's own verdict would be the one line the console
        recorder could not catch.
        """
        self._notice(f"run {self.session_id} started", "run")
        # Before planning or any write: a greenfield project stops being one as
        # soon as the run builds in it (OPEN-176 label feature).
        self._greenfield_at_start = is_greenfield(self.context.project_path)
        blocked = require_laya(get_config())
        if blocked is not None:
            # Before any planning or model call. A failed AgentResult is the
            # channel cli.py already turns into an error panel and exit 1.
            self._notice(f"laya required: {blocked}", "laya-gate")
            self._notice(f"run {self.session_id} ended: failed: {blocked}", "run")
            self._last_message = blocked
            return AgentResult(False, blocked)
        try:
            result = await self._run()
        except BaseException as exc:
            self._notice(f"run {self.session_id} ended: {type(exc).__name__}", "run")
            self._last_message = f"ended: {type(exc).__name__}"
            self._run_succeeded = False
            raise
        self._run_succeeded = result.success
        verdict = "ok" if result.success else "failed"
        self._notice(f"run {self.session_id} ended: {verdict}: {result.message}", "run")
        # Kept for close(), which runs after this and has no result to read:
        # the panel cli.py prints is drawn after close() has already gone
        # (the reason the end NOTICE carries the message at all, OPEN-77).
        self._last_message = result.message
        return result

    async def _run(self) -> AgentResult:
        """Plan, work, verify, fix, and report. The whole run (C6.1)."""
        try:
            # Before the planner, so every file the run produces lands on the
            # new branch rather than straddling two. (It used to be gated
            # behind an early --dry-run return as well; that flag previewed
            # nothing and was removed -- OPEN-71.)
            _maybe_auto_branch(
                self.context.project_path,
                self.context.task,
                cfg=get_config(),
                gate=self.gate,
                console=self.context.console,
            )

            self._log_always("\n[bold]Agent Live Trace[/bold]", "cyan")

            if self.resume:
                # plan() saves an empty ledger at engine.py:420, so resuming
                # must skip it entirely rather than filter afterwards.
                counts = self._ledger.counts()
                self._log_always(
                    f"[dim]Resuming: {counts['done']} done · "
                    f"{len(self._ledger.resumable())} pending · "
                    f"{counts['blocked']} blocked[/dim]"
                )
                decision = await self._settle_plan(self._ledger)
                if decision is not PlanDecision.APPROVE:
                    return self._plan_only_result(self._ledger, decision)
                self._record_plan_memory()
                return await work(
                    self.context.task,
                    context=self._loop_context,
                    planner=self._planner_callback,
                    ledger=self._ledger,
                )

            ledger = await plan(
                self.context.task,
                context=self._loop_context,
                planner=self._planner_callback,
                ledger=self._ledger,
            )

            decision = await self._settle_plan(ledger)
            if decision is not PlanDecision.APPROVE:
                return self._plan_only_result(ledger, decision)
            self._record_plan_memory()

            return await work(
                self.context.task,
                context=self._loop_context,
                planner=self._planner_callback,
                ledger=ledger,
            )

        except ProviderUnavailable as error:
            # A1.39: the provider failed, not Rudra. A stack dump through
            # the vendor's client internals tells the user nothing they can
            # act on, and this is the *expected* failure for anyone on a
            # free tier -- Documentation/08-project-status.md says so.
            #
            # Since OPEN-41 this also catches a failure that struck AFTER
            # the stream began, which is where all three of 2026-08-27's
            # dead runs died. `_provider_failure_message` adds the resume
            # line, and only when the ledger says it would do something.
            message = _provider_failure_message(error, self._ledger)
            self._log_always(f"[bold red]\n{escape(message)}[/bold red]")
            return AgentResult(
                success=False,
                message=message,
                files_created=[],
                files_modified=[],
            )

        except Exception:
            import traceback

            self._log_always("[bold red]\n!! Agent crashed — full traceback:[/bold red]")
            self._log_always(traceback.format_exc())
            raise

    def _record_plan_memory(self) -> None:
        """File the approved plan's facts in long-term memory (C8.3).

        After approval, never before: a plan the user cancelled is not a
        decision this project made. Called on the resume path too, where
        the facts are the ones a previous run established -- writing them
        again is free, because drawer ids are content-addressed and an
        identical fact is one drawer however often it is filed.
        """
        from rudra.loop.engine import record_plan_memory

        # getattr, not attribute access: a caller constructing RudraAgent by
        # hand can pass any object as loop_context, and several tests do.
        # The same reason record_task_memory reads its store this way.
        record_plan_memory(
            getattr(self._loop_context, "memory", None), self._facts, self._ledger.tasks
        )

    async def _approve_off_loop(self) -> PlanAnswer:
        """Run the (blocking, synchronous) approval prompt off the loop thread.

        `_approve` blocks on a terminal, and blocking the loop is what made
        Ctrl-C at the plan prompt print nothing until after the user
        answered (TODO.md OPEN-2). The daemon thread, and why it is not
        `asyncio.to_thread`, are `ui/prompt.py::ask_off_loop`'s -- ONE copy,
        shared with the REPL's replace question since OPEN-162.
        """
        return await ask_off_loop(lambda: self._approve(self.console), name="rudra-plan-approval")

    def _record_plan_decision(self, decision: PlanDecision, source: str) -> None:
        """Say, in the run's own record, what the gate decided (OPEN-73).

        Everything else `_settle_plan` emits is `console.print`, so the
        debug log -- "the COMPLETE record" (CLAUDE.md 3) -- the transcript
        and usage.json all held nothing about the one branch that decides
        whether a run does any work. Establishing that run 510dc12d4bec
        had not been approved took reading `select count(*) from
        embeddings` out of the memory palace, because `_record_plan_memory`
        runs only after APPROVE. That is a proxy, not an instrument.

        This is OPEN-44's rule one branch over: NOTICE is what Rudra says
        about ITSELF. `source` is carried because the decision alone
        cannot separate a user who cancelled from a pipe that closed from
        a revision budget that ran out, and those want different answers.

        Emitted through `TraceSink.notice`, never by hand -- it is the only
        path that redacts (trace/sink.py). Reached the way
        loop/engine.py:1155 reaches its sink, because a hand-built
        RudraAgent carries no subagent context at all.
        """
        trace = getattr(getattr(self._loop_context, "subagents", None), "trace", None)
        if trace is None:
            return
        trace.notice(f"plan {decision.value} ({source})", role="planner", name="plan")

    async def _settle_plan(self, ledger) -> PlanDecision:
        """Show the plan and find out whether to run it (C6.9).

        `plan` mode never approves: it presents and stops, which is what
        `--plan` has always claimed to do while denying everything and
        printing nothing. `--auto` and every programmatic caller get
        auto_approve, so they never pause.
        """
        self.console.print()
        self.console.print(render_plan(ledger, self._facts))

        if get_config().permissions.mode == "plan":
            self.console.print("\n[dim]Plan mode — nothing was executed.[/dim]")
            self._record_plan_decision(PlanDecision.CANCEL, "plan-mode")
            return PlanDecision.CANCEL

        # "prompt" or "auto" is a property of how this run was started, not
        # of the answer: _approve is ask_approval only when a human could
        # answer it (main_agent.py, `interactive`).
        source = "auto" if self._approve is auto_approve else "prompt"

        for attempt in range(MAX_REVISIONS + 1):
            answer = await self._approve_off_loop()
            if answer.decision is not PlanDecision.REVISE:
                self._record_plan_decision(answer.decision, source)
                return answer.decision
            if attempt == MAX_REVISIONS:
                break
            await self._planner_callback(
                ledger,
                self.context.task,
                stage="breakdown",
                reason="revision",
                feedback=answer.feedback,
            )
            self.console.print()
            self.console.print(render_plan(ledger, self._facts))

        self.console.print(
            f"\n[yellow]Revised {MAX_REVISIONS} times — change the request instead.[/yellow]"
        )
        self._record_plan_decision(PlanDecision.CANCEL, "revision-limit")
        return PlanDecision.CANCEL

    def _plan_only_result(self, ledger, decision: PlanDecision) -> AgentResult:
        """A run that planned and stopped. Not a failure -- the user chose."""
        counts = ledger.counts()
        return AgentResult(
            success=True,
            message=(
                f"Plan not executed ({decision.value}): {counts['requested']} task(s) declared"
            ),
            files_created=[],
            files_modified=[],
        )


def _provider_failure_message(error: Any, ledger: Any) -> str:
    """The provider's sentence, plus a resume line only when one is true.

    OPEN-41. `ProviderUnavailable` already says what failed and whether the
    run had started; what it cannot know is whether anything is left to
    pick up, because that is the ledger's question and this funnel serves
    the planner and every subagent alike.

    Gated on `Ledger.resumable()` rather than on "did the run get far", and
    the distinction is the whole point: `resumable()` is PENDING-only
    (loop/ledger.py:91-100), so a ledger of DONE and BLOCKED tasks resumes
    to nothing and a `--continue` suggestion would spend a run reaching the
    same place. All three of 2026-08-27's dead runs died in a planner stage
    before `breakdown` added a task -- `plan()` had already saved an empty
    ledger (loop/engine.py:873), so the file existed and held nothing.

    Promising `--continue` is safe here for a checked reason, not an
    assumed one. A task is only IN_PROGRESS inside `run_task`, and
    `run_subagent` catches every exception and reports it as a string
    rather than raising (subagents/runner.py:200,285) -- the loop turns
    that into `run_errors` and the OPEN-33 budget. So nothing that leaves a
    task IN_PROGRESS can reach this handler, and `resumable()`'s deliberate
    exclusion of that status (A1.93) cannot swallow the task the user lost.

    Both spellings, because this cannot tell where it is running and the
    REPL cannot run a shell command: run `4567ee4c5984` printed only
    `rudra --continue` inside the REPL, and its user typed `continue`
    there -- which, before OPEN-162, was planned as a request.
    """
    text = str(error)
    pending = len(ledger.resumable()) if ledger is not None else 0
    if not pending:
        return text
    plural = "" if pending == 1 else "s"
    return (
        f"{text} {pending} task{plural} still pending and the ledger is saved. "
        f"Resume with: rudra --continue (or `continue` in the REPL)"
    )


def _maybe_auto_branch(project_path: Path, task: str, *, cfg, gate, console: Console) -> None:
    """Branch before the run, when the user asked for it and it is safe.

    Off by default (Step 8 spec S8.3). Both outcomes are printed: silence
    would leave the user unable to tell whether it ran, which is the
    complaint A1.50 recorded against a setting that accepted a name and then
    quietly did nothing.

    Nothing here can end a run. A branch is a convenience, and a user who
    cannot get one still wants their task done on the branch they are on.
    """
    if not cfg.tools.auto_branch:
        return

    try:
        outcome = auto_branch(project_path, task, gate=gate, console=console, cfg=cfg)
    except Exception as exc:  # noqa: BLE001 - a convenience must not end a run
        console.print(f"[yellow]No branch created: {exc}.[/yellow]")
        return

    if outcome.branch is not None:
        console.print(f"[dim]Working on branch {outcome.branch}[/dim]")
    else:
        console.print(f"[yellow]No branch created: {outcome.skipped_reason}.[/yellow]")


def _ensure_agents_md(rudra_dir: Path, facts: Any = None) -> None:
    """Create a starter AGENTS.md if one does not already exist.

    Renders whatever facts exist rather than four fixed fields (C6.8a).
    Still create-once: A1.9 -- this file is never written again -- is real
    and belongs to C7.3, which makes it a living document.

    **The template must name no tool the planner does not have (OPEN-66).**
    This file goes into the PLANNER's system prompt and no other agent's
    (`planner_agent.py`, `memory=[".rudra/AGENTS.md"]`), and that agent's
    filesystem middleware is built read-only with `tools=PLANNER_FS_TOOLS`
    (CR-C2). It used to say "Update it using edit_file after completing any
    task": on run14 the planner obeyed, was told `edit_file is not a valid
    tool`, read the file, and was told the same thing again. That is
    OPEN-36's shape with Rudra's own prose in it -- a prompt cannot outrank
    a prompt, so the sentence goes rather than gets qualified.

    Naming `write_file` instead would recreate the defect with a second
    tool the planner also lacks. Nothing writes here but Python:
    `record_task_in_memory` and `summarise_architecture` in `loop/engine.py`
    (C7.3), which is what the replacement sentence says.

    `tests/test_main_agent_helpers.py` pins it in both directions off the
    annotation rather than a restated list, so a tool deepagents adds is
    covered without editing the test.
    """
    agents_md = rudra_dir / "AGENTS.md"
    if agents_md.exists():
        return

    block = facts_block(facts).strip()
    stack_section = (
        block if block else "## Project Facts\n(not yet determined — the agent will fill this in)"
    )

    agents_md.write_text(
        f"# Project Memory\n\n"
        f"This file is your persistent memory across sessions.\n"
        f"Rudra maintains it; you do not need to write to it.\n\n"
        f"{stack_section}\n\n"
        f"## Project Structure\n(not yet built)\n\n"
        f"## Architecture Notes\n(none yet)\n\n"
        f"## Session Log\n(no sessions yet)\n",
        encoding="utf-8",
    )


def build_backend(cfg, project_path: Path, sources=()):
    """The backend for one run: shell on the default, artifacts and skills on routes.

    A composite from the start per D13, and Step 11b proved that decision
    out: mounting the rendered skill corpus cost one entry in `routes` and
    changed nothing else. Retrofitting the composite later would have
    rewired every agent constructor.

    `skills_root` is None when skills are switched off (`[skills] enabled
    = []`), in which case no route is mounted at all rather than an empty
    one being served for nothing.

    `artifacts_root` matters more than it looks. It defaults to "/", i.e.
    the backend root, i.e. the user's project — so deepagents' oversized
    tool-result eviction and its summarization middleware would both write
    into the repo Rudra is working on (TODO.md A1.45). Routing it into
    .rudra/run/artifacts/ puts both in D15's volatile subtree.

    `execute` only works on a SandboxBackendProtocol. A plain
    FilesystemBackend registers the tool and errors when it is called, which
    U.17 measured — so `[tools] shell = false` genuinely removes the
    capability rather than merely discouraging it.
    """
    from deepagents.backends.composite import CompositeBackend
    from deepagents.backends.filesystem import FilesystemBackend

    from rudra.filesystem.rudra_state import (
        HiddenStateFilesystemBackend,
        HiddenStateLocalShellBackend,
    )
    from rudra.permissions.env import scrubbed_env
    from rudra.state.paths import rudra_paths

    paths = rudra_paths(project_path)

    # The project root's backend hides `.rudra/` from every file tool, for
    # every agent: `.rudra/config.toml` may hold an api_key (OPEN-117). The
    # default only -- the artifacts route lives under `.rudra/run/` on disk,
    # must stay readable, and is reached as `/artifacts/`, never as a state
    # path. Subclasses rather than a wrapper, because deepagents reads
    # `isinstance(backend.default, LocalShellBackend)` into a prompt.
    if cfg.tools.shell:
        # env= rather than inherit_env=True: the latter hands the model's
        # shell every API key the user exported, and anything the agent
        # prints goes to the provider. See TODO.md A1.44 and C1.5.
        default = HiddenStateLocalShellBackend(
            root_dir=str(project_path),
            virtual_mode=True,
            env=scrubbed_env(cfg),
        )
    else:
        default = HiddenStateFilesystemBackend(root_dir=str(project_path), virtual_mode=True)

    routes = {
        ARTIFACTS_PREFIX: FilesystemBackend(root_dir=str(paths.artifacts), virtual_mode=True),
    }
    # Read-only in practice: nothing writes to a skill route, and the agents
    # given skills have no reason to. virtual_mode is what lets the composite
    # strip the prefix (filesystem.py:132), and execute still delegates to
    # `default` (composite.py:774), so shell stays rooted at the project.
    for source in sources:
        routes[source.route] = FilesystemBackend(root_dir=str(source.local_path), virtual_mode=True)

    return CompositeBackend(
        default=default,
        routes=routes,
        artifacts_root="/artifacts",
    )


def build_memory_store(project_path: Path, cfg: Any, console: Console) -> Any:
    """One MemoryStore for the run, or None if it cannot be built.

    TaxonomyError is caught here rather than by `degrades`, because it is
    raised by the *constructor* -- there is no store yet to degrade. A
    project directory whose name yields no usable wing costs the run its
    memory, never the run itself (C8.6), and says so rather than going
    quiet (S14.2).

    The recorded failure is reset here, not in `summarise`: it is
    process-global, and the REPL builds a fresh agent per input (A1.89).
    Without this, one broken turn would have every later turn report a
    failure over a palace that is fine.
    """
    from rudra.memory.degrade import reset_failures
    from rudra.memory.store import MemoryStore
    from rudra.memory.taxonomy import TaxonomyError

    reset_failures()
    try:
        return MemoryStore(project_path, backend=cfg.memory.backend)
    except TaxonomyError as exc:
        console.print(f"[yellow]Long-term memory is off for this run: {exc}[/yellow]")
        return None


def build_project_kg(memory_store: Any) -> Any:
    """The project's knowledge graph, beside the palace the store opened.

    None exactly when there is no store, so the upgrade guard is off where
    memory is off and on wherever it is on -- never off by omission.
    """
    if memory_store is None:
        return None
    from rudra.memory.kg import ProjectKG

    return ProjectKG(memory_store.palace_path)


def _open_run_log(
    paths: Any,
    session_id: str,
    *,
    cfg: Any,
    debug: bool | None,
    console: Console,
) -> Any:
    """Open this run's complete record, and tee the console into it.

    Called before the run's setup rather than after it (OPEN-108). What
    this opens is a `logging` handler on the `rudra` tree plus the console
    tee, both of which stand on their own: the TraceSink is pointed at the
    same handler later, when there is a sink to point.

    Not behind a flag since OPEN-7 -- `--debug`/`--no-debug` override
    `[agent] debug_log` for one run, three-state like `--verbose`.

    A log that cannot be opened is reported as `None` and skipped, never
    raised: bookkeeping must not end a run (loop/engine.py:501-515).
    """
    want_log = cfg.agent.debug_log if debug is None else debug
    if not want_log:
        return None

    from rudra.trace.console_log import install_console_recorder
    from rudra.trace.debug import configure_debug_logging, debug_log_path, prune_debug_logs

    prune_debug_logs(paths.logs)
    log_path = debug_log_path(paths, session_id)
    handler = configure_debug_logging(log_path, enabled=True)
    if handler is None:
        console.print(f"[yellow]Could not open the run log at {log_path}[/yellow]")
        return None
    # OPEN-76: and everything Rudra PRINTS, which no sink event covers --
    # including `RudraAgent.run()`'s own crash traceback. Installed only
    # when there is a file to write to, so `--no-debug` costs nothing.
    install_console_recorder(console)
    return handler


def _windows_block(
    cfg: Any, endpoint_hints: dict[str, Any], advertised_windows: dict[str, int | None]
) -> dict[str, dict[str, Any]]:
    """The per-role window record for meta.json (item 2).

    One row per configured role: its declared `context_tokens`, the effective
    window it ran with (`effective_context_tokens` over the switch-gated
    advertised safe window), and a `window_source` tag saying which input
    decided it. Built from the SAME `advertised_windows` the clamp and the
    warning read, so what meta.json records and what a role ran with agree.
    Numbers and a closed-set tag only -- never an `api_key` (CLAUDE.md §8a).
    """
    block: dict[str, dict[str, Any]] = {}
    for role in getattr(cfg, "models", {}):
        settings = cfg.model_for(role)
        base = effective_base_url(settings)
        advertised = resolve_advertised(cfg, role, advertised_windows, base_for=effective_base_url)
        hint = endpoint_hints.get(base) if base is not None else None
        # The advert used the fraction fallback iff the server advertised no safe
        # window of its own (safe_window_for's own branch), so the clamp target
        # came from `SAFE_WINDOW_FRACTION x max_seq_len`, not the server.
        is_fallback = hint is not None and hint.safe_window is None and hint.max_seq_len is not None
        block[role] = {
            "declared_context_tokens": settings.context_tokens,
            "effective_context_tokens": effective_context_tokens(cfg, role, advertised=advertised),
            "window_source": window_source(
                settings.context_tokens, advertised, fallback=is_fallback
            ),
        }
    return block


async def create_main_agent(
    project_path: Path,
    task: str,
    command: str = "build",
    console: Optional[Console] = None,
    verbose: Optional[bool] = None,
    # Three-state, like `verbose` and for the same reason (A1.15): None
    # means "consult [agent] debug_log", which defaults to writing the log.
    # It was a plain bool while `--debug` was the only way to get one.
    debug: Optional[bool] = None,
    resume: bool = False,
    # An explicit parameter, never through **kwargs: those are forwarded
    # into AgentContext below, which would raise on this name. The REPL owns
    # one SessionGrants for its whole lifetime and passes it to every turn,
    # which is what makes `always` and `auto-accept` outlive one run
    # (OPEN-30). Single-shot passes nothing and build_gate makes its own.
    grants: Optional["SessionGrants"] = None,
    **kwargs,
) -> RudraAgent:
    """Factory function — creates the planner + stores coder config for orchestration."""
    console = console or Console()
    project_path = project_path.resolve()
    cfg = get_config()

    context = AgentContext(
        project_path=project_path,
        task=task,
        console=console,
        verbose=bool(verbose),
        command=command,
        planner_model=cfg.model_for("planner").model,
        coder_model=cfg.model_for("coder").model,
        **kwargs,
    )

    import uuid

    import aiosqlite
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from rudra.compat.deepagents_path import install_path_normalizer
    from rudra.permissions import build_gate, stdin_is_interactive
    from rudra.skills.sources import resolve_sources

    paths = ensure_layout(project_path)

    # The run's id and its log, BEFORE anything that can fail (OPEN-108).
    # Everything between here and the old position -- the skills cache
    # render, the backend, the gate, `.mcp.json` and the MCP subprocess,
    # aiosqlite's connect and the checkpointer's setup -- can raise on a
    # machine that is not the maintainer's, and every one of those
    # failures used to reach a terminal and no file: `debug-<id>.jsonl`
    # did not exist yet, and neither did the console tee that would have
    # caught the traceback (OPEN-76). The complete record was absent
    # exactly in the class of failure it exists for.
    session_id = uuid.uuid4().hex[:12]
    debug_handler = _open_run_log(paths, session_id, cfg=cfg, debug=debug, console=console)

    # What ran, on what, in which mode (OPEN-106). Built once here and
    # handed to the archive below, so the copy inside the project and the
    # copy that outlives it cannot disagree -- and written at the START,
    # because the run that needs explaining is the one still going.
    # OPEN-258: each role's output cap too, resolved the way build_model sends it.
    archive_models = model_facts(
        cfg, output_caps={role: output_cap_for(role, cfg) for role in cfg.models}
    )
    archive_env = env_facts(cfg)
    # The ONE startup read of the per-endpoint hints -- concurrency AND the
    # advertised context ceiling, off a single GET /v1/models (OPEN-188).
    # Never raises (an unreachable endpoint reads as serial, no ceiling). The
    # limiter is built per run, never a module global: a semaphore is bound to
    # one event loop.
    endpoint_hints = resolve_endpoint_hints(cfg)
    limiter = EndpointLimiter({base: h.concurrency for base, h in endpoint_hints.items()})
    # {base_url: safe window | None}, resolved from the SAME single OPEN-188 hints
    # as the limiter and threaded like it (OPEN-193). safe_window_for prefers the
    # server's OWN advertised safe window (safe_prefix_chain) over a fraction of
    # max_seq_len, so the number threaded down IS the clamp target. build.py and
    # the planner clamp each role's window to its own endpoint's value, gated by
    # [agent] window_from_server -- build_model must not probe, so the number is
    # passed down, never fetched there. The window warning reads the SAME dict, so
    # what Rudra warns about and what it clamps to cannot disagree.
    advertised_windows = {
        base: safe_window_for(h.max_seq_len, h.safe_window) for base, h in endpoint_hints.items()
    }
    # The RAW ceiling per endpoint -- the server wall, not the 0.85-derived
    # window -- threaded to every summarizer so its hard pre-send ceiling
    # (max_seq_len - output_reserve) stops an assembled prompt overshooting the
    # window (item 1a). UNGATED by window_from_server: the wall is the wall. None
    # for an endpoint that advertised no ceiling -> that role's guard is inert.
    max_seq_lens = {base: h.max_seq_len for base, h in endpoint_hints.items()}
    # {base_url: True | False | None} -- what each endpoint RECOMMENDS about
    # streaming, reduced from the SAME hints (STREAM-ADVERT-T5). None is an
    # endpoint that advertised nothing, which must read as today's behaviour.
    # Resolved against the configured value per role by
    # `resolve_stream_tokens`, here and in subagents/runner.py, so the planner
    # and the subagents cannot disagree about one endpoint's advert.
    stream_adverts = {base: stream_advert(h) for base, h in endpoint_hints.items()}
    # Built once and held, so the archive's copy (OPEN-198) cannot disagree
    # with the start-time one, the same invariant models/env keep.
    archive_batching = meta_batching_block(endpoint_hints)
    # The per-role window record for meta.json (item 2): the declared and
    # effective windows and WHICH input decided them, so a baseline run is
    # self-describing rather than resting on the dispatch that produced it
    # (handoff §6). Built from the SAME advertised_windows the clamp uses, so the
    # recorded source and the number a role actually ran with cannot disagree.
    archive_windows = _windows_block(cfg, endpoint_hints, advertised_windows)
    write_run_meta(
        paths,
        project_path=project_path,
        session_id=session_id,
        models=archive_models,
        env=archive_env,
        batching=archive_batching,
        windows=archive_windows,
    )

    # Where this run reports itself, besides the folder it writes
    # (OPEN-110). None whenever no Langfuse keys are configured, which is
    # every install that did not ask for this -- so there is no client, no
    # handler and no network call, and `CLAUDE.md` §1 goal 7 holds.
    #
    # Built here, beside the run log it complements, and before anything
    # that can fail: a setup crash is a thing worth having a trace of.
    telemetry = build_telemetry(
        cfg,
        session_id=session_id,
        project_slug=project_slug(project_path),
        console=console,
    )

    # Durable: what previous runs established about this project is still
    # true (D15). An absent or corrupt file loads empty rather than raising.
    facts = FactStore.load(paths.facts_json)

    # A user exists only when a terminal does and the run is not
    # unattended. `plan` mode keeps asking -- that is the one mode where
    # clarification is the entire point.
    interactive = cfg.permissions.mode != "auto" and stdin_is_interactive()

    # Skills are optional by configuration: `enabled = []` means no cache is
    # built at all, rather than an empty one rendered and mounted for
    # nothing. An unwritable cache root falls back to a per-run temp copy
    # (S11b.2) so the agent reasons the same way on a locked-down box as on
    # a laptop -- the run is told, and nothing else changes.
    skill_cache = None
    if cfg.skills.enabled:
        from rudra.skills.cache import ensure_cache
        from rudra.skills.registry import BUNDLES

        skill_cache = ensure_cache(BUNDLES, frozenset(cfg.skills.enabled))
        if skill_cache.fell_back:
            console.print(
                "[dim]Skills cache is not writable; using a temporary copy for this run.[/dim]"
            )

    # Resolved once per run and used three times: to mount the routes, to
    # tell the normalizer which prefixes are real, and to order the skill
    # index. One source of truth means they cannot disagree (A1.79).
    sources = resolve_sources(project_path, skill_cache)
    skills_sources = tuple(source.index_path for source in sources) or None

    # After the sources are known, because the prefixes it must leave alone
    # depend on them. No plan path: PLAN.md went with the checklist in Step
    # 9c, so the normalizer's planned-filename hint has nothing to read
    # (A1.65). Route prefixes are real mount points, not hallucinated
    # absolute paths (A1.79).
    routes = route_prefixes(sources)
    # Sandbox-prefix stripping is opt-in, the same flag and the same reason
    # as FixWriteParamsMiddleware (OPEN-31): `/src/`, `/app/`, `/code/` and
    # `/tmp/` are real project directories, and under `virtual_mode=True` a
    # leading `/` already means this project's root.
    install_path_normalizer(
        project_path,
        route_prefixes=routes,
        strip_sandbox_prefixes=cfg.compat.sandbox_paths,
    )
    filesystem_backend = build_backend(cfg, project_path, sources)

    # Shell and the permission layer are constructed together, and neither
    # is optional. Section E hard gate 2: LocalShellBackend must never ship
    # without the gate in the same step.
    # Same `routes` the backend mounts and the normalizer is told to leave
    # alone, so all three resolve a path identically (CR-B4).
    gate = build_gate(cfg, project_path, routes, grants=grants, run_id=session_id)

    # MCP is opt-in and no server ships enabled (S13.4). A malformed
    # .mcp.json warns and disables MCP rather than failing the run: D19
    # requires Rudra to work identically with no server present, and an
    # unreadable server file is a special case of absent.
    mcp_client = None
    if cfg.mcp.enabled:
        from rudra.mcp import McpClient, McpConfigError, mcp_json_path, read_mcp_json

        try:
            entries = read_mcp_json(mcp_json_path(project_path))
        except McpConfigError as exc:
            console.print(f"[yellow]Warning:[/yellow] MCP disabled — {exc}")
            entries = ()
        entries = tuple(entry for entry in entries if entry.name not in cfg.mcp.disabled_servers)
        if entries:
            # Constructing starts no process; the first call does (C4.4).
            mcp_client = McpClient(entries, timeout=cfg.mcp.timeout, console=console)

    # AGENTS.md is durable and stays at the .rudra/ root (D15 / §0.7). Its
    # tech-stack section is rendered from the facts, and tech_stack.md is
    # gone: facts reach every agent through their prompts now (S10a.7).
    _ensure_agents_md(paths.root, facts)

    checkpoints_db = str(paths.checkpoints_db)
    db_conn = await aiosqlite.connect(checkpoints_db)
    # Everything after this connect can raise -- checkpointer.setup(),
    # TranscriptWriter, or create_planner_agent via build_model, which raises
    # on any configuration error. RudraAgent.close() is the only thing that
    # closes db_conn, the MCP client and the transcript, and it is unreachable
    # if this factory never returns. The REPL builds a fresh agent per input
    # and its except clauses catch only CancelledError/KeyboardInterrupt/
    # EOFError, so a misconfigured run leaked a connection, its aiosqlite
    # thread and an open transcript handle PER ATTEMPT (CR-C9).
    try:
        checkpointer = AsyncSqliteSaver(conn=db_conn)
        await checkpointer.setup()

        from rudra.agent.planner_agent import (
            STAGES,
            consult_planner,
            create_planner_agent,
            stage_thread_id,
        )
        from rudra.context.usage import RunUsage
        from rudra.loop import Ledger, LoopContext
        from rudra.subagents import SubagentContext
        from rudra.trace.sink import TraceSink, console_consumer, resolve_level
        from rudra.trace.transcript import TranscriptWriter, prune_transcripts, transcript_path

        # One per run, shared by reference: the planner stages and every
        # subagent record into the same object, and the panel reads it once.
        usage = RunUsage()

        # One sink per run, shared by reference for the reason the gate, the
        # FactStore and RunUsage are. The level is three-state because the CLI
        # flag is (A1.15): --verbose wins, --no-verbose means errors only, and
        # an absent flag consults [agent] verbose.
        #
        # Until Step 15a nothing consumed that flag at all (A1.90) and the
        # subagents printed nothing, so a run was silent exactly while the
        # coder was working.
        trace_level = resolve_level(verbose, cfg.agent.verbose)
        trace = TraceSink(level=trace_level)
        trace.add(console_consumer(console, trace_level))

        # The run's record (C9.5). NOT behind a flag: the point of a record is
        # that it exists when somebody wants it, which is always after the
        # fact. Safe to write by default only because A1.95's redaction
        # happens where the event is built, so what reaches this writer is
        # already clean.
        #
        # Pruned once here rather than per event: retention is a per-run
        # decision, and doing it per event would stat the directory thousands
        # of times to reach the same answer.
        prune_transcripts(paths.transcripts)
        transcript = TranscriptWriter(transcript_path(paths, session_id))
        trace.add(transcript)

        # The complete record, beside the readable one (OPEN-7). The file
        # itself was opened before any of this run's setup could fail
        # (`_open_run_log`, OPEN-108); what is left here is pointing the
        # sink at it, which cannot happen until the sink exists.
        #
        # add_recorder, NOT add: as an ordinary consumer this sat behind the
        # sink's level filter and could not hold more than the console
        # printed, so `--no-verbose` quietly cut the bug-report log down to
        # errors. A recorder takes every event, which is what makes the file
        # complete and leaves the transcript the readable one.
        if debug_handler is not None:
            from rudra.trace.debug import debug_consumer

            trace.add_recorder(debug_consumer())

        # And the same events to Langfuse, when it is configured (OPEN-110).
        # A recorder rather than a consumer for `debug_consumer`'s reason:
        # a NOTICE is what Rudra did on its own account -- a guard halt, a
        # refused plan -- and no LangChain callback fires for any of them,
        # so behind the level filter `--no-verbose` would cut the remote
        # record down to errors.
        if telemetry is not None:
            trace.add_recorder(telemetry.consumer())

        # The startup-hint notices, emitted only now -- AFTER the debug and
        # telemetry recorders are attached (above) -- so they reach the bug-report
        # log and not just the console. Emitting them right after the sink was
        # built left them console-only, which is §8a failure shape 1: a number
        # known at the moment it mattered that never reaches the folder a user
        # sends (OPEN-188). Bookkeeping never ends a run, so the block is guarded.
        try:
            for base, hint in endpoint_hints.items():
                trace.notice(
                    f"{base} -> client concurrency {hint.concurrency}",
                    role="rudra",
                    name="batching",
                )
                if hint.concurrency > 1:
                    console.print(
                        f"[dim]Vaayu batching -> {escape(str(base))}: "
                        f"{hint.concurrency} concurrent[/dim]"
                    )
            # A reader that always finds nothing must not be silent: an endpoint
            # that answered but advertised no ceiling is a key-path suspect
            # (OPEN-188, Review Focus item 3). Never fired for an unreachable one.
            for message in ceiling_silence_notices(endpoint_hints):
                trace.notice(message, role="rudra", name="ceiling")
            # The window warning: a role whose context_tokens exceeds its server's
            # SAFE window will sail past the real limit (OPEN-188/193). It reads the
            # SAME advertised_windows the clamp uses, so warn and clamp agree.
            # Printed AND recorded -- a console line alone is §8a failure shape 1.
            window_note = window_warning(
                cfg,
                advertised=advertised_windows,
                base_for=effective_base_url,
            )
            if window_note:
                console.print(f"[yellow]Warning:[/yellow] {escape(window_note)}")
                trace.notice(window_note, role="rudra", name="window")
        except Exception:  # noqa: BLE001 -- bookkeeping never ends a run
            pass

        # One store, shared by reference between the subagents and the loop --
        # the rule the gate, the FactStore and the Ledger all follow. Two
        # MemoryStores would hold two ChromaDB handles on one palace.
        memory_store = build_memory_store(project_path, cfg, console)
        project_kg = build_project_kg(memory_store)

        subagent_context = SubagentContext(
            project_path=project_path,
            backend=filesystem_backend,
            gate=gate,
            console=console,
            cfg=cfg,
            checkpointer=checkpointer,
            session_id=session_id,
            facts=facts,
            skills_sources=skills_sources,
            usage=usage,
            mcp=mcp_client,
            memory=memory_store,
            trace=trace,
            telemetry=telemetry,
            limiter=limiter,
            advertised_windows=advertised_windows,
            max_seq_lens=max_seq_lens,
            stream_adverts=stream_adverts,
        )

        # The three factories the optimistic parallel driver needs (Task 9b).
        # ALWAYS set; `_should_parallelize` keeps the path dormant unless the
        # endpoint's fan-out hint is > 1 AND the project is a clean repo, so
        # wiring them changes nothing for a cap-1 endpoint (today's default).
        # Closures so they capture this run's cfg, sources, routes, the main
        # gate and the shared grants -- they do no I/O at build time, so the
        # existing startup tests neither slow nor break.
        def make_worktree(task: Any) -> Path:
            # A leaf dir for THIS task, OUTSIDE the project tree, under the same
            # XDG state base state/archive.py uses for run data -- never inside
            # the user's repo (design §10 risk 2). `archive_home()` is that one
            # definition of the base ($XDG_STATE_HOME/rudra/runs); its parent is
            # $XDG_STATE_HOME/rudra, where the worktrees sit beside the runs.
            # The parent (<project-slug>/<session>) is created; the leaf is NOT
            # -- `git worktree add` creates it. The uuid stops a REDO of the
            # same id in a later batch colliding with the earlier attempt's dir.
            parent = archive_home().parent / "worktrees" / project_slug(project_path) / session_id
            parent.mkdir(parents=True, exist_ok=True)
            return parent / f"{task.id}-{uuid.uuid4().hex[:8]}"

        def reroot(worktree_path: Path):
            # A backend + gate rooted at one worktree, reusing this run's
            # sources/routes (`routes` == route_prefixes(sources)) and SHARING
            # the resolved grants object -- session grants, auto-accept and the
            # rules are one policy across worktrees; only the root differs
            # (design §10.1). `gate.grants` rather than the `grants` parameter:
            # a single-shot run passes `grants=None` and the main gate made its
            # own, so reading it back off the gate is what keeps every worktree
            # sharing ONE grants object. The single global path normalizer is
            # left as-is: strip_project_root yields a relative path each
            # per-worktree backend resolves against its own root.
            #
            # The audit log is shared the same way. A log of the worktree's own
            # would sit inside a directory `git worktree remove --force` deletes
            # after the batch, taking every decision the task made with it
            # (OPEN-232). Concurrent tasks then append to one file, which
            # AuditLog.record does by opening it in append mode and writing each
            # line in one call (permissions/audit.py).
            wt_backend = build_backend(cfg, worktree_path, sources)
            wt_gate = build_gate(cfg, worktree_path, routes, grants=gate.grants, audit=gate.audit)
            return wt_backend, wt_gate

        def run_main_gate() -> frozenset[str]:
            # The MAIN tree's current failure keys -- read before and after each
            # merge-back to catch an integration regression. changed_files=() is
            # correct: the blocking stages (typecheck/test) are whole-project. A
            # failed gate is treated as green (empty keys) so a flaky gate never
            # forces a revert of good work, and this never raises (§10.1).
            from rudra.loop.regressions import failure_keys
            from rudra.verify import verify_project

            try:
                report = verify_project(
                    project_path, changed_files=(), gate=gate, console=console, cfg=cfg
                )
                return failure_keys(report)
            except Exception:  # noqa: BLE001 -- a flaky gate must not revert good work
                return frozenset()

        # The run's one DecisionEngine (laya), built once here and shared by
        # reference through LoopContext (OPEN-176; S5-S7 reuse it). `build`
        # never raises and returns an unavailable engine when laya is absent
        # or [decide] is off, so every gate then falls back to Vaayu. Built off
        # the loop thread: an MLX cold load reads a checkpoint off disk and
        # would otherwise block setup (and Ctrl-C) for a minute.
        decide_engine = await asyncio.to_thread(DecisionEngine.build, cfg)
        # An installed laya that did not load says so, on the console AND in the
        # run's record (OPEN-281: on Linux it failed on every run, into a DEBUG
        # line nobody read, and the run went on without a single laya decision).
        # Printed and recorded, like the window warning above.
        try:
            if decide_engine.load_error:
                load_note = laya_load_notice(decide_engine.load_error)
                console.print(f"[yellow]Warning:[/yellow] {escape(load_note)}")
                trace.notice(load_note, role="rudra", name=LOAD_NOTICE_NAME)
        except Exception:  # noqa: BLE001 -- bookkeeping never ends a run
            pass

        # Share the one engine with the subagent dispatch too (OPEN-179): the
        # writing subagents pre-select an MCP tool + skill hint off it. Built
        # here because `subagent_context` was constructed before the engine.
        subagent_context = replace(subagent_context, decide=decide_engine)

        loop_context = LoopContext(
            subagents=subagent_context,
            project_path=project_path,
            console=console,
            cfg=cfg,
            paths=paths,
            usage=usage,
            memory=memory_store,
            kg=project_kg,
            limiter=limiter,
            reroot=reroot,
            make_worktree=make_worktree,
            run_main_gate=run_main_gate,
            decide=decide_engine,
            interactive=interactive,
        )

        # One Ledger, shared by reference: the planner's tools mutate it and the
        # loop reads it back. Two objects would leave the loop with no tasks.
        #
        # A resume loads what the last run left (C7.2). The CLI has already
        # called check_resumable, so this file exists and has pending work --
        # loading again here rather than passing the object in keeps
        # create_main_agent constructible without one.
        ledger = Ledger.load(paths.ledger_json) if resume else Ledger()

        # One agent per stage (S10b.1), built WHEN THE STAGE IS CONSULTED
        # and not before (OPEN-32).
        #
        # Every stage shares the SAME ledger and fact store: those are the
        # only channel between stages, and a copy would leave the coder with
        # an architecture nobody recorded. Sharing the object is necessary
        # and was not sufficient: `create_planner_agent` renders the store
        # through `facts_block` into a system prompt STRING that is frozen
        # into the compiled graph (planner_agent.py). Built up front, all
        # three stages carried the store as it stood before the run began --
        # so `architect` never saw what `clarify` had just been told by the
        # user, and `breakdown` saw neither. Run `eb2e1e2e2b2c` planned
        # three different applications in one pass because of it.
        #
        # This is what the subagents have always done (subagents/runner.py
        # builds per dispatch), and it is affordable for the same reason the
        # eager version was: build_model makes no network call
        # (llm/factory.py:64-68) and create_deep_agent only compiles a graph.
        # The one real cost is `memory=`, which embeds a recall query per
        # build -- and that was already paid per stage, just earlier (CR-C8).
        def build_planner(stage: str):
            # OPEN-194: create_planner_agent fills the box with the stage's
            # mutable blocks (structure/facts/recall) when [agent]
            # stable_prompt_head is on, or "" when off; the callback prepends
            # them to the turn message so the system head can stay static and
            # borrowable. One box per build, read once -- not shared state.
            turn_blocks_out: list[str] = []
            agent = create_planner_agent(
                task=task,
                project_path=project_path,
                filesystem_backend=filesystem_backend,
                checkpointer=checkpointer,
                console=console,
                gate=gate,
                ledger=ledger,
                paths=paths,
                facts=facts,
                interactive=interactive,
                stage=stage,
                # No skills argument: the planner indexes none (OPEN-17).
                # `skills_sources` still reaches the subagents above -- the
                # coder and tester keep the full corpus.
                usage=usage,
                # C8.4 names "before planning" as a retrieval trigger. The same
                # store the loop and the subagents hold -- one run, one palace.
                memory=memory_store,
                # The same sink planner_callback streams the turn through
                # below, and the same one the subagents get at :820 -- one
                # run, one record. It reaches the middleware stack rather
                # than the stream: ModelRetryMiddleware fires between
                # chunks, so `trace.feed` cannot see it (OPEN-45).
                trace=trace,
                # The same id consult_planner uses as the stage thread --
                # one spelling, from planner_agent.stage_thread_id.
                session_id=stage_thread_id(session_id, stage),
                limiter=limiter,
                # The planner's own endpoint ceiling, switch-gated (OPEN-193).
                # Resolved here where endpoint_hints lives; the planner builds
                # its model with get_config() and must not probe.
                advertised_window=resolve_advertised(
                    cfg, "planner", advertised_windows, base_for=effective_base_url
                ),
                turn_blocks_out=turn_blocks_out,
            )
            return agent, (turn_blocks_out[0] if turn_blocks_out else "")

        async def planner_callback(
            run_ledger, request, *, stage, reason="initial", task=None, feedback=""
        ):
            # `feedback` carries a plan revision's wording (C6.9). Without it
            # a revision reaches consult_planner empty and raises.
            if stage not in STAGES:
                known = ", ".join(STAGES)
                msg = f"unknown planner stage {stage!r}; valid stages: {known}"
                raise ValueError(msg)
            agent, turn_blocks = build_planner(stage)
            await consult_planner(
                agent,
                run_ledger,
                request,
                stage=stage,
                reason=reason,
                task=task,
                feedback=feedback,
                gate=gate,
                console=console,
                session_id=session_id,
                trace=trace,
                # The same store build_planner already passes to the stage's
                # middleware -- one run, one usage.json. `_stream_planner_turn`
                # writes `planner_halts` into it when a bound fires (OPEN-100).
                usage=usage,
                # One trace for the whole run, planner stages included
                # (OPEN-110).
                telemetry=telemetry,
                # The planner's own stream mode, resolved here where
                # endpoint_hints lives for the reason advertised_window is:
                # the planner must not probe (STREAM-ADVERT-T5).
                stream_tokens=resolve_stream_tokens(
                    cfg, "planner", stream_adverts, base_for=effective_base_url
                ),
                # OPEN-194: the stage's mutable blocks, prepended to the turn
                # message; "" leaves the message unchanged (switch off).
                turn_blocks=turn_blocks,
            )

        return RudraAgent(
            context=context,
            session_id=session_id,
            db_conn=db_conn,
            loop_context=loop_context,
            planner_callback=planner_callback,
            ledger=ledger,
            gate=gate,
            facts=facts,
            # Only prompt when a human can answer. `interactive` is the same
            # flag that decides whether ask_user is registered (S10a.5).
            approve=ask_approval if interactive else auto_approve,
            resume=resume,
            mcp=mcp_client,
            transcript=transcript,
            archive_paths=paths if cfg.agent.run_archive else None,
            archive_models=archive_models,
            archive_env=archive_env,
            archive_batching=archive_batching,
            archive_windows=archive_windows,
            debug_handler=debug_handler,
            telemetry=telemetry,
        )
    except BaseException:
        await db_conn.close()
        raise
