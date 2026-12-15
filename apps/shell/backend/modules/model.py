"""/api/model — 모델: per-project Unity Gateway model services (route · test · usage).

Functions are Databricks-native: the model service is a UC object (create/repoint by the provisioner Job),
tests call ``/ai-gateway/mlflow/v1/chat/completions`` with the caller's token, so per-user limits and the
project budget apply and the call shows up in ``system.ai_gateway.usage`` under the caller.
"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.identity import user_client_from

router = APIRouter(prefix="/api/model", tags=["model"])


def _host() -> str:
    import os

    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


def _visible(x: Ctx, projects: list[dict]) -> list[dict]:
    return [p for p in projects if x.is_admin or project_roles(x, p)]


async def _desired_model(conn, project: dict) -> str | None:
    for r in await repo.provisioning_history(conn, project["id"]):
        m = (r.get("desired_state") or {}).get("model")
        if m:
            return m
    return None


async def _last_result(conn, project: dict) -> dict:
    """Result of the latest succeeded provisioner run (what the Job actually applied)."""
    from sqlalchemy import desc, select

    from platform_core.schema import job_runs

    q = (select(job_runs.c.result).where(job_runs.c.job_kind == "provisioner_ws", job_runs.c.subject_id == project["id"],
                                         job_runs.c.state == "succeeded")
         .order_by(desc(job_runs.c.finished_at)).limit(1))
    return (await conn.execute(q)).scalar() or {}


LIMIT_KEYS = {"user_default": "RATE_LIMIT_KEY_USER_DEFAULT", "service": "RATE_LIMIT_KEY_SERVICE",
              "user": "RATE_LIMIT_KEY_USER", "group": "RATE_LIMIT_KEY_USER_GROUP",
              "service_principal": "RATE_LIMIT_KEY_SERVICE_PRINCIPAL"}
PERIODS = {"minute": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "hour": "RATE_LIMIT_RENEWAL_PERIOD_HOUR"}


def limits_view(raw: list[dict] | None) -> list[dict]:
    """Model service ``rate_limits`` → screen form (scope · who · period · requests · tokens)."""
    rev_k = {v: k for k, v in LIMIT_KEYS.items()}
    rev_p = {v: k for k, v in PERIODS.items()}
    return [{"scope": rev_k.get(r.get("key"), r.get("key")), "principal": r.get("principal"),
             "period": rev_p.get(r.get("renewal_period"), r.get("renewal_period")),
             "requests": r.get("requests"), "tokens": r.get("tokens")} for r in (raw or [])]


async def submit_provisioner(st, x: Ctx, p: dict, *, reason: str, model: str | None = None,
                             members: list | None = None, rate_limits: list[dict] | None = None,
                             audit_action: str, audit_detail: dict, policy: dict | None = None) -> dict:
    """Desired-state change for one project → provisioner Job (idempotent; the Job applies, the shell records)."""
    import json

    async with st.engine.connect() as conn:
        model = model or await _desired_model(conn, p) or st.settings.default_model
    params = {"project_key": p["key"], "owner_email": p["owner_email"], "data_class": p["data_class"], "model": model,
              "members_json": json.dumps(members or []),
              "rate_limits_json": "" if rate_limits is None else json.dumps(rate_limits),
              "policy_json": json.dumps(policy, ensure_ascii=False) if policy else ""}
    async with st.engine.begin() as conn:
        jr = await repo.create_job_run(conn, job_kind="provisioner_ws", job_id=int(st.settings.provisioner_job_id),
                                       subject_type="project", subject_id=p["id"],
                                       idempotency_key=f"{reason}:{p['id']}:{time.time_ns()}", submitted_by=x.email)
        desired = {"key": p["key"], "owner_email": p["owner_email"], "data_class": p["data_class"], "model": model,
                   "catalog": st.settings.catalog, "reason": reason}
        if members:
            desired["members"] = members
        if rate_limits is not None:
            desired["rate_limits"] = rate_limits
        for k in ("tier", "budget"):  # policy tier · budget (read back by policy · console views)
            if policy and policy.get(k) is not None:
                desired[k] = policy[k]
        await repo.create_provisioning_run(conn, project_id=p["id"], desired=desired, job_run_id=jr["id"])
        await audit.record(conn, actor=x.email, action=audit_action, target_type="project", target_id=p["key"],
                           project_id=p["id"], detail=audit_detail)
    run_id = await asyncio.to_thread(st.jobs.run_now, int(st.settings.provisioner_job_id), params,
                                     str(jr["id"]).replace("-", "")[:64])
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return {"job_run": jr["id"], "run_id": run_id}


@router.get("/services", operation_id="model_services")
async def services(x: Ctx = Depends(ctx)):
    st = get_state()
    out = []
    async with st.engine.connect() as conn:
        for p in _visible(x, await repo.list_projects(conn)):
            res = [r for r in await repo.project_resources(conn, p["id"]) if r["kind"] == "model_service"]
            if not res:
                continue
            last = await _last_result(conn, p)
            out.append({"project_key": p["key"], "project_name": p["name"], "service": res[0]["natural_key"],
                        "model": await _desired_model(conn, p) or st.settings.default_model,
                        "limits": limits_view(last.get("rate_limits")), "limits_known": "rate_limits" in last,
                        "updated_at": res[0]["updated_at"], "can_change": bool(project_roles(x, p) & {"owners", "admin"}),
                        "links": {"service": f"{_host()}/explore/data/models/{res[0]['natural_key'].replace('.', '/')}"}})
    return {"items": out, "default_model": st.settings.default_model,
            "links": {"gateway": f"{_host()}/ml/ai-gateway", "budgets": "https://accounts.cloud.databricks.com/usage"}}


@router.get("/catalog", operation_id="model_catalog")
async def catalog(x: Ctx = Depends(ctx)):
    """Models the platform allows (policy tiers) intersected with what system.ai offers."""
    from sqlalchemy import select

    from platform_core.schema import policy_tiers

    st = get_state()
    async with st.engine.connect() as conn:
        tiers = repo.rows((await conn.execute(select(policy_tiers))).all())
    allowed = sorted({m for t in tiers for m in (t.get("allowed_models") or [])})
    return {"items": [{"name": m, "tiers": [t["id"] for t in tiers if m in (t.get("allowed_models") or [])]}
                      for m in allowed]}


class RouteIn(BaseModel):
    model: str = Field(pattern=r"^system\.ai\.[a-z0-9-]+$")


@router.post("/services/{project_key}/route", status_code=202, operation_id="model_route")
async def route(project_key: str, body: RouteIn, x: Ctx = Depends(ctx)):
    """Repoint the project's model service — the provisioner Job applies the desired state (idempotent)."""
    st = get_state()
    allowed = {i["name"] for i in (await catalog(x))["items"]}
    if body.model not in allowed:
        raise Problem(400, "MODEL_NOT_ALLOWED", "정책 등급에서 허용하지 않은 모델입니다", body.model)
    p = await _owned_project(project_key, x)
    return await submit_provisioner(st, x, p, reason="model.route", model=body.model, audit_action="model.route",
                                    audit_detail={"model": body.model})


