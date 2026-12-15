"""/api/coding — 과제별 코딩 에이전트 (Claude Code · Codex · GitHub Copilot) + 기존 코드 옮기기 (T190K).

What is native and what is the app's
- 모델 · MCP · 스킬을 쓸 수 있는지 = Unity Catalog 권한 (모델 서비스 · MCP 서비스 ``EXECUTE``, 스킬 ``READ_VOLUME``,
  스키마 ``USE_SCHEMA`` · 카탈로그 ``USE_CATALOG``). ``ug`` 는 클라이언트 설정 도구일 뿐 — 로컬을 고쳐도 UC 가 막는다.
- 워크스페이스 기본 설정 = Unity Gateway › Govern › Agent configuration (워크스페이스에 하나, 관리자가 게시).
- 사용량 = ``system.ai_gateway.usage`` (``session_metadata.coding_agent`` · ``service_name`` = 과제 스키마 서비스).
- 앱이 갖는 것 (native 없음): 과제마다 허용 에이전트 · 쓸 역할 · 기본 모델 · 스킬 받는 방식 (Lakebase
  ``builder.coding_agents``), 그 값으로 만든 ``ug`` 명령 · Agent configuration 형식 초안.

기존 코드 옮기기 (설계 결정 '이전 방식' — 다른 플랫폼 에이전트를 직접 가져오지 않고 LLM 으로 Databricks 방식에 맞게 옮김)
- 원본 = 워크스페이스 Git 폴더(경로) 또는 zip. 읽기는 부르는 사람 권한(OBO ``workspace.workspace``).
- 찾기 = 파일 안 프레임워크 import · 에이전트 생성 패턴 (규칙, LLM 없음).
- 옮기기 = 과제 모델 서비스(Unity AI Gateway, 부르는 사람 권한)가 에이전트마다 ``agent.py``(MLflow ResponsesAgent)
  · 바꾼 점 · 확인할 일을 만들고, ``app.yaml`` · ``databricks.yml`` 은 고정 틀. 여러 에이전트를 한 번에.
- 저장 = 내 워크스페이스 폴더에 새 폴더로(덮어쓰지 않음). 배포는 그 폴더에서 번들 배포.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
import time
import uuid
import zipfile
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import ARRAY, Boolean, Column, DateTime, MetaData, Table, Text, select
from sqlalchemy.dialects.postgresql import UUID, insert

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/coding", tags=["coding"])

_md = MetaData()
T_CODING = Table(
    "coding_agents", _md,
    Column("project_id", UUID(as_uuid=True), primary_key=True), Column("agents", ARRAY(Text)),
    Column("roles", ARRAY(Text)), Column("default_model", Text), Column("skills_via", Text),
    Column("enabled", Boolean), Column("updated_by", Text), Column("updated_at", DateTime(timezone=True)),
    schema="builder")

# ── 지원 코딩 에이전트 (ug CLI 0.1 도움말 · 공식 문서 coding-agent-config-schema 기준) ──────────────────────
# api_types = 모델 서비스 supported_api_types 가운데 그 에이전트가 쓰는 것 (ug 는 이 값을 '참고'로만 씀 — 표시도 참고)
AGENTS: dict[str, dict[str, Any]] = {
    "claude": {"label": "Claude Code", "enum": "CODING_AGENT_CLAUDE_CODE", "launch": "ug claude",
               "api_types": ["anthropic/v1/messages"], "smart_routing": True, "model_flag": True,
               "usage_keys": ["claude-code"]},
    "codex": {"label": "Codex", "enum": "CODING_AGENT_CODEX", "launch": "ug codex",
              "api_types": ["openai/v1/responses", "codex/v1/responses"], "smart_routing": True, "model_flag": False,
              "usage_keys": ["codex", "codex-desktop"]},
    "copilot": {"label": "GitHub Copilot", "enum": "CODING_AGENT_GITHUB_COPILOT", "launch": "ug copilot",
                "api_types": ["anthropic/v1/messages", "mlflow/v1/responses", "openai/v1/responses",
                              "codex/v1/responses", "mlflow/v1/chat/completions", "openai/v1/chat/completions"],
                "smart_routing": False, "model_flag": False, "usage_keys": ["copilot-cli", "copilot"]},
}
AGENT_IDS = tuple(AGENTS)
ROLES = ("owners", "developers", "users")
ROLE_LABEL = {"owners": "과제 오너", "developers": "만드는 사람", "users": "쓰는 사람"}
DOCS = {
    "ug": "https://docs.databricks.com/aws/en/ai-gateway/coding-agent-ug-cli",
    "configure": "https://docs.databricks.com/aws/en/ai-gateway/coding-agent-configure-govern",
    "schema": "https://docs.databricks.com/aws/en/ai-gateway/coding-agent-config-schema",
    "observability": "https://docs.databricks.com/aws/en/ai-gateway/coding-agent-observability",
}
INSTALL = "uv tool install unity-gateway"


def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    if h and not h.startswith("http"):
        h = "https://" + h
    if not h:
        from databricks.sdk import WorkspaceClient

        h = WorkspaceClient().config.host
    return h.rstrip("/")


def gateway_url(host: str) -> str:
    """Unity Gateway 첫 화면 (ug web 이 여는 주소). 하위 화면(Govern › …) 주소는 공식 문서에 없어 첫 화면만."""
    return f"{host.rstrip('/')}/ml/ai-gateway"


# ═══════════════════════════════════════════════════════════════════════════════
# pure rules (unit-tested)
# ═══════════════════════════════════════════════════════════════════════════════
def default_settings() -> dict:
    return {"agents": ["claude", "codex"], "roles": ["owners", "developers"], "default_model": None,
            "skills_via": "download", "enabled": False}


def normalize_settings(agents: list[str], roles: list[str], default_model: str | None, skills_via: str,
                       schema_full: str) -> dict:
    a = [x for x in AGENT_IDS if x in set(agents)]
    r = [x for x in ROLES if x in set(roles)]
    if not a:
        raise Problem(400, "CODING_AGENTS_EMPTY", "코딩 에이전트를 하나 이상 고르세요")
    if not r:
        raise Problem(400, "CODING_ROLES_EMPTY", "쓸 수 있는 역할을 하나 이상 고르세요")
    if default_model and not default_model.startswith(schema_full + "."):
        raise Problem(400, "CODING_MODEL_OUTSIDE", "기본 모델은 이 과제의 모델 서비스에서 고릅니다", default_model)
    if skills_via not in ("download", "mcp"):
        raise Problem(400, "CODING_SKILLS_VIA", "스킬 받는 방식은 download · mcp 중 하나입니다", skills_via)
    return {"agents": a, "roles": r, "default_model": default_model or None, "skills_via": skills_via, "enabled": True}


def model_fit(services: list[dict]) -> list[dict]:
    """과제 모델 서비스마다 어느 코딩 에이전트가 쓸 수 있는지 (supported_api_types 참고값)."""
    out = []
    for s in services:
        types = set(s.get("supported_api_types") or [])
        out.append({"name": s["name"], "short": s["name"].split(".")[-1],
                    "model": s.get("destination"), "api_types": sorted(types),
                    "fits": {a: bool(types & set(AGENTS[a]["api_types"])) for a in AGENT_IDS}})
    return out


def fit_warnings(models: list[dict], agents: list[str]) -> list[dict]:
    """고른 에이전트가 쓸 모델 서비스가 과제에 없으면 알림 (예: Claude 모델만 있는데 Codex 를 고름)."""
    out = []
    for a in agents:
        if not any(m["fits"].get(a) for m in models):
            need = "GPT 계열(Responses API)" if a == "codex" else "지원 모델"
            out.append({"agent": a, "text": f"{AGENTS[a]['label']}에서 쓸 수 있는 모델 서비스가 이 과제에 없습니다 — "
                                            f"과제 › 모델 · 한도에서 {need} 모델 서비스를 더하세요"})
    return out


def commands(host: str, schema_full: str, s: dict, *, has_mcp: bool, has_skills: bool,
             fits: dict[str, bool] | None = None) -> list[dict]:
    """과제용 ug 명령 (ug 0.1 도움말 · 공식 ug CLI 문서에 있는 옵션만). 실행은 개발자 PC 에서."""
    agents = s["agents"]
    csv = ",".join(agents)
    steps = [{"id": "install", "title": "ug 설치 (한 번만)", "cmd": INSTALL, "note": "uv 가 필요합니다"}]
    steps.append({"id": "configure", "title": "이 과제 모델로 연결",
                  "cmd": f"ug configure --workspace {host} --agents {csv} --model-location {schema_full}",
                  "note": "모델 목록을 system.ai 대신 이 과제 스키마의 모델 서비스에서 찾습니다"})
    if has_mcp:
        steps.append({"id": "mcp", "title": "과제 MCP 서비스 붙이기",
                      "cmd": f"ug mcp add --workspace {host} --agents {csv} --location {schema_full}",
                      "note": "이미 붙은 MCP 는 그대로 두고 더하기만 합니다"})
    if has_skills:
        if s.get("skills_via") == "mcp":
            steps.append({"id": "skills", "title": "과제 스킬 연결 (MCP)",
                          "cmd": f"ug skills add --via mcp --agents {csv} --location {schema_full}",
                          "note": "스킬을 내려받지 않고 스킬 MCP 연결 범위에 과제 스키마를 더합니다"})
        else:
            steps.append({"id": "skills", "title": "과제 스킬 내려받기",
                          "cmd": f"ug skills add --location {schema_full}",
                          "note": "내 사용자 스킬 폴더로 내려받습니다 — 프로젝트 폴더에만 두려면 --path <폴더 절대 경로>"})
    for a in agents:
        cmd = f"{AGENTS[a]['launch']} --model-location {schema_full}"
        if a == "claude" and s.get("default_model") and (fits is None or fits.get("claude")):
            cmd += f" --model {s['default_model']}"
        steps.append({"id": f"launch-{a}", "title": f"{AGENTS[a]['label']} 열기", "cmd": cmd, "agent": a,
                      "note": "Unity Gateway 를 거쳐 과제 모델 서비스 · 예산 · 기록이 그대로 적용됩니다"})
    steps.append({"id": "check", "title": "연결 확인", "cmd": "ug status && ug mcp list && ug skills list",
                  "note": "워크스페이스 · 도구 설정 · 쓸 수 있는 모델을 보여 줍니다"})
    return steps


def validate_command(cmd: str) -> list[str]:
    """명령 문자열 점검 — ug 0.1 도움말에 있는 하위 명령 · 옵션만 쓰는지 (PC 에서 실행하지 않고 확인)."""
    allowed = {
        ("configure",): {"--dry-run", "--agent", "--agents", "--workspace", "--profile", "--use-pat", "--provider",
                         "--model-location", "--no-vscode", "--mcp", "--global", "--user", "--mdm", "--verbose",
                         "--principal", "--group", "--from-file"},
        ("claude",): {"--provider", "--model-location", "--model", "--refresh", "--skip-preflight", "--workspace",
                      "--enable-smart-routing", "--disable-smart-routing"},
        ("codex",): {"--provider", "--model-location", "--refresh", "--skip-preflight", "--workspace",
                     "--enable-smart-routing", "--disable-smart-routing"},
        ("copilot",): {"--provider", "--model-location", "--skip-preflight", "--workspace"},
        ("mcp", "add"): {"--location", "--names", "--agents", "--workspace", "--profile"},
        ("mcp", "list"): set(), ("skills", "list"): set(), ("status",): set(),
        ("skills", "add"): {"--location", "--via", "--path", "--names", "--agents"},
    }
    errs = []
    for part in [p.strip() for p in cmd.split("&&")]:
        toks = part.split()
        if toks[:3] == ["uv", "tool", "install"]:
            continue
        if not toks or toks[0] != "ug":
            errs.append(f"ug 명령이 아님: {part}")
            continue
        sub = tuple(toks[1:3]) if tuple(toks[1:3]) in allowed else tuple(toks[1:2])
        if sub not in allowed:
            errs.append(f"없는 하위 명령: {' '.join(toks[1:3])}")
            continue
        rest = toks[1 + len(sub):]
        flags = [t for t in rest if t.startswith("--")]
        for f in flags:
            if f not in allowed[sub]:
                errs.append(f"ug {' '.join(sub)} 에 없는 옵션: {f}")
        for i, t in enumerate(rest):  # every value-taking flag must have a value
            if t in {"--agents", "--workspace", "--model-location", "--location", "--model", "--via", "--path",
                     "--names"} and (i + 1 >= len(rest) or rest[i + 1].startswith("--")):
                errs.append(f"{t} 값이 없음")
        if "--provider" in flags and "--model-location" in flags:
            errs.append("--provider 와 --model-location 은 함께 쓸 수 없음")
        if sub == ("skills", "add") and "--names" in flags and "--location" in flags:
            errs.append("skills add 의 --names 는 --location 과 함께 쓸 수 없음")
    return errs


def agent_config(schema_full: str, s: dict, *, mcp_names: list[str], has_skills: bool,
                 fits: dict[str, bool] | None = None) -> dict:
    """같은 값을 Unity Gateway Agent configuration 형식(공식 coding-agent-config-schema)으로 — 관리자가 워크스페이스
    설정에 합칠 때 참고. 워크스페이스에는 설정이 하나만 게시되므로 이 초안을 그대로 게시하면 과제 밖 개발자에게도 적용된다."""
    enabled = []
    for a in s["agents"]:
        c: dict[str, Any] = {"models": {"unity_catalog_location": schema_full}}
        if s.get("default_model") and (fits is None or fits.get(a)):
            c["default_models"] = {"default_model": s["default_model"]}
        if a == "copilot":
            c["vscode_integration"] = {"enabled": True}
        enabled.append({"agent": AGENTS[a]["enum"], "config": c})
    out: dict[str, Any] = {"default_agent": AGENTS[s["agents"][0]]["enum"], "enabled_agents": enabled}
    if mcp_names:
        out["mcp_servers"] = {"names": mcp_names}
    if has_skills:
        out["skills"] = {"unity_catalog_location": schema_full}
    return out


def has_priv(assignments: list[dict], principal: str, priv: str) -> bool:
    """effective-permissions 응답에서 그 그룹(또는 모든 계정 사용자)이 권한을 갖는지."""
    for a in assignments or []:
        if a.get("principal") not in (principal, "account users"):
            continue
        for p in a.get("privileges") or []:
            name = p.get("privilege") if isinstance(p, dict) else p
            if name in (priv, "ALL_PRIVILEGES"):
                return True
    return False


def access_targets(catalog: str, schema_full: str, models: list[dict], mcps: list[str], skills: list[str]) -> list[dict]:
    t = [{"kind": "catalog", "type": "catalog", "name": catalog, "label": "카탈로그", "priv": "USE_CATALOG", "fixable": False},
         {"kind": "schema", "type": "schema", "name": schema_full, "label": "과제 저장 공간", "priv": "USE_SCHEMA", "fixable": True}]
    t += [{"kind": "model", "type": "model_service", "name": m["name"], "label": m["short"], "priv": "EXECUTE", "fixable": True}
          for m in models]
    t += [{"kind": "mcp", "type": "mcp_service", "name": n, "label": n.split(".")[-1], "priv": "EXECUTE", "fixable": True}
          for n in mcps]
    t += [{"kind": "skill", "type": "skill", "name": n, "label": n.split(".")[-1], "priv": "READ_VOLUME", "fixable": True}
          for n in skills]
    return t


def access_summary(rows: list[dict], roles: list[str]) -> dict:
    miss = [(r, g) for r in rows for g in roles if r["groups"].get(g) == "missing"]
    unk = [(r, g) for r in rows for g in roles if r["groups"].get(g) not in ("ok", "missing")]
    return {"ok": not miss and not unk, "missing": len(miss), "unknown": len(unk),
            "fixable": sum(1 for r, _ in miss if r["fixable"])}


def usage_rows(raw: list[dict]) -> list[dict]:
    """usage 표 행 → 화면 행 (에이전트 이름은 알려진 값만 바꾸고 나머지는 그대로)."""
    key2 = {k: a for a, v in AGENTS.items() for k in v["usage_keys"]}
    out = []
    for r in raw:
        a = key2.get((r.get("coding_agent") or "").lower())
        out.append({"agent": a or r.get("coding_agent"), "agent_label": AGENTS[a]["label"] if a else (r.get("coding_agent") or "—"),
                    "requester": r.get("requester"), "requests": int(r.get("requests") or 0),
                    "model_requests": int(r.get("model_requests") or 0), "mcp_calls": int(r.get("mcp_calls") or 0),
                    "tokens": int(r.get("tokens") or 0), "sessions": int(r.get("sessions") or 0), "last": r.get("last")})
    return out


USAGE_SQL = """
SELECT session_metadata.coding_agent AS coding_agent, requester,
       count(*) AS requests,
       count_if(service_type = 'MODEL_SERVICE') AS model_requests,
       count_if(service_type = 'MCP_SERVICE') AS mcp_calls,
       coalesce(sum(total_tokens), 0) AS tokens,
       count(DISTINCT session_metadata.client_session_id) AS sessions,
       max(event_time) AS last
FROM system.ai_gateway.usage
WHERE event_time >= current_timestamp() - make_interval(0, 0, 0, CAST(:days AS INT))
  AND session_metadata.coding_agent IS NOT NULL
  AND startswith(service_name, :prefix)
GROUP BY 1, 2 ORDER BY requests DESC LIMIT 200
"""

USAGE_BY_SCHEMA_SQL = """
SELECT split_part(service_name, '.', 2) AS schema_name, session_metadata.coding_agent AS coding_agent,
       count(*) AS requests, coalesce(sum(total_tokens), 0) AS tokens, count(DISTINCT requester) AS people,
       max(event_time) AS last
FROM system.ai_gateway.usage
WHERE event_time >= current_timestamp() - make_interval(0, 0, 0, CAST(:days AS INT))
  AND session_metadata.coding_agent IS NOT NULL
  AND startswith(service_name, :prefix)
