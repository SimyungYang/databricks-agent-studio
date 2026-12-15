"""/api/policy — 정책 · 권한: policy tiers · project tier & budget · project groups · members · grants.

Every tier setting is enforced by Databricks — the shell only edits the desired state and shows the live state:

| setting              | enforced by (원본)                                                            |
|----------------------|-------------------------------------------------------------------------------|
| 허용 모델            | project model service route + EXECUTE (Unity Gateway)                         |
| 개인정보 가리기 · 차단 | UC service policy, Sensitive Data Detection (Beta, admin-approved in core.beta_features) |
| 사용자별 토큰 한도    | model service rate limit ``RATE_LIMIT_KEY_USER_DEFAULT`` tokens / minute      |
| 과제의 등급          | UC tag ``agent_studio_tier`` on the project schema (read live)                |
| 한국 개인정보 · 금지어 · | UC service policy ``agent_studio_guard`` = custom Python function (Beta); the    |
| 금지 주제 · 프롬프트 공격 | project's own rules live in that policy's ``config`` (read live)             |
| 월 예산 · 알림 · 차단  | account budget, Unity Gateway scope, service tag ``agent_studio_project``     |

Changes run through the provisioner Job (``provisioner.governance``); nothing here is enforced by app code."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import ARRAY, Boolean, Column, DateTime, Integer, MetaData, Table, Text, select, update
from sqlalchemy.dialects.postgresql import JSONB

from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_admin
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/policy", tags=["policy"])

# ── tables (migration ops_0002) ──────────────────────────────────────────────────
_md = MetaData()
T_TIERS = Table(
    "policy_tiers", _md, Column("id", Text, primary_key=True), Column("label", Text), Column("description", Text),
    Column("allowed_models", ARRAY(Text)), Column("pii_action", Text), Column("pii_classifiers", ARRAY(Text)),
    Column("user_tokens_per_min", Integer), Column("guardrails", JSONB), Column("updated_by", Text),
    Column("updated_at", DateTime(timezone=True)), schema="core")
T_BETA = Table(
    "beta_features", _md, Column("id", Text, primary_key=True), Column("enabled", Boolean), Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)), Column("note", Text), schema="core")

COST_TAG = "agent_studio_project"  # same keys as provisioner.governance
TIER_TAG = "agent_studio_tier"
PII_POLICY = "agent_studio_pii"
PII_LABELS = {  # docs: service-policies/detect-sensitive-data — supported categories (global identifiers)
    "email_address": "메일 주소", "phone_number": "전화번호", "credit_card": "카드 번호", "ip_address": "IP 주소",
    "iban_code": "국제 계좌 번호", "mac_address": "MAC 주소", "vin": "차대 번호"}
PII_ACTION_LABELS = {"MASK": "가리고 계속", "BLOCK": "요청 막기"}
BETA_FEATURES = {"service_policies": "Gateway 서비스 정책(개인정보 가리기)",
                 "python_policies": "Gateway 맞춤 Python 정책(한국 개인정보 · 금지어 · 프롬프트 공격)",
                 "agent_services": "UC agent services(외부 A2A 에이전트 등록 · 권한)",
                 "prompt_optimization": "지침 자동 개선(MLflow optimize_prompts · GEPA)",
                 "registered_scorers": "MLflow 등록 스코어러(운영 모니터링)",
                 "ai_search_eval": "AI Search 검색 품질 평가"}
ENFORCEMENT = {
    "allowed_models": {"label": "허용 모델", "by": "과제 모델 서비스 경로 + 실행 권한 (Unity Gateway)", "status": "GA"},
    "pii": {"label": "개인정보 가리기 · 차단", "by": "Unity Gateway 서비스 정책 — 민감 정보 탐지", "status": "Beta",
            "beta": "service_policies"},
    "user_tokens_per_min": {"label": "사용자별 토큰 한도(분)", "by": "모델 서비스 호출 한도 (Unity Gateway)", "status": "GA"},
    "guardrails": {"label": "한국 개인정보 · 금지어 · 금지 주제 · 프롬프트 공격", "status": "Beta",
                   "by": "Unity Gateway 맞춤 Python 서비스 정책 (요청 · 답변 양쪽에서 막기)", "beta": "python_policies"},
}
STRICT_CLASSES = ("confidential", "restricted")
GUARD_POLICY = "agent_studio_guard"
GUARD_FUNCTION = "agent_studio_guard"  # created once in the platform schema (docs/admin-actions.md · provisioner)
KR_PII_LABELS = {"rrn": "주민등록번호", "frn": "외국인등록번호", "mobile": "휴대폰 번호", "account": "계좌 번호",
                 "passport": "여권 번호"}
GUARD_MODES = {"ENFORCE": "막기", "LOG": "기록만"}


def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


# ═══════════════════════════════════════════════════════════════════════════════
# pure rules — unit-tested
# ═══════════════════════════════════════════════════════════════════════════════
def default_tier_for(data_class: str) -> str:
    return "strict" if data_class in STRICT_CLASSES else "std"


def tier_view(t: dict) -> dict:
    pii = None if not t.get("pii_action") else {
        "action": t["pii_action"], "action_label": PII_ACTION_LABELS.get(t["pii_action"], t["pii_action"]),
        "classifiers": list(t.get("pii_classifiers") or []),
        "labels": [PII_LABELS.get(c, c) for c in t.get("pii_classifiers") or []]}
    g = t.get("guardrails") or {}
    guard = {"kr_pii": list(g.get("kr_pii") or []), "kr_pii_labels": [KR_PII_LABELS.get(k, k) for k in g.get("kr_pii") or []],
             "prompt_attack": bool(g.get("prompt_attack")), "mode": g.get("mode") or "ENFORCE",
             "mode_label": GUARD_MODES.get(g.get("mode") or "ENFORCE")} if g else None
    return {"id": t["id"], "label": t["label"], "description": t.get("description") or "",
            "allowed_models": list(t.get("allowed_models") or []), "pii": pii,
            "user_tokens_per_min": t.get("user_tokens_per_min"), "guardrails": guard,
            "updated_by": t.get("updated_by"), "updated_at": t.get("updated_at")}


def guard_function() -> str:
    st = get_state()
    return f"{st.settings.catalog}.{st.settings.platform_schema}.{GUARD_FUNCTION}"


def tier_payload(t: dict, beta: dict[str, bool], rules: dict | None = None, function: str | None = None) -> dict:
    """Desired tier state for the provisioner. A Beta guardrail the admin has not approved is left out (GA path).

    ``guard`` = tier default + the project's rules; the provisioner turns it into the policy config map."""
    pii = None
    if t.get("pii_action") and t.get("pii_classifiers") and beta.get("service_policies", False):
        pii = {"action": t["pii_action"], "classifiers": sorted(t["pii_classifiers"])}
    out = {"id": t["id"], "allowed_models": list(t.get("allowed_models") or []), "pii": pii,
           "user_tokens_per_min": t.get("user_tokens_per_min")}
    g = t.get("guardrails") or {}
    if function:
        has_rules = any((rules or {}).get(k) for k in ("banned_words", "banned_topics"))
        on = beta.get("service_policies", False) and beta.get("python_policies", False)
        out["guard"] = None if not on or not (g.get("kr_pii") or g.get("prompt_attack") or has_rules) else {
            "function": function, "mode": g.get("mode") or "ENFORCE",
            "tier": {"kr_pii": list(g.get("kr_pii") or []), "prompt_attack": bool(g.get("prompt_attack"))},
            "rules": {k: (rules or {}).get(k) for k in ("banned_words", "banned_topics", "refusal")
                      if (rules or {}).get(k)}}
    return out


