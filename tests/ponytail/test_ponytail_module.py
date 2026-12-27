"""The ponytail module's helpers: the level switch and the coder's `Left out:` line."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

import rudra.ponytail
from rudra.ponytail import (
    is_on,
    left_out_line,
    level_of,
    says_nothing,
    without_left_out_lines,
)


@pytest.mark.parametrize("cfg", [None, SimpleNamespace(), SimpleNamespace(agent=SimpleNamespace())])
def test_a_missing_switch_is_off(cfg):
    assert level_of(cfg) == "off"


@pytest.mark.parametrize("level", ["off", "full", "ultra"])
def test_level_of_reads_the_switch(level):
    assert level_of(SimpleNamespace(agent=SimpleNamespace(ponytail=level))) == level


def test_is_on():
    assert is_on("full") and is_on("ultra") and not is_on("off")


@pytest.mark.parametrize(
    "text, value",
    [
        ("Left out: the CSV export\nI wrote app.py.", "the CSV export"),
        ("**Left out:** nothing\nI wrote app.py.", "nothing"),
        ("- Left out: retries\nDone.", "retries"),
        ("left out: nothing.\nDone.", "nothing."),
        ("I wrote app.py.\nLeft out: a\nLeft out: b", "a"),  # the FIRST line
        # OPEN-220: markup around the prefix, not only before it.
        ("**Left out**: nothing\nDone.", "nothing"),
        ("## Left out: nothing\nDone.", "nothing"),
        ("**Left out: nothing**\nDone.", "nothing"),
        ("1. Left out: retries", "retries"),
        # OPEN-220: the value is kept verbatim -- never stripped into a different word.
        ("Left out: `__repr__`", "`__repr__`"),
        ("Left out: **bold** and *x*", "**bold** and *x*"),
        ("Left out: nothing. I created app.py.", "nothing. I created app.py."),
    ],
)
def test_left_out_line_reads_the_first_matching_line(text, value):
    assert left_out_line(text) == value


@pytest.mark.parametrize("text", ["I wrote app.py.", "Nothing was left out: all done.", ""])
def test_no_left_out_line(text):
    assert left_out_line(text) is None


def test_without_left_out_lines_drops_every_one():
    assert without_left_out_lines("Left out: x\nI wrote it.\n**Left out:** y") == "I wrote it."


@pytest.mark.parametrize(
    "text, kept",
    [
        # OPEN-220: a one-line reply keeps what follows its first sentence.
        (
            "Left out: nothing. Let me check the project structure.",
            "Let me check the project structure.",
        ),
        ("**Left out**: x\nI wrote it.", "I wrote it."),
        ("## Left out: x\nI wrote it.", "I wrote it."),
    ],
)
def test_without_left_out_lines_keeps_the_rest_of_a_one_line_reply(text, kept):
    assert without_left_out_lines(text) == kept


@pytest.mark.parametrize(
    "value, nothing",
    [
        ("nothing", True),
        ("Nothing.", True),
        ("none", True),
        ("", True),
        ("the CSV export", False),
        # OPEN-220: quotes and markup around the word, and prose after it.
        ('"nothing"', True),
        ("*nothing*", True),
        ("`none`", True),
        ("nothing. I created app.py.", True),
        ("retries, e.g. on 502.", False),
    ],
)
def test_says_nothing(value, nothing):
    assert says_nothing(value) is nothing


def test_the_module_imports_nothing_from_rudra():
    tree = ast.parse(Path(rudra.ponytail.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("rudra")
        if isinstance(node, ast.Import):
            assert not any(alias.name.startswith("rudra") for alias in node.names)


LICENCE_SHA256 = "fb1bc6909ac3ef82d5c22106e32ef682b0cff66788fa915fb9b53b15c9d2f3ab"


def test_the_licence_ships_verbatim():
    """MIT requires the copyright and permission notice to travel with the copy."""
    path = Path(rudra.ponytail.__file__).parent / "LICENSE"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == LICENCE_SHA256