GROUP BY 1, 2 ORDER BY requests DESC LIMIT 500
"""


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks reads (caller first, app SP only for reads when the user scope is missing)
# ═══════════════════════════════════════════════════════════════════════════════
def _dbx():
    from backend.modules import data_connect

    return data_connect.DBX


def _do(token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None,
        sp_fallback: bool = True) -> Any:
    return _dbx().do(token, method, path, query=query, body=body, sp_fallback=sp_fallback)


def _list(token: str | None, kind: str, schema_full: str) -> list[dict]:
    """UC model-services · mcp-services · skills under one schema (paged)."""
    out, page = [], None
    for _ in range(10):
        q = {"parent": f"schemas/{schema_full}", "page_size": 100, **({"page_token": page} if page else {})}
        try:
            d = _do(token, "GET", f"/api/2.1/unity-catalog/{kind}", query=q) or {}
        except Exception as e:  # noqa: BLE001 — schema without services → empty
            if "404" in str(e) or "not found" in str(e).lower() or "does not exist" in str(e).lower():
                return out
            raise
        key = kind.replace("-", "_")
        for s in d.get(key) or []:
            full = (s.get("name") or "").split("/", 1)[-1]
            if full.startswith(schema_full + "."):
                out.append({**s, "name": full})
        page = d.get("next_page_token")
        if not page:
            break
    return out


def _destination(s: dict) -> str | None:
    ds = ((s.get("config") or {}).get("routing") or {}).get("destinations") or []
    live = [d for d in ds if not d.get("is_deleted")]
    m = ((live or ds or [{}])[0].get("pay_per_token_config") or {}).get("model")
    return m.removeprefix("models/") if m else None


def _model_detail(token: str | None, name: str) -> dict:
    try:
        return _do(token, "GET", f"/api/2.1/unity-catalog/model-services/{name}") or {}
    except Exception:  # noqa: BLE001
        return {}


async def project_resources(token: str | None, schema_full: str) -> dict:
    models_raw, mcps_raw, skills_raw = await asyncio.gather(
        asyncio.to_thread(_list, token, "model-services", schema_full),
        asyncio.to_thread(_list, token, "mcp-services", schema_full),
        asyncio.to_thread(_list, token, "skills", schema_full))
    # the list view may omit supported_api_types → read each service once (few per project)
    need = [m for m in models_raw if not m.get("supported_api_types")]
    details = await asyncio.gather(*[asyncio.to_thread(_model_detail, token, m["name"]) for m in need])
    by = {m["name"]: d for m, d in zip(need, details)}
    models = []
    for m in models_raw:
        d = by.get(m["name"]) or m
        models.append({"name": m["name"], "supported_api_types": d.get("supported_api_types") or [],
                       "destination": _destination(d)})
    return {"models": model_fit(models), "mcps": sorted(s["name"] for s in mcps_raw),
            "skills": sorted(s["name"] for s in skills_raw)}


_PERM_CACHE: dict[str, tuple[float, dict]] = {}


def _effective(token: str | None, typ: str, name: str, principal: str) -> list[dict] | str:
    """privilege_assignments, 또는 읽지 못한 이유 'no_group' (그룹 없음) · 'no_target' (대상 없음) · 'unknown'."""
    try:
        d = _do(token, "GET", f"/api/2.1/unity-catalog/effective-permissions/{typ}/{name}", query={"principal": principal})
        return (d or {}).get("privilege_assignments") or []
    except Exception as e:  # noqa: BLE001
        m = str(e).lower()
        log.info("effective permissions %s %s %s: %s", typ, name, principal, type(e).__name__)
        if "could not find principal" in m:
            return "no_group"
        if "does not exist" in m or "not found" in m:
            return "no_target"
        return "unknown"


async def check_access(token: str | None, targets: list[dict], groups: dict[str, str]) -> list[dict]:
    """targets × groups → 'ok' · 'missing' · 'unknown' (읽기 실패)."""
    sem = asyncio.Semaphore(8)

    async def one(t: dict, role: str, g: str):
        k = f"{t['type']}:{t['name']}:{g}"
        hit = _PERM_CACHE.get(k)
        if hit and time.monotonic() - hit[0] < 60:
            return role, hit[1]
        async with sem:
            a = await asyncio.to_thread(_effective, token, t["type"], t["name"], g)
        v = {"state": a if isinstance(a, str) else ("ok" if has_priv(a, g, t["priv"]) else "missing")}
        _PERM_CACHE[k] = (time.monotonic(), v)
        return role, v

    rows = []
    for t in targets:
        res = await asyncio.gather(*[one(t, r, g) for r, g in groups.items()])
        rows.append({**t, "groups": {r: v["state"] for r, v in res}})
    return rows


# ═══════════════════════════════════════════════════════════════════════════════
# project helpers
# ═══════════════════════════════════════════════════════════════════════════════
async def _project(key: str) -> dict:
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    return p


def _require_member(x: Ctx, p: dict) -> set[str]:
    r = project_roles(x, p)
    if not r:
        raise forbidden(f"과제 {p['key']} 의 구성원만 볼 수 있습니다")
    return r


def _can_edit(x: Ctx, p: dict) -> bool:
    return bool(project_roles(x, p) & {"owners", "admin"})


def schema_full_of(p: dict, catalog: str, prefix_schema: str) -> str:
    """과제 스키마 전체 이름 — uc_schema 는 'catalog.schema' 또는 'schema' 로 저장돼 있음."""
    u = p.get("uc_schema") or prefix_schema
    return u if "." in u else f"{catalog}.{u}"


def _schema_full(p: dict) -> str:
    st = get_state().settings
    return schema_full_of(p, st.catalog, st.project_schema(p["key"]))


def _groups(p: dict, roles: list[str]) -> dict[str, str]:
    return {r: f"agt-{p['key']}-{r}" for r in roles}


async def _saved(pid) -> dict | None:
    async with get_state().engine.connect() as conn:
        return repo.row((await conn.execute(select(T_CODING).where(T_CODING.c.project_id == pid))).first())


def _settings_view(row: dict | None) -> dict:
    if not row:
        return default_settings()
    return {"agents": list(row["agents"] or []), "roles": list(row["roles"] or []), "default_model": row["default_model"],
            "skills_via": row["skills_via"] or "download", "enabled": bool(row["enabled"])}


# ═══════════════════════════════════════════════════════════════════════════════
# routes — 과제 탭
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/agents", operation_id="coding_agents")
async def agents_catalog(x: Ctx = Depends(ctx)):
    return {"items": [{"id": a, "label": v["label"], "launch": v["launch"], "smart_routing": v["smart_routing"]}
                      for a, v in AGENTS.items()],
            "roles": [{"id": r, "label": ROLE_LABEL[r]} for r in ROLES], "install": INSTALL, "docs": DOCS,
            "gateway": gateway_url(_host())}


@router.get("/projects/{key}", operation_id="coding_project")
async def project_view(key: str, x: Ctx = Depends(ctx)):
    p = await _project(key)
    _require_member(x, p)
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다", f"status={p['status']}")
    row = await _saved(p["id"])
    s = _settings_view(row)
    sch = _schema_full(p)
    res = await project_resources(x.caller.user_token, sch)
    host = _host()
    if not s.get("default_model"):
        s["default_model"] = next((m["name"] for m in res["models"] if m["short"] == "llm"), None)
    dfit = next((m["fits"] for m in res["models"] if m["name"] == s.get("default_model")), None)
    cmds = commands(host, sch, s, has_mcp=bool(res["mcps"]), has_skills=bool(res["skills"]), fits=dfit)
    for c in cmds:
        c["check"] = validate_command(c["cmd"])
    return {"project": {"key": p["key"], "name": p["name"]}, "schema": sch, "settings": s, "saved": row is not None,
            "updated_by": (row or {}).get("updated_by"), "updated_at": (row or {}).get("updated_at"),
            "can_edit": _can_edit(x, p), "resources": res, "warnings": fit_warnings(res["models"], s["agents"]),
            "commands": cmds,
            "agent_config": agent_config(sch, s, mcp_names=res["mcps"], has_skills=bool(res["skills"]),
                                         fits=dfit),
            "groups": _groups(p, list(ROLES)),
            "links": {"gateway": gateway_url(host), **DOCS}}


class SettingsIn(BaseModel):
    agents: list[str] = Field(min_length=1, max_length=3)
    roles: list[str] = Field(min_length=1, max_length=3)
    default_model: str | None = Field(default=None, max_length=300)
    skills_via: str = "download"


@router.put("/projects/{key}", operation_id="coding_project_save")
async def project_save(key: str, body: SettingsIn, x: Ctx = Depends(ctx)):
    p = await _project(key)
    if not _can_edit(x, p):
        raise forbidden("과제 오너 · 관리자만 바꿀 수 있습니다")
    s = normalize_settings(body.agents, body.roles, body.default_model, body.skills_via, _schema_full(p))
    async with get_state().engine.begin() as conn:
        stmt = insert(T_CODING).values(project_id=p["id"], **s, updated_by=x.email, updated_at=repo.now())
        await conn.execute(stmt.on_conflict_do_update(index_elements=[T_CODING.c.project_id],
                                                      set_={**s, "updated_by": x.email, "updated_at": repo.now()}))
        await audit.record(conn, actor=x.email, action="coding.settings.save", target_type="project",
                           target_id=p["key"], project_id=p["id"], detail=s)
    return {"settings": s, "saved": True}


@router.get("/projects/{key}/access", operation_id="coding_project_access")
async def project_access(key: str, x: Ctx = Depends(ctx)):
    """고른 역할 그룹이 과제 모델 · MCP · 스킬을 쓸 UC 권한을 가졌는지 (effective-permissions)."""
    p = await _project(key)
    _require_member(x, p)
    s = _settings_view(await _saved(p["id"]))
    sch = _schema_full(p)
    res = await project_resources(x.caller.user_token, sch)
    targets = access_targets(get_state().settings.catalog, sch, res["models"], res["mcps"], res["skills"])
    rows = await check_access(x.caller.user_token, targets, _groups(p, s["roles"]))
    return {"roles": s["roles"], "groups": _groups(p, s["roles"]), "rows": rows, "summary": access_summary(rows, s["roles"]),
            "can_fix": _can_edit(x, p), "checked_at": repo.now().isoformat()}


def grant_command(t: dict, group: str) -> str:
    body = json.dumps({"changes": [{"principal": group, "add": [t["priv"]]}]}, ensure_ascii=False)
    return f"databricks api patch /api/2.1/unity-catalog/permissions/{t['type']}/{t['name']} --json '{body}'"


@router.post("/projects/{key}/access/fix", operation_id="coding_project_access_fix")
async def project_access_fix(key: str, x: Ctx = Depends(ctx)):
    """빠진 권한을 연다 — 부르는 사람(과제 오너 · 관리자) 본인 권한으로만. 앱 SP 로 대신 주지 않는다.
    카탈로그 USE_CATALOG 는 과제 밖까지 넓어지므로 열지 않고 관리자 명령으로 돌려준다."""
    p = await _project(key)
    if not _can_edit(x, p):
        raise forbidden("과제 오너 · 관리자만 권한을 열 수 있습니다")
    cur = await project_access(key, x)
    todo = [(r, role, cur["groups"][role]) for r in cur["rows"] for role in cur["roles"] if r["groups"].get(role) == "missing"]
    results = []
    for r, role, g in todo:
        item = {"target": r["name"], "type": r["type"], "priv": r["priv"], "group": g, "role": role}
        if not r["fixable"]:
            results.append({**item, "state": "needs_admin", "command": grant_command(r, g)})
            continue
        try:
            await asyncio.to_thread(_do, x.caller.user_token, "PATCH",
                                    f"/api/2.1/unity-catalog/permissions/{r['type']}/{r['name']}",
                                    body={"changes": [{"principal": g, "add": [r["priv"]]}]}, sp_fallback=False)
            _PERM_CACHE.pop(f"{r['type']}:{r['name']}:{g}", None)
            results.append({**item, "state": "granted"})
        except Exception as e:  # noqa: BLE001
            results.append({**item, "state": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}",
                            "command": grant_command(r, g)})
    if any(r["state"] == "granted" for r in results):
        async with get_state().engine.begin() as conn:
            await audit.record(conn, actor=x.email, action="coding.access.grant", target_type="project",
                               target_id=p["key"], project_id=p["id"],
                               detail={"granted": [f"{r['priv']} {r['target']} → {r['group']}" for r in results
                                                   if r["state"] == "granted"]})
    return {"results": results, "granted": sum(1 for r in results if r["state"] == "granted"),
            "failed": sum(1 for r in results if r["state"] in ("failed", "needs_admin"))}


def _run_sql(token: str | None, sql: str, params: list[dict]) -> list[dict]:
    from backend.modules.ops import _run_sql as run
    from platform_core.identity import Caller, user_client_from

    if not token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    return run(user_client_from(Caller("-", token)), get_state().settings.warehouse_id, sql, params)


@router.get("/projects/{key}/usage", operation_id="coding_project_usage")
async def project_usage(key: str, days: int = 30, x: Ctx = Depends(ctx)):
    """코딩 에이전트가 이 과제 서비스(모델 · MCP)를 부른 기록 — system.ai_gateway.usage, 부르는 사람 권한."""
    p = await _project(key)
    _require_member(x, p)
    d = max(1, min(days, 90))
    params = [{"name": "days", "value": str(d)}, {"name": "prefix", "value": _schema_full(p) + "."}]
    try:
        raw = await asyncio.to_thread(_run_sql, x.caller.user_token, USAGE_SQL, params)
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "USAGE_QUERY_FAILED", "사용량을 조회하지 못했습니다 — 시스템 표 권한이 필요합니다",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    items = usage_rows(raw)
    tot = {k: sum(i[k] for i in items) for k in ("requests", "model_requests", "mcp_calls", "tokens", "sessions")}
    tot["people"] = len({i["requester"] for i in items})
    return {"items": items, "totals": tot, "days": d, "source": "system.ai_gateway.usage",
            "filter": f"session_metadata.coding_agent IS NOT NULL · service_name 이 {_schema_full(p)}. 로 시작",
            "links": {"gateway": gateway_url(_host())}}


# ═══════════════════════════════════════════════════════════════════════════════
# routes — 관리 콘솔 › 코딩 에이전트
# ═══════════════════════════════════════════════════════════════════════════════
def config_summary(raw: dict | None) -> dict:
    """GET /api/ai-gateway/v2/coding-agent-configs 응답 → 화면 요약 (게시된 설정이 없으면 published False)."""
    items = (raw or {}).get("coding_agent_configs") or (raw or {}).get("configs") or []
    if not items and raw and raw.get("enabled_agents"):
        items = [raw]
    if not items:
        return {"published": False}
    c = items[0]
    body = c.get("config") if isinstance(c.get("config"), dict) and "enabled_agents" in c.get("config", {}) else c
    enum2 = {v["enum"]: a for a, v in AGENTS.items()}
    agents = []
    for e in body.get("enabled_agents") or []:
        a = enum2.get(e.get("agent"))
        cfg = e.get("config") or {}
        agents.append({"agent": a or e.get("agent"), "label": AGENTS[a]["label"] if a else e.get("agent"),
                       "models": cfg.get("models") or {}, "default_model": (cfg.get("default_models") or {}).get("default_model"),
                       "smart_routing": bool((cfg.get("smart_routing") or {}).get("enabled")),
                       "tracing": bool((cfg.get("tracing") or {}).get("enabled"))})
    return {"published": True, "default_agent": enum2.get(body.get("default_agent"), body.get("default_agent")),
            "agents": agents, "mcp_servers": body.get("mcp_servers") or {}, "skills": body.get("skills") or {},
            "updated_at": c.get("update_time") or c.get("updated_at")}


@router.get("/admin", operation_id="coding_admin")
async def admin_view(days: int = 30, x: Ctx = Depends(ctx)):
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 볼 수 있습니다")
    st = get_state()
    host = _host()
    try:
        raw = await asyncio.to_thread(_do, x.caller.user_token, "GET", "/api/ai-gateway/v2/coding-agent-configs",
                                      sp_fallback=False)
        cfg, cfg_err = config_summary(raw), None
    except Exception as e:  # noqa: BLE001
        cfg, cfg_err = {"published": None}, f"{type(e).__name__}: {str(e)[:200]}"
    async with st.engine.connect() as conn:
        projects = [p for p in await repo.list_projects(conn) if p["status"] == "active"]
        rows = repo.rows((await conn.execute(select(T_CODING))).all())
    by = {r["project_id"]: r for r in rows}
    d = max(1, min(days, 90))
    usage, usage_err = [], None
    try:
        usage = await asyncio.to_thread(_run_sql, x.caller.user_token, USAGE_BY_SCHEMA_SQL,
                                        [{"name": "days", "value": str(d)},
                                         {"name": "prefix", "value": f"{st.settings.catalog}.{st.settings.project_schema_prefix}"}])
    except Exception as e:  # noqa: BLE001
        usage_err = f"{type(e).__name__}: {str(e)[:200]}"
    key2 = {k: a for a, v in AGENTS.items() for k in v["usage_keys"]}
    sch2p = {_schema_full(p).split(".", 1)[1]: p for p in projects}
    out = []
    for p in projects:
        sch = _schema_full(p).split(".", 1)[1]
        u = [r for r in usage if r.get("schema_name") == sch]
        r = by.get(p["id"])
        out.append({"key": p["key"], "name": p["name"], "set": r is not None,
                    "agents": list(r["agents"]) if r else [], "roles": list(r["roles"]) if r else [],
                    "requests": sum(int(i.get("requests") or 0) for i in u),
                    "tokens": sum(int(i.get("tokens") or 0) for i in u),
                    "by_agent": {key2.get(str(i.get("coding_agent")).lower(), i.get("coding_agent")): int(i.get("requests") or 0) for i in u}})
    other = [r for r in usage if r.get("schema_name") not in sch2p]
    return {"config": cfg, "config_error": cfg_err, "projects": out, "days": d,
            "outside_projects": {"requests": sum(int(i.get("requests") or 0) for i in other)},
            "usage_error": usage_err, "links": {"gateway": gateway_url(host), **DOCS}}


# ═══════════════════════════════════════════════════════════════════════════════
# 기존 코드 옮기기 (LLM 마이그레이션)
# ═══════════════════════════════════════════════════════════════════════════════
FRAMEWORKS: list[tuple[str, str, str]] = [  # id · 화면 이름 · import 패턴 (먼저 맞는 것)
    ("adk", "ADK", r"^\s*(from|import)\s+google\.adk\b"),
    ("langgraph", "LangGraph", r"^\s*(from|import)\s+langgraph\b"),
    ("openai-agents", "OpenAI Agents SDK", r"^\s*from\s+agents\s+import\b"),
    ("crewai", "CrewAI", r"^\s*(from|import)\s+crewai\b"),
    ("llamaindex", "LlamaIndex", r"^\s*(from|import)\s+llama_index\b"),
    ("dspy", "DSPy", r"^\s*import\s+dspy\b|^\s*from\s+dspy\b"),
    ("autogen", "AutoGen", r"^\s*(from|import)\s+(autogen|autogen_agentchat)\b"),
    ("pydantic-ai", "Pydantic AI", r"^\s*(from|import)\s+pydantic_ai\b"),
    ("strands", "Strands Agents", r"^\s*(from|import)\s+strands\b"),
    ("smolagents", "smolagents", r"^\s*(from|import)\s+smolagents\b"),
    ("claude-sdk", "Claude Agent SDK", r"^\s*(from|import)\s+claude_agent_sdk\b"),
    ("langchain", "LangChain", r"^\s*(from|import)\s+langchain(_[a-z]+)?\b"),
]
AGENT_PAT = re.compile(
    r"^\s*(root_agent|\w+_agent|agent|graph|app|crew|workflow)\s*=\s*[\w.]*(Agent|LlmAgent|SequentialAgent|ParallelAgent|"
    r"LoopAgent|StateGraph|create_react_agent|create_agent|Crew|ReActAgent|FunctionAgent|AssistantAgent|CodeAgent|"
    r"ToolCallingAgent|compile)\b|^\s*\w+\s*=\s*\w+\.compile\(", re.M)
TEXT_EXT = (".py", ".yaml", ".yml", ".toml", ".txt", ".md", ".json", ".jsonl", ".csv", ".cfg", ".ini", ".env.example")
SKIP_DIRS = ("/.git/", "/node_modules/", "/__pycache__/", "/.venv/", "/venv/", "/dist/", "/build/")
MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL = 400, 200_000, 4_000_000


def framework_of(text: str) -> str | None:
    for fid, _, pat in FRAMEWORKS:
        if re.search(pat, text, re.M):
            return fid
    return None


def find_agents(files: dict[str, str]) -> list[dict]:
    """저장소 파일 → 에이전트 후보. 프레임워크 import 가 있고 에이전트를 만드는 줄이 있는 .py 파일 하나 = 에이전트 하나.
    ADK 관례(폴더마다 agent.py 의 root_agent)는 폴더 이름을 에이전트 이름으로."""
    label = {f[0]: f[1] for f in FRAMEWORKS}
    out = []
    for path in sorted(files):
        if not path.endswith(".py") or any(d in "/" + path.strip("/") + "/" for d in SKIP_DIRS):
            continue
        t = files[path]
        fw = framework_of(t)
        if not fw or not AGENT_PAT.search(t):
            continue
        parts = path.strip("/").split("/")
        name = parts[-2] if parts[-1] in ("agent.py", "main.py", "app.py", "graph.py", "__init__.py") and len(parts) > 1 else parts[-1][:-3]
        folder = "/".join(parts[:-1])
        related = sorted(p for p in files if p != path and "/".join(p.strip("/").split("/")[:-1]) == folder
                         and p.endswith((".py", ".yaml", ".yml", ".txt", ".toml", ".md")))[:12]
        models = sorted(set(re.findall(r"""model\s*=\s*["']([^"']{3,80})["']""", t)))[:5]
        tools = sorted({f for q in [path, *related] if q.endswith(".py")
                        for f in re.findall(r"^def\s+([a-zA-Z]\w*)\s*\(", files.get(q, ""), re.M)})[:20]
        out.append({"id": re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")[:80], "entry": path, "name": name,
                    "framework": fw, "framework_label": label[fw], "folder": folder, "related": related,
                    "models": models, "functions": tools,
                    "lines": t.count("\n") + 1})
    return out


def _keep(path: str, size: int) -> bool:
    p = "/" + path.strip("/") + "/"
    return (path.endswith(TEXT_EXT) or path.rsplit("/", 1)[-1] in ("requirements.txt", "Dockerfile")) \
        and not any(s in p for s in SKIP_DIRS) and size <= MAX_FILE_BYTES


def read_zip(data: bytes) -> dict[str, str]:
    out, total = {}, 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for i in z.infolist():
            if i.is_dir() or not _keep(i.filename, i.file_size) or len(out) >= MAX_FILES:
                continue
            total += i.file_size
            if total > MAX_TOTAL:
                break
            try:
                out[i.filename] = z.read(i).decode("utf-8")
            except UnicodeDecodeError:
                continue
    # strip one common top folder (zip of a repo usually has <repo>/…)
    tops = {k.split("/", 1)[0] for k in out}
    if len(tops) == 1 and all("/" in k for k in out):
        out = {k.split("/", 1)[1]: v for k, v in out.items()}
    return out


def read_workspace(token: str | None, root: str) -> dict[str, str]:
    """워크스페이스 Git 폴더 · 폴더 → 텍스트 파일 (부르는 사람 권한, 앱 SP 로 읽지 않음)."""
    from databricks.sdk.service.workspace import ExportFormat, ObjectType

    w = _dbx().user(token)
    root = root.rstrip("/")
    out, total = {}, 0
    for o in w.workspace.list(root, recursive=True):
        if len(out) >= MAX_FILES or total > MAX_TOTAL:
            break
        if o.object_type not in (ObjectType.FILE, ObjectType.NOTEBOOK) or not o.path:
            continue
        rel = o.path[len(root):].lstrip("/")
        if not _keep(rel if o.object_type == ObjectType.FILE else rel + ".py", o.size or 0):
            continue
        try:
            fmt = ExportFormat.SOURCE if o.object_type == ObjectType.NOTEBOOK else None
            data = w.workspace.download(o.path, format=fmt).read() if fmt else w.workspace.download(o.path).read()
        except Exception as e:  # noqa: BLE001
            log.info("skip %s: %s", o.path, type(e).__name__)
            continue
        total += len(data)
        try:
            out[rel if o.object_type == ObjectType.FILE else rel + ".py"] = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return out


_SCANS: dict[str, dict] = {}   # 찾기 결과 (1시간) — 옮기기 때 zip 을 다시 올리지 않게
_TASKS: dict[str, dict] = {}   # 옮기기 진행 (폴링용, 1시간)
TTL_S = 3600


def _gc() -> None:
    now = time.monotonic()
    for d in (_SCANS, _TASKS):
        for k in [k for k, v in d.items() if now - v["t"] > TTL_S]:
            d.pop(k, None)


class ScanIn(BaseModel):
    project_key: str
    source: str = Field(pattern=r"^(workspace|zip)$")
    path: str | None = Field(default=None, max_length=500, description="워크스페이스 Git 폴더 · 폴더 경로")
    zip_b64: str | None = Field(default=None, max_length=14_000_000)
    zip_name: str | None = Field(default=None, max_length=200)


@router.post("/migrate/scan", operation_id="coding_migrate_scan")
async def migrate_scan(body: ScanIn, x: Ctx = Depends(ctx)):
    p = await _project(body.project_key)
    if not project_roles(x, p) & {"owners", "developers", "admin"}:
        raise forbidden("과제 만드는 사람 이상만 코드를 옮길 수 있습니다")
    _gc()
    if body.source == "workspace":
        if not body.path or not body.path.startswith(("/Workspace/", "/Users/", "/Repos/", "/Shared/")):
            raise Problem(400, "MIGRATE_PATH", "워크스페이스 폴더 경로를 넣으세요 — 예: /Users/<나>/<저장소>")
        path = body.path.removeprefix("/Workspace")
        try:
            files = await asyncio.to_thread(read_workspace, x.caller.user_token, path)
        except Exception as e:  # noqa: BLE001
            raise Problem(400, "MIGRATE_READ", "폴더를 읽지 못했습니다 — 경로와 읽기 권한을 확인하세요",
                          f"{type(e).__name__}: {str(e)[:200]}") from e
        label = path
    else:
        if not body.zip_b64:
            raise Problem(400, "MIGRATE_ZIP", "zip 파일을 고르세요")
        try:
            files = read_zip(base64.b64decode(body.zip_b64))
        except Exception as e:  # noqa: BLE001
            raise Problem(400, "MIGRATE_ZIP", "zip 을 열지 못했습니다", type(e).__name__) from e
        label = body.zip_name or "zip"
    agents = find_agents(files)
    evs = find_evals(files, agents)
    for a in agents:
        a["tools_found"] = tool_slots(files, a)
        a["evals"] = [{k: v for k, v in e.items()} for e in evs if e["agent"] in (a["id"], None)
                      ] if len(agents) > 1 else [{**e, "assigned": True} for e in evs]
        for e in a["evals"]:
            e.setdefault("assigned", e["agent"] == a["id"])
        a["runtime_found"] = runtime_found(files, a)
        a["features"] = features_of(files, a, a["tools_found"], a["evals"], a["runtime_found"])
    sid = uuid.uuid4().hex
    _SCANS[sid] = {"t": time.monotonic(), "files": files, "agents": agents, "project": p["key"], "by": x.email,
                   "label": label, "kind": body.source}
    fws: dict[str, int] = {}
    for a in agents:
        fws[a["framework_label"]] = fws.get(a["framework_label"], 0) + 1
    view = [{**a, "evals": [{k: v for k, v in e.items() if k != "rows"} | {"rows": len(e["rows"]), "sample": e["rows"][:3]}
                            for e in a["evals"]]} for a in agents]
    return {"scan_id": sid, "source": label, "files": len(files), "agents": view, "frameworks": fws,
            "unassigned_evals": sum(1 for e in evs if e["agent"] is None)}


def target_model(schema_full: str) -> str:
    return f"{schema_full}.llm"


SYSTEM_PROMPT = """You migrate an existing Python agent to the Databricks way. Keep the agent's behaviour, instructions,
tool functions and control flow. Change only what is needed:
1. Entry point: a class that extends mlflow.pyfunc.ResponsesAgent with predict(self, request) returning
   ResponsesAgentResponse (mlflow.types.responses). At the end define a module-level instance
   AGENT = <YourClass>() and call mlflow.models.set_model(AGENT).
   For streaming frameworks also add predict_stream. predict may be called while an event loop is already running
   (notebooks, servers): run async framework code with a helper that uses asyncio.run when no loop is running and
   otherwise runs it in a separate thread with its own loop.
