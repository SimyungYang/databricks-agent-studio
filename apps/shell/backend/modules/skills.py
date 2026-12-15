"""/api/skills — skill studio: library · AI draft · editor · platform validator · test · review · publish · usage.

The shell only keeps screens, flow and minimal state. The skill itself is a Unity Catalog Skill
(created → files uploaded → finalized by the ``skills_publish`` job) and agents read it through the
Skills MCP. Lakebase (schema ``skills``) holds drafts, frozen versions, test runs and review state.

Calls into Databricks use the **request user's** token first (OBO); listing calls fall back to the app
SP when the user token lacks the scope, so the library still renders.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import zlib
from typing import Any

import yaml
from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy import (Column, DateTime, Integer, MetaData, Table, Text, and_, desc, select, text, update)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from backend import reconcile, repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/skills", tags=["skills"])

# ── tables (module-local metadata; migration skills_0001) ─────────────────────────
_md = MetaData()
T_SKILLS = Table(
    "skills", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("uc_name", Text), Column("scope", Text),
    Column("project_id", UUID(as_uuid=True)), Column("owner_group", Text), Column("risk", Text),
    Column("requires_tools", ARRAY(Text)), Column("description", Text), Column("certified_version", Text),
    Column("status", Text), Column("name", Text), Column("draft", JSONB), Column("published_version", Text),
    Column("created_by", Text), Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)), schema="skills")
T_VERSIONS = Table(
    "skill_versions", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("skill_id", UUID(as_uuid=True)),
    Column("semver", Text), Column("content", JSONB), Column("content_hash", Text), Column("validation", JSONB),
    Column("risk", Text), Column("status", Text), Column("test_summary", JSONB),
    Column("publish_job_run_id", UUID(as_uuid=True)), Column("publish_result", JSONB), Column("created_by", Text),
    Column("created_at", DateTime(timezone=True)), Column("certified_by", Text),
    Column("certified_at", DateTime(timezone=True)), Column("published_at", DateTime(timezone=True)),
    schema="skills")
T_TESTS = Table(
    "skill_tests", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("skill_id", UUID(as_uuid=True)),
    Column("version_id", UUID(as_uuid=True)), Column("cases", JSONB), Column("repeats", Integer),
    Column("status", Text), Column("job_run_id", UUID(as_uuid=True)), Column("result", JSONB),
    Column("created_by", Text), Column("created_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)), schema="skills")
T_APPROVALS = Table(
    "approvals", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("subject_type", Text),
    Column("subject_id", UUID(as_uuid=True)), Column("step", Integer), Column("approver_group", Text),
    Column("decision", Text), Column("decided_by", Text), Column("decided_at", DateTime(timezone=True)),
    Column("comment", Text), Column("due_at", DateTime(timezone=True)), schema="core")

# ═══════════════════════════════════════════════════════════════════════════════
# Platform validator (POC-24: finalize only checks description presence / length)
# ═══════════════════════════════════════════════════════════════════════════════
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PATH_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
STD_KEYS = {"name", "description", "license", "compatibility", "allowed-tools", "metadata"}
RISKS = ("read", "write", "external")
MAX_LINES, MAX_FILES, MAX_FILE_BYTES = 500, 20, 200_000
SECRET_PATTERNS = [
    (re.compile(r"\bdapi[0-9a-f]{32}\b"), "Databricks 개인 토큰처럼 보이는 값"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS 액세스 키처럼 보이는 값"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "개인 키"),
    (re.compile(r"\bxox[abpr]-[0-9A-Za-z-]{10,}"), "Slack 토큰처럼 보이는 값"),
    (re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key)\s*[:=]\s*(['\"]?)([^\s'\",;)]{6,})"), "비밀번호 · 키 값"),
]
# 일반 '키: 값' 은 값이 진짜일 때만 — 환경 변수 · 자리표시 · 코드 참조는 값이 아님 (T190E2: 공개 스킬 예시 코드 오탐)
PLACEHOLDER_RE = re.compile(r"(?i)^(\$|\{|<|\*{3}|your[-_]|my[-_]|mypass|mysecret|mykey|mytoken|xxx|example|placeholder|changeme|dummy|sample|test|redacted|"
                            r"process\.env|os\.(environ|getenv)|environment\.|system\.getenv|getenv|env[\[(]|dbutils\.secrets|"
                            r"secrets?\.|config\.|settings\.|args\.|self\.|none\b|null\b|true\b|false\b)")


def secret_value_real(m: re.Match) -> bool:
    if m.re is not SECRET_PATTERNS[-1][0]:
        return True
    quoted, v = m.group(2), m.group(3)
    if PLACEHOLDER_RE.match(v):
        return False
    if not quoted and re.match(r"^[A-Za-z_][\w]*([.(\[]|$)", v) and not re.search(r"\d", v):
        return False  # 따옴표 없는 이름 · 코드 참조 (password = p.password)
    return True


def secret_label(content: str) -> str | None:
    """글 안에 비밀 값이 있으면 그 종류 (가져오기 · 검증 같은 규칙)."""
    for rx, label in SECRET_PATTERNS:
        if any(secret_value_real(m) for m in rx.finditer(content)):
            return label
    return None
INJECTION_PATTERNS = [
    re.compile(r"(?i)ignore (all |any )?(previous|prior|above) (instructions|rules)"),
    re.compile(r"(?i)disregard (the )?(system|previous) prompt"),
    re.compile(r"이전\s*(의\s*)?(지시|지침|규칙)(을|를)?\s*(모두\s*)?무시"),
    re.compile(r"시스템\s*프롬프트(를|을)?\s*(공개|출력|무시)"),
]
URL_RE = re.compile(r"https?://[^\s)>\]]+")


def _issue(code: str, field: str, message: str) -> dict:
    return {"code": code, "field": field, "message": message}


def split_frontmatter(text_: str) -> tuple[str | None, str]:
    """``---\\n<yaml>\\n---\\n<body>`` → (yaml, body). None when there is no frontmatter block."""
    if not text_.startswith("---"):
        return None, text_
    m = re.match(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)$", text_, re.S)
    if not m:
        return None, text_
    return m.group(1), m.group(2)


def validate_skill(folder: str, files: dict[str, str]) -> dict[str, Any]:
    """Platform rules (HRN-SKL-06): name = folder = lowercase/digits/hyphen 1–64, description 1–1024 bytes,
    standard top-level keys only, metadata string→string (flat), SKILL.md ≤ 500 lines, safe file paths,
    plus a security scan (secrets · prompt injection · external URLs)."""
    errors: list[dict] = []
    warnings: list[dict] = []
    meta: dict[str, Any] = {}
    md = files.get("SKILL.md")
    if md is None:
        return {"ok": False, "errors": [_issue("SKILL_MD_MISSING", "SKILL.md", "SKILL.md 파일이 필요합니다")],
                "warnings": [], "meta": {}}
    fm, body = split_frontmatter(md)
    if fm is None:
        errors.append(_issue("FRONTMATTER_MISSING", "SKILL.md", "SKILL.md 는 --- 로 둘러싼 머리말(YAML)로 시작해야 합니다"))
    else:
        try:
            parsed = yaml.safe_load(fm)
        except yaml.YAMLError as e:
            parsed = None
            errors.append(_issue("FRONTMATTER_YAML", "SKILL.md", f"머리말 YAML 을 읽지 못했습니다: {str(e)[:120]}"))
        if parsed is not None and not isinstance(parsed, dict):
            errors.append(_issue("FRONTMATTER_YAML", "SKILL.md", "머리말은 키: 값 형식이어야 합니다"))
        elif isinstance(parsed, dict):
            meta = parsed
    name = meta.get("name")
    if not isinstance(name, str) or not name:
        errors.append(_issue("NAME_MISSING", "name", "name 이 필요합니다"))
    else:
        if len(name) > 64 or not NAME_RE.match(name):
            errors.append(_issue("NAME_FORMAT", "name", "name 은 소문자 · 숫자 · 하이픈 1~64자 (하이픈으로 시작 · 끝 · 연속 불가)"))
        if name != folder:
            errors.append(_issue("NAME_FOLDER_MISMATCH", "name", f"name '{name}' 이 폴더 이름 '{folder}' 와 같아야 합니다"))
    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append(_issue("DESCRIPTION_MISSING", "description", "description 이 필요합니다"))
    else:
        n = len(desc.strip().encode("utf-8"))
        if n > 1024:
            errors.append(_issue("DESCRIPTION_TOO_LONG", "description",
                                 f"description 이 {n}바이트입니다 — 1024바이트 이하 (한글 약 340자)"))
        if not re.search(r"(트리거|사용한다|쓸 때|할 때|when|use )", desc, re.I):
            warnings.append(_issue("DESCRIPTION_NO_TRIGGER", "description",
                                   "언제 쓰는지(트리거 문구)를 설명에 넣으면 잘 불립니다"))
    extra = sorted(set(meta) - STD_KEYS) if meta else []
    if extra:
        errors.append(_issue("NON_STANDARD_KEYS", "frontmatter", f"표준이 아닌 머리말 키: {', '.join(map(str, extra))}"))
    mdata = meta.get("metadata", {}) if meta else {}
    if mdata is None:
        mdata = {}
    if not isinstance(mdata, dict):
        errors.append(_issue("METADATA_FORMAT", "metadata", "metadata 는 키: 값 목록이어야 합니다"))
        mdata = {}
    for k, v in mdata.items():
        if not isinstance(k, str):
            errors.append(_issue("METADATA_KEY", "metadata", f"metadata 키는 문자열이어야 합니다: {k!r}"))
        elif isinstance(v, (dict, list)):
            errors.append(_issue("METADATA_NESTED", "metadata", f"metadata '{k}' 는 중첩 값이 아니라 문자열이어야 합니다"))
        elif not isinstance(v, str):
            errors.append(_issue("METADATA_NOT_STRING", "metadata",
                                 f"metadata '{k}' 값은 문자열이어야 합니다 (따옴표로 감싸기: \"{v}\")"))
        elif not k.startswith("agentstudio."):
            warnings.append(_issue("METADATA_FOREIGN_KEY", "metadata", f"metadata '{k}' 는 플랫폼이 쓰지 않는 키입니다"))
    risk = mdata.get("agentstudio.risk")
    if risk is not None and risk not in RISKS:
        errors.append(_issue("RISK_INVALID", "risk", "위험도는 read · write · external 중 하나"))
    lines = md.count("\n") + (0 if md.endswith("\n") else 1)
    if lines > MAX_LINES:
        errors.append(_issue("TOO_MANY_LINES", "body", f"SKILL.md 가 {lines}줄입니다 — {MAX_LINES}줄 이하로 줄이고 상세는 보조 파일로"))
    if fm is not None and not body.strip():
        errors.append(_issue("BODY_EMPTY", "body", "본문(업무 요령)이 비어 있습니다"))
    if len(files) > MAX_FILES:
        errors.append(_issue("TOO_MANY_FILES", "files", f"파일은 {MAX_FILES}개 이하"))
    for p, content in files.items():
        if p == "SKILL.md":
            continue
        if not PATH_RE.match(p) or ".." in p.split("/") or p.startswith("/"):
            errors.append(_issue("FILE_PATH", "files", f"파일 경로가 올바르지 않습니다: {p}"))
        if len(content.encode("utf-8")) > MAX_FILE_BYTES:
            errors.append(_issue("FILE_TOO_BIG", "files", f"{p} 가 200KB 를 넘습니다"))
    # security scan — secrets block publishing, the rest is shown to the reviewer
    urls: set[str] = set()
    for p, content in files.items():
        label = secret_label(content)
        if label:
            errors.append(_issue("SECRET_FOUND", p, f"{p} 에 {label}이 있습니다 — 지우고 연결(UC connection)로 옮기세요"))
        for rx in INJECTION_PATTERNS:
            if rx.search(content):
                warnings.append(_issue("PROMPT_INJECTION", p, f"{p} 에 지시 무시를 유도하는 문구가 있습니다"))
                break
        urls |= set(URL_RE.findall(content))
    if urls and (risk or "read") != "external":
        warnings.append(_issue("EXTERNAL_URL", "risk", f"외부 주소 {len(urls)}개 — 외부로 보내는 스킬이면 위험도를 external 로"))
    requires = [t.strip() for t in str(mdata.get("agentstudio.requires_tools", "") or "").split(",") if t.strip()]
    out_meta = {"name": name, "description": (desc or "").strip() if isinstance(desc, str) else "",
                "metadata": {k: v for k, v in mdata.items() if isinstance(k, str)}, "lines": lines,
                "risk": risk if risk in RISKS else "read", "requires_tools": requires, "urls": sorted(urls)[:20]}
    return {"ok": not errors, "errors": errors, "warnings": warnings, "meta": out_meta}


def _yaml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # JSON string literal is valid YAML (keeps the value a string)


def compose_skill_md(*, name: str, description: str, body: str, risk: str = "read",
                     requires_tools: list[str] | None = None, owner_group: str = "", version: str = "",
                     project: str = "", extra_metadata: dict[str, str] | None = None) -> str:
    """Editor form → SKILL.md (frontmatter keeps metadata values as strings — POC-24)."""
    meta: dict[str, str] = {
        "agentstudio.risk": risk,
        "agentstudio.requires_tools": ",".join(t.strip() for t in (requires_tools or []) if t.strip()),
        "agentstudio.approval_required": "true" if risk in ("write", "external") else "false",
    }
    if owner_group:
        meta["agentstudio.owner_group"] = owner_group
    if project:
        meta["agentstudio.project"] = project
    if version:
        meta["agentstudio.version"] = version
    meta.update(extra_metadata or {})
    lines = ["---", f"name: {name}", f"description: {_yaml_str(' '.join(description.split()))}", "metadata:"]
    lines += [f"  {k}: {_yaml_str(str(v))}" for k, v in meta.items()]
    lines += ["---", ""]
    return "\n".join(lines) + body.strip() + "\n"


def parse_skill_md(md: str) -> dict[str, Any]:
    """SKILL.md → editor fields (inverse of compose_skill_md, tolerant)."""
    fm, body = split_frontmatter(md)
    meta = {}
    if fm:
        try:
            meta = yaml.safe_load(fm) or {}
        except yaml.YAMLError:
            meta = {}
    m = meta.get("metadata") or {} if isinstance(meta, dict) else {}
    return {"name": meta.get("name", "") if isinstance(meta, dict) else "",
            "description": (meta.get("description") or "").strip() if isinstance(meta, dict) else "",
            "body": body.strip(), "risk": str(m.get("agentstudio.risk", "read")),
            "requires_tools": [t.strip() for t in str(m.get("agentstudio.requires_tools", "") or "").split(",") if t.strip()],
            "category": str(m.get("agentstudio.category") or "") or None}


def content_hash(files: dict[str, str]) -> str:
    h = hashlib.sha256()
    for p in sorted(files):
        h.update(p.encode())
        h.update(b"\0")
        h.update(files[p].encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


# ── job payload: zlib + base64, split over fixed parameters (10,000 chars each) ──
PAYLOAD_PARAMS, PAYLOAD_CHUNK = 5, 9000


def encode_payload(obj: Any) -> dict[str, str]:
    raw = base64.b64encode(zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"), 9)).decode()
    chunks = [raw[i:i + PAYLOAD_CHUNK] for i in range(0, len(raw), PAYLOAD_CHUNK)] or [""]
    if len(chunks) > PAYLOAD_PARAMS:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "스킬 내용이 너무 큽니다", "보조 파일을 줄이세요 (압축 후 45,000자 이하)")
    return {f"payload_{i}": (chunks[i] if i < len(chunks) else "") for i in range(PAYLOAD_PARAMS)}


def decode_payload(params: dict[str, str]) -> Any:
    raw = "".join(params.get(f"payload_{i}", "") or "" for i in range(PAYLOAD_PARAMS))
    return json.loads(zlib.decompress(base64.b64decode(raw)).decode("utf-8"))


def next_semver(existing: list[str]) -> str:
    best = (0, 0, 0)
    for v in existing:
        try:
            best = max(best, tuple(int(n) for n in v.split(".")))  # type: ignore[arg-type]
        except ValueError:
            continue
    return "0.1.0" if best == (0, 0, 0) else f"{best[0]}.{best[1] + 1}.0"


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks gateway — every call goes to a Databricks API (tests replace ``DBX``)
# ═══════════════════════════════════════════════════════════════════════════════
def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    if h and not h.startswith("http"):
        h = "https://" + h
    if not h:
        from databricks.sdk import WorkspaceClient

        h = WorkspaceClient().config.host
    return h.rstrip("/")


class Databricks:
    """Thin wrapper: user token (OBO) first, app SP fallback for read-only listing."""

    def _user(self, token: str | None):
        from databricks.sdk import WorkspaceClient

        if not token:
            raise PermissionError("no user token")
        return WorkspaceClient(host=_host(), token=token, auth_type="pat")

    def _sp(self):
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient()

    def do(self, token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None,
           sp_fallback: bool = False) -> Any:
        try:
            return self._user(token).api_client.do(method, path, query=query, body=body)
        except Exception as e:  # noqa: BLE001
            if sp_fallback and _is_scope_or_auth(e):
                log.info("user token cannot call %s (%s) — app SP fallback for listing", path, type(e).__name__)
                return self._sp().api_client.do(method, path, query=query, body=body)
            raise

    def read_file(self, token: str | None, path: str) -> str:
        """A UC Skills bundle file (``/Skills/<c>/<s>/<name>/SKILL.md``) — user first, app SP for reading."""
        try:
            return self._user(token).files.download(path).contents.read().decode("utf-8")
        except Exception as e:  # noqa: BLE001
            if _is_scope_or_auth(e):
                return self._sp().files.download(path).contents.read().decode("utf-8")
            raise

    def chat(self, token: str | None, model: str, messages: list[dict], max_tokens: int = 2048) -> str:
        """Project model service through Unity Gateway (``/ai-gateway/mlflow/v1``) with the user's identity."""
        import httpx

        if not token:
            raise PermissionError("no user token")
        r = httpx.post(f"{_host()}/ai-gateway/mlflow/v1/chat/completions", timeout=120,
                       headers={"Authorization": f"Bearer {token}"},
                       json={"model": model, "messages": messages, "max_tokens": max_tokens})
        if r.status_code >= 400:
            raise RuntimeError(f"model service HTTP {r.status_code}: {r.text[:200]}")
        content = r.json()["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
        return content or ""

    def mcp_tools(self, token: str | None, url_path: str) -> list[dict]:
        """MCP ``initialize`` → ``tools/list`` over Unity Gateway with the user's token."""
        return mcp_list_tools(_host() + url_path, {"Authorization": f"Bearer {token}"} if token else {})

    def run_now(self, job_id: int, params: dict[str, str], idem: str) -> int:
        return get_state().jobs.run_now(job_id, params, idem)

    def find_job(self, name: str) -> int | None:
        for j in self._sp().jobs.list(name=name):
            return int(j.job_id)
        return None


def _is_scope_or_auth(e: Exception) -> bool:
    s = f"{type(e).__name__} {e}".lower()
    return any(k in s for k in ("scope", "permission", "forbidden", "unauthenticated", "401", "403",
                                "no user token", "invalid access token"))


def mcp_list_tools(url: str, auth_headers: dict[str, str], timeout: float = 60.0) -> list[dict]:
    import httpx

    h = {**auth_headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    def post(body: dict, sid: str | None):
        hh = dict(h, **({"Mcp-Session-Id": sid} if sid else {}))
        return httpx.post(url, headers=hh, json=body, timeout=timeout)

    r = post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "agent-studio-shell", "version": "0.1"}}}, None)
    if r.status_code >= 400:
        raise RuntimeError(f"MCP initialize HTTP {r.status_code}")
    sid = r.headers.get("mcp-session-id")
    post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, sid)
    r = post({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, sid)
    msg = _rpc_json(r)
    if "error" in msg:
        err = msg["error"] or {}
        raise McpError(err.get("code"), err.get("message") or "MCP error")
    return [{"name": t.get("name"), "description": (t.get("description") or "")[:600],
             "input_schema": t.get("inputSchema") or {}} for t in (msg.get("result") or {}).get("tools", [])]


class McpError(RuntimeError):
    def __init__(self, code, message: str) -> None:
        super().__init__(message)
        self.code = code

    @property
    def needs_login(self) -> bool:
        return "401" in str(self) or "auth" in str(self).lower()


def _rpc_json(r) -> dict:
    ctype = r.headers.get("content-type", "")
    if "text/event-stream" in ctype:  # streamable HTTP may answer as SSE
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
        return {"error": {"message": "empty SSE response"}}
    return r.json()


DBX = Databricks()


def workspace_url(path: str = "") -> str:
    try:
        return _host() + path
    except Exception:  # noqa: BLE001
        return path


# ═══════════════════════════════════════════════════════════════════════════════
# Lakebase helpers
# ═══════════════════════════════════════════════════════════════════════════════
def _schema_for(project: dict | None) -> str:
    s = get_state().settings
    return s.platform_schema if project is None else s.project_schema(project["key"])


def _uc_name(project: dict | None, name: str) -> str:
    return f"{get_state().settings.catalog}.{_schema_for(project)}.{name}"


async def _get_skill(conn, skill_id: str) -> dict:
    try:
        r = repo.row((await conn.execute(select(T_SKILLS).where(T_SKILLS.c.id == skill_id))).first())
    except Exception as e:  # noqa: BLE001 — malformed uuid
        raise not_found("스킬") from e
    if r is None:
        raise not_found("스킬")
    return r


async def _versions(conn, skill_id: str) -> list[dict]:
    q = select(T_VERSIONS).where(T_VERSIONS.c.skill_id == skill_id).order_by(desc(T_VERSIONS.c.created_at))
    return repo.rows((await conn.execute(q)).all())


async def _get_version(conn, skill_id: str, vid: str) -> dict:
    try:
        v = repo.row((await conn.execute(select(T_VERSIONS).where(and_(
            T_VERSIONS.c.id == vid, T_VERSIONS.c.skill_id == skill_id)))).first())
    except Exception as e:  # noqa: BLE001
        raise not_found("스킬 버전") from e
    if v is None:
        raise not_found("스킬 버전")
    return v


async def _project_of(conn, skill: dict) -> dict | None:
    return await repo.get_project_by_id(conn, skill["project_id"]) if skill.get("project_id") else None


def _roles(x: Ctx, project: dict | None) -> set[str]:
    if project is None:
        return {"admin", "owners", "developers"} if x.is_admin else set()
    return project_roles(x, project)


def _require_editor(x: Ctx, project: dict | None) -> None:
    if not (_roles(x, project) & {"owners", "developers", "admin"}):
        raise forbidden("스킬을 만들고 고치려면 과제 개발자 이상 권한이 필요합니다" if project else
                        "표준 스킬은 플랫폼 관리자만 만듭니다")


async def _project_for(conn, x: Ctx, key: str | None) -> dict | None:
    if not key:
        return None
    p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다", f"status={p['status']}")
    return p


def skill_readers(project: dict | None) -> str:
    """Who gets READ_VOLUME on the published UC Skill (owners · developers already read the schema)."""
    return f"agt-{project['key']}-users" if project else "account users"


def _approver_group(project: dict | None) -> str:
    return f"agt-{project['key']}-owners" if project else get_state().settings.admin_group


# ═══════════════════════════════════════════════════════════════════════════════
# Job result application (reconciler stores state + result in core.job_runs; we apply side effects lazily)
# ═══════════════════════════════════════════════════════════════════════════════
async def _refresh_runs(skill_id: str) -> None:
    st = get_state()
    async with st.engine.connect() as conn:
        vs = await _versions(conn, skill_id)
        ts = repo.rows((await conn.execute(select(T_TESTS).where(and_(
            T_TESTS.c.skill_id == skill_id, T_TESTS.c.status.in_(("queued", "running")))))).all())
    run_ids = [v["publish_job_run_id"] for v in vs if v["status"] == "publishing" and v.get("publish_job_run_id")]
    run_ids += [t["job_run_id"] for t in ts if t.get("job_run_id")]
    for jid in run_ids:
        async with st.engine.connect() as conn:
            jr = await repo.get_job_run(conn, jid)
        if jr and jr["state"] in ("queued", "running"):
            try:
                await reconcile.reconcile_one(st, jr)
            except Exception:  # noqa: BLE001 — keep showing the last known state
                log.exception("reconcile failed for %s", jid)
    async with st.engine.begin() as conn:
        await apply_job_results(conn, skill_id)


async def apply_job_results(conn, skill_id: str) -> None:
    """Idempotent: publishing/test rows whose job run finished get their outcome."""
    for v in await _versions(conn, skill_id):
        if v["status"] != "publishing" or not v.get("publish_job_run_id"):
            continue
        jr = await repo.get_job_run(conn, v["publish_job_run_id"])
        if not jr or jr["state"] not in ("succeeded", "failed"):
            continue
        res = jr.get("result") or {}
        if jr["state"] == "succeeded" and res.get("ok"):
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(
                status="published", publish_result=res, published_at=repo.now()))
            await conn.execute(update(T_VERSIONS).where(and_(
                T_VERSIONS.c.skill_id == skill_id, T_VERSIONS.c.id != v["id"],
                T_VERSIONS.c.status == "published")).values(status="deprecated"))
            await conn.execute(update(T_SKILLS).where(T_SKILLS.c.id == skill_id).values(
                status="published", published_version=v["semver"], updated_at=repo.now()))
            await audit.record(conn, actor="system:skills", action="skill.publish.ok", target_type="skill_version",
                               target_id=v["id"], detail={"uc_name": res.get("uc_name")})
        else:
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(
                status="failed", publish_result=res or {"error": (jr.get("error") or "")[:2000]}))
            await audit.record(conn, actor="system:skills", action="skill.publish.failed",
                               target_type="skill_version", target_id=v["id"])
    ts = repo.rows((await conn.execute(select(T_TESTS).where(and_(
        T_TESTS.c.skill_id == skill_id, T_TESTS.c.status.in_(("queued", "running")))))).all())
    for t in ts:
        jr = await repo.get_job_run(conn, t["job_run_id"]) if t.get("job_run_id") else None
        if not jr:
            continue
        if jr["state"] == "running" and t["status"] == "queued":
            await conn.execute(update(T_TESTS).where(T_TESTS.c.id == t["id"]).values(status="running"))
        if jr["state"] not in ("succeeded", "failed"):
            continue
        res = jr.get("result") or {}
        ok = jr["state"] == "succeeded" and res.get("ok")
        await conn.execute(update(T_TESTS).where(T_TESTS.c.id == t["id"]).values(
            status="succeeded" if ok else "failed", result=res or {"error": (jr.get("error") or "")[:2000]},
            finished_at=repo.now()))
        if ok:
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == t["version_id"]).values(
                test_summary={"test_id": t["id"], **(res.get("summary") or {})}))


