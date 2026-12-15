"""A subagent's system prompt must render byte-identically for identical state.

The Vaayu prefix cache keys on the prompt bytes; a re-render that differs
(unsorted listing, timestamp) cold-prefills every turn of a stream.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rudra.facts import FactStore
from rudra.subagents.build import _prompt_for, _static_prompt_for
from rudra.subagents.registry import PROJECT_PATH_TOKEN, REGISTRY


def _facts(mapping: dict[str, str]) -> FactStore:
    store = FactStore()
    for key, value in mapping.items():
        store.record(key, value, why="test", source="inferred")
    return store


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_prompt_renders_identically_twice(name, tmp_path):
    for rel in ("b/two.py", "a/one.py", "c.txt", "a/z.py"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n")
    facts = FactStore()
    context = SimpleNamespace(project_path=tmp_path, facts=facts)
    spec = REGISTRY[name]
    a = _prompt_for(spec, context, "do the thing")
    b = _prompt_for(spec, context, "do the thing")
    assert a == b


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_the_static_head_is_identical_across_changed_state(name, tmp_path):
    """The stronger claim OPEN-194 needs: the head the prefix cache borrows is
    byte-identical even when facts and the file tree have changed between two
    dispatches -- which is every fresh coder/tester invocation."""
    spec = REGISTRY[name]
    a = _static_prompt_for(
        spec, SimpleNamespace(project_path=tmp_path, facts=_facts({"lang": "python"}))
    )
    (tmp_path / "new.py").write_text("y = 2\n")
    b = _static_prompt_for(
        spec, SimpleNamespace(project_path=tmp_path, facts=_facts({"lang": "rust"}))
    )
    assert a == b


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_the_static_head_renders_the_project_path_token_away(name, tmp_path):
    out = _static_prompt_for(
        REGISTRY[name], SimpleNamespace(project_path=tmp_path, facts=FactStore())
    )
    assert PROJECT_PATH_TOKEN not in out