2. Model calls go through Unity AI Gateway: model service "{model}" (full Unity Catalog name).
   - LangChain / LangGraph: from databricks_langchain import ChatDatabricks;
     ChatDatabricks(model="{model}", use_ai_gateway=True). message.content can be a list of parts (reasoning +
     text) — always read the answer with this helper, never str(message.content):
       def _text(msg):
           c = msg.content
           if isinstance(c, str) and c.lstrip().startswith("[{{"):  # parts can arrive as a JSON string
               try:
                   c = json.loads(c)
               except ValueError:
                   return c
           return c if isinstance(c, str) else "".join(p.get("text", "") for p in c
                                                      if isinstance(p, dict) and p.get("type") == "text")
   - Anything else: OpenAI-compatible client, base_url = f"{{host}}/ai-gateway/mlflow/v1", model = "{model}",
     host and token from databricks.sdk.WorkspaceClient() default auth (never hard-code tokens or hosts).
3. Tracing: call the MLflow autolog for the framework if it exists (e.g. mlflow.langchain.autolog(),
   mlflow.openai.autolog(), mlflow.crewai.autolog(), mlflow.dspy.autolog(), mlflow.llama_index.autolog()),
   otherwise decorate predict with @mlflow.trace(span_type="AGENT").
4. Cloud-specific services of another vendor (search, storage, databases, secrets, session services) are replaced
   by Databricks equivalents only when it is safe and obvious (secrets -> environment variables read in app.yaml,
   in-memory session -> keep in memory); otherwise keep the call and add a TODO listing the Databricks option
   (Vector Search index, Unity Catalog table via SQL warehouse, Unity Catalog function, Lakebase).
5. Never invent APIs. If unsure, keep the original code and add a TODO.
6. The new agent.py sits at the project root. The other original files are kept unchanged at their original
   relative paths (for example cs_router/tools.py), so import them by package path (from cs_router.tools import x),
   never with relative imports.
7. If the user message has a "Tool plan", follow it exactly for each listed tool:
   - keep: keep the original tool code.
   - later: keep the original tool code and add a TODO naming the tool.
   - Unity Catalog function <c.s.f>: LangChain / LangGraph -> from databricks_langchain import UCFunctionToolkit;
     UCFunctionToolkit(function_names=["<c.s.f>"]).tools. Anything else -> from unitycatalog.ai.core.databricks import
     DatabricksFunctionClient; DatabricksFunctionClient().execute_function("<c.s.f>", {{...}}).value, wrapped as a
     tool function of the framework with the same name and arguments as the original tool when possible.
   - MCP service <c.s.n>: from databricks_mcp import DatabricksMCPClient; DatabricksMCPClient(server_url=
     f"{{host}}/ai-gateway/mcp-services/<c.s.n>", workspace_client=WorkspaceClient()) — list_tools() / call_tool(name,
     arguments), wrapped as tool functions of the framework.
8. "requirements" = only the extra packages agent.py imports, without version constraints (the shell pins tested
   versions). Use PyPI package names, not module names (databricks_agentkit comes from "databricks-agentbricks").
