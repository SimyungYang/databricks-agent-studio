"""스킬 가져오기 · 바로 시험 · 사용 지표 (T190E2, 트랙 E).

- 가져오기: Git 저장소(GitHub · GitLab 내려받기 묶음 또는 .zip 주소) · zip 파일 · 외부 SKILL.md(붙여 넣기 · 주소) ·
  워크스페이스 폴더(사내 저장소는 Databricks Git 폴더로 받은 뒤)에서 SKILL.md 폴더를 찾고, 표준 스킬 '가져온 스킬 검사'
  (skill-import-check) 규칙 — 형식 · 위험 도구 · 비밀 값 · 외부 주소 · 겹치는 스킬 — 으로 검사한 뒤 과제 스킬 초안 + 버전으로
  올립니다. 원본 = 스킬 초안 · 버전(앱) → 게시 Job 이 UC Skills 에 올림(기존 수명 단계 그대로). 가져온 내용은 글로만 읽고
  절대 실행하지 않습니다.
- 바로 시험: 한 질문을 과제 모델 서비스(Unity AI Gateway, 내 권한)로 두 번 — 스킬 켬(이름 · 설명만 보이고 맞으면
  ``load_skill`` 로 불러 씀 = 실제 불러 쓰는 방식) · 스킬 끔 — 나란히 비교.
- 사용 지표: 붙인 에이전트들의 대화 · 만족도 = 트랙 F 현황 대시보드 계약(``tools.agent_metrics``).
"""

from __future__ import annotations

import asyncio
import base64
import difflib
import io
import logging
import re
import secrets
import time
import zipfile
from typing import Any
from urllib.parse import urlparse

import yaml
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.modules import skills as sk
from backend.state import get_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/skills", tags=["skills"])

MAX_ARCHIVE = 30 * 1024 * 1024
MAX_ENTRIES = 4000
MAX_SKILLS = 60
TEXT_SUFFIX = (".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py", ".sh", ".js", ".ts", ".sql", ".html", ".xml",
               ".toml", ".ini", ".cfg", ".r", ".ipynb", "")
SCRIPT_SUFFIX = (".py", ".sh", ".js", ".ts", ".r")
VERDICT_LABEL = {"pass": "통과", "fixed": "고쳐서 올림", "blocked": "막힘"}

# 위험 도구 (가져온 스킬의 allowed-tools · requires_tools) — 낱말로 판정, 나머지는 tools.infer_tool_risk 와 같은 규칙
EXEC_TOOLS = re.compile(r"(?i)^(bash|shell|run_shell|run_code|exec|execute|terminal|python|code_interpreter|write|edit|"
                        r"multiedit|notebookedit|computer)(\(.*\))?$")
NET_TOOLS = re.compile(r"(?i)(webfetch|fetch|http|curl|request|slack|gmail|mail|teams|webhook|post|send|upload|publish)")
READ_TOOLS = re.compile(r"(?i)^(read|grep|glob|ls|websearch|web_search|search|todowrite|todoread|task|skill)(\(.*\))?$")


# ═══════════════════════════════════════════════════════════════════════════════
# 찾기 — 파일 묶음에서 SKILL.md 폴더
# ═══════════════════════════════════════════════════════════════════════════════
def strip_root(paths: list[str]) -> str:
    """GitHub · GitLab 내려받기 묶음의 맨 위 폴더(``repo-main/``) — 모든 경로가 같은 한 폴더 아래면 그 폴더."""
    tops = {p.split("/", 1)[0] for p in paths if "/" in p}
    if len(tops) != 1 or not all("/" in p for p in paths):
        return ""
    top = tops.pop() + "/"
    return "" if any(p.lower() == (top + "skill.md").lower() for p in paths) else top  # 스킬 폴더 하나만 묶은 zip


def find_skills(files: dict[str, bytes], subdir: str = "", *, strip: bool = True) -> tuple[list[dict], list[str]]:
    """경로 → 내용(bytes) 에서 SKILL.md 가 있는 폴더마다 {dir, folder, files{상대 경로: 글}, skipped[]}.
    하위 스킬 폴더는 따로 셈(겹쳐 넣지 않음). 글이 아닌 파일 · 200KB 넘는 파일은 건너뜀(이유 남김)."""
    root = strip_root(list(files)) if strip else ""
    norm = {p[len(root):]: c for p, c in files.items() if p.startswith(root) and not p.endswith("/")}
    sub = subdir.strip("/")
    if sub:
        norm = {p: c for p, c in norm.items() if p == sub or p.startswith(sub + "/")}
    dirs = sorted({p.rsplit("/", 1)[0] if "/" in p else "" for p in norm if p.rsplit("/", 1)[-1].lower() == "skill.md"})
    out, skipped_all = [], []
    for d in dirs[:MAX_SKILLS]:
        pre = d + "/" if d else ""
        nested = [o for o in dirs if o != d and (o.startswith(pre) if pre else True) and o]
        item: dict[str, Any] = {"dir": d or ".", "folder": (d.rsplit("/", 1)[-1] if d else ""), "files": {}, "skipped": []}
        for p, c in sorted(norm.items()):
            if not p.startswith(pre) or any(p.startswith(n + "/") for n in nested):
                continue
            rel = p[len(pre):]
            if rel.lower() == "skill.md":
                rel = "SKILL.md"
            suffix = ("." + rel.rsplit(".", 1)[-1].lower()) if "." in rel.rsplit("/", 1)[-1] else ""
            if suffix not in TEXT_SUFFIX:
                item["skipped"].append(f"{rel} (글이 아닌 파일)")
                continue
            if len(c) > sk.MAX_FILE_BYTES:
                item["skipped"].append(f"{rel} (200KB 넘음)")
                continue
            try:
                item["files"][rel] = c.decode("utf-8")
            except UnicodeDecodeError:
                item["skipped"].append(f"{rel} (UTF-8 글이 아님)")
        out.append(item)
    if len(dirs) > MAX_SKILLS:
        skipped_all.append(f"스킬 폴더가 {len(dirs)}개 — 앞의 {MAX_SKILLS}개만 봅니다 (찾을 폴더를 좁히세요)")
    return out, skipped_all


