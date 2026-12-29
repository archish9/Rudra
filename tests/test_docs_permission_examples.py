"""OPEN-143: the permission rules the docs print must allow what the gate runs.

`Documentation/06-troubleshooting.md` offered `allow = ["execute:pytest*"]` as
the narrow alternative to `--allow-shell` for `run_tests`, and it matched no
command the gate has ever run: the gate asks about an ABSOLUTE argv
(`stacks/detect.py::_python_test_command`) and a permissive rule is matched
against the command as written (`permissions/rules.py::_execute_matches`), so
`pytest*` could only match a command starting with the bare word.

Naming the venv's command was not enough either, which re-verifying the plan
found: under `--auto` without shell Rudra's own `.venv` build is denied, so the
tests run under the machine's interpreter, and the type-check -- Rudra's own
interpreter -- stops the run before they are reached. So this reads the
section's TOML block and puts the resolver's real commands, with a venv and
without one, through the real engine. It fails if the docs drift from the code
again -- A4.1's lesson (`test_docs_match_cli.py`): prose is checked by whoever
happens to read it.
"""

from __future__ import annotations

import ast
import json
import re
import shlex
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest
from rich.console import Console

import rudra.permissions as permissions_package
from rudra.permissions.audit import AuditLog
from rudra.permissions.rules import WRAPPED_EXECUTE_TOOLS, PermissionEngine, gated_arg
from rudra.shell.runner import run_gated
from rudra.stacks.detect import PROFILES, resolve_test_command, resolve_typecheck_command

REPO = Path(__file__).resolve().parent.parent
TROUBLESHOOTING = REPO / "Documentation" / "06-troubleshooting.md"
HEADING = '### `run_tests` says "Running tests was not permitted"'
# The section's example paths, replaced by real ones before the engine sees them.
PROJECT_PLACEHOLDER = "/home/you/todo"
PROJECT_PYTHON_PLACEHOLDER = f"{PROJECT_PLACEHOLDER}/.venv/bin/python"
RUDRA_PLACEHOLDER = "/home/you/.local/share/pipx/venvs/rudra/bin/python"
# The section's example of a path the log has to quote (OPEN-219).
QUOTED_PROJECT_PLACEHOLDER = "/home/you/Jo's apps/todo"
PYTHON = next(profile for profile in PROFILES if profile.name == "python")
# A body string's text as it stands in JSON or in a TOML "..." string.
_STRING_BODY = r'((?:[^"\\]|\\.)*)'


def _section() -> str:
    text = TROUBLESHOOTING.read_text(encoding="utf-8")
    return text.split(HEADING, 1)[1].split("\n### ", 1)[0]


def _documented_allow_rules() -> list[str]:
    rules: list[str] = []
    for block in re.findall(r"```toml\n(.*?)```", _section(), flags=re.S):
        rules += tomllib.loads(block).get("permissions", {}).get("allow", [])
    return rules


def _project(root: Path, *, venv: bool) -> Path:
    """A Python project declaring pytest, with or without a venv holding it."""
    project = root / "todo"
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text(
        "[project]\nname = 'todo'\ndependencies = ['pytest']\n", encoding="utf-8"
    )
    if venv:
        binaries = project / ".venv" / "bin"
        binaries.mkdir(parents=True)
        for name in ("python", "pytest"):
            (binaries / name).write_text("#!/bin/sh\n", encoding="utf-8")
            (binaries / name).chmod(0o755)
    return project


def _test_command(project: Path) -> str:
    """What the gate's test stage, and `run_tests`, ask the engine about."""
    argv = resolve_test_command(project, PYTHON)
    assert argv is not None
    return shlex.join(argv)


def _typecheck_command(project: Path) -> str:
    argv = resolve_typecheck_command(project, PYTHON).argv
    assert argv is not None
    return shlex.join(argv)


def _allows(project: Path, rules: list[str] | tuple[str, ...], command: str) -> bool:
    engine = PermissionEngine(
        mode="auto", allow=tuple(rules), deny=(), floor_disable=(), project_root=project
    )
    return engine.decide("execute", {"command": command}).effect == "allow"