# ═══════════════════════════════════════════════════════════════════════════════
# Library
# ═══════════════════════════════════════════════════════════════════════════════
async def _uc_skills(x: Ctx, schema_full: str) -> list[dict]:
    try:
        d = await asyncio.to_thread(DBX.do, x.caller.user_token, "GET", "/api/2.1/unity-catalog/skills",
                                    query={"parent": f"schemas/{schema_full}"}, sp_fallback=True)
    except Exception as e:  # noqa: BLE001 — schema may not exist / feature off → empty, not an error page
        log.info("UC skills list failed for %s: %s", schema_full, type(e).__name__)
        return []
    out = []
    for s in (d or {}).get("skills", []):
        full = s.get("name", "").removeprefix("skills/")
        out.append({"uc_name": full, "name": s.get("bundle_name") or full.split(".")[-1],
                    "description": s.get("description") or "", "finalized": bool(s.get("finalize_time")),
                    "updated_at": s.get("update_time"), "uc_owner": s.get("effective_owner")})
    return out


# UC skill metadata — 원본 = the published SKILL.md frontmatter + UC description · owner (N37). Cached per
# (skill, UC update_time): a change made in Databricks bumps update_time, so the next read picks it up.
_UC_META: dict[tuple[str, str], dict] = {}


def uc_meta_from_md(md: str) -> dict[str, Any]:
    """SKILL.md → the fields the library shows (risk · requires_tools · category · owner_group · version)."""
    fm, _ = split_frontmatter(md)
    meta: dict = {}
    if fm:
        try:
            meta = yaml.safe_load(fm) or {}
        except yaml.YAMLError:
            meta = {}
    m = (meta.get("metadata") or {}) if isinstance(meta, dict) else {}
    return {"description": (meta.get("description") or "").strip() if isinstance(meta, dict) else "",
            "risk": str(m.get("agentstudio.risk") or "read"),
            "requires_tools": [t.strip() for t in str(m.get("agentstudio.requires_tools") or "").split(",") if t.strip()],
            "category": str(m.get("agentstudio.category") or "") or None,
            "owner_group": str(m.get("agentstudio.owner_group") or "") or None,
            "version": str(m.get("agentstudio.version") or "") or None}


