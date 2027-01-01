"""OPEN-238: laya's own count of the state it dropped reaches the decision record.

laya-mlx cuts an over-long state to the room its question leaves and says so only
in ``DecisionResult.usage`` (``state_tokens``, ``state_tokens_dropped``,
``truncated_questions``). Rudra's backend used to keep ``result.values`` alone, so
the count was thrown away and a clipped decision looked like any other
(CLAUDE.md section 8a: a number computed and then dropped does not exist).

These tests pin the path backend -> Decision -> ``decision`` log line, and the
contract with the installed laya itself, where it and its checkpoint are present.
"""

from __future__ import annotations

import logging
import sys
import types
from types import SimpleNamespace

import pytest

from rudra.decide import backends
from rudra.decide import engine as engine_mod
from rudra.decide.catalog import FAILURE_CLASS, TASK_TRIAGE
from rudra.decide.engine import Decision, DecisionEngine
from rudra.decide.gates import triage
from rudra.decide.log import DECISION_EVENT, record

NOUL = {"q": {"type": "noul", "instructions": "?"}}
PASSED = {"type": "noul", "noul": 0.1, "answer_confidence": 0.9, "abstention": "passed"}

# laya-mlx 0.8.1's usage block, as laya_mlx/runtime.py:774-784 builds it.
CLIPPED = {
    "input_tokens": 512,
    "output_tokens": 0,
    "state_tokens": 2179,
    "state_tokens_dropped": 1766,
    "truncated": True,
    "truncated_questions": ["q"],
}


def _cfg():
    return SimpleNamespace(
        decide=SimpleNamespace(
            enabled=True, backend="auto", mlx_repo="x", torch_model="x", calibration_dir=None
        )
    )


def _engine(monkeypatch, backend) -> DecisionEngine:
    monkeypatch.setattr(engine_mod, "select_backend_with_reason", lambda cfg: (backend, None))
    return DecisionEngine.build(_cfg())


class _WithUsage:
    """A backend that reports laya's usage, keyed by question group."""

    name = "mlx"

    def __init__(self, answers: dict, usage_for) -> None:
        self._answers = answers
        self._usage_for = usage_for

    def predict_with_usage(self, state, questions, min_confidence):
        return {q: self._answers.get(q, {}) for q in questions}, self._usage_for(questions)

    def predict(self, state, questions, min_confidence):  # pragma: no cover - not the path
        raise AssertionError("the engine must ask for usage when the backend reports it")


class _ValuesOnly:
    """A backend with no usage to report: every fake before OPEN-238, and any
    backend whose laya returns none."""

    name = "mlx"

    def predict(self, state, questions, min_confidence):
        return {q: dict(PASSED) for q in questions}


# --- backend -------------------------------------------------------------------


def _stub_laya_mlx(monkeypatch, result):
    stub = types.ModuleType("laya_mlx")
    stub.decide = lambda agent, state, **kwargs: result
    monkeypatch.setitem(sys.modules, "laya_mlx", stub)


def test_mlx_backend_returns_layas_usage_beside_the_values(monkeypatch):
    values = {"q": dict(PASSED)}
    _stub_laya_mlx(monkeypatch, SimpleNamespace(values=values, usage=CLIPPED))

    out, usage = backends._AgentBackend("mlx", object()).predict_with_usage("s", NOUL, 0.75)

    assert out is values
    assert usage == CLIPPED


def test_mlx_backend_with_no_usage_reports_none_not_zero(monkeypatch):
    # A DecisionResult built with no usage (structured.py:67 defaults it to None).
    _stub_laya_mlx(monkeypatch, SimpleNamespace(values={"q": {}}))

    _, usage = backends._AgentBackend("mlx", object()).predict_with_usage("s", NOUL, 0.75)

    assert usage is None


def test_predict_still_returns_the_values_alone(monkeypatch):
    values = {"q": dict(PASSED)}
    _stub_laya_mlx(monkeypatch, SimpleNamespace(values=values, usage=CLIPPED))

    assert backends._AgentBackend("mlx", object()).predict("s", NOUL, 0.75) is values