def rules_of_config(cfg: dict | None) -> dict:
    """UC policy config (원본 of the project's rules) → editor fields."""
    c = cfg or {}
    try:
        topics = json.loads(c.get("banned_topics") or "{}")
    except ValueError:
        topics = {}
    return {"banned_words": [w for w in str(c.get("banned_words") or "").split("|") if w.strip()],
            "banned_topics": topics if isinstance(topics, dict) else {}, "refusal": c.get("refusal") or ""}


def guard_of_policy(raw: dict | None) -> dict | None:
    svc = (raw or {}).get("service") or {}
    fn = (svc.get("custom") or {}).get("python_function") or {}
    if not fn:
        return None
    cfg = fn.get("config") or {}
    return {"function": (fn.get("function_name") or "").removeprefix("functions/"), "mode": svc.get("mode"),
            "kr_pii": [k for k in str(cfg.get("kr_pii") or "").split(",") if k],
            "prompt_attack": str(cfg.get("prompt_attack") or "") == "on", "rules": rules_of_config(cfg)}


def pii_of_policy(raw: dict | None) -> dict | None:
    sd = (((raw or {}).get("service") or {}).get("builtin") or {}).get("sensitive_data") or {}
    if not sd:
        return None
    return {"action": sd.get("action"),
            "classifiers": sorted(c["classifier_name"].rsplit(".", 1)[-1] for c in sd.get("classifiers") or [])}


def user_token_limit(limits: list[dict]) -> int | None:
    for r in limits or []:
        if r.get("key") == "RATE_LIMIT_KEY_USER_DEFAULT" and r.get("tokens") is not None \
                and r.get("renewal_period") == "RATE_LIMIT_RENEWAL_PERIOD_MINUTE":
            return int(r["tokens"])
    return None


