"""Skill search shared by the shell (``POST /api/skills/recommend``) and the harness ``find_skills`` tool.

1st release (ui-plan-v2 5.10 · decision in docs/impl-ui-v2.md): a dependency-free lexical ranker over the skill
name + description (word tokens + Hangul character bigrams, so Korean matches without a morphological analyzer).
Candidates are filtered BEFORE ranking by scope · certification · risk ceiling — the model can never widen them.
The shell re-ranks the top candidates with the project model; the runtime uses this score as is (fast, no call).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

RISK_ORDER = {"read": 0, "write": 1, "external": 2}
_WORD = re.compile(r"[0-9A-Za-z가-힣]+")
_STOP = {"을", "를", "이", "가", "은", "는", "의", "에", "로", "으로", "과", "와", "및", "하는", "합니다", "해", "줘",
         "the", "a", "an", "to", "of", "and", "for"}


def tokens(text: str) -> list[str]:
    out: list[str] = []
    for w in _WORD.findall((text or "").lower()):
        if w in _STOP:
            continue
        out.append(w)
        if re.search(r"[가-힣]", w) and len(w) > 2:  # Hangul bigrams: "출장비계산" ~ "출장비 계산"
            out += [w[i:i + 2] for i in range(len(w) - 1)]
    return out


def allowed(c: dict[str, Any], *, scope: Iterable[str] = ("project", "standard"), certified_only: bool = True,
            risk_max: str = "read", exclude: Iterable[str] = ()) -> bool:
    if c.get("ref") in set(exclude):
        return False
    if c.get("scope", "project") not in set(scope):
        return False
    if certified_only and not (c.get("certified") or c.get("status") in ("certified", "published")):
        return False
    return RISK_ORDER.get(c.get("risk") or "read", 9) <= RISK_ORDER.get(risk_max, 0)


def rank(query: str, candidates: list[dict[str, Any]], k: int = 5, **filters: Any) -> list[tuple[dict[str, Any], float]]:
    """BM25-like score of ``name + description`` against the query; ties keep popularity (used_by) order."""
    pool = [c for c in candidates if allowed(c, **filters)] if filters else list(candidates)
    if not pool:
        return []
    docs = [tokens(f"{c.get('name', '')} {c.get('name', '')} {c.get('description', '')} {c.get('when', '')}") for c in pool]
    n = len(docs)
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(d))
    avg = sum(len(d) for d in docs) / n or 1.0
    q = tokens(query)
    scored = []
    for c, d in zip(pool, docs):
        tf = Counter(d)
        s = 0.0
        for t in set(q):
            if t not in tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * len(d) / avg))
        s += 0.05 * math.log1p(float(c.get("used_by") or 0))  # small popularity prior
        scored.append((c, round(s, 4)))
    scored.sort(key=lambda x: -x[1])
    return [x for x in scored if x[1] > 0.05][:k]


class DiscoveryTurn:
    """Per-turn state of the harness: what ``find_skills`` surfaced and how many were auto-loaded."""

    def __init__(self, cfg: dict[str, Any], pinned: Iterable[str]) -> None:
        self.cfg = cfg or {}
        self.pinned = set(pinned)
        self.found: dict[str, dict[str, Any]] = {}
        self.loaded: list[str] = []

    @property
    def max_loads(self) -> int:
        return int(self.cfg.get("max_loads") or 3)

    def find(self, query: str, k: int = 5) -> list[dict[str, Any]]:
        hits = rank(query, self.cfg.get("candidates") or [], k=max(1, min(int(k or 5), 8)),
                    scope=self.cfg.get("scope") or ("project", "standard"),
                    certified_only=bool(self.cfg.get("certified_only", True)),
                    risk_max=self.cfg.get("risk_max") or "read", exclude=self.pinned)
        for c, _ in hits:
            self.found[c["ref"]] = c
            self.found.setdefault(c["name"], c)
        return [{"name": c["name"], "description": c.get("description", ""), "risk": c.get("risk", "read"), "score": s}
                for c, s in hits]

    def resolve(self, name: str) -> dict[str, Any]:
        """A non-pinned skill may be loaded only if this turn's find_skills returned it, within max_loads."""
        c = self.found.get(name)
        if c is None:
            raise LookupError(f"skill '{name}' was not found by find_skills in this answer — call find_skills first")
        if c["ref"] not in self.loaded:
            if len(self.loaded) >= self.max_loads:
                raise LookupError(f"자동으로 불러올 수 있는 스킬은 한 답에 {self.max_loads}개까지입니다")
            self.loaded.append(c["ref"])
        return c