9. If the user message has a "Runtime plan", follow it exactly:
   - session memory: keep conversation state in process memory (the framework's in-memory session or checkpointer).
   - session managed: LangGraph / LangChain -> from databricks_agentkit.langgraph import checkpointer, thread_config;
     build the graph with checkpointer=checkpointer() and run it with config=thread_config(session_id), where
     session_id = (request.custom_inputs or {{}}).get("session_id") or a new uuid4 string. OpenAI Agents SDK ->
     from databricks_agentkit.openai import session_store; Runner.run(..., session=session_store(session_id)).
     Any other framework -> keep its in-memory session and add a TODO "managed Session Store (AGENT_SESSION_STORE)".
     The store comes from the environment variable AGENT_SESSION_STORE (set by app.yaml) — never hard-code it.
   - memory off: drop the long-term memory service and its tools; keep everything else.
   - memory managed: LangGraph / LangChain -> from databricks_agentkit.langgraph import memory_tools; add
     *memory_tools(actor) to the tools, actor = (request.custom_inputs or {{}}).get("user_id") or session_id.
     OpenAI Agents SDK -> from databricks_agentkit.openai import memory_tools (same actor). Any other framework ->
     two tool functions remember(content: str, topic: str) and recall(query: str) that, only when
     os.environ.get("AGENT_MEMORY_STORE") is set, use from databricks_agentkit import AgentKitClient;
     store = AgentKitClient().memory_stores.get(os.environ["AGENT_MEMORY_STORE"]);
     store.put(actor_id=actor, path="/" + topic, content=content) and store.search(actor_id=actor, query=query, limit=5).
   - session later / memory later: keep the original code and add a TODO.
   - secret NAME: read it with os.environ.get("NAME") when the tool runs (never at import time, never hard-coded);
     the app gets it from a secret resource.
   - drop NAME: remove the use of NAME — model calls already go through the model service and cloud credentials are
     replaced by the app identity (databricks.sdk.WorkspaceClient()).
Return ONLY one JSON object, no markdown fence:
{{"agent_py": "<full new agent.py>", "requirements": ["pkg", ...], "changes": ["what changed", ...],
  "todo": ["what a developer must check", ...], "summary": "one sentence",
  "instructions": "the agent's original system instructions, verbatim; if none, one short sentence of what it does",
  "test_questions": ["3 short questions a real user would ask this agent, in the language of its instructions"]}}
Write "changes", "todo" and "summary" in Korean (plain words). Code comments may stay in English."""


def plan_text(plan: list[dict] | None) -> str:
    """고른 도구 교체 → 프롬프트의 'Tool plan' 줄 (LLM 이 그대로 따름)."""
    lines = []
    for r in plan or []:
        a, n = r.get("action"), r.get("slot")
        if not n or a not in ("keep", "later", "replace"):
            continue
        if a == "replace" and r.get("kind") == "fn" and r.get("key"):
            lines.append(f"- {n}: replace with Unity Catalog function {r['key']}")
        elif a == "replace" and r.get("kind") == "mcp" and r.get("key"):
            lines.append(f"- {n}: replace with MCP service {r['key']}")
        else:
            lines.append(f"- {n}: {'later' if a == 'later' else 'keep'}")
    return ("Tool plan:\n" + "\n".join(lines) + "\n\n") if lines else ""


def runtime_text(rt: dict | None) -> str:
    """고른 세션 · 기억 · 비밀 값 → 프롬프트의 'Runtime plan' 줄 (LLM 이 그대로 따름)."""
    if not rt:
        return ""
    lines = []
    s, m = (rt.get("session") or {}).get("mode"), (rt.get("memory") or {}).get("mode")
    if s in ("memory", "managed", "later"):
        lines.append(f"- session: {s}")
    if m in ("off", "managed", "later"):
        lines.append(f"- memory: {m}")
    for c in rt.get("secrets") or []:
        if c.get("name") and c.get("action") in ("secret", "drop"):
            lines.append(f"- {c['action']} {c['name']}")
    return ("Runtime plan:\n" + "\n".join(lines) + "\n\n") if lines else ""


def build_messages(agent: dict, files: dict[str, str], model: str, budget: int = 60_000,
                   plan: list[dict] | None = None, runtime: dict | None = None) -> list[dict]:
    parts, used = [], 0
    for path in [agent["entry"], *agent.get("related", [])]:
        t = files.get(path, "")
        if not t:
            continue
        chunk = t[: max(0, budget - used)]
        used += len(chunk)
        parts.append(f"### FILE {path}\n{chunk}")
        if used >= budget:
            break
    user = (f"Framework: {agent['framework_label']}\nEntry file: {agent['entry']}\nAgent name: {agent['name']}\n\n"
            + plan_text(plan) + runtime_text(runtime) + "\n\n".join(parts))
    return [{"role": "system", "content": SYSTEM_PROMPT.format(model=model)}, {"role": "user", "content": user}]


def parse_llm_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object in model output")
    d = json.loads(t[i:j + 1])
    if not isinstance(d.get("agent_py"), str) or "ResponsesAgent" not in d["agent_py"]:
        raise ValueError("agent_py missing or not a ResponsesAgent")
    if not re.search(r"^AGENT\s*=", d["agent_py"], re.M):
        raise ValueError("agent_py has no module-level AGENT")
    d["requirements"] = [str(r) for r in d.get("requirements") or []][:40]
    d["changes"] = [str(r) for r in d.get("changes") or []][:20]
    d["todo"] = [str(r) for r in d.get("todo") or []][:20]
    d["instructions"] = str(d.get("instructions") or "")[:8000]
    d["test_questions"] = [str(q).strip()[:200] for q in d.get("test_questions") or [] if str(q).strip()][:5]
    return d


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (s or "agent")[:40]


BASE_REQ = ["mlflow>=3.1", "databricks-sdk"]


# 함께 깔아 확인한 버전 (셸 개발 환경 · 서버리스 시험 실행) — 버전 없이 적힌 패키지만 이 값으로 고정.
# 서버리스 pip 가 느슨한 조건에서 해를 못 찾는 일(ResolutionTooDeep)을 막음 (T190K2 실측)
KNOWN_PINS = {"mlflow": "mlflow==3.18.1", "databricks-sdk": "databricks-sdk==0.174.0",
              "databricks-langchain": "databricks-langchain==0.21.0", "langchain": "langchain==1.5.2",
              "langchain-core": "langchain-core==1.9.1", "langgraph": "langgraph==1.2.25",
              "databricks-mcp": "databricks-mcp==0.9.2", "unitycatalog-ai": "unitycatalog-ai==0.3.2",
              "databricks-openai": "databricks-openai==0.17.1", "openai-agents": "openai-agents==0.26.2",
              "databricks-agentbricks": "databricks-agentbricks==0.12.0"}


# LLM 이 모듈 이름을 패키지로 적는 일 (T190K3 실측: databricks-agentkit → 서버리스 pip 실패) → 실제 패키지
PROVIDED_BY = {"databricks-agentkit": "databricks-agentbricks", "databricks-agentbricks-langgraph": "databricks-agentbricks[langgraph]",
               "mlflow-genai": "mlflow", "unitycatalog": "unitycatalog-ai", "databricks-ai-bridge-memory": "databricks-ai-bridge[memory]"}


def req_name(r: str) -> str:
    return re.split(r"[<>=!~\[; ]", r.strip(), maxsplit=1)[0].lower().replace("_", "-")


def real_req(r: str) -> str:
    """모듈 이름으로 적힌 줄 → 그 모듈을 주는 패키지 (버전 조건은 버림 — 고정 버전은 KNOWN_PINS)."""
    return PROVIDED_BY.get(req_name(r), r.strip())


def merge_reqs(reqs: list[str], pins: dict[str, str] | None = None) -> list[str]:
    """같은 패키지는 한 줄 — 버전 조건이 있는 쪽을 남김 (mlflow · mlflow>=3.1 → mlflow>=3.1).
    ``pins`` 를 주면 그 패키지는 확인한 버전으로 고정 (LLM 이 붙인 느슨한 조건 대신)."""
    by: dict[str, str] = {}
    for r in (real_req(x) for x in reqs if x.strip()):
        if not r or r.startswith("#"):
            continue
        n = req_name(r)
        if n not in by or len(r) > len(by[n]):
            by[n] = r
    for n in list(by):
        if pins and n in pins and "==" not in by[n]:
            extra = re.match(r"^[^\[]+(\[[^\]]+\])", by[n])  # 'pkg[extra]' → 'pkg[extra]==ver'
            by[n] = pins[n].replace("==", f"{extra.group(1)}==", 1) if extra and "[" not in pins[n] else pins[n]
    return sorted(by.values())


def secret_resource(name: str) -> str:
    """환경 변수 이름 → 앱 리소스 이름 (CRM_API_KEY → crm-api-key)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "secret"


def runtime_env(rt: dict | None) -> tuple[list[str], list[str]]:
    """고른 세션 · 기억 · 비밀 값 → (app.yaml env 줄, databricks.yml 앱 리소스 줄). 비밀 값 = 앱 시크릿 리소스(READ),
    저장소 = 환경 변수 AGENT_SESSION_STORE · AGENT_MEMORY_STORE (Agent Bricks 어댑터가 읽는 이름)."""
    env, res = [], []
    for c in (rt or {}).get("secrets") or []:
        if c.get("action") == "secret" and c.get("name") and c.get("scope") and c.get("key"):
            r = secret_resource(c["name"])
            env += [f"  - name: {c['name']}", f"    valueFrom: {r}"]
            res += [f"        - name: {r}", "          secret:", f"            scope: {c['scope']}",
                    f"            key: {c['key']}", "            permission: READ"]
    for kind, var in (("session", "AGENT_SESSION_STORE"), ("memory", "AGENT_MEMORY_STORE")):
        c = (rt or {}).get(kind) or {}
        if c.get("mode") == "managed" and c.get("store"):
            env += [f"  - name: {var}", f"    value: {c['store'].split('/')[-1]}"]
    return env, res


def deploy_files(agent_slug: str, project_key: str, schema_full: str, framework: str,
                 runtime: dict | None = None, model: str | None = None) -> dict[str, str]:
    """고정 틀 — 에이전트 앱 실행 설정 · 서버 · 번들 (LLM 이 만들지 않음). 서버 = MLflow AgentServer(ResponsesAgent)."""
    env, res = runtime_env(runtime)
    app = ("command: [\"python\", \"start_server.py\"]\n"
           "env:\n  - name: MLFLOW_TRACKING_URI\n    value: databricks\n"
           "  - name: MLFLOW_EXPERIMENT_ID\n    valueFrom: experiment\n" + "".join(x + "\n" for x in env))
    server = ("# agent.py 의 AGENT 를 Responses 규격 API 로 띄웁니다 (MLflow AgentServer)\n"
              "from mlflow.genai.agent_server import AgentServer, invoke\n"
              "from mlflow.types.responses import ResponsesAgentRequest\n\n"
              "from agent import AGENT\n\n\n"
              "@invoke()\ndef handle(request: dict):\n"
              "    return AGENT.predict(ResponsesAgentRequest(**request)).model_dump(exclude_none=True)\n\n\n"
              "server = AgentServer(\"ResponsesAgent\")\napp = server.app\n\n"
              "if __name__ == \"__main__\":\n    server.run(app_import_string=\"start_server:app\")\n")
    app_name = f"agt-{project_key}-{agent_slug}"[:30].rstrip("-")
    bundle = (f"bundle:\n  name: {agent_slug}\n\n"
              "resources:\n  experiments:\n    agent_exp:\n"
              f"      name: /Workspace/Shared/agent-studio/{project_key}/{agent_slug}\n"
              "  apps:\n    agent_app:\n"
              f"      name: {app_name}\n"
              f"      description: \"{framework} 에서 옮긴 에이전트 · 모델 서비스 {model or schema_full + '.llm'}\"\n"
              "      source_code_path: .\n"
              "      resources:\n        - name: experiment\n          experiment:\n"
              "            experiment_id: ${resources.experiments.agent_exp.id}\n            permission: CAN_MANAGE\n"
              + "".join(x + "\n" for x in res) + "\n"
              "targets:\n  dev:\n    mode: development\n    default: true\n")
    return {"app.yaml": app, "start_server.py": server, "databricks.yml": bundle}


def runtime_md(rt: dict | None) -> list[str]:
    """MIGRATION.md 의 '세션 · 기억 · 비밀 값' 절 — 배포 전에 할 일(시크릿 넣기 · 저장소 권한)."""
    if not rt:
        return []
    S = {"memory": "프로세스 안 (다시 시작하면 사라짐)", "managed": "관리형 세션 저장소", "later": "나중에 정함"}
    M = {"off": "쓰지 않음", "managed": "관리형 기억 저장소", "later": "나중에 정함"}
    s, m = rt.get("session") or {}, rt.get("memory") or {}
    out = ["## 세션 · 기억 · 비밀 값"]
    if s.get("mode"):
        out.append(f"- 세션: {S.get(s['mode'], s['mode'])}" + (f" `{s['store']}` (환경 변수 AGENT_SESSION_STORE)" if s.get("store") and s["mode"] == "managed" else ""))
    if m.get("mode"):
        out.append(f"- 기억: {M.get(m['mode'], m['mode'])}" + (f" `{m['store']}` (환경 변수 AGENT_MEMORY_STORE)" if m.get("store") and m["mode"] == "managed" else ""))
    if "managed" in (s.get("mode"), m.get("mode")):
        out.append("- [ ] 배포 뒤 에이전트 앱 서비스 주체에게 저장소 쓰기 권한 주기 (관리 › 기억)")
    for c in rt.get("secrets") or []:
        if c.get("action") == "secret" and c.get("scope") and c.get("key"):
            out += [f"- 비밀 값 {c['name']} → 시크릿 `{c['scope']}/{c['key']}` (앱 리소스 {secret_resource(c['name'])}, 읽기)",
                    f"  - [ ] 값 넣기: `databricks secrets put-secret {c['scope']} {c['key']}`"]
        elif c.get("action") == "drop":
            out.append(f"- {c['name']} 은 쓰지 않음 (모델 호출 · 인증은 Databricks 쪽으로)")
        elif c.get("name"):
            out.append(f"- [ ] {c['name']} 를 어떻게 넣을지 정하기")
    return [*out, ""]


def migration_md(agent: dict, r: dict, model: str, runtime: dict | None = None) -> str:
    lines = [f"# {agent['name']} — 옮긴 기록", "", f"- 원래 프레임워크: {agent['framework_label']}",
             f"- 원래 진입 파일: {agent['entry']}", f"- 모델 서비스: {model} (Unity AI Gateway)", "",
             "## 바꾼 점", *[f"- {c}" for c in r.get("changes") or ["(없음)"]], "",
             "## 확인할 일", *[f"- [ ] {c}" for c in r.get("todo") or ["(없음)"]], "",
             *runtime_md(runtime),
             "## 시험", "- 로컬: `pip install -r requirements.txt` → `python smoke_test.py --q \"질문\"`",
             "- 서버로: `python start_server.py` → `POST http://localhost:8000/invocations` 본문 "
             "`{\"input\": [{\"role\": \"user\", \"content\": \"질문\"}]}`",
             "- 평가 세트(있으면): `eval/dataset.jsonl` (MLflow 평가 데이터셋 모양) · 채점 기준 `eval/scorers.py`", "",
             "## 배포", "- `databricks bundle deploy` → `databricks bundle run agent_app`",
             "- 배포 뒤 Agent Studio › 새 에이전트 › 코드로 만들기 › 기존 코드 가져오기에서 앱 이름으로 등록"]
    return "\n".join(lines) + "\n"


async def _chat(token: str | None, model: str, messages: list[dict], max_tokens: int = 16000) -> str:
    import httpx

    if not token:
        raise PermissionError("no user token")
    async with httpx.AsyncClient(timeout=300) as c:
        r = await c.post(f"{_host()}/ai-gateway/mlflow/v1/chat/completions",
                         headers={"Authorization": f"Bearer {token}"},
                         json={"model": model, "messages": messages, "max_tokens": max_tokens})
    if r.status_code >= 400:
        raise RuntimeError(f"model service HTTP {r.status_code}: {r.text[:300]}")
    msg = r.json()["choices"][0]["message"]["content"]
    if isinstance(msg, list):
        msg = "".join(p.get("text", "") for p in msg if isinstance(p, dict))
    return msg or ""


async def convert_one(token: str | None, agent: dict, files: dict[str, str], model: str, project_key: str,
                      schema_full: str, chat=None, *, plan: list[dict] | None = None, evals: list[dict] | None = None,
                      step=None, llm_model: str | None = None, runtime: dict | None = None,
                      scorer: dict | None = None, eval_pick: list[str] | None = None) -> dict:
    """``model`` = 옮긴 에이전트가 부를 과제 모델 서비스, ``llm_model`` = 옮기기(코드 바꾸기)에 쓸 과제 모델 서비스."""
    chat = chat or _chat
    step = step or (lambda n: None)
    llm = llm_model or model
    step(2)
    msgs = build_messages(agent, files, model, plan=plan, runtime=runtime)
    text = await chat(token, llm, msgs)
    try:
        r = parse_llm_json(text)
    except Exception:  # noqa: BLE001 — one repair round
        text = await chat(token, llm, [*msgs, {"role": "assistant", "content": text[:20000]},
                                       {"role": "user", "content": "Return only the JSON object described above."}])
        r = parse_llm_json(text)
    step(3)
    s = slug(agent["name"])
    extra = set()
    for p in plan or []:
        if p.get("action") == "replace" and p.get("kind") == "fn":
            extra.add("databricks-langchain" if agent["framework"] in ("langgraph", "langchain") else "unitycatalog-ai")
        if p.get("action") == "replace" and p.get("kind") == "mcp":
            extra.add("databricks-mcp")
    ab = agentkit_req(agent["framework"], runtime)
    if ab:
        extra.add(ab)
    req = merge_reqs([*BASE_REQ, *extra, *(x for x in r["requirements"] if x and len(x) < 80)], KNOWN_PINS)
    pool = [row for e in evals or [] for row in e.get("rows") or []]
    if eval_pick is not None:
        keep = set(eval_pick)
        pool = [row for row in pool if row.get("rid") in keep]
    rows = rename_tool_calls(pool, plan)
    out = {"agent.py": r["agent_py"], "requirements.txt": "\n".join(req) + "\n",
           "MIGRATION.md": migration_md(agent, r, model, runtime), "smoke_test.py": SMOKE_TEST,
           **deploy_files(s, project_key, schema_full, agent["framework_label"], runtime, model)}
    if rows:
        out["eval/dataset.jsonl"] = "".join(json.dumps(mlflow_record(x), ensure_ascii=False) + "\n" for x in rows)
        out["eval/scorers.py"] = scorers_py(scorer)
    stem = agent["entry"].rsplit("/", 1)[-1].removesuffix(".py")
    for rel in agent.get("related", []):  # original helper modules, unchanged, at their original paths
        if rel.endswith(".py") and rel in files and rel not in out:
            out[rel] = files[rel]
            # 원래 패키지 __init__.py 가 옛 진입 파일(옮기지 않음)을 import 하면 비움 — ADK 관례 'from . import agent'
            if rel.endswith("__init__.py") and re.search(rf"\bimport\s+{re.escape(stem)}\b|from\s+\.{re.escape(stem)}\b", files[rel]):
                out[rel] = f"# 원래 파일은 '{stem}' 을 불러왔으나 옮긴 진입 파일은 맨 위 agent.py 입니다\n"
                r["changes"] = [*r["changes"], f"{rel} 가 옛 진입 파일을 불러오지 않게 비움"]
    if agent.get("folder") and f"{agent['folder']}/__init__.py" not in out and any(k.startswith(agent["folder"] + "/") for k in out):
        out[f"{agent['folder']}/__init__.py"] = ""
    try:
        compile(r["agent_py"], "agent.py", "exec")
        syntax = None
    except SyntaxError as e:
        syntax = f"agent.py {e.lineno}번째 줄 문법 오류 — 저장 전 고치세요"
    step(4)
    todo = ([syntax] if syntax else []) + r["todo"] + [f"{p['slot']} 도구 교체를 나중에 정하기" for p in plan or []
                                                       if p.get("action") == "later"] + runtime_todo(runtime)
    return {"slug": s, "files": out, "changes": r["changes"], "todo": todo, "summary": r.get("summary") or "",
            "syntax_ok": syntax is None, "instructions": r["instructions"], "test_questions": r["test_questions"],
            "eval_rows": rows, "diffs": file_diffs(agent, files, out), "model": model, "llm_model": llm,
            "runtime": runtime or {}}


class ToolChoice(BaseModel):
    slot: str = Field(max_length=120)
    action: str = Field(pattern=r"^(keep|replace|later)$")
    kind: str | None = Field(default=None, pattern=r"^(fn|mcp)$")
    key: str | None = Field(default=None, max_length=255)
    name: str | None = Field(default=None, max_length=200)
    spec: dict | None = None


class StoreChoice(BaseModel):
    mode: str = Field(pattern=r"^(memory|managed|later|off)$")
    store: str | None = Field(default=None, pattern=r"^((session|memory)-stores/)?[a-z0-9][a-z0-9-]{0,62}$")


class SecretChoice(BaseModel):
    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,63}$")
    action: str = Field(pattern=r"^(secret|drop|later)$")
    scope: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._-]{1,128}$")
    key: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._-]{1,128}$")


class RuntimeChoice(BaseModel):
    session: StoreChoice | None = None
    memory: StoreChoice | None = None
    secrets: list[SecretChoice] = Field(default_factory=list, max_length=40)


class ScorerIn(BaseModel):
    match: str = Field(default="order", pattern=r"^(order|contains|exact)$")
    args: bool = False


class ConvertIn(BaseModel):
    scan_id: str
    agent_ids: list[str] = Field(min_length=1, max_length=10)
    tools: dict[str, list[ToolChoice]] = Field(default_factory=dict, description="에이전트 id → 도구 교체")
    evals: dict[str, list[str]] | None = Field(default=None, description="에이전트 id → 쓸 평가 파일 (비우면 찾은 것 모두)")
    eval_rows: dict[str, list[str]] | None = Field(default=None, description="에이전트 id → 쓸 평가 행(rid), 없으면 고른 파일의 모든 행")
    scorer: ScorerIn = Field(default_factory=ScorerIn, description="기대 도구 호출 채점 방법")
    model: str | None = Field(default=None, max_length=255, description="옮기기에 쓸 과제 모델 서비스 (비우면 <과제>.llm)")
    agent_model: str | None = Field(default=None, max_length=255, description="옮긴 에이전트가 부를 과제 모델 서비스")
    runtime: dict[str, RuntimeChoice] = Field(default_factory=dict, description="에이전트 id → 세션 · 기억 · 비밀 값")


STEPS = ["계획", "코드 바꾸기", "파일 만들기", "점검"]


def _start(task: dict, sc: dict, picked: list[dict], token: str | None, p: dict, sch: str) -> None:
    """에이전트마다 옮기기 (동시에 3개) — 처음 시작 · 실패 다시 모두 이 길."""
    sem = asyncio.Semaphore(3)
    by = {it["id"]: it for it in task["items"]}

    async def run(a: dict):
        it = by[a["id"]]
        for k in ("error", "files", "changes", "todo", "summary", "seconds", "saved", "test", "draft", "diffs",
                  "reviewed"):
            it.pop(k, None)
        it.update(state="queued", step=0)
        async with sem:
            it.update(state="running", step=1)
            t0 = time.monotonic()
            ev_files = set(task["evals"].get(a["id"]) or [])
            evs = [e for e in a.get("evals") or [] if e["path"] in ev_files]
            pick = (task.get("eval_rows") or {}).get(a["id"])
            try:
                r = await convert_one(token, a, sc["files"], task.get("agent_model") or task["model"], p["key"], sch,
                                      plan=task["tools"].get(a["id"]) or [], evals=evs,
                                      step=lambda n: it.__setitem__("step", n), llm_model=task["model"],
                                      runtime=(task.get("runtime") or {}).get(a["id"]), scorer=task.get("scorer"),
                                      eval_pick=pick)
                it.update(r, state="done", step=4)
            except Exception as e:  # noqa: BLE001
                it.update(state="failed", error=f"{type(e).__name__}: {str(e)[:300]}")
            it["seconds"] = round(time.monotonic() - t0, 1)

    async def all_():
        await asyncio.gather(*[run(a) for a in picked])
        task["state"] = "done"

    task["state"] = "running"
    task["_job"] = asyncio.create_task(all_())


def _scan_for(scan_id: str, x: Ctx) -> dict:
    sc = _SCANS.get(scan_id)
    if not sc or sc["by"].lower() != x.email.lower():
        raise Problem(404, "MIGRATE_SCAN_GONE", "찾기 결과가 없습니다 — 다시 찾아 주세요")
    return sc


def _task_for(task_id: str, x: Ctx) -> dict:
    t = _TASKS.get(task_id)
    if not t or t["by"].lower() != x.email.lower():
        raise Problem(404, "MIGRATE_TASK_GONE", "옮기기 기록이 없습니다 — 다시 시작해 주세요")
    return t