def compliance(tier: dict, live: dict, beta: dict[str, bool]) -> list[dict]:
    """Desired tier vs. what Databricks actually enforces right now (one row per setting)."""
    want = tier_payload(tier, beta)
    rows = [{"setting": "allowed_models", "ok": not want["allowed_models"] or live.get("model") in want["allowed_models"],
             "want": want["allowed_models"], "have": live.get("model")}]
    if tier.get("pii_action") and not beta.get("service_policies", False):
        rows.append({"setting": "pii", "ok": False, "want": None, "have": live.get("pii"),
                     "note": "Beta 승인 전 — 관리 › Beta 기능에서 켜면 적용됩니다"})
    else:
        rows.append({"setting": "pii", "ok": live.get("pii") == want["pii"], "want": want["pii"], "have": live.get("pii")})
    cap, have = want["user_tokens_per_min"], live.get("user_tokens_per_min")
    rows.append({"setting": "user_tokens_per_min", "ok": cap is None or (have is not None and have <= cap),
                 "want": cap, "have": have})
    g, lg = tier.get("guardrails") or {}, live.get("guard")
    if g.get("kr_pii") or g.get("prompt_attack"):
        if not (beta.get("service_policies") and beta.get("python_policies")):
            rows.append({"setting": "guardrails", "ok": False, "want": g, "have": lg,
                         "note": "Beta 승인 전 — 관리 › Beta 기능에서 켜면 적용됩니다"})
        else:
            ok = bool(lg) and set(lg.get("kr_pii") or []) == set(g.get("kr_pii") or []) \
                and lg.get("prompt_attack") == bool(g.get("prompt_attack")) and lg.get("mode") == (g.get("mode") or "ENFORCE")
            rows.append({"setting": "guardrails", "ok": ok, "want": g, "have": lg})
    return rows


# ═══════════════════════════════════════════════════════════════════════════════
# tiers
# ═══════════════════════════════════════════════════════════════════════════════
async def beta_flags() -> dict[str, bool]:
    try:
        async with get_state().engine.connect() as conn:
            got = {r.id: bool(r.enabled) for r in (await conn.execute(select(T_BETA.c.id, T_BETA.c.enabled))).all()}
    except Exception as e:  # noqa: BLE001 — table not migrated yet → nothing approved
        log.warning("beta_features unreadable: %s", e)
        got = {}
    return {k: got.get(k, False) for k in BETA_FEATURES}


async def _tiers() -> list[dict]:
    async with get_state().engine.connect() as conn:
        return repo.rows((await conn.execute(select(T_TIERS).order_by(T_TIERS.c.id))).all())


@router.get("/tiers", operation_id="policy_tiers")
async def tiers(x: Ctx = Depends(ctx)):
    beta = await beta_flags()
    return {"items": [tier_view(t) for t in await _tiers()], "enforcement": ENFORCEMENT,
            "kr_pii": [{"id": k, "label": v} for k, v in KR_PII_LABELS.items()],
            "guard_modes": [{"id": k, "label": v} for k, v in GUARD_MODES.items()],
            "pii_classifiers": [{"id": k, "label": v} for k, v in PII_LABELS.items()],
            "pii_actions": [{"id": k, "label": v} for k, v in PII_ACTION_LABELS.items()], "beta": beta,
            "gateway_policies_url": f"{_host()}/ml/ai-gateway"}


class GuardTierIn(BaseModel):
    kr_pii: list[str] = []
    prompt_attack: bool = False
    mode: Literal["ENFORCE", "LOG"] = "ENFORCE"


