# OPEN-239 — laya chooses which tool, MCP and skill definitions a coder or tester dispatch sends

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every coder and tester dispatch sends a small core set of tool definitions plus what laya says this task needs. The skills index is cut to what laya picked. Everything else stays reachable through one small `load_tool` tool. The aim is to shrink the fixed prompt Vaayu re-reads on every call.

**Architecture:** One selection per dispatch, fixed for that invocation. A new middleware filters `request.tools` the same way `DelegationGuardMiddleware` already hides `task`. Hidden tools stay registered, so a call to one still runs and still passes the permission gate. A `SkillsMiddleware` subclass replaces deepagents' own by name and lists only the picked skills in full. laya answers one yes/no question per optional tool; until laya is trained (OPEN-241) it mostly abstains, and the core set alone applies.

**Tech stack:** Python 3.12, deepagents 0.7.4 (pinned), langchain `AgentMiddleware` / `ModelRequest.override`, laya-mlx 0.8.1 through `rudra.decide`.

**Spec:** this document. It carries the design and the plan together, at the owner's direction (2026-12-24: "self contained documents ... all the information for their tasks").

> **Update 2026-12-27:** OPEN-216 (`open-216-ponytail`) and OPEN-215 merged into `main` in `07489d6`, after OPEN-216's live A/B was recorded (`878914e`); both branches are deleted. OPEN-216 landed first, so `subagents/build.py` and `subagents/registry.py` on `main` already carry its edits; the §2 head was measured on `open-216-ponytail` @ `b1b13fd`, and Task 1 re-measures it on `main`. Line numbers and measurements below were taken before that merge: re-check each one on `main`.

---

## 0. Read this first

- **Depends on OPEN-237** (`docs/superpowers/plans/2026-12-24-open-237-skill-candidates.md`). Until it lands, laya's skill pick never runs in a real run, so this project's skill half has nothing to work with. Land OPEN-237 on `main` first.
- **Branch:** from `main` after OPEN-237 merges, named `open-239-definition-selection`. Not from `open-216-ponytail`. OPEN-216 also edits `subagents/build.py` (imports and `_static_prompt_for`) and the prompts in `subagents/registry.py`, so whichever of the two lands second rebases.
- **Line numbers** below are on `main` @ `211bb95` unless marked. CLAUDE.md's first rule applies: open the file and re-check every one before you use it.
- **The four owner decisions in §6 must be confirmed before Task 2 starts.** Each has a recommended default. Ask the owner; do not assume.
- **Live runs are Vaayu only.** If Vaayu is down, wait. Never test on another provider.
- **Tests:** `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q`. Never `uv run pytest` and never a bare `uv sync`: both uninstall the laya sidecar (CLAUDE.md §8, §9).

## 1. What we are doing, and why

Every model call carries the full set of tool definitions the agent could call, plus the system prompt. The model API keeps no memory between calls, so each request has to carry the definitions again. A smaller set per request is the only way to send less.

Vaayu pays for every token it has to read that its prefix cache doesn't already hold. A token in the fixed head that the agent never uses is pure cost, and the head also counts toward the compaction trigger (CLAUDE.md §5a: deepagents' `_count_tokens` counts the system message and the tool schemas).

laya is Rudra's local decision model. It cannot write a tool call, but it can answer "does this task need tool X?". This project uses that answer to decide what goes in the request. The owner's direction (2026-12-24): "what is use of a decision model if it can not reduce system prompt ... laya can decide and send tool details only needed. and this must be for MCP and Skills too."

## 2. Evidence (measured; re-measure on `main` in Task 1)

**Fixed head of one coder and one tester call.** Measured by building the real agents through `subagents/build.py::build_agent` with a recording fake model, on `open-216-ponytail` @ `b1b13fd`. Task 1 rebuilds this as a permanent script and re-measures on `main`.

| | coder | tester |
|---|---|---|
| system prompt | 12,917 chars ≈ 3,234 tokens | ≈ 3,376 tokens |
| tool schemas | 10 tools, 9,543 chars ≈ 2,381 tokens | 12 tools ≈ 2,916 tokens |
| skills section (part of the system prompt) | 4,301 chars, 9 skills: listing 2,468 + deepagents boilerplate 1,833 | 4,302 chars |

Token counts are langchain's `count_tokens_approximately`.

Per-tool schema size in chars (coder): `ls` 466, `read_file` 1,777, `write_file` 735, `edit_file` 1,094, `delete` 636, `glob` 620, `grep` 2,301, `compact_conversation` 494, `remember` 762, `search_memory` 638. The tester adds `execute` 1,567 and `run_tests` 489; its `grep` is 2,383.

Tool-tied prose in the coder prompt: the `## DELETING FILES` section is 625 chars. It is added because `delete` is in the tool tuple (`subagents/registry.py:279`). The tester's prompt also carries `## WHERE COMMANDS RUN` because it holds `execute` (`registry.py:281`); its size is unmeasured.

**What the agents actually used.** From 37 archived runs under `~/.local/state/rudra/runs/`, all on Vaayu and all `--auto`, read from the `subagent_done` records' `tools` histogram:

- **Coder, 61 invocations:**
  - Used: `write_file` 80%, `read_file` 46%, `edit_file` 1 invocation, `call_mcp_tool` and `list_mcp_tools` 1 each.
  - **Never used:** `ls`, `glob`, `grep`, `delete`, `compact_conversation`, `remember`, `search_memory`.
- **Tester, 23 invocations:**
  - Used: `read_file` 100%, `write_file` 83%, `run_tests` 61%, `glob` 35%, `ls` 26%, `edit_file` 9%.
  - **Never used:** `grep`, `delete`, `execute`, `compact_conversation`, `remember`, `search_memory`.
- **No coder or tester ever read a skill file.** The 7 reads under `/skills/` in the archive were all the planner's.
- **Caveat:** the sample is narrow. It is mostly two seed projects and nearly all greenfield, and 58 of 59 tasks passed on the first attempt. Fix attempts (where `edit_file` matters) and existing codebases (where `grep` matters) are under-represented.

**What a token costs on Vaayu.** These rates are rough, each taken from one call of run `ab-v2-B-m13-run2-ebeb2222/4b64666e055b`:

- **Writing output:** ~0.54 s per token. A tester call wrote 1,294 tokens in 699.4 s with 27,698 of its 27,699 input tokens cached.
- **Reading input not already cached:** ~7.3 ms per token. A coder call had 26,231 input tokens, 6 cached, and wrote 41 tokens in 213.1 s; subtracting ~22 s for decode leaves ~191 s for 26,225 tokens.

So cutting ~2,500 head tokens saves roughly 18 s on every call that has to re-read the head. A fetch turn, when the core falls short, costs a whole call (213–562 s for the coder in that run). **That asymmetry is the main design constraint: never trade a turn for tokens.**

**Context room.** Vaayu advertised `max_seq_len` 32,768 in every run, and a safe window between 20,915 and 28,357 (median 24,703 over the 25 runs that advertised one). The coder's fixed head is ~5,600 tokens of that.

**Prefix cache.** On the local Qwen3 chat template, tool schemas render inside the system block, before the conversation. The template is `~/Documents/ai-ml/models/mlx-community--Qwen3-Next-80B-A3B-Instruct-4bit/chat_template.jinja`, and Vaayu passes `tools=` to `apply_chat_template` (`Vaayu/vaayu/server/chat.py:76-77, :142` @ `d4bcca1`). So changing the tool set mid-invocation changes the prefix and forces a re-read. Which template Vaayu serves today is not verified.

**What laya can see.** laya-mlx reads `max_len` (512) and `head_max_len` (192) from the checkpoint's `rl_agent_config.json` (`laya_mlx/agent.py:230-233`). The question text and options share the 192-token head, and the state is cut to whatever room is left without an error. Since OPEN-238 each `decision` record carries laya's own count (`state_tokens`, `state_tokens_dropped`, `truncated`); what a gate should do about a clip is OPEN-257. Zero-shot confidence on Rudra's pick questions is low: 0.09–0.13 for the skill pick over 14 skills, and ~0.025 for MCP over 40 tools (`docs/superpowers/plans/2026-11-19-laya-decision-integration/07a-mcp-skill-preselect-amendment.md:91-95`).

## 3. Approaches considered

| | What the agent gets when laya is unsure | Trade-off |
|---|---|---|
| A | Everything, as today | Never worse than now; saves almost nothing until laya is trained |
| **B (recommended)** | A per-role core set, plus `load_tool` to fetch anything else | Saves from the first run. Costs one extra turn, plus one cache re-read, when the core falls short: 1 of 61 coder invocations in the sample |
| C | Only what laya picks, nothing to fall back on | Breaks tasks whenever laya is wrong; rejected |

B was recommended in the 2026-12-24 session. The owner said "do both" (this and OPEN-240) but did not explicitly pick B, so it is decision D1 in §6.

## 4. Design

### 4.1 When the selection is made

Once per coder or tester dispatch, in `resolve_prompt_hints` (`subagents/build.py:137`, called from `subagents/runner.py:662` before `build_agent` at `:668`). It stays fixed for that invocation; the only change allowed mid-invocation is a tool the agent itself loads. Per-turn selection is rejected because it would change the tools block on every turn and break the prefix cache (§2).

### 4.2 Core sets

A new optional field on `RudraSubagent` (`subagents/spec.py`): `core_tools: tuple[str, ...] | None = None`. `None` means no selection: the reviewer and general-purpose agents stay unchanged.

- **Coder:** `("read_file", "write_file", "edit_file")`
- **Tester:** `("read_file", "write_file", "edit_file", "run_tests", "glob", "ls")`

The rule: a tool used in at least 10% of the role's archived invocations is core. `edit_file` is added by judgement for both roles, because it is the fix-attempt path and the sample has almost no fix attempts. Every other granted tool is *loadable*: registered, not sent.

### 4.3 Hidden is not removed

The new `ToolSelectionMiddleware` filters `request.tools` with `request.override(tools=...)`. This is the mechanism `middleware/delegation_guard.py:62-74` already uses to hide `task`.

The tool node still holds every registered tool. langgraph's `ToolNode` resolves a call against its own `tools_by_name`, not against what the request advertised (`langgraph/prebuilt/tool_node.py:1032`, `:1270`). So a call to a hidden tool executes normally.

