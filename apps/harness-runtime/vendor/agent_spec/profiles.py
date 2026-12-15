"""Standard harness profiles (plan 4.4) — the single source for values, override keys and UI ranges.

``validate_spec`` uses this for R15 (override keys must exist in the chosen profile and stay in range), and
the harness compiler uses it to resolve the effective settings, so the form, validation and runtime agree.
Fields marked ``phase: 2`` are shown in the UI with a "2차" badge and cannot be enabled yet.
"""

from __future__ import annotations

from typing import Any

FIELDS: list[dict[str, Any]] = [
    # loop
    {"key": "max_steps", "label": "최대 단계", "type": "int", "min": 5, "max": 60, "step": 1, "unit": "단계", "group": "loop"},
    {"key": "model_call_limit", "label": "모델 호출 한도", "type": "int", "min": 2, "max": 40, "step": 1, "unit": "회", "group": "loop"},
    {"key": "tool_call_limit", "label": "도구 호출 한도", "type": "int", "min": 1, "max": 20, "step": 1, "unit": "회", "group": "loop"},
    {"key": "poll_call_limit", "label": "결과 확인 호출 한도", "type": "int", "min": 0, "max": 20, "step": 1, "unit": "회", "group": "loop"},
    {"key": "repeat_detection", "label": "반복 감지", "type": "int", "min": 2, "max": 5, "step": 1, "unit": "회", "group": "loop"},
    # retries · timeouts
    {"key": "retry", "label": "재시도", "type": "int", "min": 0, "max": 5, "step": 1, "unit": "회", "group": "retry"},
    {"key": "request_timeout_s", "label": "응답 시간 제한", "type": "int", "min": 30, "max": 110, "step": 5, "unit": "초", "group": "retry"},
    # context
    {"key": "max_skills_listed", "label": "목록에 올릴 스킬 수", "type": "int", "min": 1, "max": 20, "step": 1, "unit": "개", "group": "context"},
    # human approval
    {"key": "hitl_policy", "label": "사람 승인", "type": "enum", "options": ["risky_tools", "all_tools", "none"],
     "group": "hitl", "help": "risky_tools = 쓰기 · 외부 도구 앞에서 멈춤 (R06)"},
    {"key": "hitl_expires_min", "label": "승인 대기 만료", "type": "int", "min": 5, "max": 1440, "step": 5, "unit": "분", "group": "hitl"},
    # memory
    {"key": "session_memory", "label": "대화 이어 가기", "type": "bool", "group": "memory"},
    {"key": "long_term_memory", "label": "장기 기억", "type": "enum", "options": ["off", "per_user"], "group": "memory", "phase": 2},
    # sub-agents · background
    {"key": "subagents", "label": "하위 에이전트", "type": "bool", "group": "subagents", "phase": 2},
    {"key": "background", "label": "백그라운드 실행", "type": "bool", "group": "server", "phase": 2},
]

FIELD_BY_KEY = {f["key"]: f for f in FIELDS}

_COMMON = {"retry": 3, "request_timeout_s": 100, "max_skills_listed": 10, "hitl_policy": "risky_tools",
           "hitl_expires_min": 60, "session_memory": True, "long_term_memory": "off", "subagents": False,
           "background": False}

PROFILES: dict[str, dict[str, Any]] = {
    # Genie One answers by polling (genie_ask → genie_poll_response × n), so the read-only profile needs more model
    # calls than plan 4.4's starting value 6 (measured in the slice: 5–8 polls)
    "readonly@1": {**_COMMON, "max_steps": 25, "model_call_limit": 14, "tool_call_limit": 5, "poll_call_limit": 10,
                   "repeat_detection": 3},
    "action@1": {**_COMMON, "max_steps": 25, "model_call_limit": 14, "tool_call_limit": 5, "poll_call_limit": 10,
                 "repeat_detection": 3, "hitl_expires_min": 60},
    "external@1": {**_COMMON, "max_steps": 12, "model_call_limit": 8, "tool_call_limit": 3, "poll_call_limit": 6,
                   "repeat_detection": 2, "retry": 2, "request_timeout_s": 60, "max_skills_listed": 5,
                   "hitl_policy": "all_tools", "hitl_expires_min": 30, "session_memory": True},
}

LABELS = {"readonly@1": ("조회형", "읽기 도구만 · 위험 도구 앞 사람 승인"),
          "action@1": ("행동형", "쓰기 도구 앞 사람 승인 · 승인 60분 만료"),
          "external@1": ("대외 서비스형", "짧은 한도 · 모든 도구 승인 · 최고 가드레일")}


def check_overrides(profile: str, overrides: dict[str, Any]) -> list[str]:
    """R15 problems (empty list = ok)."""
    if profile not in PROFILES:
        return [f"R15 알 수 없는 하네스 프로필 {profile}"]
    out = []
    for k, v in overrides.items():
        f = FIELD_BY_KEY.get(k)
        if f is None or k not in PROFILES[profile]:
            out.append(f"R15 하네스 덮어쓰기 키 '{k}' 는 프로필 {profile} 에 없습니다")
            continue
        if f.get("phase") == 2 and v not in (False, "off", None):
            out.append(f"R15 '{k}' 는 2차 기능이라 켤 수 없습니다")
        elif f["type"] == "int":
            if not isinstance(v, int) or isinstance(v, bool) or not (f["min"] <= v <= f["max"]):
                out.append(f"R15 '{k}' 는 {f['min']}~{f['max']} 정수여야 합니다")
        elif f["type"] == "bool" and not isinstance(v, bool):
            out.append(f"R15 '{k}' 는 true/false 여야 합니다")
        elif f["type"] == "enum" and v not in f["options"]:
            out.append(f"R15 '{k}' 는 {f['options']} 중 하나여야 합니다")
    return out


def resolve(profile: str, overrides: dict[str, Any]) -> dict[str, Any]:
    problems = check_overrides(profile, overrides)
    if problems:
        raise ValueError("; ".join(problems))
    out = dict(PROFILES[profile])
    out.update(overrides)
    out["profile"] = profile
    return out