class LimitIn(BaseModel):
    scope: str = Field(pattern=r"^(user_default|service|user|group|service_principal)$")
    principal: str | None = Field(default=None, max_length=200)
    period: str = Field(default="minute", pattern=r"^(minute|hour)$")
    requests: int | None = Field(default=None, ge=0, le=10_000_000)
    tokens: int | None = Field(default=None, ge=0, le=10_000_000_000)


class LimitsIn(BaseModel):
    limits: list[LimitIn] = Field(max_length=50)


def limits_body(items: list[LimitIn]) -> list[dict]:
    out = []
    for i in items:
        needs_principal = i.scope in ("user", "group", "service_principal")
        if needs_principal != bool(i.principal):
            raise Problem(400, "INVALID_LIMIT", "사용자 · 그룹 · 서비스 주체 한도에만 대상을 적습니다", i.scope)
        if i.requests is None and i.tokens is None:
            raise Problem(400, "INVALID_LIMIT", "요청 수나 토큰 수 중 하나는 적어야 합니다", i.scope)
        d = {"key": LIMIT_KEYS[i.scope], "renewal_period": PERIODS[i.period]}
        if needs_principal:
            d["principal"] = i.principal
        if i.requests is not None:
            d["requests"] = i.requests
        if i.tokens is not None:
            d["tokens"] = i.tokens
        out.append(d)
    return out


@router.put("/services/{project_key}/limits", status_code=202, operation_id="model_limits")
async def set_limits(project_key: str, body: LimitsIn, x: Ctx = Depends(ctx)):
    """Replace the model service rate limits (Unity Gateway) — applied by the provisioner Job."""
    lim = limits_body(body.limits)
    p = await _owned_project(project_key, x)
    return await submit_provisioner(get_state(), x, p, reason="model.limits", rate_limits=lim,
                                    audit_action="model.limits", audit_detail={"rate_limits": lim})