@router.post("/migrate/convert", status_code=202, operation_id="coding_migrate_convert")
async def migrate_convert(body: ConvertIn, x: Ctx = Depends(ctx)):
    """고른 에이전트를 과제 모델 서비스로 옮긴다 — 여럿을 한 번에(동시에 3개), 진행은 tasks 로 폴링.
    ``tools`` = 에이전트마다 원래 도구를 Databricks 도구(UC 함수 · MCP 서비스)로 바꿀지, ``evals`` = 바꿀 평가 파일."""
    _gc()
    sc = _scan_for(body.scan_id, x)
    p = await _project(sc["project"])
    if not project_roles(x, p) & {"owners", "developers", "admin"}:
        raise forbidden("과제 만드는 사람 이상만 코드를 옮길 수 있습니다")
    picked = [a for a in sc["agents"] if a["id"] in set(body.agent_ids)]
    if not picked:
        raise Problem(400, "MIGRATE_NONE", "옮길 에이전트를 고르세요")
    sch = _schema_full(p)
    model = pick_model(body.model, sch)
    agent_model = pick_model(body.agent_model, sch) if body.agent_model else model
    tid = uuid.uuid4().hex
    evals = {a["id"]: (body.evals or {}).get(a["id"]) if a["id"] in (body.evals or {})
             else [e["path"] for e in a.get("evals") or [] if e.get("assigned")] for a in picked}
    task = {"t": time.monotonic(), "by": x.email, "project": p["key"], "model": model, "state": "running",
            "agent_model": agent_model, "scorer": body.scorer.model_dump(),
            "eval_rows": {k: v for k, v in (body.eval_rows or {}).items()},
            "runtime": {k: v.model_dump(exclude_none=True) for k, v in body.runtime.items()},
            "scan": body.scan_id, "source": sc["label"], "source_kind": sc.get("kind", "workspace"),
            "tools": {k: [c.model_dump() for c in v] for k, v in body.tools.items()}, "evals": evals,
            "items": [{"id": a["id"], "name": a["name"], "framework": a["framework"],
                       "framework_label": a["framework_label"], "entry": a["entry"], "state": "queued", "step": 0}
                      for a in picked]}
    _TASKS[tid] = task
    _start(task, sc, picked, x.caller.user_token, p, sch)
    return {"task_id": tid, "model": model, "agent_model": agent_model, "items": len(picked)}


class RetryIn(BaseModel):
    agent_ids: list[str] | None = Field(default=None, max_length=10, description="비우면 실패한 것 모두")


@router.post("/migrate/tasks/{task_id}/retry", status_code=202, operation_id="coding_migrate_retry")
async def migrate_retry(task_id: str, body: RetryIn, x: Ctx = Depends(ctx)):
    """실패한 에이전트만 다시 옮기기 (같은 도구 교체 · 평가 파일)."""
    t = _task_for(task_id, x)
    if t["state"] == "running":
        raise Problem(409, "MIGRATE_RUNNING", "아직 옮기는 중입니다 — 끝난 뒤 다시 하세요")
    sc = _scan_for(t["scan"], x)
    ids = set(body.agent_ids or [it["id"] for it in t["items"] if it["state"] == "failed"])
    picked = [a for a in sc["agents"] if a["id"] in ids and any(it["id"] == a["id"] for it in t["items"])]
    if not picked:
        raise Problem(400, "MIGRATE_NONE", "다시 옮길 에이전트가 없습니다")
    p = await _project(t["project"])
    t["t"] = time.monotonic()
    _start(t, sc, picked, x.caller.user_token, p, _schema_full(p))
    return {"task_id": task_id, "items": len(picked)}


def task_view(t: dict) -> dict:
    hidden = {"eval_rows"}
    items = []
    for it in t["items"]:
        v = {k: val for k, val in it.items() if k not in hidden}
        v["eval_count"] = len(it.get("eval_rows") or [])
        if it.get("state") == "done":
            v["test_defaults"] = test_questions_of(it)
        items.append(v)
    return {"state": t["state"], "model": t["model"], "agent_model": t.get("agent_model") or t["model"],
            "project": t["project"], "source": t.get("source"),
            "source_kind": t.get("source_kind"), "steps": STEPS, "host": _host(), "items": items}


@router.get("/migrate/tasks/{task_id}", operation_id="coding_migrate_task")
async def migrate_task(task_id: str, x: Ctx = Depends(ctx)):
    return task_view(_task_for(task_id, x))


class SaveIn(BaseModel):
    task_id: str
    folder: str | None = Field(default=None, max_length=400, description="비우면 /Users/<나>/agents")


def save_files(token: str | None, base: str, items: list[dict]) -> list[dict]:
    """내 워크스페이스 폴더에 에이전트마다 새 폴더로 저장 — 이미 있으면 이름 뒤에 숫자를 붙임(덮어쓰지 않음)."""
    from databricks.sdk.service.workspace import ImportFormat

    w = _dbx().user(token)
    out = []
    for it in items:
        root, n = f"{base}/{it['slug']}", 1
        while True:
            try:
                w.workspace.get_status(root)
                n += 1
                root = f"{base}/{it['slug']}-{n}"
            except Exception:  # noqa: BLE001 — not found → free
                break
        w.workspace.mkdirs(root)
        for rel, content in it["files"].items():
            if "/" in rel:
                w.workspace.mkdirs(f"{root}/{rel.rsplit('/', 1)[0]}")
            w.workspace.upload(f"{root}/{rel}", content.encode("utf-8"), format=ImportFormat.AUTO, overwrite=False)
        it["saved"] = root
        out.append({"id": it["id"], "folder": root, "files": len(it["files"])})
    return out


@router.post("/migrate/save", operation_id="coding_migrate_save")
async def migrate_save(body: SaveIn, x: Ctx = Depends(ctx)):
    t = _TASKS.get(body.task_id)
    if not t or t["by"].lower() != x.email.lower():
        raise Problem(404, "MIGRATE_TASK_GONE", "옮기기 기록이 없습니다 — 다시 시작해 주세요")
    done = [it for it in reviewed_items(t) if not it.get("saved")]
    if not done:
        if any(it.get("state") == "done" and not it.get("reviewed") and not it.get("saved") for it in t["items"]):
            raise Problem(409, "MIGRATE_NOT_REVIEWED", "먼저 바꿀 코드를 확인하세요 — 확인한 에이전트만 저장합니다")
        raise Problem(409, "MIGRATE_NOT_DONE", "저장할 새 결과가 없습니다 — 끝난 것은 이미 저장했습니다"
                      if any(it.get("saved") for it in t["items"]) else "저장할 결과가 아직 없습니다")
    base = (body.folder or f"/Users/{x.email}/agents").removeprefix("/Workspace").rstrip("/")
    if not base.startswith(f"/Users/{x.email}"):
        raise Problem(400, "MIGRATE_FOLDER", "내 사용자 폴더(/Users/<나>/…) 안에만 저장합니다")
    try:
        saved = await asyncio.to_thread(save_files, x.caller.user_token, base, done)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MIGRATE_SAVE", "워크스페이스 폴더에 저장하지 못했습니다", f"{type(e).__name__}: {str(e)[:200]}") from e
    p = await _project(t["project"])
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="coding.migrate.save", target_type="project", target_id=p["key"],
                           project_id=p["id"], detail={"folders": [s["folder"] for s in saved], "model": t["model"]})
    host = _host()
    return {"saved": [{**s, "url": f"{host}/#workspace{s['folder']}"} for s in saved],
            "next": "폴더에서 databricks bundle deploy → databricks bundle run agent_app"}


# ═══════════════════════════════════════════════════════════════════════════════
# 옮기기 2 (T190K2) — 도구 교체 고르기 · 평가 세트 변환 · 시험 실행 · 결과 받기(zip · Git) · 초안 등록
# ═══════════════════════════════════════════════════════════════════════════════
# 원래 코드의 '다른 곳 전용' 도구 → 갈래 (화면엔 갈래 이름만). 마지막 값 = 바꿀 Databricks 도구를 고를 때 찾는 낱말
TOOL_CATS: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("web_search", "웹 검색", r"\b(google_search|GoogleSearchTool|TavilySearch\w*|DuckDuckGoSearch\w*|BingSearch\w*|"
     r"WebSearchTool|SerpAPIWrapper|BraveSearch\w*)\b", ("web_search", "web search", "search")),
    ("code_exec", "코드 실행", r"\b(BuiltInCodeExecutor|VertexAiCodeExecutor|CodeInterpreterTool|PythonREPLTool|"
     r"PythonAstREPLTool|UnsafeLocalCodeExecutor)\b", ("sandbox", "python", "code")),
    ("doc_search", "사내 문서 검색", r"\b(VertexAiSearchTool|VertexAiRagRetrieval|vertex_ai_rag_retrieval|FileSearchTool|"
     r"\w+RetrieverTool|as_retriever)\b", ("vector", "knowledge", "retriev", "search")),
    ("sql", "표 조회", r"\b(BigQueryToolset|BigQuery\w*Tool\w*|SQLDatabaseToolkit|QuerySQLDataBaseTool|SpannerToolset)\b",
     ("sql", "genie", "query")),
    ("mcp", "MCP 도구", r"\b(MCPToolset|McpToolset|MultiServerMCPClient|StdioServerParameters|SseServerParams|"
     r"StreamableHTTPConnectionParams)\b", ()),
]
CAT_LABEL = {c[0]: c[1] for c in TOOL_CATS} | {"function": "함수 도구"}
TOOL_LIST_PAT = re.compile(r"(?:\btools\s*=\s*|bind_tools\(\s*|ToolNode\(\s*)\[([^\]]*)\]", re.S)
TOOL_DECO_PAT = re.compile(r"^@(?:\w+\.)?tool\b[^\n]*\n(?:@[^\n]*\n)*\s*(?:async\s+)?def\s+([a-zA-Z]\w*)", re.M)
WRAPPERS = {"FunctionTool", "Tool", "StructuredTool", "AgentTool", "func", "function", "tool", "from_function"}


def _line_of(text: str, i: int) -> int:
    return text.count("\n", 0, i) + 1


def _doc_of(text: str, fn: str) -> str:
    m = re.search(rf"^\s*(?:async\s+)?def\s+{re.escape(fn)}\s*\([^)]*\)[^:]*:\s*\n\s+(?:\"\"\"|''')(.+?)(?:\"\"\"|'''|\n)",
                  text, re.M | re.S)
    return m.group(1).strip().splitlines()[0][:160] if m else ""


def tool_slots(files: dict[str, str], agent: dict) -> list[dict]:
    """에이전트가 부르던 도구 — 함수 도구(코드에 있음)와 다른 곳 전용 도구(웹 검색 · 코드 실행 · 문서 검색 · 표 조회 · MCP).
    함수 도구는 기본 '그대로', 다른 곳 전용은 기본 '나중에'(바꿀 것을 고르면 '바꾸기')."""
    paths = [agent["entry"], *[r for r in agent.get("related", []) if r.endswith(".py")]]
    out: list[dict] = []
    seen: set[str] = set()
    defs = {m.group(1): (pth, _line_of(files.get(pth, ""), m.start()))
            for pth in paths for m in re.finditer(r"^(?:async\s+)?def\s+([a-zA-Z]\w*)\s*\(", files.get(pth, ""), re.M)}
    for pth in paths:
        t = files.get(pth, "")
        for cat, _label, pat, _ in TOOL_CATS:
            for m in re.finditer(pat, t):
                n = m.group(1)
                if n in seen:
                    continue
                seen.add(n)
                out.append({"slot": n, "category": cat, "label": CAT_LABEL[cat], "kind": "vendor", "file": pth,
                            "line": _line_of(t, m.start()), "default": "later", "desc": ""})
    names: list[str] = []
    for pth in paths:
        t = files.get(pth, "")
        for m in TOOL_LIST_PAT.finditer(t):
            names += [n.split(".")[-1] for n in re.findall(r"[A-Za-z_][\w.]*", m.group(1))]
        names += TOOL_DECO_PAT.findall(t)
    for n in names:
        if n in seen or n in WRAPPERS or n in ("True", "False", "None") or n[0].isupper():
            continue
        seen.add(n)
        pth, line = defs.get(n, (agent["entry"], 0))
        out.append({"slot": n, "category": "function", "label": CAT_LABEL["function"], "kind": "function", "file": pth,
                    "line": line, "default": "keep", "desc": _doc_of(files.get(pth, ""), n)})
    return out[:30]


def _score(slot: dict, item: dict) -> int:
    txt = f"{item.get('key', '')} {item.get('name', '')} {item.get('description') or ''}".lower()
    if slot["kind"] == "function":
        if item["kind"] == "fn" and item.get("name", "").lower() == slot["slot"].lower():
            return 10
        return 5 if item["kind"] == "fn" and slot["slot"].lower() in txt else 0
    keys = next((c[3] for c in TOOL_CATS if c[0] == slot["category"]), ())
    s = sum(3 for k in keys if k in txt)
    if slot["category"] == "mcp" and item["kind"] == "mcp" and item.get("source") != "managed":
        s += 4
    return s


def tool_options(slot: dict, items: list[dict], limit: int = 12) -> dict:
    """한 도구 자리에 고를 수 있는 Databricks 도구(UC 함수 · MCP 서비스) — 맞는 순서, 추천 = 점수 3 이상 첫째."""
    cand = [i for i in items if i.get("kind") in ("fn", "mcp") and i.get("spec")]
    first = "fn" if slot["kind"] == "function" else "mcp"
    ranked = sorted(cand, key=lambda i: (-_score(slot, i), i["kind"] != first, i.get("name", "")))
    best = ranked[0] if ranked and _score(slot, ranked[0]) >= 3 else None
    opts = [{"kind": i["kind"], "key": i["key"], "name": i["name"], "kind_label": i.get("kind_label"),
             "source_label": i.get("source_label"), "risk": i.get("risk"), "risk_label": i.get("risk_label"),
             "spec": i["spec"], "fit": _score(slot, i) >= 3} for i in ranked[:limit]]
    default = ({"action": "replace", "kind": best["kind"], "key": best["key"], "name": best["name"]}
               if best and slot["kind"] == "vendor" else {"action": slot["default"]})
    return {**slot, "options": opts, "suggested": best["key"] if best else None, "choice": default}


# ── 평가 세트 → MLflow 평가 데이터셋 모양 ──────────────────────────────────────────────────────────
EVAL_PAT = re.compile(r"(\.evalset\.json$|\.test\.json$|(^|/)(evals?|evaluation|eval_?sets?)/[^/]+\.(json|jsonl|csv)$|"
                      r"(^|/)[^/]*eval[^/]*\.(json|jsonl|csv)$)", re.I)
Q_KEYS = ("question", "query", "input", "prompt", "user_input", "request", "inputs")
A_KEYS = ("expected_response", "reference", "answer", "expected", "ground_truth", "expected_output", "output", "response")


def _parts_text(c: Any) -> str:
    if isinstance(c, dict):
        if c.get("parts"):
            return "".join(str(p.get("text") or "") for p in c["parts"] if isinstance(p, dict)).strip()
        return str(c.get("content") or c.get("text") or "").strip()
    return str(c or "").strip()


def _adk_case(c: dict) -> dict | None:
    conv = c.get("conversation") or []
    if not conv:
        return None
    hist = []
    for inv in conv[:-1]:
        hist += [{"role": "user", "content": _parts_text(inv.get("user_content"))},
                 {"role": "assistant", "content": _parts_text(inv.get("final_response"))}]
    last = conv[-1]
    tools = [{"name": t.get("name"), "arguments": t.get("args") or {}}
             for t in ((last.get("intermediate_data") or {}).get("tool_uses") or []) if t.get("name")]
    q = _parts_text(last.get("user_content"))
    return {"question": q, "history": [h for h in hist if h["content"]], "expected_response":
            _parts_text(last.get("final_response")) or None, "expected_tool_calls": tools, "id": c.get("eval_id")} if q else None


def _row_of(d: dict) -> dict | None:
    hist: list[dict] = []
    q = None
    for k in Q_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            q = v.strip()
            break
        if isinstance(v, dict):  # {"inputs": {"question": …}} · {"input": {"messages": […]}} · ResponsesAgent {"input": […]}
            inner = v.get("messages") or v.get("input")
            if isinstance(inner, dict):
                inner = inner.get("messages")
            if isinstance(inner, list) and inner:
                msgs = [{"role": m.get("role", "user"), "content": _parts_text(m)} for m in inner if isinstance(m, dict)]
                q, hist = msgs[-1]["content"], msgs[:-1]
            else:
                q = next((str(v[x]).strip() for x in Q_KEYS if isinstance(v.get(x), str) and v[x].strip()), None)
            if q:
                break
        if isinstance(v, list) and v and isinstance(v[-1], dict):
            msgs = [{"role": m.get("role", "user"), "content": _parts_text(m)} for m in v if isinstance(m, dict)]
            q, hist = msgs[-1]["content"], msgs[:-1]
            break
    if not q:
        return None
    exp = d.get("expectations") if isinstance(d.get("expectations"), dict) else d
    a = next((str(exp[k]).strip() for k in A_KEYS if isinstance(exp.get(k), str) and str(exp[k]).strip()), None)
    raw_tools = exp.get("expected_tool_calls") or d.get("expected_tool_use") or exp.get("expected_tools") or []
    tools = []
    for t in raw_tools if isinstance(raw_tools, list) else []:
        if isinstance(t, str):
            tools.append({"name": t, "arguments": {}})
        elif isinstance(t, dict) and (t.get("name") or t.get("tool_name")):
            tools.append({"name": t.get("name") or t.get("tool_name"),
                          "arguments": t.get("arguments") or t.get("args") or t.get("tool_input") or {}})
    return {"question": q, "history": hist, "expected_response": a, "expected_tool_calls": tools}


def parse_eval(path: str, text: str) -> tuple[str, list[dict]]:
    """평가 파일 하나 → (형식, 행). ADK 평가 세트 · ADK test.json · JSON/JSONL/CSV 행 (질문 · 기대 답 · 기대 도구 호출)."""
    import csv

    try:
        if path.lower().endswith(".jsonl"):
            data: Any = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
        elif path.lower().endswith(".csv"):
            data = list(csv.DictReader(io.StringIO(text)))
        else:
            data = json.loads(text)
    except Exception:  # noqa: BLE001
        return "", []
    if isinstance(data, dict) and isinstance(data.get("eval_cases"), list):
        rows = [r for c in data["eval_cases"] if isinstance(c, dict) and (r := _adk_case(c))]
        return "adk-evalset", rows
    if isinstance(data, dict):
        data = next((data[k] for k in ("cases", "examples", "data", "records", "rows") if isinstance(data.get(k), list)), [])
    if not isinstance(data, list):
        return "", []
    fmt = "adk-test" if any(isinstance(d, dict) and "expected_tool_use" in d for d in data) else (
        "mlflow" if any(isinstance(d, dict) and "inputs" in d for d in data) else "rows")
    return fmt, [r for d in data if isinstance(d, dict) and (r := _row_of(d))]