def read_zip(raw: bytes) -> dict[str, bytes]:
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as e:
        raise Problem(400, "BAD_ZIP", "zip 파일을 열지 못했습니다") from e
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > MAX_ENTRIES:
        raise Problem(413, "ZIP_TOO_MANY", f"zip 안 파일이 {len(infos)}개입니다 — {MAX_ENTRIES}개 이하로")
    if sum(i.file_size for i in infos) > MAX_ARCHIVE * 3:
        raise Problem(413, "ZIP_TOO_BIG", "zip 을 풀면 90MB 를 넘습니다")
    out = {}
    for i in infos:
        name = i.filename.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/") or "__MACOSX" in name:
            continue
        if i.file_size > sk.MAX_FILE_BYTES and not name.lower().endswith("skill.md"):
            out[name] = b"\0" * (sk.MAX_FILE_BYTES + 1)  # 크기만 알림 (내용 안 읽음)
            continue
        out[name] = z.read(i)
    return out


def archive_url(url: str, branch: str = "main") -> str:
    """Git 저장소 주소 → 내려받기 묶음 주소. GitHub · GitLab 은 묶음 주소로, ``.zip`` 은 그대로."""
    u = urlparse(url.strip())
    if u.scheme != "https" or not u.hostname:
        raise Problem(400, "INVALID_URL", "https:// 로 시작하는 저장소 주소를 넣으세요")
    path = u.path.rstrip("/").removesuffix(".git")
    if path.lower().endswith(".zip"):
        return url.strip()
    b = re.sub(r"[^A-Za-z0-9._/\-]", "", branch or "main") or "main"
    parts = [p for p in path.split("/") if p]
    if u.hostname in ("github.com", "www.github.com"):
        if len(parts) < 2:
            raise Problem(400, "INVALID_URL", "github.com/<소유자>/<저장소> 형식이어야 합니다")
        if len(parts) >= 4 and parts[2] == "tree":  # …/tree/<branch>/<sub> → 가지는 주소에서
            b = parts[3]
        return f"https://codeload.github.com/{parts[0]}/{parts[1]}/zip/refs/heads/{b}"
    if u.hostname == "gitlab.com" or "gitlab" in u.hostname:
        if len(parts) < 2:
            raise Problem(400, "INVALID_URL", "gitlab 저장소 주소 형식이 아닙니다")
        proj = "/".join(parts[: parts.index("-")] if "-" in parts else parts)
        return f"https://{u.hostname}/{proj}/-/archive/{b}/{proj.rsplit('/', 1)[-1]}-{b}.zip"
    raise Problem(400, "UNSUPPORTED_GIT", "GitHub · GitLab 주소 또는 .zip 주소만 바로 받습니다",
                  "사내 저장소는 Databricks Git 폴더로 받은 뒤 '워크스페이스 폴더'로 가져오세요")


def subdir_from_url(url: str) -> str:
    parts = [p for p in urlparse(url).path.split("/") if p]
    return "/".join(parts[4:]) if len(parts) > 4 and parts[2] == "tree" else ""


def _download(url: str, max_bytes: int = MAX_ARCHIVE) -> bytes:
    import httpx

    with httpx.stream("GET", url, timeout=60, follow_redirects=True, headers={"User-Agent": "agent-studio-skill-import"}) as r:
        if r.status_code == 404:
            raise Problem(404, "REPO_NOT_FOUND", "저장소 · 가지를 찾지 못했습니다 — 공개 저장소인지 · 가지 이름을 확인하세요")
        if r.status_code >= 400:
            raise Problem(502, "DOWNLOAD_FAILED", f"내려받지 못했습니다 (HTTP {r.status_code})")
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            if len(buf) > max_bytes:
                raise Problem(413, "ARCHIVE_TOO_BIG", f"{max_bytes // (1024 * 1024)}MB 를 넘습니다 — 찾을 폴더만 zip 으로 올리세요")
        return bytes(buf)


