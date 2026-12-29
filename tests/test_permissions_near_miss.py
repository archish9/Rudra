"""An allow rule that misses only because of quoting is reported (OPEN-249).

The owner's option 1: a near-miss notice that changes no decision. When the
allow step finds no rule, each `execute:` allow rule is tried against every
segment's unquoted reading, with the permissive branch's own matcher and its
own refusals. A hit travels out of the pure engine on `Decision.near_miss`,
is written to `permissions.jsonl` under `near_miss` and to the debug log as a
`permission_near_miss` record, and is shown to the USER in `rudra audit`, the
`ask`-mode approval prompt and `rudra verify`'s denied stage. No model is
ever told.

The example is the OPEN-249 replay's: a project under a path holding an
apostrophe, whose own mypy is allowed by a rule with the path typed bare.
"""

from __future__ import annotations

import pytest

from rudra.permissions.rules import PermissionEngine

MYPY = "/home/you/Jo's apps/todo/.venv/bin/mypy"
BARE_RULE = "execute:/home/you/Jo's apps/todo/.venv/bin/mypy .*"
# shlex.join([MYPY, "."]) -- the spelling shell/runner.py:168 asks about and
# logs. Written out by hand so the test does not derive it with shlex.
RUDRAS_SPELLING = "'/home/you/Jo'\"'\"'s apps/todo/.venv/bin/mypy' ."
QUOTED_RULE = "execute:'/home/you/Jo'\"'\"'s apps/todo/.venv/bin/mypy' .*"


def _engine(tmp_path, *, mode="auto", allow=(BARE_RULE,), deny=(), **kwargs):
    return PermissionEngine(
        mode=mode, allow=allow, deny=deny, floor_disable=(), project_root=tmp_path, **kwargs
    )


# -- the engine: what is a near miss ------------------------------------------


def test_a_bare_rule_and_rudras_spelling_is_still_denied_and_names_the_rule(tmp_path):
    decision = _engine(tmp_path).decide("execute", {"command": RUDRAS_SPELLING})

    assert decision.effect == "deny"
    assert decision.rule == "<auto:shell-not-opted-in>"
    assert decision.source == "auto-shell"
    assert decision.near_miss == BARE_RULE


def test_ask_mode_still_asks_and_carries_the_near_miss(tmp_path):
    decision = _engine(tmp_path, mode="ask").decide("execute", {"command": RUDRAS_SPELLING})

    assert (decision.effect, decision.rule, decision.source) == ("ask", None, "mode-default")
    assert decision.near_miss == BARE_RULE


def test_a_matching_rule_gives_no_near_miss(tmp_path):
    decision = _engine(tmp_path, allow=(QUOTED_RULE,)).decide(
        "execute", {"command": RUDRAS_SPELLING}
    )

    assert (decision.effect, decision.rule) == ("allow", QUOTED_RULE)
    assert decision.near_miss is None


def test_an_unrelated_rule_gives_no_near_miss(tmp_path):
    decision = _engine(tmp_path, allow=("execute:pytest*",)).decide(
        "execute", {"command": RUDRAS_SPELLING}
    )

    assert decision.effect == "deny"
    assert decision.near_miss is None


def test_a_chained_command_whose_tail_no_rule_covers_gives_no_near_miss(tmp_path):
    # The permissive branch refuses a chain unless every segment matches;
    # the near miss mirrors it, so `echo hi` defeats it.
    command = f"{RUDRAS_SPELLING} && echo hi"

    decision = _engine(tmp_path).decide("execute", {"command": command})

    assert decision.effect == "deny"
    assert decision.near_miss is None


def test_a_chain_every_segment_of_which_nearly_matches_is_a_near_miss(tmp_path):
    command = f"{RUDRAS_SPELLING} ; {RUDRAS_SPELLING}"

    decision = _engine(tmp_path).decide("execute", {"command": command})

    assert decision.effect == "deny"
    assert decision.near_miss == BARE_RULE


def test_a_substituted_command_gives_no_near_miss(tmp_path):
    command = f"{RUDRAS_SPELLING} $(echo x)"

    decision = _engine(tmp_path).decide("execute", {"command": command})

    assert decision.effect == "deny"
    assert decision.near_miss is None


def test_a_segment_shlex_cannot_split_gives_no_near_miss(tmp_path):
    # The trailing quote never closes, so the segment has no unquoted
    # reading. As written it still starts like Rudra's spelling.
    command = f"{RUDRAS_SPELLING} 'oops"

    decision = _engine(tmp_path).decide("execute", {"command": command})

    assert decision.effect == "deny"
    assert decision.near_miss is None