The permission gate is the first middleware (`build.py`, `middleware.insert(0, context.gate.middleware)`). A call to a hidden tool goes through it like any other call. This project removes no capability and no safety check.

### 4.4 `load_tool`

A tool contributed by `ToolSelectionMiddleware` itself, through `AgentMiddleware.tools`; langchain merges middleware tools into the tool node at `langchain/agents/factory.py:1056`.

- **Signature:** `load_tool(name: str) -> str`.
- **Its description is built per dispatch.** It lists each loadable tool's name with a one-line summary, so the model knows what exists without carrying the schemas.
- **A successful call returns** the tool's description, its argument JSON schema, and any prompt prose tied to it (§4.6). It also adds the tool to the sent set from the next model call on.
  - That changes the tools block once, so Vaayu re-reads the conversation once. That is the cost of option B, paid only when the core falls short.
- **An unknown name** returns a message starting `Error: unknown tool` that lists the loadable names. The leading `Error` is what the failure counters key on.
- **It is control plane.** It reads nothing and writes nothing. Add `"load_tool"` to `CONTROL_PLANE_TOOLS` (`permissions/rules.py:51-53`), or the gate falls through to the mode default and asks under `mode = "ask"`.
- **A direct call to a hidden tool** without loading it first still runs (§4.3). It is counted separately (`hidden_tool_calls`, §4.8), because it tells you whether `load_tool` is even needed on Vaayu.

### 4.5 laya's part

- **One yes/no (`noul`) question per loadable tool**, asked in one `engine.decide` call per dispatch.
  - New catalog builder `tool_need(summaries: Mapping[str, str]) -> dict` in `decide/catalog.py`, with question ids `needs_tool:<name>`.
  - Instructions read: `"Will the task in `task` need to <summary>?"`. Summaries live in a new constant `TOOL_NEED_SUMMARIES` beside it, for example `grep` → "search inside files for a piece of text".
