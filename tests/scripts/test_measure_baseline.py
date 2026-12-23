"""Tests for the pure summary builder of the baseline-run harness (OPEN-196).

`summarise` is pure: it folds a run's four on-disk artefacts into one
comparison row. It is read off a possibly-interrupted run, so every test
here that hands it a partial artefact asserts it degrades to a summary
rather than raising -- a baseline script that crashes on a partial archive
has destroyed the only copy of the measurement (Review Focus #1).
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.measure_baseline import build_report, scaffold, summarise


def _usage(roles: dict, run: dict | None = None) -> dict:
    return {"roles": roles, "run": run or {}}


def test_failure_rate_uses_both_retries_and_exhaustions():
    roles = {"coder": {"calls": 10, "retries": 2, "exhaustions": 1}}
    assert summarise(_usage(roles), {}, {}, [])["roles"]["coder"]["failure_rate"] == 0.3


def test_failure_rate_of_a_role_with_no_calls_is_none_not_zero():
    roles = {"coder": {"calls": 0, "retries": 0, "exhaustions": 0}}
    assert summarise(_usage(roles), {}, {}, [])["roles"]["coder"]["failure_rate"] is None


def test_distinct_system_digests_counts_uniques_per_role():
    prompts = [
        {"kind": "prompt", "role": "coder", "system_digest": "aaa"},
        {"kind": "prompt", "role": "coder", "system_digest": "aaa"},
        {"kind": "prompt", "role": "coder", "system_digest": "bbb"},
        {"kind": "prompt", "role": "planner", "system_digest": "ccc"},
    ]
    out = summarise(_usage({}), {}, {}, prompts)
    assert out["roles"]["coder"]["distinct_system_digests"] == 2
    assert out["roles"]["planner"]["distinct_system_digests"] == 1


def test_a_done_task_with_no_files_touched_is_counted():
    ledger = {
        "tasks": [
            {"id": "t1", "status": "DONE", "files_touched": []},
            {"id": "t2", "status": "DONE", "files_touched": ["a.py"]},
        ]
    }
    assert summarise(_usage({}), ledger, {}, [])["files_touched_empty_on_done"] == 1


def test_a_missing_artefact_yields_a_summary_not_an_exception():
    assert summarise({}, {}, {}, []) is not None


def test_the_summary_holds_no_api_key():
    meta = {"models": {"coder": {"provider": "vaayu", "model": "m"}}}
    assert "api_key" not in json.dumps(summarise(_usage({}), {}, meta, []))


# --- edge cases summarise must survive (Review Focus #1) ---


def test_run_clocks_pass_through_from_usage_run():
    run = {"wall_seconds": 120.5, "suspended_seconds": 3.0, "counted_seconds": 117.5}
    out = summarise(_usage({}, run), {}, {}, [])
    assert out["run"]["wall_seconds"] == 120.5
    assert out["run"]["suspended_seconds"] == 3.0
    assert out["run"]["counted_seconds"] == 117.5


def test_batching_surfaces_max_seq_len_and_ceiling_source_per_url():
    meta = {
        "batching": {
            "https://a/v1": {
                "concurrency": 1,
                "max_seq_len": 32768,
                "ceiling_source": "data.0.max_seq_len",
            }
        }
    }
    out = summarise(_usage({}), {}, meta, [])
    url = out["batching"]["https://a/v1"]
    assert url["max_seq_len"] == 32768
    assert url["ceiling_source"] == "data.0.max_seq_len"


def test_a_prompt_record_missing_role_or_digest_is_ignored_not_crashed():
    prompts = [
        {"kind": "prompt", "role": "coder", "system_digest": "aaa"},
        {"kind": "prompt", "role": "coder"},  # no digest
        {"kind": "prompt", "system_digest": "zzz"},  # no role
        {"kind": "model_call", "role": "coder", "system_digest": "qqq"},  # not a prompt
        "not-a-dict",
    ]
    out = summarise(_usage({}), {}, {}, prompts)
    assert out["roles"]["coder"]["distinct_system_digests"] == 1


def test_a_role_only_seen_in_prompts_still_appears_with_none_failure_rate():
    prompts = [{"kind": "prompt", "role": "tester", "system_digest": "aaa"}]
    out = summarise(_usage({}), {}, {}, prompts)
    assert out["roles"]["tester"]["distinct_system_digests"] == 1
    assert out["roles"]["tester"]["failure_rate"] is None


def test_cache_reads_zero_is_preserved_distinct_from_absent():
    present = {"coder": {"calls": 1, "cache_reads": 0, "cached_input_tokens": 0}}
    out = summarise(_usage(present), {}, {}, [])
    assert out["roles"]["coder"]["cache_reads"] == 0
    absent = {"coder": {"calls": 1}}
    out2 = summarise(_usage(absent), {}, {}, [])
    assert out2["roles"]["coder"]["cache_reads"] is None


def test_ledger_tallies_done_blocked_and_attempts():
    ledger = {
        "tasks": [
            {"status": "DONE", "attempts": 1, "files_touched": ["a"]},
            {"status": "BLOCKED", "attempts": 3, "files_touched": ["b"]},
            {"status": "DONE", "attempts": 2, "files_touched": ["c"]},
        ]
    }
    out = summarise(_usage({}), ledger, {}, [])
    assert out["ledger"]["tasks_done"] == 2
    assert out["ledger"]["tasks_blocked"] == 1
    assert out["ledger"]["attempts"] == 6


def test_models_surface_endpoint_without_leaking_secrets():
    meta = {
        "models": {
            "coder": {
                "provider": "openai_compatible",
                "model": "vaayu",
                "base_url": "https://a/v1",
                "api_key": "sk-should-never-appear",
            }
        }
    }
    out = summarise(_usage({}), {}, meta, [])
    assert out["models"]["coder"]["model"] == "vaayu"
    assert out["models"]["coder"]["base_url"] == "https://a/v1"
    assert "api_key" not in json.dumps(out)


# --- the fixed project and the runner (Task 2) ---


def test_the_project_is_scaffolded_with_its_own_config_and_no_dotenv(tmp_path):
    scaffold(tmp_path)
    assert (tmp_path / ".rudra" / "config.toml").is_file()
    assert not (tmp_path / ".env").exists()


def test_the_scaffolded_config_names_an_env_var_and_holds_no_literal_key(tmp_path):
    scaffold(tmp_path)
    text = (tmp_path / ".rudra" / "config.toml").read_text()
    assert "api_key_env" in text
    assert "api_key =" not in text


def test_the_scaffolded_config_pins_the_values_a_comparison_needs_fixed(tmp_path):
    scaffold(tmp_path)
    text = (tmp_path / ".rudra" / "config.toml").read_text()
    assert "max_parallel_tasks = 1" in text
    assert "context_tokens" in text
    assert "[decide]" in text
    assert "shell_in_auto      = true" in text


def test_the_scaffolded_config_defaults_the_arm_to_the_product_default(tmp_path, monkeypatch):
    """OPEN-205: an unset env var used to render `false` while Rudra ships the
    flag ON (`config/schema.py:203`), so a baseline run that forgot the variable
    silently measured the NON-DEFAULT product and nothing in its output said
    which arm had run."""
    from rudra.config.loader import build_config

    monkeypatch.delenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", raising=False)
    scaffold(tmp_path)
    assert "stable_prompt_head = true" in (tmp_path / ".rudra" / "config.toml").read_text()
    assert build_config(tmp_path).agent.stable_prompt_head is True


def test_the_scaffolded_config_takes_stable_prompt_head_from_the_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", "true")
    scaffold(tmp_path)
    text = (tmp_path / ".rudra" / "config.toml").read_text()
    assert "stable_prompt_head = true" in text


def test_the_off_arm_is_asked_for_explicitly(tmp_path, monkeypatch):
    """The off arm is still reachable -- it is byte-for-byte the pre-OPEN-194
    prompt -- it just has to be asked for now."""
    from rudra.config.loader import build_config

    monkeypatch.setenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", "false")
    scaffold(tmp_path)
    assert "stable_prompt_head = false" in (tmp_path / ".rudra" / "config.toml").read_text()
    assert build_config(tmp_path).agent.stable_prompt_head is False


def test_an_unrecognised_arm_spelling_is_refused_before_the_run_not_guessed(tmp_path, monkeypatch):
    """A typo'd arm must not silently become an arm. This runs BEFORE the model
    calls, so refusing costs nothing and guessing costs the whole measurement."""
    import pytest

    monkeypatch.setenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", "ture")
    with pytest.raises(ValueError, match="RUDRA_BASELINE_STABLE_PROMPT_HEAD"):
        scaffold(tmp_path)


def test_the_scaffolded_stable_prompt_head_loads_and_takes_effect(tmp_path, monkeypatch):
    # The A/B is only meaningful if the rendered TOML is valid and the flag
    # actually reaches the loaded config -- not merely present as text.
    from rudra.config.loader import build_config

    monkeypatch.setenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", "true")
    scaffold(tmp_path)
    assert build_config(tmp_path).agent.stable_prompt_head is True


def test_a_run_that_produced_no_archive_is_reported_not_crashed(tmp_path):
    # no $XDG_STATE_HOME/rudra/runs/... -> a summary with archived: false
    out = build_report(tmp_path, None)
    assert out["archived"] is False
    assert out["archive_path"] is None


def test_ledger_status_is_matched_as_the_real_enum_serialises_it_lowercase():
    # TaskStatus is a StrEnum: the ledger on disk carries "done"/"blocked"
    # lowercase (loop/ledger.py:34-37). The counts and the highest-signal
    # files_touched-empty metric must match that, not an uppercase fiction.
    ledger = {
        "tasks": [
            {"status": "done", "attempts": 1, "files_touched": ["a.py"]},
            {"status": "done", "attempts": 1, "files_touched": []},
            {"status": "blocked", "attempts": 3, "files_touched": ["b.py"]},
        ]
    }
    out = summarise(_usage({}), ledger, {}, [])
    assert out["ledger"]["tasks_done"] == 2
    assert out["ledger"]["tasks_blocked"] == 1
    assert out["files_touched_empty_on_done"] == 1


def test_a_non_dict_usage_is_coerced_not_crashed():
    # a run's reader can hand summarise a valid-but-non-dict JSON value off a
    # corrupt artefact; the "never raises" contract must survive it.
    assert summarise([1, 2], [3], "nope", "also-nope") is not None


def test_an_artefact_file_that_is_a_json_list_does_not_crash_build_report(tmp_path):
    archive = tmp_path / "arch"
    archive.mkdir()
    (archive / "usage.json").write_text("[1, 2, 3]", encoding="utf-8")
    out = build_report(tmp_path / "proj", archive)
    assert out["archived"] is True
    assert out["roles"] == {}


def test_build_report_reads_the_archive_when_present(tmp_path):
    archive = tmp_path / "arch"
    archive.mkdir()
    (archive / "usage.json").write_text(
        json.dumps({"run": {"wall_seconds": 5.0}, "roles": {}}), encoding="utf-8"
    )
    out = build_report(tmp_path / "proj", archive)
    assert out["archived"] is True
    assert out["archive_path"] == str(archive)
    assert out["run"]["wall_seconds"] == 5.0


# --- OPEN-204: the evidence survives its own row ---------------------------
#
# Three measured items (OPEN-196 pre-r6, OPEN-193-AB, OPEN-194) lost their raw
# evidence to the same two leaks: `scripts/out/` is gitignored, and the
# out-of-project archive went too. These pin the curated second copy that the
# harness now writes where `git status` can see it.


def _archive_with(tmp_path, *, debug_lines: list[str] | None = None) -> Path:
    archive = Path(tmp_path) / "arch"
    archive.mkdir()
    (archive / "meta.json").write_text(json.dumps({"run_id": "r1"}), encoding="utf-8")
    (archive / "usage.json").write_text(
        json.dumps({"run": {"wall_seconds": 7.0}, "roles": {}}), encoding="utf-8"
    )
    (archive / "ledger.json").write_text(json.dumps({"tasks": []}), encoding="utf-8")
    if debug_lines is not None:
        (archive / "debug-r1.jsonl").write_text("\n".join(debug_lines) + "\n", encoding="utf-8")
    return archive


def test_the_curated_copy_holds_the_four_artefacts_every_past_row_needed(tmp_path):
    """OPEN-204: summary + meta + usage + ledger + the debug rows a row cites.
    A full archive copy per run is what made the old copies easy to delete."""
    from scripts.measure_baseline import curate_evidence

    archive = _archive_with(tmp_path, debug_lines=[json.dumps({"kind": "model_call"})])
    dest = tmp_path / "evidence" / "run0"

    written = curate_evidence(archive, dest)

    assert written == ["debug-slice.jsonl", "ledger.json", "meta.json", "usage.json"]
    assert json.loads((dest / "usage.json").read_text())["run"]["wall_seconds"] == 7.0


def test_the_debug_slice_keeps_the_measured_kinds_and_drops_the_prose(tmp_path):
    """`model_call` / `notice` / `prompt` are the measurements a row cites;
    `ai_text` and `tool_call` are uncapped prose and are what makes a debug log
    large enough to be deleted."""
    from scripts.measure_baseline import curate_evidence

    archive = _archive_with(
        tmp_path,
        debug_lines=[
            json.dumps({"kind": "model_call", "seconds": 1.0}),
            json.dumps({"kind": "ai_text", "text": "x" * 5000}),
            json.dumps({"kind": "notice", "detail": "guard"}),
            json.dumps({"kind": "tool_call", "name": "glob"}),
            json.dumps({"kind": "prompt", "role": "coder", "system_digest": "abc"}),
            "not json at all",
        ],
    )
    dest = tmp_path / "evidence" / "run0"

    curate_evidence(archive, dest)

    kinds = [
        json.loads(line)["kind"]
        for line in (dest / "debug-slice.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert kinds == ["model_call", "notice", "prompt"]


def test_a_curated_prompt_row_keeps_the_digest_and_marks_the_text_it_dropped(tmp_path):
    """The digest is OPEN-194's whole metric and is 64 chars; `system_text` is
    the 10k-char head it digests. Keeping the first without saying the second
    was dropped would make the copy read as verbatim when it is not."""
    from scripts.measure_baseline import curate_evidence

    archive = _archive_with(
        tmp_path,
        debug_lines=[
            json.dumps(
                {
                    "kind": "prompt",
                    "role": "coder",
                    "system_digest": "abc",
                    "system_chars": 10751,
                    "system_text": "y" * 10751,
                }
            )
        ],
    )
    dest = tmp_path / "evidence" / "run0"

    curate_evidence(archive, dest)
    row = json.loads((dest / "debug-slice.jsonl").read_text().splitlines()[0])

    assert row["system_digest"] == "abc"
    assert row["system_chars"] == 10751
    assert "system_text" not in row
    assert row["system_text_omitted"] is True


def test_the_curated_copy_reads_the_live_project_when_a_run_never_archived(tmp_path):
    """A run that died before `close()` has no archive, and its summary is the
    one that most needs explaining."""
    from scripts.measure_baseline import curate_evidence

    logs = tmp_path / "proj" / ".rudra" / "run" / "logs"
    logs.mkdir(parents=True)
    (logs / "usage.json").write_text(json.dumps({"run": {}, "roles": {}}), encoding="utf-8")
    (tmp_path / "proj" / ".rudra" / "run" / "ledger.json").write_text("{}", encoding="utf-8")

    written = curate_evidence(tmp_path / "proj", tmp_path / "evidence" / "run0")

    assert written == ["ledger.json", "usage.json"]


def test_curating_a_source_that_is_not_there_writes_nothing_and_does_not_raise(tmp_path):
    """The harness's own rule: a script that crashes on a partial archive has
    destroyed the only copy of the measurement."""
    from scripts.measure_baseline import curate_evidence

    assert curate_evidence(tmp_path / "nope", tmp_path / "evidence" / "run0") == []


def test_the_evidence_folder_holds_the_summary_and_one_subfolder_per_run(tmp_path):
    """The summary is what every row quotes; the per-run folders are what lets
    a later session check the quote."""
    from scripts.measure_baseline import write_evidence

    archive = _archive_with(tmp_path, debug_lines=[json.dumps({"kind": "model_call"})])
    summary = {
        "label": "open204",
        "timestamp": "20261217-120000",
        "runs": [{"repeat_index": 0, "archive_path": str(archive), "archived": True}],
    }

    dest = write_evidence(summary, root=tmp_path / "evidence")

    assert dest == tmp_path / "evidence" / "open204-20261217-120000"
    assert json.loads((dest / "summary.json").read_text())["label"] == "open204"
    assert (dest / "run0" / "usage.json").is_file()


def test_write_evidence_falls_back_to_the_project_dir_of_an_unarchived_run(tmp_path):
    from scripts.measure_baseline import write_evidence

    logs = tmp_path / "proj" / ".rudra" / "run" / "logs"
    logs.mkdir(parents=True)
    (logs / "usage.json").write_text("{}", encoding="utf-8")
    summary = {
        "label": "l",
        "timestamp": "t",
        "runs": [
            {
                "repeat_index": 0,
                "archive_path": None,
                "project_dir": str(tmp_path / "proj"),
                "archived": False,
            }
        ],
    }

    dest = write_evidence(summary, root=tmp_path / "evidence")

    assert (dest / "run0" / "usage.json").is_file()


def test_the_evidence_directory_is_somewhere_git_status_would_show(tmp_path):
    """**The failure was silence, not disk.** `scripts/out/` is gitignored
    (.gitignore:229), so every summary written there was invisible to
    `git status` and one `git clean -xfd` from gone. The curated copy must land
    where an unstaged measurement is *visible*."""
    import subprocess

    from scripts.measure_baseline import evidence_root

    probe = evidence_root() / "label-20261217-120000" / "summary.json"
    proc = subprocess.run(
        ["git", "check-ignore", "-q", str(probe)],
        cwd=Path(__file__).resolve().parents[2],
        check=False,
    )

    assert proc.returncode == 1, f"{probe} is gitignored -- the whole leak, again"


# --- OPEN-205: the arm a measurement ran under is IN the measurement --------


def test_the_summary_carries_the_prompt_shape_the_run_recorded():
    """OPEN-205: the A/B's independent variable lived only in a filename, in a
    gitignored directory. It is read from the run's OWN `meta.json` rather than
    from the harness's intent, so the summary says what actually ran."""
    meta = {"env": {"stable_prompt_head": False, "window_from_server": True}}
    out = summarise(_usage({}), {}, meta, [])

    # `ponytail` is None: this meta predates OPEN-216, and absent is unknown, not "off".
    assert out["flags"] == {
        "stable_prompt_head": False,
        "window_from_server": True,
        "ponytail": None,
    }


