"""Harness profile versions kept as YAML files on a UC volume (admin console › 하네스 프로필).

The built-in profiles (``profiles.PROFILES``: readonly@1 · action@1 · external@1) stay code constants so validation
works with an empty volume. Admin-made versions live at ``<base>/<id>/v0001.yaml`` and are added to the same
registry with :func:`register`, so ``check_overrides`` (R15) and ``resolve`` treat them like the built-ins:

- the shell registers them at start and after every write (validation · forms)
- the ``agent_publish`` Job registers them before compiling (the resolved values are frozen into the placement
  plan — the runtime never reads profiles)

A Spec pins a version (``harness.profile = "<id>@<n>"``), so a new version changes nothing until an agent is
re-published with it (변경 영향 = agents on older versions).

Only keys the harness actually enforces are editable (:data:`EDITABLE`); the rest keep the built-in defaults.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

import yaml

from agent_spec import profiles as P

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
REF_RE = re.compile(r"^([a-z][a-z0-9-]{1,30})@([1-9][0-9]{0,3})$")

# key → what enforces it (harness/runner.py · approvals). Not listed = no enforcement code → not editable.
EDITABLE: dict[str, str] = {
    "max_steps": "실행 단계 예산(LangGraph recursion limit)",
    "model_call_limit": "모델 호출 한도 미들웨어(초과 시 답을 마침)",
    "tool_call_limit": "도구별 호출 한도 미들웨어",
    "poll_call_limit": "결과 확인 도구(…_poll_response) 호출 한도",
    "hitl_policy": "사람 승인 미들웨어(risky_tools = 쓰기 · 외부 도구, all_tools = 모든 도구)",
    "hitl_expires_min": "승인 대기 만료 표시(작업함 상태)",
    "max_skills_listed": "지시문에 올리는 고정 스킬 수",
}


def split_ref(ref: str) -> tuple[str, int]:
    m = REF_RE.match(ref or "")
    if not m:
        raise ValueError(f"프로필 참조 형식은 <id>@<버전> 입니다: {ref!r}")
    return m.group(1), int(m.group(2))


def version_path(base: str, pid: str, version: int) -> str:
    return f"{base.rstrip('/')}/{pid}/v{int(version):04d}.yaml"


def check_values(values: dict[str, Any]) -> list[str]:
    """Range · type problems of a full value set (same rules as R15 overrides)."""
    out = []
    for k, v in values.items():
        f = P.FIELD_BY_KEY.get(k)
        if f is None:
            out.append(f"알 수 없는 키 '{k}'")
        elif f.get("phase") == 2 and v not in (False, "off", None):
            out.append(f"'{k}' 는 2차 기능이라 켤 수 없습니다")
        elif f["type"] == "int" and (not isinstance(v, int) or isinstance(v, bool) or not (f["min"] <= v <= f["max"])):
            out.append(f"'{k}' 는 {f['min']}~{f['max']} 정수여야 합니다")
        elif f["type"] == "bool" and not isinstance(v, bool):
            out.append(f"'{k}' 는 true/false 여야 합니다")
        elif f["type"] == "enum" and v not in f["options"]:
            out.append(f"'{k}' 는 {f['options']} 중 하나여야 합니다")
    return out


def build(pid: str, version: int, *, label: str, description: str = "", base_values: dict[str, Any],
          changes: dict[str, Any] | None = None, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """New version document: ``base_values`` (a previous version or a built-in) + editable ``changes`` only."""
    if not ID_RE.match(pid):
        raise ValueError("프로필 ID 는 영문 소문자 · 숫자 · 하이픈 2~31자입니다")
    changes = dict(changes or {})
    locked = sorted(k for k in changes if k not in EDITABLE)
    if locked:
        raise ValueError("하네스가 강제하지 않는 키는 바꿀 수 없습니다: " + ", ".join(locked))
    values = {**P._COMMON, **{k: v for k, v in base_values.items() if k in P.FIELD_BY_KEY}, **changes}
    problems = check_values(values)
    if problems:
        raise ValueError("; ".join(problems))
    return {"id": pid, "version": int(version), "ref": f"{pid}@{int(version)}", "label": label,
            "description": description, "values": values, "version_meta": dict(meta or {})}


def dump(doc: dict[str, Any]) -> str:
    head = f"# 하네스 프로필 {doc['ref']} — Agent Studio 관리 콘솔에서 만든 버전 파일 (수정 대신 새 버전을 만듭니다)\n"
    return head + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


def parse(text: str) -> dict[str, Any]:
    doc = yaml.safe_load(text) or {}
    pid, version = doc.get("id", ""), doc.get("version")
    if not ID_RE.match(str(pid)) or not isinstance(version, int) or doc.get("ref") != f"{pid}@{version}":
        raise ValueError("프로필 파일의 id · version · ref 가 맞지 않습니다")
    problems = check_values(doc.get("values") or {})
    if problems:
        raise ValueError("; ".join(problems))
    return doc


def builtin_docs() -> list[dict[str, Any]]:
    """The code-constant profiles as version documents (seed files · list view)."""
    out = []
    for ref, vals in P.PROFILES.items():
        if ref not in _BUILTIN:
            continue
        pid, n = split_ref(ref)
        out.append({"id": pid, "version": n, "ref": ref, "label": P.LABELS[ref][0], "description": P.LABELS[ref][1],
                    "values": dict(vals), "version_meta": {"created_by": "system", "note": "기본 프로필"}})
    return out


_BUILTIN = frozenset(P.PROFILES)  # captured at import: the code constants


def register(doc: dict[str, Any]) -> bool:
    """Add one version to the registry. Built-in refs are never replaced (constants win). True = added/updated."""
    ref = doc["ref"]
    if ref in _BUILTIN:
        return False
    P.PROFILES[ref] = {**P._COMMON, **doc["values"]}
    P.LABELS[ref] = (doc.get("label") or ref, doc.get("description") or "")
    return True


def register_texts(texts: Iterable[str]) -> list[str]:
    """Parse + register many files; unreadable files are skipped (returned refs = registered)."""
    done = []
    for t in texts:
        try:
            d = parse(t)
        except (ValueError, yaml.YAMLError):
            continue
        if register(d):
            done.append(d["ref"])
    return done


def load_volume(w, base: str) -> list[str]:
    """Read every ``<base>/<id>/v*.yaml`` with a WorkspaceClient (Files API) and register them."""
    texts = []
    try:
        dirs = [e.path for e in w.files.list_directory_contents(base) if e.is_directory]
    except Exception:  # noqa: BLE001 — no folder yet → built-ins only
        return []
    for d in dirs:
        for e in w.files.list_directory_contents(d):
            if not e.is_directory and e.path.endswith(".yaml"):
                texts.append(w.files.download(e.path).contents.read().decode("utf-8"))
    return register_texts(texts)