async def _owned_project(project_key: str, x: Ctx) -> dict:
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, project_key)
    if p is None:
        raise not_found("과제")
    if not project_roles(x, p) & {"owners", "admin"}:
        raise forbidden("과제 오너만 모델 서비스를 바꿀 수 있습니다")
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다")
    return p


class TestIn(BaseModel):
    project_key: str
    prompt: str = Field(min_length=1, max_length=8000)
    system: str | None = Field(default=None, max_length=20000)
    max_tokens: int = Field(default=512, ge=16, le=4096)


@router.post("/test", operation_id="model_test")
async def test(body: TestIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key)
        if p is None:
            raise not_found("과제")
        if not (x.is_admin or project_roles(x, p)):
            raise forbidden()
        res = [r for r in await repo.project_resources(conn, p["id"]) if r["kind"] == "model_service"]
    if not res:
        raise Problem(409, "NO_MODEL_SERVICE", "과제 모델 서비스가 아직 없습니다")
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    w = user_client_from(x.caller)
    msgs = ([{"role": "system", "content": body.system}] if body.system else []) + [{"role": "user", "content": body.prompt}]
    t0 = time.monotonic()
    try:
        r = await asyncio.to_thread(w.api_client.do, "POST", "/ai-gateway/mlflow/v1/chat/completions",
                                    body={"model": res[0]["natural_key"], "messages": msgs, "max_tokens": body.max_tokens})
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MODEL_CALL_FAILED", "모델 호출에 실패했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    choice = (r.get("choices") or [{}])[0].get("message", {})
    content = choice.get("content")
    if isinstance(content, list):
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return {"service": res[0]["natural_key"], "text": content or "", "usage": r.get("usage"),
            "latency_ms": int((time.monotonic() - t0) * 1000), "raw_model": r.get("model")}



# ── 과제 × 모델 서비스 (설계 결정 '모델 호출 경로') ─────────────────────────────────────────────
# 기본 = agt_<과제>.llm (과제 준비 Job). 빌더가 다른 모델을 고르면 셸 SP 가 그 과제의 agt_<과제>.<모델 키> 를
# 없을 때만 만든다(승인 없음 · 비용은 보이기만). 한도는 만들 때 과제 기본 서비스(.llm)에서 복사, 가드레일은 과제
# 스키마에서 상속(2026-12-15). API: POST /api/2.1/unity-catalog/model-services?parent=schemas/<c.s>&model_service_id=
# (docs: ai-gateway/create-model-services — 만드는 쪽 CREATE SERVICE · 부르는 쪽 EXECUTE).
import re as _re

ROLES = ("owners", "developers", "users")
COST_TAG = "agent_studio_project"
BASE_LEAF = "llm"


def model_key(model: str) -> str:
    """``system.ai.claude-sonnet-5-5`` → ``claude_sonnet_5_5`` (mockup D.mdlDest.key — non-alnum → '_')."""
    leaf = model.split(".")[-1].lower()
    return _re.sub(r"[^a-z0-9]+", "_", leaf).strip("_")[:60]


def service_for(schema_full: str, model: str, base_model: str | None) -> tuple[str, str]:
    """(service full name, kind) — kind 'base' when the model is the project default (agt_<과제>.llm)."""
    if base_model and model == base_model:
        return f"{schema_full}.{BASE_LEAF}", "base"
    return f"{schema_full}.{model_key(model)}", "model"


def route_body(destination: str) -> dict:
    return {"routing": {"destinations": [{
        "name": destination, "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
        "pay_per_token_config": {"model": f"models/{destination}"}, "traffic_percentage": 100}]}}


def destination_of(raw: dict) -> str | None:
    dests = [d for d in ((raw.get("config") or {}).get("routing") or {}).get("destinations") or [] if not d.get("is_deleted")]
    m = (dests[0].get("pay_per_token_config") or {}).get("model") if dests else None
    return m.removeprefix("models/") if m else None


def copy_limits(raw: dict | None) -> list[dict]:
    """Rate limits of the project default service, as a create body (principal-scoped rules included)."""
    out = []
    for r in (((raw or {}).get("config") or {}).get("rate_limits") or []):
        d = {k: r[k] for k in ("key", "renewal_period", "principal") if r.get(k)}
        for k in ("requests", "tokens"):
            if r.get(k) is not None:
                d[k] = int(r[k])
        out.append(d)
    return out