# ═══════════════════════════════════════════════════════════════════════════════
# 검사 — 표준 스킬 '가져온 스킬 검사'(skill-import-check): 형식 · 위험 도구 · 비밀 값 · 외부 주소 · 겹치는 스킬
# ═══════════════════════════════════════════════════════════════════════════════
def slugify(s: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", (s or "").strip().lower()).strip("-")
    out = re.sub(r"-+", "-", out)[:64].strip("-")
    return out or "imported-skill"


def fit_bytes(s: str, limit: int = 1024) -> str:
    """설명을 ``limit`` 바이트 안으로 — 문장 끝(. · 다.)에서 자르고, 없으면 글자 경계에서."""
    s = " ".join((s or "").split())
    if len(s.encode("utf-8")) <= limit:
        return s
    cut = s.encode("utf-8")[:limit].decode("utf-8", "ignore")
    m = max(cut.rfind(". "), cut.rfind("다. "), cut.rfind("."))
    return (cut[: m + 1] if m > len(cut) // 2 else cut).strip()


def tool_risk(name: str) -> str:
    n = (name or "").strip()
    if READ_TOOLS.match(n):
        return "read"
    if EXEC_TOOLS.match(n):
        return "write"
    if NET_TOOLS.search(n):
        from backend.modules.tools import infer_tool_risk

        return "external" if infer_tool_risk(n, external=True) != "read" or re.search(r"(?i)fetch|curl|http|request", n) \
            else "read"
    from backend.modules.tools import infer_tool_risk

    return infer_tool_risk(n)


def max_risk(rs: list[str]) -> str:
    return "external" if "external" in rs else "write" if "write" in rs else "read"


def similarity(a_name: str, a_desc: str, b_name: str, b_desc: str) -> float:
    def tok(s: str) -> set[str]:
        return set(re.findall(r"[a-z0-9]{2,}|[가-힣]{2,}", (s or "").lower()))

    if slugify(a_name) == slugify(b_name):
        return 1.0
    ta, tb = tok(a_name + " " + a_desc), tok(b_name + " " + b_desc)
    jac = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    seq = difflib.SequenceMatcher(None, (a_desc or "")[:300].lower(), (b_desc or "")[:300].lower()).ratio()
    return round(max(jac, seq), 2)


def secret_hits(files: dict[str, str]) -> list[str]:
    out = []
    for p, content in files.items():
        for i, line in enumerate(content.splitlines(), 1):
            label = sk.secret_label(line)
            if label:
                out.append(f"{p} {i}행에 {label}")
    return out[:10]


def check_skill(item: dict, existing: list[dict], *, taken: set[str] | None = None) -> dict:
    """가져온 스킬 하나 검사 → 고친 내용 + 판정. ``existing`` = [{name, title, description, ref, kind}] (겹침 비교 대상),
    ``taken`` = 올릴 과제에 이미 있는 이름. 내용은 글로만 다룸(스크립트 실행 없음)."""
    files = dict(item.get("files") or {})
    md = files.get("SKILL.md")
    fixes: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []
    meta: dict = {}
    body = ""
    if md is None:
        errors.append("SKILL.md 가 없습니다")
    else:
        fm, body = sk.split_frontmatter(md)
        if fm is None:
            errors.append("SKILL.md 가 --- 머리말(YAML)로 시작하지 않습니다")
        else:
            try:
                meta = yaml.safe_load(fm) or {}
                if not isinstance(meta, dict):
                    errors.append("머리말이 키: 값 형식이 아닙니다")
                    meta = {}
            except yaml.YAMLError as e:
                errors.append(f"머리말 YAML 을 읽지 못했습니다: {str(e)[:100]}")
        if not body.strip():
            errors.append("본문(업무 요령)이 비어 있습니다")
    raw_name = str(meta.get("name") or item.get("folder") or "")
    name = slugify(raw_name)
    if raw_name != name or (item.get("folder") and item["folder"] != name):
        fixes.append(f"이름 '{raw_name or item.get('folder')}' → '{name}' (영어 소문자 · 숫자 · -, 폴더 이름과 같게)")
    desc0 = " ".join(str(meta.get("description") or "").split())
    if not desc0:
        first = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), "")
        desc0 = first[:200]
        if desc0:
            fixes.append("설명이 없어 본문 첫 줄을 설명으로")
        else:
            errors.append("설명(description)이 없습니다")
    desc = fit_bytes(desc0)
    if desc != desc0:
        fixes.append(f"설명이 {len(desc0.encode('utf-8')):,}바이트 — 1,024바이트 안으로 줄여 올림")
    extra = sorted(set(meta) - sk.STD_KEYS)
    if extra:
        fixes.append(f"표준이 아닌 머리말 키 {', '.join(map(str, extra))} 는 빼고 올림")
    mdata = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
    keep_meta = {str(k): str(v) for k, v in mdata.items()
                 if str(k).startswith("agentstudio.") and not isinstance(v, (dict, list))
                 and k not in ("agentstudio.risk", "agentstudio.requires_tools", "agentstudio.approval_required",
                               "agentstudio.version", "agentstudio.project", "agentstudio.owner_group")}
    dropped = [str(k) for k in mdata if not str(k).startswith("agentstudio.")]
    if dropped:
        fixes.append(f"metadata 키 {', '.join(dropped[:5])} 는 플랫폼이 쓰지 않아 뺌")
    if meta.get("license"):
        keep_meta["agentstudio.license"] = str(meta["license"])[:200]
    at = meta.get("allowed-tools") or ""
    tools = [t for t in (at if isinstance(at, list) else re.split(r"[\s,]+", str(at))) if str(t).strip()]
    tools += [t.strip() for t in str(mdata.get("agentstudio.requires_tools") or "").split(",") if t.strip()]
    tools = list(dict.fromkeys(str(t).strip() for t in tools))[:20]
    scripts = [p for p in files if p != "SKILL.md" and p.lower().endswith(SCRIPT_SUFFIX)]
    risks = {t: tool_risk(t) for t in tools}
    if scripts:
        warnings.append(f"스크립트 {len(scripts)}개({', '.join(scripts[:3])}) — 글로만 올리고, 쓰려면 코드 실행 도구가 필요합니다")
    urls = sorted(set(sk.URL_RE.findall("\n".join(files.values()))))[:20]
    declared = str(mdata.get("agentstudio.risk") or "")
    risk = declared if declared in sk.RISKS else max_risk(list(risks.values()))
    if urls and risk == "read" and any(r == "external" for r in risks.values()):
        risk = "external"
    secrets_ = secret_hits(files)
    if secrets_:
        errors.append("비밀 값이 있어 올리지 않습니다 — 원본에서 지우고 연결(UC connection) · 시크릿으로 옮긴 뒤 다시 가져오세요")
    for p, content in files.items():
        if any(rx.search(content) for rx in sk.INJECTION_PATTERNS):
            warnings.append(f"{p} 에 지시 무시를 유도하는 문구가 있습니다 — 내용을 확인하세요")
            break
    dupe = None
    best = 0.0
    for e in existing:
        s = similarity(name, desc, e.get("name") or "", e.get("description") or "")
        if s > best:
            best, dupe = s, e
    dupe_out = None
    if dupe and best >= 0.55:
        kind = "표준" if dupe.get("kind") == "standard" else "과제"
        dupe_out = {"name": dupe.get("name"), "title": dupe.get("title") or dupe.get("name"), "ref": dupe.get("ref"),
                    "kind": dupe.get("kind"), "pct": int(round(best * 100)),
                    "text": f"{kind} \"{dupe.get('title') or dupe.get('name')}\" 와 {int(round(best * 100))}% 비슷 — 그대로 쓰는 편이 나을 수 있음"}
    name_taken = bool(taken and name in taken)
    aux = {p: c for p, c in files.items() if p != "SKILL.md"}
    composed = None
    if len(body) > 60000:
        errors.append(f"본문이 {len(body):,}자 — 60,000자 이하로 줄이고 상세는 딸린 파일로")
    if not errors:
        f = sk.SkillFields(name=name, description=desc, body=body.strip() or "-", risk=risk, requires_tools=tools,
                           files=aux, extra_metadata=keep_meta)
        r = sk.validate_skill(name, sk._files_from(f))
        errors += [f"딸린 파일이 {len(aux)}개 — {sk.MAX_FILES}개 이하만 올립니다 (필요한 파일만 골라 zip 으로)"
                   if i["code"] == "TOO_MANY_FILES" else i["message"] for i in r["errors"]]
        warnings += [i["message"] for i in r["warnings"] if i["code"] not in ("METADATA_FOREIGN_KEY",)]
        composed = {"name": name, "description": desc, "body": body.strip(), "risk": risk, "requires_tools": tools,
                    "files": aux, "extra_metadata": keep_meta}
    verdict = "blocked" if errors else ("fixed" if fixes or risk != "read" or dupe_out or name_taken or
                                        any("지시 무시" in w for w in warnings) else "pass")
    risk_word = {"read": "조회", "write": "쓰기", "external": "외부 전송"}
    return {"dir": item.get("dir"), "name": name, "original_name": raw_name or item.get("folder"), "description": desc,
            "files_n": len(files), "skipped": item.get("skipped") or [], "tools": [{"name": t, "risk": r, "risk_label": risk_word[r]}
                                                                               for t, r in risks.items()],
            "risk": risk, "risk_label": risk_word[risk],
            "approval": None if risk == "read" else "쓰기 · 외부 전송 — 부를 때 확인 카드, 공개 · 게시 때 과제 오너 승인",
            "fixes": fixes, "secrets": secrets_, "urls": urls, "dupe": dupe_out, "name_taken": name_taken,
            "warnings": warnings, "errors": errors, "verdict": verdict, "verdict_label": VERDICT_LABEL[verdict],
            "composed": composed}


