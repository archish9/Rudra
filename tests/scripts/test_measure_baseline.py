"""Tests for the pure summary builder of the baseline-run harness (OPEN-196).

`summarise` is pure: it folds a run's four on-disk artefacts into one
comparison row. It is read off a possibly-interrupted run, so every test
here that hands it a partial artefact asserts it degrades to a summary
rather than raising -- a baseline script that crashes on a partial archive
has destroyed the only copy of the measurement (Review Focus #1).
"""

from __future__ import annotations

import json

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


def test_the_scaffolded_config_defaults_stable_prompt_head_to_false(tmp_path, monkeypatch):
    monkeypatch.delenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", raising=False)
    scaffold(tmp_path)
    text = (tmp_path / ".rudra" / "config.toml").read_text()
    assert "stable_prompt_head = false" in text


def test_the_scaffolded_config_takes_stable_prompt_head_from_the_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RUDRA_BASELINE_STABLE_PROMPT_HEAD", "true")
    scaffold(tmp_path)
    text = (tmp_path / ".rudra" / "config.toml").read_text()
    assert "stable_prompt_head = true" in text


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