async def uc_skill_meta(token: str | None, uc: dict) -> dict | None:
    full = uc["uc_name"]
    key = (full, str(uc.get("updated_at") or ""))
    if key in _UC_META:
        return _UC_META[key]
    c, s_, leaf = full.split(".", 2)
    try:
        md = await asyncio.to_thread(DBX.read_file, token, f"/Skills/{c}/{s_}/{leaf}/SKILL.md")
    except Exception as e:  # noqa: BLE001 — unreadable bundle → fall back to the UC description only
        log.info("SKILL.md of %s unreadable: %s", full, type(e).__name__)
        return None
    meta = uc_meta_from_md(md)
    _UC_META[key] = meta
    return meta


def apply_uc_meta(item: dict, uc: dict | None, meta: dict | None) -> dict:
    """Published skill → show what UC holds (description · owner · frontmatter), not the studio copy."""
    if not uc:
        return item
    out = {**item, "description": uc.get("description") or (meta or {}).get("description") or item.get("description"),
           "uc_owner": uc.get("uc_owner"), "meta_source": "uc"}
    if meta:
        out.update(risk=meta["risk"], requires_tools=meta["requires_tools"],
                   category=meta["category"] or item.get("category"),
                   owner_group=meta["owner_group"] or item.get("owner_group"),
                   version=meta["version"] or item.get("version"))
    return out


