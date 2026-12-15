"""대용량 문서 색인 = Databricks AI Search (Delta Sync index · managed embeddings).

The retriever is the existing ``harness.knowledge.search`` (no behaviour change — the 245 s e2e and the search
evaluation job keep their scores): native ``query_index`` with HYBRID · ANN · FULL_TEXT, managed reranker, exact
``doc_code`` match first, ``allowed_groups`` array filter from the verified caller groups, neighbours.
``ctx`` = the request user's WorkspaceClient (OBO) — UC permissions on the index apply as well.
"""

from __future__ import annotations

from collections.abc import Iterable

from harness import knowledge
from harness.engines.base import EngineBlock
from harness.knowledge import Hit, Rewriter


class AiSearchEngine:
    name = "ai_search"

    @staticmethod
    def _block(b: EngineBlock) -> knowledge.Block:
        if not b.index:
            raise ValueError(f"block {b.name}: AI Search index is not set")
        return knowledge.Block(name=b.name, index=b.index, columns=b.columns, acl_column=b.acl_column,
                               display_name=b.display_name)

    def search(self, ctx, block: EngineBlock, retrieval: dict | None, question: str, groups: Iterable[str], *,
               rewriter: Rewriter | None = None) -> list[Hit]:
        return knowledge.search(ctx, self._block(block), retrieval, question, groups, rewriter=rewriter)

    def status(self, ctx, block: EngineBlock) -> dict:
        try:
            idx = ctx.vector_search_indexes.get_index(block.index)
        except Exception as e:  # noqa: BLE001 — status is informational
            return {"engine": self.name, "ready": False, "state": "error", "detail": f"{type(e).__name__}: {str(e)[:200]}"}
        st = getattr(idx, "status", None)
        return {"engine": self.name, "ready": bool(getattr(st, "ready", False)),
                "rows": getattr(st, "indexed_row_count", None), "state": getattr(st, "detailed_state", None) or
                ("ready" if getattr(st, "ready", False) else "indexing"), "object": block.index}
