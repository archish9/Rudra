"""Turning a spec into a running agent. The only place that assembles one.

Two consumers share this module so they cannot disagree about what a
subagent is:

  build_agent()       -> a compiled deep agent, invoked directly by
                         runner.py and, later, by Step 9c's loop
  to_subagent_spec()  -> a deepagents SubAgent dict, for a parent that
                         delegates through the `task` tool

Both route through _tools_for and _middleware_for, and a parity test
asserts they produce identical names for every registry entry. Without
that, the delegating path could quietly lose the gate -- which is exactly
what deepagents' own default does, since it never propagates the parent's
`middleware=` to a subagent (graph.py:666-703).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from deepagents import create_deep_agent
from deepagents.middleware.filesystem import FilesystemMiddleware

from rudra import ponytail
from rudra.context.budget import evict_kwargs, execute_kwargs, resolve_advertised
from rudra.facts import facts_block

# The PROJECT FILES block's cap. Defined beside the listing since OPEN-116,
# because the planner's PROJECT STRUCTURE block is capped by the same number.
from rudra.filesystem.tree import TREE_MAX_ENTRIES
from rudra.llm import build_model
from rudra.llm.providers import PROVIDERS, effective_base_url
from rudra.middleware import (
    DEFAULT_SUMMARY_MAX_TOKENS,
    ContentPathMiddleware,
    DelegationGuardMiddleware,
    ExecuteGuardMiddleware,
    FixWriteParamsMiddleware,
    GutterIndentMiddleware,
    MachinePathMiddleware,
    ModelRetryMiddleware,
    RepeatGuardMiddleware,
    SpanDeadlineMiddleware,
    TestExtensionMiddleware,
    ToolRouteMiddleware,
    capped_summarization_middleware,
)
from rudra.middleware.fix_write_params import task_names_tmp
from rudra.permissions.interrupts import narrow_interrupt_on
from rudra.subagents.registry import PROJECT_PATH_TOKEN
from rudra.subagents.spec import FS_TOOL_NAMES, RudraSubagent
from rudra.tools.git_tools import create_git_tools
from rudra.tools.memory_tools import create_memory_tools
from rudra.tools.testing_tools import create_testing_tools

# Every factory that can supply a Rudra tool. Called once each per build;
# the spec then selects by tool name. Names rather than callables because
# the factories need per-run arguments a frozen spec cannot hold.
_TOOL_FACTORIES = (create_git_tools, create_testing_tools, create_memory_tools)

if TYPE_CHECKING:
    from rudra.decide.gates import McpHint

# How many laya-ranked skills to promote in the pre-selection hint (OPEN-179).
# A hint, not a cap: the process floor is unioned on top and nothing is removed
# from the index, so this only decides how many task-ranked skills lead.
SKILL_TOPK_K = 3


@dataclass(frozen=True)
class PromptHints:
    """laya's pre-selected prompt hints for one coder/tester dispatch (OPEN-179).

    Both are HINTS: ``mcp`` names one tool to call directly (the exploration
    meta-tools stay registered), ``skills`` promotes a few skill names to read
    first (every skill stays in the index). Empty/None on abstain or an
    unavailable engine -> the prompt is byte-identical to today.
    """

    mcp: McpHint | None = None
    skills: tuple[str, ...] = field(default_factory=tuple)


def _mcp_hint_block(hint: McpHint) -> str:
    """The 'LIKELY MCP TOOL' block: the pre-picked tool id + schema to inline."""
    schema = json.dumps(hint.input_schema, indent=2)
    described = f" — {hint.description}" if hint.description else ""
    return (
        "## LIKELY MCP TOOL\n\n"
        f"For this task the single most likely MCP tool is `{hint.tool_id}`{described}. "
        "Call it directly with `call_mcp_tool` — you do NOT need to call "
        "`list_mcp_tools` or `describe_mcp_tool` first. Its arguments schema is:\n\n"
        f"```json\n{schema}\n```\n\n"
        "If it turns out not to fit, the meta-tools are still available."
    )


def _skills_hint_block(names: Sequence[str]) -> str:
    """The 'MOST RELEVANT SKILLS' block, or '' when there is nothing to promote."""
    chosen = list(names)
    if not chosen:
        return ""
    joined = ", ".join(f"`{n}`" for n in chosen)
    return (
        "## MOST RELEVANT SKILLS\n\n"
        f"These skills are most relevant to this task — read their SKILL.md first: "
        f"{joined}. Your other skills remain available in the index."
    )


def _skill_candidate_names(sources: Sequence[str] | None) -> list[str]:
    """The skill names actually indexed for this stage (``<name>/SKILL.md`` dirs).

    Read off the rendered index roots the agent is given (``skills_sources``),
    so the candidate set laya ranks is exactly what SkillsMiddleware shows the
    model -- never a guess. Tolerates a missing/unreadable root (returns what it
    can); the caller treats an empty list as "no skill hint".
    """
    if not sources:
        return []
    names: list[str] = []
    for src in sources:
        try:
            for entry in sorted(Path(src).iterdir()):
                if entry.name not in names and (entry / "SKILL.md").is_file():
                    names.append(entry.name)
        except OSError:
            continue
    return names


async def resolve_prompt_hints(spec: RudraSubagent, context: Any, task_text: str) -> PromptHints:
    """Compute both pre-selection hints off the per-run engine, at dispatch.

    Runs where the engine (``context.decide``) and the MCP client live, off the
    agent's turn (the laya forward pass blocks, so it is offloaded via
    ``asyncio.to_thread``). Never raises and never ends a dispatch (CLAUDE.md
    §8a): an unavailable engine, a blank task, or any failure in either half
    degrades to no hint, which renders the prompt exactly as today. Computed for
    the writing specs only (``wants_mcp`` / ``wants_skills``).
    """
    engine = getattr(context, "decide", None)
    if engine is None or not task_text.strip():
        return PromptHints()
    try:
        if not engine.available():
            return PromptHints()
    except Exception:  # noqa: BLE001 - a broken engine must not fail dispatch
        return PromptHints()

    mcp = None
    if spec.wants_mcp:
        try:
            mcp = await _resolve_mcp_hint(spec, context, engine, task_text)
        except Exception:  # noqa: BLE001 - §8a: degrade to no hint
            mcp = None

    skills: tuple[str, ...] = ()
    if spec.wants_skills:
        try:
            skills = await _resolve_skill_hint(context, engine, task_text)
        except Exception:  # noqa: BLE001 - §8a: degrade to no hint
            skills = ()

    return PromptHints(mcp=mcp, skills=skills)


async def _resolve_mcp_hint(
    spec: RudraSubagent, context: Any, engine: Any, task_text: str
) -> McpHint | None:
    client = getattr(context, "mcp", None)
    mcp_cfg = getattr(getattr(context, "cfg", None), "mcp", None)
    if client is None or mcp_cfg is None or not getattr(mcp_cfg, "enabled", False):
        return None
    from rudra.decide.gates import mcp_hint
    from rudra.mcp.tools import visible_tools

    allow = mcp_cfg.readonly if spec.mcp_readonly else mcp_cfg.allow
    tools = await visible_tools(client, allow=allow, deny=mcp_cfg.deny)
    return await asyncio.to_thread(mcp_hint, engine, task_text, tools)


async def _resolve_skill_hint(context: Any, engine: Any, task_text: str) -> tuple[str, ...]:
    candidates = _skill_candidate_names(getattr(context, "skills_sources", None))
    if not candidates:
        return ()
    from rudra.decide.gates import SKILL_FLOOR, skill_topk

    picked = await asyncio.to_thread(
        skill_topk, engine, task_text, candidates, k=SKILL_TOPK_K, always_on=SKILL_FLOOR
    )
    return tuple(picked)


def _advertised_window_for(spec: RudraSubagent, context: Any) -> int | None:
    """This subagent's advertised safe window, switch-gated (OPEN-193).

    The scalar fed to build_model AND (via evict_kwargs/recall_limit) the
    eviction and recall budgets, so one number drives all three. None -- today's
    behaviour -- unless [agent] window_from_server is on AND this role's endpoint
    advertised a safe window. effective_base_url resolves the endpoint a role on
    a provider default reaches, the same spelling build.py uses for the limiter.
    """
    return resolve_advertised(
        context.cfg,
        spec.role,
        getattr(context, "advertised_windows", None),
        base_for=effective_base_url,
    )


def _hard_window_for(spec: RudraSubagent, context: Any) -> int | None:
    """This subagent's endpoint raw `max_seq_len` -- the server wall -- or None.

    Resolved from `context.max_seq_lens` by the SAME `effective_base_url`
    spelling `_advertised_window_for` uses, so the ceiling and the window agree
    on which endpoint a role reaches. UNGATED by `window_from_server`: the server
    wall is the wall whether or not Rudra clamps its own window to the advert.
    None off a stand-in context or an endpoint that advertised no ceiling -> the
    summarizer's ceiling guard is inert (Vaayu window-servable follow-up, 1a).
    """
    windows = getattr(context, "max_seq_lens", None)
    if not windows:
        return None
    base = effective_base_url(context.cfg.model_for(spec.role))
    return windows.get(base) if base is not None else None


def _output_reserve_for(spec: RudraSubagent, context: Any) -> int | None:
    """The output tokens this subagent's role reserves within the window.

    The role's resolved output cap (`ProviderEntry._resolve_max_output`, §11.5):
    the `max_tokens` it asks the server to leave room for (handoff §2,
    `prompt_len <= max_seq_len - N`). None when the provider is unknown or caps
    nothing, and the summarizer then falls back to `DEFAULT_OUTPUT_RESERVE`.
    """
    settings = context.cfg.model_for(spec.role)
    entry = PROVIDERS.get(getattr(settings, "provider", None))
    if entry is None:
        return None
    return entry._resolve_max_output(settings, spec.role)


def _model_for(
    spec: RudraSubagent,
    cfg: Any = None,
    *,
    session_id: str | None = None,
    advertised_window: int | None = None,
) -> Any:
    """The chat model for this subagent's role.

    build_model falls back to `default` for an unknown role
    (llm/factory.py:71), so a spec naming a role the user has not
    configured still runs rather than failing the build.

    `advertised_window` is this role's endpoint safe window (OPEN-193), already
    switch-gated by the caller; build_model honours it only under
    window_from_server and ignores None (today's raw-key path).
    """
    return build_model(spec.role, cfg, session_id=session_id, advertised_window=advertised_window)


def _tools_for(spec: RudraSubagent, context: Any) -> list:
    """The Rudra tools this subagent asked for, in declaration order.

    An unknown name raises rather than being dropped: a subagent silently
    missing the one tool its prompt tells it to call would loop asking for
    something that is not there.
    """
    selected: list[Any] = []
    if not spec.rudra_tools:
        selected.extend(_mcp_tools_for(spec, context))
        return selected

    available: dict[str, Any] = {}
    for factory in _TOOL_FACTORIES:
        for tool in factory(
            context.project_path,
            gate=context.gate,
            console=context.console,
            cfg=context.cfg,
        ):
            available[tool.name] = tool

    missing = [name for name in spec.rudra_tools if name not in available]
    if missing:
        known = ", ".join(sorted(available))
        msg = f"subagent '{spec.name}' asks for unknown tool(s) {missing}; available: {known}"
        raise ValueError(msg)

    selected = [available[name] for name in spec.rudra_tools]
    selected.extend(_mcp_tools_for(spec, context))
    return selected


def _mcp_tools_for(spec: RudraSubagent, context: Any) -> list:
    """The MCP meta-tools this subagent may hold, or nothing.

    Read with getattr for the reason `facts` is: the context is duck-typed
    `Any`, and callers outside a full run build minimal stand-ins.

    The reviewer's restriction is applied here, at registration, not in a
    prompt: an id outside `[mcp] readonly` is neither listed nor callable,
    so it cannot be named at all (S13.5).
    """
    client = getattr(context, "mcp", None)
    mcp_cfg = getattr(getattr(context, "cfg", None), "mcp", None)
    if client is None or not spec.wants_mcp or mcp_cfg is None or not mcp_cfg.enabled:
        return []

    from rudra.mcp.tools import create_mcp_tools

    allow = mcp_cfg.readonly if spec.mcp_readonly else mcp_cfg.allow
    return create_mcp_tools(client, allow=allow, deny=mcp_cfg.deny)


def _static_prompt_for(spec: RudraSubagent, context: Any) -> str:
    """The spec's static system prompt: the role body, project path rendered.

    This is the head the Vaayu prefix cache borrows across dispatches
    (OPEN-194). It carries NOTHING that changes between invocations of one
    role in one run -- every mutable block lives in `_turn_blocks_for` -- so it
    is byte-identical for the run and borrowable by the next dispatch. The
    project path is a per-run fact, fixed for the run, so rendering it does not
    make the head mutable.
    """
    # OPEN-81. The path contract states where the project is, and the root
    # is a per-run fact while a spec is built at import -- so it carries a
    # placeholder and this renders it, for the same reason the facts block
    # is built per invocation rather than baked in.
    #
    # `str.replace` rather than `.format`: formatting the whole prompt
    # would make every future brace in it -- a JSON example, a dict
    # literal, an f-string in a code sample -- a KeyError in prompt
    # assembly. Only the specs whose rules ask for the anchor read
    # project_path, so a stand-in context without one still builds a
    # reviewer.
    #
    # OPEN-216: the run's `[agent] ponytail` level picks which of the spec's two
    # rendered prompts this is. The level is fixed for the run, so the head stays
    # byte-identical across its dispatches. A context with no cfg reads "off".
    prompt = spec.system_prompt
    if spec.ponytail_prompt and ponytail.is_on(ponytail.level_of(getattr(context, "cfg", None))):
        prompt = spec.ponytail_prompt
    if PROJECT_PATH_TOKEN in prompt:
        prompt = prompt.replace(PROJECT_PATH_TOKEN, str(context.project_path))
    return prompt


def _turn_blocks_for(
    spec: RudraSubagent, context: Any, task: str = "", hints: PromptHints | None = None
) -> str:
    """Whatever this project has established, joined in today's order.

    The mutable blocks -- facts, the project listing, recalled memories, the
    MCP catalog, laya's hints -- that change between dispatches and so must NOT
    sit in the cacheable head (OPEN-194). Returns "" when there is nothing to
    add, so `_prompt_for` can rejoin the two halves byte-for-byte.

    Rendered here rather than baked into the spec because build_agent runs
    once per invocation (runner.py:124): a fact recorded during task 1
    reaches task 2's coder with no plumbing. Shared with to_subagent_spec
    for the reason _tools_for and _middleware_for are shared -- both paths
    render the same blocks from the same code.

    **Where the two paths DO differ, since OPEN-194 (OPEN-206).** This used to
    say the delegating path "must not quietly differ from the direct one"; with
    `stable_prompt_head` on it does, and must. The direct path moves these
    blocks onto its turn message (`_turn_message_for`, runner.py:876), but
    `to_subagent_spec` has no turn message to move them onto: deepagents sets
    the delegated agent's only message to the PARENT MODEL's `description`
    argument (`deepagents/middleware/subagents.py:539`), which Rudra never
    composes. Honouring the switch there would DELETE the blocks, not relocate
    them, so the delegating path keeps the whole assembled prompt in its head
    and pays a non-cacheable head for it. Pinned by
    test_the_delegating_path_keeps_the_blocks_when_the_split_is_on -- the claim
    that replaced the false one is a test, not a comment (CLAUDE.md lesson 4).

    Before this existed, facts reached the planner's prompt alone
    (planner_agent.py:42), so a project whose facts said Rust had a coder
    that was never told.

    record_tree / record_recall are billed HERE and only here, so a single
    assembly prices each block exactly once (the split must not double-bill).
    """
    parts: list[str] = []
    block = facts_block(getattr(context, "facts", None))
    if block:
        parts.append(block)

    # What is on disk, after what was decided and before what was
    # remembered. Rendered here rather than baked into the spec for the
    # reason the facts block is -- build_agent runs once per invocation --
    # and deliberately NOT cached across invocations: these agents write
    # the files they are being shown, so a stale listing is a correctness
    # bug rather than a performance trade (OPEN-39).
    if spec.wants_tree:
        from rudra.filesystem import as_virtual_paths, project_tree

        # Rendered in the spelling `ls` and `glob` ANSWER in, not the
        # relative one project_tree emits (OPEN-81). The model was being
        # shown three spellings of one path -- relative here, `/`-prefixed
        # in every tool result, and "must be absolute" in the tool schemas
        # -- and it resolved the conflict with a root of its own invention.
        # This is the only one of the three Rudra controls, so it is the
        # one that moves.
        listing = as_virtual_paths(project_tree(context.project_path, max_entries=TREE_MAX_ENTRIES))
        parts.append(
            "## PROJECT FILES\n\n"
            "Every file in this project, current as of this call. You do not "
            "need to `ls` or `glob` to find out what exists.\n\n"
            f"```\n{listing}\n```"
        )
        # What it cost, for the reason the recall block's cost is recorded:
        # this block is re-sent on every call whether or not it is read, so
        # it buys model calls with prompt tokens and only a number says
        # which side won.
        usage = getattr(context, "usage", None)
        if usage is not None:
            usage.record_tree(spec.role, len(parts[-1]))

    # A model never told a server exists will never call list_mcp_tools, so
    # this block is what makes the meta-tool design reachable. Fixed size,
    # and only for the specs that actually hold the tools.
    # Recalled memories, budgeted off the same context_tokens that drives
    # summarization and eviction. Built here rather than baked into the
    # spec for the reason the facts block is: build_agent runs per
    # invocation, so a memory recorded during task 1 reaches task 2's
    # coder with no plumbing.
    store = getattr(context, "memory", None)
    if store is not None and spec.wants_memory:
        from rudra.context.budget import recall_limit
        from rudra.memory.render import recall_block

        # The task text, which is what the recall is supposed to be about.
        # This read `getattr(context, "task", "")`, and SubagentContext has
        # no `task` field -- so the query was always the literal string
        # "coder" / "tester" / "general-purpose", and every task in every
        # run got the same 8 entries nearest the *word* "coder" while
        # usage.record_recall billed them as recall spend (CR-C3).
        query = task.strip() or spec.name
        block = recall_block(
            store.search(query, limit=8),
            recall_limit(context.cfg, spec.role, advertised=_advertised_window_for(spec, context)),
        )
        if block:
            parts.append(block)
            # What it cost, so RECALL_FRACTION can be revised with evidence
            # rather than argument (spec 4.6). It rides inside input_tokens
            # on every call, so nothing else can isolate it.
            usage = getattr(context, "usage", None)
            if usage is not None:
                usage.record_recall(spec.role, len(block))

    client = getattr(context, "mcp", None)
    if client is not None and spec.wants_mcp:
        from rudra.mcp import mcp_catalog_block

        catalog = mcp_catalog_block(client.servers)
        if catalog:
            parts.append(catalog)

    # laya's pre-selection hints (OPEN-179), last so they sit closest to the
    # task. Both are additive: absent/empty -> this appends nothing and the
    # prompt is byte-identical to today (the Vaayu prefix-cache invariant,
    # tests/test_prompt_byte_stability.py). Hints only -- no capability removed.
    if hints is not None:
        if hints.mcp is not None:
            parts.append(_mcp_hint_block(hints.mcp))
        skill_block = _skills_hint_block(hints.skills)
        if skill_block:
            parts.append(skill_block)
    return "\n\n".join(parts)


def _prompt_for(
    spec: RudraSubagent, context: Any, task: str = "", hints: PromptHints | None = None
) -> str:
    """The spec's prompt, plus whatever this project has established.

    The static head and the turn blocks rejoined in today's order -- so this
    is byte-identical to the pre-OPEN-194 single-function assembly, and every
    existing caller (and the byte-stability suite) keeps the whole prompt.
    Billing happens once, inside `_turn_blocks_for`.
    """
    static = _static_prompt_for(spec, context)
    turn = _turn_blocks_for(spec, context, task, hints)
    if turn:
        return static + "\n\n" + turn
    return static


def _stable_prompt_head(context: Any) -> bool:
    """Whether the mutable blocks ride the turn instead of the system head.

    getattr the whole way for the reason _stream_tokens_for does in runner.py:
    the context is duck-typed `Any` and callers outside a full run build
    minimal stand-ins with `cfg=None`. Default False -- today's behaviour.
    """
    agent_cfg = getattr(getattr(context, "cfg", None), "agent", None)
    return bool(getattr(agent_cfg, "stable_prompt_head", False))


def _system_prompt_for_dispatch(
    spec: RudraSubagent, context: Any, task: str = "", hints: PromptHints | None = None
) -> str:
    """What `build_agent` puts in `system_prompt=` for one dispatch.

    `stable_prompt_head` off (default): the whole assembled prompt, byte-for-byte
    pre-OPEN-194. On: only the static, cacheable head -- the mutable blocks move
    onto the turn message (`_turn_message_for`). Billing: when off, `_prompt_for`
    bills here; when on, this bills nothing and `_turn_message_for` does -- so
    the tree/recall are priced exactly once either way.
    """
    if _stable_prompt_head(context):
        return _static_prompt_for(spec, context)
    return _prompt_for(spec, context, task, hints=hints)


def _turn_message_for(
    spec: RudraSubagent, context: Any, task: str = "", hints: PromptHints | None = None
) -> str:
    """The user message `runner.py` sends for one dispatch.

    `stable_prompt_head` off (default): the task verbatim. On: the turn blocks
    (facts, the project listing, recall, the MCP catalog, laya hints) prepended
    to the task, so the brief the agent must act on still ENDS the message. The
    blocks ride the turn, not a persistent first human message, because the
    summarizer can evict old turns -- but build_agent runs once per dispatch, so
    this is re-rendered every dispatch and the listing stays current (OPEN-39).
    Billing happens here only when the switch is on; see `_system_prompt_for_dispatch`.
    """
    if not _stable_prompt_head(context):
        return task
    turn = _turn_blocks_for(spec, context, task, hints)
    return f"{turn}\n\n{task}" if turn else task


def _middleware_for(spec: RudraSubagent, context: Any, model: Any, task: str = "") -> list:
    """The middleware stack: gate first, then argument repair, then filesystem.

    The FilesystemMiddleware is constructed here rather than inherited so
    the tool list is scoped to the spec. Passing one in `middleware=`
    replaces the default by name, in place, on both the main-agent path
    (graph.py:882) and the subagent path (graph.py:221-228) -- which is
    what makes the reviewer structurally unable to write: the tools are
    never registered, so there is nothing to deny (U.17).

    TaskAnchorMiddleware is deliberately absent. It is a D4 compat shim for
    qwen3:14b losing the task mid-run, default off since C1.8, and a
    subagent's prompt is already narrow enough that re-anchoring it would
    only spend tokens.
    """
    unknown = [name for name in spec.fs_tools if name not in FS_TOOL_NAMES]
    if unknown:
        known = ", ".join(sorted(FS_TOOL_NAMES))
        msg = (
            f"subagent '{spec.name}' asks for unknown filesystem tool(s) {unknown}; valid: {known}"
        )
        raise ValueError(msg)

    middleware: list[Any] = [
        # `role`, `usage` and `trace` are what make its OPEN-97 refusal
        # audible: a write refused for carrying the model's closing summary
        # leaves no mark on calls, seconds, tokens or tool results, so
        # without them the guard fires silently. getattr for
        # GutterIndentMiddleware's reason below -- the context is duck-typed
        # and callers outside a full run build stand-ins.
        FixWriteParamsMiddleware(
            strip_sandbox_prefixes=context.cfg.compat.sandbox_paths,
            role=spec.role,
            usage=getattr(context, "usage", None),
            trace=getattr(context, "trace", None),
            # OPEN-104: places a host-spelled completion file at the root.
            project_path=getattr(context, "project_path", None),
            # OPEN-157: a write into a tmp/ the project lacks is refused
            # unless this brief asked for one, and only the brief can say.
            tmp_requested=task_names_tmp(task),
        ),
        # OPEN-114, and it takes no arguments at all: the deadline reaches it
        # through a ContextVar the SPAN sets (`context/deadline.py`), because
        # this agent is compiled before `run_subagent` starts the span it will
        # be bounded by. Inert without one, which is every agent built outside
        # a run.
        #
        # First of the `before_model` implementers, which is the only thing
        # its position decides -- the hooks run in list order and jump to
        # `end`, so a stage that is out of seconds must not pay for the
        # summarization or the accounting of a call it is not going to make.
        # It reads no tool argument, so it has no claim on the front seat
        # U.14 keeps for the param fixer.
        SpanDeadlineMiddleware(),
        # OPEN-41. Outermost of the MODEL-call wrappers, which is the only
        # thing its position decides -- it implements the model-call hooks
        # only and never sees a tool argument, so it has no claim on the
        # front seat U.14 keeps for the param fixer. Ahead of the
        # UsageMiddleware appended below: each ATTEMPT is then one recorded
        # call with its own duration, and the backoff sleep is charged to
        # nobody. Inside the accounting, a twice-retried call would read as
        # one 40-second call that was mostly asyncio.sleep -- precisely the
        # number OPEN-40 exists to make trustworthy.
        # `trace` and `usage` are what make it audible (OPEN-45): it was
        # registered on every spec and reported nothing, so a coder
        # absorbing a third of its requests read as a slow model. getattr
        # for the reason `facts` is read that way (line 90) -- the context
        # is duck-typed and callers outside a full run build stand-ins.
        ModelRetryMiddleware(
            spec.role,
            trace=getattr(context, "trace", None),
            usage=getattr(context, "usage", None),
            # Resolved only when a limiter exists: stand-in contexts (and
            # every ungated run) never need the endpoint.
            base_url=(
                effective_base_url(context.cfg.model_for(spec.role))
                if getattr(context, "limiter", None) is not None
                else None
            ),
            limiter=getattr(context, "limiter", None),
        ),
        # OPEN-103. Outside every wrapper below that reads a tool call,
        # because an unregistered call has no tool for any of them to act on:
        # the gutter repair, the path notes and the repeat guard would each
        # record a call that never existed. After the param fixer, whose front
        # seat U.14 keeps.
        #
        # `granted` is read off the spec -- the tuples `_rules_for` builds the
        # prompt from and `_interrupt_on_for` narrows with -- so the route
        # names only tools this agent was given (OPEN-15): the tester is told
        # `execute`, the coder that the gate runs the tests when it stops.
        ToolRouteMiddleware(
            spec.role,
            granted=frozenset(spec.fs_tools) | frozenset(spec.rudra_tools),
            usage=getattr(context, "usage", None),
            trace=getattr(context, "trace", None),
        ),
        # After the param fixer, so it reads the path the call ENDED UP with
        # rather than the one the model mistyped, and before the repeat guard,
        # so a repaired edit is keyed as the call it became -- otherwise the
        # guard counts the model's three identical failures and this one's
        # three identical successes as the same call and halts the invocation
        # it just rescued (OPEN-92, OPEN-10).
        GutterIndentMiddleware(
            spec.role,
            usage=getattr(context, "usage", None),
            trace=getattr(context, "trace", None),
            project_path=getattr(context, "project_path", None),
        ),
        # OUTSIDE the repeat guard, which is the whole of its placement
        # argument (OPEN-91). Run fc543fb2b82f's t7 had 19 of its 41
        # interpreter-hunting globs answered by the guard's dedupe rather
        # than by the tool -- so a middleware sitting inside it would have
        # explained 22 of them and stayed silent on the 19 the model was
        # most stuck on. Out here it annotates both.
        MachinePathMiddleware(
            spec.role,
            project_path=getattr(context, "project_path", None),
            # A spec that holds `execute` is pointed at it instead: to
            # `execute`, "/" IS the machine (OPEN-21), so telling the tester
            # there is no way to run anything would be false. Read off the
            # same tuple `_rules_for` reads, so the hint and the prompt
            # cannot disagree about which tools this agent has.
            has_shell="execute" in spec.fs_tools,
            trace=getattr(context, "trace", None),
        ),
        # OUTSIDE the repeat guard, for MachinePathMiddleware's reason one
        # tool over (OPEN-93): the guard refuses a write whose bytes are
        # already on disk, and a model re-sending a file it wrote with the
        # bad literal still in it is exactly the call this most needs to
        # answer. Inside the guard that call would be short-circuited and
        # the explanation never delivered.
        #
        # The SUBAGENT stack only, unlike MachinePathMiddleware. It fires on
        # `write_file` and `edit_file`, and the planner holds neither -- so
        # registering it there would be an entry for a phantom tool, which is
        # OPEN-15's rule. It is on every SPEC here, writers and readers both,
        # because the check keys on the tool call rather than on `fs_tools`:
        # a reader never reaches it and pays nothing, and a spec that gains a
        # write tool later is covered without anybody remembering this line.
        ContentPathMiddleware(
            spec.role,
            project_path=getattr(context, "project_path", None),
            usage=getattr(context, "usage", None),
            trace=getattr(context, "trace", None),
        ),
        # OPEN-99, and the TESTER only -- read off `rudra_tools` rather than
        # `spec.name`, which is MachinePathMiddleware's own pattern one
        # argument over: the agent this applies to is the one whose job is
        # producing a suite, and holding `run_tests` is what says so. The
        # coder writes `.html` deliverables on purpose and must never see it.
        #
        # A conditional ELEMENT rather than an append, so the position is
        # deterministic: after FixWriteParamsMiddleware, whose fence-stripping
        # and `filename`/`path` aliasing must have run before the name is
        # judged. Inside or outside the repeat guard does not matter -- a
        # first write of a file is never deduped.
        *(
            [
                TestExtensionMiddleware(
                    spec.role,
                    usage=getattr(context, "usage", None),
                    trace=getattr(context, "trace", None),
                )
            ]
            if "run_tests" in spec.rudra_tools
            else []
        ),
        # After the param fixer, so a repaired path is judged as the call it
        # became rather than as the one the model mistyped -- otherwise two
        # spellings of one path count as two different calls (OPEN-10).
        RepeatGuardMiddleware(
            # OPEN-39 Phase 2. The guard answers repeated reads itself, and
            # a call that never happens leaves no mark on tokens, seconds
            # or tool results -- so without this the saving is unmeasurable
            # and the next session re-runs the ledger's re-read script by
            # hand, which is the third time that would have happened.
            role=spec.role,
            usage=getattr(context, "usage", None),
            # OPEN-57. The counter above says a refusal happened; only this
            # says WHICH call was refused, and it is what stops the refusal
            # reaching the trace as a line the user typed. Same getattr and
            # the same reason as ModelRetryMiddleware's above.
            trace=getattr(context, "trace", None),
            # OPEN-62 6a. The write-belief now outlives this invocation, on
            # `usage`, because every task builds a new one of these
            # (`runner.py:263`) and run13 spent two whole coder invocations
            # re-emitting files an earlier task had written. A belief it did
            # not make itself refuses nothing until the file on disk agrees,
            # and this is the path that makes that check possible.
            project_path=getattr(context, "project_path", None),
            # OPEN-126. The grants ToolRouteMiddleware is built with above, so a
            # refused re-send is answered with a route naming only tools this
            # agent holds -- the coder that the gate runs the tests, the tester
            # `run_tests` (OPEN-15).
            granted=frozenset(spec.fs_tools) | frozenset(spec.rudra_tools),
        ),
        # Before the FilesystemMiddleware that BUILDS the execute tool, which
        # is only where it has to sit in the list -- the description swap
        # happens per model call, on whatever tools the request carries, so
        # construction order does not reach it. Placed here because a reader
        # following the stack top to bottom meets the three argument-and-
        # prompt repairs together (OPEN-25).
        ExecuteGuardMiddleware(
            # OPEN-120: a pip refusal is counted and named, like every other
            # answer this stack gives the model in-band.
            role=spec.role,
            usage=getattr(context, "usage", None),
            trace=getattr(context, "trace", None),
            # OPEN-151: and a command that named this project's path with the
            # FILE TOOLS' leading "/" is answered with the relative spelling.
            # Ungated, like the rest of this middleware and for its reason
            # (`test_every_subagent_carries_the_execute_guard`): the check keys
            # on the tool CALL, so a spec without `execute` never reaches it and
            # pays nothing, and one that gains shell later needs no edit here.
            project_path=getattr(context, "project_path", None),
        ),
        # The gated general-purpose spec below stays passed to
        # create_deep_agent -- it is what suppresses deepagents' ungated one
        # (OPEN-14) -- so `task` is registered for every agent whether the
        # spec wants it or not. This withholds it from the model's view
        # (OPEN-26).
        DelegationGuardMiddleware(can_delegate=spec.can_delegate),
        FilesystemMiddleware(
            backend=context.backend,
            tools=list(spec.fs_tools),
            # A1.47: without this every subagent takes deepagents' 20 000
            # default, which is a third of a 32B window (D6) for one
            # failing-pytest transcript. Splatted, not passed as a value:
            # an explicit None disables eviction outright rather than
            # restoring the default (see evict_kwargs).
            **evict_kwargs(
                context.cfg, spec.role, advertised=_advertised_window_for(spec, context)
            ),
            # CR-F2: otherwise a command hangs for upstream's 3600s default
            # while `[tools] test_timeout` says 600.
            **execute_kwargs(context.cfg),
        ),
    ]
    if getattr(context, "usage", None) is not None:
        from rudra.context.middleware import UsageMiddleware

        # `console` so a slow call says so as it finishes (OPEN-113).
        # `prompt_log` read defensively: a context built outside a full run may
        # carry a stand-in cfg, so a missing cfg/agent defaults on (OPEN-187).
        _agent_cfg = getattr(getattr(context, "cfg", None), "agent", None)
        middleware.append(
            UsageMiddleware(
                spec.role,
                context.usage,
                console=getattr(context, "console", None),
                prompt_log=getattr(_agent_cfg, "prompt_log", True),
                # OPEN-190: so a truncated completion is announced as a NOTICE.
                trace=getattr(context, "trace", None),
            )
        )

    if spec.wants_compaction:
        from deepagents.middleware.summarization import create_summarization_tool_middleware

        # Registers the tool layer only. The engine it calls into is the
        # SummarizationMiddleware create_deep_agent already adds; they
        # interoperate through the shared `_summarization_event` state key,
        # so nothing else needs registering. Its own eligibility gate
        # refuses to compact below ~50% of the auto-trigger, so an eager
        # model cannot compact a nearly-empty context.
        #
        # `model` is passed in rather than resolved here: both callers
        # already resolve it for create_deep_agent, and resolving a second
        # time would build two model objects per agent. It is required
        # rather than defaulted because a default silently drops this
        # middleware from any stack whose caller forgot -- which the parity
        # test caught the moment it was written that way. It is also the one
        # middleware needing a real BaseChatModel: the upstream factory
        # type-checks it (summarization.py:1663).
        middleware.append(create_summarization_tool_middleware(model, context.backend))

    # OPEN-191: replace deepagents' auto-added SummarizationMiddleware (built
    # from this same `model`, uncapped) with one whose summary output is
    # bounded. Passing it in `middleware=` substitutes by name (graph.py:883),
    # so this is a replacement, not a second summarizer. Read the cap and the
    # provider defensively, for UsageMiddleware's reason above: a context built
    # outside a full run may carry a stand-in cfg. An unknown provider leaves it
    # uncapped (present but not bounded), never raising. INTERIM: OPEN-195
    # deletes this append.
    _summary_agent_cfg = getattr(getattr(context, "cfg", None), "agent", None)
    _summary_role_cfg = getattr(getattr(context, "cfg", None), "model_for", lambda _r: None)(
        spec.role
    )
    middleware.append(
        capped_summarization_middleware(
            model,
            context.backend,
            max_tokens=getattr(
                _summary_agent_cfg, "summary_max_tokens", DEFAULT_SUMMARY_MAX_TOKENS
            ),
            provider=getattr(_summary_role_cfg, "provider", None),
            # OPEN-201: the summary call is logged under the agent whose
            # context it compacts, so a coder compaction reads `role: coder`.
            role=spec.role,
            # OPEN-203: and a compaction DECLINED is recorded under the same
            # role. A refusal makes no model call, so without these two it
            # leaves no mark anywhere.
            usage=getattr(context, "usage", None),
            trace=getattr(context, "trace", None),
            # item 1a: the hard pre-send ceiling (max_seq_len - output_reserve).
            # Both None off a stand-in context -> the guard is inert.
            max_seq_len=_hard_window_for(spec, context),
            output_reserve=_output_reserve_for(spec, context),
        )
    )

    if context.gate is not None:
        # First: a denied call must be stopped before anything rewrites its
        # arguments (planner_agent.py:126-128).
        middleware.insert(0, context.gate.middleware)
    return middleware


def _skills_for(spec: RudraSubagent, context: Any) -> list[str] | None:
    """The skill sources this subagent may index, or None for no skills.

    None rather than []: an empty list still installs SkillsMiddleware and
    spends its ~464 tokens of boilerplate on an index with nothing in it.

    Absence is the enforcement here as it is for tools -- the reviewer is
    not told to ignore the library, it simply never sees one.

    Read with getattr for the reason `facts` is (line 90): the context is
    duck-typed `Any`, and callers outside a full run build minimal stand-ins.
    """
    sources = getattr(context, "skills_sources", None)
    if not spec.wants_skills or not sources:
        return None
    return list(sources)


def _interrupt_on_for(spec: RudraSubagent, context: Any, tools: list) -> dict | None:
    """The gate's interrupt map, narrowed to tools this subagent holds.

    `build_interrupt_on` returns an entry for every name in MUTATING_TOOLS
    and knows nothing about any spec (permissions/interrupts.py:36-44); the
    whole map used to be handed to every subagent. deepagents'
    HumanInTheLoopMiddleware matches on the tool-call NAME in the assistant
    message, which happens before the tool node discovers the name is not
    registered -- so the coder, which has no `execute`, still raised a full
    approval panel for `execute pwd`, took the user's answer, wrote their
    "Always" grant to the audit log, and only then failed with "execute is
    not a valid tool" (OPEN-15).

    Filtering here rather than in `build_interrupt_on` because the engine's
    map is correct: it describes what the GATE covers. What a given agent
    can call is the spec's business, and this is where the two meet.

    Read from the built tool list rather than from `spec.rudra_tools`, so an
    MCP-holding spec keeps its `call_mcp_tool` entry and one that resolved
    no servers does not.

    The filtering itself moved to `permissions/narrow_interrupt_on` when
    OPEN-101 found the planner's `create_deep_agent` call site had never
    been given it -- one implementation, two call sites. What stays here is
    the question only a spec can answer: which tools this subagent holds.
    """
    if context.gate is None:
        return None
    granted = set(spec.fs_tools) | {tool.name for tool in tools}
    return narrow_interrupt_on(context.gate.interrupt_on, granted)


_SUPPRESSION_PROMPT = (
    "This subagent is registered to suppress deepagents' ungated "
    "general-purpose auto-add (OPEN-14) and is unreachable: "
    "DelegationGuardMiddleware withholds `task` from the agent that carries "
    "it.\n\nReaching this prompt means delegation was enabled without "
    "re-rendering it -- see subagents/build.py::_nested_subagents."
)
"""What stands in for a rendered prompt no model can reach (OPEN-58).

Self-reporting on purpose. If a model ever reads this, the capability branch
in `_nested_subagents` was made true without the spec being re-rendered, and
the text says where to look rather than leaving a mute stub.
"""


def _nested_subagents(context: Any, *, can_delegate: bool) -> list[dict]:
    """The gated `general-purpose` spec every subagent must carry (OPEN-14).

    `create_deep_agent` auto-adds its OWN `general-purpose` subagent unless
    a spec with that name is supplied (graph.py:745-751), and the one it
    adds is built from a fresh middleware stack: a `FilesystemMiddleware`
    with no `tools=` restriction -- so write_file, edit_file and execute --
    plus summarization and PatchToolCalls (graph.py:752-760). Only
    middleware whose `.name` matches a default slot is inherited from the
    parent (graph.py:776-778), and Rudra's gate reports
    `RudraPermissionMiddleware`, which matches none. So the deny middleware,
    the repeat guard and the param fixer were all absent from it.

    `interrupt_on` IS inherited (graph.py:807-811), which is why `ask` mode
    still prompted and this was not worse than it was. Under `--auto` the
    engine answers `allow`, no prompt is raised, and the deny middleware --
    `permissions.deny`, the `git-dir` and `catastrophic-command` floor, the
    `auto-shell` block from A1.49 -- was simply not in the stack.

    The comment above `GENERAL_PURPOSE` in `registry.py` documents the same
    mechanism. This is the only place that spec is passed: `main_agent.py`
    builds no deep agent, and the planner passes no `subagents=` and withholds
    `task` instead (OPEN-37, `planner_agent.py`). Every Rudra subagent holds
    `task` (its own error messages list it), and until OPEN-14 nothing said
    where that led. Pinned by
    `tests/test_subagents_build.py::test_every_subagent_supplies_its_own_general_purpose`.

    **`can_delegate` is the parent's, and it decides whether the prompt is
    rendered at all (OPEN-58).** Passing the spec is the suppression; it is not
    a delegation Rudra wants. `DelegationGuardMiddleware` strips `task` from
    every model call of a spec that does not grant delegation -- which is every
    shipped spec (`spec.py:97`, `test_no_shipped_subagent_may_delegate`) -- and
    deepagents builds `SubAgentMiddleware` with no `system_prompt=`
    (`graph.py:829`), so the name never reaches a prompt either. The rendered
    prompt was therefore unreachable, and it cost a ChromaDB query on every
    coder, tester and reviewer invocation: twelve in run11, and 13,068 of that
    run's 23,519 recall characters -- 56% -- billed to a prompt no model saw.

    **OPEN-54 did not cause that.** Before it closed, `recall_limit` returned
    None on an undeclared window, `recall_block` returned "", and `if block:`
    was false, so the search ran and nothing was recorded. It made this visible
    and made it cost; there is no 2026-08-30 change to this file to look for.

    Keyed on the capability rather than on `GENERAL_PURPOSE`'s name because a
    name check is the special case the next never-invoked spec would not
    inherit (OPEN-17), and because a capability branch is testable on any
    machine (CLAUDE.md 1.8) -- both halves of this one are.
    """
    from rudra.subagents.registry import GENERAL_PURPOSE

    return [to_subagent_spec(GENERAL_PURPOSE, context, render_prompt=can_delegate)]


def build_agent(
    spec: RudraSubagent,
    context: Any,
    task: str = "",
    *,
    session_id: str | None = None,
    hints: PromptHints | None = None,
) -> Any:
    """A compiled deep agent for this spec, ready to invoke directly.

    Goes through create_deep_agent so the subagent inherits upstream's
    middleware stack rather than a hand-assembled copy of it. Imported at
    module level so a test can record the call (Step 9c).

    `permissions=` is deliberately absent: it raises NotImplementedError on
    any execute-capable backend, which is every backend Rudra builds
    (TODO.md U.7).

    A checkpointer is always supplied, falling back to an in-memory one.
    `interrupt_on` becomes a HumanInTheLoopMiddleware, which requires one
    (subagents.py:70) -- without it every invocation ends in
    `No checkpointer set` and discards work the subagent already did
    (A1.62). Dropping `interrupt_on` instead would be a security
    downgrade: approvals would vanish from inside subagents under `ask`.
    In-memory is the right default rather than a compromise, because a
    subagent's thread is per-invocation and never resumed (A1.2); a caller
    that wants persistence passes its own.
    """
    from langgraph.checkpoint.memory import InMemorySaver

    model = _model_for(
        spec,
        context.cfg,
        session_id=session_id,
        advertised_window=_advertised_window_for(spec, context),
    )
    tools = _tools_for(spec, context)
    return create_deep_agent(
        model=model,
        tools=tools,
        system_prompt=_system_prompt_for_dispatch(spec, context, task, hints=hints),
        backend=context.backend,
        checkpointer=context.checkpointer or InMemorySaver(),
        middleware=_middleware_for(spec, context, model, task),
        interrupt_on=_interrupt_on_for(spec, context, tools),
        skills=_skills_for(spec, context),
        # Not "delegation Rudra wants" -- suppression of delegation Rudra
        # did not choose. See _nested_subagents (OPEN-14).
        subagents=_nested_subagents(context, can_delegate=spec.can_delegate),
    )


def to_subagent_spec(spec: RudraSubagent, context: Any, *, render_prompt: bool = True) -> dict:
    """A deepagents SubAgent dict, for a parent that delegates via `task`.

    Nothing in 9b passes this to create_deep_agent -- the parent that
    should delegate is Step 9c's. It exists now so the delegating path is
    built from the same assembly as the direct one and tested alongside it,
    rather than being written later against a different understanding.

    `model` and `tools` are always set because create_sub_agent raises
    without them (subagents.py:358-363).

    `render_prompt=False` substitutes `_SUPPRESSION_PROMPT` for the rendered
    one and changes nothing else -- same name, description, model, tools,
    middleware and interrupts. It is for a spec supplied only so upstream
    skips its own auto-add, whose prompt no model can reach (OPEN-58). The
    prompt is the only part worth skipping: `_model_for` and `_tools_for`
    make no network call (CLAUDE.md 5), and the spec is compiled EAGERLY for
    every registered subagent whether or not it is ever delegated to
    (subagents.py:451), so its tools are what keep that compiled agent gated.
    """
    _spec_model = _model_for(
        spec, context.cfg, advertised_window=_advertised_window_for(spec, context)
    )
    _spec_tools = _tools_for(spec, context)
    return {
        "name": spec.name,
        "description": spec.description,
        "system_prompt": _prompt_for(spec, context) if render_prompt else _SUPPRESSION_PROMPT,
        "model": _spec_model,
        "tools": _spec_tools,
        "middleware": _middleware_for(spec, context, _spec_model),
        "interrupt_on": _interrupt_on_for(spec, context, _spec_tools),
        # Only when the spec wants them: create_sub_agent reads this key
        # (graph.py:676-678), and the delegated path must grant exactly
        # what the direct one does.
        **({"skills": skills} if (skills := _skills_for(spec, context)) else {}),
    }


__all__ = [
    "PromptHints",
    "_prompt_for",
    "_static_prompt_for",
    "_system_prompt_for_dispatch",
    "_turn_blocks_for",
    "_turn_message_for",
    "build_agent",
    "resolve_prompt_hints",
    "to_subagent_spec",
]
