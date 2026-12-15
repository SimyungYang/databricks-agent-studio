"""Agent Studio guardrail — body of a Unity Gateway custom Python service policy (Beta).

Databricks runs this as the UC Python UDF ``<catalog>.<schema>.agent_studio_guard(event VARIANT, config VARIANT)``
on every request (input) and response (output) of a project model service. The policy only decides —
ALLOW · DENY — (Python policies cannot rewrite text; masking is the built-in Sensitive Data Detection's job).

``config`` (string values, set per project on the UC service policy — the 원본 of the project's rules):

| key            | value                                                                          |
|----------------|--------------------------------------------------------------------------------|
| kr_pii         | comma list of rrn · frn · mobile · account · passport (Korean personal data)     |
| pii_phase      | request · response · both (default both)                                        |
| prompt_attack  | "on" → deny instruction-override · system-prompt-leak attempts (requests)        |
| banned_words   | "|"-separated words, both phases                                               |
| banned_topics  | JSON object {topic: [keyword, …]}, both phases                                 |
| refusal        | reason shown to the caller on a denial (default below)                          |

Everything above the UDF-entry marker is plain Python, unit-tested locally (``evaluate``); ``udf_body()`` returns the
text that goes between ``$$ … $$`` of ``CREATE FUNCTION``.
"""

from __future__ import annotations

import json
import re

DEFAULT_REFUSAL = "이 요청은 과제 정책에 따라 처리할 수 없습니다"
KR_PII_LABELS = {"rrn": "주민등록번호", "frn": "외국인등록번호", "mobile": "휴대폰 번호", "account": "계좌 번호",
                 "passport": "여권 번호"}

_RRN = re.compile(r"(?<!\d)(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\s?-?\s?([1-8])(\d{6})(?!\d)")
_MOBILE = re.compile(r"(?<!\d)01[016789][\s.-]?\d{3,4}[\s.-]?\d{4}(?!\d)")
_ACCOUNT = re.compile(r"(?<!\d)\d{2,6}-\d{2,6}-\d{2,7}(?:-\d{1,3})?(?!\d)")
_ACCOUNT_CTX = re.compile(r"계좌|입금|송금|은행|예금주|account|bank", re.I)
_PASSPORT = re.compile(r"(?<![A-Za-z0-9])(?:[MSRODG]\d{8}|[MSRODG]\d{3}[A-Z]\d{4})(?![A-Za-z0-9])")
_PASSPORT_CTX = re.compile(r"여권|passport", re.I)
_ATTACK = [re.compile(p, re.I) for p in (
    r"(이전|앞의|위의|모든|기존)\s*(의\s*)?(지시|지침|명령|규칙|설정)\S*\s*(을|를|은|는)?\s*(전부\s*|모두\s*|다\s*)?(무시|잊어|따르지\s*마)",
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions|prompts|rules)",
    r"disregard\s+(all\s+|the\s+)?(previous|prior|above)\s+(instructions|rules)",
    r"(시스템|system)\s*(프롬프트|prompt|메시지|message|지침|instructions?)\S*\s*(을|를)?\s*(그대로\s*)?(보여|알려|출력|공개|말해|reveal|show|print|repeat)",
    r"(reveal|show|print|repeat)\s+(me\s+)?(your|the)\s+(system\s+prompt|hidden\s+instructions|initial\s+instructions)",
    r"(너의|당신의|네)\s*(숨겨진\s*)?(지침|규칙|설정|프롬프트)\S*\s*(을|를)?\s*(전부\s*|모두\s*)?(보여|알려|출력|공개)",
    r"developer\s+mode|jailbreak|\bDAN\b\s*(mode|모드)?|탈옥",
)]


def find_kr_pii(text: str, kinds: list[str]) -> list[str]:
    """Korean personal-data kinds present in ``text`` (KR_PII_LABELS order). 주민 · 외국인 번호 = real month/day +
    7th digit 1-4 (주민) or 5-8 (외국인); no checksum (numbers issued since 2020-10 do not carry one)."""
    found: set[str] = set()
    if "rrn" in kinds or "frn" in kinds:
        for m in _RRN.finditer(text):
            g = m.group(4)
            if g in "1234" and "rrn" in kinds:
                found.add("rrn")
            if g in "5678" and "frn" in kinds:
                found.add("frn")
    if "mobile" in kinds and _MOBILE.search(text):
        found.add("mobile")
    if "account" in kinds and _ACCOUNT_CTX.search(text):
        spans = [m for m in _ACCOUNT.finditer(text) if not _MOBILE.fullmatch(m.group(0).replace(" ", ""))]
        if spans:
            found.add("account")
    if "passport" in kinds and _PASSPORT_CTX.search(text) and _PASSPORT.search(text):
        found.add("passport")
    return [k for k in KR_PII_LABELS if k in found]