class TierIn(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    description: str = ""
    allowed_models: list[str]
    pii_action: Literal["MASK", "BLOCK"] | None = None
    pii_classifiers: list[str] = []
    user_tokens_per_min: int | None = Field(default=None, ge=100, le=10_000_000)
    guardrails: GuardTierIn | None = None


@router.put("/tiers/{tier_id}", operation_id="policy_update_tier")
async def update_tier(tier_id: str, body: TierIn, x: Ctx = Depends(require_admin)):
    bad = [m for m in body.allowed_models if not m.startswith("system.ai.")]
    if bad or not body.allowed_models:
        raise Problem(400, "INVALID_MODELS", "허용 모델은 system.ai.* 이름 1개 이상이어야 합니다", ", ".join(bad))
    unknown = [c for c in body.pii_classifiers if c not in PII_LABELS]
    if unknown or (body.pii_action and not body.pii_classifiers):
        raise Problem(400, "INVALID_PII", "개인정보 종류를 1개 이상, 지원 목록에서 고르세요", ", ".join(unknown))
    if body.guardrails and [k for k in body.guardrails.kr_pii if k not in KR_PII_LABELS]:
        raise Problem(400, "INVALID_GUARDRAIL", "한국 개인정보 종류를 지원 목록에서 고르세요", ", ".join(KR_PII_LABELS))
    vals = body.model_dump()
    if not vals["pii_action"]:
        vals["pii_classifiers"] = []
    if vals.get("guardrails") is None:
        vals.pop("guardrails")
    async with get_state().engine.begin() as conn:
        r = await conn.execute(update(T_TIERS).where(T_TIERS.c.id == tier_id).values(
            **vals, updated_by=x.email, updated_at=repo.now()))
        if not r.rowcount:
            raise not_found("정책 등급")
        await audit.record(conn, actor=x.email, action="policy.tier.update", target_type="policy_tier",
                           target_id=tier_id, detail=vals)
    return {"ok": True, "notice": "이 등급을 쓰는 과제는 과제 › 정책에서 '다시 적용'하면 Unity Gateway 에 반영됩니다"}


# ── Beta feature approvals (admin) ────────────────────────────────────────────────
@router.get("/beta-features", operation_id="policy_beta_features")
async def beta_features(x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        rows = {r["id"]: r for r in repo.rows((await conn.execute(select(T_BETA))).all())}
    return {"items": [{"id": k, "label": v, "enabled": bool((rows.get(k) or {}).get("enabled")),
                       "decided_by": (rows.get(k) or {}).get("decided_by"),
                       "decided_at": (rows.get(k) or {}).get("decided_at")} for k, v in BETA_FEATURES.items()]}


class BetaIn(BaseModel):
    enabled: bool
    note: str = Field(default="", max_length=500)


@router.put("/beta-features/{feature}", operation_id="policy_beta_feature_set")
async def set_beta_feature(feature: str, body: BetaIn, x: Ctx = Depends(require_admin)):
    if feature not in BETA_FEATURES:
        raise not_found("Beta 기능")
    from sqlalchemy.dialects.postgresql import insert

    async with get_state().engine.begin() as conn:
        await conn.execute(insert(T_BETA).values(id=feature, enabled=body.enabled, decided_by=x.email,
                                                 decided_at=repo.now(), note=body.note or BETA_FEATURES[feature])
                           .on_conflict_do_update(index_elements=["id"], set_={
                               "enabled": body.enabled, "decided_by": x.email, "decided_at": repo.now()}))
        await audit.record(conn, actor=x.email, action="policy.beta.set", target_type="beta_feature",
                           target_id=feature, detail=body.model_dump())
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════════════════════
# project tier · budget — live state from Databricks, changes through the provisioner Job
# ═══════════════════════════════════════════════════════════════════════════════
def _schema_full(p: dict) -> str:
    st = get_state()
    return p.get("uc_schema") or f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}"


def _read_live(w, schema_full: str) -> dict[str, Any]:
    """One project's enforced state, straight from UC · Unity Gateway (sync — run in a thread)."""
    from databricks.sdk.errors import NotFound, PermissionDenied, ResourceDoesNotExist

    svc = f"{schema_full}.llm"
    out: dict[str, Any] = {"service": svc, "errors": {}}

    def get(path: str):
        try:
            return w.api_client.do("GET", path)
        except (NotFound, ResourceDoesNotExist):
            return None
        except PermissionDenied as e:
            out["errors"][path.split("/")[4]] = f"권한 없음: {str(e)[:160]}"
            return None

    tags = get(f"/api/2.1/unity-catalog/entity-tag-assignments/schemas/{schema_full}/tags") or {}
    tagmap = {t["tag_key"]: t.get("tag_value") for t in tags.get("tag_assignments") or []}
    out["tier_tag"] = tagmap.get(TIER_TAG)
    out["cost_tag"] = tagmap.get(COST_TAG)
    ms = get(f"/api/2.1/unity-catalog/model-services/{svc}") or {}
    dests = [d for d in ((ms.get("config") or {}).get("routing") or {}).get("destinations") or [] if not d.get("is_deleted")]
    model = ((dests[0].get("pay_per_token_config") or {}).get("model") or "") if dests else ""
    out["destination"] = model.removeprefix("models/") or None
    limits = [{k: (int(v) if k in ("tokens", "requests") else v) for k, v in r.items()}
              for r in (ms.get("config") or {}).get("rate_limits") or []]
    out["rate_limits"] = limits
    out["user_tokens_per_min"] = user_token_limit(limits)
    out["pii"] = pii_of_policy(get(f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{svc}/{PII_POLICY}"))
    out["guard"] = guard_of_policy(get(f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{svc}/{GUARD_POLICY}"))
    return out


def _reader(x: Ctx):
    from platform_core.identity import user_client_from

    if x.caller.user_token:
        return user_client_from(x.caller)
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


def _account_budget(project_key: str) -> dict | None:
    """Live account budget when the shell has account credentials (same env names as the provisioner)."""
    vals = [os.environ.get(k, "") for k in ("AS_ACCOUNT_HOST", "AS_ACCOUNT_ID", "AS_ACCOUNT_CLIENT_ID",
                                             "AS_ACCOUNT_CLIENT_SECRET")]
    if not all(vals):
        return None
    from databricks.sdk import AccountClient

    a = AccountClient(host=vals[0], account_id=vals[1], client_id=vals[2], client_secret=vals[3])
    name, token = f"agent-studio · {project_key}", None
    while True:
        r = a.api_client.do("GET", f"/api/2.1/accounts/{vals[1]}/budgets", query={"page_token": token} if token else None)
        for b in (r or {}).get("budgets") or []:
            if b.get("display_name") == name:
                th = sorted(float(c.get("quantity_threshold") or 0) for c in b.get("alert_configurations") or [])
                acts = [act for c in b.get("alert_configurations") or [] for act in c.get("action_configurations") or []]
                return {"id": b.get("budget_configuration_id"), "monthly_usd": th[-1] if th else None,
                        "alert_pct": round(th[0] * 100 / th[-1]) if len(th) > 1 and th[-1] else None,
                        "action": "block" if any(c.get("action_type") == "BLOCK_USAGE" for c in acts) else "alert",
                        "applied": True}
        token = (r or {}).get("next_page_token")
        if not token:
            return None


async def _project_for(x: Ctx, key: str, *, write: bool = False) -> dict:
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    roles = project_roles(x, p)
    if write and not (roles & {"owners", "admin"} or x.is_admin):
        raise forbidden("과제 오너만 정책 · 예산을 바꿀 수 있습니다")
    if not (x.is_admin or roles):
        raise forbidden()
    return p


async def _desired(conn, p: dict) -> dict:
    """Latest desired tier / budget the shell sent (the request, not the enforced state) + last Job result."""
    from sqlalchemy import desc

    from platform_core.schema import job_runs

    want: dict[str, Any] = {}
    for r in await repo.provisioning_history(conn, p["id"]):
        d = r.get("desired_state") or {}
        for k in ("tier", "budget", "model"):
            if k in d and k not in want:
                want[k] = d[k]
    res = (await conn.execute(select(job_runs.c.result).where(
        job_runs.c.job_kind == "provisioner_ws", job_runs.c.subject_id == p["id"], job_runs.c.state == "succeeded")
        .order_by(desc(job_runs.c.finished_at)).limit(1))).scalar() or {}
    return {"want": want, "last_result": res}


@router.get("/projects/{key}/policy", operation_id="policy_project_policy")
async def project_policy(key: str, x: Ctx = Depends(ctx)):
    p = await _project_for(x, key)
    tiers_by = {t["id"]: t for t in await _tiers()}
    beta = await beta_flags()
    try:
        live = await asyncio.to_thread(_read_live, _reader(x), _schema_full(p))
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "POLICY_READ_FAILED", "Unity Gateway 정책 상태를 읽지 못했습니다",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    async with get_state().engine.connect() as conn:
        d = await _desired(conn, p)
    tier_id = live["tier_tag"] or default_tier_for(p["data_class"])
    tier = tiers_by.get(tier_id) or tiers_by.get("std")
    live["model"] = live.get("destination")
    try:
        budget = await asyncio.to_thread(_account_budget, p["key"])
    except Exception as e:  # noqa: BLE001
        budget = None
        log.warning("account budget read failed: %s", e)
    if budget is None:
        want_b = (d["want"].get("budget") or None)
        last_b = (d["last_result"] or {}).get("budget")
        budget = None if not want_b else {**want_b, "applied": False,
                                          "state": (last_b or {}).get("state") or "requested",
                                          "reason": (last_b or {}).get("reason")}
    return {"project": {"key": p["key"], "data_class": p["data_class"]},
            "tier": tier and {**tier_view(tier), "source": "uc_tag" if live["tier_tag"] else "default"},
            "live": {k: live[k] for k in ("service", "destination", "rate_limits", "user_tokens_per_min", "pii", "cost_tag",
                                          "guard")},
            "rules": (live.get("guard") or {}).get("rules") or rules_of_config(None),
            "compliance": compliance(tier, live, beta) if tier else [], "beta": beta, "budget": budget,
            "can_change": bool(project_roles(x, p) & {"owners", "admin"} or x.is_admin),
            "read_errors": live["errors"],
            "links": {"service": f"{_host()}/explore/data/models/{live['service'].replace('.', '/')}",
                      "gateway": f"{_host()}/ml/ai-gateway",
                      "budgets": "https://accounts.cloud.databricks.com/usage/budgets"}}


class BudgetIn(BaseModel):
    monthly_usd: float = Field(gt=0, le=10_000_000)
    alert_pct: int = Field(default=80, ge=1, le=99)
    action: Literal["alert", "block"] = "alert"


class ProjectPolicyIn(BaseModel):
    tier: str | None = None
    budget: BudgetIn | None = None


def budget_recipients(p: dict, owners: list[str] | None = None) -> list[str]:
    return sorted({e.strip().lower() for e in [p["owner_email"], *(owners or [])] if e and "@" in e})


async def _submit_policy(st, x: Ctx, p: dict, *, tier: dict | None, budget: dict | None, reason: str) -> dict:
    """Desired tier / budget → provisioner Job (``policy_json`` job parameter, see provisioner_ws)."""
    from backend.modules import model as model_mod

    sub = model_mod.submit_provisioner
    if "policy" not in inspect.signature(sub).parameters:
        raise Problem(503, "INTEGRATION_PENDING", "정책 적용 경로가 아직 배포되지 않았습니다",
                      "submit_provisioner(policy=…) · provisioner_ws --policy_json 통합 대기")
    policy = {k: v for k, v in (("tier", tier), ("budget", budget)) if v is not None}
    return await sub(st, x, p, reason=reason, policy=policy, audit_action="project.policy.apply",
                     audit_detail={"tier": (tier or {}).get("id"), "budget": budget})


async def default_policy_for(p: dict) -> dict:
    """``policy`` argument for the first provisioning of a project (approval): tier by data class."""
    tiers_by = {t["id"]: t for t in await _tiers()}
    t = tiers_by.get(default_tier_for(p["data_class"])) or tiers_by.get("std")
    return {"tier": tier_payload(t, await beta_flags(), function=guard_function())} if t else {}


@router.put("/projects/{key}/policy", status_code=202, operation_id="policy_project_policy_set")
async def set_project_policy(key: str, body: ProjectPolicyIn, x: Ctx = Depends(ctx)):
    """Choose the project's tier and/or monthly budget — applied by Databricks (UC tag · service policy · rate limit ·
    account budget) through the provisioner Job."""
    st = get_state()
    p = await _project_for(x, key, write=True)
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다")
    tiers_by = {t["id"]: t for t in await _tiers()}
    tier = None
    if body.tier is not None:
        t = tiers_by.get(body.tier)
        if t is None:
            raise not_found("정책 등급")
        if body.tier == "std" and p["data_class"] in STRICT_CLASSES and not x.is_admin:
            raise forbidden("대외비 · 제한 과제의 등급을 낮추려면 관리자 승인이 필요합니다")
        async with st.engine.connect() as conn:
            from backend.modules.model import _desired_model

            cur_model = await _desired_model(conn, p) or st.settings.default_model
        if t.get("allowed_models") and cur_model not in t["allowed_models"]:
            raise Problem(409, "MODEL_NOT_ALLOWED", "지금 모델이 이 등급에서 허용되지 않습니다",
                          f"먼저 모델을 {', '.join(t['allowed_models'])} 중 하나로 바꾸세요")
        live = await asyncio.to_thread(_read_live, _reader(x), _schema_full(p))
        tier = tier_payload(t, await beta_flags(), rules=(live.get("guard") or {}).get("rules"), function=guard_function())
    budget = None if body.budget is None else {**body.budget.model_dump(), "recipients": budget_recipients(p)}
    if tier is None and budget is None:
        raise Problem(400, "NOTHING_TO_APPLY", "바꿀 등급이나 예산을 고르세요")
    return await _submit_policy(st, x, p, tier=tier, budget=budget, reason="policy.apply")


@router.post("/projects/{key}/policy/apply", status_code=202, operation_id="policy_project_policy_reapply")
async def reapply_project_policy(key: str, x: Ctx = Depends(ctx)):
    """Re-apply the project's current tier (after an admin edited the tier) — desired = UC tag tier."""
    st = get_state()
    p = await _project_for(x, key, write=True)
    live = await asyncio.to_thread(_read_live, _reader(x), _schema_full(p))
    tiers_by = {t["id"]: t for t in await _tiers()}
    t = tiers_by.get(live["tier_tag"] or default_tier_for(p["data_class"]))
    if t is None:
        raise not_found("정책 등급")
    return await _submit_policy(st, x, p, tier=tier_payload(t, await beta_flags(),
                                                            rules=(live.get("guard") or {}).get("rules"),
                                                            function=guard_function()),
                                budget=None, reason="policy.reapply")


# ═══════════════════════════════════════════════════════════════════════════════
# 예산 계약 (docs/impl-v3-h.md 1장) — 원본 = 계정 예산 'agent-studio · <과제>' (Unity AI Gateway 종류)
# ═══════════════════════════════════════════════════════════════════════════════
ON_REACH = ("alert", "block", "approve", "cheaper_model")


def account_linked() -> bool:
    return all(os.environ.get(k) for k in ("AS_ACCOUNT_HOST", "AS_ACCOUNT_ID", "AS_ACCOUNT_CLIENT_ID",
                                            "AS_ACCOUNT_CLIENT_SECRET"))


def budget_view(*, account: dict | None, want: dict | None, last: dict | None, linked: bool | None = None) -> dict | None:
    """Pure: 계정 예산(있으면 원본) · 셸이 보낸 요청 · 마지막 Job 결과 → BudgetView (unit-tested)."""
    linked = account_linked() if linked is None else linked
    if account:
        on = (want or {}).get("on_reach") or account.get("action") or "alert"
        if account.get("action") == "alert" and on in ("block", "approve"):
            on = "alert"  # 원본이 막지 않으면 막는다고 보이지 않음
        return {"monthly_usd": account.get("monthly_usd"), "alert_pct": account.get("alert_pct"), "on_reach": on,
                "blocks": account.get("action") == "block", "recipients": account.get("recipients") or [],
                "state": "applied", "source": "account", "id": account.get("id"), "reason": None,
                "degraded": on == "cheaper_model"}
    if not want:
        return None
    lb = last or {}
    on = want.get("on_reach") or want.get("action") or "alert"
    state = ("failed" if lb.get("state") == "failed" else "pending_account" if not linked or lb.get("state") == "pending"
             else "requested")
    reason = {"pending_account": "Databricks 계정 예산 연결 대기 — 계정 자격 증명이 셸에 연결되면 적용됩니다",
              "failed": lb.get("reason") or "적용하지 못했습니다", "requested": "적용 중"}[state]
    return {"monthly_usd": want.get("monthly_usd"), "alert_pct": want.get("alert_pct"), "on_reach": on,
            "blocks": on in ("block", "approve"), "recipients": want.get("recipients") or [], "state": state,
            "source": "desired", "id": None, "reason": reason, "degraded": on == "cheaper_model"}


async def project_budget(x: Ctx, p: dict) -> dict | None:
    """One project's BudgetView (permission checks are the caller's job)."""
    return (await project_budgets(x, [p]))[0]


async def project_budgets(x: Ctx, ps: list[dict]) -> list[dict | None]:
    """Many projects with one DB connection (the pool is small) — account budgets only when the shell is linked."""
    async with get_state().engine.connect() as conn:
        ds = [await _desired(conn, p) for p in ps]
    out = []
    for p, d in zip(ps, ds):
        acct = None
        if account_linked():
            try:
                acct = await asyncio.to_thread(_account_budget, p["key"])
            except Exception as e:  # noqa: BLE001
                log.warning("account budget read failed: %s", e)
        out.append(budget_view(account=acct, want=d["want"].get("budget"), last=(d["last_result"] or {}).get("budget")))
    return out


def _budget_links() -> dict:
    return {"budgets": "https://accounts.cloud.databricks.com/usage/budgets", "gateway": f"{_host()}/ml/ai-gateway"}


@router.get("/projects/{key}/budget", operation_id="policy_project_budget")
async def get_project_budget(key: str, x: Ctx = Depends(ctx)):
    p = await _project_for(x, key)
    return {"project_key": p["key"], "budget": await project_budget(x, p),
            "can_change": bool(project_roles(x, p) & {"owners", "admin"} or x.is_admin), "links": _budget_links()}


class BudgetSetIn(BaseModel):
    monthly_usd: float = Field(gt=0, le=10_000_000)
    alert_pct: int = Field(default=80, ge=1, le=99)
    on_reach: Literal["alert", "block", "approve", "cheaper_model"] = "alert"


def budget_request(body: BudgetSetIn, p: dict) -> dict:
    """화면 동작 → 계정 예산 동작: 막기 · 승인 후 계속 = BLOCK_USAGE, 알림 · 낮은 비용 모델 = 알림만."""
    action = "block" if body.on_reach in ("block", "approve") else "alert"
    return {"monthly_usd": body.monthly_usd, "alert_pct": body.alert_pct, "action": action, "on_reach": body.on_reach,
            "recipients": budget_recipients(p)}


@router.put("/projects/{key}/budget", status_code=202, operation_id="policy_project_budget_set")
async def set_project_budget(key: str, body: BudgetSetIn, x: Ctx = Depends(ctx)):
    st = get_state()
    p = await _project_for(x, key, write=True)
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다")
    return await _submit_policy(st, x, p, tier=None, budget=budget_request(body, p), reason="budget.apply")


@router.get("/budgets", operation_id="policy_budgets")
async def all_budgets(x: Ctx = Depends(require_admin)):
    async with get_state().engine.connect() as conn:
        prj = [p for p in await repo.list_projects(conn) if p["status"] == "active"]
    views = await project_budgets(x, prj)
    return {"items": [{"project_key": p["key"], "project_name": p["name"], "budget": v} for p, v in zip(prj, views)],
            "account_linked": account_linked(), "links": _budget_links()}


# ── 게시된 관리 설정 (다른 화면 · 트랙이 읽음) — 원본은 admin 모듈의 core.admin_items ──────────────
async def _published(kind: str) -> list[dict] | None:
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001 — admin module not shipped yet
        return None
    return await admin_mod.published_values(kind)


@router.get("/approval-rules", operation_id="policy_approval_rules")
async def approval_rules(x: Ctx = Depends(ctx)):
    """게시된 승인 규칙 — 하네스 사람 승인 · 작업함 · 도구 붙이기 창이 읽음 (docs/impl-v3-h.md 2장)."""
    rows = await _published("approval_rule")
    return {"items": rows or [], "ready": rows is not None}


@router.get("/defaults", operation_id="policy_defaults")
async def platform_defaults(x: Ctx = Depends(ctx)):
    """새 과제 · 새 에이전트의 처음 값 (관리 › 기본값 게시본, 없으면 앱 기본)."""
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001
        return {"default_model": get_state().settings.default_model, "source": "settings"}
    return await admin_mod.current_defaults()


@router.get("/guard-sets", operation_id="policy_guard_sets")
async def platform_guard_sets(x: Ctx = Depends(ctx)):
    """가드레일 세트 게시본 (관리 › 정책 › 가드레일 세트) — `{items: [{id, label, desc, pii, guard, msg}], source, default}`.
    과제 승인 창 · 프로비저너 policy_json(guard_set) · 과제 모델 탭이 이 값을 씁니다 (docs/impl-v3-h.md 9장)."""
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001
        return {"items": [], "source": "none", "default": None, "state": {}}
    items = await admin_mod.guard_sets()
    rows = await admin_mod.get_items("guard_set", published_only=True)
    defs = await admin_mod.current_defaults()
    return {"items": items, "source": "admin" if rows else "builtin", "default": defs.get("p_gset") or "base",
            "beta": await beta_flags()}


@router.get("/user-rules", operation_id="policy_user_rules")
async def platform_user_rules(x: Ctx = Depends(ctx)):
    """사용자 규칙 게시본 — `{access, access_groups[], rate_qpm, idle_days, version, source}`."""
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001
        return {"access": "all", "access_groups": [], "rate_qpm": 120, "idle_days": 30, "version": 0, "source": "settings"}
    return await admin_mod.current_user_rules()


@router.get("/fx", operation_id="policy_fx")
async def platform_fx(x: Ctx = Depends(ctx)):
    """원화 참고 환율 — `{krw_per_usd | null, basis: "USD", updated_by, updated_at, version}` (docs/impl-v3-h.md 1.4)."""
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001
        return {"krw_per_usd": None, "basis": "USD", "updated_by": None, "updated_at": None, "version": 0}
    return await admin_mod.current_fx()


class TopicRule(BaseModel):
    topic: str = Field(min_length=1, max_length=60)
    keywords: list[str] = Field(min_length=1, max_length=30)


class GuardRulesIn(BaseModel):
    banned_words: list[str] = Field(default_factory=list, max_length=100)
    banned_topics: list[TopicRule] = Field(default_factory=list, max_length=20)
    refusal: str = Field(default="", max_length=300)


@router.get("/guardrails/catalog", operation_id="policy_guardrails_catalog")
async def guardrails_catalog(x: Ctx = Depends(ctx)):
    """What the 안전 card can pick — tier defaults come from the tier, project rules are added on top."""
    return {"kr_pii": [{"id": k, "label": v} for k, v in KR_PII_LABELS.items()],
            "modes": [{"id": k, "label": v} for k, v in GUARD_MODES.items()],
            "rules": {"banned_words": "요청 · 답변에 이 말이 있으면 막기",
                      "banned_topics": "주제 이름 + 알아보는 말(키워드) — 하나라도 있으면 막기",
                      "refusal": "막을 때 사용자에게 보일 문장"},
            "engine": ENFORCEMENT["guardrails"], "beta": await beta_flags(),
            "limits": {"note": "맞춤 Python 정책은 막기 · 기록만 가능하고 가리기(바꿔 쓰기)는 못 합니다. "
                               "메일 · 전화 · 카드 가리기는 등급의 '개인정보 가리기'가 맡습니다"}}


@router.put("/projects/{key}/guardrails", status_code=202, operation_id="policy_project_guardrails")
async def set_project_guardrails(key: str, body: GuardRulesIn, x: Ctx = Depends(ctx)):
    """Project's own banned words · topics · refusal on top of the tier — stored in the UC policy config."""
    st = get_state()
    p = await _project_for(x, key, write=True)
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다")
    live = await asyncio.to_thread(_read_live, _reader(x), _schema_full(p))
    tiers_by = {t["id"]: t for t in await _tiers()}
    t = tiers_by.get(live["tier_tag"] or default_tier_for(p["data_class"]))
    if t is None:
        raise not_found("정책 등급")
    beta = await beta_flags()
    if not (beta.get("service_policies") and beta.get("python_policies")):
        raise Problem(409, "BETA_NOT_APPROVED", "맞춤 가드레일(Gateway 맞춤 Python 정책, Beta)이 아직 승인되지 않았습니다")
    rules = {"banned_words": [w.strip() for w in body.banned_words if w.strip()],
             "banned_topics": {r.topic.strip(): [k.strip() for k in r.keywords if k.strip()] for r in body.banned_topics},
             "refusal": body.refusal.strip()}
    return await _submit_policy(st, x, p, tier=tier_payload(t, beta, rules=rules, function=guard_function()),
                                budget=None, reason="policy.guardrails")


# ═══════════════════════════════════════════════════════════════════════════════
# groups · members (unchanged)
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/projects/{key}/access", operation_id="policy_project_access")
async def access(key: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, key)
        if p is None:
            raise not_found("과제")
        if not (x.is_admin or project_roles(x, p)):
            raise forbidden()
        res = await repo.project_resources(conn, p["id"])
    groups = [r for r in res if r["kind"] == "group"]
    members = [{"group": r["natural_key"].split(":")[0], "member": r["natural_key"].split(":", 1)[1]}
               for r in res if r["kind"] == "group_member" and ":" in r["natural_key"]]
    grants = [{"securable": r["natural_key"].split(":")[0], "object": r["natural_key"].split(":")[1],
               "principal": r["natural_key"].split(":")[2]} for r in res if r["kind"] == "grant" and r["natural_key"].count(":") >= 2]
    return {"project": {k: p[k] for k in ("key", "name", "owner_email", "data_class", "status")}, "groups": groups,
            "members": members, "grants": grants, "roles": sorted(project_roles(x, p)),
            "links": {"catalog": f"{_host()}/explore/data/{get_state().settings.catalog}/{p.get('uc_schema', '').split('.')[-1] if p.get('uc_schema') else ''}"}}


class MemberIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")
    role: str = Field(pattern=r"^(owners|developers|users)$")


@router.post("/projects/{key}/members", status_code=202, operation_id="policy_add_member")
async def add_member(key: str, body: MemberIn, x: Ctx = Depends(ctx)):
    """Add a member to the project group (account group via the provisioner Job — also added to users)."""
    from backend.modules.model import submit_provisioner

    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    if not project_roles(x, p) & {"owners", "admin"}:
        raise forbidden("과제 오너만 멤버를 바꿀 수 있습니다")
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다")
    return await submit_provisioner(st, x, p, reason="member.add", members=[[body.email, body.role]],
                                    audit_action="project.member.add", audit_detail={"email": body.email, "role": body.role})