def test_a_pre_open_205_archive_reports_the_flags_as_unknown_not_as_off():
    """An archive taken before this item records neither flag. `None` is the
    honest answer: a recorded False and an absent key are different claims
    (§8a's cache_reads rule, one block over)."""
    out = summarise(_usage({}), {}, {"env": {}}, [])

    assert out["flags"] == {
        "stable_prompt_head": None,
        "window_from_server": None,
        "ponytail": None,
    }


def test_the_summary_records_the_arm_the_harness_asked_for_too(tmp_path, monkeypatch):
    """Two sources on purpose: what the harness RENDERED and what the run
    RECORDED. A disagreement means the flag never reached the product -- which
    is exactly the class of defect OPEN-207 was."""
    from scripts.measure_baseline import stable_prompt_head_arm

    monkeypatch.delenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", raising=False)
    assert stable_prompt_head_arm() is True
    monkeypatch.setenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", "0")
    assert stable_prompt_head_arm() is False


def test_the_harness_default_arm_IS_the_product_default_not_a_copy_of_it():
    """The defect was a harness number that disagreed with the product's. A
    copied literal can drift again; this reads the dataclass field itself."""
    import dataclasses

    from rudra.config import AgentConfig
    from scripts.measure_baseline import stable_prompt_head_arm

    shipped = {f.name: f.default for f in dataclasses.fields(AgentConfig)}["stable_prompt_head"]
    assert stable_prompt_head_arm() is shipped