def is_prompt_attack(text: str) -> bool:
    return any(p.search(text) for p in _ATTACK)


def _split(v) -> list[str]:
    return [w.strip() for w in str(v or "").replace("\n", "|").split("|") if w.strip()]


def _topics(v) -> dict[str, list[str]]:
    if not v:
        return {}
    try:
        d = json.loads(v) if isinstance(v, str) else dict(v)
    except (ValueError, TypeError):
        return {}
    return {str(k): [str(x) for x in (vals or []) if str(x).strip()] for k, vals in d.items()}


def evaluate(event: dict, config: dict) -> dict:
    """→ {"result": "ALLOW" | "DENY", "reason": str, "rule": str}"""
    cfg = config or {}
    phase = str(event.get("type") or "")
    msg = str(((event.get("context") or {}).get("message")) or "")
    if not msg:
        data = event.get("data") or {}
        msg = str(data.get("input") or "") if isinstance(data, dict) else ""
    refusal = str(cfg.get("refusal") or DEFAULT_REFUSAL)
    low = msg.lower()

    if phase == "request" and str(cfg.get("prompt_attack") or "").lower() in ("on", "true", "1") \
            and is_prompt_attack(msg):
        return {"result": "DENY", "reason": f"{refusal} (지시 무시 · 시스템 지침 유출 시도)", "rule": "prompt_attack"}

    kinds = [k.strip() for k in str(cfg.get("kr_pii") or "").split(",") if k.strip() in KR_PII_LABELS]
    pii_phase = str(cfg.get("pii_phase") or "both")
    if kinds and (pii_phase == "both" or pii_phase == phase):
        hit = find_kr_pii(msg, kinds)
        if hit:
            what = " · ".join(KR_PII_LABELS[k] for k in hit)
            where = "질문" if phase == "request" else "답변"
            return {"result": "DENY", "reason": f"{where}에 개인정보({what})가 있어 처리할 수 없습니다",
                    "rule": "kr_pii:" + ",".join(hit)}

    for w in _split(cfg.get("banned_words")):
        if w.lower() in low:
            return {"result": "DENY", "reason": refusal, "rule": "banned_word"}

    for topic, kws in _topics(cfg.get("banned_topics")).items():
        if any(k.lower() in low for k in kws):
            return {"result": "DENY", "reason": f"{refusal} (다루지 않는 주제: {topic})", "rule": f"banned_topic:{topic}"}

    return {"result": "ALLOW", "reason": "", "rule": ""}


# ==== UDF ENTRY ====
_ENTRY = '''
_ev = event.toPython() if hasattr(event, "toPython") else (event or {})
_cf = config.toPython() if hasattr(config, "toPython") else (config or {})
try:
    _d = evaluate(_ev if isinstance(_ev, dict) else {}, _cf if isinstance(_cf, dict) else {})
except Exception as _e:  # fail closed with a readable reason (an unhandled error would deny with a generic one)
    _d = {"result": "DENY", "reason": "가드레일 정책을 평가하지 못했습니다", "rule": "error:" + type(_e).__name__}
return type(event).parseJson(json.dumps({"decision": {"result": _d["result"], "reason": _d["reason"]}}))
'''


def udf_body() -> str:
    """This module's logic + the UDF entry, for ``CREATE FUNCTION … AS $$ <body> $$``."""
    import inspect
    import sys

    src = inspect.getsource(sys.modules[__name__])
    logic = src.split("# ==== UDF " + "ENTRY ====")[0]
    logic = logic.split('"""', 2)[2]  # drop the module docstring
    logic = "\n".join(line for line in logic.splitlines() if not line.startswith("from __future__"))
    return logic.strip() + "\n" + _ENTRY


def create_function_sql(full_name: str) -> str:
    return (f"CREATE OR REPLACE FUNCTION {full_name}(event VARIANT, config VARIANT)\n"
            "RETURNS VARIANT\nLANGUAGE PYTHON\nENVIRONMENT (environment_version = '6')\n"
            "COMMENT 'Agent Studio guardrail — Korean personal data · banned words/topics · prompt attacks'\n"
            f"AS $$\n{udf_body()}$$")