# --- engine -> Decision ------------------------------------------------------------


def test_a_clipped_decision_carries_layas_count(monkeypatch):
    eng = _engine(monkeypatch, _WithUsage({"q": dict(PASSED)}, lambda qs: CLIPPED))

    d = eng.decide({"task": "x"}, NOUL)["q"]

    assert d.state_tokens == 2179
    assert d.state_tokens_dropped == 1766
    assert d.truncated is True


def test_an_unclipped_decision_says_zero_dropped(monkeypatch):
    usage = {
        "state_tokens": 15,
        "state_tokens_dropped": 0,
        "truncated": False,
        "truncated_questions": [],
    }
    eng = _engine(monkeypatch, _WithUsage({"q": dict(PASSED)}, lambda qs: usage))

    d = eng.decide({"task": "x"}, NOUL)["q"]

    assert (d.state_tokens, d.state_tokens_dropped, d.truncated) == (15, 0, False)


def test_truncated_is_per_question_from_layas_list(monkeypatch):
    # One call, three questions with different rooms: laya reports the WORST
    # drop for the call and names the questions it actually cut.
    usage = {
        "state_tokens": 450,
        "state_tokens_dropped": 3,
        "truncated": True,
        "truncated_questions": ["complexity"],
    }
    eng = _engine(monkeypatch, _WithUsage({}, lambda qs: usage))

    out = eng.decide({"task": "x"}, TASK_TRIAGE)

    assert out["complexity"].truncated is True
    assert out["needs_tests"].truncated is False
    assert out["domain"].truncated is False
    assert {d.state_tokens_dropped for d in out.values()} == {3}


def test_each_threshold_group_gets_its_own_calls_usage(monkeypatch):
    # failure_class is predicted in its own call (QUESTION_THRESHOLDS), so its
    # usage is that call's, not the other group's.
    def usage_for(questions):
        if "failure_class" in questions:
            return {
                "state_tokens": 900,
                "state_tokens_dropped": 487,
                "truncated_questions": ["failure_class"],
            }
        return {"state_tokens": 900, "state_tokens_dropped": 444, "truncated_questions": ["q"]}

    eng = _engine(monkeypatch, _WithUsage({}, usage_for))
    out = eng.decide("s", {**FAILURE_CLASS, **NOUL})

    assert out["failure_class"].state_tokens_dropped == 487
    assert out["q"].state_tokens_dropped == 444


def test_a_backend_with_no_usage_leaves_the_count_unmeasured(monkeypatch):
    d = _engine(monkeypatch, _ValuesOnly()).decide("s", NOUL)["q"]

    assert (d.state_tokens, d.state_tokens_dropped, d.truncated) == (None, None, None)


def test_a_malformed_usage_is_unmeasured_not_a_crash(monkeypatch):
    bad = {"state_tokens": "many", "state_tokens_dropped": True, "truncated_questions": "q"}
    eng = _engine(monkeypatch, _WithUsage({"q": dict(PASSED)}, lambda qs: bad))

    d = eng.decide("s", NOUL)["q"]

    assert (d.state_tokens, d.state_tokens_dropped, d.truncated) == (None, None, None)
    assert d.abstain is False  # the answer itself is untouched


def test_unavailable_and_failed_calls_are_unmeasured(monkeypatch):
    off = DecisionEngine().decide("s", NOUL)["q"]
    assert (off.state_tokens, off.state_tokens_dropped, off.truncated) == (None, None, None)

    class _Boom:
        name = "mlx"

        def predict_with_usage(self, state, questions, min_confidence):
            raise RuntimeError("forward pass failed")

    failed = _engine(monkeypatch, _Boom()).decide("s", NOUL)["q"]
    assert failed.backend == "unavailable"
    assert (failed.state_tokens, failed.state_tokens_dropped, failed.truncated) == (
        None,
        None,
        None,
    )


