"""Part engines — one catalog for the screen, the compiler rules (R23~R26 · R28) and the harness adapters.

Design: docs/harness-native-mapping.md 3 · 4 · 5장. A *part* (지식 검색 · 기억 · 모델) can run on several Databricks
features (*engines*). The Spec says which engine (``knowledge[].engine`` · ``memory.engine`` · ``model.mode``); the
admin engine policy says which engines a project may use. Everything here is pure data + pure functions
(no I/O) so the shell API, the publish compiler and the runtime adapters read the same capability lists.

Rules
- R23 (error)   engine not allowed by the project's engine policy
- R24 (warning) setting the engine does not support → ignored (static, ``AgentSpec.warnings``)
- R25 (error)   block with document permissions on an engine that cannot enforce the permission filter
- R26 (error)   long-term memory on ``agent_memory`` (Beta) while the project policy does not allow it
- R28 (error)   model outside the project's allowed models (fixed endpoint · fallbacks · tier candidates)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

Allow = Literal["on", "admin", "off"]  # on = 허용 · admin = 과제별 관리자 승인 · off = 끔

PARTS: dict[str, str] = {"knowledge": "지식 검색", "memory": "기억", "model": "모델"}


@dataclass(frozen=True)
class Engine:
    part: str
    id: str
    label: str  # screen name (하는 일을 담은 짧은 이름, 3.3)
    feature: str  # Databricks feature name (실행 엔진 칸 "자세히" only)
    status: Literal["GA", "Beta", "PrPr"]
    default_allow: Allow
    is_default: bool = False
    capabilities: frozenset[str] = frozenset()
    conditions: str = ""
    available: bool = True  # an adapter exists in this release (False = listed, not selectable yet)
    reason: tuple[str, ...] = ()  # why to pick it (추천 이유 2줄)
    cost: str = ""  # cost shape (상시 · 사용량)
    docs: str = ""

    @property
    def beta(self) -> bool:
        return self.status != "GA"


# capability ids — the same names lock screen fields (U5), produce R24 warnings and drive the compare job
KNOWLEDGE_CAPS = {
    "ann": "의미로 찾기", "full_text": "키워드로 찾기", "hybrid": "섞어 찾기", "fusion_weight": "섞는 비율 조절",
    "rerank": "재정렬", "top_k": "결과 수", "candidates": "후보 수", "static_filters": "고정 필터",
    "acl_enforce": "권한 필터 강제", "code_match": "문서 코드 우선", "neighbors": "앞뒤 조각",
    "query_rewrite": "질의 다듬기", "score_threshold": "점수 하한", "korean_morph": "한국어 형태소 키워드",
    "realtime": "즉시 반영", "native_eval": "검색 품질 평가 (Beta)",
}

CATALOG: tuple[Engine, ...] = (
    # ── 지식 검색 ──
    Engine("knowledge", "ai_search", "대용량 문서 색인", "AI Search (Delta Sync 색인 · 관리형 임베딩)", "GA", "on", True,
           frozenset({"ann", "full_text", "hybrid", "rerank", "top_k", "candidates", "static_filters", "acl_enforce",
                      "code_match", "neighbors", "query_rewrite", "score_threshold", "native_eval"}),
           conditions="표준 엔드포인트(배열 권한 필터)", reason=("쌓아 둔 문서 · 규정 · 매뉴얼에 맞음", "관리형 동기화 · 재정렬 · 품질 평가"),
           cost="상시 (엔드포인트)", docs="https://docs.databricks.com/aws/en/vector-search/vector-search"),
    Engine("knowledge", "lakebase", "실시간 데이터 검색", "Lakebase Search (lakebase_ann · lakebase_bm25 · tokenizer_korean)",
           "GA", "on", False,
           frozenset({"ann", "full_text", "hybrid", "fusion_weight", "top_k", "candidates", "static_filters",
                      "acl_enforce", "code_match", "neighbors", "query_rewrite", "score_threshold", "korean_morph",
                      "realtime"}),
           conditions="검색 전용 Lakebase 프로젝트 준비 후", reason=("자주 바뀌는 기록 · FAQ · 티켓에 맞음", "한국어 형태소 키워드 · 쓰자마자 검색"),
           cost="자동 축소 (CU)", docs="https://docs.databricks.com/aws/en/oltp/projects/lakebase-search"),
    Engine("knowledge", "ai_search_fn", "여러 원천 함께 찾기", "ai_search 함수 (SQL)", "Beta", "off", False,
           frozenset({"hybrid", "rerank", "top_k"}), conditions="권한 구분 없는 블록만 (R25)", available=False,
           reason=("권한 구분 없는 공용 지식을 여러 원천에서", "질의 생성 · 재정렬 자동"), cost="사용량 (SQL + 모델)"),
    Engine("knowledge", "genie_volume", "데이터 에이전트 문서 분석", "Genie Agents 볼륨 분석", "GA", "admin", False,
           frozenset({"acl_enforce"}), conditions="지원 리전만", available=False,
           reason=("문서가 적고 표 질문과 한 덩어리일 때",), cost="사용량"),
    # ── 기억 ──
    Engine("memory", "agent_memory", "관리형 기억", "Agent Memory · Agent Sessions", "Beta", "on", True,
           frozenset({"per_user", "per_team", "retention", "auto_recall"}), conditions="대외비 이상은 전용 실행 서버 (R11)",
           reason=("하이브리드 기억 검색 · 세션 정리 파이프라인",), cost="사용량"),
    Engine("memory", "lakebase", "데이터베이스 기억", "Lakebase 표 + Lakebase Search", "GA", "admin", False,
           frozenset({"per_user", "per_team", "retention", "purge_sql"}), conditions="Beta 금지 과제", available=False,
           reason=("GA · 사용자별 WHERE 강제 · 보존 · 일괄 삭제를 SQL 로",), cost="자동 축소 (CU)"),
    # ── 모델 ──
    Engine("model", "project_default", "과제 기본 모델", "Unity Gateway 과제 모델 서비스 (라우팅 · 대체 GA)", "GA", "on", True,
           frozenset({"fallbacks", "gateway_fallbacks"}), reason=("과제 오너가 고른 모델 · 한도 · 예산 그대로",)),
    Engine("model", "fixed", "직접 선택", "Unity Gateway 모델 서비스 (허용 모델 중 하나)", "GA", "on", False,
           frozenset({"fallbacks"}), conditions="과제 정책 등급이 허용한 모델만 (R28)", reason=("에이전트마다 모델을 못 박을 때",)),
    Engine("model", "auto_tier", "자동 등급 (저비용 우선)", "Unity Gateway 모델 서비스 · 등급별 저비용 우선 · 실패 시 위 등급", "GA",
           "on", False, frozenset({"fallbacks", "tier"}), conditions="질문 난이도별 선택은 native 없음 — 등급 순서만",
           reason=("빠른형부터 써서 비용 절감", "실패하면 위 등급으로")),
    Engine("model", "budget_fallback", "예산 넘으면 빠른형으로", "Unity AI Gateway 예산 기반 대체 (미리 보기)", "PrPr", "off", False,
           frozenset(), conditions="관리자 승인 · 워크스페이스 미리 보기 등록 필요", available=False,
           reason=("월 예산 초과 시 저비용 모델로 자동 전환",)),
)

BY_KEY: dict[tuple[str, str], Engine] = {(e.part, e.id): e for e in CATALOG}


def engines_of(part: str) -> list[Engine]:
    return [e for e in CATALOG if e.part == part]


def get(part: str, engine: str) -> Engine | None:
    return BY_KEY.get((part, engine))


def default_engine(part: str) -> str:
    return next(e.id for e in CATALOG if e.part == part and e.is_default)


# ── R24: settings vs. capabilities (static) ─────────────────────────────────────────
_RETRIEVAL_DEFAULTS = {"rerank": False, "score_threshold": None, "static_filters": {}, "query_rewrite": "rewrite",
                       "expand": "neighbors", "code_match": True, "mode": "hybrid"}
_MODE_CAP = {"hybrid": "hybrid", "ann": "ann", "full_text": "full_text"}


def unsupported_settings(engine: str, retrieval: dict | None) -> list[str]:
    """Screen labels of non-default settings the engine ignores (R24). Unknown engine → nothing to say here."""
    e = get("knowledge", engine)
    if e is None or not retrieval:
        return []
    caps, out = e.capabilities, []
    r = {**_RETRIEVAL_DEFAULTS, **{k: v for k, v in retrieval.items() if k in _RETRIEVAL_DEFAULTS}}
    if r["rerank"] and "rerank" not in caps:
        out.append(KNOWLEDGE_CAPS["rerank"])
    if _MODE_CAP.get(r["mode"], "hybrid") not in caps:
        out.append(f"찾는 방식({r['mode']})")
    if r["static_filters"] and "static_filters" not in caps:
        out.append(KNOWLEDGE_CAPS["static_filters"])
    if r["query_rewrite"] not in ("none", None) and "query_rewrite" not in caps:
        out.append(KNOWLEDGE_CAPS["query_rewrite"])
    if r["expand"] == "neighbors" and "neighbors" not in caps:
        out.append(KNOWLEDGE_CAPS["neighbors"])
    if r["code_match"] and "code_match" not in caps:
        out.append(KNOWLEDGE_CAPS["code_match"])
    if r["score_threshold"] is not None and "score_threshold" not in caps:
        out.append(KNOWLEDGE_CAPS["score_threshold"])
    if retrieval.get("semantic_weight") is not None and "fusion_weight" not in caps:
        out.append(KNOWLEDGE_CAPS["fusion_weight"])
    return out


def locks(engine: str) -> dict[str, str]:
    """Common-settings fields the screen locks for this engine, with the one-line reason (U5)."""
    e = get("knowledge", engine)
    if e is None:
        return {}
    alt = {c: [x.label for x in engines_of("knowledge") if c in x.capabilities and x.available and x.id != engine]
           for c in KNOWLEDGE_CAPS}
    out = {}
    for cap, label in KNOWLEDGE_CAPS.items():
        if cap not in e.capabilities:
            where = " · ".join(alt[cap])
            out[cap] = f"이 엔진은 {label}이(가) 없습니다" + (f" — {where}에서 됩니다" if where else "")
    if engine == "ai_search":
        out["fusion_weight"] = "섞는 비율은 고정(RRF)입니다 — 실시간 데이터 검색에서 조절됩니다"
    return out


# ── engine policy (admin table + project overrides) ──────────────────────────────────
@dataclass
class PolicyRow:
    part: str
    engine: str
    allow: Allow
    is_default: bool = False
    note: str = ""


@dataclass
class EnginePolicy:
    """Effective policy for one project: platform rows + project approvals (``admin`` → ``on`` for that project) and
    project narrowing (``off``). A project can only narrow; widening needs an admin approval row."""
    rows: dict[tuple[str, str], PolicyRow] = field(default_factory=dict)
    project_allow: dict[tuple[str, str], Allow] = field(default_factory=dict)

    @classmethod
    def defaults(cls) -> EnginePolicy:
        return cls({(e.part, e.id): PolicyRow(e.part, e.id, e.default_allow, e.is_default) for e in CATALOG})

    @classmethod
    def from_rows(cls, platform: list[dict], project: list[dict] | None = None) -> EnginePolicy:
        p = cls.defaults()
        for r in platform or []:
            key = (r["part"], r["engine"])
            if key in p.rows:
                p.rows[key] = PolicyRow(r["part"], r["engine"], r.get("allow") or "off", bool(r.get("is_default")),
                                        r.get("note") or "")
        for r in project or []:
            p.project_allow[(r["part"], r["engine"])] = r.get("allow") or "off"
        return p

    def allow_of(self, part: str, engine: str) -> Allow:
        row = self.rows.get((part, engine))
        return row.allow if row else "off"

    def allowed(self, part: str, engine: str) -> bool:
        e = get(part, engine)
        base = self.allow_of(part, engine)
        proj = self.project_allow.get((part, engine))
        if e is None or base == "off" or proj == "off":
            return False
        return base == "on" or (base == "admin" and proj == "on")

    def default_of(self, part: str) -> str:
        for (pt, eid), row in self.rows.items():
            if pt == part and row.is_default and self.allowed(pt, eid):
                return eid
        return next((e.id for e in engines_of(part) if self.allowed(part, e.id) and e.available), default_engine(part))

    def lock_reason(self, part: str, engine: str) -> str | None:
        e = get(part, engine)
        if e is None:
            return "없는 엔진입니다"
        if not e.available:
            return "이 릴리스에서는 아직 고를 수 없습니다 (2차)"
        base = self.allow_of(part, engine)
        if base == "off":
            return "관리자가 끈 엔진입니다" + (" — Beta 기능은 관리자가 켜야 합니다" if e.beta else "")
        if self.project_allow.get((part, engine)) == "off":
            return "과제 정책에서 끈 엔진입니다"
        if base == "admin" and self.project_allow.get((part, engine)) != "on":
            return "관리자 승인이 필요합니다 — 작업함으로 요청"
        return None


# ── compile checks (publish) ───────────────────────────────────────────────────────
def _issue(rule: str, message: str, loc: str = "") -> dict[str, str]:
    return {"rule": rule, "message": message, "loc": loc}


def compile_issues(spec: dict, policy: EnginePolicy, *, block_meta: dict[str, dict] | None = None,
                   allowed_models: list[str] | None = None, project_service: str | None = None) -> list[dict]:
    """R23 · R25 · R26 · R28 for one Spec (``AgentSpec.dump()``) against the project's effective policy.

    ``block_meta[block] = {"engine": default engine, "acl": has document permissions}``;
    ``allowed_models`` = the project's policy-tier models (None = not checked)."""
    s = spec.get("spec") or spec
    out: list[dict] = []
    for i, k in enumerate(s.get("knowledge") or []):
        meta = (block_meta or {}).get(k.get("block") or "", {})
        legacy = str(k.get("block") or "").count(".") == 2  # v1 form: the AI Search index UC name (4.3)
        eng = k.get("engine") or meta.get("engine") or ("ai_search" if legacy else policy.default_of("knowledge"))
        e = get("knowledge", eng)
        why = policy.lock_reason("knowledge", eng)
        if why:
            out.append(_issue("R23", f"지식 {k.get('block')} — {e.label if e else eng}: {why}", f"spec.knowledge.{i}.engine"))
        has_acl = meta.get("acl", True)  # unknown block → assume it has document permissions (safe side)
        if e is not None and has_acl and "acl_enforce" not in e.capabilities:
            out.append(_issue("R25", f"지식 {k.get('block')} — {e.label} 은(는) 문서 권한 필터를 강제할 수 없어 권한 구분 블록에 쓸 수 없습니다",
                              f"spec.knowledge.{i}.engine"))
    mem = s.get("memory") or {}
    if (mem.get("long_term") or "off") != "off":
        eng = mem.get("engine") or "agent_memory"
        why = policy.lock_reason("memory", eng)
        if why:
            rule = "R26" if eng == "agent_memory" else "R23"
            out.append(_issue(rule, f"장기 기억 — {get('memory', eng).label if get('memory', eng) else eng}: {why}",
                              "spec.memory.engine"))
    m = s.get("model") or {}
    mode = m.get("mode") or "project_default"
    why = policy.lock_reason("model", mode)
    if why:
        out.append(_issue("R23", f"모델 선택 방식 {get('model', mode).label if get('model', mode) else mode}: {why}", "spec.model.mode"))
    if allowed_models is not None:
        ok = set(allowed_models) | {x for x in (project_service, m.get("service")) if x}
        for loc, name in [("spec.model.endpoint", m.get("endpoint"))] + [
                (f"spec.model.fallbacks.{j}", f) for j, f in enumerate(m.get("fallbacks") or [])]:
            if name and name not in ok:
                out.append(_issue("R28", f"과제 정책 등급이 허용하지 않은 모델입니다: {name}", loc))
        if mode == "auto_tier" and not tier_candidates(m.get("tier") or "balanced", allowed_models):
            out.append(_issue("R28", f"등급 {m.get('tier')} 에 허용된 모델이 없습니다", "spec.model.tier"))
    return out