class _RefusingGate:
    """`--auto` without shell: a real engine that refuses every command, and a
    real audit log. Only the prompt is absent, and a refusal never asks."""

    mode = "auto"

    def __init__(self, root: Path) -> None:
        self.engine = PermissionEngine(
            mode=self.mode, allow=(), deny=(), floor_disable=(), project_root=root
        )
        self.audit = AuditLog(root / "permissions.jsonl")

    def prompt(self, requests, console):
        raise AssertionError("a refusal under --auto never prompts")


def _logged_line(root: Path, argv: Sequence[str]) -> str:
    """The line `permissions.jsonl` gets when the gate refuses `argv`, as written.

    Through `shell/runner.py::run_gated`, the one place a command is spelled,
    so a test reads the spelling a user copies rather than restating it."""
    gate = _RefusingGate(root)
    result = run_gated(argv, cwd=root, gate=gate, console=Console(quiet=True), timeout=5)
    assert result.denied, result
    return gate.audit.path.read_text(encoding="utf-8").splitlines()[-1]


def _logged(root: Path, argv: Sequence[str]) -> str:
    """The command the gate was asked about, as `permissions.jsonl` records it."""
    return json.loads(_logged_line(root, argv))["arg"]


def _raw_arg(line: str) -> str:
    """A JSON line's `arg` exactly as it stands in the text, escapes and all."""
    match = re.search(rf'"arg": "{_STRING_BODY}"', line)
    assert match is not None, line
    return match.group(1)


def _pasted(body: str) -> str:
    """`execute:<body>*` written into a TOML "..." string and read back."""
    return tomllib.loads(f'rule = "execute:{body}*"')["rule"]


def _as_copied(rules: list[str], root: Path, paths: dict[str, str]) -> list[str]:
    """The section's rules with each placeholder path replaced by a real one
    SPELLED AS permissions.jsonl SPELLS IT, which is what a user who copies
    from the log gets. The bare path is not (OPEN-219): `shlex.join` quotes
    a path holding a space, a quote or a backslash."""
    spelled = {placeholder: _logged(root, (real,)) for placeholder, real in paths.items()}
    for placeholder, logged in spelled.items():
        rules = [rule.replace(placeholder, logged) for rule in rules]
    return rules


def test_the_section_documents_allow_rules_and_where_to_copy_them_from():
    rules = _documented_allow_rules()
    assert rules, "the section's TOML block lost its allow list"
    # A wildcard at the head of a permissive rule allows arbitrary commands.
    assert not [rule for rule in rules if rule.partition(":")[2].startswith("*")], rules
    # verify.log has no test stage when the type-check escalated first, which
    # is this section's case; the audit log records every refused command.
    assert "permissions.jsonl" in _section()


# Where the project lives and where Rudra is installed. Paths needing no quotes,
# then the OPEN-219 shapes, which shlex.join wraps in single quotes: a space and
# an apostrophe (this repo's own checkout is under `God's-Stack`), and Windows,
# whose every path holds a backslash.
_INSTALLS = {
    "plain": ("plain", "/opt/rudra/bin/python"),
    "space-and-apostrophe": ("Jo's apps", "/opt/Jo's tools/rudra/bin/python"),
    "windows-path": ("plain", r"C:\Program Files\Rudra\python.exe"),
}


@pytest.mark.parametrize("install", sorted(_INSTALLS))
def test_with_a_venv_the_documented_rules_allow_the_tests_and_the_type_check(
    tmp_path, monkeypatch, install
):
    folder, rudra_python = _INSTALLS[install]
    # Rudra's type-check runs under its own interpreter (stacks/detect.py::_bundled).
    monkeypatch.setattr(sys, "executable", rudra_python)
    project = _project(tmp_path / folder, venv=True)
    # The example's own paths need no quotes, so its rules are log lines copied.
    for placeholder in (PROJECT_PYTHON_PLACEHOLDER, RUDRA_PLACEHOLDER):
        assert _logged(tmp_path, (placeholder,)) == placeholder
    rules = _as_copied(
        _documented_allow_rules(),
        tmp_path,
        {
            PROJECT_PYTHON_PLACEHOLDER: str(project / ".venv" / "bin" / "python"),
            RUDRA_PLACEHOLDER: rudra_python,
        },
    )

    for argv in (
        resolve_test_command(project, PYTHON),
        resolve_typecheck_command(project, PYTHON).argv,
    ):
        assert argv is not None
        command = _logged(tmp_path, argv)
        assert _allows(project, rules, command), (command, rules)