def test_the_count_changes_no_decision(monkeypatch):
    # OPEN-238 records the clip; it does not act on it (that is OPEN-257).
    clipped = _engine(monkeypatch, _WithUsage({"q": dict(PASSED)}, lambda qs: CLIPPED))
    plain = _engine(monkeypatch, _ValuesOnly())

    a = clipped.decide("s", NOUL)["q"]
    b = plain.decide("s", NOUL)["q"]

    assert (a.value, a.abstain, a.route, a.confidence) == (
        b.value,
        b.abstain,
        b.route,
        b.confidence,
    )


# --- the decision record -----------------------------------------------------------


def _events(caplog):
    return [
        r.event for r in caplog.records if getattr(r, "event", {}).get("kind") == DECISION_EVENT
    ]


def test_the_record_carries_the_count(caplog):
    d = Decision(
        "q",
        "noul",
        0.1,
        None,
        None,
        False,
        "auto",
        0.9,
        "mlx",
        state_tokens=2179,
        state_tokens_dropped=1766,
        truncated=True,
    )
    with caplog.at_level(logging.INFO, logger="rudra.decide"):
        record(d, acted=False)

    (event,) = _events(caplog)
    assert event["state_tokens"] == 2179
    assert event["state_tokens_dropped"] == 1766
    assert event["truncated"] is True


def test_an_unmeasured_record_says_null_not_zero(caplog):
    # A null and a 0 are different claims (CLAUDE.md section 8a): the keys are
    # always present so a reader can tell "laya reported nothing" from "laya
    # dropped nothing".
    d = Decision("q", "noul", 0.1, None, None, False, "auto", 0.9, "mlx")
    with caplog.at_level(logging.INFO, logger="rudra.decide"):
        record(d, acted=False)

    (event,) = _events(caplog)
    assert event["state_tokens"] is None
    assert event["state_tokens_dropped"] is None
    assert event["truncated"] is None


def test_a_gate_writes_the_count_into_every_record_it_logs(monkeypatch, caplog):
    usage = {
        "state_tokens": 600,
        "state_tokens_dropped": 153,
        "truncated": True,
        "truncated_questions": ["needs_tests", "complexity", "domain"],
    }
    eng = _engine(monkeypatch, _WithUsage({}, lambda qs: usage))

    with caplog.at_level(logging.INFO, logger="rudra.decide"):
        triage(eng, "a long task description")

    events = _events(caplog)
    assert [e["question_id"] for e in events] == ["needs_tests", "complexity", "domain"]
    assert all(e["state_tokens_dropped"] == 153 and e["truncated"] is True for e in events)


# --- the contract with the installed laya -----------------------------------------


@pytest.fixture(scope="module")
def real_backend():
    """Rudra's own backend over the real checkpoint, loaded from the local cache
    only (``local_files_only``: never a download). Skipped where laya-mlx or its
    checkpoint is absent, which is every machine that is not Apple Silicon with
    laya installed and its model fetched once."""
    laya_mlx = pytest.importorskip("laya_mlx")
    try:
        agent = laya_mlx.load(backends.DEFAULT_MLX_REPO, local_files_only=True)
    except Exception as exc:  # noqa: BLE001 - absent checkpoint means skip, not fail
        pytest.skip(f"laya checkpoint not in the local cache: {type(exc).__name__}")
    return backends._AgentBackend("mlx", agent, backends.DEFAULT_MLX_REPO)


# real_laya: tests/conftest.py::_no_installed_laya hides laya from every other
# test, and `decide` imports laya_mlx at call time (OPEN-286).
@pytest.mark.real_laya
@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_real_laya_reports_what_it_dropped(real_backend):
    eng = DecisionEngine(real_backend)
    blocker = "\n".join(["AssertionError: assert 1 == 2"] * 300)

    long = eng.decide({"gate_output": blocker}, FAILURE_CLASS)["failure_class"]
    short = eng.decide({"gate_output": "ModuleNotFoundError: x"}, FAILURE_CLASS)["failure_class"]

    assert long.truncated is True
    assert long.state_tokens > long.state_tokens_dropped > 0
    assert short.truncated is False
    assert short.state_tokens_dropped == 0 and short.state_tokens > 0
