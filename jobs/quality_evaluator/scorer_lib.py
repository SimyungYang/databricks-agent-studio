"""Scorer config (JSON from the shell) → MLflow scorer objects. Shared by quality_evaluator · quality_monitor_register.

Config shape (one per scorer)::

    {"name": "safety", "kind": "builtin", "builtin": "Safety"}
    {"name": "confirmed_only", "kind": "guidelines", "guidelines": ["…"]}
    {"name": "cause", "kind": "judge", "instructions": "… {{ outputs }} …", "value_type": "bool"}
    {"name": "short", "kind": "code", "template": "response_length", "params": {"max_length": 1500}}

Every object is a native MLflow scorer (built-in judge · make_judge · built-in deterministic check · @scorer).

판정 이유 언어 (T190F2): 판정 지시를 쓸 수 있는 판정기(말로 규칙 · 맞춤 판정기)는 지시 끝에 "판정 이유는 한국어로"를
붙인다 (표시 때 번역하지 않음). 말로 규칙(guidelines)은 MLflow Guidelines 와 같은 판정 지시로 ``make_judge`` 를 만든다 —
Guidelines 기본 판정기는 지시를 덧붙일 자리가 없기 때문. 기본 제공 판정(Safety · RelevanceToQuery …)은 지시를 바꿀 수 없어
이유가 영어로 남는다 (화면에 표시).
"""

from __future__ import annotations

from typing import Any

DEFAULT_JUDGE_MODEL = "databricks:/databricks-claude-sonnet-5-5"

BUILTINS = ("Safety", "Correctness", "RelevanceToQuery", "Completeness", "Fluency", "Equivalence",
            "ExpectationsGuidelines", "RetrievalGroundedness", "RetrievalRelevance", "RetrievalSufficiency",
            "ToolCallCorrectness", "ToolCallEfficiency", "UserFrustration")
CODE_TEMPLATES = ("response_length", "regex_match", "pii_detection", "max_latency")
JUDGE_VARS = ("inputs", "outputs", "expectations", "trace")
VALUE_TYPES = ("bool", "float", "categorical")
RATIONALE_LANG = {"ko": "판정 이유(rationale)는 반드시 한국어로 쓴다. 결과 값(result)은 정해진 값 그대로 쓴다.\n"
                        "Write the rationale in Korean. Keep the result value exactly as specified."}


def with_lang(instructions: str, lang: str | None = "ko") -> str:
    """Append the rationale-language line once (pure)."""
    line = RATIONALE_LANG.get(lang or "")
    if not line or line in instructions:
        return instructions
    return f"{instructions.rstrip()}\n\n{line}"


def guidelines_instructions(guidelines: list[str]) -> str:
    """Same judging task as MLflow ``Guidelines`` (yes = every guideline holds or none applies), as make_judge text."""
    g = "\n".join(f"<guideline>{x}</guideline>" for x in guidelines)
    return ("Given the following set of guidelines, the request in {{ inputs }} and the response in {{ outputs }}, "
            "assess whether the response fully complies with all the provided guidelines. Only focus on the provided "
            "guidelines and not the correctness, relevance, or effectiveness of the response.\n\n"
            f"<guidelines>\n{g}\n</guidelines>\n\n"
            'The result is "no" if any guideline is not satisfied. The result is "yes" if all guidelines are satisfied '
            "or none of them apply. When a guideline is not satisfied, say which one in the rationale.")


def _literal(categories: list[str]):
    from typing import Literal

    return Literal[tuple(categories)]  # type: ignore[valid-type]


def build(cfg: dict[str, Any], *, default_model: str = DEFAULT_JUDGE_MODEL):
    import mlflow.genai.scorers as S

    kind, name = cfg.get("kind"), cfg["name"]
    model = cfg.get("model") or default_model
    if kind == "builtin":
        cls = cfg.get("builtin")
        if cls not in BUILTINS:
            raise ValueError(f"unknown built-in scorer {cls}")
        return getattr(S, cls)(name=name, model=model)
    lang = cfg.get("rationale_lang", "ko")
    if kind == "guidelines":
        from mlflow.genai.judges import make_judge

        g = cfg.get("guidelines") or []
        g = g if isinstance(g, list) else [str(g)]
        return make_judge(name=name, instructions=with_lang(guidelines_instructions(g), lang), model=model,
                          feedback_value_type=_literal(["yes", "no"]), description="guidelines")
    if kind == "judge":
        from mlflow.genai.judges import make_judge

        vt = cfg.get("value_type", "bool")
        fvt = {"bool": bool, "float": float}.get(vt) or _literal(list(cfg.get("categories") or ["good", "bad"]))
        return make_judge(name=name, instructions=with_lang(cfg["instructions"], lang), model=model,
                          feedback_value_type=fvt, description=cfg.get("description"))
    if kind == "code":
        t, p = cfg.get("template"), dict(cfg.get("params") or {})
        if t == "response_length":
            return S.ResponseLength(name=name, min_length=p.get("min_length"), max_length=p.get("max_length"))
        if t == "regex_match":
            return S.RegexMatch(name=name, pattern=p.get("pattern") or ".", case_insensitive=True)
        if t == "pii_detection":
            return S.PIIDetection(name=name)
        if t == "max_latency":
            return _max_latency(name, int(p.get("max_ms") or 60000))
        raise ValueError(f"unknown code template {t}")
    raise ValueError(f"unknown scorer kind {kind}")


def _max_latency(name: str, max_ms: int):
    """@scorer on the trace: passes when the whole answer took at most ``max_ms`` (offline evaluation only)."""
    from mlflow.entities import Feedback
    from mlflow.genai.scorers import scorer

    @scorer(name=name)
    def max_latency(trace):
        ms = getattr(trace.info, "execution_duration", None) or 0
        return Feedback(value=ms <= max_ms, rationale=f"{ms} ms (limit {max_ms} ms)")

    return max_latency


def monitorable(cfg: dict[str, Any]) -> tuple[bool, str]:
    """Production monitoring serializes the scorer → closures built here (code max_latency) cannot be registered."""
    if cfg.get("kind") == "code" and cfg.get("template") == "max_latency":
        return False, "응답 시간 검사는 평가 전용입니다 (운영 등록 불가)"
    if cfg.get("kind") == "builtin" and cfg.get("builtin") in ("Correctness", "Equivalence", "ExpectationsGuidelines",
                                                              "RetrievalSufficiency"):
        return False, "정답이 필요한 판정은 운영 트래픽에 쓸 수 없습니다"
    return True, ""


def value_ok(v: Any) -> bool | None:
    """Pass/fail of one assessment value (bool · yes/no · number ≥ 0.5 · category not in fail words)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v) >= 0.5
    s = str(v).strip().lower()
    if s in ("yes", "true", "pass", "y", "1"):
        return True
    if s in ("no", "false", "fail", "n", "0"):
        return False
    try:
        return float(s) >= 0.5
    except ValueError:
        return None