EVAL_FMT_LABEL = {"adk-evalset": "ADK 평가 세트", "adk-test": "ADK 시험 파일", "mlflow": "MLflow 데이터셋", "rows": "질문 · 답 행"}


def find_evals(files: dict[str, str], agents: list[dict]) -> list[dict]:
    """저장소 안 평가 파일 → 어느 에이전트 것인지 (폴더 · 이름이 경로에 있으면 그 에이전트, 모르면 None)."""
    out = []
    for pth in sorted(files):
        if not EVAL_PAT.search(pth) or pth.rsplit("/", 1)[-1] in ("test_config.json", "package.json", "tsconfig.json"):
            continue
        fmt, rows = parse_eval(pth, files[pth])
        if not rows:
            continue
        low, owner = pth.lower(), None
        for a in sorted(agents, key=lambda a: -len(a.get("folder") or "")):
            leaf = (a.get("folder") or "").split("/")[-1].lower()
            if (a.get("folder") and low.startswith(a["folder"].lower() + "/")) or (leaf and leaf in low) \
                    or a["name"].lower() in low:
                owner = a["id"]
                break
        for i, r in enumerate(rows):
            r["file"] = pth
            r["rid"] = f"{pth}#{i}"
        out.append({"path": pth, "format": fmt, "format_label": EVAL_FMT_LABEL.get(fmt, fmt), "rows": rows[:500],
                    "multi_turn": sum(1 for r in rows if r["history"]), "agent": owner})
    return out


def rename_tool_calls(rows: list[dict], plan: list[dict] | None) -> list[dict]:
    """기대 도구 호출의 원래 도구 이름 → 바꾼 도구 이름 (UC 함수 = 함수 이름, MCP = 서비스 이름)."""
    m = {p["slot"]: (p.get("key") or "").split(".")[-1] for p in plan or []
         if p.get("action") == "replace" and p.get("key")}
    out = []
    for r in rows:
        r2 = {**r, "expected_tool_calls": [{**t, "name": m.get(t["name"], t["name"]),
                                            **({"was": t["name"]} if t["name"] in m else {})}
                                           for t in r.get("expected_tool_calls") or []]}
        out.append(r2)
    return out


def mlflow_record(r: dict) -> dict:
    """옮긴 에이전트(ResponsesAgent)의 요청 모양 그대로 — inputs = {"input": [대화]}."""
    exp = {k: v for k, v in (("expected_response", r.get("expected_response")),
                             ("expected_tool_calls", [{"name": t["name"], "arguments": t.get("arguments") or {}}
                                                      for t in r.get("expected_tool_calls") or []] or None)) if v}
    rec: dict[str, Any] = {"inputs": {"input": [*(r.get("history") or []), {"role": "user", "content": r["question"]}]}}
    if exp:
        rec["expectations"] = exp
    if r.get("file"):
        rec["tags"] = {"source_file": r["file"][-200:]}
    return rec


def record_in(r: dict) -> dict:
    """평가 탭(트랙 F) 데이터셋 저장 API 의 한 행 (RecordIn) — 질문 · 앞 대화 · 기대 답 + 태그(원래 파일 · 기대 도구)."""
    tags = {"migrated_from": "code"}
    if r.get("file"):
        tags["source_file"] = r["file"][-200:]
    if r.get("expected_tool_calls"):
        tags["expected_tools"] = ", ".join(t["name"] for t in r["expected_tool_calls"])[:200]
    return {"question": r["question"][:4000],
            "history": [{"role": "assistant" if h.get("role") in ("assistant", "model") else "user",
                         "content": str(h.get("content") or "")[:8000]} for h in (r.get("history") or [])][-20:],
            "expected_response": (r.get("expected_response") or None) and r["expected_response"][:8000],
            "tags": tags, "source": "human"}


SCORERS_PY = '''"""원래 평가 세트의 기대 도구 호출을 코드 채점 기준으로 — mlflow.genai.evaluate(scorers=[tool_calls_in_order])."""
from mlflow.entities import SpanType
from mlflow.genai.scorers import scorer


@scorer
def tool_calls_in_order(trace, expectations) -> bool:
    """기대 도구가 그 순서대로 불렸나 (사이에 다른 호출이 있어도 됨)."""
    want = [c["name"] for c in (expectations or {}).get("expected_tool_calls") or []]
    if not want:
        return True
    got = iter([s.name for s in trace.search_spans(span_type=SpanType.TOOL)])
    return all(any(g == w or g.endswith("." + w) or g.endswith("__" + w) for g in got) for w in want)
'''

SMOKE_TEST = '''"""옮긴 에이전트 시험 실행 — 시험 질문을 AGENT.predict 로 돌리고 답 · 트레이스 ID 를 JSON 한 줄로 냅니다.

로컬:     python smoke_test.py --q "질문 하나" --q "질문 둘" [--experiment /Users/<나>/<실험>]
서버리스: Agent Studio 기존 코드 옮기기의 '시험 실행'이 이 파일을 한 번 실행합니다 (실행한 사람 권한).
"""
import argparse
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
sys.path.insert(0, HERE)


def _text(resp) -> str:
    out = []
    for item in getattr(resp, "output", None) or []:
        d = item if isinstance(item, dict) else (item.model_dump() if hasattr(item, "model_dump") else dict(item))
        for c in d.get("content") or []:
            if isinstance(c, dict) and c.get("text"):
                out.append(c["text"])
    return "\\n".join(out)


def _emit(res, out):
    line = json.dumps(res, ensure_ascii=False, default=str)
    print("AGENT_STUDIO_RESULT " + line)
    if out:
        try:
            with open(out, "w", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:  # noqa: BLE001
            print("could not write", out, type(e).__name__)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--q", action="append", default=[])
    ap.add_argument("--experiment", default=os.environ.get("MLFLOW_EXPERIMENT_NAME"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    import mlflow
    from mlflow.types.responses import ResponsesAgentRequest

    mlflow.set_tracking_uri("databricks")
    res = {"experiment_id": None, "results": []}
    if a.experiment:
        res["experiment_id"] = mlflow.set_experiment(a.experiment).experiment_id
    try:
        from agent import AGENT
    except Exception as e:  # noqa: BLE001
        res["import_error"] = (type(e).__name__ + ": " + str(e))[:2000]
        res["trace"] = traceback.format_exc()[-3000:]
        _emit(res, a.out)
        return
    last = None
    for q in a.q or ["무엇을 도와줄 수 있나요?"]:
        t0, r = time.time(), {"question": q}
        try:
            resp = AGENT.predict(ResponsesAgentRequest(input=[{"role": "user", "content": q}]))
            r["answer"] = _text(resp)[:4000]
        except Exception as e:  # noqa: BLE001
            r["error"] = (type(e).__name__ + ": " + str(e))[:1500]
        r["seconds"] = round(time.time() - t0, 1)
        try:
            tid = mlflow.get_last_active_trace_id()
        except Exception:  # noqa: BLE001
            tid = None
        r["trace_id"] = tid if tid and tid != last else None
        last = tid or last
        res["results"].append(r)
    _emit(res, a.out)


if __name__ == "__main__":
    main()
'''


# ── 계획 (도구 교체 고르기 · 같은 이름) ──────────────────────────────────────────────────────────
async def _pick_items(x: Ctx, project_key: str) -> list[dict]:
    """트랙 E 고르기 API(/api/pick/tools)의 UC 함수 · MCP 서비스 — 그 과제에서 내가 쓸 수 있는 것만."""
    try:
        from backend.modules import pick
    except Exception:  # noqa: BLE001 — pick module not shipped
        return []
    out = []
    for kind in ("fn", "mcp"):
        try:
            r = await pick.pick_tools(project=project_key, kind=kind, q=None, agent=None, page=1, size=200, x=x)
            out += r.get("items") or []
        except Exception as e:  # noqa: BLE001
            log.warning("pick %s: %s", kind, e)
    return out


async def _existing_agents(p: dict) -> list[dict]:
    async with get_state().engine.connect() as conn:
        return await repo.list_agents(conn, [p["id"]])


def agent_name(name: str, taken: set[str]) -> str:
    """초안 이름(slug) — 같은 이름이 과제에 있으면 '-migrated', '-migrated-2' …"""
    base = slug(name).strip("-")
    if not re.match(r"^[a-z]", base):
        base = f"agent-{base}".strip("-")
    base = (base + "-agent" if len(base) < 3 else base)[:36].rstrip("-")
    n, cand = 1, base
    while cand in taken:
        cand = f"{base}-migrated" if n == 1 else f"{base}-migrated-{n}"
        n += 1
    return cand


def display_of(name: str) -> str:
    return re.sub(r"[_\-]+", " ", name).strip()[:70] or "옮긴 에이전트"


@router.get("/migrate/scans/{scan_id}/plan", operation_id="coding_migrate_plan")
async def migrate_plan(scan_id: str, x: Ctx = Depends(ctx)):
    """옮길 계획 — 에이전트마다 원래 도구 · 바꿀 Databricks 도구 후보(고르기 API) · 평가 파일 · 같은 이름 초안."""
    sc = _scan_for(scan_id, x)
    p = await _project(sc["project"])
    sch = _schema_full(p)
    items, existing, res, stores, scopes = await asyncio.gather(
        _pick_items(x, p["key"]), _existing_agents(p), project_resources(x.caller.user_token, sch), _stores(x, p),
        asyncio.to_thread(_scopes, x.caller.user_token))
    names = {a["name"]: a for a in existing}
    disp = {(a.get("display_name") or "").strip(): a for a in existing}
    models = [{"name": m["name"], "short": m["short"], "model": m.get("model")} for m in res["models"]]
    default = next((m["name"] for m in models if m["short"] == "llm"), models[0]["name"] if models else target_model(sch))
    out = []
    for a in sc["agents"]:
        hit = names.get(slug(a["name"])) or disp.get(display_of(a["name"]))
        rt = a.get("runtime_found") or {}
        out.append({"id": a["id"], "name": a["name"], "framework_label": a["framework_label"],
                    "slots": [tool_options(s, items) for s in a.get("tools_found") or []],
                    "evals": [{k: v for k, v in e.items() if k != "rows"} | {"rows": len(e["rows"])} for e in a.get("evals") or []],
                    "eval_preview": eval_preview(a.get("evals") or []),
                    "runtime_found": rt, "runtime": runtime_defaults(rt, stores, scopes, p["key"]),
                    "dup": {"id": str(hit["id"]), "name": hit["name"], "display_name": hit.get("display_name")} if hit else None,
                    "draft_name": agent_name(a["name"], set(names))})
    return {"agents": out, "tools": {"fn": sum(1 for i in items if i["kind"] == "fn"),
                                     "mcp": sum(1 for i in items if i["kind"] == "mcp")},
            "project": p["key"], "model": default, "models": models,
            "stores": {"session": stores["session"], "memory": stores["memory"]}, "scopes": scopes,
            # 같은 이름 '새 버전 초안' = 코드 방식 초안 저장(트랙 C — authoring_mode code · code_source)이 생기면. 지금은 늘 새 이름
            "new_version_draft": False}


