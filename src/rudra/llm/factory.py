"""Build a chat model for a role, for any provider.

This is the only module in Rudra that calls init_chat_model or imports a
provider package's concept of a model. Everything else asks for a role.

Why not deepagents' resolve_model: it accepts only the spec
(deepagents/_models.py:35), so per-role base_url, temperature, and profile
cannot ride it. Why not register_provider_profile: its registry is keyed
globally by provider or provider:model, so two roles pointing at the same
model would overwrite each other's kwargs. Composing at the call site gets
the built-in profiles with no global writes and no role collisions.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

from langchain.chat_models import init_chat_model

from rudra.compat.version_guard import require_deepagents_attr
from rudra.config import get_config
from rudra.context.budget import effective_context_tokens
from rudra.llm.errors import MissingApiKeyError, ModelCapabilityError, UnknownProviderError
from rudra.llm.providers import PROVIDERS

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    from rudra.config import Config, ModelConfig

logger = logging.getLogger(__name__)

# OPEN-190 / §11.6: Rudra's per-role output caps live on the self-hosted
# ProviderEntries, keyed by role (llm/providers.py). The [agent] output_caps
# switch turns RUDRA's caps off for a measured A/B WITHOUT discarding a
# max_output_tokens the user wrote themselves -- build_kwargs checks the
# user's value before any role cap, so the only lever it exposes is the role
# name. "Off" therefore asks for a role the cap mapping deliberately does not
# hold, falling straight through to the user's value or to the provider's own
# default. build_kwargs stays ignorant of the config, as the plan requires.
_UNCAPPED_ROLE = "__output_caps_disabled__"


def _cap_role(config: Config, role: str) -> str:
    """The role name the cap is resolved under: `role`, or none with caps off."""
    return role if config.agent.output_caps else _UNCAPPED_ROLE


def output_cap_for(role: str, cfg: Config | None = None) -> int | None:
    """The output cap `build_model(role)` sends, or None when it sends none.

    OPEN-258: meta.json records this, because an archive otherwise shows which
    cap was in force only when a reply hit it. It resolves through the same
    `_cap_role` and `_resolve_max_output` as `build_kwargs`, and under the same
    condition `build_kwargs` emits on (`tests/llm/test_output_caps.py` pins it
    against the wire). An unknown provider is None: `build_model` raises there.
    """
    config = cfg or get_config()
    settings = config.model_for(role)
    entry = PROVIDERS.get(settings.provider)
    if entry is None or entry.max_output_kwarg is None:
        return None
    return entry._resolve_max_output(settings, _cap_role(config, role))


def _apply_provider_profile():
    """Resolve deepagents' beta provider-profile helper.

    A1.37: `deepagents.profiles` is beta-flagged, so this joins the U.4
    monkeypatch and the U.13 private import behind the version guard. A
    deepagents bump that moves or renames it fails here, legibly, instead of
    silently dropping the provider kwargs it injects.
    """
    return require_deepagents_attr(
        "deepagents.profiles.provider.provider_profiles",
        "apply_provider_profile",
        "A1.37",
    )


def _resolve_api_key(role: str, settings: ModelConfig) -> str:
    """The key for this role: the literal one if set, else the named variable.

    `api_key` is checked first because it is the more specific statement --
    a user who wrote the key into config meant that key, and silently
    preferring a stale environment variable over it would be the "which
    source won?" defect the whole loader exists to prevent (OPEN-6).

    The value still never enters a message, a log line, or a repr: the
    errors here name variables only (C1.5), and `ModelConfig.api_key` is
    `repr=False`.
    """
    if settings.api_key:
        return settings.api_key
    if not settings.api_key_env:
        raise MissingApiKeyError(role, f"RUDRA_{role.upper()}_API_KEY_ENV (or RUDRA_API_KEY_ENV)")
    value = os.getenv(settings.api_key_env)
    if not value:
        raise MissingApiKeyError(role, settings.api_key_env)
    return value


def build_model(
    role: str,
    cfg: Config | None = None,
    *,
    session_id: str | None = None,
    advertised_window: int | None = None,
) -> BaseChatModel:
    """Construct the chat model for `role`.

    Makes no network call — LangChain chat model constructors do no I/O.
    Every failure mode raises before inference could start (C1.7).

    Args:
        role: `planner`, `coder`, or any name; unknown roles use `default`.
        cfg: Config to read from. Defaults to the process-wide one; tests
            pass an explicit Config instead of monkeypatching os.environ.
        session_id: Per-stream id sent as `extra_body={"session_id": ...}` to
            providers with `accepts_session_id`; silently ignored by others.
        advertised_window: the SAFE WINDOW this role's endpoint advertised
            (safe_window_for's output), resolved ONCE at run start (OPEN-188's
            `endpoint_hints`) and threaded down -- `build_model` must not probe
            it, which is why it is a parameter. Honoured only when `[agent]
            window_from_server` is on (OPEN-193); `None`, or the switch off,
            leaves the raw `context_tokens` path byte-identical.

    Returns:
        A resolved BaseChatModel.

    Raises:
        UnknownProviderError: configuration named an unimplemented provider.
        MissingApiKeyError: the provider needs a key and the named variable
            is unset.
        ModelCapabilityError: the model's profile reports tool_calling=False.
    """
    config = cfg or get_config()
    settings = config.model_for(role)

    try:
        entry = PROVIDERS[settings.provider]
    except KeyError:
        raise UnknownProviderError(settings.provider, tuple(PROVIDERS)) from None

    spec = f"{entry.lc_prefix}:{settings.model}"

    role_kwargs: dict[str, Any] = entry.build_kwargs(settings, role=_cap_role(config, role))
    if entry.needs_api_key:
        role_kwargs["api_key"] = _resolve_api_key(role, settings)

    # U.9: deepagents' built-in provider profiles supply their kwargs first
    # and our role kwargs win on collision — which is how openai_compatible
    # suppresses use_responses_api (A1.38).
    kwargs = _apply_provider_profile()(spec, role_kwargs)

    model = init_chat_model(spec, **kwargs)

    # C1.4a: deepagents' compute_summarization_defaults switches from a fixed
    # 170k trigger to ("fraction", 0.85) only when this key is an int. Merge
    # rather than replace — hosted providers ship a populated profile whose
    # tool_calling key the check below reads.
    #
    # OPEN-193: the window is now a function of what the server advertises. The
    # advertised safe window is routed only when [agent] window_from_server is on;
    # off, `advertised` is None and effective_context_tokens returns exactly
    # settings.context_tokens -- so the raw-key path is byte-identical and the
    # switch is a real A/B.
    advertised = advertised_window if config.agent.window_from_server else None
    effective = effective_context_tokens(config, role, advertised=advertised)
    if effective is not None:
        model = model.model_copy(
            update={
                "profile": {
                    **(model.profile or {}),
                    "max_input_tokens": effective,
                }
            }
        )

    # Vaayu keys its cross-turn prefix cache on session_id, read off the
    # request body. Only OpenAI-wire providers accept extra_body; the rest
    # ignore the id, keeping Rudra provider-agnostic.
    if session_id is not None and entry.accepts_session_id:
        model = model.model_copy(
            update={
                "extra_body": {
                    **(getattr(model, "extra_body", None) or {}),
                    "session_id": session_id,
                }
            }
        )

    # C1.7. Three-state: False refuses, True proceeds, absent proceeds.
    # Every local model reports profile=None, so absent must not mean "no".
    if (model.profile or {}).get("tool_calling") is False:
        raise ModelCapabilityError(role, settings.model)

    # A1.35 data: harness profiles cannot match an instance whose identifier
    # carries a colon. Recording what we actually resolved gives U.10 real
    # data instead of a re-derivation.
    logger.debug(
        "built model role=%s spec=%s provider=%s identifier=%s",
        role,
        spec,
        settings.provider,
        getattr(model, "model_name", None) or getattr(model, "model", None),
    )
    return model