def test_without_a_venv_the_tests_run_under_another_interpreter(tmp_path):
    """Rudra's own `.venv` build is a command, denied under `--auto` without
    shell (run E1), so the section must say so: its test rule names `.venv`."""
    project = _project(tmp_path, venv=False)
    python = str(project / ".venv" / "bin" / "python")
    rules = _as_copied(_documented_allow_rules(), tmp_path, {PROJECT_PYTHON_PLACEHOLDER: python})
    command = _test_command(project)

    assert not command.startswith(str(project / ".venv")), command
    assert not _allows(project, rules, command), (command, rules)
    assert "-m venv .venv" in _section()


def test_the_recipe_allows_each_refused_command_and_nothing_chained_after_it(tmp_path):
    """`execute:` + the `arg` permissions.jsonl recorded + `*`, as the section says."""
    with_venv = _project(tmp_path / "a", venv=True)
    without = _project(tmp_path / "b", venv=False)

    for project, command in (
        (with_venv, _test_command(with_venv)),
        (without, _test_command(without)),
        (without, _typecheck_command(without)),
    ):
        rule = (f"execute:{command}*",)
        assert _allows(project, rule, command), command
        assert not _allows(project, rule, f"{command} && rm -rf ~"), command


@pytest.mark.parametrize("venv", [True, False], ids=["venv", "no-venv"])
def test_the_old_advice_really_did_match_nothing(tmp_path, venv):
    """Why the section changed, pinned: `execute:pytest*` is refused for the
    gate's test command either way, so a doc that brings it back as the test
    rule fails the tests above."""
    project = _project(tmp_path, venv=venv)

    assert not _allows(project, ("execute:pytest*",), _test_command(project))


# --- OPEN-219: a path the log quotes, copied as the log writes it ---


def _example_line() -> str:
    """The section's one refused command, shown as permissions.jsonl writes it."""
    blocks = re.findall(r"```json\n(.*?)```", _section(), flags=re.S)
    assert len(blocks) == 1, "the section shows one refused command as the log writes it"
    (line,) = blocks[0].strip().splitlines()
    return line


def _raw_toml_rules() -> list[str]:
    """Each `execute:` string in the section's TOML, as written: escapes unread."""
    blocks = re.findall(r"```toml\n(.*?)```", _section(), flags=re.S)
    found = (re.findall(rf'"execute:{_STRING_BODY}"', block) for block in blocks)
    return [f"execute:{body}" for bodies in found for body in bodies]


def _quoted_example_argv(tmp_path: Path) -> tuple[str, ...]:
    """The test command for a venv project at the example's path: the
    resolver's own argv for a real project, at the example's path instead."""
    argv = resolve_test_command(_project(tmp_path / "resolver", venv=True), PYTHON)
    assert argv is not None
    return (f"{QUOTED_PROJECT_PLACEHOLDER}/.venv/bin/python", *argv[1:])


def test_the_quoted_example_is_the_line_the_log_writes_for_that_path(tmp_path):
    """The example's `arg` is the text a user copies, so it must be what the
    log holds, escapes and all: `'"'"'` for the apostrophe, `\\"` for JSON."""
    written = _logged_line(tmp_path, _quoted_example_argv(tmp_path))
    shown = _example_line()

    assert _raw_arg(shown) == _raw_arg(written)
    unstable = {"ts", "run"}
    assert {k: v for k, v in json.loads(shown).items() if k not in unstable} == {
        k: v for k, v in json.loads(written).items() if k not in unstable
    }


def test_the_quoted_example_rule_is_its_arg_pasted_into_toml_and_is_allowed(tmp_path):
    """The recipe the section gives: the `arg` between the TOML string's
    quotes exactly as it stands in the file, then `*`."""
    shown = _example_line()
    pasted = f"execute:{_raw_arg(shown)}*"

    assert pasted in _raw_toml_rules()  # as written in the TOML, not as decoded
    assert _pasted(_raw_arg(shown)) in _documented_allow_rules()
    assert _allows(tmp_path, [_pasted(_raw_arg(shown))], json.loads(shown)["arg"])