def test_a_users_deny_rule_returns_before_any_near_miss_is_looked_for(tmp_path):
    decision = _engine(tmp_path, mode="ask", deny=("execute:*mypy*",)).decide(
        "execute", {"command": RUDRAS_SPELLING}
    )

    assert (decision.effect, decision.source) == ("deny", "deny")
    assert decision.near_miss is None


def test_the_bare_rule_still_allows_its_own_unquoted_text_and_reports_nothing(tmp_path):
    # Failure 3 of the write-up, left as it is by the owner's decision: the
    # rule matches the shell's reading of its own text as written, so the
    # allow step finds it and no near miss is looked for. Option 1 does NOT
    # report this case when it happens.
    unquoted = f"{MYPY} ."

    decision = _engine(tmp_path).decide("execute", {"command": unquoted})

    assert (decision.effect, decision.rule, decision.source) == ("allow", BARE_RULE, "allow")
    assert decision.near_miss is None


# -- every effect in the write-up's Part 2 table is unchanged ----------------
#
# HOW-IT-FAILS.md, "Fix options": the rule the user means is "allow
# <p> -m pytest, plus any arguments", <p> a path holding a space. The two
# `today` columns are the engine's decision before OPEN-249 and must not
# move; the third is option 1's report. Hand-copied from the table.

_P = "/srv/tools/my apps/python"
_QUOTED = "'/srv/tools/my apps/python' -m pytest*"
_BARE = "/srv/tools/my apps/python -m pytest*"

PART_2 = [
    # (label, command, quoted rule, bare rule, near miss on the bare rule)
    ("Rudra's own spelling", "'/srv/tools/my apps/python' -m pytest -q", "allow", "deny", True),
    ("agent: double quotes", '"/srv/tools/my apps/python" -m pytest', "deny", "deny", True),
    ("agent: backslash-space", "/srv/tools/my\\ apps/python -m pytest", "deny", "deny", True),
    ("UNQUOTED: runs <p>/my", "/srv/tools/my apps/python -m pytest", "deny", "allow", False),
    (
        "quoted split: runs <p>/my",
        "'/srv/tools/my' 'apps/python' -m pytest",
        "deny",
        "deny",
        True,
    ),
    (
        "chained: && rm -rf ~",
        "'/srv/tools/my apps/python' -m pytest && rm -rf ~",
        "deny",
        "deny",
        False,
    ),
    (
        "redirect: > ~/.bashrc",
        "'/srv/tools/my apps/python' -m pytest > /home/you/.bashrc",
        "allow",
        "deny",
        True,
    ),
    (
        "substitution: $(rm -rf ~)",
        "'/srv/tools/my apps/python' -m pytest $(rm -rf ~)",
        "deny",
        "deny",
        False,
    ),
]


@pytest.mark.parametrize(
    ("command", "quoted", "bare", "near"),
    [row[1:] for row in PART_2],
    ids=[row[0] for row in PART_2],
)
def test_every_effect_in_the_part_2_table_is_unchanged(tmp_path, command, quoted, bare, near):
    quoted_decision = _engine(tmp_path, allow=(f"execute:{_QUOTED}",)).decide(
        "execute", {"command": command}
    )
    bare_decision = _engine(tmp_path, allow=(f"execute:{_BARE}",)).decide(
        "execute", {"command": command}
    )

    assert quoted_decision.effect == quoted
    assert bare_decision.effect == bare
    assert bare_decision.near_miss == (f"execute:{_BARE}" if near else None)


# -- the record: permissions.jsonl and the debug log --------------------------


def _audit_lines(path):
    import json

    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_the_audit_line_carries_the_rule_that_missed(tmp_path):
    from rudra.permissions.audit import AuditLog

    decision = _engine(tmp_path).decide("execute", {"command": RUDRAS_SPELLING})
    AuditLog(tmp_path / "audit.jsonl").record(
        "execute", RUDRAS_SPELLING, decision, mode="auto", outcome="deny"
    )

    (entry,) = _audit_lines(tmp_path / "audit.jsonl")
    assert entry["near_miss"] == BARE_RULE
    # The rest of the line is the one it was: the mode default's rule.
    assert (entry["rule"], entry["source"], entry["arg"]) == (
        "<auto:shell-not-opted-in>",
        "auto-shell",
        RUDRAS_SPELLING,
    )