# ── 결과 받기: zip ─────────────────────────────────────────────────────────────────────────────
def zip_of(items: list[dict]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for it in items:
            for rel, content in (it.get("files") or {}).items():
                z.writestr(f"{it['slug']}/{rel}", content)
    return buf.getvalue()


@router.get("/migrate/tasks/{task_id}/zip", operation_id="coding_migrate_zip")
async def migrate_zip(task_id: str, x: Ctx = Depends(ctx)):
    from fastapi.responses import Response

    t = _task_for(task_id, x)
    done = reviewed_items(t)
    if not done:
        raise Problem(409, "MIGRATE_NOT_REVIEWED", "받을 결과가 없습니다 — 바꿀 코드를 확인한 에이전트만 받습니다")
    name = slug((t.get("source") or "agents").rstrip("/").rsplit("/", 1)[-1].removesuffix(".zip")) + "-migrated.zip"
    return Response(zip_of(done), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── 결과 받기: Git 저장소로 PR (Git 폴더 + Git 연결이 있을 때만) ─────────────────────────────────────
def pr_url(url: str | None, provider: str | None, base: str | None, head: str) -> str | None:
    """PR 여는 주소 (저장소 서비스별). 앱이 푸시하지 않으므로 브랜치를 푸시한 뒤 이 주소를 엽니다."""
    if not url:
        return None
    u, pv = url.removesuffix(".git").rstrip("/"), (provider or "").lower()
    b = base or "main"
    if "github" in pv or "github.com" in u:
        return f"{u}/compare/{b}...{head}?expand=1"
    if "gitlab" in pv or "gitlab" in u:
        return f"{u}/-/merge_requests/new?merge_request[source_branch]={head}&merge_request[target_branch]={b}"
    if "azure" in pv or "dev.azure.com" in u or "visualstudio.com" in u:
        return f"{u}/pullrequestcreate?sourceRef={head}&targetRef={b}"
    if "bitbucket" in pv or "bitbucket" in u:
        return f"{u}/pull-requests/new?source={head}&dest={b}"
    return None


def find_git_folder(w, path: str) -> dict | None:
    """경로가 Databricks Git 폴더 안인가 — 위로 올라가며 REPO 를 찾음 (부르는 사람 권한)."""
    parts = path.removeprefix("/Workspace").strip("/").split("/")
    for i in range(len(parts), 1, -1):
        p = "/" + "/".join(parts[:i])
        try:
            st = w.workspace.get_status(p)
        except Exception:  # noqa: BLE001
            continue
        kind = str(getattr(st.object_type, "value", st.object_type))
        if kind not in ("REPO", "DIRECTORY"):
            continue
        try:  # Git 폴더는 /Users 아래에서 DIRECTORY 로 보임 — repos.get 이 되면 Git 폴더
            r = w.repos.get(st.object_id)
        except Exception:  # noqa: BLE001
            continue
        if r and r.url:
            return {"id": st.object_id, "path": r.path or p, "url": r.url, "provider": r.provider, "branch": r.branch}
    return None


def git_state(token: str | None, source: str | None, kind: str | None) -> dict:
    w = _dbx().user(token)
    creds: list[dict] = []
    try:
        creds = [{"provider": c.git_provider, "user": c.git_username} for c in w.git_credentials.list()]
    except Exception as e:  # noqa: BLE001
        log.info("git credentials: %s", type(e).__name__)
    repo_ = None
    if kind == "workspace" and source:
        try:
            repo_ = find_git_folder(w, source)
        except Exception as e:  # noqa: BLE001
            log.info("git folder: %s", type(e).__name__)
    reason = None
    if not repo_:
        reason = ("원본이 zip 이라 Git 폴더가 없습니다" if kind == "zip"
                  else "원본 폴더가 Databricks Git 폴더가 아닙니다")
    elif not creds:
        reason = "이 워크스페이스에 내 Git 연결(자격 증명)이 없습니다"
    return {"repo": repo_, "credentials": creds, "can_pr": bool(repo_ and creds), "reason": reason,
            "guide": ["설정 › 연결된 계정 › Git 연결에서 저장소 서비스와 토큰을 넣습니다",
                      "작업 공간 › 만들기 › Git 폴더로 저장소를 연결한 뒤 그 경로로 다시 옮깁니다",
                      "또는 zip 을 받아 내 PC 에서 브랜치를 만들어 올립니다"] if reason else []}


@router.get("/migrate/tasks/{task_id}/git", operation_id="coding_migrate_git")
async def migrate_git(task_id: str, x: Ctx = Depends(ctx)):
    t = _task_for(task_id, x)
    return await asyncio.to_thread(git_state, x.caller.user_token, t.get("source"), t.get("source_kind"))


class GitIn(BaseModel):
    branch: str = Field(default="migrate-to-databricks", pattern=r"^[A-Za-z0-9._/-]{1,80}$")
    subdir: str = Field(default="migrated", pattern=r"^[A-Za-z0-9._-]{1,40}$")


@router.post("/migrate/tasks/{task_id}/git", operation_id="coding_migrate_git_put")
async def migrate_git_put(task_id: str, body: GitIn, x: Ctx = Depends(ctx)):
    """옮긴 파일을 원본 Git 폴더 안 새 폴더(``<subdir>/<에이전트>``)에 넣고, 브랜치 · 커밋 · 푸시는 Git 폴더 화면에서
    (내 Git 자격 증명) — 앱이 저장소에 직접 푸시하지 않음. 돌려주는 것 = Git 폴더 화면 주소 · PR 여는 주소."""
    t = _task_for(task_id, x)
    g = await asyncio.to_thread(git_state, x.caller.user_token, t.get("source"), t.get("source_kind"))
    if not g["can_pr"]:
        raise Problem(409, "MIGRATE_NO_GIT", g["reason"] or "Git 연결이 없습니다", "; ".join(g["guide"]))
    done = reviewed_items(t)
    if not done:
        raise Problem(409, "MIGRATE_NOT_REVIEWED", "넣을 결과가 없습니다 — 바꿀 코드를 확인한 에이전트만 넣습니다")
    r = g["repo"]
    base = f"{r['path']}/{body.subdir}"
    try:
        saved = await asyncio.to_thread(save_files, x.caller.user_token, base, [dict(it) for it in done])
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MIGRATE_GIT_WRITE", "Git 폴더에 파일을 넣지 못했습니다", f"{type(e).__name__}: {str(e)[:200]}") from e
    p = await _project(t["project"])
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="coding.migrate.git", target_type="project", target_id=p["key"],
                           project_id=p["id"], detail={"repo": r["path"], "folders": [s["folder"] for s in saved],
                                                       "branch": body.branch})
    host = _host()
    t["git"] = {"repo": r, "folders": [s["folder"] for s in saved], "branch": body.branch,
                "folder_url": f"{host}/#workspace{r['path']}", "pr_url": pr_url(r["url"], r["provider"], r["branch"], body.branch),
                "steps": [f"Git 폴더 화면에서 새 브랜치 '{body.branch}' 만들기 (넣은 파일이 함께 옮겨 갑니다)",
                          "바뀐 파일 커밋 · 푸시 — 메시지 예: Databricks 로 옮기기", "PR 열기"]}
    return t["git"]


# ── 시험 실행 (서버리스 1회 · 부르는 사람 권한) ─────────────────────────────────────────────────────
def test_questions_of(it: dict, n: int = 3) -> list[str]:
    qs = [r["question"] for r in it.get("eval_rows") or [] if not r.get("history")][:n]
    return qs or (it.get("test_questions") or [])[:n] or ["무엇을 도와줄 수 있나요?"]


def test_run_body(folder: str, agent_slug: str, questions: list[str], requirements: str) -> dict:
    """옮긴 폴더의 smoke_test.py 를 서버리스 Python 작업 하나로 — 의존성 = requirements.txt, 트레이스 = 폴더 옆 실험."""
    deps = [ln.strip() for ln in requirements.splitlines() if ln.strip() and not ln.strip().startswith("#")][:40]
    params = ["--experiment", f"{folder}-traces", "--out", f"/Workspace{folder}/smoke_result.json"]
    for q in questions:
        params += ["--q", q]
    return {"run_name": f"agent-studio-migrate-test-{agent_slug}"[:100], "timeout_seconds": 1200,
            "tasks": [{"task_key": "smoke", "environment_key": "default",
                       "spark_python_task": {"python_file": f"{folder}/smoke_test.py", "source": "WORKSPACE",
                                             "parameters": params}}],
            "environments": [{"environment_key": "default", "spec": {"environment_version": "3", "dependencies": deps}}]}


def parse_smoke(logs: str | None) -> dict | None:
    for ln in reversed((logs or "").splitlines()):
        if ln.startswith("AGENT_STUDIO_RESULT "):
            try:
                return json.loads(ln[len("AGENT_STUDIO_RESULT "):])
            except Exception:  # noqa: BLE001
                return None
    return None


def _submit(token: str | None, body: dict) -> int:
    w = _dbx().user(token)
    return int(w.api_client.do("POST", "/api/2.2/jobs/runs/submit", body=body)["run_id"])


TERMINAL = ("TERMINATED", "INTERNAL_ERROR", "SKIPPED")


def friendly_run_error(m: str) -> str:
    """실행 실패 이유 — 흔한 것은 쉬운 말 + 원문 앞부분."""
    if "Library installation failed" in m or "pip could not resolve" in m:
        head = "의존성 설치 실패 — requirements.txt 의 패키지 버전을 고정(예: pkg==1.2.3)하거나 줄인 뒤 다시 저장 · 시험하세요"
    elif "PERMISSION_DENIED" in m or "does not have permission" in m:
        head = "권한 없음 — 폴더 · 모델 서비스 · 도구 권한을 확인하세요"
    else:
        return m[:500]
    first = next((ln.strip() for ln in m.strip().splitlines() if ln.strip() and "Run failed" not in ln), "")
    return f"{head} ({first[:200]})"


def _poll(token: str | None, test: dict) -> dict:
    """runs/get → 끝났으면 get-output 의 표준 출력(실패 시 결과 파일)에서 결과 줄."""
    w = _dbx().user(token)
    run = w.api_client.do("GET", "/api/2.2/jobs/runs/get", query={"run_id": test["run_id"]})
    st = run.get("state") or {}
    life, res = st.get("life_cycle_state"), st.get("result_state")
    test.update(run_url=run.get("run_page_url"), life=life, result=res, message=(st.get("state_message") or "")[:300])
    task0 = (run.get("tasks") or [{}])[0]
    tst = task0.get("state") or {}
    if life not in TERMINAL and tst.get("life_cycle_state") in TERMINAL:
        # 작업은 끝났는데(예: 라이브러리 설치 실패) 실행이 재시도로 남아 있음 → 멈추고 작업 쪽 이유를 보여 줌
        try:
            w.api_client.do("POST", "/api/2.2/jobs/runs/cancel", body={"run_id": test["run_id"]})
        except Exception:  # noqa: BLE001
            pass
        life, res = tst.get("life_cycle_state"), tst.get("result_state") or "FAILED"
        test.update(life=life, result=res, message=friendly_run_error(tst.get("state_message") or ""))
    if life not in TERMINAL:
        test["state"] = "running"
        return test
    if res != "SUCCESS" and not test.get("message"):
        test["message"] = friendly_run_error(st.get("state_message") or tst.get("state_message") or "")
    out = None
    task_run = task0.get("run_id")
    try:
        o = w.api_client.do("GET", "/api/2.2/jobs/runs/get-output", query={"run_id": task_run or test["run_id"]})
        out = parse_smoke(o.get("logs"))
        if o.get("error"):
            test["message"] = friendly_run_error(o.get("error") or "")
    except Exception as e:  # noqa: BLE001
        log.info("get-output: %s", type(e).__name__)
    if out is None and test.get("folder"):
        try:
            out = json.loads(w.workspace.download(f"{test['folder']}/smoke_result.json").read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            out = None
    host = _host()
    if out:
        eid = out.get("experiment_id")
        test["experiment_url"] = f"{host}/ml/experiments/{eid}/traces" if eid else None
        test["import_error"] = out.get("import_error")
        test["results"] = [{**r, "trace_url": f"{host}/ml/experiments/{eid}/traces?selectedEvaluationId={r['trace_id']}"
                            if eid and r.get("trace_id") else None} for r in out.get("results") or []]
    ok = bool(out) and not out.get("import_error") and all(not r.get("error") for r in out.get("results") or [])
    test["state"] = "passed" if res == "SUCCESS" and ok else "failed"
    return test


class TestIn(BaseModel):
    agent_ids: list[str] | None = Field(default=None, max_length=10)
    questions: dict[str, list[str]] = Field(default_factory=dict)


SCOPE_HINT = ("여기서는 옮긴 코드를 실행하지 않습니다 — 내 PC 나 Databricks CLI 로 내 권한으로 돌리거나, "
              "초안을 등록해 구성 탭에서 같은 지침 · 도구로 미리 봅니다")


def test_alternatives(folder: str, agent_slug: str, questions: list[str], requirements: str) -> dict:
    """배포본에서 시험 실행을 못 할 때(리드 결정): ① 로컬 · CLI 명령 ③ 공용 런타임 Spec 판 미리보기 (앱 SP 로 대신 실행 안 함)."""
    body = test_run_body(folder, agent_slug, questions, requirements)
    q = " ".join(f"--q {json.dumps(x, ensure_ascii=False)}" for x in questions[:3])
    return {"local": [f"databricks workspace export-dir {folder} ./{agent_slug}", f"cd {agent_slug}",
                      "pip install -r requirements.txt", f"python smoke_test.py {q}",
                      "# 서버로: python start_server.py → POST http://localhost:8000/invocations"],
            "cli": ["# 아래 JSON 을 smoke_run.json 으로 저장한 뒤 (내 권한으로 서버리스 1회)",
                    "databricks jobs submit --json @smoke_run.json"],
            "run_json": body, "preview": "초안으로 등록한 뒤 구성 탭에서 같은 지침 · 바꾼 도구로 공용 런타임 미리보기"}


@router.post("/migrate/tasks/{task_id}/test", status_code=202, operation_id="coding_migrate_test")
async def migrate_test(task_id: str, body: TestIn, x: Ctx = Depends(ctx)):
    """저장한 폴더의 옮긴 코드로 시험 질문 몇 개 — 서버리스 1회 실행(부르는 사람 권한 · 앱 SP 로 실행하지 않음)."""
    t = _task_for(task_id, x)
    want = set(body.agent_ids or [it["id"] for it in t["items"]])
    its = [it for it in t["items"] if it["id"] in want and it.get("state") == "done"]
    if not its:
        raise Problem(409, "MIGRATE_NOT_DONE", "시험할 결과가 아직 없습니다")
    if not all(it.get("saved") for it in its):
        raise Problem(409, "MIGRATE_NOT_SAVED", "먼저 워크스페이스 폴더에 저장하세요 — 시험 실행은 저장한 폴더의 코드를 씁니다")
    for it in its:
        qs = [q.strip()[:500] for q in body.questions.get(it["id"]) or [] if q.strip()][:5] or test_questions_of(it)
        try:
            rid = await asyncio.to_thread(_submit, x.caller.user_token,
                                          test_run_body(it["saved"], it["slug"], qs, it["files"].get("requirements.txt", "")))
            it["test"] = {"state": "running", "run_id": rid, "questions": qs, "folder": it["saved"], "started": time.time()}
        except Exception as e:  # noqa: BLE001
            m = str(e)
            blocked = "scope" in m.lower() or "403" in m or "permission" in m.lower()
            it["test"] = {"state": "blocked" if blocked else "failed", "questions": qs, "folder": it["saved"],
                          "message": (SCOPE_HINT if blocked else "") or f"{type(e).__name__}: {m[:300]}",
                          "detail": f"{type(e).__name__}: {m[:300]}",
                          **({"alternatives": test_alternatives(it["saved"], it["slug"], qs,
                                                                it["files"].get("requirements.txt", ""))} if blocked else {})}
    p = await _project(t["project"])
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="coding.migrate.test", target_type="project", target_id=p["key"],
                           project_id=p["id"], detail={"runs": [it["test"].get("run_id") for it in its]})
    return task_view(t)


@router.get("/migrate/tasks/{task_id}/test", operation_id="coding_migrate_test_status")
async def migrate_test_status(task_id: str, x: Ctx = Depends(ctx)):
    t = _task_for(task_id, x)
    running = [it for it in t["items"] if (it.get("test") or {}).get("state") == "running"]
    await asyncio.gather(*[asyncio.to_thread(_poll, x.caller.user_token, it["test"]) for it in running],
                         return_exceptions=True)
    return task_view(t)


# ── 초안 에이전트 등록 (트랙 C 저장 API · 트랙 F 데이터셋 API) ────────────────────────────────────────
MIGRATE_TEMPLATE = "agent-dev-copilot"  # 도구 없는 기본 틀 — 지침 · 스킬 · 질문은 모두 옮긴 값으로 덮음


async def _mcp_include(x: Ctx, full: str) -> list[str]:
    try:
        from backend.modules import tools as tl

        r = await tl.mcp_tools(full, x)
        ts = r.get("tools") or []
        return [t["name"] for t in ts if t.get("default")] or [t["name"] for t in ts if t.get("selectable", True)][:20]
    except Exception as e:  # noqa: BLE001
        log.info("mcp tools %s: %s", full, e)
        return []


async def draft_tools(x: Ctx, plan: list[dict]) -> list[dict]:
    """바꾸기로 고른 도구 → Agent Spec 도구 조각 (고르기 API 의 spec 그대로, MCP 는 허용 기능을 채움)."""
    out, ids = [], set()
    for c in plan or []:
        sp = dict(c.get("spec") or {})
        if c.get("action") != "replace" or not sp.get("kind") or sp.get("id") in ids:
            continue
        if sp["kind"] == "mcp_service" and not sp.get("include_tools"):
            sp["include_tools"] = await _mcp_include(x, sp.get("service") or c.get("key") or "")
            if not sp["include_tools"]:
                continue
        ids.add(sp.get("id"))
        out.append(sp)
    return out


async def save_eval(x: Ctx, agent_id: str, rows: list[dict]) -> dict:
    if not rows:
        return {"state": "none", "rows": 0}
    from backend.modules import quality

    try:
        r = await quality.dataset_upsert(agent_id, quality.RecordsIn(records=[quality.RecordIn(**record_in(x_))
                                                                             for x_ in rows[:200]]), x)
        return {"state": "saved", "rows": r.get("rows"), "uc_name": r.get("uc_name")}
    except Problem as e:
        return {"state": "pending", "rows": len(rows), "code": e.code,
                "reason": "미리보기(또는 게시)로 기록 공간이 생긴 뒤 넣습니다" if e.code == "NOT_TRACED_YET" else e.title}


class RegisterIn(BaseModel):
    agent_ids: list[str] | None = Field(default=None, max_length=10)
    names: dict[str, str] = Field(default_factory=dict, description="에이전트 id → 보이는 이름")


@router.post("/migrate/tasks/{task_id}/register", operation_id="coding_migrate_register")
async def migrate_register(task_id: str, body: RegisterIn, x: Ctx = Depends(ctx)):
    """옮긴 에이전트 → 그 과제의 '나만' 초안 (코드 방식). 지침 · 바꾼 도구 · 시험 질문 · 평가 세트를 이어받음.
    저장은 트랙 C 의 ``POST /api/builder/agents`` + ``PUT …/draft``(authoring_mode=code), 평가 세트는 트랙 F 의 데이터셋 API."""
    from backend.modules import builder

    t = _task_for(task_id, x)
    p = await _project(t["project"])
    want = set(body.agent_ids or [it["id"] for it in t["items"]])
    its = [it for it in t["items"] if it["id"] in want and it.get("state") == "done" and not it.get("draft")]
    if not its:
        raise Problem(409, "MIGRATE_NOT_DONE", "등록할 결과가 없습니다 — 끝난 것만, 한 번씩 등록합니다")
    existing = await _existing_agents(p)
    taken = {a["name"] for a in existing}
    shown = {(a.get("display_name") or "").strip() for a in existing}
    out = []
    for it in its:
        name = agent_name(it["name"], taken)
        disp = (body.names.get(it["id"]) or display_of(it["name"])).strip()[:70]
        if disp in shown:
            disp = f"{disp[:64]} (옮김)"
        qs = [r["question"][:200] for r in it.get("eval_rows") or [] if not r.get("history")][:5] or it.get("test_questions") or []
        where = it.get("saved") or "저장 전"
        try:
            tools_ = await draft_tools(x, t["tools"].get(it["id"]) or [])
            nb = builder.NewAgent(project_key=p["key"], template_id=MIGRATE_TEMPLATE, name=name, display_name=disp,
                                  description=f"{it['framework_label']} 코드에서 옮김 · 코드 {where}"[:1000],
                                  prompt=(it.get("instructions") or it.get("summary") or disp)[:20000], skills=[],
                                  tools=tools_ or None, example_questions=qs[:5] or None)
            r = await builder.create_agent(nb, x)
            aid = str(r["agent"]["id"])
            spec = json.loads(json.dumps(r["agent"].get("draft_spec") or {}, default=str))
            md = spec.setdefault("metadata", {})
            md["authoring_mode"], md["template"] = "code", "code-migrate"
            md["tags"] = sorted(set(md.get("tags") or []) | {"migrated-code"})
            mem = spec_memory(it.get("runtime"))
            if mem:  # 고른 세션 · 기억을 Spec 판(구성 탭 미리보기)에도 — 원본 코드와 같은 뜻
                spec.setdefault("spec", {})["memory"] = {**(spec.get("spec", {}).get("memory") or {}), **mem}
            await builder.save_draft(aid, builder.DraftIn(spec=spec), x)
            ds = await save_eval(x, aid, it.get("eval_rows") or [])
            it["draft"] = {"agent_id": aid, "name": name, "display_name": disp, "tools": len(tools_), "questions": len(qs),
                           "eval": ds, "build_url": f"/agents/{aid}/build", "quality_url": f"/agents/{aid}/quality",
                           "renamed": name != slug(it["name"])}
            taken.add(name)
            shown.add(disp)
        except Problem as e:
            it["draft"] = None
            out.append({"id": it["id"], "error": e.title, "code": e.code})
            continue
        async with get_state().engine.begin() as conn:
            await audit.record(conn, actor=x.email, action="coding.migrate.register", target_type="agent", target_id=aid,
                               project_id=p["id"], detail={"from": it["entry"], "folder": it.get("saved"),
                                                           "framework": it["framework_label"], "eval": ds.get("state")})
        out.append({"id": it["id"], **it["draft"]})
    return {"registered": out, **task_view(t)}


@router.post("/migrate/tasks/{task_id}/eval/{agent_id}", operation_id="coding_migrate_eval")
async def migrate_eval(task_id: str, agent_id: str, x: Ctx = Depends(ctx)):
    """미뤄 둔 평가 세트 넣기 다시 (초안을 미리보기한 뒤)."""
    t = _task_for(task_id, x)
    it = next((i for i in t["items"] if i["id"] == agent_id and i.get("draft")), None)
    if it is None:
        raise Problem(404, "MIGRATE_NO_DRAFT", "등록한 초안이 없습니다")
    it["draft"]["eval"] = await save_eval(x, it["draft"]["agent_id"], it.get("eval_rows") or [])
    return it["draft"]


# ═══════════════════════════════════════════════════════════════════════════════
# 옮기기 3 (T190K3) — 원래 기능표 · 옮기기 모델 · 바꿀 코드 차이 · 세션 · 기억 · 비밀 값 · 평가 변환 미리보기
# ═══════════════════════════════════════════════════════════════════════════════
def pick_model(name: str | None, schema_full: str) -> str:
    """옮기기 · 옮긴 에이전트 모델 = 그 과제 모델 서비스만 (비우면 <과제>.llm)."""
    if not name:
        return target_model(schema_full)
    if not name.startswith(schema_full + ".") or name.count(".") != 2:
        raise Problem(400, "MIGRATE_MODEL_OUTSIDE", "모델은 이 과제의 모델 서비스에서 고릅니다", name)
    return name


def agentkit_req(framework: str, runtime: dict | None) -> str | None:
    """관리형 세션 · 기억을 고르면 Agent Bricks 어댑터 패키지 (LangGraph · OpenAI Agents SDK 는 extra)."""
    rt = runtime or {}
    s = (rt.get("session") or {}).get("mode") == "managed"
    m = (rt.get("memory") or {}).get("mode") == "managed"
    if not (s or m):
        return None
    if framework in ("langgraph", "langchain"):
        return "databricks-agentbricks[langgraph]"
    if framework == "openai-agents":
        return "databricks-agentbricks[openai]"
    return "databricks-agentbricks" if m else None


def runtime_todo(runtime: dict | None) -> list[str]:
    rt = runtime or {}
    out = []
    if (rt.get("session") or {}).get("mode") == "later":
        out.append("세션을 어떻게 둘지 정하기 — 지금은 원래 코드 그대로")
    if (rt.get("memory") or {}).get("mode") == "later":
        out.append("장기 기억을 쓸지 정하기 — 지금은 원래 코드 그대로")
    if "managed" in ((rt.get("session") or {}).get("mode"), (rt.get("memory") or {}).get("mode")):
        out.append("배포 뒤 에이전트 앱 서비스 주체에게 저장소 쓰기 권한 주기 (관리 › 기억)")
    for c in rt.get("secrets") or []:
        if c.get("action") == "secret" and c.get("scope") and c.get("key"):
            out.append(f"시크릿 {c['scope']}/{c['key']} 에 {c['name']} 값 넣기 — databricks secrets put-secret {c['scope']} {c['key']}")
        elif c.get("action") == "later" or (c.get("action") == "secret" and not (c.get("scope") and c.get("key"))):
            out.append(f"{c['name']} 를 어떻게 넣을지 정하기")
    return out


def spec_memory(runtime: dict | None) -> dict | None:
    """고른 세션 · 기억 → Agent Spec memory (구성 탭 Spec 판도 같은 뜻으로)."""
    rt = runtime or {}
    s, m = (rt.get("session") or {}).get("mode"), (rt.get("memory") or {}).get("mode")
    out: dict = {}
    if s in ("memory", "managed"):
        out["session"] = True
    if m == "managed":
        out["long_term"] = "per_user"
    elif m == "off":
        out["long_term"] = "off"
    return out or None


SCORERS_TPL = '''"""원래 평가 세트의 기대 도구 호출을 코드 채점 기준으로 — mlflow.genai.evaluate(scorers=[tool_calls_match])."""
from mlflow.entities import SpanType
from mlflow.genai.scorers import scorer

MATCH = __MATCH__  # order = 그 순서대로(사이에 다른 호출 있어도 됨) · contains = 들어 있기만 · exact = 정확히 같음
COMPARE_ARGS = __ARGS__  # True = 기대한 인자 값도 같아야 함


def _same(got, want) -> bool:
    name, inputs = got
    w = want.get("name") or ""
    if not (name == w or name.endswith("." + w) or name.endswith("__" + w)):
        return False
    if not COMPARE_ARGS:
        return True
    return all(str((inputs or {}).get(k)) == str(v) for k, v in (want.get("arguments") or {}).items())


def match_calls(got, want) -> bool:
    """got = [(도구 이름, 입력)], want = 기대 도구 호출 [{name, arguments}]."""
    if not want:
        return True
    if MATCH == "exact":
        return len(got) == len(want) and all(_same(g, w) for g, w in zip(got, want))
    if MATCH == "contains":
        return all(any(_same(g, w) for g in got) for w in want)
    it = iter(got)
    return all(any(_same(g, w) for g in it) for w in want)


@scorer
def tool_calls_match(trace, expectations) -> bool:
    """기대 도구 호출과 실제 도구 스팬 비교."""
    want = list((expectations or {}).get("expected_tool_calls") or [])
    got = [(s.name, s.inputs if isinstance(s.inputs, dict) else {}) for s in trace.search_spans(span_type=SpanType.TOOL)]
    return match_calls(got, want)


tool_calls_in_order = tool_calls_match  # 예전 이름
'''


def scorers_py(scorer: dict | None = None) -> str:
    sc = scorer or {}
    match = sc.get("match") if sc.get("match") in ("order", "contains", "exact") else "order"
    return SCORERS_TPL.replace("__MATCH__", repr(match)).replace("__ARGS__", "True" if sc.get("args") else "False")


# ── 바꿀 코드 차이 (파일별) ───────────────────────────────────────────────────────────────────────
DIFF_LIMIT = 400


def _udiff(old: str, new: str) -> tuple[list[str], int, int]:
    import difflib

    lines = [ln for ln in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)
             if not ln.startswith(("---", "+++"))]
    return lines, sum(1 for ln in lines if ln.startswith("+")), sum(1 for ln in lines if ln.startswith("-"))


