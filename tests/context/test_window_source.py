"""`window_source`: the tag that makes a baseline run self-describing (item 2).

Rudra's evidence recorded no declared or effective window -- only that the
`window_from_server` switch was on (handoff §6). This tag, beside the per-role
effective window in `meta.json`, says which input decided the number.
"""

from __future__ import annotations

from rudra.context.budget import window_source


def test_a_users_value_under_the_advert_stands() -> None:
    assert window_source(16384, 32768, fallback=False) == "user"


def test_a_users_value_over_the_advert_is_clamped() -> None:
    assert window_source(40000, 32768, fallback=False) == "user-clamped"


def test_no_user_value_takes_the_advertised_safe_window() -> None:
    assert window_source(None, 32768, fallback=False) == "advertised"


def test_no_user_value_on_a_server_without_a_safe_window_is_the_fallback() -> None:
    assert window_source(None, 24576, fallback=True) == "fallback"


def test_nothing_advertised_leaves_the_users_value_as_the_source() -> None:
    assert window_source(16384, None, fallback=False) == "user"


def test_nothing_declared_and_nothing_advertised_is_none() -> None:
    assert window_source(None, None, fallback=False) == "none"


def test_a_nonpositive_advert_counts_as_nothing_advertised() -> None:
    assert window_source(16384, 0, fallback=False) == "user"
    assert window_source(None, 0, fallback=True) == "none"
