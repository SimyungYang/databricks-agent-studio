"""Document knowledge blocks — search over a Databricks AI Search index with the Spec's ``Retrieval`` options.

One implementation used by both the harness (agent tool) and the search-evaluation job, so the scores the
builder compares are the scores the agent gets. Everything is a native AI Search query (``query_index``):

- mode: hybrid (default) · ann · full_text → ``query_type`` HYBRID · ANN · FULL_TEXT
- rerank (default off): managed reranker on ``rerank_columns``, ``candidates`` rows reranked → ``top_k``
- code_match (default on): code-like tokens in the question (e.g. HR-WK-010) are matched exactly on ``doc_code``
  first (POC-15: every mode ranked them 2–4th), then the normal search fills the rest
- ACL (POC-27): the caller's verified groups go into ``allowed_groups`` by harness code, never by the model;
  an empty group list means **no search at all**
- static filters, score threshold, max chunks per document, synonyms, query rewrite (callable supplied by the
  harness — the model call stays in the harness), multi-index (RRF merge)

Dependency-light: ``databricks-sdk`` only (imported lazily).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

DEFAULT_COLUMNS = ["chunk_id", "path", "doc_code", "doc_title", "chunk_position", "chunk_to_retrieve", "page_image"]
QUERY_TYPES = {"hybrid": "HYBRID", "ann": "ANN", "full_text": "FULL_TEXT"}
RRF_K = 60

Rewriter = Callable[[str, str, int], list[str]]  # (mode, question, n) -> queries


@dataclass(frozen=True)
class Block:
    """A document block as stored in the connection catalog (``data.connections.resource_ref`` = index)."""
    name: str
    index: str
    columns: tuple[str, ...] = tuple(DEFAULT_COLUMNS)
    acl_column: str = "allowed_groups"
    display_name: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> Block:
        return cls(name=d["name"], index=d["index"], columns=tuple(d.get("columns") or DEFAULT_COLUMNS),
                   acl_column=d.get("acl_column") or "allowed_groups", display_name=d.get("display_name") or "")


@dataclass
class Hit:
    chunk_id: str
    text: str
    score: float
    doc_code: str | None = None
    doc_title: str | None = None
    path: str | None = None
    position: int | None = None
    page_image: str | None = None
    block: str = ""
    via: str = "search"  # search | code_match | neighbor
    extra: dict[str, Any] = field(default_factory=dict)

    def doc_key(self) -> str:
        return self.path or self.doc_code or self.chunk_id


# ── option helpers (pure) ─────────────────────────────────────────────────────────
def retrieval_defaults(r: dict | None) -> dict:
    """Spec ``Retrieval`` defaults (agent_spec.v1.Retrieval) without importing pydantic."""
    base = {"mode": "hybrid", "rerank": False, "rerank_columns": ["chunk_to_retrieve", "doc_title"], "top_k": 8,
            "candidates": 50, "score_threshold": None, "static_filters": {}, "query_rewrite": "rewrite",
            "multi_query_n": 3, "synonyms_block": None, "expand": "neighbors", "expand_n": 1,
            "max_chunks_per_doc": 3, "code_match": True, "code_pattern": r"\b[A-Z]{2,}(?:-[A-Z0-9]{2,})+\b"}
    return base | {k: v for k, v in (r or {}).items() if v is not None or k == "score_threshold"}


def find_codes(question: str, pattern: str) -> list[str]:
    try:
        found = re.findall(pattern, question or "")
    except re.error:
        return []
    out: list[str] = []
    for f in found:
        f = f if isinstance(f, str) else f[0]
        if f and f not in out:
            out.append(f)
    return out[:5]


def parse_synonyms(block: str | None) -> list[list[str]]:
    """``재택=재택근무,집에서 일하기`` per line (``,`` also allowed as the first separator)."""
    groups = []
    for line in (block or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        terms = [t.strip() for t in re.split(r"[=,]", line) if t.strip()]
        if len(terms) >= 2:
            groups.append(terms)
    return groups


def expand_synonyms(question: str, block: str | None) -> str:
    extra: list[str] = []
    for terms in parse_synonyms(block):
        if any(t in question for t in terms):
            extra += [t for t in terms if t not in question and t not in extra]
    return question if not extra else f"{question} ({' '.join(extra)})"


def acl_filter(groups: Iterable[str], column: str = "allowed_groups") -> dict | None:
    gs = sorted({g for g in groups if g})
    return {column: gs} if gs else None


def merge_filters(*parts: dict | None) -> dict:
    out: dict = {}
    for p in parts:
        for k, v in (p or {}).items():
            if k in out and isinstance(out[k], list) and isinstance(v, list):  # same column twice → intersect
                out[k] = [x for x in out[k] if x in v]
            else:
                out[k] = v
    return out


def query_kwargs(block: Block, r: dict, text: str, filters: dict, num_results: int) -> dict:
    kw: dict[str, Any] = {"index_name": block.index, "columns": list(block.columns), "query_text": text,
                          "num_results": max(1, min(int(num_results), 200)),
                          "query_type": QUERY_TYPES.get(r["mode"], "HYBRID")}
    if filters:
        kw["filters_json"] = json.dumps(filters, ensure_ascii=False)
    if r.get("rerank"):
        from databricks.sdk.service.vectorsearch import RerankerConfig, RerankerConfigRerankerParameters

        cols = [c for c in r.get("rerank_columns") or [] if c in block.columns] or ["chunk_to_retrieve"]
        kw["reranker"] = RerankerConfig(model="databricks_reranker",
                                        parameters=RerankerConfigRerankerParameters(columns_to_rerank=cols))
    return kw


def rows_to_hits(resp, block: Block, via: str) -> list[Hit]:
    names = [c.name for c in (resp.manifest.columns or [])] if resp and resp.manifest else []
    out = []
    for row in (resp.result.data_array or []) if resp and resp.result else []:
        d = dict(zip(names, row))
        score = float(d.pop("score", row[-1] if row else 0) or 0)
        pos = d.get("chunk_position")
        out.append(Hit(chunk_id=str(d.get("chunk_id")), text=str(d.get("chunk_to_retrieve") or ""), score=score,
                       doc_code=d.get("doc_code"), doc_title=d.get("doc_title"), path=d.get("path"),
                       position=int(float(pos)) if pos not in (None, "") else None,
                       page_image=d.get("page_image") or None, block=block.name, via=via,
                       extra={k: v for k, v in d.items() if k.startswith("meta_")}))
    return out


def rrf(lists: list[list[Hit]], k: int = RRF_K) -> list[Hit]:
    """Reciprocal-rank fusion (same as AI Search's hybrid fusion) across queries or indexes."""
    score: dict[str, float] = {}
    first: dict[str, Hit] = {}
    for hits in lists:
        for rank, h in enumerate(hits):
            score[h.chunk_id] = score.get(h.chunk_id, 0.0) + 1.0 / (k + rank + 1)
            first.setdefault(h.chunk_id, h)
    return sorted(first.values(), key=lambda h: -score[h.chunk_id])


def finalize(hits: list[Hit], r: dict, pinned: list[Hit] | None = None) -> list[Hit]:
    """Pinned (exact code) hits first, then dedupe, threshold, cap per document, top_k."""
    out: list[Hit] = []
    seen: set[str] = set()
    per_doc: dict[str, int] = {}
    thr = r.get("score_threshold")
    cap = int(r.get("max_chunks_per_doc") or 3)
    for h in [*(pinned or []), *hits]:
        if h.chunk_id in seen:
            continue
        if thr is not None and h.via == "search" and h.score < float(thr):
            continue
        if per_doc.get(h.doc_key(), 0) >= cap:
            continue
        seen.add(h.chunk_id)
        per_doc[h.doc_key()] = per_doc.get(h.doc_key(), 0) + 1
        out.append(h)
        if len(out) >= int(r["top_k"]):
            break
    return out


# ── search ────────────────────────────────────────────────────────────────────────
def queries_for(question: str, r: dict, rewriter: Rewriter | None) -> list[str]:
    qs = [question]
    mode = r.get("query_rewrite") or "none"
    if rewriter is not None and mode != "none":
        try:
            got = [x for x in rewriter(mode, question, int(r.get("multi_query_n") or 3)) if x and x.strip()]
        except Exception:  # noqa: BLE001 — rewrite is an optimization; the original question still searches
            got = []
        if mode == "multi_query":
            qs += got
        elif got:
            qs = [got[0]] if mode == "rewrite" else [question, got[0]]  # hyde: question + hypothetical answer
    syn = r.get("synonyms_block")
    return [expand_synonyms(q, syn) for q in dict.fromkeys(qs)]


def search(client, block: Block, retrieval: dict | None, question: str, groups: Iterable[str], *,
           rewriter: Rewriter | None = None, extra_filters: dict | None = None) -> list[Hit]:
    """``client`` = WorkspaceClient of the **request user** (OBO). ``groups`` = verified caller groups."""
    r = retrieval_defaults(retrieval)
    acl = acl_filter(groups, block.acl_column)
    if acl is None:
        return []  # POC-27: no verified group → no search
    filters = merge_filters(r.get("static_filters"), extra_filters, acl)
    api = client.vector_search_indexes
    pinned: list[Hit] = []
    codes = find_codes(question, r["code_pattern"]) if r.get("code_match") and "doc_code" in block.columns else []
    if codes:
        kw = query_kwargs(block, r | {"rerank": False}, question, merge_filters(filters, {"doc_code": codes}),
                          r["top_k"])
        pinned = [h for h in rows_to_hits(api.query_index(**kw), block, "code_match")]
        for h in pinned:
            h.via = "code_match"
    n = int(r["candidates"]) if r.get("rerank") else min(int(r["candidates"]), int(r["top_k"]) * 3)
    lists = [rows_to_hits(api.query_index(**query_kwargs(block, r, q, filters, n)), block, "search")
             for q in queries_for(question, r, rewriter)]
    merged = lists[0] if len(lists) == 1 else rrf(lists)
    hits = finalize(merged, r, pinned)
    if r.get("expand") == "neighbors" and int(r.get("expand_n") or 0) > 0 and "chunk_position" in block.columns:
        hits = add_neighbors(api, block, hits, filters, int(r["expand_n"]))
    return hits


def add_neighbors(api, block: Block, hits: list[Hit], filters: dict, n: int) -> list[Hit]:
    """Adjacent chunks of the top 3 documents (same path, position ± n), returned after their anchor."""
    out = list(hits)
    have = {h.chunk_id for h in hits}
    for h in hits[:3]:
        if h.position is None or not h.path:
            continue
        want = [p for p in range(h.position - n, h.position + n + 1) if p >= 0 and p != h.position]
        if not want:
            continue
        try:
            resp = api.query_index(**query_kwargs(block, {"mode": "ann", "rerank": False}, h.doc_title or "문서",
                                                  merge_filters(filters, {"path": h.path, "chunk_position": want}),
                                                  len(want)))
        except Exception:  # noqa: BLE001 — neighbors are optional context
            continue
        for nb in rows_to_hits(resp, block, "neighbor"):
            if nb.chunk_id not in have:
                nb.via = "neighbor"
                have.add(nb.chunk_id)
                out.insert(out.index(h) + 1, nb)
    return out


def search_many(client, blocks: list[Block], retrievals: dict[str, dict | None], question: str,
                groups: Iterable[str], *, rewriter: Rewriter | None = None) -> list[Hit]:
    """Several indexes → RRF merge, top_k of the first block's options."""
    groups = list(groups)
    lists = [search(client, b, retrievals.get(b.name), question, groups, rewriter=rewriter) for b in blocks]
    if len(lists) == 1:
        return lists[0]
    r = retrieval_defaults(retrievals.get(blocks[0].name) if blocks else None)
    pinned = [h for hits in lists for h in hits if h.via == "code_match"]
    return finalize(rrf(lists), r, pinned)


# ── tool text ─────────────────────────────────────────────────────────────────────
def format_hits(hits: list[Hit], *, max_chars: int = 1200) -> str:
    """Tool output for the model: numbered evidence with document title · code so it can cite."""
    if not hits:
        return "검색 결과가 없습니다. 근거가 없으면 모른다고 답하세요."
    lines = []
    for i, h in enumerate(hits, 1):
        head = " · ".join(x for x in (h.doc_title, h.doc_code) if x)
        lines.append(f"[{i}] {head}\n{h.text.strip()[:max_chars]}")
    return "\n\n".join(lines) + "\n\n답할 때 근거 번호와 문서 제목을 함께 적으세요."


def hits_json(hits: list[Hit]) -> list[dict]:
    return [{"chunk_id": h.chunk_id, "doc_title": h.doc_title, "doc_code": h.doc_code, "path": h.path,
             "score": round(h.score, 4), "via": h.via, "block": h.block, "text": h.text[:400]} for h in hits]


REWRITE_PROMPTS = {
    "rewrite": "다음 질문을 사내 문서 검색에 잘 맞도록 한 문장으로 다시 쓰세요. 핵심 낱말과 코드는 그대로 두고 결과만 출력하세요.\n질문: {q}",
    "hyde": "다음 질문에 대한 사내 규정 문서의 한 단락을 가상으로 2~3문장 쓰세요. 결과만 출력하세요.\n질문: {q}",
    "multi_query": "다음 질문을 서로 다른 표현으로 {n}개 다시 쓰세요. 한 줄에 하나씩, 번호 없이 출력하세요.\n질문: {q}",
}


def rewrite_prompt(mode: str, question: str, n: int = 3) -> str:
    return REWRITE_PROMPTS[mode].format(q=question, n=n)


def parse_rewrites(mode: str, text: str) -> list[str]:
    lines = [re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", x).strip() for x in (text or "").splitlines()]
    lines = [x for x in lines if x]
    if mode == "multi_query":
        return lines[:5]
    return [" ".join(lines)] if lines else []


# ── harness integration (Spec ``knowledge`` → one search tool) ────────────────────
def blocks_from_spec(knowledge: list[dict]) -> tuple[list[Block], dict[str, dict | None]]:
    """Spec ``knowledge[].block`` is the AI Search index UC name (``<c>.<s>.kb_<name>_idx``) written by the
    data-connection menu; ``retrieval`` is the option set chosen there (or the Spec default)."""
    blocks, retrievals = [], {}
    for k in knowledge or []:
        ref = str(k.get("block") or "")
        if ref.count(".") != 2:
            continue
        leaf = ref.split(".")[-1]
        name = leaf[3:-4] if leaf.startswith("kb_") and leaf.endswith("_idx") else leaf
        blocks.append(Block(name=name, index=ref, display_name=k.get("display_name") or name))
        retrievals[name] = k.get("retrieval")
    return blocks, retrievals


def langchain_tools(knowledge: list[dict], user_client, groups: Iterable[str], *,
                    rewriter: Rewriter | None = None) -> list:
    """``search_documents`` tool over every document block of the plan (multi-index → RRF).

    ACL is applied here from ``groups`` (verified caller groups — ``harness.runner.UserInfo.groups``); the model
    only supplies the question. Each call is a RETRIEVER span (documents → MLflow retrieval scorers)."""
    import asyncio

    import mlflow
    from langchain_core.tools import StructuredTool
    from mlflow.entities import Document, SpanType

    blocks, retrievals = blocks_from_spec(knowledge)
    if not blocks:
        return []
    groups = sorted(set(groups))

    async def _search(question: str) -> str:
        with mlflow.start_span(name="knowledge.search", span_type=SpanType.RETRIEVER) as sp:
            sp.set_inputs({"question": question, "blocks": [b.index for b in blocks]})
            hits = await asyncio.to_thread(search_many, user_client, blocks, retrievals, question, groups,
                                           rewriter=rewriter)
            sp.set_outputs([Document(page_content=h.text, id=h.chunk_id,
                                     metadata={"doc_uri": h.path, "doc_title": h.doc_title, "doc_code": h.doc_code,
                                               "via": h.via}).to_dict() for h in hits])
            return format_hits(hits)

    names = ", ".join(b.display_name or b.name for b in blocks)
    return [StructuredTool.from_function(
        coroutine=_search, name="search_documents",
        description=f"사내 문서({names})에서 질문과 관련된 근거 단락을 찾는다. 규정 · 지침 · 절차 질문에 먼저 사용한다.")]


def model_rewriter(user_client, model: str, *, timeout: float = 60.0) -> Rewriter:
    """Query rewrite · HyDE · multi-query through the agent's model service (Unity AI Gateway, caller identity)."""
    import httpx

    host = user_client.config.host.rstrip("/")
    cache: dict[tuple, list[str]] = {}

    def rewrite(mode: str, question: str, n: int) -> list[str]:
        key = (mode, question, n)
        if key not in cache:
            r = httpx.post(f"{host}/ai-gateway/mlflow/v1/chat/completions", headers=user_client.config.authenticate(),
                           timeout=timeout, json={"model": model, "max_tokens": 400, "messages": [
                               {"role": "user", "content": rewrite_prompt(mode, question, n)}]})
            r.raise_for_status()
            c = r.json()["choices"][0]["message"]["content"]
            if isinstance(c, list):
                c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
            cache[key] = parse_rewrites(mode, c or "")
        return cache[key]

    return rewrite