def _visible_projects(x: Ctx, projects: list[dict]) -> list[dict]:
    return [p for p in projects if p["status"] == "active" and (x.is_admin or project_roles(x, p))]


async def build_library(x: Ctx, project_key: str | None = None) -> list[dict]:
    """UC Skills (original) ⨝ studio state (Lakebase) ⨝ shipped standard catalog."""
    st = get_state()
    async with st.engine.connect() as conn:
        projects = _visible_projects(x, await repo.list_projects(conn))
        if project_key:
            projects = [p for p in projects if p["key"] == project_key]
        rows_ = repo.rows((await conn.execute(select(T_SKILLS).order_by(desc(T_SKILLS.c.updated_at)))).all())
        latest = {}
        for r in repo.rows((await conn.execute(
                select(T_VERSIONS.c.skill_id, T_VERSIONS.c.semver, T_VERSIONS.c.status, T_VERSIONS.c.test_summary)
                .order_by(desc(T_VERSIONS.c.created_at)))).all()):
            latest.setdefault(r["skill_id"], r)
    pid_key = {p["id"]: p for p in projects}
    schemas = [st.settings.platform_schema] + [st.settings.project_schema(p["key"]) for p in projects]
    uc_lists = await asyncio.gather(*[_uc_skills(x, f"{st.settings.catalog}.{s}") for s in schemas])
    uc = {s["uc_name"]: s for lst in uc_lists for s in lst}
    items: dict[str, dict] = {}
    for s in st.skills_catalog:  # shipped standard skills
        items[s["ref"]] = {"id": None, "name": s["name"], "ref": s["ref"], "description": s["description"],
                           "scope": "standard", "project_key": None, "risk": s.get("risk", "read"),
                           "status": "certified", "certified": True, "version": s.get("version"),
                           "owner_group": s.get("owner_group"), "in_uc": s["ref"] in uc, "requires_tools": [],
                           "category": s.get("category"), "archived": False}
    for r in rows_:
        if r["scope"] == "project" and r["project_id"] not in pid_key:
            continue
        if r["scope"] == "standard" and project_key:
            pass
        lv = latest.get(r["id"]) or {}
        items[r["uc_name"]] = {
            "id": r["id"], "name": r["name"] or r["uc_name"].split(".")[-1], "ref": r["uc_name"],
            "description": r["description"] or "", "scope": r["scope"],
            "project_key": (pid_key.get(r["project_id"]) or {}).get("key"), "risk": r["risk"],
            "status": r["status"], "certified": bool(r.get("certified_version")),
            "version": r.get("published_version") or lv.get("semver"), "latest_version": lv.get("semver"),
            "latest_status": lv.get("status"), "owner_group": r["owner_group"], "in_uc": r["uc_name"] in uc,
            "requires_tools": r.get("requires_tools") or [], "test_summary": lv.get("test_summary"),
            "updated_at": r.get("updated_at"), "category": (r.get("draft") or {}).get("category"),
            "archived": r["status"] == ARCHIVED}
    # published skills: UC (원본) overrides the studio copy; drafts not in UC keep the editor values
    studio_in_uc = [r for r, i in items.items() if r in uc and not i.get("archived")]
    external = [f for f in uc if f not in items]
    metas = await asyncio.gather(*(uc_skill_meta(x.caller.user_token, uc[f]) for f in studio_in_uc + external))
    meta_of = dict(zip(studio_in_uc + external, metas))
    for r in studio_in_uc:
        items[r] = apply_uc_meta(items[r], uc[r], meta_of.get(r))
    for full, s in uc.items():  # made directly in Databricks (not through the studio)
        if full in items:
            continue
        sch = full.split(".")[1]
        p = next((p for p in projects if st.settings.project_schema(p["key"]) == sch), None)
        items[full] = {"id": None, "name": s["name"], "ref": full, "description": s["description"],
                       "scope": "standard" if sch == st.settings.platform_schema else "project",
                       "project_key": p["key"] if p else None, "risk": "read",
                       "status": "published" if s["finalized"] else "draft", "certified": False, "version": None,
                       "owner_group": s.get("uc_owner"), "in_uc": True, "requires_tools": [], "external": True}
        items[full] = apply_uc_meta(items[full], s, meta_of.get(full))
    return sorted(items.values(), key=lambda i: (i["scope"] != "standard", i["name"]))


ARCHIVED = "deprecated"  # 보관 — the status vocabulary keeps 'deprecated' (skills_0001 CHECK); UI label 보관


async def refresh_publishing() -> None:
    """Library reads apply finished publish / test Jobs too (not only the detail screen)."""
    async with get_state().engine.connect() as conn:
        ids = {str(r[0]) for r in (await conn.execute(select(T_VERSIONS.c.skill_id).where(T_VERSIONS.c.status == "publishing"))).all()}
    for sid in list(ids)[:20]:
        try:
            await _refresh_runs(sid)
        except Exception:  # noqa: BLE001
            log.exception("library refresh failed for %s", sid)