# --- OPEN-216: the ponytail arm ----------------------------------------------


def test_ponytail_arm_defaults_to_the_product_default(monkeypatch):
    from scripts import measure_baseline as mb

    monkeypatch.delenv("RUDRA_BASELINE_PONYTAIL", raising=False)
    assert mb.ponytail_arm() == "ultra"


def test_ponytail_arm_rejects_an_unknown_level(monkeypatch):
    import pytest

    from scripts import measure_baseline as mb

    monkeypatch.setenv("RUDRA_BASELINE_PONYTAIL", "max")
    with pytest.raises(ValueError):
        mb.ponytail_arm()


def test_scaffold_renders_the_ponytail_arm(tmp_path, monkeypatch):
    monkeypatch.setenv("RUDRA_BASELINE_PONYTAIL", "off")
    assert 'ponytail = "off"' in scaffold(tmp_path).read_text(encoding="utf-8")


def test_summarise_reports_the_recorded_ponytail_level():
    assert summarise({}, {}, {"env": {"ponytail": "ultra"}}, [])["flags"]["ponytail"] == "ultra"


def test_project_lines_counts_only_the_project(tmp_path):
    from scripts import measure_baseline as mb

    (tmp_path / "app.py").write_text("a\nb\nc\n", encoding="utf-8")
    (tmp_path / ".rudra").mkdir()
    (tmp_path / ".rudra" / "config.toml").write_text("x\n" * 50, encoding="utf-8")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "y.py").write_text("x\n" * 50, encoding="utf-8")
    assert mb.project_lines(tmp_path) == 3


def test_the_review_is_curated_into_evidence(tmp_path):
    from scripts import measure_baseline as mb

    source = tmp_path / "archive"
    source.mkdir()
    (source / "review.md").write_text("Verdict: Looks good.\n", encoding="utf-8")
    assert "review.md" in mb.curate_evidence(source, tmp_path / "out")
