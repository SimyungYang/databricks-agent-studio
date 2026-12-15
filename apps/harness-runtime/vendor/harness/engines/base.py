"""Knowledge engine contract — one tool name, one result shape, permission filter forced by the adapter.

docs/harness-native-mapping.md 4.4. Every adapter returns ``harness.knowledge.Hit`` (chunk id · text · score · doc code ·
title · path · position · page image · block · via), takes the caller's **verified** groups from the harness (never
from the model) and returns nothing when the caller has no group. Capabilities come from ``agent_spec.engines`` so the
screen locks, the R24 warnings and the adapters read one list.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from agent_spec import engines as catalog
from harness.knowledge import DEFAULT_COLUMNS, Hit, Rewriter

IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
SEARCH_COLUMNS = ("chunk_id", "path", "doc_code", "doc_title", "chunk_position", "chunk_to_retrieve", "page_image")


@dataclass(frozen=True)
class EngineBlock:
    """A document block as one engine sees it. The chunk Delta table is shared by every engine (4.5): AI Search keeps a
    Delta Sync index over it, Lakebase Search a synced table (+ embedding · ``tsvector`` columns) — switching engines
    re-indexes only, it never re-parses."""
    name: str
    engine: str
    display_name: str = ""
    index: str | None = None  # AI Search index UC name  <c>.<s>.kb_<b>_idx
    chunks_table: str | None = None  # shared chunk Delta table  <c>.<s>.kb_<b>_chunks
    pg_table: str | None = None  # Lakebase synced table  <schema>.kb_<b>_lb
    pg_bm25_index: str | None = None  # lakebase_bm25 index name  <schema>.kb_<b>_lb_bm25
    text_config: str = "tokenizer_ext.tokenizer_korean"
    embedding_model: str = "system.ai.qwen3-embedding-0-6b"
    columns: tuple[str, ...] = tuple(DEFAULT_COLUMNS)
    acl_column: str = "allowed_groups"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def capabilities(self) -> frozenset[str]:
        e = catalog.get("knowledge", self.engine)
        return e.capabilities if e else frozenset()


class KnowledgeEngine(Protocol):
    name: str

    def search(self, ctx: Any, block: EngineBlock, retrieval: dict | None, question: str, groups: Iterable[str], *,
               rewriter: Rewriter | None = None) -> list[Hit]: ...

    def status(self, ctx: Any, block: EngineBlock) -> dict: ...


def names_of(index_or_block: str) -> dict[str, str]:
    """Derived object names for one block (shared naming with jobs/data_rag_ingest: ``kb_<block>_<suffix>``).

    ``<c>.<s>.kb_regs_idx`` (v1 Spec form) → block ``regs``, chunks ``<c>.<s>.kb_regs_chunks``, Lakebase
    ``<s>.kb_regs_lb`` (+ ``_bm25`` · ``_ann`` indexes). A bare block id gives only the name."""
    if index_or_block.count(".") != 2:
        return {"name": index_or_block}
    cat, sch, leaf = index_or_block.split(".")
    name = leaf[3:-4] if leaf.startswith("kb_") and leaf.endswith("_idx") else leaf
    return {"name": name, "index": index_or_block, "chunks_table": f"{cat}.{sch}.kb_{name}_chunks",
            "pg_table": f"{sch}.kb_{name}_lb", "pg_bm25_index": f"{sch}.kb_{name}_lb_bm25"}


def blocks_from_spec(knowledge: list[dict], default_engine: str = "ai_search") -> tuple[list[EngineBlock], dict]:
    """Plan ``knowledge[]`` → blocks + retrieval per block name.

    Accepts the v1 form (``block`` = index UC name, no engine → ``ai_search``) and the resolved form written at publish
    (``block`` id + ``engine`` + ``index`` · ``pg_table`` · ``chunks_table`` …). Unknown engines are skipped."""
    blocks, retrievals = [], {}
    for k in knowledge or []:
        ref = str(k.get("block") or "")
        if not ref:
            continue
        derived = names_of(ref)
        engine = k.get("engine") or (default_engine if ref.count(".") == 2 else k.get("default_engine") or default_engine)
        if catalog.get("knowledge", engine) is None:
            continue
        fields = {f: k[f] for f in ("index", "chunks_table", "pg_table", "pg_bm25_index", "text_config",
                                    "embedding_model", "acl_column") if k.get(f)}
        b = EngineBlock(name=derived["name"], engine=engine, display_name=k.get("display_name") or derived["name"],
                        **{**{x: derived[x] for x in derived if x != "name"}, **fields})
        blocks.append(b)
        retrievals[b.name] = k.get("retrieval")
    return blocks, retrievals


def require_groups(groups: Iterable[str]) -> list[str]:
    """POC-27: no verified group → no search at all (same rule for every engine)."""
    return sorted({g for g in groups if g})


def hit_dict(h: Hit) -> dict:
    return {"chunk_id": h.chunk_id, "doc_title": h.doc_title, "doc_code": h.doc_code, "path": h.path,
            "position": h.position, "score": round(float(h.score), 4), "via": h.via, "block": h.block,
            "text": h.text[:400]}
