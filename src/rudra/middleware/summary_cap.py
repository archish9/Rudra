"""Cap the compaction summary's output length (OPEN-191).

**This module is interim. OPEN-195 deletes it.** When the post-compaction
context is assembled from `facts.json` / `ledger.json` / `AGENTS.md` /
MemPalace instead of generated, there is no summary call left to cap. Keep
this one factory, one switch, no behaviour spread across files, so removal is
deleting this file and two one-line appends.

**What it caps and why.** deepagents hands each agent's role model to
`create_summarization_middleware` (`graph.py:673`/`:758`/`:843`), and that
middleware's `self.model.invoke(...)`
(`langchain/agents/middleware/summarization.py:816`, async `:842`) carries no
output bound -- the summary decodes to whatever length the model stops at. The
three measured summaries were 555 / 595 / 595 tokens; at 0.504 s/token that is
~885 s, 79 % of the whole compaction cost on Vaayu, where output length is the
most expensive thing. A 250-token cap makes it ~380 s. Nothing on the server
can touch output length; only Rudra can, by asking for fewer tokens.

**The seam, not a monkeypatch.** The returned middleware's `.name` is
`"SummarizationMiddleware"`, so passing it in `create_deep_agent(middleware=)`
makes `_apply_custom_middleware` (`graph.py:883`) REPLACE deepagents' own by
name rather than join it -- the same public seam `middleware/memory_prompt.py`
uses, pinned in `tests/test_deepagents_contract.py`. A join would summarise
twice.

**The cap reaches the WIRE correctly.** The override goes through
`ProviderEntry.bind_output_cap`, which places it on the same field the role
caps use -- `extra_body["max_tokens"]` on the self-hosted providers (OPEN-200:
a top-level `max_tokens` is serialised as `max_completion_tokens`, which Vaayu
ignores, so a cap set the ordinary way would be a no-op on the target engine).
This also wins over OPEN-190's role default already on the model (§11.5): an
explicit override beats the role/provider default, which is what
`bind_output_cap` overwriting the same key gives.
"""

from __future__ import annotations

from typing import Any

from deepagents.middleware.summarization import create_summarization_middleware

from rudra.llm.providers import PROVIDERS

SUMMARY_MIDDLEWARE_NAME = "SummarizationMiddleware"
"""The name the replacement matches on. Verified: the deepagents wrapper
declares `serialized_name = "SummarizationMiddleware"` and its `.name` property
returns the same (`deepagents/middleware/summarization.py:491`), pinned in
`tests/test_deepagents_contract.py`."""

DEFAULT_SUMMARY_MAX_TOKENS = 250
"""§7/OPEN-190's table: the compaction summary's budget. Also the config
default (`[agent] summary_max_tokens`)."""


def capped_summarization_middleware(
    model: Any, backend: Any, *, max_tokens: int, provider: str
) -> Any:
    """A `SummarizationMiddleware` whose summary model is capped at `max_tokens`.

    Pass the result in `create_deep_agent(middleware=[...])`: it replaces
    deepagents' own summarizer by name.

    `max_tokens <= 0` means no override -- the model keeps whatever cap it
    already carried and the middleware behaves exactly as deepagents' own. That
    is the switch's "off" position (`[agent] summary_max_tokens = 0`), the
    pre-change behaviour the measured A/B needs.

    `provider` is the role's provider name; it selects the wire field the cap
    rides (`ProviderEntry.bind_output_cap`). An unknown provider is left
    uncapped rather than raising -- bookkeeping, and a run, must not die on a
    name lookup.
    """
    entry = PROVIDERS.get(provider)
    if max_tokens > 0 and entry is not None:
        model = entry.bind_output_cap(model, max_tokens)
    return create_summarization_middleware(model, backend)


__all__ = [
    "DEFAULT_SUMMARY_MAX_TOKENS",
    "SUMMARY_MIDDLEWARE_NAME",
    "capped_summarization_middleware",
]