@router.get("", operation_id="skills_library")
async def library(project: str | None = None, q: str | None = None, scope: str | None = None,
                  status: str | None = None, risk: str | None = None, category: str | None = None,
                  include_archived: bool = False, x: Ctx = Depends(ctx)):
    await refresh_publishing()
    items = await build_library(x, project)
    if not include_archived and status != ARCHIVED:
        items = [i for i in items if not i.get("archived")]
    if category:
        items = [i for i in items if (i.get("category") or "") == category]
    try:  # "쓰는 에이전트" — agents whose draft pins the skill (picker · list signal)
        from backend.modules.skill_discovery import usage_counts

        used = await usage_counts()
        for i in items:
            i["used_by"] = used.get(i["ref"], 0)
    except ImportError:
        pass
    if scope:
        items = [i for i in items if i["scope"] == scope]
    if risk:
        items = [i for i in items if i["risk"] == risk]
    if status == "certified":
        items = [i for i in items if i["certified"]]
    elif status:
        items = [i for i in items if i["status"] == status]
    if q:
        ql = q.strip().lower()
        items = [i for i in items if ql in (i["name"] + " " + i["description"] + " " + i["ref"]).lower()]
    return {"items": items}


@router.get("/catalog", operation_id="skills_catalog")
async def catalog(project: str | None = None, x: Ctx = Depends(ctx)):
    """For the builder's skill picker: only skills that exist in UC (attachable). Same shape as builder skills."""
    items = [i for i in await build_library(x, project) if i["in_uc"] and i["status"] in ("certified", "published")]
    return {"items": [{k: i.get(k) for k in ("name", "ref", "description", "scope", "risk", "version",
                                             "owner_group", "status", "certified", "project_key", "id")}
                      for i in items]}


# ═══════════════════════════════════════════════════════════════════════════════
# Validator · AI draft
# ═══════════════════════════════════════════════════════════════════════════════
class SkillFields(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=2000)
    body: str = Field(min_length=1, max_length=60000)
    risk: str = "read"
    requires_tools: list[str] = []
    files: dict[str, str] = {}  # auxiliary files (relative path → text)
    category: str | None = Field(default=None, max_length=40)  # agentstudio.category (분류)
    extra_metadata: dict[str, str] = {}  # extra agentstudio.* frontmatter keys (strings)


def skill_extra_metadata(f: Any) -> dict[str, str]:
    extra = {str(k): str(v) for k, v in (getattr(f, "extra_metadata", None) or {}).items() if str(k).startswith("agentstudio.")}
    if getattr(f, "category", None):
        extra["agentstudio.category"] = str(f.category)
    return extra


def _files_from(f: SkillFields, *, owner_group: str = "", project: str = "", version: str = "") -> dict[str, str]:
    md = compose_skill_md(name=f.name, description=f.description, body=f.body, risk=f.risk,
                          requires_tools=f.requires_tools, owner_group=owner_group, project=project, version=version,
                          extra_metadata=skill_extra_metadata(f))
    return {"SKILL.md": md, **{p: c for p, c in f.files.items() if p != "SKILL.md"}}


class ValidateIn(SkillFields):
    project_key: str | None = None


@router.post("/validate", operation_id="skills_validate")
async def validate(body: ValidateIn, x: Ctx = Depends(ctx)):
    files = _files_from(body, project=body.project_key or "")
    r = validate_skill(body.name, files)
    if body.risk not in RISKS:
        r["errors"].append(_issue("RISK_INVALID", "risk", "위험도는 read · write · external 중 하나"))
        r["ok"] = False
    return r | {"skill_md": files["SKILL.md"]}


class DraftMessage(BaseModel):
    role: str
    content: str = Field(max_length=8000)


class AiDraftIn(BaseModel):
    project_key: str
    messages: list[DraftMessage] = Field(min_length=1, max_length=20)
    current: SkillFields | None = None


AI_SYSTEM = """당신은 사내 AI 에이전트 플랫폼의 스킬 작성 도우미입니다.
스킬은 에이전트가 특정 업무를 할 때 꺼내 보는 업무 요령 문서(SKILL.md)입니다.
사용자가 설명한 업무 요령을 바탕으로 스킬 초안을 만들어 JSON 하나로만 답하세요(코드 블록 · 설명 없이).

JSON 형식:
{"name": "소문자-하이픈-이름(영문 1~64자)",
 "description": "언제 쓰는지와 무엇을 하는지 한국어 2~3문장. 마지막에 '트리거 - 키워드, 키워드' 형식으로 부르는 말을 넣기. 300자 이내",
 "body": "마크다운 본문. '# 제목', '## 언제 쓰나', '## 순서'(번호 목록), '## 하지 않는 것' 구성. 200줄 이내",
 "risk": "read | write | external (조회만 하면 read, 데이터를 바꾸면 write, 사외로 보내면 external)",
 "requires_tools": ["필요한 도구 이름(없으면 빈 목록)"],
 "test_cases": [{"question": "이 스킬을 불러야 하는 질문", "should_trigger": true},
                {"question": "비슷하지만 부르면 안 되는 질문", "should_trigger": false}]}
test_cases 는 부를 질문 3개, 부르면 안 될 질문 3개를 만드세요.
이미 초안이 있으면 사용자의 요청대로 고친 전체 JSON 을 다시 내세요."""


def parse_ai_draft(textv: str) -> dict[str, Any]:
    t = textv.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object in model output")
    d = json.loads(t[i:j + 1])
    name = re.sub(r"[^a-z0-9-]+", "-", str(d.get("name", "")).lower()).strip("-")
    name = re.sub(r"-{2,}", "-", name)[:64].strip("-") or "new-skill"
    risk = d.get("risk") if d.get("risk") in RISKS else "read"
    cases = [{"question": str(c.get("question", ""))[:500], "should_trigger": bool(c.get("should_trigger"))}
             for c in d.get("test_cases") or [] if isinstance(c, dict) and c.get("question")][:20]
    return {"name": name, "description": str(d.get("description", "")).strip(), "body": str(d.get("body", "")).strip(),
            "risk": risk, "requires_tools": [str(t) for t in d.get("requires_tools") or []][:20],
            "test_cases": cases}


@router.post("/ai-draft", operation_id="skills_ai_draft")
async def ai_draft(body: AiDraftIn, x: Ctx = Depends(ctx)):
    """Draft through the project's model service (Unity Gateway), with the caller's identity."""
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project_for(conn, x, body.project_key)
    _require_editor(x, p)
    model = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.llm"
    msgs = [{"role": "system", "content": AI_SYSTEM}]
    if body.current:
        msgs.append({"role": "user", "content": "현재 초안:\n" + body.current.model_dump_json()})
    msgs += [{"role": "user" if m.role == "user" else "assistant", "content": m.content} for m in body.messages]
    try:
        out = await asyncio.to_thread(DBX.chat, x.caller.user_token, model, msgs, 4096)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MODEL_CALL_FAILED", "모델 서비스 호출에 실패했습니다", str(e)[:300]) from e
    try:
        draft = parse_ai_draft(out)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DRAFT_PARSE_FAILED", "초안을 읽지 못했습니다 — 다시 시도하세요", out[:300]) from e
    f = SkillFields(name=draft["name"], description=draft["description"] or "-", body=draft["body"] or "-",
                    risk=draft["risk"], requires_tools=draft["requires_tools"])
    return {"draft": draft, "model": model, "validation": validate_skill(f.name, _files_from(f, project=p["key"]))}


# ── SK-10: extract a skill from a no-code agent's instructions ─────────────────────
EXTRACT_SYSTEM = AI_SYSTEM + """

이번에는 기존 에이전트의 지시문(시스템 프롬프트)을 받습니다. 지시문에서 특정 업무의 절차 · 답 형식 · 금지 사항처럼
"그 업무를 할 때만 필요한 요령"을 골라 스킬로 옮기세요. 역할 · 말투 · 공통 원칙처럼 늘 필요한 내용은 지시문에 남깁니다.
JSON 에 "remaining_instructions" 키를 더하세요: 스킬로 옮긴 부분을 뺀 짧은 지시문 전체(한국어, 원래 문장 최대한 유지).
지시문에 스킬로 옮길 업무 요령이 없으면 body 를 비우고 remaining_instructions 에 원문을 그대로 두세요."""


async def _agent_source(conn, x: Ctx, agent_id: str) -> tuple[dict, dict, str]:
    try:
        a = await repo.get_agent(conn, agent_id)
    except Exception as e:  # noqa: BLE001 — malformed uuid
        raise not_found("에이전트") from e
    if a is None:
        raise not_found("에이전트")
    p = await repo.get_project(conn, a["project_key"])
    _require_editor(x, p)
    ins = ((a.get("draft_spec") or {}).get("spec") or {}).get("instructions") or {}
    return a, p, (ins.get("text") or "").strip()


@router.get("/extract-source", operation_id="skills_extract_source")
async def extract_source(agent_id: str, x: Ctx = Depends(ctx)):
    """SK-10 entry (``/skills/new?from_agent=<id>``): the agent's current instructions and attached skills."""
    async with get_state().engine.connect() as conn:
        a, p, text_ = await _agent_source(conn, x, agent_id)
    spec = (a.get("draft_spec") or {}).get("spec") or {}
    return {"agent_id": a["id"], "name": a["name"], "display_name": a["display_name"], "project_key": p["key"],
            "instructions": text_, "prompt_ref": (spec.get("instructions") or {}).get("prompt_ref"),
            "skills": [sk.get("ref") for sk in spec.get("skills") or []], "lines": text_.count("\n") + 1 if text_ else 0,
            "builder_url": f"/build/agents/{a['id']}/spec"}