def _not_found(e: Exception) -> bool:
    from databricks.sdk.errors import NotFound, ResourceDoesNotExist

    return isinstance(e, (NotFound, ResourceDoesNotExist)) or "does not exist" in str(e).lower() or "not found" in str(e).lower()


def _get_service(w, full: str) -> dict | None:
    try:
        return w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}")
    except Exception as e:  # noqa: BLE001
        if _not_found(e):
            return None
        raise


def service_acl_changes(project_key: str) -> list[tuple[str, list[str]]]:
    """과제 모델 서비스 권한 규칙 (리드 결정 2026-12-16): 과제 그룹 셋 EXECUTE + owners 그룹 MANAGE.
    소유는 만든 주체(셸 SP)에 그대로 두고, 과제 오너는 MANAGE 로 관리 콘솔 · Databricks 화면에서 고칠 수 있다.
    (docs: ai-gateway/model-services "Privileges" — EXECUTE = 부르기, MANAGE = 고치기 · 권한 관리 · 지우기)"""
    out = [(f"agt-{project_key}-owners", ["EXECUTE", "MANAGE"])]
    out += [(f"agt-{project_key}-{r}", ["EXECUTE"]) for r in ROLES if r != "owners"]
    return out


def apply_service_acl(w, full: str, project_key: str) -> list[str]:
    """Idempotent grants of ``service_acl_changes`` on one model service (adds only — never revokes)."""
    from databricks.sdk.service import catalog as uc

    steps = []
    for g, privs in service_acl_changes(project_key):
        try:
            w.grants.update("model_service", full, changes=[uc.PermissionsChange(principal=g, add=[uc.Privilege(p) for p in privs])])
            steps.append(f"grant {'+'.join(privs)} {g}")
        except Exception as e:  # noqa: BLE001 — group missing in a half-prepared project: keep the service
            steps.append(f"grant {g} failed: {type(e).__name__}")
    return steps


def create_project_service_sync(w, *, schema_full: str, project_key: str, model: str,
                                rate_limits: list[dict] | None = None, comment: str | None = None) -> dict:
    """과제 × 모델 서비스 만들기 규칙 하나 (셸 만들기 화면 · 관리 콘솔 모델 서비스 화면이 같이 부름).

    ``<schema>.<모델 키>`` 가 있으면 그대로(state=have), 없으면 만든다(state=created):
    목적지 = 그 모델의 시스템 서비스 목적지(종량 과금) 100% · 한도 = ``rate_limits`` 또는 과제 기본(.llm) 복사 ·
    가드레일 = 과제 스키마 상속(서비스에 따로 걸지 않음) · 권한 = ``service_acl_changes`` · 비용 태그
    ``agent_studio_project=<과제>``. 소유 = 부른 주체(배포본 = 셸 SP)."""
    leaf = model_key(model)
    full = f"{schema_full}.{leaf}"
    cur = _get_service(w, full)
    if cur is not None:
        return {"service": full, "state": "have", "destination": destination_of(cur)}
    sysraw = _get_service(w, model)
    if sysraw is None:
        raise Problem(400, "MODEL_NOT_FOUND", "Unity AI Gateway 에 없는 모델입니다", model)
    dest = destination_of(sysraw) or f"system.ai.databricks-{model.split('.')[-1]}"
    cfg = route_body(dest)
    lim = rate_limits if rate_limits is not None else copy_limits(_get_service(w, f"{schema_full}.{BASE_LEAF}"))
    if lim:
        cfg["rate_limits"] = lim
    w.api_client.do("POST", "/api/2.1/unity-catalog/model-services",
                    query={"parent": f"schemas/{schema_full}", "model_service_id": leaf},
                    body={"config": cfg, "comment": comment or f"Agent Studio project model service → {model}"})
    done = {"service": full, "state": "created", "destination": dest, "rate_limits": lim,
            "steps": apply_service_acl(w, full, project_key)}
    try:  # cost attribution tag (system.ai_gateway.usage · billing) — same key as the provisioner
        w.api_client.do("POST", "/api/2.1/unity-catalog/entity-tag-assignments",
                        body={"entity_type": "model-services", "entity_name": full, "tag_key": COST_TAG,
                              "tag_value": project_key})
        done["steps"].append("tag cost")
    except Exception as e:  # noqa: BLE001
        done["steps"].append(f"tag failed: {type(e).__name__}")
    return done