def file_diffs(agent: dict, src: dict[str, str], out: dict[str, str]) -> list[dict]:
    """옮긴 파일마다 원래 파일과 차이 — agent.py ↔ 원래 진입 파일, requirements.txt ↔ 원래 것(폴더 · 맨 위),
    같은 경로는 그대로/바뀜, 나머지는 새 파일. 줄은 앞 DIFF_LIMIT 줄까지(더 있으면 cut)."""
    folder = agent.get("folder") or ""
    req_was = next((p for p in ([f"{folder}/requirements.txt"] if folder else []) + ["requirements.txt"] if p in src), None)
    res = []
    for rel in out:
        new = out[rel]
        was = agent["entry"] if rel == "agent.py" else req_was if rel == "requirements.txt" else rel if rel in src else None
        old = src.get(was) if was else None
        if old is None:
            lines = ["+" + ln for ln in new.splitlines()]
            d = {"path": rel, "kind": "new", "was": None, "add": len(lines), "del": 0}
        elif old == new:
            d = {"path": rel, "kind": "same", "was": was, "add": 0, "del": 0}
            lines = []
        else:
            lines, a, r = _udiff(old, new)
            d = {"path": rel, "kind": "changed", "was": was, "add": a, "del": r}
        d["lines"] = lines[:DIFF_LIMIT]
        d["cut"] = max(0, len(lines) - DIFF_LIMIT)
        res.append(d)
    rank = {"changed": 0, "new": 1, "same": 2}
    return sorted(res, key=lambda d: (d["path"] != "agent.py", rank[d["kind"]], d["path"]))


def reviewed_items(t: dict) -> list[dict]:
    return [it for it in t["items"] if it.get("state") == "done" and it.get("reviewed")]


class ReviewIn(BaseModel):
    agent_ids: list[str] = Field(min_length=1, max_length=10)
    ok: bool = True


@router.post("/migrate/tasks/{task_id}/review", operation_id="coding_migrate_review")
async def migrate_review(task_id: str, body: ReviewIn, x: Ctx = Depends(ctx)):
    """바꿀 코드(파일별 차이)를 확인함 — 확인한 에이전트만 저장 · zip · Git 으로 받습니다."""
    t = _task_for(task_id, x)
    hit = [it for it in t["items"] if it["id"] in set(body.agent_ids) and it.get("state") == "done"]
    if not hit:
        raise Problem(409, "MIGRATE_NOT_DONE", "확인할 결과가 없습니다")
    if not body.ok and any(it.get("saved") for it in hit):
        raise Problem(409, "MIGRATE_SAVED", "이미 저장한 에이전트는 확인을 풀 수 없습니다")
    for it in hit:
        it["reviewed"] = body.ok
    return task_view(t)


# ── 원래 기능표 (옮기기 전 에이전트가 쓰던 기능 → 여기서) ────────────────────────────────────────────
SESSION_RE = re.compile(r"\b(\w*SessionService|MemorySaver|InMemorySaver|SqliteSaver|AsyncSqliteSaver|PostgresSaver|"
                        r"AsyncPostgresSaver|RedisSaver|MongoDBSaver|ConversationBufferMemory|ChatMessageHistory|"
                        r"SQLiteSession|RedisSession)\b")
SESSION_DURABLE = re.compile(r"Database|Sqlite|SQLite|Postgres|Redis|Mongo|Vertex", re.I)
MEMORY_RE = re.compile(r"\b(\w*MemoryService|\w*MemoryBank\w*|InMemoryStore|PostgresStore|PreloadMemoryTool|load_memory|"
                       r"Mem0\w*)\b")
ENV_RES = [re.compile(r"""os\.environ\[\s*["']([A-Z][A-Z0-9_]{2,63})["']\s*\]"""),
           re.compile(r"""os\.(?:environ\.get|getenv)\(\s*["']([A-Z][A-Z0-9_]{2,63})["']""")]
DOTENV_RE = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]{2,63})\s*=", re.M)
DOTENV_FILES = (".env.example", ".env.sample", ".env.template")
ENV_SKIP = re.compile(r"^(DATABRICKS_|MLFLOW_|AGENT_SESSION_STORE$|AGENT_MEMORY_STORE$|PORT$|HOST$|LOG_LEVEL$|DEBUG$|"
                      r"PYTHON\w*$|PATH$|HOME$|APP_PORT$)")
ENV_DROP = re.compile(r"^(GOOGLE_|GEMINI_|VERTEX\w*|OPENAI_|ANTHROPIC_|AZURE_OPENAI_|COHERE_|MISTRAL_|GROQ_|LANGCHAIN_|"
                      r"LANGSMITH_|AWS_ACCESS_KEY_ID$|AWS_SECRET_ACCESS_KEY$|AWS_SESSION_TOKEN$)")
SECRETY = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE)")
DEPLOY_PATH = re.compile(r"(^|/)(Dockerfile|deploy\.py|cloudbuild\.ya?ml|deployment/[^/]+|terraform/[^/]+)$")
DEPLOY_TEXT = re.compile(r"\bagent_engines\b|\badk\s+deploy\b|\bgcloud\s+run\s+deploy\b")

# id · 기능 · 찾는 낱말(None = 다른 값으로 셈) · 여기서 · 상태(ok 되는 것 · chg 바꿔야 함 · no 아직 없음) · 공개 단계 · 옮길 때
FEATURES: list[tuple[str, str, str | None, str, str, str, str]] = [
    ("model", "모델 호출", r"""\bmodel\s*=\s*["']|\bLiteLlm\(|\bgenai\.Client\(|\bOpenAI\(""",
     "과제 모델 서비스 (Unity AI Gateway)", "ok", "", "자동"),
    ("session", "대화 세션", None, "관리형 세션 저장소 (Lakebase)", "ok", "Beta", "고르기"),
    ("memory", "장기 기억", None, "관리형 기억 저장소 — 기억하기 · 찾기 도구", "chg", "Beta", "고르기"),
    ("function", "함수 도구", None, "코드 그대로 · 또는 UC 함수로", "ok", "", "고르기"),
    ("mcp", "MCP 도구", None, "외부 MCP (UC 연결) · 관리형 MCP", "ok", "", "고르기"),
    ("web_search", "웹 검색", None, "관리형 웹 검색 MCP", "ok", "Beta", "고르기"),
    ("code_exec", "코드 실행", None, "Sandbox 관리형 MCP", "ok", "Beta", "고르기"),
    ("doc_search", "사내 문서 검색", None, "AI Search 색인 · 관리형 MCP — 문서 다시 색인", "chg", "", "고르기"),
    ("sql", "표 조회", None, "Genie 에이전트 · SQL 관리형 MCP · UC 함수", "chg", "", "고르기"),
    ("sub_agents", "하위 에이전트 · 흐름", r"\bsub_agents\s*=|\b(?:Sequential|Parallel|Loop)Agent\(|\bStateGraph\(|\bhandoffs\s*=",
     "코드 그대로", "ok", "", "자동"),
    ("remote", "다른 에이전트 부르기", r"\bRemoteA2aAgent\b|\bA2AClient\b|\bto_a2a\(|\bAgentCard\b",
     "A2A 연결 · 에이전트 앱", "ok", "", "직접"),
    ("callbacks", "모델 · 도구 앞뒤 검사", r"\b(?:before|after)_(?:model|tool|agent)_callback\b|\bguardrails?\b",
     "코드 그대로 · 가드레일은 Unity AI Gateway", "ok", "", "자동"),
    ("examples", "좋은 예시 넣기", r"\bExampleStore\b|\bexample_store\b|\bExampleTool\b|\bFewShot\w*",
     "구성 › 예시 (UC 표 + AI Search)", "chg", "", "직접"),
    ("artifacts", "파일 보관", r"\b\w*ArtifactService\b|\bsave_artifact\(|\bload_artifact\(", "UC 볼륨", "chg", "", "직접"),
    ("tracing", "추적", r"\bopentelemetry\b|\bOTLPSpanExporter\b|\bLANGCHAIN_TRACING\w*|\blangsmith\b|\blangfuse\b|"
     r"\bcloud_trace\b|\btrace_to_cloud\b|\bweave\.init\b", "MLflow 추적 · UC 트레이스 표", "ok", "", "자동"),
    ("eval", "평가 세트", None, "MLflow 평가 데이터셋 · 코드 채점", "ok", "", "고르기"),
    ("secrets", "비밀 값 · 인증", None, "앱 시크릿 리소스 · 앱 서비스 주체", "chg", "", "고르기"),
    ("deploy", "배포", None, "에이전트 앱 (번들)", "ok", "", "자동"),
    ("voice", "실시간 음성 대화", r"\brun_live\(|\bLiveRequestQueue\b|\bspeech_config\b|\bRealtimeAgent\b|\bRealtimeRunner\b",
     "—", "no", "", "없음"),
]
FEATURE_STATE = {"ok": "되는 것", "chg": "바꿔야 함", "no": "아직 없음"}


def agent_paths(files: dict[str, str], agent: dict) -> list[str]:
    """그 에이전트 코드 · 같은 폴더 파일 · 저장소 맨 위 파일 (평가 파일 빼고)."""
    folder = agent.get("folder") or ""
    out = [agent["entry"], *agent.get("related", [])]
    out += sorted(p for p in files if (folder and p.startswith(folder + "/")) or "/" not in p)
    seen: set[str] = set()
    return [p for p in out if p in files and not (p in seen or seen.add(p)) and not EVAL_PAT.search(p)]


def _hits(files: dict[str, str], paths: list[str], pat: re.Pattern, n: int = 3) -> list[dict]:
    out = []
    for p in paths:
        if not p.endswith(".py"):
            continue
        t = files[p]
        for m in pat.finditer(t):
            out.append({"file": p, "line": _line_of(t, m.start()), "name": m.group(1) if m.groups() else m.group(0)})
            if len(out) >= 50:
                return out
    return out


def runtime_found(files: dict[str, str], agent: dict) -> dict:
    """원래 코드의 세션 · 기억 · 비밀 값(환경 변수 이름) — 계획에서 어떻게 옮길지 고름. .env 값은 읽지 않음."""
    paths = agent_paths(files, agent)
    ses = _hits(files, paths, SESSION_RE)
    mem = _hits(files, paths, MEMORY_RE)
    names: dict[str, dict] = {}
    for p in paths:
        t = files[p]
        pats = ENV_RES if p.endswith(".py") else [DOTENV_RE] if p.rsplit("/", 1)[-1] in DOTENV_FILES else []
        for pat in pats:
            for m in pat.finditer(t):
                n = m.group(1)
                if ENV_SKIP.match(n) or n in names:
                    continue
                names[n] = {"name": n, "file": p, "line": _line_of(t, m.start()),
                            "suggest": "drop" if ENV_DROP.match(n) else "secret" if SECRETY.search(n) else "later"}
    s0 = ses[0] if ses else None
    return {"session": {**s0, "durable": bool(SESSION_DURABLE.search(s0["name"])), "count": len(ses)} if s0 else None,
            "memory": {**mem[0], "count": len(mem)} if mem else None,
            "secrets": list(names.values())[:40]}


def features_of(files: dict[str, str], agent: dict, slots: list[dict], evals: list[dict], rt: dict) -> list[dict]:
    """원래 기능표 — 찾은 것만. 찾은 곳 = 파일:줄 (화면엔 코드 이름 대신 위치만)."""
    paths = agent_paths(files, agent)
    by_cat: dict[str, list[dict]] = {}
    for s in slots:
        by_cat.setdefault(s["category"], []).append({"file": s["file"], "line": s["line"]})
    out = []
    for fid, label, pat, here, state, stage, how in FEATURES:
        if pat:
            found = [{"file": h["file"], "line": h["line"]} for h in _hits(files, paths, re.compile(pat))]
        elif fid in ("session", "memory"):
            r = rt.get(fid)
            found = [{"file": r["file"], "line": r["line"]}] * (r["count"] if r else 0) if r else []
        elif fid == "secrets":
            found = [{"file": s["file"], "line": s["line"]} for s in rt.get("secrets") or []]
        elif fid == "eval":
            found = [{"file": e["path"], "line": 0} for e in evals if e.get("assigned", True)]
        elif fid == "deploy":
            found = [{"file": p, "line": 0} for p in files if DEPLOY_PATH.search(p)] + \
                    [{"file": h["file"], "line": h["line"]} for h in _hits(files, paths, DEPLOY_TEXT)]
        else:
            found = by_cat.get(fid, [])
        if not found:
            continue
        uniq = list({(f["file"], f["line"]): f for f in found}.values())
        out.append({"id": fid, "label": label, "here": here, "state": state, "state_label": FEATURE_STATE[state],
                    "stage": stage, "how": how, "count": len(found), "found": uniq[:3]})
    return out


def runtime_defaults(rt: dict, stores: dict, scopes: list[str], project_key: str) -> dict:
    """세션 · 기억 · 비밀 값 기본 고름 — 오래 남는 세션이면 관리형, 기억은 정하게(나중에), 키는 시크릿 · 모델 키는 빼기."""
    ss, ms = stores.get("session") or [], stores.get("memory") or []
    s_store = stores.get("rule_session") if stores.get("rule_session") in ss else (ss[0] if ss else None)
    m_store = stores.get("rule_memory") if stores.get("rule_memory") in ms else (ms[0] if ms else None)
    out: dict = {"secrets": []}
    if rt.get("session"):
        durable = rt["session"]["durable"] and s_store
        out["session"] = {"mode": "managed" if durable else "memory", **({"store": s_store} if s_store else {})}
    if rt.get("memory"):
        out["memory"] = {"mode": "later", **({"store": m_store} if m_store else {})}
    scope = next((s for s in scopes if project_key in s), scopes[0] if scopes else None)
    for s in rt.get("secrets") or []:
        out["secrets"].append({"name": s["name"], "action": s["suggest"],
                               **({"scope": scope, "key": s["name"].lower()} if s["suggest"] == "secret" else {})})
    return out


async def _stores(x: Ctx, p: dict) -> dict:
    """관리형 세션 · 기억 저장소 목록 (트랙 G 기억 모듈) + 그 과제 규칙의 저장소."""
    try:
        from backend.modules import memory as M

        s = await asyncio.to_thread(M.MEM.stores, x.caller.user_token)
        async with get_state().engine.connect() as conn:
            rule = M.resolve_rule(await M._rules(conn), p)
        tid = lambda n: (n or "").split("/")[-1] or None  # noqa: E731
        return {"session": [tid(v["name"]) for v in s.get("session_stores") or []],
                "memory": [tid(v["name"]) for v in s.get("memory_stores") or []],
                "rule_session": tid(rule.get("session_store")), "rule_memory": tid(rule.get("memory_store"))}
    except Exception as e:  # noqa: BLE001 — stores are a hint; the plan still works
        log.info("stores: %s", type(e).__name__)
        return {"session": [], "memory": [], "rule_session": None, "rule_memory": None}


def _scopes(token: str | None) -> list[str]:
    """내가 볼 수 있는 시크릿 범위 이름 (부르는 사람 권한 — 값은 읽지 않음)."""
    try:
        return sorted(s.name for s in _dbx().user(token).secrets.list_scopes() if s.name)[:100]
    except Exception as e:  # noqa: BLE001
        log.info("secret scopes: %s", type(e).__name__)
        return []


def eval_preview(evals: list[dict], n: int = 50) -> list[dict]:
    """평가 변환 미리보기 — 파일마다 앞 n 행 (질문 · 기대 답 · 기대 도구 호출 · 턴). 도구 이름 바꾸기는 화면이 고른 대로."""
    out = []
    for e in evals:
        out.append({"path": e["path"], "format_label": e.get("format_label"), "rows_total": len(e.get("rows") or []),
                    "assigned": e.get("assigned", True),
                    "rows": [{"rid": r.get("rid"), "question": r["question"][:300],
                              "expected_response": (r.get("expected_response") or "")[:300] or None,
                              "expected_tool_calls": [{"name": t["name"], "arguments": t.get("arguments") or {}}
                                                      for t in r.get("expected_tool_calls") or []][:10],
                              "turns": 1 + len(r.get("history") or []) // 2} for r in (e.get("rows") or [])[:n]]})
    return out