def test_an_audit_line_without_a_near_miss_has_no_key(tmp_path):
    from rudra.permissions.audit import AuditLog

    decision = _engine(tmp_path, allow=()).decide("execute", {"command": RUDRAS_SPELLING})
    AuditLog(tmp_path / "audit.jsonl").record(
        "execute", RUDRAS_SPELLING, decision, mode="auto", outcome="deny"
    )

    (entry,) = _audit_lines(tmp_path / "audit.jsonl")
    assert "near_miss" not in entry


def _debug_records(tmp_path, decisions):
    import json

    from rudra.permissions.audit import AuditLog
    from rudra.trace.debug import configure_debug_logging, detach_debug_logging

    path = tmp_path / "debug.jsonl"
    handler = configure_debug_logging(path, enabled=True)
    try:
        audit = AuditLog(tmp_path / "audit.jsonl")
        for decision, outcome in decisions:
            audit.record("execute", RUDRAS_SPELLING, decision, mode="auto", outcome=outcome)
    finally:
        detach_debug_logging(handler)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_the_debug_log_gets_a_permission_near_miss_record(tmp_path):
    from rudra.permissions.audit import PERMISSION_NEAR_MISS_KIND

    decision = _engine(tmp_path).decide("execute", {"command": RUDRAS_SPELLING})

    records = _debug_records(tmp_path, [(decision, "deny")])

    assert PERMISSION_NEAR_MISS_KIND == "permission_near_miss"
    (record,) = [r for r in records if r.get("kind") == "permission_near_miss"]
    assert record["near_miss"] == BARE_RULE
    assert record["arg"] == RUDRAS_SPELLING
    assert (record["tool"], record["decision"], record["mode"]) == ("execute", "deny", "auto")
    assert record["rule"] == "<auto:shell-not-opted-in>"


def test_no_debug_record_without_a_near_miss(tmp_path):
    decision = _engine(tmp_path, allow=()).decide("execute", {"command": RUDRAS_SPELLING})

    records = _debug_records(tmp_path, [(decision, "deny")])

    assert [r for r in records if r.get("kind") == "permission_near_miss"] == []


# -- Rudra's own commands: shell/runner.py ------------------------------------


class _Gate:
    """A real engine and a real audit log; only the prompt is scripted."""

    def __init__(self, tmp_path, mode="auto", answer="reject", allow=(BARE_RULE,)):
        from rudra.permissions.audit import AuditLog

        self.engine = _engine(tmp_path, mode=mode, allow=allow)
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.mode = mode
        self.answer = answer

    def prompt(self, requests, console):
        return [{"type": self.answer} for _ in requests]


def _run(tmp_path, gate):
    from rich.console import Console

    from rudra.shell.runner import run_gated

    return run_gated([MYPY, "."], cwd=tmp_path, gate=gate, console=Console(quiet=True), timeout=5)


def test_a_denied_command_carries_the_near_miss_and_its_reason_is_unchanged(tmp_path):
    from rudra.permissions.near_miss import NearMiss

    result = _run(tmp_path, _Gate(tmp_path))

    assert result.denied
    assert result.command == RUDRAS_SPELLING
    # What every caller reads, and what reaches a model, is the rule alone.
    assert result.denial_reason == "<auto:shell-not-opted-in>"
    assert result.near_miss == NearMiss(rule=BARE_RULE, command=RUDRAS_SPELLING)
    (entry,) = _audit_lines(tmp_path / "audit.jsonl")
    assert entry["near_miss"] == BARE_RULE


def test_a_command_the_user_rejected_carries_the_near_miss(tmp_path):
    from rudra.permissions.near_miss import NearMiss

    result = _run(tmp_path, _Gate(tmp_path, mode="ask", answer="reject"))

    assert result.denied
    assert result.denial_reason == "the user rejected this command"
    assert result.near_miss == NearMiss(rule=BARE_RULE, command=RUDRAS_SPELLING)


# -- what the user sees ------------------------------------------------------
#
# Every recorded field is shown whole on one line (OPEN-246), so the lines are
# compared exactly.

NOTICE = (
    "allow rule not matched: execute:/home/you/Jo's apps/todo/.venv/bin/mypy .*",
    "write the rule this way if this is the command you meant: "
    "'/home/you/Jo'\"'\"'s apps/todo/.venv/bin/mypy' .",
)


def _stripped_lines(text):
    return [line.strip() for line in text.splitlines()]


# The ask-mode approval prompt (permissions/approval.py). Rudra's own commands
# reach it through Gate.prompt and an agent's through the interrupt loop; both
# call decide_action_requests.