ensure_service_sync = create_project_service_sync  # 옛 이름 (T190C)


def list_services_sync(w, schema_full: str) -> list[dict]:
    try:
        r = w.api_client.do("GET", "/api/2.1/unity-catalog/model-services", query={"parent": f"schemas/{schema_full}"})
    except Exception as e:  # noqa: BLE001
        if _not_found(e):
            return []
        raise
    out = []
    for s in (r or {}).get("model_services") or []:
        name = (s.get("name") or "").removeprefix("model-services/")
        out.append({"service": name, "leaf": name.split(".")[-1], "comment": s.get("comment") or "",
                    "created_by": s.get("created_by"), "created_at": s.get("create_time")})
    return out


async def project_base_model(p: dict) -> str:
    async with get_state().engine.connect() as conn:
        return await _desired_model(conn, p) or get_state().settings.default_model


class EnsureIn(BaseModel):
    model: str = Field(pattern=r"^system\.ai\.[a-z0-9-]+$")


async def ensure_project_model_service(x: Ctx, p: dict, model: str, *, rate_limits: list[dict] | None = None,
                                       check_policy: bool = True) -> dict:
    """과제 × 모델 서비스 확인 · 만들기 (요청자 검사는 부르는 쪽). 정책 등급 확인 → 기본 모델이면 .llm →
    ``create_project_service_sync`` → 만들었으면 감사 ``model.service.create``. 관리 콘솔(트랙 H)도 이 함수를 부른다."""
    from databricks.sdk import WorkspaceClient

    st = get_state()
    if check_policy:
        allowed = {i["name"] for i in (await catalog(x))["items"]}
        if allowed and model not in allowed:
            raise Problem(400, "MODEL_NOT_ALLOWED", "정책 등급에서 허용하지 않은 모델입니다", model)
    schema_full = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}"
    base = await project_base_model(p)
    full, kind = service_for(schema_full, model, base)
    if kind == "base":
        return {"service": full, "state": "base", "model": model}
    try:
        out = await asyncio.to_thread(create_project_service_sync, WorkspaceClient(), schema_full=schema_full,
                                      project_key=p["key"], model=model, rate_limits=rate_limits)
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001 — usually the shell SP lacks CREATE SERVICE on the project schema
        denied = "permission" in str(e).lower() or "denied" in str(e).lower() or type(e).__name__ == "PermissionDenied"
        raise Problem(403 if denied else 502, "MODEL_SERVICE_CREATE_FAILED",
                      "과제 모델 서비스를 만들지 못했습니다" + (" — 앱에 과제 스키마의 서비스 만들기 권한이 없습니다. 관리자에게 알려 주세요" if denied else ""),
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    if out["state"] == "created":
        async with st.engine.begin() as conn:
            await audit.record(conn, actor=x.email, action="model.service.create", target_type="project",
                               target_id=p["key"], project_id=p["id"],
                               detail={"service": full, "model": model, "steps": out.get("steps")})
    return out | {"model": model}


@router.post("/services/{project_key}/models", operation_id="model_service_ensure")
async def ensure_model_service(project_key: str, body: EnsureIn, x: Ctx = Depends(ctx)):
    """빌더가 고른 모델 → 그 과제의 모델 서비스 (없으면 셸 SP 가 만듦 · 승인 없음). Returns the name the Spec uses."""
    from backend.deps import require_builder

    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, project_key)
    if p is None:
        raise not_found("과제")
    require_builder(x, p)
    return await ensure_project_model_service(x, p, body.model)


@router.get("/services/{project_key}/models", operation_id="model_services_of_project")
async def project_model_services(project_key: str, x: Ctx = Depends(ctx)):
    """과제의 모델 서비스 전부 (기본 .llm + 모델마다) — 구성 화면 모델 고르기의 '과제 서비스 · 만들 때 새로 만듦'."""
    from databricks.sdk import WorkspaceClient

    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, project_key)
    if p is None:
        raise not_found("과제")
    if not (x.is_admin or project_roles(x, p)):
        raise forbidden()
    schema_full = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}"
    try:
        items = await asyncio.to_thread(list_services_sync, WorkspaceClient(), schema_full)
        err = None
    except Exception as e:  # noqa: BLE001
        items, err = [], f"{type(e).__name__}: {str(e)[:200]}"
    return {"schema": schema_full, "base_model": await project_base_model(p), "base_service": f"{schema_full}.{BASE_LEAF}",
            "items": items, "error": err}
