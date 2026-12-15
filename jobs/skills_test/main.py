"""skills_test — does the skill get called when it should (and not when it should not), and does it help?

For every case × repeat, on the project model service (Unity Gateway chat completions, job identity):
  1 trigger check — the model sees the skill list exactly like the harness shows it (name + description,
    plus up to 5 other skills as distractors) and a ``load_skill`` tool; did it call ``load_skill(<this skill>)``?
  2 with / without — for "should call" cases (first repeat): answer once with the skill body loaded and once
    without, then a judge call picks the answer that follows the skill better (order shuffled).
→ last line ``AGENT_STUDIO_RESULT=<json>`` with per-case rows and a summary.

Parameters: --model --payload_0..4 (zlib + base64 JSON: skill · cases · repeats · distractors)
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import random
import re
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("skills_test")
PAYLOAD_PARAMS = 5
PASS_ACCURACY = 0.8


def decode_payload(params: dict[str, str]) -> dict:
    raw = "".join(params.get(f"payload_{i}") or "" for i in range(PAYLOAD_PARAMS))
    return json.loads(zlib.decompress(base64.b64decode(raw)).decode("utf-8"))


def skill_list_prompt(skills: list[dict]) -> str:
    """Same shape as the harness context (fixed instructions → skill list)."""
    lines = ["당신은 사내 업무를 돕는 에이전트입니다.", "", "## 사용할 수 있는 스킬"]
    lines += [f"- {s['name']}: {s['description']}" for s in skills]
    lines += ["", "필요할 때 `load_skill` 도구로 본문을 불러와 그 절차를 따르세요. 목록에 없는 스킬은 쓸 수 없습니다.",
              "스킬이 필요 없는 질문이면 도구 없이 바로 답하세요."]
    return "\n".join(lines)


def load_skill_tool(names: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": "load_skill", "description": "에이전트에 연결된 스킬의 본문(SKILL.md)을 불러온다",
        "parameters": {"type": "object", "properties": {"name": {"type": "string", "enum": names}},
                       "required": ["name"]}}}


def trigger_messages(skill: dict, distractors: list[dict], question: str, seed: int) -> list[dict]:
    lst = [{"name": skill["name"], "description": skill["description"]}] + list(distractors)
    random.Random(seed).shuffle(lst)  # list position must not decide the result
    return [{"role": "system", "content": skill_list_prompt(lst)}, {"role": "user", "content": question}]


def called_skills(message: dict) -> list[str]:
    out = []
    for c in message.get("tool_calls") or []:
        fn = c.get("function") or {}
        if fn.get("name") != "load_skill":
            continue
        try:
            out.append(str(json.loads(fn.get("arguments") or "{}").get("name", "")))
        except json.JSONDecodeError:
            continue
    return out


def judge_messages(skill_body: str, question: str, a: str, b: str) -> list[dict]:
    return [{"role": "system", "content": (
        "당신은 평가자입니다. 아래 스킬(업무 요령)을 기준으로, 같은 질문에 대한 두 답 중 스킬의 절차와 원칙을 더 잘 따른 답을 고르세요. "
        "JSON 하나로만 답하세요: {\"winner\": \"A\" | \"B\" | \"tie\", \"reason\": \"한 문장\"}\n\n## 스킬\n" + skill_body)},
        {"role": "user", "content": f"## 질문\n{question}\n\n## 답 A\n{a}\n\n## 답 B\n{b}"}]


def parse_judge(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        d = {}
    w = str(d.get("winner", "tie")).strip().upper()
    return {"winner": w if w in ("A", "B") else "tie", "reason": str(d.get("reason", ""))[:300]}


def summarize(rows: list[dict]) -> dict:
    pos = [r for r in rows if r["should_trigger"]]
    neg = [r for r in rows if not r["should_trigger"]]
    correct = sum(1 for r in rows if r["triggered"] == r["should_trigger"] and not r.get("error"))
    q = [r["quality"] for r in rows if r.get("quality")]
    acc = round(correct / len(rows), 3) if rows else 0.0
    return {"runs": len(rows), "trigger_accuracy": acc,
            "should_trigger_hit": sum(1 for r in pos if r["triggered"]), "should_trigger_total": len(pos),
            "should_not_trigger_false": sum(1 for r in neg if r["triggered"]), "should_not_trigger_total": len(neg),
            "with_skill_wins": sum(1 for x in q if x["winner"] == "with"),
            "without_skill_wins": sum(1 for x in q if x["winner"] == "without"),
            "ties": sum(1 for x in q if x["winner"] == "tie"), "errors": sum(1 for r in rows if r.get("error")),
            "passed": acc >= PASS_ACCURACY}


class Gateway:
    """Chat completions through Unity Gateway (``/ai-gateway/mlflow/v1``) with the job's identity."""

    def __init__(self, w, model: str) -> None:
        self.w, self.model = w, model
        self.url = f"{w.config.host.rstrip('/')}/ai-gateway/mlflow/v1/chat/completions"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 1200) -> dict:
        import requests

        body: dict = {"model": self.model, "messages": messages, "max_tokens": max_tokens}
        if tools:
            body["tools"] = tools
        for attempt in range(3):
            r = requests.post(self.url, headers=self.w.config.authenticate(), json=body, timeout=180)
            if r.status_code in (429, 503) and attempt < 2:
                import time

                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"model HTTP {r.status_code}: {r.text[:200]}")
            return r.json()["choices"][0]["message"]
        raise RuntimeError("model busy")

    def text(self, messages: list[dict], max_tokens: int = 1200) -> str:
        c = self.chat(messages, max_tokens=max_tokens).get("content") or ""
        if isinstance(c, list):
            c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
        return c


