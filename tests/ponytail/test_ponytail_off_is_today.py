"""`ponytail = "off"` renders every prompt exactly as before OPEN-216 (design §6, A4).

The golden files were captured from the tree BEFORE any ponytail change. They are
the only thing that makes the off-vs-ultra live A/B honest. Never regenerate them.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from rudra.agent.planner_agent import STAGES, build_planner_prompt
from rudra.subagents.build import _static_prompt_for
from rudra.subagents.registry import REGISTRY

GOLDEN = Path(__file__).parent / "golden"
# A str, not a Path: str(Path("/x")) is "\\x" on Windows and the files would differ.
PROJECT = "/golden/project"


def render(level: str) -> dict[str, str]:
    """Every prompt OPEN-216 can change, rendered at `level`, keyed by golden name."""
    ctx = SimpleNamespace(
        project_path=PROJECT, cfg=SimpleNamespace(agent=SimpleNamespace(ponytail=level))
    )
    out = {name: _static_prompt_for(REGISTRY[name], ctx) for name in sorted(REGISTRY)}
    for stage in STAGES:
        for can_ask in (True, False):
            for can_read in (True, False):
                key = f"planner-{stage}-ask{int(can_ask)}-read{int(can_read)}"
                out[key] = build_planner_prompt(
                    "GOLDEN REQUEST",
                    PROJECT,
                    None,
                    stage=stage,
                    can_ask=can_ask,
                    max_questions=5,
                    can_read=can_read,
                    stable_head=True,
                    ponytail=level,
                )
    return out


def write_golden() -> None:
    """Task 1 only: capture today's prompts. Running it again defeats the pin."""
    GOLDEN.mkdir(exist_ok=True)
    for name, text in render("off").items():
        (GOLDEN / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")


@pytest.mark.parametrize("name", sorted(p.stem for p in GOLDEN.glob("*.txt")))
def test_off_renders_todays_prompts_byte_for_byte(name):
    assert render("off")[name] == (GOLDEN / f"{name}.txt").read_text(encoding="utf-8")


def test_every_rendered_prompt_has_a_golden_file():
    assert set(render("off")) == {p.stem for p in GOLDEN.glob("*.txt")}
