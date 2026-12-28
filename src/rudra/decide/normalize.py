"""Raw laya answer dict -> Decision. Never acts on a missing gate signal."""

from __future__ import annotations

from rudra.decide.engine import Decision


def _count(value: object) -> int | None:
    """A token count as laya reports it, or None. A bool is not a count."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _truncation(qid: str, usage: object) -> tuple[int | None, int | None, bool | None]:
    """laya's own ``(state_tokens, state_tokens_dropped, truncated)`` for ``qid``.

    Read off the call's ``usage`` (laya-mlx 0.8.1 ``runtime.py:774-784``).
    Anything missing or malformed is None -- "not measured" -- so a wrong
    shape can never be recorded as "nothing dropped" (OPEN-238).
    """
    if not isinstance(usage, dict):
        return None, None, None
    names = usage.get("truncated_questions")
    truncated = qid in names if isinstance(names, (list, tuple)) else None
    return _count(usage.get("state_tokens")), _count(usage.get("state_tokens_dropped")), truncated


def to_decision(qid: str, kind: str, raw: dict, backend: str, *, usage: object = None) -> Decision:
    value = raw.get(kind)
    answer_confidence = raw.get("answer_confidence")
    passed = raw.get("abstention") == "passed"
    # A missing gate signal (no abstention key, no confidence, no answer)
    # means abstain: never act blind.
    abstain = not passed or answer_confidence is None or value is None
    state_tokens, dropped, truncated = _truncation(qid, usage)
    return Decision(
        question_id=qid,
        kind=kind,
        value=value,
        probabilities=raw.get("probabilities"),
        prediction_set=None,  # laya emits none; deliberately not derived
        abstain=abstain,
        route="auto" if passed else "review",
        # Decision.confidence is a float; None is stored as 0.0 and `abstain`
        # carries the real signal.
        confidence=0.0 if answer_confidence is None else float(answer_confidence),
        backend=backend,
        state_tokens=state_tokens,
        state_tokens_dropped=dropped,
        truncated=truncated,
    )