def run_case(gw: Gateway, skill: dict, distractors: list[dict], case: dict, rep: int, idx: int) -> dict:
    names = [skill["name"]] + [d["name"] for d in distractors]
    row = {"question": case["question"], "should_trigger": bool(case["should_trigger"]), "repeat": rep,
           "triggered": False, "called": []}
    try:
        msg = gw.chat(trigger_messages(skill, distractors, case["question"], seed=idx * 10 + rep),
                      tools=[load_skill_tool(names)], max_tokens=400)
        row["called"] = called_skills(msg)
        row["triggered"] = skill["name"] in row["called"]
        if case["should_trigger"] and rep == 0:
            base = [{"role": "system", "content": "당신은 사내 업무를 돕는 에이전트입니다. 한국어로 간결하게 답하세요."}]
            with_ = gw.text(base[:1] + [{"role": "system", "content": "## 불러온 스킬\n" + skill["body"]},
                                        {"role": "user", "content": case["question"]}])
            without = gw.text(base + [{"role": "user", "content": case["question"]}])
            swap = random.Random(idx).random() < 0.5
            a, b = (without, with_) if swap else (with_, without)
            j = parse_judge(gw.text(judge_messages(skill["body"], case["question"], a, b), max_tokens=300))
            winner = j["winner"] if j["winner"] == "tie" else (
                "with" if (j["winner"] == "A") != swap else "without")
            row["quality"] = {"winner": winner, "reason": j["reason"], "with_answer": with_[:1500],
                              "without_answer": without[:1500]}
    except Exception as e:  # noqa: BLE001 — one failed case must not hide the others
        row["error"] = f"{type(e).__name__}: {str(e)[:300]}"
    return row


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--root", default="")
    for i in range(PAYLOAD_PARAMS):
        ap.add_argument(f"--payload_{i}", default="")
    a = ap.parse_args(argv)
    if a.root:
        sys.path.insert(0, f"{a.root.rstrip('/')}/packages/platform-core/src")
    from databricks.sdk import WorkspaceClient

    from platform_core.jobs import emit_result

    try:
        p = decode_payload({f"payload_{i}": getattr(a, f"payload_{i}") for i in range(PAYLOAD_PARAMS)})
        skill, cases = p["skill"], p["cases"]
        distractors = [d for d in p.get("distractors") or [] if d.get("name") != skill["name"]][:5]
        repeats = max(1, min(int(p.get("repeats") or 1), 3))
        gw = Gateway(WorkspaceClient(), a.model)
        jobs = [(c, r, i) for i, c in enumerate(cases) for r in range(repeats)]
        with ThreadPoolExecutor(max_workers=6) as ex:
            rows = list(ex.map(lambda t: run_case(gw, skill, distractors, t[0], t[1], t[2]), jobs))
        summary = summarize(rows)
        result = {"ok": summary["errors"] < len(rows), "model": a.model, "summary": summary, "rows": rows}
        if not result["ok"]:
            result["error"] = rows[0].get("error") if rows else "no cases"
    except Exception as e:
        emit_result({"ok": False, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(sys.argv[1:])