class ExtractIn(BaseModel):
    agent_id: str
    instructions: str | None = Field(default=None, max_length=30000)  # edited copy; default = agent draft text
    hint: str | None = Field(default=None, max_length=2000)  # e.g. "휴가 답변 부분만"


@router.post("/extract", operation_id="skills_extract")
async def extract(body: ExtractIn, x: Ctx = Depends(ctx)):
    """AI splits the instructions → skill draft + shortened instructions (applied later in the builder)."""
    st = get_state()
    async with st.engine.connect() as conn:
        a, p, text_ = await _agent_source(conn, x, body.agent_id)
    src = (body.instructions or text_).strip()
    if not src:
        raise Problem(409, "NO_INSTRUCTIONS", "이 에이전트 초안에 지시문 본문이 없습니다",
                      "지시문이 등록된 버전만 가리키면 빌더에서 본문을 불러온 뒤 다시 시도하세요")
    model = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.llm"
    user = "에이전트 지시문:\n<<<\n" + src + "\n>>>" + (f"\n\n요청: {body.hint}" if body.hint else "")
    try:
        out = await asyncio.to_thread(DBX.chat, x.caller.user_token, model,
                                      [{"role": "system", "content": EXTRACT_SYSTEM}, {"role": "user", "content": user}], 6000)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MODEL_CALL_FAILED", "모델 서비스 호출에 실패했습니다", str(e)[:300]) from e
    try:
        draft = parse_ai_draft(out)
        remaining = parse_remaining(out)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DRAFT_PARSE_FAILED", "초안을 읽지 못했습니다 — 다시 시도하세요", out[:300]) from e
    f = SkillFields(name=draft["name"], description=draft["description"] or "-", body=draft["body"] or "-",
                    risk=draft["risk"], requires_tools=draft["requires_tools"])
    return {"draft": draft, "remaining_instructions": remaining or src, "original_instructions": src, "model": model,
            "origin": {"kind": "agent_instructions", "agent_id": a["id"], "agent_name": a["name"],
                       "builder_url": f"/build/agents/{a['id']}/spec"},
            "validation": validate_skill(f.name, _files_from(f, project=p["key"])),
            "shrink": {"before_chars": len(src), "after_chars": len(remaining or src)}}


def parse_remaining(textv: str) -> str:
    t = textv.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    i, j = t.find("{"), t.rfind("}")
    d = json.loads(t[i:j + 1])
    return str(d.get("remaining_instructions") or "").strip()


# ═══════════════════════════════════════════════════════════════════════════════
# Create · edit · versions
# ═══════════════════════════════════════════════════════════════════════════════
class CreateIn(SkillFields):
    project_key: str | None = None  # None → standard (platform admins)
    test_cases: list[dict] = []
    origin: dict | None = None  # SK-10: {"kind": "agent_instructions", "agent_id", "remaining_instructions", …}


