"""Knowledge engines — ``search_documents`` over every document block, whatever engine each block runs on.

- same tool name (``search_documents``), same result (``Hit`` → numbered evidence text), one RETRIEVER span with the
  blocks · engines in its inputs (MLflow retrieval judges work unchanged)
- permission: verified caller groups go to every adapter; no group → no search
- several blocks (or engines) → per-block search → RRF merge → per-document cap → top_k (same as before)

The shell test API, the compare job and the harness tool use this module (one implementation, same scores).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from typing import Any

from harness.engines.ai_search import AiSearchEngine
from harness.engines.base import EngineBlock, KnowledgeEngine, blocks_from_spec, hit_dict, names_of
from harness.knowledge import Hit, Rewriter, finalize, format_hits, retrieval_defaults, rrf

__all__ = ["EngineBlock", "KnowledgeEngine", "Registry", "blocks_from_spec", "hit_dict", "names_of", "search_many",
           "langchain_tools", "default_registry"]


class Registry:
    """Engine name → adapter. Lakebase is created lazily (needs the runtime's workspace client for credentials)."""

    def __init__(self, engines: dict[str, KnowledgeEngine] | None = None,
                 app_client_factory: Callable[[], Any] | None = None) -> None:
        self._engines: dict[str, KnowledgeEngine] = dict(engines or {"ai_search": AiSearchEngine()})
        self._app = app_client_factory

    def get(self, name: str) -> KnowledgeEngine:
        if name not in self._engines and name == "lakebase":
            from harness.engines.lakebase import LakebaseEngine, PgConnector

            factory = self._app or _default_app_client
            self._engines[name] = LakebaseEngine(PgConnector(factory))
        if name not in self._engines:
            raise KeyError(f"no adapter for engine {name!r}")
        return self._engines[name]


def _default_app_client():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


_DEFAULT: Registry | None = None


def default_registry() -> Registry:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Registry()
    return _DEFAULT


def search_many(user_client, blocks: list[EngineBlock], retrievals: dict[str, dict | None], question: str,
                groups: Iterable[str], *, rewriter: Rewriter | None = None,
                registry: Registry | None = None) -> list[Hit]:
    reg = registry or default_registry()
    groups = list(groups)
    lists = [reg.get(b.engine).search(user_client, b, retrievals.get(b.name), question, groups, rewriter=rewriter)
             for b in blocks]
    if len(lists) == 1:
        return lists[0]
    r = retrieval_defaults(retrievals.get(blocks[0].name) if blocks else None)
    pinned = [h for hits in lists for h in hits if h.via == "code_match"]
    return finalize(rrf(lists), r, pinned)


def langchain_tools(knowledge: list[dict], user_client, groups: Iterable[str], *, rewriter: Rewriter | None = None,
                    registry: Registry | None = None, app_client_factory: Callable[[], Any] | None = None) -> list:
    """Drop-in for ``harness.knowledge.langchain_tools`` with engine routing (v1 plans → AI Search, unchanged)."""
    import asyncio

    import mlflow
    from langchain_core.tools import StructuredTool
    from mlflow.entities import Document, SpanType

    blocks, retrievals = blocks_from_spec(knowledge, os.environ.get("AS_KNOWLEDGE_DEFAULT_ENGINE", "ai_search"))
    if not blocks:
        return []
    groups = sorted(set(groups))
    reg = registry or (Registry(app_client_factory=app_client_factory) if app_client_factory else default_registry())

    async def _search(question: str) -> str:
        with mlflow.start_span(name="knowledge.search", span_type=SpanType.RETRIEVER) as sp:
            sp.set_inputs({"question": question, "blocks": [b.index or b.pg_table or b.name for b in blocks],
                           "engines": sorted({b.engine for b in blocks})})
            hits = await asyncio.to_thread(search_many, user_client, blocks, retrievals, question, groups,
                                           rewriter=rewriter, registry=reg)
            sp.set_outputs([Document(page_content=h.text, id=h.chunk_id,
                                     metadata={"doc_uri": h.path, "doc_title": h.doc_title, "doc_code": h.doc_code,
                                               "via": h.via, "engine": next((b.engine for b in blocks if b.name == h.block), "")}
                                     ).to_dict() for h in hits])
            return format_hits(hits)

    names = ", ".join(b.display_name or b.name for b in blocks)
    return [StructuredTool.from_function(
        coroutine=_search, name="search_documents",
        description=f"사내 문서({names})에서 질문과 관련된 근거 단락을 찾는다. 규정 · 지침 · 절차 질문에 먼저 사용한다.")]