def test_a_rule_naming_the_quoted_path_bare_matches_nothing(tmp_path):
    """What the section warns of. An allow rule is matched as written and
    never canonicalised (permissions/rules.py::canonical_command), so the
    bare path is not the logged command. If allow matching ever stops caring
    about quotes, the section's warning is wrong: change it with the matcher."""
    command = json.loads(_example_line())["arg"]
    bare = f"execute:{QUOTED_PROJECT_PLACEHOLDER}/.venv/bin/python -m pytest*"

    assert not _allows(tmp_path, [bare], command)


@pytest.mark.parametrize(
    "python",
    ["/home/you/\U0001f600 apps/.venv/bin/python", "/home/you/r\udcff/.venv/bin/python"],
    ids=["emoji", "byte-not-utf-8"],
)
def test_a_character_the_log_escapes_as_a_surrogate_is_refused_by_toml_and_a_question_mark_is_not(
    tmp_path, python
):
    """OPEN-247. The log's `json.dumps` (permissions/audit.py) writes an emoji
    as a surrogate pair and a byte argv decoded with surrogateescape as a lone
    surrogate; TOML has no such escape. The section says to write one `?`, a
    glob's any-one-character, in place of each such character."""
    line = _logged_line(tmp_path, (python, "-m", "pytest"))
    body = _raw_arg(line)

    with pytest.raises(tomllib.TOMLDecodeError):
        _pasted(body)
    surrogate = r"\\ud[89ab][0-9a-f]{2}\\ud[c-f][0-9a-f]{2}|\\ud[89a-f][0-9a-f]{2}"
    assert len(re.findall(surrogate, body)) == 1, body
    assert _allows(tmp_path, [_pasted(re.sub(surrogate, "?", body))], json.loads(line)["arg"])


def test_a_bracket_in_the_path_is_a_glob_set_until_written_as_a_set_holding_it(tmp_path):
    """OPEN-248. A rule is a glob (`Documentation/09-permissions.md`), so a
    copied `[1]` matches the character `1`, never the text `[1]`: the rule
    copied as the section says matches nothing. Written `[[]`, it matches."""
    line = _logged_line(tmp_path, ("/home/you/proj [1]/.venv/bin/python", "-m", "pytest"))
    command, body = json.loads(line)["arg"], _raw_arg(line)

    assert not _allows(tmp_path, [_pasted(body)], command)
    assert _allows(tmp_path, [_pasted(body.replace("[", "[[]"))], command)


# --- OPEN-145: the audit-log examples show what permissions.jsonl holds ---

TOOLS = REPO / "Documentation" / "11-tools.md"
PERMISSIONS = REPO / "Documentation" / "09-permissions.md"
AUDIT_EXAMPLES = {
    "11-tools": (TOOLS, "## Reading the audit log"),
    "09-permissions": (PERMISSIONS, "## The audit log"),
}
# The argument key of each tool an example shows; `gated_arg` reads the same one.
ARG_KEYS = {
    "execute": "command",
    "write_file": "file_path",
    "edit_file": "file_path",
    "delete": "file_path",
}


def _audit_section(page: Path, heading: str) -> str:
    return page.read_text(encoding="utf-8").split(heading, 1)[1].split("\n## ", 1)[0]


def _audit_example(page: Path, heading: str) -> list[dict]:
    """The section's first ```json block, one object at a time -- an object may
    wrap across lines, as `09-permissions.md`'s do."""
    match = re.search(r"```json\n(.*?)```", _audit_section(page, heading), flags=re.S)
    assert match is not None, f"{page.name} lost its audit example"
    text, decoder, entries, index = match.group(1), json.JSONDecoder(), [], 0
    while True:
        while index < len(text) and text[index].isspace():
            index += 1
        if index == len(text):
            return entries
        entry, index = decoder.raw_decode(text, index)
        entries.append(entry)


def test_the_audit_example_records_run_tests_as_the_log_does():
    """OPEN-145: a wrapped tool's own line carries no arg -- `gated_arg` has no
    key for it -- and `run_tests`'s command is judged, and recorded, on the
    `execute` line after it, at the absolute path the gate resolved.
    `git_diff`'s is not: in-root it runs read-only git, ungated (OPEN-146)."""
    lines = _audit_example(*AUDIT_EXAMPLES["11-tools"])
    wrapped = [i for i, entry in enumerate(lines) if entry["tool"] in WRAPPED_EXECUTE_TOOLS]
    assert wrapped, "the example no longer shows a wrapped tool"
    for i in wrapped:
        assert lines[i]["arg"] == gated_arg(lines[i]["tool"], {}), lines[i]
        if lines[i]["tool"] == "run_tests":
            after = lines[i + 1] if i + 1 < len(lines) else {}
            assert after.get("tool") == "execute", after
            assert after["arg"].startswith("/"), after