# ── model selection ───────────────────────────────────────────────────────────────
TIERS = ("fast", "balanced", "power")
TIER_LABELS = {"fast": "빠른형", "balanced": "균형형", "power": "고성능형"}


def model_tier(name: str) -> tuple[str, int]:
    """Family-name hint → (tier, relative cost 1~3). Same heuristic as /api/models/available (display, not price)."""
    leaf = name.split(".")[-1].lower()
    if re.search(r"haiku|mini|flash|nano|small|8b|lite", leaf):
        return "fast", 1
    if re.search(r"opus|pro|ultra|large|405b|o3|deep", leaf):
        return "power", 3
    return "balanced", 2


def tier_candidates(tier: str, allowed: list[str]) -> list[str]:
    """auto_tier order: models of ``tier`` (cheapest first), then the higher tiers. Embedding models excluded."""
    start = TIERS.index(tier) if tier in TIERS else 1
    chat = [m for m in dict.fromkeys(allowed) if not re.search(r"embed|bge|gte", m.split(".")[-1].lower())]
    out: list[str] = []
    for t in TIERS[start:]:
        out += sorted((m for m in chat if model_tier(m)[0] == t), key=lambda m: (model_tier(m)[1], m))
    return out


def model_chain(model: dict, allowed: list[str] | None = None, project_service: str | None = None) -> list[str]:
    """Ordered Unity Gateway model services one turn may use: primary first, then fallbacks (max 6, no duplicates).

    project_default → service, fallbacks · fixed → endpoint, fallbacks · auto_tier → tier candidates, fallbacks,
    service (last resort). A precomputed ``chain`` (written at publish) wins."""
    if model.get("chain"):
        return list(dict.fromkeys(model["chain"]))[:6]
    mode = model.get("mode") or "project_default"
    svc = project_service or model.get("service")
    fb = list(model.get("fallbacks") or [])
    if mode == "fixed" and model.get("endpoint"):
        chain = [model["endpoint"], *fb]
    elif mode == "auto_tier":
        chain = [*tier_candidates(model.get("tier") or "balanced", allowed or []), *fb, svc]
    else:
        chain = [svc, *fb]
    return [c for c in dict.fromkeys(chain) if c][:6]


def policy_view(policy: EnginePolicy) -> list[dict[str, Any]]:
    """Admin table rows (관리 › 부품 엔진) — one per engine, catalog order."""
    out = []
    for e in CATALOG:
        row = policy.rows.get((e.part, e.id))
        out.append({"part": e.part, "part_label": PARTS[e.part], "engine": e.id, "label": e.label, "feature": e.feature,
                    "status": e.status, "beta": e.beta, "allow": row.allow if row else "off",
                    "allowed": bool(row and row.allow != "off"), "default": bool(row and row.is_default),
                    "conditions": e.conditions, "available": e.available, "note": row.note if row else ""})
    return out