# ═══════════════════════════════════════════════════════════════════════════════
# API — 찾기 → 검사 → 올리기
# ═══════════════════════════════════════════════════════════════════════════════
_SCANS: dict[str, dict] = {}  # 캐시만(영구 저장 X) — 30분 · 20개
SCAN_TTL = 1800


def _keep_scan(by: str, label: str, items: list[dict]) -> str:
    now = time.time()
    for k in [k for k, v in _SCANS.items() if now - v["at"] > SCAN_TTL] + sorted(_SCANS, key=lambda k: _SCANS[k]["at"])[:-19]:
        _SCANS.pop(k, None)
    sid = secrets.token_hex(8)
    _SCANS[sid] = {"by": by, "at": now, "label": label, "items": items}
    return sid


def _scan(sid: str, x: Ctx) -> dict:
    s = _SCANS.get(sid)
    if not s or time.time() - s["at"] > SCAN_TTL:
        raise Problem(410, "SCAN_EXPIRED", "찾은 결과가 만료됐습니다 — 다시 찾기를 누르세요")
    if s["by"] != x.email:
        raise forbidden()
    return s


class ScanIn(BaseModel):
    source: str = "git"  # git | zip | md | workspace
    url: str | None = Field(default=None, max_length=500)  # git 저장소 · .zip · SKILL.md 주소
    branch: str = Field(default="main", max_length=100)
    path: str = Field(default="", max_length=300)  # git: 찾을 폴더 · workspace: 워크스페이스 폴더
    zip_b64: str | None = Field(default=None, repr=False)
    md: str | None = Field(default=None, max_length=200_000)  # 붙여 넣은 SKILL.md
    filename: str | None = None