def _ask(tmp_path, keys, *, allow=(BARE_RULE,)):
    from rich.console import Console

    from rudra.permissions.approval import decide_action_requests
    from rudra.permissions.audit import AuditLog
    from rudra.permissions.grants import SessionGrants

    remaining = list(keys)
    out = tmp_path / f"prompt-{len(allow)}.txt"
    log = tmp_path / f"audit-{len(allow)}.jsonl"
    with out.open("w", encoding="utf-8") as handle:
        decisions = decide_action_requests(
            [{"name": "execute", "args": {"command": RUDRAS_SPELLING}, "description": "d"}],
            engine=_engine(tmp_path, mode="ask", allow=allow),
            grants=SessionGrants(),
            audit=AuditLog(log),
            # Narrower than the command, so a wrapped line would show here.
            console=Console(file=handle, width=60),
            project_root=tmp_path,
            mode="ask",
            reader=lambda: remaining.pop(0),
        )
    return decisions, out.read_text(encoding="utf-8"), _audit_lines(log)


def test_the_approval_prompt_shows_the_notice_whole(tmp_path):
    _, output, _ = _ask(tmp_path, ["r"])

    lines = _stripped_lines(output)
    assert NOTICE[0] in lines
    assert NOTICE[1] in lines


def test_the_approval_prompt_without_a_near_miss_shows_no_notice(tmp_path):
    _, output, _ = _ask(tmp_path, ["r"], allow=())

    assert "allow rule not matched" not in output
    assert "if this is the command you meant" not in output


@pytest.mark.parametrize("key", ["r", "a"])
def test_the_answer_is_recorded_with_the_near_miss(tmp_path, key):
    _, _, entries = _ask(tmp_path, [key])

    (entry,) = entries
    assert entry["decision"] == {"r": "reject", "a": "approve"}[key]
    assert entry["near_miss"] == BARE_RULE


def test_what_a_rejection_tells_the_agent_is_unchanged(tmp_path):
    with_rule, _, _ = _ask(tmp_path, ["r"])
    without, _, _ = _ask(tmp_path, ["r"], allow=())

    assert with_rule == without


# -- the agent is never told ---------------------------------------------------


def _agent_told(tmp_path, allow):
    from types import SimpleNamespace

    from rudra.permissions.audit import AuditLog
    from rudra.permissions.middleware import RudraPermissionMiddleware

    log = tmp_path / f"agent-{len(allow)}.jsonl"
    middleware = RudraPermissionMiddleware(_engine(tmp_path, allow=allow), AuditLog(log), "auto")
    request = SimpleNamespace(
        tool_call={"name": "execute", "args": {"command": RUDRAS_SPELLING}, "id": "c1"},
        tool=object(),
    )
    return middleware._check(request), _audit_lines(log)


def test_the_agents_refusal_is_word_for_word_what_it_was(tmp_path):
    told, entries = _agent_told(tmp_path, (BARE_RULE,))
    told_without, _ = _agent_told(tmp_path, ())

    assert told.content == told_without.content
    assert told.content.startswith(
        "Permission denied: running commands is disabled in unattended ('auto') mode"
    )
    assert "Jo's apps" not in told.content
    # ...while the line the middleware records names the rule.
    (entry,) = entries
    assert entry["near_miss"] == BARE_RULE


def test_the_blocker_a_task_note_quotes_is_unchanged(tmp_path):
    # loop/engine.py sets task.note from _blocker_text on an escalation, and
    # a note is quoted to the planner and kept in long-term memory.
    from dataclasses import replace

    from rudra.loop.engine import _blocker_text
    from rudra.permissions.near_miss import NearMiss
    from rudra.verify.result import DENIED, StageResult, VerifyReport

    stage = StageResult(
        name="typecheck",
        outcome=DENIED,
        blocking=True,
        escalate=True,
        command=(MYPY, "."),
        detail="<auto:shell-not-opted-in>",
        near_miss=NearMiss(BARE_RULE, RUDRAS_SPELLING),
    )
    told = _blocker_text(VerifyReport.from_stages([stage]), tmp_path)
    told_without = _blocker_text(
        VerifyReport.from_stages([replace(stage, near_miss=None)]), tmp_path
    )

    assert told == told_without == "typecheck failed: <auto:shell-not-opted-in>"