@pytest.mark.parametrize("name", sorted(AUDIT_EXAMPLES))
def test_every_audit_example_line_is_a_decision_the_engine_makes(tmp_path, name):
    """OPEN-145: `09-permissions.md` showed `/etc/hosts` refused by the floor,
    which since CR-B4 is the project's own `etc/hosts`, allowed. Each line is
    put to the real engine, with shell opted in and not -- the log is appended
    across runs, so one file holds both -- and a human's answer is an `ask`
    that `AuditLog` records as `prompt`.

    A line carrying `near_miss` (OPEN-249) is put to an engine holding that
    allow rule, which must decide as the line says AND report that rule as
    the near miss; every other line, to an engine with no rules, must report
    none."""
    for entry in _audit_example(*AUDIT_EXAMPLES[name]):
        tool, arg = entry["tool"], entry["arg"]
        args = {ARG_KEYS[tool]: arg} if tool in ARG_KEYS and arg is not None else {}
        near_miss = entry.get("near_miss")
        decided = set()
        for shell in (False, True):
            engine = PermissionEngine(
                mode=entry["mode"],
                allow=(near_miss,) if near_miss is not None else (),
                deny=(),
                floor_disable=(),
                project_root=tmp_path,
                shell_in_auto=shell,
            )
            decision = engine.decide(tool, args)
            decided.add((decision.effect, decision.rule, decision.source, decision.near_miss))
        if entry["decision"] in ("approve", "reject"):
            assert entry["source"] == "prompt", entry
            assert ("ask", entry["rule"], "mode-default", near_miss) in decided, (entry, decided)
        else:
            recorded = (entry["decision"], entry["rule"], entry["source"], near_miss)
            assert recorded in decided, (entry, decided)


def _recordable_sources() -> set[str]:
    """Every `source` a `Decision` is built with in `permissions/`, read from the
    code -- less `control-plane`, which is always an allow of a silent tool, so
    never recorded -- plus `prompt`, which `AuditLog` writes for a human's answer."""
    found: set[str] = set()
    for module in Path(permissions_package.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) in {"Decision", "_final"}
                and len(node.args) == 3
                and isinstance(node.args[2], ast.Constant)
                and isinstance(node.args[2].value, str)
            ):
                found.add(node.args[2].value)
    assert {"wrapped-execute", "floor", "mode-default"} <= found, found  # the scan sees the engine
    return (found - {"control-plane"}) | {"prompt"}


def test_the_permissions_page_names_every_source_the_log_records():
    """OPEN-145: the list omitted `wrapped-execute`, `auto-mcp` and `fail-closed`."""
    section = _audit_section(PERMISSIONS, "## The audit log")
    paragraph = section.split("The `source` field says", 1)[1].split("\n\n", 1)[0]
    listed = set(re.findall(r"`([a-z-]+)`", paragraph))
    assert _recordable_sources() <= listed, sorted(_recordable_sources() - listed)


# --- OPEN-146: no page says `execute:` rules cover in-root git_diff ---

GIT_DIFF_CLAIMS = {
    "11-tools.md": ["| Show working-tree changes | **yes**, as the command it runs |"],
    "05-how-it-works.md": ["`run_tests` and `git_diff` are thin wrappers"],
    "07-development.md": ["covers the git layer without naming it"],
}


def test_no_page_says_execute_rules_cover_git_diff_inside_the_project():
    """OPEN-146: in-root `git_diff` runs read-only git that no rule reaches
    (`tests/test_git_tools.py::test_in_root_git_diff_meets_no_rule`); these
    were the pages' words for the opposite."""
    claimed = {
        page: [
            phrase
            for phrase in phrases
            if phrase in (REPO / "Documentation" / page).read_text(encoding="utf-8")
        ]
        for page, phrases in GIT_DIFF_CLAIMS.items()
    }
    assert not any(claimed.values()), claimed
