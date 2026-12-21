"""`is_context_overflow`: a window refusal, told apart from a flap (item 1b).

Rudra overshot a window Vaayu advertised and the server refused with
`ContextTooLong` (HTTP 400; `HANDOFF-VAAYU-WINDOW-SERVABLE-2026-12-21` §5). That
refusal, and Rudra's own local `PromptTooLong` (the pre-send ceiling, item 1a),
are one condition the loop must handle deliberately -- NOT a transient flap, so
`is_transient` must stay False for them, or a retry would replay the same
oversized prompt into the same 400.
"""

from __future__ import annotations

import pytest

from rudra.llm.retry import is_context_overflow, is_transient
from rudra.middleware.summary_cutoff import PromptTooLong


class _Status(Exception):
    def __init__(self, code: int, message: str = "") -> None:
        super().__init__(message or f"status {code}")
        self.status_code = code


def test_the_local_prompt_too_long_is_a_context_overflow() -> None:
    assert is_context_overflow(PromptTooLong(size=33381, ceiling=30768, role="coder")) is True


def test_a_server_context_refusal_is_a_context_overflow() -> None:
    """Vaayu's verbatim body (handoff §5): a 400 that names the window."""
    err = _Status(
        400,
        "prompt is 33381 tokens but this model's derived context window is 32768 "
        "tokens, leaving no room to generate. Shorten the prompt.",
    )
    assert is_context_overflow(err) is True


@pytest.mark.parametrize(
    "message",
    [
        "Error code: 400 - ContextTooLong",
        "This model's maximum context length is 32768 tokens",
        "context window exceeded",
    ],
)
def test_other_context_refusal_phrasings_are_recognised(message: str) -> None:
    assert is_context_overflow(_Status(400, message)) is True


def test_an_ordinary_bad_request_is_not_a_context_overflow() -> None:
    """A 400 that is NOT about the window stays a plain client error, so the
    loop does not treat an unrelated bad request as a window refusal."""
    assert is_context_overflow(_Status(400, "invalid 'tools': unknown field")) is False


@pytest.mark.parametrize("code", [429, 500, 502, 503])
def test_a_transient_status_is_not_a_context_overflow(code: int) -> None:
    assert is_context_overflow(_Status(code, "context window")) is False


def test_an_unrelated_reduce_the_length_400_is_not_overflow() -> None:
    """A 400 advising to shorten a FIELD is not a window refusal. The broad
    'reduce the length' phrasing was dropped so this routes to the generic
    retry path, not retry-once-then-block."""
    assert is_context_overflow(_Status(400, "reduce the length of the 'name' field")) is False


def test_a_wrapped_prompt_too_long_is_still_classified() -> None:
    """Robustness: if the raise is surfaced wrapped (langgraph/async re-raise
    with `from`), the classification must still fire or 1b's handling is
    skipped and the overflow falls to the generic three-redo path."""
    outer = RuntimeError("planner node crashed")
    outer.__cause__ = PromptTooLong(size=40000, ceiling=30768, role="coder")
    assert is_context_overflow(outer) is True


def test_a_context_overflow_inside_an_exception_group_is_found() -> None:
    inner = _Status(400, "this model's derived context window is 32768 tokens")
    group = ExceptionGroup("task group failed", [ValueError("x"), inner])
    assert is_context_overflow(group) is True


def test_a_window_refusal_is_not_transient() -> None:
    """The load-bearing pin: `is_context_overflow` must not have widened
    `is_transient`. A window refusal retried verbatim fails the same way."""
    err = _Status(400, "derived context window is 32768 tokens")
    assert is_context_overflow(err) is True
    assert is_transient(err) is False
    assert is_transient(PromptTooLong(size=1, ceiling=0, role="coder")) is False