def _tests_run(tmp_path, allow):
    from rich.console import Console

    from rudra.config.loader import build_config
    from rudra.testing.runner import run_tests

    return run_tests(
        tmp_path,
        gate=_Gate(tmp_path, allow=allow),
        console=Console(quiet=True),
        cfg=build_config(tmp_path),
        _command_override=[MYPY, "."],
    )


def test_what_run_tests_tells_the_agent_is_unchanged(tmp_path):
    from rudra.permissions.near_miss import NearMiss
    from rudra.tools.testing_tools import summarise

    with_rule = _tests_run(tmp_path, (BARE_RULE,))
    without = _tests_run(tmp_path, ())

    assert with_rule.near_miss == NearMiss(BARE_RULE, RUDRAS_SPELLING)
    assert without.near_miss is None
    assert summarise(with_rule) == summarise(without)


def test_the_test_stage_carries_the_near_miss_beside_an_unchanged_detail(tmp_path):
    from rich.console import Console

    from rudra.config.loader import build_config
    from rudra.permissions.near_miss import NearMiss
    from rudra.verify.pipeline import test_stage as run_test_stage

    stage = run_test_stage(
        tmp_path,
        gate=_Gate(tmp_path),
        console=Console(quiet=True),
        cfg=build_config(tmp_path),
        _override=[MYPY, "."],
    )

    assert stage.outcome == "denied"
    assert stage.detail == "<auto:shell-not-opted-in>"
    assert stage.near_miss == NearMiss(BARE_RULE, RUDRAS_SPELLING)


# `rudra verify` on the OPEN-249 replay's project: <tmp>/Jo's apps/todo, its
# own .venv mypy and python, and an allow rule for each with the path bare.