def _workspace_files(token: str | None, root: str) -> dict[str, bytes]:
    """워크스페이스 폴더(내 권한) — SKILL.md 가 있는 폴더의 파일만 내보내기. 깊이 6 · 2,000개까지."""
    if not root.startswith("/"):
        raise Problem(400, "INVALID_PATH", "/Workspace/… 또는 /Users/… 로 시작하는 경로를 넣으세요")
    root = root.removeprefix("/Workspace").rstrip("/") or "/"
    seen: list[dict] = []
    stack = [(root, 0)]
    while stack and len(seen) < 2000:
        p, depth = stack.pop()
        try:
            d = sk.DBX.do(token, "GET", "/api/2.0/workspace/list", query={"path": p})
        except Exception as e:  # noqa: BLE001
            if p == root:
                raise Problem(404 if "not exist" in str(e).lower() else 403, "WORKSPACE_PATH",
                              "워크스페이스 폴더를 읽지 못했습니다 — 경로 · 내 권한을 확인하세요", str(e)[:200]) from e
            continue
        for o in (d or {}).get("objects") or []:
            if o.get("object_type") in ("DIRECTORY", "REPO") and depth < 6:
                stack.append((o["path"], depth + 1))
            elif o.get("object_type") == "FILE":
                seen.append(o)
    skill_dirs = {o["path"].rsplit("/", 1)[0] for o in seen if o["path"].rsplit("/", 1)[-1].lower() == "skill.md"}
    out: dict[str, bytes] = {}
    for o in seen:
        if not any(o["path"] == d or o["path"].startswith(d + "/") for d in skill_dirs):
            continue
        if (o.get("size") or 0) > sk.MAX_FILE_BYTES:
            out[o["path"][len(root):].lstrip("/")] = b"\0" * (sk.MAX_FILE_BYTES + 1)
            continue
        try:
            e = sk.DBX.do(token, "GET", "/api/2.0/workspace/export", query={"path": o["path"], "format": "AUTO"})
            out[o["path"][len(root):].lstrip("/")] = base64.b64decode((e or {}).get("content") or "")
        except Exception:  # noqa: BLE001
            continue
    return out


@router.post("/import/scan", operation_id="skills_import_scan")
async def import_scan(body: ScanIn, x: Ctx = Depends(ctx)):
    """SKILL.md 폴더 찾기 — 이름 · 설명 · 딸린 파일만 읽고 아직 아무것도 올리지 않음."""
    sub = body.path.strip()
    if body.source == "git":
        if not body.url:
            raise Problem(400, "URL_REQUIRED", "저장소 주소를 넣으세요")
        arch = archive_url(body.url, body.branch)
        sub = sub or subdir_from_url(body.url)
        files = read_zip(await asyncio.to_thread(_download, arch))
        label = body.url.strip().removeprefix("https://") + (f" › {sub}" if sub else "")
    elif body.source == "zip":
        try:
            raw = base64.b64decode(body.zip_b64 or "", validate=False)
        except Exception as e:  # noqa: BLE001
            raise Problem(400, "BAD_ZIP", "zip 파일을 읽지 못했습니다") from e
        if not raw:
            raise Problem(400, "ZIP_REQUIRED", "zip 파일을 고르세요")
        if len(raw) > MAX_ARCHIVE:
            raise Problem(413, "ARCHIVE_TOO_BIG", "30MB 를 넘습니다")
        files = read_zip(raw)
        label = body.filename or "zip 파일"
    elif body.source == "md":
        text_ = body.md
        if not text_ and body.url:
            u = urlparse(body.url)
            if u.scheme != "https":
                raise Problem(400, "INVALID_URL", "https:// 주소만")
            text_ = (await asyncio.to_thread(_download, body.url, 2 * 1024 * 1024)).decode("utf-8", "replace")
        if not (text_ or "").strip():
            raise Problem(400, "MD_REQUIRED", "SKILL.md 내용을 붙여 넣거나 주소를 넣으세요")
        fm, _ = sk.split_frontmatter(text_)
        nm = ""
        if fm:
            try:
                nm = str((yaml.safe_load(fm) or {}).get("name") or "")
            except Exception:  # noqa: BLE001
                nm = ""
        folder = slugify(nm or "imported-skill")
        files = {f"{folder}/SKILL.md": text_.encode("utf-8")}
        label = body.url.removeprefix("https://") if body.url else "붙여 넣은 SKILL.md"
    elif body.source == "workspace":
        files = await asyncio.to_thread(_workspace_files, x.caller.user_token, body.path.strip())
        sub = ""
        label = body.path.strip()
    else:
        raise Problem(400, "INVALID_SOURCE", "가져올 곳은 git · zip · md · workspace 중 하나")
    items, notes = find_skills(files, sub, strip=body.source in ("git", "zip"))
    if not items:
        raise Problem(404, "NO_SKILLS", "SKILL.md 폴더를 찾지 못했습니다",
                      "폴더마다 SKILL.md 가 있어야 합니다 — 찾을 폴더 · 가지를 확인하세요")
    sid = _keep_scan(x.email, label, items)
    return {"scan_id": sid, "source": body.source, "label": label, "notes": notes, "total": len(items),
            "items": [{"dir": i["dir"], "folder": i["folder"], "files_n": len(i["files"]), "skipped": i["skipped"],
                       **_peek(i)} for i in items]}


def _peek(i: dict) -> dict:
    fm, body = sk.split_frontmatter(i["files"].get("SKILL.md") or "")
    meta: dict = {}
    if fm:
        try:
            meta = yaml.safe_load(fm) or {}
        except Exception:  # noqa: BLE001
            meta = {}
    at = meta.get("allowed-tools") if isinstance(meta, dict) else None
    return {"name": str((meta or {}).get("name") or i["folder"]), "description": " ".join(str((meta or {}).get("description") or "").split())[:300],
            "tools": [str(t) for t in (at if isinstance(at, list) else re.split(r"[\s,]+", str(at or ""))) if str(t).strip()][:10]}