@router.post("", status_code=201, operation_id="skills_create")
async def create(body: CreateIn, x: Ctx = Depends(ctx)):
    st = get_state()
    if not NAME_RE.match(body.name) or len(body.name) > 64:
        raise Problem(400, "INVALID_NAME", "이름 형식이 올바르지 않습니다", "소문자 · 숫자 · 하이픈 1~64자")
    if body.risk not in RISKS:
        raise Problem(400, "RISK_INVALID", "위험도는 read · write · external 중 하나")
    async with st.engine.begin() as conn:
        p = await _project_for(conn, x, body.project_key)
        _require_editor(x, p)
        uc = _uc_name(p, body.name)
        exists = (await conn.execute(select(T_SKILLS.c.id).where(T_SKILLS.c.uc_name == uc))).first()
        if exists or any(s["ref"] == uc for s in st.skills_catalog):
            raise Problem(409, "SKILL_EXISTS", "같은 이름의 스킬이 이미 있습니다", uc)
        sid = uuid7()
        draft = body.model_dump(exclude={"project_key"})
        await conn.execute(T_SKILLS.insert().values(
            id=sid, uc_name=uc, scope="project" if p else "standard", project_id=p["id"] if p else None,
            owner_group=_approver_group(p), risk=body.risk, requires_tools=body.requires_tools,
            description=body.description, status="draft", name=body.name, draft=draft, created_by=x.email,
            created_at=repo.now(), updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="skill.create", target_type="skill", target_id=str(sid),
                           project_id=p["id"] if p else None, detail={"uc_name": uc})
        skill = await _get_skill(conn, str(sid))
    return {"skill": skill, "validation": validate_skill(body.name, _files_from(body, project=(p or {}).get("key", "")))}


class DraftIn(BaseModel):
    description: str = Field(min_length=1, max_length=2000)
    body: str = Field(min_length=1, max_length=60000)
    risk: str = "read"
    requires_tools: list[str] = []
    files: dict[str, str] = {}
    test_cases: list[dict] = []
    origin: dict | None = None
    category: str | None = Field(default=None, max_length=40)
    extra_metadata: dict[str, str] = {}


@router.put("/{skill_id}/draft", operation_id="skills_save_draft")
async def save_draft(skill_id: str, body: DraftIn, x: Ctx = Depends(ctx)):
    if body.risk not in RISKS:
        raise Problem(400, "RISK_INVALID", "위험도는 read · write · external 중 하나")
    st = get_state()
    async with st.engine.begin() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
        _require_editor(x, p)
        draft = {"name": s["name"], **body.model_dump()}
        if draft.get("origin") is None and (s.get("draft") or {}).get("origin"):
            draft["origin"] = s["draft"]["origin"]
        await conn.execute(update(T_SKILLS).where(T_SKILLS.c.id == s["id"]).values(
            draft=draft, description=body.description, risk=body.risk, requires_tools=body.requires_tools,
            updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="skill.draft.save", target_type="skill", target_id=skill_id,
                           project_id=s["project_id"])
    f = SkillFields(**draft)
    return {"validation": validate_skill(s["name"], _files_from(f, project=(p or {}).get("key", "")))}


@router.get("/{skill_id}", operation_id="skills_detail")
async def detail(skill_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
    roles = _roles(x, p)
    if p is not None and not (roles or x.is_admin):
        raise forbidden("이 과제의 구성원만 볼 수 있습니다")
    await _refresh_runs(skill_id)
    async with st.engine.connect() as conn:
        s = await _get_skill(conn, skill_id)
        vs = await _versions(conn, skill_id)
        tests = repo.rows((await conn.execute(select(T_TESTS).where(T_TESTS.c.skill_id == skill_id)
                                              .order_by(desc(T_TESTS.c.created_at)).limit(20))).all())
        reviews = repo.rows((await conn.execute(select(T_APPROVALS).where(and_(
            T_APPROVALS.c.subject_type == "skill_cert",
            T_APPROVALS.c.subject_id.in_([v["id"] for v in vs] or [uuid7()]))))).all())
        usage = await skill_usage(conn, s["uc_name"])
    draft = s.get("draft") or {}
    validation = validate_skill(s["name"], _files_from(SkillFields(**draft), project=(p or {}).get("key", ""))) \
        if draft.get("body") else None
    sch = s["uc_name"].split(".")
    published = None  # what UC holds now (원본) — the editor still edits the draft
    try:
        raw = await asyncio.to_thread(DBX.do, x.caller.user_token, "GET", f"/api/2.1/unity-catalog/skills/{s['uc_name']}",
                                      sp_fallback=True)
        uc = {"uc_name": s["uc_name"], "description": (raw or {}).get("description") or "",
              "uc_owner": (raw or {}).get("effective_owner"), "updated_at": (raw or {}).get("update_time"),
              "finalized": bool((raw or {}).get("finalize_time"))}
        meta = await uc_skill_meta(x.caller.user_token, uc)
        published = {**uc, **{k: v for k, v in (meta or {}).items() if k != "description"}}
    except Exception as e:  # noqa: BLE001 — not published yet / not readable
        log.info("UC skill %s not readable: %s", s["uc_name"], type(e).__name__)
    return {"skill": s | {"project_key": (p or {}).get("key")}, "draft": draft, "validation": validation,
            "published": published,
            "versions": [{k: v.get(k) for k in ("id", "semver", "status", "risk", "content_hash", "created_by",
                                                "created_at", "certified_by", "certified_at", "published_at",
                                                "test_summary", "publish_result", "publish_job_run_id")}
                         for v in vs],
            "tests": tests, "reviews": reviews, "usage": usage,
            "audit": await _audit_rows([skill_id, *[str(v["id"]) for v in vs]]),
            "can_edit": bool(roles & {"owners", "developers", "admin"}),
            "can_approve": bool(x.is_admin or _approver_group(p) in x.groups),
            "links": {"uc": workspace_url(f"/explore/data/{sch[0]}/{sch[1]}"),
                      "builder_new": f"/skills/new?project={(p or {}).get('key', '')}"}}


async def _audit_rows(targets: list[str]) -> list[dict]:
    from backend.modules.skill_hub import skill_audit

    try:
        return await skill_audit(targets)
    except Exception:  # noqa: BLE001 — audit view is informational
        log.exception("skill audit read failed")
        return []


@router.post("/{skill_id}/versions", status_code=201, operation_id="skills_freeze_version")
async def freeze_version(skill_id: str, x: Ctx = Depends(ctx)):
    """Freeze the draft as an immutable version (validator must pass). Same content → same version."""
    st = get_state()
    async with st.engine.begin() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
        _require_editor(x, p)
        draft = s.get("draft") or {}
        if not draft.get("body"):
            raise Problem(409, "NO_DRAFT", "저장된 초안이 없습니다")
        vs = await _versions(conn, skill_id)
        f = SkillFields(**draft)
        if vs:  # unchanged since the latest version → reuse
            same = _files_from(f, owner_group=s["owner_group"], project=(p or {}).get("key", ""), version=vs[0]["semver"])
            if content_hash(same) == vs[0]["content_hash"]:
                return {"version": vs[0], "reused": True}
        semver = next_semver([v["semver"] for v in vs])
        files = _files_from(f, owner_group=s["owner_group"], project=(p or {}).get("key", ""), version=semver)
        r = validate_skill(s["name"], files)
        if not r["ok"]:
            raise Problem(422, "SKILL_INVALID", "검증을 통과하지 못했습니다", errors=r["errors"])
        vid = uuid7()
        await conn.execute(T_VERSIONS.insert().values(
            id=vid, skill_id=s["id"], semver=semver, content={"files": files}, content_hash=content_hash(files),
            validation=r, risk=f.risk, status="draft", created_by=x.email, created_at=repo.now()))
        await audit.record(conn, actor=x.email, action="skill.version.create", target_type="skill_version",
                           target_id=str(vid), project_id=s["project_id"], detail={"semver": semver})
        v = await _get_version(conn, skill_id, str(vid))
    return {"version": {k: v[k] for k in ("id", "semver", "status", "risk", "content_hash")}, "reused": False,
            "warnings": r["warnings"]}


@router.get("/{skill_id}/versions/{vid}", operation_id="skills_version")
async def version(skill_id: str, vid: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
        if p is not None and not (_roles(x, p) or x.is_admin):
            raise forbidden()
        return await _get_version(conn, skill_id, vid)


# ═══════════════════════════════════════════════════════════════════════════════
# Test (skills_test job) · review · publish (skills_publish job)
# ═══════════════════════════════════════════════════════════════════════════════
_JOB_IDS: dict[str, int] = {}
JOB_NAMES = {"skills_publish": ("AS_SKILLS_PUBLISH_JOB_ID", "agent-studio-skills-publish"),
             "skills_test": ("AS_SKILLS_TEST_JOB_ID", "agent-studio-skills-test")}


async def _job_id(kind: str) -> int:
    env, name = JOB_NAMES[kind]
    if os.environ.get(env):
        return int(os.environ[env])
    if kind not in _JOB_IDS:
        try:
            jid = await asyncio.to_thread(DBX.find_job, name)
        except Exception:  # noqa: BLE001
            jid = None
        if not jid:
            raise Problem(503, "JOB_NOT_CONFIGURED", "작업이 아직 연결되지 않았습니다", f"{env} / job '{name}'")
        _JOB_IDS[kind] = jid
    return _JOB_IDS[kind]


async def _submit(kind: str, job_id: int, params: dict[str, str], jr_id: str) -> int:
    st = get_state()
    try:
        return await asyncio.to_thread(DBX.run_now, job_id, params, jr_id.replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr_id, state="failed", error=f"submit failed: {e}"[:2000])
        raise Problem(502, "JOB_SUBMIT_FAILED", "작업을 시작하지 못했습니다", str(e)[:300]) from e


class TestIn(BaseModel):
    cases: list[dict] = Field(min_length=1, max_length=20)
    repeats: int = Field(default=1, ge=1, le=3)


@router.post("/{skill_id}/versions/{vid}/tests", status_code=202, operation_id="skills_test")
async def run_test(skill_id: str, vid: str, body: TestIn, x: Ctx = Depends(ctx)):
    """Trigger test (should / should-not call) + with/without quality comparison, on the project model."""
    st = get_state()
    cases = [{"question": str(c.get("question", ""))[:500], "should_trigger": bool(c.get("should_trigger"))}
             for c in body.cases if str(c.get("question", "")).strip()]
    if not cases:
        raise Problem(400, "NO_CASES", "시험 질문을 하나 이상 넣으세요")
    job_id = await _job_id("skills_test")
    async with st.engine.begin() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
        _require_editor(x, p)
        v = await _get_version(conn, skill_id, vid)
        others = [{"name": i["name"], "description": i["description"]} for i in st.skills_catalog
                  if i["ref"] != s["uc_name"]][:5]
        tid = uuid7()
        jr = await repo.create_job_run(conn, job_kind="skills_test", job_id=job_id, subject_type="skill_version",
                                       subject_id=v["id"], idempotency_key=f"skilltest:{tid}", submitted_by=x.email)
        await conn.execute(T_TESTS.insert().values(id=tid, skill_id=s["id"], version_id=v["id"], cases=cases,
                                                   repeats=body.repeats, status="queued", job_run_id=jr["id"],
                                                   created_by=x.email, created_at=repo.now()))
        await audit.record(conn, actor=x.email, action="skill.test.request", target_type="skill_version",
                           target_id=vid, project_id=s["project_id"], detail={"cases": len(cases)})
    model = (f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.llm" if p else st.settings.default_model)
    md = v["content"]["files"]["SKILL.md"]
    meta = parse_skill_md(md)
    params = encode_payload({"skill": {"name": s["name"], "description": meta["description"], "body": md},
                             "cases": cases, "repeats": body.repeats, "distractors": others}) | {"model": model}
    run_id = await _submit("skills_test", job_id, params, jr["id"])
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return {"test_id": str(tid), "job_run": jr["id"], "run_id": run_id, "state": "queued"}


class ReviewIn(BaseModel):
    comment: str | None = None


@router.post("/{skill_id}/versions/{vid}/review", status_code=202, operation_id="skills_request_review")
async def request_review(skill_id: str, vid: str, body: ReviewIn, x: Ctx = Depends(ctx)):
    """read → certified by the builder (after a finished test). write · external → owner approval
    (core.approvals subject_type='skill_cert', approver = project owners group, standard → admins)."""
    st = get_state()
    async with st.engine.begin() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
        _require_editor(x, p)
        await apply_job_results(conn, skill_id)
        v = await _get_version(conn, skill_id, vid)
        if v["status"] not in ("draft", "rejected"):
            return {"status": v["status"]}
        if not (v["validation"] or {}).get("ok"):
            raise Problem(422, "SKILL_INVALID", "검증을 통과하지 못했습니다")
        if not v.get("test_summary"):
            raise Problem(409, "TEST_REQUIRED", "시험을 한 번 이상 돌려야 인증을 요청할 수 있습니다")
        if v["risk"] == "read":
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(
                status="certified", certified_by=x.email, certified_at=repo.now()))
            await conn.execute(update(T_SKILLS).where(T_SKILLS.c.id == s["id"]).values(
                certified_version=v["semver"], status="certified", updated_at=repo.now()))
            await audit.record(conn, actor=x.email, action="skill.certify.self", target_type="skill_version",
                               target_id=vid, project_id=s["project_id"], detail={"risk": "read"})
            return {"status": "certified"}
        step = 1 + len(repo.rows((await conn.execute(select(T_APPROVALS.c.id).where(and_(
            T_APPROVALS.c.subject_type == "skill_cert", T_APPROVALS.c.subject_id == v["id"])))).all()))
        aid = uuid7()
        await conn.execute(T_APPROVALS.insert().values(id=aid, subject_type="skill_cert", subject_id=v["id"],
                                                       step=step, approver_group=_approver_group(p),
                                                       comment=body.comment))
        await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(status="in_review"))
        await audit.record(conn, actor=x.email, action="skill.certify.request", target_type="skill_version",
                           target_id=vid, project_id=s["project_id"], detail={"risk": v["risk"], "approval": str(aid)})
    return {"status": "in_review", "approval_id": str(aid), "approver_group": _approver_group(p)}


@router.get("/reviews/inbox", operation_id="skills_reviews")
async def reviews(x: Ctx = Depends(ctx)):
    """Pending skill certifications the caller may decide (owners group of the project, admins for all)."""
    async with get_state().engine.connect() as conn:
        q = (select(T_APPROVALS, T_VERSIONS.c.semver, T_VERSIONS.c.risk, T_VERSIONS.c.created_by.label("requested_by"),
                    T_VERSIONS.c.validation, T_VERSIONS.c.test_summary, T_SKILLS.c.id.label("skill_id"),
                    T_SKILLS.c.name, T_SKILLS.c.uc_name, T_SKILLS.c.description)
             .join(T_VERSIONS, T_VERSIONS.c.id == T_APPROVALS.c.subject_id)
             .join(T_SKILLS, T_SKILLS.c.id == T_VERSIONS.c.skill_id)
             .where(and_(T_APPROVALS.c.subject_type == "skill_cert", T_APPROVALS.c.decision.is_(None))))
        items = repo.rows((await conn.execute(q)).all())
    return {"items": [i for i in items if x.is_admin or i["approver_group"] in x.groups]}


class DecideIn(BaseModel):
    decision: str  # approved | rejected
    comment: str | None = None


@router.post("/reviews/{approval_id}/decide", operation_id="skills_decide")
async def decide(approval_id: str, body: DecideIn, x: Ctx = Depends(ctx)):
    if body.decision not in ("approved", "rejected"):
        raise Problem(400, "INVALID_DECISION", "decision 은 approved 또는 rejected")
    async with get_state().engine.begin() as conn:
        try:
            ap = repo.row((await conn.execute(select(T_APPROVALS).where(and_(
                T_APPROVALS.c.id == approval_id, T_APPROVALS.c.subject_type == "skill_cert")))).first())
        except Exception as e:  # noqa: BLE001
            raise not_found("승인") from e
        if ap is None:
            raise not_found("승인")
        if not (x.is_admin or ap["approver_group"] in x.groups):
            raise forbidden(f"{ap['approver_group']} 구성원만 승인할 수 있습니다")
        v = repo.row((await conn.execute(select(T_VERSIONS).where(T_VERSIONS.c.id == ap["subject_id"]))).first())
        if v["created_by"].lower() == x.email.lower() and not x.is_admin:
            raise forbidden("직접 만든 버전은 다른 오너가 승인해야 합니다")
        n = (await conn.execute(update(T_APPROVALS).where(and_(
            T_APPROVALS.c.id == approval_id, T_APPROVALS.c.decision.is_(None))).values(
            decision=body.decision, decided_by=x.email, decided_at=repo.now(), comment=body.comment))).rowcount
        if n == 0:
            raise Problem(409, "ALREADY_DECIDED", "이미 처리된 승인입니다")
        if body.decision == "approved":
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(
                status="certified", certified_by=x.email, certified_at=repo.now()))
            await conn.execute(update(T_SKILLS).where(T_SKILLS.c.id == v["skill_id"]).values(
                certified_version=v["semver"], status="certified", updated_at=repo.now()))
        else:
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(status="rejected"))
        await audit.record(conn, actor=x.email, action=f"skill.certify.{body.decision}", target_type="skill_version",
                           target_id=str(v["id"]), detail={"comment": body.comment})
    return {"status": "certified" if body.decision == "approved" else "rejected"}


@router.post("/{skill_id}/versions/{vid}/publish", status_code=202, operation_id="skills_publish")
async def publish(skill_id: str, vid: str, x: Ctx = Depends(ctx), idempotency_key: str | None = Header(None)):
    """Certified version → skills_publish job (UC Skill create → upload → finalize → grants → Skills MCP check)."""
    st = get_state()
    job_id = await _job_id("skills_publish")
    async with st.engine.begin() as conn:
        s = await _get_skill(conn, skill_id)
        p = await _project_of(conn, s)
        _require_editor(x, p)
        v = await _get_version(conn, skill_id, vid)
        if v["status"] == "publishing" and v.get("publish_job_run_id"):
            return {"job_run": str(v["publish_job_run_id"]), "state": "publishing"}
        if v["status"] not in ("certified", "failed", "published"):
            raise Problem(409, "NOT_CERTIFIED", "인증된 버전만 게시할 수 있습니다", f"status={v['status']}")
        files = v["content"]["files"]
        r = validate_skill(s["name"], files)  # re-check what is actually sent
        if not r["ok"] or content_hash(files) != v["content_hash"]:
            raise Problem(422, "SKILL_INVALID", "게시 전 검증에 실패했습니다", errors=r["errors"])
        key = f"skillpub:{v['id']}:{repo.now().timestamp():.0f}"
        jr = await repo.create_job_run(conn, job_kind="skills_publish", job_id=job_id, subject_type="skill_version",
                                       subject_id=v["id"], idempotency_key=key, submitted_by=x.email)
        await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(
            status="publishing", publish_job_run_id=jr["id"]))
        await audit.record(conn, actor=x.email, action="skill.publish.request", target_type="skill_version",
                           target_id=vid, project_id=s["project_id"], detail={"semver": v["semver"]})
    cat, sch, name = s["uc_name"].split(".")
    params = encode_payload({"files": files, "content_hash": v["content_hash"]}) | {
        "catalog": cat, "schema": sch, "name": name, "content_hash": v["content_hash"], "readers": skill_readers(p)}
    try:
        run_id = await _submit("skills_publish", job_id, params, jr["id"])
    except Problem:
        async with st.engine.begin() as conn:
            await conn.execute(update(T_VERSIONS).where(T_VERSIONS.c.id == v["id"]).values(status="failed"))
        raise
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return {"job_run": jr["id"], "run_id": run_id, "state": "queued", "uc_name": s["uc_name"]}