def _replay_project(tmp_path, monkeypatch):
    # The developer's own user-global config must not add rules.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    # Resolved: on macOS the temp dir is a symlink and Rudra logs the target.
    project = tmp_path.resolve() / "Jo's apps" / "todo"
    binaries = project / ".venv" / "bin"
    binaries.mkdir(parents=True)
    for name in ("python", "pytest", "mypy"):
        (binaries / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (binaries / name).chmod(0o755)
    (project / "pyproject.toml").write_text(
        "[project]\nname = 'todo'\ndependencies = ['pytest']\n", encoding="utf-8"
    )
    (project / "todo.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    mypy_rule = f"execute:{binaries}/mypy .*"
    pytest_rule = f"execute:{binaries}/python -m pytest*"
    (project / ".rudra").mkdir()
    (project / ".rudra" / "config.toml").write_text(
        f'[permissions]\nmode = "auto"\nallow = [\n  "{mypy_rule}",\n  "{pytest_rule}",\n]\n',
        encoding="utf-8",
    )
    # Rudra's spelling, by hand: the apostrophe closes the quote, is quoted
    # on its own in double quotes, and the quote reopens.
    head, tail = str(binaries).split("'")
    spelled = f"'{head}'\"'\"'{tail}/mypy' ."
    return project, mypy_rule, spelled


def test_rudra_verify_shows_the_notice_under_the_denied_stage(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from rudra.cli import app

    project, mypy_rule, spelled = _replay_project(tmp_path, monkeypatch)

    result = CliRunner().invoke(app, ["verify", "--all", "-d", str(project)])

    assert result.exit_code == 2
    lines = _stripped_lines(result.output)
    assert f"allow rule not matched: {mypy_rule}" in lines
    assert f"write the rule this way if this is the command you meant: {spelled}" in lines
    # The replay's section 1b: the logged line names the user's rule.
    log = project / ".rudra" / "run" / "logs" / "permissions.jsonl"
    (typecheck,) = [entry for entry in _audit_lines(log) if entry["arg"] == spelled]
    assert typecheck["near_miss"] == mypy_rule
    assert typecheck["rule"] == "<auto:shell-not-opted-in>"


def test_rudra_verify_json_keeps_the_detail_and_adds_the_near_miss(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from rudra.cli import app

    project, mypy_rule, spelled = _replay_project(tmp_path, monkeypatch)

    result = CliRunner().invoke(app, ["verify", "--all", "--json", "-d", str(project)])

    stages = {stage["name"]: stage for stage in json.loads(result.output)["stages"]}
    assert stages["typecheck"]["detail"] == "<auto:shell-not-opted-in>"
    assert stages["typecheck"]["near_miss"] == {"rule": mypy_rule, "command": spelled}


def test_a_denied_stage_without_a_near_miss_shows_no_notice(tmp_path):
    from rich.console import Console

    from rudra.verify.report import render
    from rudra.verify.result import DENIED, StageResult, VerifyReport

    stage = StageResult(
        name="typecheck",
        outcome=DENIED,
        blocking=True,
        escalate=True,
        command=(MYPY, "."),
        detail="<auto:shell-not-opted-in>",
    )
    out = tmp_path / "verify.txt"
    with out.open("w", encoding="utf-8") as handle:
        render(VerifyReport.from_stages([stage]), Console(file=handle, width=200))

    assert "allow rule not matched" not in out.read_text(encoding="utf-8")


# `rudra audit` (permissions/audit_report.py, cli.py::audit_command).


def _audit_entry(decision, *, near_miss=BARE_RULE, source="auto-shell", arg=RUDRAS_SPELLING):
    import json

    entry = {
        "ts": "2026-12-29T13:03:00.000000Z",
        "tool": "execute",
        "arg": arg,
        "rule": "<auto:shell-not-opted-in>" if source == "auto-shell" else None,
        "mode": "auto" if source == "auto-shell" else "ask",
        "decision": decision,
        "source": source,
        "run": "r1",
    }
    if near_miss is not None:
        entry["near_miss"] = near_miss
    return json.dumps(entry)


def _rendered(tmp_path, lines):
    import io

    from rich.console import Console

    from rudra.permissions.audit_report import read_records, render_run

    path = tmp_path / "permissions.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    records, _ = read_records(path)
    console = Console(file=io.StringIO(), width=1000, color_system=None)
    for line in render_run("r1", records):
        console.print(line, emoji=False)
    return console.file.getvalue().splitlines(), records


def test_read_records_reads_the_near_miss(tmp_path):
    _, records = _rendered(tmp_path, [_audit_entry("deny"), _audit_entry("deny", near_miss=None)])

    assert [record.near_miss for record in records] == [BARE_RULE, None]


def test_the_notice_follows_the_blocked_row_it_belongs_to(tmp_path):
    other = "'/srv/x y/ruff' check ."
    lines, _ = _rendered(
        tmp_path,
        [_audit_entry("deny"), _audit_entry("deny", near_miss=None, arg=other)],
    )

    (row,) = [i for i, line in enumerate(lines) if RUDRAS_SPELLING in line and "blocked:" in line]
    assert "blocked: --auto runs no commands without --allow-shell" in lines[row]
    assert [line.strip() for line in lines[row + 1 : row + 3]] == list(NOTICE)
    # The notice is indented under the row, not a row of its own.
    assert lines[row + 1].startswith("         allow rule")
    # The other row has none.
    (other_row,) = [i for i, line in enumerate(lines) if other in line]
    assert all("allow rule not matched" not in line for line in lines[other_row + 1 :])


def test_the_notice_follows_a_rejected_row(tmp_path):
    lines, _ = _rendered(tmp_path, [_audit_entry("reject", source="prompt")])

    (row,) = [i for i, line in enumerate(lines) if "  execute  " in line]
    assert RUDRAS_SPELLING in lines[row]
    assert lines[row - 1].startswith("You rejected (1)")
    assert [line.strip() for line in lines[row + 1 : row + 3]] == list(NOTICE)


def test_recorded_text_in_the_notice_is_never_markup(tmp_path):
    # A rule is the user's text, and the command can be a model's: neither
    # may be parsed as markup, become an emoji, or carry a raw escape.
    rule = "execute:/x/[bold]y[/bold] :100: \x1b[2J*"
    lines, _ = _rendered(tmp_path, [_audit_entry("deny", near_miss=rule)])

    (notice,) = [line for line in lines if "allow rule not matched" in line]
    assert notice.strip() == "allow rule not matched: execute:/x/[bold]y[/bold] :100: \\x1b[2J*"


def test_rudra_audit_prints_the_notice_whole(tmp_path):
    from typer.testing import CliRunner

    from rudra.cli import app

    logs = tmp_path / ".rudra" / "run" / "logs"
    logs.mkdir(parents=True)
    # Longer than CliRunner's 80-column console, so a wrap would show.
    long_rule = f"execute:/home/you/Jo's apps/{'deep/' * 20}.venv/bin/mypy .*"
    (logs / "permissions.jsonl").write_text(
        _audit_entry("deny", near_miss=long_rule) + "\n", encoding="utf-8"
    )

    result = CliRunner().invoke(app, ["audit", "--all", "--project-dir", str(tmp_path)])

    assert result.exit_code == 0
    lines = _stripped_lines(result.output)
    assert f"allow rule not matched: {long_rule}" in lines
    assert NOTICE[1] in lines