async def _existing(x: Ctx, project: dict | None) -> tuple[list[dict], set[str]]:
    from backend.modules.skill_hub import std_meta, title_of

    ex = [{"name": n, "title": title_of(n, m["body"]), "description": m["description"], "kind": "standard",
           "ref": f"{get_state().settings.catalog}.{get_state().settings.platform_schema}.{n}"} for n, m in std_meta().items()]
    taken: set[str] = set()
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(sk.T_SKILLS.c.name, sk.T_SKILLS.c.description, sk.T_SKILLS.c.uc_name,
                                                     sk.T_SKILLS.c.project_id, sk.T_SKILLS.c.status))).all())
        pmap = {p["id"]: p for p in await repo.list_projects(conn)}
    for r in rows_:
        p = pmap.get(r["project_id"])
        if p and not (x.is_admin or project_roles(x, p)):
            continue
        if project and r["project_id"] == project["id"]:
            taken.add(r["name"])
        ex.append({"name": r["name"], "title": r["name"], "description": r["description"] or "", "kind": "project",
                   "ref": r["uc_name"], "project_key": p and p["key"]})
    if project is None:
        taken |= {n for n in std_meta()}
    return ex, taken


class CheckIn(BaseModel):
    scan_id: str
    dirs: list[str] = Field(default=[], max_length=MAX_SKILLS)  # 빈 = 전부
    project_key: str | None = None


@router.post("/import/check", operation_id="skills_import_check")
async def import_check(body: CheckIn, x: Ctx = Depends(ctx)):
    """고른 스킬 검사 — 형식 · 위험 도구 · 비밀 값 · 외부 주소 · 겹치는 스킬 (표준 스킬 '가져온 스킬 검사' 규칙)."""
    s = _scan(body.scan_id, x)
    async with get_state().engine.connect() as conn:
        p = await sk._project_for(conn, x, body.project_key)
    ex, taken = await _existing(x, p)
    picked = [i for i in s["items"] if not body.dirs or i["dir"] in body.dirs]
    res = [check_skill(i, ex, taken=taken) for i in picked]
    for r in res:
        r.pop("composed", None)
    return {"scan_id": body.scan_id, "items": res,
            "counts": {k: sum(1 for r in res if r["verdict"] == k) for k in VERDICT_LABEL},
            "rule": {"skill": "skill-import-check", "title": "가져온 스킬 검사",
                     "checks": ["형식", "위험 도구", "비밀 값", "외부 주소", "겹치는 스킬"]}}


class CommitIn(BaseModel):
    scan_id: str
    dirs: list[str] = Field(min_length=1, max_length=MAX_SKILLS)
    project_key: str | None = None  # None = 표준 초안 (플랫폼 관리자만)
    overwrite: list[str] = []  # 같은 이름이 있을 때 덮어쓸 폴더 (초안만 바뀜 — 게시본은 그대로)


@router.post("/import/commit", status_code=201, operation_id="skills_import_commit")
async def import_commit(body: CommitIn, x: Ctx = Depends(ctx)):
    """올리기 — 스킬마다 초안 + 버전 확정(검증 통과). 게시(UC Skills)는 기존 수명 단계(호출 시험 → 인증 → 게시) 그대로."""
    st = get_state()
    s = _scan(body.scan_id, x)
    async with st.engine.connect() as conn:
        p = await sk._project_for(conn, x, body.project_key)
    sk._require_editor(x, p)
    ex, taken = await _existing(x, p)
    out = []
    for i in [i for i in s["items"] if i["dir"] in body.dirs]:
        c = check_skill(i, ex, taken=taken)
        row: dict[str, Any] = {"dir": i["dir"], "name": c["name"], "risk": c["risk"], "risk_label": c["risk_label"],
                               "verdict": c["verdict"]}
        if c["verdict"] == "blocked" or not c["composed"]:
            out.append({**row, "status": "skipped", "reason": "; ".join(c["errors"][:2]) or "검사를 통과하지 못했습니다"})
            continue
        comp = c["composed"]
        origin = {"kind": "import", "source": s["label"], "dir": i["dir"], "fixes": c["fixes"][:5]}
        meta = comp["extra_metadata"] | {"agentstudio.source": f"{s['label']} › {i['dir']}"[:300]}
        try:
            if c["name_taken"]:
                if i["dir"] not in body.overwrite:
                    out.append({**row, "status": "skipped", "reason": "같은 이름의 스킬이 있습니다 — 덮어쓰기를 고르세요"})
                    continue
                async with st.engine.connect() as conn:
                    q = select(sk.T_SKILLS.c.id).where(sk.T_SKILLS.c.uc_name == sk._uc_name(p, comp["name"]))
                    sid = str((await conn.execute(q)).scalar())
                await sk.save_draft(sid, sk.DraftIn(description=comp["description"], body=comp["body"], risk=comp["risk"],
                                                    requires_tools=comp["requires_tools"], files=comp["files"],
                                                    origin=origin, extra_metadata=meta), x)
                status = "overwritten"
            else:
                made = await sk.create(sk.CreateIn(name=comp["name"], description=comp["description"], body=comp["body"],
                                                   risk=comp["risk"], requires_tools=comp["requires_tools"],
                                                   files=comp["files"], extra_metadata=meta, project_key=body.project_key,
                                                   origin=origin), x)
                sid = str(made["skill"]["id"])
                status = "created"
                taken.add(comp["name"])
            v = await sk.freeze_version(sid, x)
            out.append({**row, "status": status, "skill_id": sid, "version": (v.get("version") or {}).get("semver"),
                        "version_id": str((v.get("version") or {}).get("id")), "href": f"/skills/{sid}/overview",
                        "try_href": f"/skills/{sid}/try", "test_href": f"/skills/{sid}/test"})
        except Problem as e:
            out.append({**row, "status": "failed", "reason": e.title + (f" — {e.detail}" if e.detail else "")})
    done = [o for o in out if o["status"] in ("created", "overwritten")]
    return {"items": out, "done": len(done), "project_key": body.project_key,
            "next": "열기 · 바로 시험 · 호출 시험 → 인증 → 게시하면 UC Skills 에 올라가 다른 에이전트가 고를 수 있습니다"}


