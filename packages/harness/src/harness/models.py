"""Model selection — project default · fixed (직접 선택) · auto_tier (저비용 우선), every call via Unity Gateway.

Native first: each attempt is a Unity Gateway model service call with the **caller's** token, so the service's own
routing · fallbacks (GA, up to 5, 429 · 5xx), per-user rate limits, budgets and ``system.ai_gateway.usage`` apply. The
harness only adds the *agent-level* order on top: when one service still fails (or the caller may not use it), the
next one in ``agent_spec.engines.model_chain`` is tried (LangChain ``ModelFallbackMiddleware``). Choosing by question
difficulty has no native feature and is not done (tier order only).
"""

from __future__ import annotations

import logging
from typing import Any

from agent_spec.engines import model_chain

log = logging.getLogger(__name__)


def chain_of(plan_model: dict) -> list[str]:
    """Ordered model services for this plan (``chain`` written at publish wins; otherwise derived)."""
    chain = model_chain(plan_model, plan_model.get("allowed") or [], plan_model.get("service"))
    return chain or [plan_model["service"]]


GATEWAY_TAGS_HEADER = "Databricks-Ai-Gateway-Request-Tags"  # docs: ai-gateway/request-tagging → usage.request_tags


def gateway_headers(tags: dict[str, str] | None) -> dict[str, str]:
    """Request tags on every Unity AI Gateway model call (JSON object of string → string). Lands in
    ``system.ai_gateway.usage.request_tags`` (+ inference tables), so cost · usage split per agent · version · channel."""
    import json

    clean = {str(k): str(v)[:256] for k, v in (tags or {}).items() if v not in (None, "")}
    return {GATEWAY_TAGS_HEADER: json.dumps(clean, ensure_ascii=False, separators=(",", ":"))} if clean else {}


def chat_model(endpoint: str, plan_model: dict, user_client, tags: dict[str, str] | None = None):
    from databricks_agentkit import workspace_headers
    from databricks_agentkit.langgraph.messages import gateway_messages
    from databricks_langchain import ChatDatabricks

    extra = gateway_headers(tags)

    class _RoutedChatDatabricks(ChatDatabricks):
        def _get_client_kwargs(self) -> dict[str, Any]:
            kwargs = super()._get_client_kwargs()
            if headers := {**workspace_headers(), **extra}:
                kwargs["default_headers"] = headers
            return kwargs

        def _prepare_inputs(self, messages, *args, **kwargs):
            return super()._prepare_inputs(gateway_messages(messages), *args, **kwargs)

    kw: dict[str, Any] = {"max_tokens": plan_model.get("max_tokens", 2048)}
    if plan_model.get("temperature") is not None:
        kw["temperature"] = plan_model["temperature"]
    return _RoutedChatDatabricks(endpoint=endpoint, workspace_client=user_client, use_ai_gateway=True, **kw)


def primary(plan_model: dict, user_client, tags: dict[str, str] | None = None):
    return chat_model(chain_of(plan_model)[0], plan_model, user_client, tags)


def fallback_middleware(plan_model: dict, user_client, tags: dict[str, str] | None = None) -> list:
    """``[ModelFallbackMiddleware(next, …)]`` for chain[1:], empty when there is a single model service."""
    chain = chain_of(plan_model)
    if len(chain) == 1:
        return []
    try:
        from langchain.agents.middleware import ModelFallbackMiddleware
    except ImportError:  # older langchain → primary only (Gateway service fallbacks still apply)
        log.warning("ModelFallbackMiddleware unavailable — agent-level fallbacks off")
        return []
    return [ModelFallbackMiddleware(*[chat_model(e, plan_model, user_client, tags) for e in chain[1:]])]


def trace_attrs(plan_model: dict) -> dict[str, str]:
    """Trace tags: selection mode and the ordered chain (which one answered is in ``system.ai_gateway.usage``)."""
    return {"agent_studio.model_mode": plan_model.get("mode") or "project_default",
            "agent_studio.model_chain": ",".join(chain_of(plan_model))}