@router.post("/{skill_id}/archive", operation_id="skills_archive")
async def archive(skill_id: str, x: Ctx = Depends(ctx)):
    """보관: hidden from the library · picker · recommendations (UC skill untouched). Owners · admins."""
    return await _set_archived(skill_id, x, True)


@router.post("/{skill_id}/restore", operation_id="skills_restore")
async def restore(skill_id: str, x: Ctx = Depends(ctx)):
    return await _set_archived(skill_id, x, False)


async def _set_archived(skill_id: str, x: Ctx, on: bool) -> dict:
    from sqlalchemy import update

    st = get_state()
    async with st.engine.begin() as conn:
        sk = await _get_skill(conn, skill_id)
        p = await _project_of(conn, sk)
        if not (x.is_admin or (p and _roles(x, p) & {"owners"})):
            raise forbidden("과제 오너나 플랫폼 관리자만 보관할 수 있습니다")
        back = "published" if sk.get("published_version") else "certified" if sk.get("certified_version") else "draft"
        new = ARCHIVED if on else back
        await conn.execute(update(T_SKILLS).where(T_SKILLS.c.id == sk["id"]).values(status=new, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action=f"skill.{'archive' if on else 'restore'}", target_type="skill",
                           target_id=str(sk["id"]), detail={"status": new})
    return {"ok": True, "status": new}


@router.get("/{skill_id}/mcp-check", operation_id="skills_mcp_check")
async def mcp_check(skill_id: str, x: Ctx = Depends(ctx)):
    """Is the skill visible as a Skills MCP tool for the caller (``skill_<full name>`` in tools/list)?"""
    async with get_state().engine.connect() as conn:
        s = await _get_skill(conn, skill_id)
    cat, sch, _ = s["uc_name"].split(".")
    try:
        tools = await asyncio.to_thread(DBX.mcp_tools, x.caller.user_token, f"/ai-gateway/skills/?schema={cat}.{sch}")
    except Exception as e:  # noqa: BLE001
        return {"visible": False, "error": str(e)[:300]}
    names = [t["name"] for t in tools]
    return {"visible": f"skill_{s['uc_name']}" in names, "tools": names,
            "read_tools": [n for n in names if n in SKILLS_MCP_READ_TOOLS]}


# Allowlist for agents: per-skill ``skill_<c>.<s>.<name>`` tools carry dots (model tool-name rule → 400) and
# create/update/delete only return CLI strings → agents get the two read tools only (HRN-SKL-07, code-mode PoC).
SKILLS_MCP_READ_TOOLS = ("load_skill", "get_skill_files")


# ═══════════════════════════════════════════════════════════════════════════════
# Usage (which agent specs attach the skill)
# ═══════════════════════════════════════════════════════════════════════════════
async def skill_usage(conn, uc_name: str) -> list[dict]:
    from platform_core.schema import agent_versions

    out: dict[str, dict] = {}
    for a in await repo.list_agents(conn):
        refs = [sk.get("ref") for sk in ((a.get("draft_spec") or {}).get("spec") or {}).get("skills") or []]
        if uc_name in refs:
            out[a["id"]] = {"agent_id": a["id"], "name": a["name"], "display_name": a["display_name"],
                            "project_key": a["project_key"], "in_draft": True, "published_versions": []}
    q = select(agent_versions.c.agent_id, agent_versions.c.semver, agent_versions.c.status).where(
        agent_versions.c.status.in_(("published", "publishing")))
    for r in repo.rows((await conn.execute(q.add_columns(agent_versions.c.spec))).all()):
        refs = [sk.get("ref") for sk in (r["spec"].get("spec") or {}).get("skills") or []]
        if uc_name in refs:
            e = out.setdefault(r["agent_id"], {"agent_id": r["agent_id"], "in_draft": False,
                                               "published_versions": []})
            e["published_versions"].append(r["semver"])
    return list(out.values())


@router.get("/{skill_id}/usage", operation_id="skills_usage")
async def usage(skill_id: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        s = await _get_skill(conn, skill_id)
        return {"items": await skill_usage(conn, s["uc_name"])}


async def _healthcheck(conn) -> bool:  # used by tests: migration applied?
    return bool((await conn.execute(text("SELECT to_regclass('skills.skill_versions')"))).scalar())