# ═══════════════════════════════════════════════════════════════════════════════
# 바로 시험 — 한 질문 · 스킬 켬/끔 나란히 (과제 모델 서비스, 내 권한)
# ═══════════════════════════════════════════════════════════════════════════════
class TryIn(BaseModel):
    skill_id: str | None = None
    standard: str | None = None
    md: str | None = Field(default=None, max_length=120_000)  # 저장 전 내용 (편집 중 SKILL.md)
    question: str = Field(min_length=1, max_length=2000)
    context: str = Field(default="", max_length=8000)  # 함께 넘길 입력 (직전 답 · 문서 일부)
    project_key: str | None = None
    compare: bool = True


LOAD_TOOL = {"type": "function", "function": {
    "name": "load_skill", "description": "Load the full instructions (SKILL.md) of an available skill by name.",
    "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}}
BASE_SYS = "You are a helpful assistant at a company. Answer in the user's language, concisely."


def try_messages(question: str, context: str = "") -> list[dict]:
    q = question.strip()
    return [{"role": "user", "content": (f"참고 입력:\n{context.strip()}\n\n{q}" if context.strip() else q)}]


def skill_system(name: str, description: str) -> str:
    return (BASE_SYS + "\n\nSkills available. When the request matches a skill's description, call load_skill with its "
            "name FIRST, then follow the loaded instructions. Do not call it otherwise.\n"
            f"- {name}: {description}")


def _text(r: dict) -> str:
    msg = ((r or {}).get("choices") or [{}])[0].get("message") or {}
    c = msg.get("content")
    if isinstance(c, list):
        c = "".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
    return c or ""


def _tool_calls(r: dict) -> list[dict]:
    return (((r or {}).get("choices") or [{}])[0].get("message") or {}).get("tool_calls") or []


async def _resolve_try(x: Ctx, b: TryIn) -> tuple[dict, dict | None]:
    """→ ({name, description, body, label, files[]}, 과제)."""
    st = get_state()
    if b.skill_id:
        async with st.engine.connect() as conn:
            s = await sk._get_skill(conn, b.skill_id)
            p = await sk._project_of(conn, s)
            vs = await sk._versions(conn, b.skill_id)
        if p is not None and not (x.is_admin or sk._roles(x, p)):
            raise forbidden("이 과제의 구성원만 시험합니다")
        d = s.get("draft") or {}
        if b.md:
            fm, body = sk.split_frontmatter(b.md)
            meta = sk.parse_skill_md(b.md)
            return {"name": s["name"], "description": meta["description"] or s["description"], "body": body.strip(),
                    "label": "편집 중 내용", "files": []}, p
        if d.get("body"):
            return {"name": s["name"], "description": d.get("description") or s["description"], "body": d["body"],
                    "label": f"저장한 초안 (마지막 버전 v{vs[0]['semver']})" if vs else "저장한 초안",
                    "files": sorted((d.get("files") or {}).keys())}, p
        if vs:
            md = vs[0]["content"]["files"]["SKILL.md"]
            meta = sk.parse_skill_md(md)
            return {"name": s["name"], "description": meta["description"], "body": meta["body"], "label": f"v{vs[0]['semver']}",
                    "files": sorted(k for k in vs[0]["content"]["files"] if k != "SKILL.md")}, p
        raise Problem(409, "NO_CONTENT", "시험할 내용이 없습니다 — 내용을 먼저 저장하세요")
    if b.standard:
        from backend.modules.skill_hub import std_meta

        m = std_meta().get(b.standard)
        if m is None:
            raise not_found("표준 스킬")
        return {"name": b.standard, "description": m["description"], "body": m["body"],
                "label": f"표준 v{m.get('version') or '—'}", "files": sorted(m["files"])}, None
    if b.md:
        meta = sk.parse_skill_md(b.md)
        _, body = sk.split_frontmatter(b.md)
        if not meta["name"] or not body.strip():
            raise Problem(400, "MD_INVALID", "SKILL.md 의 name · 본문이 필요합니다")
        return {"name": slugify(meta["name"]), "description": meta["description"], "body": body.strip(),
                "label": "가져오기 전 내용", "files": []}, None
    raise Problem(400, "SKILL_REQUIRED", "skill_id · standard · md 중 하나를 주세요")


async def _try_model(x: Ctx, p: dict | None) -> str:
    st = get_state()
    if p is None:
        return st.settings.default_model
    if not (x.is_admin or project_roles(x, p)):
        raise forbidden("그 과제의 구성원만 과제 모델로 시험합니다")
    async with st.engine.connect() as conn:
        res = [r["natural_key"] for r in await repo.project_resources(conn, p["id"]) if r["kind"] == "model_service"]
    llm = next((n for n in res if n.endswith(".llm")), None)
    return llm or (res[0] if res else f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.llm")


class Gateway:
    """Unity AI Gateway chat (OpenAI 모양) — 요청 사용자 권한. 시험이 바꿔 끼움."""

    def chat(self, caller, body: dict) -> dict:
        from platform_core.identity import user_client_from

        w = user_client_from(caller)
        return w.api_client.do("POST", "/ai-gateway/mlflow/v1/chat/completions", body=body)


GW = Gateway()


async def _chat(x: Ctx, body: dict) -> tuple[dict, int]:
    t0 = time.monotonic()
    try:
        r = await asyncio.to_thread(GW.chat, x.caller, body)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "PERMISSION" in msg.upper() or "403" in msg:
            raise Problem(403, "MODEL_FORBIDDEN", "이 모델 서비스를 부를 권한이 없습니다", msg[:300]) from e
        raise Problem(502, "MODEL_CALL_FAILED", "모델 호출에 실패했습니다", f"{type(e).__name__}: {msg[:300]}") from e
    return r, int((time.monotonic() - t0) * 1000)


async def run_with_skill(x: Ctx, model: str, skill: dict, msgs: list[dict]) -> dict:
    """스킬 켬 — 이름 · 설명만 보이고, 모델이 맞다고 보면 load_skill 로 본문을 불러 씀 (실제 붙였을 때와 같은 방식)."""
    base = [{"role": "system", "content": skill_system(skill["name"], skill["description"])}, *msgs]
    r1, ms1 = await _chat(x, {"model": model, "messages": base, "tools": [LOAD_TOOL], "max_tokens": 1500})
    calls = [c for c in _tool_calls(r1) if (c.get("function") or {}).get("name") == "load_skill"]
    usage = (r1.get("usage") or {}).get("total_tokens") or 0
    if not calls:
        return {"text": _text(r1), "loaded": False, "ms": ms1, "tokens": usage}
    files = ("\n\n(딸린 파일: " + ", ".join(skill["files"][:10]) + ")") if skill.get("files") else ""
    m2 = [*base, {"role": "assistant", "content": _text(r1) or None, "tool_calls": calls},
          *[{"role": "tool", "tool_call_id": c.get("id"), "content": skill["body"] + files} for c in calls]]
    r2, ms2 = await _chat(x, {"model": model, "messages": m2, "tools": [LOAD_TOOL], "max_tokens": 1500})
    return {"text": _text(r2), "loaded": True, "ms": ms1 + ms2, "tokens": usage + ((r2.get("usage") or {}).get("total_tokens") or 0)}


@router.post("/try", operation_id="skills_try")
async def skill_try(body: TryIn, x: Ctx = Depends(ctx)):
    """바로 시험 — 한 질문을 스킬 켬 · 끔으로 나란히 (과제 모델 서비스, 내 권한 · 기록은 Gateway 사용량)."""
    skill, p = await _resolve_try(x, body)
    if body.project_key and (p is None or p["key"] != body.project_key):
        async with get_state().engine.connect() as conn:
            p = await repo.get_project(conn, body.project_key)
        if p is None:
            raise not_found("과제")
    model = await _try_model(x, p)
    msgs = try_messages(body.question, body.context)
    jobs = [run_with_skill(x, model, skill, msgs)]
    if body.compare:
        async def without() -> dict:
            r, ms = await _chat(x, {"model": model, "messages": [{"role": "system", "content": BASE_SYS}, *msgs], "max_tokens": 1500})
            return {"text": _text(r), "ms": ms, "tokens": (r.get("usage") or {}).get("total_tokens") or 0}
        jobs.append(without())
    res = await asyncio.gather(*jobs)
    return {"skill": {"name": skill["name"], "label": skill["label"]}, "model": model,
            "project_key": p["key"] if p else None, "question": body.question,
            "with_skill": res[0], "without_skill": res[1] if body.compare else None,
            "note": "스킬 켬 = 이름 · 설명만 보이고 맞으면 불러 씀 (붙였을 때와 같은 방식) · 끔 = 같은 모델 · 같은 질문"}


# ═══════════════════════════════════════════════════════════════════════════════
# 사용 지표 — 트랙 F 대시보드 계약에서 읽기 (tools.agent_metrics)
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/metrics", operation_id="skills_metrics")
async def skill_metrics(skill_id: str | None = None, standard: str | None = None, days: int = 30, x: Ctx = Depends(ctx)):
    """붙인 에이전트들의 대화 · 사용자 · 만족도 (원천 = 현황 대시보드 뷰). 없으면 ready=false · '집계 준비 중'."""
    from backend.modules import tools

    st = get_state()
    async with st.engine.connect() as conn:
        if skill_id:
            s = await sk._get_skill(conn, skill_id)
            p = await sk._project_of(conn, s)
            if p is not None and not (x.is_admin or sk._roles(x, p)):
                raise forbidden("이 과제의 구성원만 볼 수 있습니다")
            ref = s["uc_name"]
        elif standard:
            ref = f"{st.settings.catalog}.{st.settings.platform_schema}.{standard}"
        else:
            raise Problem(400, "SKILL_REQUIRED", "skill_id 또는 standard")
        usage = await sk.skill_usage(conn, ref)
        amap = {str(a["id"]): a for a in await repo.list_agents(conn)}
    agents = [{"name": (amap.get(str(u["agent_id"])) or {}).get("name"),
               "project_key": (amap.get(str(u["agent_id"])) or {}).get("project_key")} for u in usage]
    visible = [a for a in agents if a["project_key"]]
    m = await tools.agent_metrics(x, visible, days=days)
    return {"ref": ref, **m}