- **State** is `{"task": <the dispatch prompt>}`, the same state `mcp_hint` and `skill_topk` already get (`decide/gates.py:255`, `:323`).
- **Adding a tool is the safe direction.** It costs tokens, never correctness, so laya only ever adds to the core.
  - Rule: add tool X when `should_act(d)` (`decide/engine.py`) and `d.value >= TOOL_ADD_MIN`.
  - `TOOL_ADD_MIN = 0.75` until OPEN-241 delivers a trained laya with trustworthy probabilities.
  - **After OPEN-241, the right threshold is a cost ratio, not a confidence bar.** Include X when P(needed) × (cost of a fetch turn) > (cost of carrying X's schema on every call). With the §2 numbers that is P > ~6% for `grep`. OPEN-241 Task 9 sets it.
- **Unverified: how many questions laya takes per call.** The checkpoint config has `"max_prefixes": 6` (`~/.cache/huggingface/hub/models--convaiinnovations--laya/snapshots/ed6524f5ce8961e6b8dbd25004fa9b8ac8e80ec5/rl_agent_config.json`). The coder has 7 loadable tools. Task 4 step 1 checks this against the installed laya-mlx and splits into two calls if needed.

### 4.6 Prompt prose follows the sent set

`_rules_for(fs_tools)` (`subagents/registry.py:269-284`) adds `_DELETE_RULES` (`## DELETING FILES`, `:172`) when `delete` is granted, and `_COMMAND_RULES` (`## WHERE COMMANDS RUN`, `:201`) when `execute` is. Today it is applied once, at import, with the whole tuple.

Under selection, the prose follows the *sent* set. A hidden `delete` takes its rules with it, and `load_tool("delete")` returns them. To make that possible:

- The coder and tester prompts keep a `{path_rules}` placeholder.
- `build.py::_static_prompt_for` (`:323`) renders it per dispatch, from the sent set when selection is on and from the full tuple when it is off.

Precedent for a placeholder rendered per dispatch: `registry.py:36-38`.

**With selection off, the rendered prompt must stay byte-identical to today.** Task 3 pins this.

### 4.7 Skills

- **New `skills/selected.py::SelectedSkillsMiddleware(SkillsMiddleware)`.**
  - It overrides `name` to return `"SkillsMiddleware"`. Passed in `middleware=`, it then replaces deepagents' own instance by name (`deepagents/graph.py:883`, `_apply_custom_middleware`).
  - Without that override, the subclass's class name would join the stack as a second skills section. `middleware/summary_cutoff.py` had to do the same.
  - It only changes formatting; skills still load into `state["skills_metadata"]` as before.
- **The picked skills are listed in full:** name, description, path. These are the names laya's `skill_topk` returns when it acts (after OPEN-237).
- **Every other enabled skill gets one line with names only:** "Other skills: a, b, c — read `/skills/active/<name>/SKILL.md` to use one." Confirm the exact path shape against `skills/sources.py:45-52`.
- **The 1,833-char boilerplate** is replaced with a short Rudra template carrying the three required slots `{skills_locations}`, `{skills_load_warnings}` and `{skills_list}` (`deepagents/middleware/skills.py:833-842`).
- **When laya abstains:** decision D3 in §6.
- **OPEN-237's `## MOST RELEVANT SKILLS` hint block is dropped** when selection is on. The index now carries laya's pick, so the block would repeat it.

### 4.8 MCP (coder only; `wants_mcp`, `registry.py:497`)

- **The three meta-tools are loadable, not core:** `list_mcp_tools`, `describe_mcp_tool`, `call_mcp_tool` (`mcp/tools.py:87-128`).
- **The catalog block stays** (server names only, `mcp/render.py::mcp_catalog_block`). It gains one line: "use `load_tool` to load `call_mcp_tool`".
- **When `mcp_hint` acts** (`decide/gates.py:234-267`), `call_mcp_tool` joins the sent set at dispatch, because the hint already shows the picked tool's schema.
- **With no `.mcp.json`,** nothing changes: `_mcp_tools_for` registers nothing (`build.py:302-320`).

### 4.9 Diagnostics (CLAUDE.md §8a)

All records go through the `rudra.*` logger with `extra={"event": {...}}` and are written at the moment they happen, never only at run end.

- **`{"kind": "definition_selection", ...}` once per dispatch.** Fields:
  - `role`, `task_id`, `invocation`
  - `core`, `added_by_laya`, `hidden`
  - `skills_described`, `skills_named`
  - `mcp_sent`
  - `tool_schema_chars_sent`, `tool_schema_chars_all`
  - `skills_section_chars`
- **`{"kind": "tool_loaded", ...}`** each time `load_tool` succeeds. Fields: `role`, `task_id`, `invocation`, `name`, `model_call_index`.
- **`usage.json` per-role counters:**
  - `tools_loaded`: successful `load_tool` calls.
  - `hidden_tool_calls`: a call to a hidden tool made without loading it. The middleware's `wrap_tool_call` sees it.

### 4.10 Join keys, so OPEN-241 can learn from these runs

Today `prompt`, `model_call`, `subagent_done` and `decision` records carry no shared key. `subagent_done` has no task id (`LABEL-SOURCES.md` §#3), so "which task asked for which tools" can only be guessed from record order.

Add two ContextVars to `context/dispatch.py`, following the `context/deadline.py` `SPAN_DEADLINE` precedent:

- **`TASK_ID: ContextVar[int | None]`**, set by `loop/engine.py::run_task` (and `loop/parallel.py`'s equivalent).
- **`INVOCATION: ContextVar[str | None]`**, set by `run_subagent` to the invocation's thread id (`runner.py:657`).

The four records read them. `subagent_done` also gains two label fields:

- `skills_read`: sorted unique skill names whose files under `/skills/` were read.
- `mcp_called`: sorted unique tool ids passed to `call_mcp_tool`.

### 4.11 Switch and measurement record

- **New key `[agent] select_definitions: bool`,** added to `AgentConfig` (`config/schema.py:92`), the config template and the schema tests.
  - It ships **`false`** until Task 8's A/B passes. The owner decides the default afterwards (D4).
  - Under `false`, every prompt and tool list must be byte-identical to today.
- **`meta.json` records it** in the `env` dict beside `stable_prompt_head` (`state/archive.py:300`). OPEN-205's lesson: a flag that changes the prompt's shape makes every number in the folder unreadable unless the folder says which arm ran.

## 5. Expected saving (estimate; Task 8 measures it)

| | Coder per call | Source |
|---|---|---|
| Tool schemas hidden | 5,917 chars ≈ 1,476 tokens | the 7 never-used tools above |
| Skills: names only instead of full index | ≈ 4,000 chars ≈ 1,000 tokens | 4,301 → ~300 |
| `## DELETING FILES` prose | 625 chars ≈ 156 tokens | |
| `load_tool` schema added | ≈ −100 tokens | estimate |
| **Net** | **≈ 2,500 tokens** of a ≈ 5,600-token head | |

At ~7.3 ms per uncached token that is ~18 s per call that re-reads the head. With 236 coder and tester calls over 37 runs (~6.4 per run), that is at most ~2 minutes per run if every call re-reads, and less where the prefix cache holds. Every invocation's first call re-reads, so at least ~2.3 per run × 18 s ≈ 40 s.

## 6. Owner decisions — confirm before Task 2

| | Decision | Recommended default |
|---|---|---|
| D1 | Option B (core set plus `load_tool`) rather than A | **B** |
| D2 | The core sets in §4.2 | **as written** |
| D3 | What the skills index shows when laya abstains: (a) names only; (b) the four `SKILL_FLOOR` skills (`decide/gates.py:288-293`) in full, the rest by name; (c) the full index as today | **(a) names only.** No coder or tester read a skill in 84 invocations, and the coder's METHOD section already inlines TDD and systematic debugging (`registry.py:284-289`). Note: this touches product goal 5, superpowers as the default methodology, so it is the owner's call. |
| D4 | `[agent] select_definitions` default after the A/B | **`true` if Task 8 passes; otherwise stays `false`** |

## Global Constraints

- deepagents stays pinned at `0.7.4` (`pyproject.toml:30`). No monkeypatch is added. Replace middleware by name, as `summary_cap.py` and `summary_cutoff.py` do.
- Under `[agent] select_definitions = false`, every prompt and every tool list a model receives is byte-identical to today.
- No capability is removed. Every granted tool stays registered and gated. Only what is *advertised* changes.
- One selection per dispatch. The tool list changes mid-invocation only through `load_tool`.
- Diagnostics follow CLAUDE.md §8a: the `rudra.*` logger, a `kind` constant per record, written at the moment it happens, no secrets.
- Branch on capability or input shape, never on `sys.platform` (CLAUDE.md §1, goal 8).
- `ruff check src/ tests/` prints "All checks passed!"; `ruff format --check src/ tests/` is clean; the pytest count never goes down.

## Review Focus

1. **A fix attempt after a gate failure.** The coder's fix path is `edit_file`; it is core, and the test must prove it is sent on attempt 2, not just attempt 1.
2. **A brownfield task that needs `grep`.** The task is solvable via `load_tool("grep")`, and a direct `grep` call without loading still runs (`ToolNode` resolves registered tools).
3. **`mode = "ask"` and `mode = "plan"`.** A hidden `delete` called directly is still asked about, or denied, by the gate. `load_tool` itself never prompts.
4. **Selection off.** The rendered system prompt and the tool list equal today's byte for byte, for coder and tester, with skills, MCP, memory and the tree all present.
5. **laya unavailable or abstaining.** Exactly the core set is sent; no exception escapes `resolve_prompt_hints`. Its existing never-raises test, `tests/decide/test_preselect_wiring.py::test_resolve_never_raises_on_a_broken_context`, still passes.

---

## Task 1: Join keys, label fields, and a permanent head-measuring script

**Files:**
- Create: `src/rudra/context/dispatch.py`
- Modify:
  - `src/rudra/subagents/runner.py` (set `INVOCATION` in `run_subagent`, `:620-…`; `log_invocation`, `:144`, adds `task_id`, `invocation`, `skills_read`, `mcp_called`)
  - `src/rudra/loop/engine.py::run_task` and `src/rudra/loop/parallel.py` (set `TASK_ID`)
  - `src/rudra/context/middleware.py` (the `prompt` record at `:224` and the `model_call` record add both keys)
  - `src/rudra/decide/log.py` (`record` and `record_label` add both keys when set)
- Create: `scripts/measure_dispatch_head.py`
- Test: `tests/context/test_dispatch_keys.py`, `tests/subagents/test_invocation_labels.py`

**Interfaces:**
- Produces:
  - `TASK_ID: ContextVar[int | None]`
  - `INVOCATION: ContextVar[str | None]`
  - `@contextmanager task_scope(task_id: int)`
  - `@contextmanager invocation_scope(invocation: str)`
  - `def current_keys() -> dict[str, object]`: returns `{"task_id": ..., "invocation": ...}`, omitting a key that is unset.
- Every record listed above carries `task_id` and `invocation` when set.

- [ ] **Step 1: Write failing tests.**
  - `test_keys_are_absent_outside_any_scope`: `current_keys() == {}`.
  - `test_nested_scopes_restore_on_exit`.
  - `test_prompt_and_subagent_done_share_the_invocation`: drive `run_subagent` with a fake model (follow the existing runner tests in `tests/subagents/`), capture the `rudra.*` records, and assert the `prompt` and `subagent_done` records have equal `invocation`, and that it equals the thread id.
  - `test_subagent_done_lists_skills_read`: a fake model that calls `read_file("/skills/active/test-driven-development/SKILL.md")` yields `skills_read == ["test-driven-development"]`.
  - `test_subagent_done_lists_mcp_called`.
- [ ] **Step 2: Run them; they fail.**
  `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q tests/context/test_dispatch_keys.py tests/subagents/test_invocation_labels.py`
- [ ] **Step 3: Implement.** Swallow every failure in the record writers (§8a: bookkeeping never ends a run).
- [ ] **Step 4: Tests pass; the full suite does not go down.**
- [ ] **Step 5: Write `scripts/measure_dispatch_head.py`.**
  - Build the real agent through `build.build_agent` with a recording `GenericFakeChatModel` subclass:
    - `bind_tools` stores `convert_to_openai_tool(t)` per tool.
    - `_generate` stores the messages.
    - Patch `build._model_for` to return it.
  - Build the context like the runner does: `get_config(tmp)`, `ensure_cache(BUNDLES, frozenset(cfg.skills.enabled))`, `resolve_sources`, `main_agent.build_backend`, `SubagentContext(... skills_sources=tuple(s.index_path for s in sources))`.
  - Print as JSON:
    - each `#`/`##` section of the system prompt with its char count
    - each tool's schema chars
    - `count_tokens_approximately` for the system message alone and with `tools=`
  - Arguments: `--role coder|tester`, and from Task 7 on, `--select on|off`.
  - Print to stdout; it is a developer instrument, not a run diagnostic.
- [ ] **Step 6: Run it on this branch for both roles.** Paste the output into the PR description, and replace §2's numbers if they differ.
- [ ] **Step 7: Commit.**
  `git add src/rudra/context/dispatch.py src/rudra/subagents/runner.py src/rudra/loop/engine.py src/rudra/loop/parallel.py src/rudra/context/middleware.py src/rudra/decide/log.py scripts/measure_dispatch_head.py tests/context/test_dispatch_keys.py tests/subagents/test_invocation_labels.py && git commit -m "feat(trace): task and invocation keys on every dispatch record (OPEN-239)"`

## Task 2: `ToolSelectionMiddleware` and `load_tool`

**Files:**
- Create: `src/rudra/middleware/tool_selection.py`
- Modify:
  - `src/rudra/subagents/spec.py` (`core_tools` field)
  - `src/rudra/subagents/registry.py` (coder/tester `core_tools`)
  - `src/rudra/subagents/build.py::_middleware_for` (append the middleware when `spec.core_tools` is set and the switch is on; until Task 7, the switch is a constructor argument defaulting off)
  - `src/rudra/permissions/rules.py:51-53` (`load_tool` into `CONTROL_PLANE_TOOLS`)
- Test: `tests/middleware/test_tool_selection.py`, `tests/subagents/test_hidden_tools_still_run.py`

**Interfaces:**
- Consumes: `current_keys()` (Task 1).
- Produces:
  - `LOAD_TOOL = "load_tool"`
  - `TOOL_LOADED_KIND = "tool_loaded"`
  - `class ToolSelectionMiddleware(AgentMiddleware)`:
    - `__init__(self, *, role: str, sent: frozenset[str], loadable: Mapping[str, BaseTool], summaries: Mapping[str, str], usage: Any = None)`
    - `wrap_model_call` / `awrap_model_call`
    - `wrap_tool_call` / `awrap_tool_call`, which only count `hidden_tool_calls`
    - attribute `tools = [<load_tool>]`
  - `def tool_definition_text(tool: BaseTool, extra_prose: str = "") -> str`

- [ ] **Step 1: Write failing tests.**
  - `test_hidden_tools_are_not_sent`: a request with coder's ten tools and `sent = {"read_file","write_file","edit_file"}`. The handler sees exactly those three plus `load_tool`.
  - `test_request_is_unchanged_when_nothing_is_hidden`: the same object comes back (`is`), as in `delegation_guard.py:72-73`.
  - `test_load_tool_adds_the_tool_from_the_next_call`: call the `load_tool` function with `"grep"`. The next request's names include `grep`.
  - `test_load_tool_returns_schema`: the result contains `grep` and the name of each of its parameters, read off `convert_to_openai_tool(grep)["function"]["parameters"]["properties"]`.
  - `test_unknown_name_is_an_error_listing_loadable_tools`: `startswith("Error: unknown tool")`, and every loadable name appears.
  - `test_direct_call_to_hidden_tool_is_counted`: `usage` per-role `hidden_tool_calls == 1`.
  - `test_tool_loaded_record_written` (Task 1 keys present).
  - `test_load_tool_is_control_plane`: `PermissionEngine(...).decide("load_tool", {"name": "grep"})` returns `allow` with source `control-plane` in `ask` mode.
- [ ] **Step 2: Integration tests,** in `tests/subagents/test_hidden_tools_still_run.py`:
  - `test_hidden_grep_called_directly_executes`: build the real coder via `build_agent` with selection on and a fake model whose first message calls `grep` without loading it. The `ToolMessage` content does not contain `"is not a valid tool"`.
  - `test_hidden_delete_is_still_gated_in_plan_mode`: with `mode = "plan"`, a direct `delete` call is denied by the gate.
- [ ] **Step 3: Run them; they fail.**
- [ ] **Step 4: Implement.**
  - The `sent` set is instance state. `build_agent` runs once per invocation (`registry.py`'s coder comment: "build_agent runs once per invocation with an empty conversation"), so each invocation gets its own instance.
  - The `load_tool` description is built in `__init__` from `summaries`, one line per loadable tool.
- [ ] **Step 5: Tests pass; the full suite does not go down.**
- [ ] **Step 6: Commit.** Message: `feat(subagents): send a per-role core tool set; load_tool fetches the rest (OPEN-239)`.

## Task 3: Prompt prose follows the sent set

**Files:**
- Modify:
  - `src/rudra/subagents/registry.py` (keep `{path_rules}` unformatted in `CODER` and `TESTER`; add `def rules_for_tool(name: str) -> str`, which returns `_DELETE_RULES` for `"delete"`, `_COMMAND_RULES` for `"execute"`, else `""`)
  - `src/rudra/subagents/build.py::_static_prompt_for` (`:323`)
  - `src/rudra/middleware/tool_selection.py` (`load_tool` appends `rules_for_tool(name)`)
- Test: `tests/test_subagents_registry.py` (existing parity tests), `tests/subagents/test_prompt_follows_sent_tools.py`

**Interfaces:**
- Consumes: Task 2's middleware.
- Produces: `rules_for_tool(name: str) -> str`. `_static_prompt_for` renders `path_rules` from the sent set.

- [ ] **Step 1: Write failing tests.**
  - `test_selection_off_prompt_is_byte_identical`: render the coder and tester system prompts with selection off. Each equals the string today's import-time `.format(path_rules=_rules_for(_WRITER_FS), ...)` produces. Copy today's rendering into the test before changing `registry.py`.
  - `test_hidden_delete_drops_its_rules`: with selection on, the coder prompt does not contain `"## DELETING FILES"`.
  - `test_loading_delete_returns_its_rules`: the `load_tool("delete")` result contains `"## DELETING FILES"`.
  - `test_tester_hidden_execute_drops_command_rules`.
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass, and the existing `tests/test_subagents_registry.py` parity tests still pass,** updated only where they assert the prompt is formatted at import.
- [ ] **Step 5: Commit.** Message: `feat(subagents): tool-tied prompt rules follow the tools actually sent (OPEN-239)`.

## Task 4: laya adds the optional tools a task needs

**Files:**
- Modify:
  - `src/rudra/decide/catalog.py` (`TOOL_NEED_SUMMARIES`, `tool_need`)
  - `src/rudra/decide/gates.py` (`extra_tools`)
  - `src/rudra/subagents/build.py` (`PromptHints` gains `tools_added: frozenset[str]`; `resolve_prompt_hints` computes it; `build_agent` passes `sent = core | tools_added` to the middleware)
- Test: `tests/decide/test_gate_tool_need.py`, `tests/decide/test_preselect_wiring.py`

**Interfaces:**
- Produces:
  - `TOOL_NEED_SUMMARIES: dict[str, str]`, one entry per tool in either role's loadable set, including the three MCP meta-tools.
  - `def tool_need(summaries: Mapping[str, str]) -> dict`: question ids `f"needs_tool:{name}"`, type `noul`, no `criteria`.
  - `TOOL_ADD_MIN = 0.75`
  - `def extra_tools(engine, task_text: str, candidates: Mapping[str, str]) -> frozenset[str]`: one `engine.decide` call, one `record(d, acted=...)` per question, never a name outside `candidates`.

- [ ] **Step 1: Check laya's per-call question limit against the installed laya-mlx.**
  - `.venv/bin/python -c "import laya_mlx; a = laya_mlx.load('convaiinnovations/laya'); ..."`: call `laya_mlx.decide(a, state, questions=..., return_details=True)` (the call `decide/backends.py:67-73` makes) with 7 `noul` questions and any state.
  - If it raises or warns about prefixes, `extra_tools` splits the candidates into chunks of `max_prefixes` (read from `a.cfg`).
  - Record which one in the PR description.
- [ ] **Step 2: Write failing tests,** using the fake-engine pattern in `tests/decide/test_gate_mcp.py`:
  - `test_confident_yes_adds_the_tool`: value 0.9, route `auto`, confidence 0.9 → `{"grep"}`.
  - `test_abstain_adds_nothing`
  - `test_unavailable_engine_adds_nothing`
  - `test_never_adds_outside_candidates`
  - `test_one_decide_call_per_dispatch` (or one per chunk, per Step 1)
  - `test_every_question_is_recorded`
  - `test_resolve_prompt_hints_carries_tools_added`, in `test_preselect_wiring.py`
  - `test_resolve_never_raises_on_a_broken_context`, extended to `tools_added == frozenset()`
- [ ] **Step 3: They fail. Step 4: Implement. Step 5: Pass; full suite.**
- [ ] **Step 6: Commit.** Message: `feat(decide): laya adds the optional tools a dispatch needs (OPEN-239)`.

## Task 5: The skills index lists only laya's pick in full

**Files:**
- Create: `src/rudra/skills/selected.py`
- Modify:
  - `src/rudra/subagents/build.py::_middleware_for` (append `SelectedSkillsMiddleware(backend=context.backend, sources=list(context.skills_sources), described=...)` when selection is on and `_skills_for` returns sources)
  - `src/rudra/subagents/build.py::_turn_blocks_for` (drop `_skills_hint_block` when selection is on)
- Test: `tests/skills/test_selected_skills.py` (create `tests/skills/` if absent), `tests/subagents/test_skills_selection_wiring.py`

**Interfaces:**
- Consumes: `PromptHints.skills` (OPEN-237 / `_resolve_skill_hint`).
- Produces:
  - `RUDRA_SKILLS_PROMPT: str`, containing the three required slots.
  - `class SelectedSkillsMiddleware(SkillsMiddleware)` with `name` → `"SkillsMiddleware"`, `__init__(self, *, backend, sources, described: frozenset[str])`, and `_format_skills_list` overridden.

- [ ] **Step 1: Write failing tests.**
  - `test_exactly_one_skills_middleware_after_replacement`: in the compiled coder agent's middleware stack, exactly one entry is named `SkillsMiddleware`, and it is a `SelectedSkillsMiddleware`. Follow `tests/middleware/test_summary_cap.py::test_the_summarizer_replaces_deepagents_own_by_name` (`:205`) and `test_the_middleware_keeps_the_replaceable_name` (`:80`).
  - `test_described_skill_is_listed_in_full`
  - `test_other_skills_are_one_names_only_line`
  - `test_abstain_lists_names_only`, matching the D3 decision.
  - `test_section_is_short`: with 9 enabled skills and none described, the section is under 700 chars.
  - `test_selection_off_skills_section_is_deepagents_default`: byte-identical to today.
  - `test_most_relevant_block_dropped_when_selection_on`
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(skills): list only laya's skill pick in full when selection is on (OPEN-239)`.

## Task 6: MCP meta-tools become loadable

**Files:**
- Modify:
  - `src/rudra/subagents/build.py` (`_mcp_tools_for` results become loadable; when `PromptHints.mcp` is set, `call_mcp_tool` joins `sent`)
  - `src/rudra/mcp/render.py::mcp_catalog_block` (one added line when selection is on)
- Test: `tests/subagents/test_mcp_selection.py`

- [ ] **Step 1: Write failing tests.**
  - `test_mcp_meta_tools_hidden_by_default`
  - `test_mcp_hint_sends_call_mcp_tool`
  - `test_catalog_block_names_load_tool_when_selection_on`
  - `test_no_mcp_config_changes_nothing`
  - `test_selection_off_mcp_unchanged`
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(mcp): MCP meta-tools are loaded on demand under selection (OPEN-239)`.

## Task 7: The switch, the selection record, counters, docs

**Files:**
- Modify:
  - `src/rudra/config/schema.py` (`AgentConfig.select_definitions: bool = False`), the config template, and `tests/test_config_schema.py`
  - `src/rudra/state/archive.py` (env dict, beside `stable_prompt_head` at `:300`)
  - `src/rudra/subagents/build.py` (read `cfg.agent.select_definitions` defensively, the way `_stable_prompt_head` does at `:493`)
  - `src/rudra/context/usage.py` (`tools_loaded`, `hidden_tool_calls` per role, written to `usage.json`)
  - `scripts/measure_dispatch_head.py` (`--select on|off`)
  - `scripts/measure_baseline.py` (`RUDRA_BASELINE_SELECT_DEFINITIONS`, copied from `stable_prompt_head_arm`: unset reads the `AgentConfig` field default, and an unknown spelling raises)
  - `CLAUDE.md` §3 (`subagents/` and `middleware/` lines) and §5a (the "standing gap" paragraph names this as the first lever on the head), plus `Documentation/16-laya.md` (what laya decides)
- Test: `tests/subagents/test_definition_selection_record.py`, `tests/state/test_archive_env.py` (or wherever the `stable_prompt_head` env test lives; find it with `grep -rn stable_prompt_head tests/`)

**Interfaces:**
- Produces: `DEFINITION_SELECTION_KIND = "definition_selection"`, written once per dispatch at build time, with the §4.9 fields.

- [ ] **Step 1: Write failing tests.**
  - `test_record_written_once_per_dispatch_with_all_fields`
  - `test_record_chars_match_what_was_sent`: `tool_schema_chars_sent` equals the JSON length of the tools the recording model saw.
  - `test_meta_env_records_select_definitions`
  - `test_usage_json_carries_tools_loaded_and_hidden_tool_calls`
  - `test_unknown_arm_spelling_raises` (measure_baseline)
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite; ruff check and format clean.**
- [ ] **Step 5: Run `scripts/measure_dispatch_head.py --role coder --select off` and `--select on`, and the same for tester.** The on/off difference is this project's offline saving. Put it in the PR description.
- [ ] **Step 6: Commit.** Message: `feat(config): [agent] select_definitions, its record, counters and docs (OPEN-239)`.

## Task 8: Live A/B on Vaayu

**Run:** in the probe project the earlier A/Bs used, configured the way a user would (`.rudra/config.toml` with `provider` vaayu; never copy this repo's `.env`). Use the base URL from `~/rudra-ab/probe/.rudra/config.toml`.

```bash
RUDRA_BASELINE_BASE_URL=<vaayu base url> RUDRA_BASELINE_SELECT_DEFINITIONS=off \
  .venv/bin/python scripts/measure_baseline.py --label open239-off --repeat 3 --rudra-bin "$PWD/.venv/bin/rudra"
RUDRA_BASELINE_BASE_URL=<vaayu base url> RUDRA_BASELINE_SELECT_DEFINITIONS=on \
  .venv/bin/python scripts/measure_baseline.py --label open239-on --repeat 3 --rudra-bin "$PWD/.venv/bin/rudra"
```

Read the full debug log and `usage.json` of every run; the evidence summary drops decision rows.

| Measure | Where | Proposed pass line (owner may change) |
|---|---|---|
| Coder and tester first-call `input_tokens` | `model_call` | on is lower than off by ≥ 2,000 |
| `tool_schema_chars_sent` / `skills_section_chars` | `definition_selection` | match Task 7 Step 5 |
| `tools_loaded`, `hidden_tool_calls` | `usage.json` | ≤ 1 per run on the seed project |
| Task outcomes: `done`, `attempts`, `files_touched` | `ledger.json` | no worse than off |
| `roles.coder.seconds` and `roles.tester.seconds`, `run.wall_seconds` | `usage.json` | report; no pass line (variance is high) |
| `meta.json` `env.select_definitions` | `meta.json` | true on on-runs, false on off-runs |

Then: record the numbers in `TODO.md`'s OPEN-239 row and ask the owner for D4. If the owner flips the default, make that a one-line commit with its own test update.

## Not in scope

- Selection for the planner (it already gets one tool set per stage, `agent/planner_agent.py::_tools_for_stage`) and for the reviewer.
- Lowering `TOOL_ADD_MIN` below 0.75. That needs a trained, calibrated laya (OPEN-241 Task 9).
- Skipping whole Vaayu calls: that is OPEN-240.
- OPEN-257 (laya clips an over-long state and the gate still acts; OPEN-238 made the clip visible in the `decision` record). This project's state is the same dispatch prompt `mcp_hint` and `skill_topk` already pass, so it inherits that risk and does not widen it.

## Closing the row

Delete OPEN-239 from `TODO.md` in the same commit as the last code change once Task 8's numbers are recorded and the owner has decided D4. Update the *Fix next* queue in the same edit (CLAUDE.md §2.1, §2.6).
