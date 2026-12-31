"""Decision type, the act gate, and the engine."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from rudra.decide.backends import DecideBackend, select_backend_with_reason
from rudra.decide.fit import CALIBRATION_FILE, META_FILE, resolve_calibration_dir


@dataclass(frozen=True)
class Decision:
    question_id: str
    kind: str  # "choice" | "score" | "noul"
    value: object  # label (choice) | float level (score) | P(true) (noul)
    probabilities: dict[str, float] | None
    prediction_set: list[str] | None
    abstain: bool
    route: str  # "auto" | "review"
    confidence: float
    backend: str  # "mlx" | "torch" | "unavailable"
    # laya's own count of the state it read (OPEN-238), from the call's `usage`.
    # laya cuts an over-long state to the room the question leaves, without an
    # error. `state_tokens_dropped` is laya's figure for the CALL: the most any
    # question asked in that call lost (only triage asks several at once).
    # `truncated` is THIS question's own, from laya's `truncated_questions`.
    # All three are None when laya reported nothing (an unavailable engine, a
    # failed call, a backend with no usage): "not measured", never "0".
    # Recorded, never acted on; what a gate should do about a clip is OPEN-257.
    state_tokens: int | None = None
    state_tokens_dropped: int | None = None
    truncated: bool | None = None


def should_act(d: Decision) -> bool:
    return d.backend != "unavailable" and not d.abstain and d.route == "auto"


_log = logging.getLogger("rudra.decide")


def load_matching_calibration(backend, cfg) -> bool:
    """Load a saved calibration onto ``backend`` iff it is fresh; else zero-shot.

    STRICTER than laya's own ``load_calibration`` (which warns on a checkpoint
    mismatch and loads anyway): the sidecar ``meta.json`` must record the same
    ``backend`` name and ``model_id`` as the selected backend, or the file is
    ignored. Absent, mismatched, or corrupt meta all leave the engine zero-shot.
    Never raises.
    """
    try:
        dir_path = resolve_calibration_dir(cfg)
        meta_path = Path(dir_path) / META_FILE
        cal_path = Path(dir_path) / CALIBRATION_FILE
        if not meta_path.is_file() or not cal_path.is_file():
            return False
        meta = json.loads(meta_path.read_text())
        if meta.get("backend") != backend.name or meta.get("model_id") != backend.model_id:
            _log.info(
                "calibration ignored (stale): meta %s/%s vs backend %s/%s",
                meta.get("backend"),
                meta.get("model_id"),
                backend.name,
                backend.model_id,
            )
            return False
        backend.load_calibration(str(cal_path))
        return True
    except Exception as exc:  # noqa: BLE001 - a bad calibration must never fail build
        _log.warning("calibration load skipped: %s", exc)
        return False


DEFAULT_MIN_CONFIDENCE = 0.75
# Per-question overrides of the act gate. Most decisions hold the conservative
# default; failure_class (OPEN-177 loop recovery) is lowered because its only
# acting class, missing_dependency, drives a CHEAP and BOUNDED recovery (one
# "declare the package" task, caught by MAX_BLOCKED_CONSULTS if wrong), and the
# calibrated checkpoint rates even a clear missing-module gate at ~0.61 -- below
# 0.75 it could never act. flaky_or_environment (~0.28) and wrong_approach
# (~0.32) still sit below this gate, so they keep abstaining to the planner.
# mcp_tool (OPEN-179) is lowered furthest: it only PRE-SELECTS one MCP tool to
# inject as a prompt hint, and a wrong pick costs a single wasted turn (the agent
# falls back to the `list_mcp_tools`/`describe_mcp_tool` meta-tools, which stay
# registered) -- a strictly safer consequence than failure_class's recovery task.
# Set from a measured zero-shot probe over a focused 4-tool `[mcp] allow` set
# (mempalace): the clearly-correct pick for a "search memory" task rates ~0.40-
# 0.44, an off-target "store a memory" ~0.28, an MCP-irrelevant "implement fib"
# ~0.26. 0.35 lets the correct pick ACT while the ambiguous and irrelevant ones
# (and the ~0.025 noise of 40 opaque ids) still abstain -> today's path. Narrow
# the visible set further to raise a pick's confidence; it never widens the gate.
QUESTION_THRESHOLDS: dict[str, float] = {"failure_class": 0.60, "mcp_tool": 0.35}
_KNOWN_BACKENDS = {"auto", "mlx", "torch", "off"}


def _qdict(q: object) -> dict:
    """A question value that is not a dict is treated as empty, never raised on."""
    return q if isinstance(q, dict) else {}


def _unavailable(questions: dict) -> dict[str, Decision]:
    return {
        qid: Decision(
            question_id=qid,
            kind=_qdict(q).get("type", "?"),
            value=None,
            probabilities=None,
            prediction_set=None,
            abstain=True,
            route="review",
            confidence=0.0,
            backend="unavailable",
        )
        for qid, q in questions.items()
    }


class DecisionEngine:
    """Backend-agnostic front for laya. Never raises from build or decide.

    ``load_error`` is why an installed laya did not load (OPEN-281), for the
    run to put in front of the user; None when it loaded, when no build is
    installed, and when the layer is off.
    """

    def __init__(self, backend: DecideBackend | None = None, load_error: str | None = None) -> None:
        self._backend = backend
        self.load_error = load_error
        self._threshold = DEFAULT_MIN_CONFIDENCE

    @classmethod
    def build(cls, cfg) -> DecisionEngine:
        try:
            settings = getattr(cfg, "decide", None)
            if not getattr(settings, "enabled", True):
                return cls()
            choice = getattr(settings, "backend", "auto")
            if choice not in _KNOWN_BACKENDS:
                _log.warning("unknown [decide] backend %r; decision layer stays off", choice)
            backend, load_error = select_backend_with_reason(cfg)
            if backend is not None:
                load_matching_calibration(backend, cfg)
            return cls(backend, load_error)
        except Exception as exc:  # noqa: BLE001 - build must never fail a run
            _log.warning("decision backend selection failed: %s", exc)
            return cls()

    def available(self) -> bool:
        return self._backend is not None

    def _threshold_for(self, qid: str) -> float:
        return QUESTION_THRESHOLDS.get(qid, self._threshold)

    def decide(self, state, questions: dict) -> dict[str, Decision]:
        """Decide every question. Synchronous: laya's forward pass blocks.

        Async-loop callers must offload via ``asyncio.to_thread(engine.decide, ...)``.

        Questions are grouped by their per-question act threshold
        (``QUESTION_THRESHOLDS``) and each group predicted at its own
        ``min_confidence``, because laya applies one threshold per predict call.
        A failing group abstains without taking down the others.

        Each group's call also carries laya's own count of the state it dropped
        (OPEN-238), read through ``predict_with_usage`` where the backend has it;
        a backend with only ``predict`` reports none, and the count is None.
        """
        if self._backend is None:
            return _unavailable(questions)
        name = self._backend.name
        groups: dict[float, dict] = {}
        for qid, q in questions.items():
            groups.setdefault(self._threshold_for(qid), {})[qid] = q
        out: dict[str, Decision] = {}
        for threshold, group in groups.items():
            try:
                result, usage = _predict(self._backend, state, group, threshold)
            except Exception as exc:  # noqa: BLE001 - one bad call must not end the run
                _log.warning("decision call failed (%s): %s", type(exc).__name__, exc)
                out.update(_unavailable(group))
                continue
            for qid, q in group.items():
                out[qid] = to_decision(
                    qid,
                    _qdict(q).get("type", "?"),
                    (result or {}).get(qid) or {},
                    name,
                    usage=usage,
                )
        return out


def _predict(backend: DecideBackend, state, group: dict, threshold: float):
    """``(answers, usage)`` for one call; usage is None when the backend has none."""
    with_usage = getattr(backend, "predict_with_usage", None)
    if callable(with_usage):
        return with_usage(state, group, threshold)
    return backend.predict(state, group, threshold), None


from rudra.decide.normalize import to_decision  # noqa: E402 - normalize imports Decision
