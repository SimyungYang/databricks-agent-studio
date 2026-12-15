"""/api/playground — 플레이그라운드: models · tools · MCP experiments, side-by-side compare, "코드 받기".

Everything runs on Databricks-native pieces with the request user's token (OBO):

| piece                | Databricks                                                                          |
|----------------------|-------------------------------------------------------------------------------------|
| models               | Unity Gateway model services — the project service (``agt_<key>.llm``) + the tier's  |
|                      | allowed ``system.ai.*`` services, called at ``/ai-gateway/mlflow/v1/chat/completions`` |
| tool sources         | managed MCP (``system.ai``) · project MCP services · UC functions MCP ·             |
|                      | AI Search MCP · Genie MCP · custom MCP apps (``mcp-*``) · UC connections (external   |
|                      | MCP) · Skills MCP (``load_skill`` · ``get_skill_files`` only)                        |
| tool execution       | MCP ``tools/call`` on those servers (the shell never re-implements a tool)           |
| attachments          | UC volume (project ``knowledge`` volume) + ``ai_parse_document`` on the SQL warehouse |
| traces               | MLflow trace per turn in a per-user playground experiment (best effort)              |
| "코드 받기"           | Agent Spec draft (builder) · Agent Bricks CLI project overlay · curl / Python ·      |
|                      | ``ai_query`` SQL (saved query in the SQL editor) · workspace notebook                 |

The only shell-side logic is the tool-calling loop between the model and MCP servers. Databricks has no
native "run this model with these MCP tools" endpoint the shell may use (Supervisor API is end-of-life,
docs/requirements.md MIG-04), so the loop stays thin: model → ``tool_calls`` → MCP ``tools/call`` → model.
No conversation copy is stored in the app database.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_builder
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/playground", tags=["playground"])

MAX_STEPS = 6  # model ↔ tool rounds in one answer
MAX_TOOL_TEXT = 20000  # characters of one tool result handed back to the model
SHOW_TOOL_TEXT = 4000  # characters of one tool result shown in the chat
TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
IDENT = r"[A-Za-z0-9_][A-Za-z0-9_-]*"


# ═══════════════════════════════════════════════════════════════════════════════
# pure rules — unit-tested (tests/test_playground_unit.py)
# ═══════════════════════════════════════════════════════════════════════════════
def model_label(name: str) -> str:
    """``system.ai.claude-sonnet-5-5`` → ``Claude Sonnet 5.5`` (screen name; the raw name stays in "자세히")."""
    leaf = name.split(".")[-1].replace("_", "-").removeprefix("databricks-")
    parts = leaf.split("-")
    words, nums = [], []
    for p in parts:
        (nums if p.isdigit() else words).append(p)
    up = {"gpt": "GPT", "oss": "OSS", "glm": "GLM", "bge": "BGE", "gte": "GTE"}
    head = " ".join(up.get(w, w.capitalize()) for w in words) or leaf
    return f"{head} {'.'.join(nums)}".strip() if nums else head


_FAST = ("haiku", "mini", "nano", "flash", "lite", "8b", "fast", "luna")
_SLOW = ("opus", "pro", "astra")
PROVIDERS = {"claude": "Anthropic", "gpt": "OpenAI", "gpt-oss": "OpenAI (오픈 가중치)", "gemini": "Google",
             "gemma": "Google", "gemma-3": "Google", "llama": "Meta", "qwen": "Alibaba", "glm": "Zhipu",
             "kimi": "Moonshot", "grok": "xAI", "deepseek": "DeepSeek", "amazon": "Amazon"}


def provider_of(model_class: str | None, name: str) -> str:
    leaf = name.split(".")[-1].replace("_", "-").removeprefix("databricks-")
    mc = (model_class or "").lower() or leaf.split("-")[0]
    if mc.startswith("gpt-oss") or leaf.startswith("gpt-oss"):
        return PROVIDERS["gpt-oss"]
    for k, v in PROVIDERS.items():
        if mc.startswith(k) or leaf.startswith(k):
            return v
    if "llama" in leaf:
        return "Meta"
    return "기타"


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def parse_limits(description: str) -> dict[str, int | None]:
    """FM endpoint description → context window · max output tokens ("1 million token context window",
    "up to 128,000 output tokens", "a 400K context")."""
    d = (description or "").lower()
    ctx = out = None
    m = (re.search(r"([\d.,]+)\s*(million|m|k|thousand)?[\s-]*(?:total\s*)?(?:token)?s?[\s-]*context", d)
         or re.search(r"context (?:length|window) of (?:up to )?([\d.,]+)\s*(million|m|k|thousand)?\s*tokens", d))
    if m:
        mult = {"million": 1_000_000, "m": 1_000_000, "k": 1_000, "thousand": 1_000}.get(m.group(2) or "", 1)
        ctx = int(_num(m.group(1)) * mult)
    m = re.search(r"([\d.,]+)\s*(k|thousand)?\s*(?:max(?:imum)?\s*)?output tokens", d)
    if m:
        out = int(_num(m.group(1)) * (1_000 if m.group(2) else 1))
    return {"context_tokens": ctx if ctx and ctx >= 1000 else None, "max_output": out if out and out >= 256 else None}


def model_profile(name: str, price_in: float | None = None, price_out: float | None = None) -> dict[str, Any]:
    """Speed (relative, by family) · cost tier from the Databricks list price (DBU per 1M output tokens)."""
    leaf = name.split(".")[-1].lower()
    speed = "빠름" if any(k in leaf for k in _FAST) else "느림" if any(k in leaf for k in _SLOW) else "보통"
    cost = None if price_out is None else "낮음" if price_out <= 30 else "높음" if price_out >= 250 else "보통"
    return {"speed": speed, "cost": cost or "알 수 없음", "price_in": price_in, "price_out": price_out}


def estimate_cost(price_in: float | None, price_out: float | None, usage: dict | None) -> float | None:
    """DBU estimate from the endpoint list price (DBUs per 1M tokens)."""
    if not usage or price_in is None or price_out is None:
        return None
    i, o = usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0
    return round((i * price_in + o * price_out) / 1_000_000, 6)


# Parameter families — measured on the workspace (2026-12-11, Unity Gateway chat completions):
#   Claude 5.x · Fable : no temperature · top_p; reasoning_effort ok; stop ok
#   Claude 4.x         : temperature 0~1 · stop · extended thinking (budget_tokens) · JSON schema output
#   GPT-5 / GPT-6      : reasoning_effort; temperature refused; stop refused (GPT-6); JSON output ok
#   open models        : temperature 0~2 · top_p · stop
_CLAUDE5 = re.compile(r"claude-(?:[a-z]+-)?5|claude-fable")
_GPT_REASON = re.compile(r"^gpt-(?:5|6)")
_LEARNED: dict[str, set[str]] = {}  # model → params the gateway refused at run time
PARAM_IDS = ("temperature", "top_p", "max_tokens", "stop", "reasoning_effort", "thinking_budget", "response_format")


def param_family(name: str, caps: dict | None) -> str:
    leaf = name.split(".")[-1].replace("_", "-").removeprefix("databricks-")
    c = caps or {}
    if leaf.startswith("claude"):
        return "claude5" if _CLAUDE5.search(leaf) else "claude4"
    if _GPT_REASON.search(leaf):
        return "gpt_reason"
    if c.get("openai_reasoning") or c.get("reasoning"):
        return "open_reason"
    return "open"


def supported_params(capabilities: dict | None, name: str, max_output: int | None = None) -> list[dict]:
    """The knobs this model accepts, in screen order. Anything the gateway refused once is hidden afterwards."""
    fam = param_family(name, capabilities)
    refused = _LEARNED.get(name, set())
    cap = max(256, min(max_output or 8192, 32000))
    effort = {"id": "reasoning_effort", "label": "추론 강도", "kind": "choice", "default": "low",
              "choices": [["low", "낮게"], ["medium", "보통"], ["high", "높게"]], "hint": "높을수록 오래 생각하고 비쌉니다"}
    temp = {"id": "temperature", "label": "창의성 (온도)", "kind": "number", "min": 0,
            "max": 1.0 if fam == "claude4" else 2.0, "step": 0.1, "default": 0.5}
    top_p = {"id": "top_p", "label": "상위 확률 (top_p)", "kind": "number", "min": 0, "max": 1, "step": 0.05,
             "default": 1.0, "hint": "온도와 함께 바꾸지 않는 것을 권합니다"}
    out = {"id": "max_tokens", "label": "최대 출력 토큰", "kind": "number", "min": 64, "max": cap, "step": 64,
           "default": min(1024, cap), "hint": f"이 모델 최대 {cap:,}"}
    stop = {"id": "stop", "label": "멈춤 문자열", "kind": "text", "default": "", "hint": "쉼표로 구분, 최대 4개"}
    think = {"id": "thinking_budget", "label": "생각 예산 (토큰)", "kind": "number", "min": 0, "max": max(1024, cap - 64),
             "step": 512, "default": 0, "hint": "0 = 끔 · 켜면 온도는 쓰지 않습니다 (1024 이상)"}
    json_out = {"id": "response_format", "label": "답 형식", "kind": "choice", "default": "text",
                "choices": [["text", "글"], ["json", "JSON"]]}
    plan = {"claude5": [effort, out, stop, json_out], "claude4": [temp, out, stop, think, json_out],
            "gpt_reason": [effort, out, json_out], "open_reason": [effort, temp, top_p, out, stop],
            "open": [temp, top_p, out, stop]}[fam]
    return [p for p in plan if p["id"] not in refused]


def clamp_params(params: dict, specs: list[dict]) -> tuple[dict, list[str]]:
    """Keep only supported keys; out-of-range values go back to the default (returns what was reset)."""
    by = {s["id"]: s for s in specs}
    out, reset = {}, []
    for k, v in (params or {}).items():
        s = by.get(k)
        if s is None:
            continue
        if s["kind"] == "number":
            try:
                fv = float(v)
            except (TypeError, ValueError):
                fv = None
            if fv is None or fv < s["min"] or fv > s["max"]:
                out[k] = s["default"]
                reset.append(k)
                continue
            out[k] = fv
        elif s["kind"] == "choice":
            ok = {c[0] for c in s["choices"]}
            out[k] = v if v in ok else s["default"]
            if v not in ok:
                reset.append(k)
        else:
            out[k] = v
    return out, reset


def param_rejected(text: str) -> str | None:
    """Gateway 400 text → the parameter the model refused (so the turn can be retried without it)."""
    t = (text or "").lower()
    if not any(k in t for k in ("not support", "unsupported", "unrecognized", "not allowed", "invalid")):
        return None
    for key, pid in (("temperature", "temperature"), ("top_p", "top_p"), ("reasoning_effort", "reasoning_effort"),
                     ("'stop'", "stop"), ("stop_sequences", "stop"), ("thinking", "thinking_budget"),
                     ("response_format", "response_format"), ("sampling parameters", "top_p")):
        if key in t:
            return pid
    return None


def tool_path_kind(path: str) -> str | None:
    """Which MCP server a path points at — anything else is refused (no arbitrary URLs)."""
    pats = [
        ("managed" if path.startswith("/ai-gateway/mcp-services/system.ai.") else "mcp_service",
         rf"^/ai-gateway/mcp-services/{IDENT}\.{IDENT}\.{IDENT}$"),
        ("functions", rf"^/api/2\.0/mcp/functions/{IDENT}/{IDENT}(/{IDENT})?$"),
        ("search", rf"^/api/2\.0/mcp/vector-search/{IDENT}/{IDENT}(/{IDENT})?$"),
        ("genie", r"^/api/2\.0/mcp/genie/[A-Za-z0-9]{8,64}$"),
        ("connection", rf"^/api/2\.0/mcp/external/{IDENT}$"),
        ("skills", rf"^/ai-gateway/skills/\?schema={IDENT}\.{IDENT}$"),
        ("app", r"^https://mcp-[a-z0-9-]+\.[a-z0-9.-]*databricksapps\.com/mcp/?$"),
    ]
    for kind, rx in pats:
        if re.match(rx, path or ""):
            return kind
    return None


def tool_url(host: str, path: str) -> str:
    if tool_path_kind(path) is None:
        raise Problem(400, "TOOL_PATH_INVALID", "지원하지 않는 도구 주소입니다", path[:200])
    return path if path.startswith("https://") else host.rstrip("/") + path


SKILL_TOOLS = ("load_skill", "get_skill_files")


def tool_block_reason(kind: str, name: str) -> str | None:
    """Same allowlist rule as the tools module (Skills MCP: load_skill · get_skill_files only)."""
    if kind == "skills" and name not in SKILL_TOOLS:
        return "스킬 서버에서는 스킬 불러오기 · 파일 읽기만 쓸 수 있습니다"
    if name in ("create_skill", "update_skill", "delete_skill"):
        return "스킬을 바꾸는 도구라 쓸 수 없습니다"
    if not TOOL_NAME_RE.match(name or ""):
        return "도구 이름에 모델이 받지 않는 문자가 있어 쓸 수 없습니다"
    return None


def classify(kind: str, tools: list[dict]) -> list[dict]:
    out = []
    for t in tools:
        reason = tool_block_reason(kind, t.get("name") or "")
        out.append({**t, "selectable": reason is None, "reason": reason})
    return out


def model_tool_name(raw: str, taken: set[str]) -> str:
    """Unique, provider-safe function name for one MCP tool."""
    base = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)[:64] or "tool"
    if len(base) > 56:
        base = base[:50] + "_" + hashlib.sha1(raw.encode()).hexdigest()[:5]
    name, i = base, 2
    while name in taken:
        name = f"{base[:60]}_{i}"
        i += 1
    taken.add(name)
    return name


def openai_tool(name: str, description: str, schema: dict | None) -> dict:
    params = schema if isinstance(schema, dict) and schema.get("type") == "object" else {"type": "object", "properties": {}}
    return {"type": "function", "function": {"name": name, "description": (description or name)[:1000],
                                             "parameters": params}}


class StreamAcc:
    """Merge OpenAI-style streaming chunks: text deltas, tool-call fragments (by index), usage."""

    def __init__(self) -> None:
        self.text = ""
        self.calls: dict[int, dict] = {}
        self.usage: dict[str, int] = {}
        self.finish: str | None = None

    def add(self, chunk: dict) -> str:
        new = ""
        for ch in chunk.get("choices") or []:
            d = ch.get("delta") or ch.get("message") or {}
            c = d.get("content")
            if isinstance(c, list):
                c = "".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
            if c:
                new += c
            for tc in d.get("tool_calls") or []:
                i = tc.get("index", len(self.calls))
                cur = self.calls.setdefault(i, {"id": "", "name": "", "arguments": ""})
                cur["id"] = tc.get("id") or cur["id"]
                fn = tc.get("function") or {}
                cur["name"] = cur["name"] or fn.get("name") or ""
                cur["arguments"] += fn.get("arguments") or ""
            self.finish = ch.get("finish_reason") or self.finish
        for k, v in (chunk.get("usage") or {}).items():
            if isinstance(v, int) and k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                self.usage[k] = max(self.usage.get(k, 0), v)
        self.text += new
        return new

    def tool_calls(self) -> list[dict]:
        out = []
        for i in sorted(self.calls):
            c = self.calls[i]
            if c["name"]:
                out.append({"id": c["id"] or f"call_{i}_{uuid.uuid4().hex[:6]}", "name": c["name"],
                            "arguments": c["arguments"] or "{}"})
        return out


def merge_usage(a: dict, b: dict) -> dict:
    out = dict(a)
    for k in ("prompt_tokens", "completion_tokens"):
        out[k] = out.get(k, 0) + (b.get(k) or 0)
    out["total_tokens"] = out.get("prompt_tokens", 0) + out.get("completion_tokens", 0)
    return out


def mcp_text(result: dict) -> tuple[str, bool]:
    """MCP ``tools/call`` result → text for the model + error flag."""
    parts = []
    for c in result.get("content") or []:
        if c.get("type") == "text":
            parts.append(c.get("text") or "")
        elif c.get("type") == "resource":
            parts.append(json.dumps(c.get("resource"), ensure_ascii=False)[:4000])
        else:
            parts.append(f"[{c.get('type')}]")
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(parts), bool(result.get("isError"))


def chat_body(model: str, messages: list[dict], *, temperature: float | None = None, max_tokens: int = 1024,
              reasoning_effort: str | None = None, tools: list[dict] | None = None, stream: bool = True,
              top_p: float | None = None, stop: list[str] | None = None, thinking_budget: int | None = None,
              response_format: str | None = None) -> dict:
    b: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens}
    thinking = bool(thinking_budget and thinking_budget >= 1024)
    if reasoning_effort:
        b["reasoning_effort"] = reasoning_effort
    if thinking:  # Claude extended thinking — sampling knobs must stay unset
        b["thinking"] = {"type": "enabled", "budget_tokens": int(min(thinking_budget, max(1024, max_tokens - 64)))}
        if b["max_tokens"] <= b["thinking"]["budget_tokens"]:
            b["max_tokens"] = b["thinking"]["budget_tokens"] + 1024
    elif not reasoning_effort:
        if temperature is not None:
            b["temperature"] = temperature
        if top_p is not None and top_p < 1:
            b["top_p"] = top_p
    if stop:
        b["stop"] = [s for s in stop if s][:4]
    if response_format == "json":
        b["response_format"] = {"type": "json_object"}
    if tools:
        b["tools"] = tools
    if stream:
        b |= {"stream": True, "stream_options": {"include_usage": True}}
    return b


def _param_key(pid: str) -> tuple[str, ...]:
    """Spec param id → request body keys it produces (used to drop a refused one)."""
    return {"thinking_budget": ("thinking",)}.get(pid, (pid,))


# ── "코드 받기" — pure generators ─────────────────────────────────────────────────
def _py(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _sql_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def sql_model_name(model: str, routed: str | None) -> str:
    """``ai_query`` needs a model service with a pay-per-token route (a project service is refused) → use the
    ``system.ai`` service the project routes to."""
    if model.startswith("system.ai."):
        return model
    if routed:
        leaf = routed.split(".")[-1].removeprefix("databricks-")
        return f"system.ai.{leaf}"
    return model


def code_snippets(cfg: dict, host: str) -> dict[str, str]:
    """curl · Python · SQL · notebook for the current playground setup. The token is a placeholder."""
    model, system = cfg["model"], cfg.get("system") or ""
    q = cfg.get("question") or "안녕하세요"
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": q}]
    fn_tools = [openai_tool(f["name"], f.get("description", ""), f.get("parameters")) for f in cfg.get("functions") or []]
    body = chat_body(model, msgs, temperature=cfg.get("temperature"), max_tokens=cfg.get("max_tokens") or 1024,
                     reasoning_effort=cfg.get("reasoning_effort"), tools=fn_tools, stream=False, top_p=cfg.get("top_p"),
                     stop=cfg.get("stop"), thinking_budget=cfg.get("thinking_budget"),
                     response_format=cfg.get("response_format"))
    servers = [{"label": t.get("label") or t["path"], "url": t["path"] if t["path"].startswith("https://") else host + t["path"],
                "tools": t.get("tools") or []} for t in cfg.get("tools") or []]
    if cfg.get("workspace"):  # the session workspace runs on Databricks Sandbox (Unity Gateway MCP)
        servers.append({"label": "작업 공간 (Databricks Sandbox)", "url": host + "/ai-gateway/mcp-services/system.ai.sandbox",
                        "tools": ["run_code", "delete_sandbox"]})
    curl = ["# Unity Gateway 모델 서비스 호출 — 토큰은 본인 토큰으로 바꿉니다",
            "export DATABRICKS_TOKEN=\"<개인 토큰>\"",
            f"curl -s {host}/ai-gateway/mlflow/v1/chat/completions \\",
            "  -H \"Authorization: Bearer $DATABRICKS_TOKEN\" -H \"Content-Type: application/json\" \\",
            "  -d '" + json.dumps(body, ensure_ascii=False).replace("'", "'\\''") + "'"]
    for s in servers[:3]:
        name = (s["tools"] or ["<도구 이름>"])[0]
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {}}}
        curl += ["", f"# MCP 도구 호출 — {s['label']} (initialize 뒤 Mcp-Session-Id 헤더를 함께 보냅니다)",
                 f"curl -s {s['url']} \\",
                 "  -H \"Authorization: Bearer $DATABRICKS_TOKEN\" -H \"Content-Type: application/json\" \\",
                 "  -H \"Accept: application/json, text/event-stream\" \\",
                 "  -d '" + json.dumps(call, ensure_ascii=False).replace("'", "'\\''") + "'"]
    kw = {k: body[k] for k in ("max_tokens", "temperature", "top_p", "stop", "reasoning_effort", "response_format")
          if k in body}
    extra = {"thinking": body["thinking"]} if "thinking" in body else {}
    py = ["# pip install openai databricks-sdk databricks-mcp",
          "import json",
          "from databricks.sdk import WorkspaceClient",
          "from openai import OpenAI", ""]
    if servers:
        py += ["from databricks_mcp import DatabricksMCPClient", ""]
    py += ["w = WorkspaceClient()  # 로그인한 본인 권한 (토큰: DATABRICKS_TOKEN 또는 databricks auth login)",
           f"client = OpenAI(base_url=f\"{{w.config.host}}/ai-gateway/mlflow/v1\", api_key=w.config.token or \"<개인 토큰>\")",
           f"MODEL = {_py(model)}",
           f"SYSTEM = {_py(system)}", ""]
    if servers:
        py += ["# 도구 — Databricks MCP 서버 (허용한 도구만)", "SERVERS = ["]
        py += [f"    ({_py(s['url'])}, {json.dumps(s['tools'], ensure_ascii=False)})," for s in servers]
        py += ["]", "tools, where = [], {}",
               "for url, allowed in SERVERS:",
               "    mcp = DatabricksMCPClient(server_url=url, workspace_client=w)",
               "    for t in mcp.list_tools():",
               "        if t.name in allowed:",
               "            where[t.name] = mcp",
               "            tools.append({\"type\": \"function\", \"function\": {\"name\": t.name, \"description\": t.description or t.name,",
               "                          \"parameters\": t.inputSchema}})", ""]
    else:
        py += ["tools = []", ""]
    if fn_tools:
        py += [f"tools += {json.dumps(fn_tools, ensure_ascii=False)}  # 함수 정의 — 실행은 직접 구현", ""]
    py += ["def ask(question: str) -> str:",
           "    messages = ([{\"role\": \"system\", \"content\": SYSTEM}] if SYSTEM else []) + [{\"role\": \"user\", \"content\": question}]",
           f"    for _ in range({MAX_STEPS}):",
           f"        r = client.chat.completions.create(model=MODEL, messages=messages, tools=tools or None, **{json.dumps(kw)}"
           + (f", extra_body={json.dumps(extra)})" if extra else ")"),
           "        m = r.choices[0].message",
           "        if not m.tool_calls:",
           "            return m.content or \"\"",
           "        messages.append(m.model_dump(exclude_none=True))",
           "        for tc in m.tool_calls:",
           "            args = json.loads(tc.function.arguments or \"{}\")",
           ("            out = where[tc.function.name].call_tool(tc.function.name, args)" if servers else
            "            out = None  # 함수 정의만 있음 — 여기서 실행"),
           ("            text = \"\\n\".join(getattr(c, \"text\", \"\") for c in out.content)" if servers else
            "            text = json.dumps(out)"),
           "            messages.append({\"role\": \"tool\", \"tool_call_id\": tc.id, \"content\": text})",
           "    return \"(도구 호출 한도에 걸렸습니다)\"", "",
           f"print(ask({_py(q)}))"]
    sql_model = sql_model_name(model, cfg.get("routed_model"))
    prompt = (system + "\n\n") if system else ""
    sql = ["-- 표의 한 열에 같은 설정을 한꺼번에 적용합니다 (표 · 열 이름을 바꿉니다)",
           "-- 도구 · 스킬은 ai_query 에서 쓰지 않습니다 — 모델 · 지시문만 적용됩니다",
           "SELECT",
           "  *,",
           f"  ai_query(",
           f"    {_sql_str(sql_model)},",
           f"    CONCAT({_sql_str(prompt)}, <열 이름>)" + (",\n    modelParameters => named_struct('max_tokens', "
                                                         f"{int(cfg.get('max_tokens') or 1024)}" +
                                                         (f", 'temperature', {float(cfg['temperature'])}" if cfg.get("temperature") is not None and not cfg.get("reasoning_effort") else "") + ")"),
           "  ) AS answer",
           "FROM <카탈로그>.<스키마>.<표>",
           "LIMIT 100"]
    nb = ["# Databricks notebook source",
          "# MAGIC %md",
          "# MAGIC ### 플레이그라운드에서 만든 설정",
          f"# MAGIC 모델 `{model}` · 도구 {sum(len(s['tools']) for s in servers)}개 · 함수 정의 {len(fn_tools)}개",
          "", "# COMMAND ----------", "",
          "%pip install -q openai databricks-mcp",
          "dbutils.library.restartPython()",
          "", "# COMMAND ----------", ""] + [line for line in py if not line.startswith("# pip install")]
    return {"curl": "\n".join(curl) + "\n", "python": "\n".join(py) + "\n", "sql": "\n".join(sql) + "\n",
            "notebook": "\n".join(nb) + "\n"}


def spec_tools(tools: list[dict]) -> tuple[list[dict], list[str]]:
    """Playground tool picks → Agent Spec ``spec.tools`` entries + what could not be carried over."""
    out: list[dict] = []
    skipped: list[str] = []
    used: set[str] = set()

    def tid(seed: str) -> str:
        base = re.sub(r"[^a-z0-9_]", "_", seed.lower()).strip("_")
        base = (base if base[:1].isalpha() else f"t_{base}")[:36] or "tool"
        name, i = base, 2
        while name in used:
            name = f"{base[:34]}_{i}"
            i += 1
        used.add(name)
        return name

    for t in tools:
        kind, path, names = tool_path_kind(t.get("path") or ""), t.get("path") or "", t.get("tools") or []
        label = t.get("label") or path
        if kind in ("managed", "mcp_service"):
            svc = path.rsplit("/", 1)[-1]
            out.append({"kind": "mcp_service", "id": tid(svc.split(".")[-1]), "service": svc, "include_tools": names,
                        "auth": "user", "risk": "read" if kind == "managed" else "external"})
        elif kind == "functions":
            for n in names:  # MCP name c__s__fn → UC function c.s.fn
                parts = n.split("__")
                if len(parts) == 3:
                    out.append({"kind": "uc_function", "id": tid(parts[2]), "function": ".".join(parts),
                                "auth": "user", "risk": "read"})
                else:
                    skipped.append(f"{label} · {n}")
        elif kind == "genie":
            out.append({"kind": "genie_agent", "id": tid("genie_" + path.rsplit("/", 1)[-1][:8]),
                        "space_id": path.rsplit("/", 1)[-1], "auth": "user", "risk": "read"})
        elif kind == "app":
            app = re.match(r"^https://(mcp-[a-z0-9-]+?)-\d+\.", path)
            if app:
                out.append({"kind": "app_mcp", "id": tid(app.group(1)), "app_name": app.group(1), "auth": "user",
                            "risk": "external"})
            else:
                skipped.append(label)
        elif kind == "skills":
            continue  # skills are carried in spec.skills
        else:  # AI Search index → a knowledge block · raw UC connection → register as an MCP service first
            skipped.append(label)
    return out, skipped


def slug(s: str, fallback: str | None = None) -> str:
    """Agent name (slug) from a display name; non-Latin names get ``playground-<6 hex>``."""
    fb = fallback or f"playground-{uuid.uuid4().hex[:6]}"
    v = re.sub(r"[^a-z0-9-]+", "-", (s or "").lower()).strip("-")
    v = re.sub(r"-{2,}", "-", v)
    if len(v) < 3 or not v[0].isalpha():
        return fb
    return v[:46].rstrip("-")


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks gateway (tests replace ``GW``)
# ═══════════════════════════════════════════════════════════════════════════════
class GatewayError(RuntimeError):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"HTTP {status}: {text[:300]}")
        self.status = status


def _host() -> str:
    from backend.modules.skills import _host as h

    return h()


class Gateway:
    """Unity Gateway model calls · MCP · REST with the caller's token."""

    async def chat_stream(self, token: str, body: dict) -> AsyncIterator[dict]:
        import httpx

        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=20)) as c:
            async with c.stream("POST", f"{_host()}/ai-gateway/mlflow/v1/chat/completions", json=body,
                                headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}) as r:
                if r.status_code >= 400:
                    raise GatewayError(r.status_code, (await r.aread()).decode(errors="replace"))
                ctype = r.headers.get("content-type", "")
                if "event-stream" not in ctype:  # some routes answer a single JSON body
                    yield json.loads((await r.aread()).decode())
                    return
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        yield json.loads(data)
                    except json.JSONDecodeError:
                        continue

    async def mcp_list(self, token: str, url: str) -> list[dict]:
        from backend.modules.skills import mcp_list_tools

        return await asyncio.to_thread(mcp_list_tools, url, {"Authorization": f"Bearer {token}"})

    async def mcp_call(self, token: str, url: str, name: str, args: dict, timeout: float = 180) -> dict:
        import httpx

        from backend.modules.skills import _rpc_json

        h = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
             "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(url, headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "agent-studio-playground", "version": "0.1"}}})
            if r.status_code >= 400:
                raise GatewayError(r.status_code, r.text)
            sid = r.headers.get("mcp-session-id")
            hh = h | ({"Mcp-Session-Id": sid} if sid else {})
            await c.post(url, headers=hh, json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            r = await c.post(url, headers=hh, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                    "params": {"name": name, "arguments": args}})
            if r.status_code >= 400:
                raise GatewayError(r.status_code, r.text)
            msg = _rpc_json(r)
        if "error" in msg:
            raise GatewayError(502, (msg["error"] or {}).get("message") or "MCP error")
        return msg.get("result") or {}

    async def api(self, token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None,
                  sp_fallback: bool = False) -> Any:
        """REST with the caller's token (plain HTTP — no SDK client per call). ``sp_fallback``: when the user token
        lacks the scope for a *listing*, read it as the app SP (same rule as the tools module)."""
        import httpx

        from backend.modules.skills import DBX, _is_scope_or_auth

        if not token:
            raise GatewayError(403, "no user token")
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.request(method, _host() + path, params=query, json=body,
                                headers={"Authorization": f"Bearer {token}"})
        if r.status_code < 400:
            return r.json() if r.content else {}
        err = GatewayError(r.status_code, r.text)
        if sp_fallback and r.status_code in (401, 403) and _is_scope_or_auth(err):
            log.info("user token cannot call %s (HTTP %s) — app SP fallback for listing", path, r.status_code)
            return await asyncio.to_thread(DBX._sp().api_client.do, method, path, query=query, body=body)
        raise err

    async def upload(self, token: str, path: str, data: bytes) -> None:
        import httpx

        from urllib.parse import quote

        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.put(f"{_host()}/api/2.0/fs/files{quote(path)}?overwrite=true", content=data,
                            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"})
        if r.status_code >= 400:
            raise GatewayError(r.status_code, r.text)

    async def sql(self, token: str, warehouse_id: str, statement: str) -> dict:
        return await self.api(token, "POST", "/api/2.0/sql/statements", body={
            "warehouse_id": warehouse_id, "statement": statement, "wait_timeout": "50s", "on_wait_timeout": "CANCEL"})


GW = Gateway()


class Tracer:
    """One MLflow trace per playground turn, in the caller's playground experiment (best effort).

    Written after the turn from recorded timings (``start_span_no_context(start_time_ns=…)``) so the stream is
    never held up. The destination is chosen per root span (PoC-22) — never a global ``set_destination``."""

    def __init__(self) -> None:
        self._exp: dict[str, str] = {}

    def experiment_path(self, email: str) -> str:
        root = os.environ.get("AS_PLAYGROUND_EXPERIMENT_ROOT", "/Shared/agent-studio/playground")
        return f"{root}/{re.sub(r'[^A-Za-z0-9._@-]', '_', email)}"

    def _experiment(self, email: str) -> str:
        import mlflow

        if email in self._exp:
            return self._exp[email]
        mlflow.set_tracking_uri("databricks")
        path = self.experiment_path(email)
        e = mlflow.get_experiment_by_name(path)
        if e is None:
            from mlflow.tracking import MlflowClient

            parent = path.rsplit("/", 1)[0]
            try:
                from databricks.sdk import WorkspaceClient

                WorkspaceClient().workspace.mkdirs(parent)
            except Exception:  # noqa: BLE001 — folder may exist / be created by the admin
                pass
            eid = MlflowClient().create_experiment(path, tags={"agent_studio.kind": "playground",
                                                               "agent_studio.user": email})
        else:
            eid = e.experiment_id
        self._exp[email] = eid
        return eid

    def write(self, email: str, session: str | None, rec: dict) -> dict | None:
        if os.environ.get("AS_PLAYGROUND_TRACE", "1") == "0":
            return None
        try:
            import mlflow
            from mlflow.entities import SpanType

            eid = self._experiment(email)
            root = mlflow.start_span_no_context(
                "playground", span_type=SpanType.AGENT, inputs={"model": rec["model"], "messages": rec["messages"][-6:]},
                attributes={"agent_studio.kind": "playground", "agent_studio.project": rec.get("project") or ""},
                metadata={"mlflow.trace.user": email, "mlflow.trace.session": session or ""},
                tags={"agent_studio.kind": "playground", "agent_studio.model": rec["model"]},
                experiment_id=eid, start_time_ns=rec["t0"])
            for s in rec["spans"]:
                sp = mlflow.start_span_no_context(s["name"], span_type=SpanType.TOOL if s["kind"] == "tool" else SpanType.CHAT_MODEL,
                                                  parent_span=root, inputs=s.get("inputs"), start_time_ns=s["t0"])
                sp.end(outputs=s.get("outputs"), end_time_ns=s["t1"], status="ERROR" if s.get("error") else "OK")
            root.end(outputs={"answer": rec["answer"][:8000], "usage": rec["usage"]}, end_time_ns=rec["t1"],
                     status="ERROR" if rec.get("error") else "OK")
            host = _host()
            return {"trace_id": root.trace_id, "experiment_id": eid,
                    "url": f"{host}/ml/experiments/{eid}/traces?selectedEvaluationId={root.trace_id}"}
        except Exception as e:  # noqa: BLE001 — tracing never breaks the answer
            log.warning("playground trace failed: %s", f"{type(e).__name__}: {str(e)[:200]}")
            return None


TRACER = Tracer()


# ═══════════════════════════════════════════════════════════════════════════════
# shared lookups
# ═══════════════════════════════════════════════════════════════════════════════
def _token(x: Ctx) -> str:
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    return x.caller.user_token


async def _project(x: Ctx, key: str) -> dict:
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    require_builder(x, p)
    return p


def _schema_full(p: dict) -> str:
    st = get_state().settings
    return f"{st.catalog}.{st.project_schema(p['key'])}"


async def _allowed_models(p: dict) -> tuple[str, list[str], str | None]:
    """(project service, tier models, the system model the project routes to)."""
    from sqlalchemy import select

    from backend.modules.model import _desired_model
    from backend.modules.policy import T_TIERS, default_tier_for

    st = get_state()
    async with st.engine.connect() as conn:
        routed = await _desired_model(conn, p) or st.settings.default_model
        tid = default_tier_for(p.get("data_class") or "internal")
        rows = repo.rows((await conn.execute(select(T_TIERS))).all())
    tier = next((t for t in rows if t["id"] == tid), None) or next((t for t in rows if t["id"] == "std"), None) or {}
    allowed = [m for m in (tier.get("allowed_models") or [])]
    return f"{_schema_full(p)}.llm", allowed, routed


async def _tier_label(p: dict) -> str:
    from sqlalchemy import select

    from backend.modules.policy import T_TIERS, default_tier_for

    async with get_state().engine.connect() as conn:
        rows = repo.rows((await conn.execute(select(T_TIERS))).all())
    tid = default_tier_for(p.get("data_class") or "internal")
    return next((t.get("label") or t["id"] for t in rows if t["id"] == tid), tid)


def is_chat_service(s: dict) -> bool:
    api = s.get("supported_api_types") or []
    leaf = (s.get("name") or "").split(".")[-1]
    if api:
        return any("chat/completions" in a or "responses" in a or "messages" in a for a in api)
    return not re.search(r"embed|bge-|gte-", leaf)


def endpoint_meta(endpoints: list[dict]) -> dict[str, dict]:
    """Serving endpoints → metadata keyed by the Unity Gateway service name (``system.ai.<leaf>`` for FM)."""
    out: dict[str, dict] = {}
    for e in endpoints:
        if e.get("task") not in ("llm/v1/chat", None):
            continue
        ent = ((e.get("config") or {}).get("served_entities") or [{}])[0]
        fm = ent.get("foundation_model") or {}
        ext = ent.get("external_model") or {}
        if fm:
            key = "system.ai." + (fm.get("name") or ent.get("entity_name") or "").split(".")[-1].removeprefix("databricks-")
        else:
            key = e.get("name") or ""
        lim = parse_limits(fm.get("description") or "")
        try:
            pin, pout = float(fm["input_price"]), float(fm["price"])
        except (KeyError, TypeError, ValueError):
            pin = pout = None
        out[key] = {"label": fm.get("display_name") or e.get("name"), "description": (fm.get("description") or "")[:400],
                    "model_class": fm.get("model_class") or ext.get("provider"), "endpoint": e.get("name"),
                    "endpoint_type": e.get("endpoint_type") or ("EXTERNAL_MODEL" if ext else "CUSTOM"),
                    "capabilities": e.get("capabilities") or {}, "price_in": pin, "price_out": pout,
                    "docs": fm.get("docs"), **lim}
    return out


def catalog_items(services: list[dict], meta: dict[str, dict], *, project_service: str, routed: str | None,
                  allowed: list[str], tier_label: str, project_key: str) -> list[dict]:
    """Every chat model service the caller can see → screen items. Tier-blocked ones stay listed, locked."""
    allow = set(allowed)
    items: list[dict] = []
    names = [project_service] + sorted({s["name"] for s in services if s["name"] != project_service})
    svc_by = {s["name"]: s for s in services}
    for n in names:
        s = svc_by.get(n, {})
        is_project = n == project_service
        base = (routed or n) if is_project else n
        in_project = not is_project and n.startswith(project_service.rsplit(".", 1)[0] + ".")
        if in_project:  # agt_<과제>.claude_haiku_5_5 → 같은 기반 모델의 가격 · 기능 (system.ai.claude-haiku-5-5)
            base = "system.ai." + n.rsplit(".", 1)[-1].replace("_", "-")
        m = meta.get(base) or meta.get(n) or {}
        caps = {**(m.get("capabilities") or {}), **(s.get("capabilities") or {})}
        label = m.get("label") or model_label(base)
        # 과제 × 모델 서비스(agt_<과제>.<모델 키>)는 과제 정책 안에서 만든 것 → 잠그지 않음 (설계 결정)
        locked = not is_project and not in_project and bool(allow) and n not in allow
        prof = model_profile(base, m.get("price_in"), m.get("price_out"))
        reasoning = bool(caps.get("reasoning") or caps.get("openai_reasoning") or caps.get("anthropic_reasoning")
                         or param_family(base, caps) in ("claude5", "gpt_reason"))
        items.append({
            "name": n, "label": f"과제 기본 모델 · {label}" if is_project else f"과제 모델 · {label}" if in_project else label,
            "kind": "project" if is_project else ("foundation" if n.startswith("system.ai.") else "custom"),
            "default": is_project, "provider": provider_of(m.get("model_class"), base),
            "description": m.get("description") or "", "capabilities": caps, "reasoning": reasoning,
            "context_tokens": m.get("context_tokens"), "max_output": m.get("max_output"),
            "params": supported_params(caps, base, m.get("max_output")), "routed_model": routed if is_project else None,
            "locked": locked,
            "lock_reason": f"과제 정책 등급({tier_label})에서 허용하지 않은 모델입니다" if locked else None,
            "request_url": f"/projects/{project_key}/model" if locked else None,
            **prof})
    return items


_CATALOG: dict[str, tuple[float, list[dict], dict[str, dict]]] = {}


async def _catalog(token: str, project_schema_full: str) -> tuple[list[dict], dict[str, dict]]:
    """UC model services (system.ai + the project schema) + serving endpoint metadata, read as the caller (10 min)."""
    key = hashlib.sha256((token + project_schema_full).encode()).hexdigest()[:16]
    hit = _CATALOG.get(key)
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1], hit[2]

    async def svcs(parent: str) -> list[dict]:
        out, page = [], None
        for _ in range(10):
            try:
                d = await GW.api(token, "GET", "/api/2.1/unity-catalog/model-services",
                                 query={"parent": f"schemas/{parent}", **({"page_token": page} if page else {})},
                                 sp_fallback=True) or {}
            except GatewayError as e:
                if e.status == 404:
                    return out
                raise
            for s in d.get("model_services") or []:
                out.append({**s, "name": (s.get("name") or "").removeprefix("model-services/")})
            page = d.get("next_page_token")
            if not page:
                break
        return out

    async def eps() -> list[dict]:
        try:
            return (await GW.api(token, "GET", "/api/2.0/serving-endpoints") or {}).get("endpoints") or []
        except Exception as e:  # noqa: BLE001 — metadata only (labels · prices · limits)
            log.info("serving endpoints unreadable: %s", type(e).__name__)
            return []

    sys_s, proj_s, endpoints = await asyncio.gather(svcs("system.ai"), svcs(project_schema_full), eps())
    services = [s for s in sys_s + proj_s if is_chat_service(s)]
    meta = endpoint_meta(endpoints)
    _CATALOG[key] = (time.monotonic(), services, meta)
    return services, meta


# ═══════════════════════════════════════════════════════════════════════════════
# models
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/models", operation_id="playground_models")
async def models(project: str, x: Ctx = Depends(ctx)):
    """Every chat model service in the workspace (Unity Gateway) — the project's own first; models the project's
    policy tier does not allow are listed as locked with the reason."""
    p = await _project(x, project)
    token = _token(x)
    svc, allowed, routed = await _allowed_models(p)
    services, meta = await _catalog(token, _schema_full(p))
    items = catalog_items(services, meta, project_service=svc, routed=routed, allowed=allowed,
                          tier_label=await _tier_label(p), project_key=p["key"])
    return {"items": items, "project": p["key"],
            "price_note": "비용은 Databricks 공개 단가(DBU) 기준 추정입니다 — 실제 청구는 사용량 표"}


async def _model_item(x: Ctx, p: dict, name: str) -> dict:
    items = (await models(p["key"], x))["items"]
    m = next((i for i in items if i["name"] == name), None)
    if m is None:
        raise Problem(400, "MODEL_UNKNOWN", "이 워크스페이스에 없는 모델입니다", name)
    if m["locked"]:
        raise Problem(403, "MODEL_NOT_ALLOWED", m["lock_reason"] or "이 과제에서 쓸 수 없는 모델입니다", name,
                      request_url=m["request_url"])
    return m


# ═══════════════════════════════════════════════════════════════════════════════
# tool sources
# ═══════════════════════════════════════════════════════════════════════════════
SOURCE_KINDS = ("managed", "mcp_service", "functions", "search", "genie", "app", "connection", "skills")
SOURCE_LABEL = {"managed": "기본 제공 도구", "mcp_service": "과제 MCP 서비스", "functions": "UC 함수",
                "search": "AI 검색 색인", "genie": "Genie 에이전트", "app": "사용자 지정 MCP 앱",
                "connection": "UC 연결 (외부 MCP)", "skills": "플랫폼 스킬"}


async def _src_mcp_services(token: str, schema_full: str, kind: str) -> list[dict]:
    try:
        d = await GW.api(token, "GET", "/api/2.1/unity-catalog/mcp-services",
                         query={"parent": f"schemas/{schema_full}", "view": "FULL"}, sp_fallback=True) or {}
    except GatewayError as e:
        if e.status == 404:  # the project schema has no MCP services yet
            return []
        raise
    out = []
    for s in d.get("mcp_services") or []:
        full = (s.get("name") or "").removeprefix("mcp-services/")
        if full.endswith((".lakehouse", ".tableau", ".powerbi")):  # authoring / BI servers — not for chat tools
            continue
        out.append({"kind": kind, "id": full, "label": full.split(".")[-1].replace("_", " "),
                    "description": (s.get("comment") or "").split("[Documentation]")[0].strip()[:240],
                    "path": f"/ai-gateway/mcp-services/{full}", "detail": full})
    return out


async def _src_functions(token: str, schemas: list[str]) -> list[dict]:
    out = []
    for sch in schemas:
        c, s = sch.split(".")
        try:
            d = await GW.api(token, "GET", "/api/2.1/unity-catalog/functions",
                             query={"catalog_name": c, "schema_name": s, "max_results": 100}, sp_fallback=True) or {}
            n = len(d.get("functions") or [])
        except Exception:  # noqa: BLE001
            n = None
        if sch == "system.ai" or n:
            out.append({"kind": "functions", "id": sch, "label": "기본 함수 (코드 실행 등)" if sch == "system.ai" else f"{sch.split('.')[-1]} 함수",
                        "description": f"함수 {n}개" if n else "UC 함수를 도구로 씁니다", "path": f"/api/2.0/mcp/functions/{c}/{s}",
                        "detail": sch})
    return out


async def _src_search(token: str) -> list[dict]:
    eps = (await GW.api(token, "GET", "/api/2.0/vector-search/endpoints") or {}).get("endpoints") or []
    out = []
    for e in eps[:10]:
        d = await GW.api(token, "GET", "/api/2.0/vector-search/indexes", query={"endpoint_name": e["name"]}) or {}
        for i in d.get("vector_indexes") or []:
            c, s, n = (i.get("name") or "..").split(".", 2)
            out.append({"kind": "search", "id": i["name"], "label": n.replace("_", " "), "description": f"{c}.{s}",
                        "path": f"/api/2.0/mcp/vector-search/{c}/{s}/{n}", "detail": i["name"]})
    return out


async def _src_genie(token: str) -> list[dict]:
    d = await GW.api(token, "GET", "/api/2.0/genie/spaces", query={"page_size": 100}) or {}
    return [{"kind": "genie", "id": s["space_id"], "label": s.get("title") or s["space_id"],
             "description": (s.get("description") or "")[:240], "path": f"/api/2.0/mcp/genie/{s['space_id']}",
             "detail": s["space_id"]} for s in d.get("spaces") or []]


async def _src_apps(token: str) -> list[dict]:
    out, page = [], None
    for _ in range(5):
        d = await GW.api(token, "GET", "/api/2.0/apps", query={"page_size": 100, **({"page_token": page} if page else {})}) or {}
        for a in d.get("apps") or []:
            if a.get("name", "").startswith("mcp-") and a.get("url"):
                out.append({"kind": "app", "id": a["name"], "label": a["name"].removeprefix("mcp-").replace("-", " "),
                            "description": (a.get("description") or "")[:240], "path": a["url"].rstrip("/") + "/mcp",
                            "detail": a["name"]})
        page = d.get("next_page_token")
        if not page:
            break
    return out


async def _src_connections(token: str, q: str | None) -> list[dict]:
    out, page = [], None
    for _ in range(5):
        d = await GW.api(token, "GET", "/api/2.1/unity-catalog/connections",
                         query={"max_results": 200, **({"page_token": page} if page else {})}, sp_fallback=True) or {}
        for c in d.get("connections") or []:
            if (c.get("options") or {}).get("is_mcp_connection") != "true":
                continue
            if q and q.lower() not in (c["name"] + " " + (c.get("comment") or "")).lower():
                continue
            out.append({"kind": "connection", "id": c["name"], "label": c["name"].replace("_", " "),
                        "description": (c.get("comment") or "")[:240], "path": f"/api/2.0/mcp/external/{c['name']}",
                        "detail": c["name"], "owner": c.get("owner")})
        page = d.get("next_page_token")
        if not page:
            break
    return out[:200]


def _src_skills(schemas: list[str]) -> list[dict]:
    return [{"kind": "skills", "id": s, "label": "표준 스킬" if s.endswith("." + get_state().settings.platform_schema) else "과제 스킬",
             "description": "필요할 때 스킬을 불러와 따릅니다 (불러오기 · 파일 읽기만)", "path": f"/ai-gateway/skills/?schema={s}",
             "detail": s} for s in schemas]


@router.get("/sources", operation_id="playground_sources")
async def sources(project: str, kind: str | None = None, q: str | None = None, x: Ctx = Depends(ctx)):
    """Tool sources the caller can see, read with the caller's token (lists only — no copy kept)."""
    p = await _project(x, project)
    token = _token(x)
    st = get_state()
    sch = _schema_full(p)
    plat = st.settings.platform_schema_full
    jobs: dict[str, Any] = {
        "managed": lambda: _src_mcp_services(token, "system.ai", "managed"),
        "mcp_service": lambda: _src_mcp_services(token, sch, "mcp_service"),
        "functions": lambda: _src_functions(token, ["system.ai", sch]),
        "search": lambda: _src_search(token),
        "genie": lambda: _src_genie(token),
        "app": lambda: _src_apps(token),
        "connection": lambda: _src_connections(token, q),
    }
    kinds = [kind] if kind else list(SOURCE_KINDS)
    if any(k not in SOURCE_KINDS for k in kinds):
        raise Problem(400, "KIND_INVALID", "도구 종류가 올바르지 않습니다", kind or "")

    async def one(k: str) -> dict:
        if k == "skills":
            return {"kind": k, "label": SOURCE_LABEL[k], "items": _src_skills([plat, sch]), "error": None}
        try:
            return {"kind": k, "label": SOURCE_LABEL[k], "items": await jobs[k](), "error": None}
        except Exception as e:  # noqa: BLE001 — one source failing never hides the others
            return {"kind": k, "label": SOURCE_LABEL[k], "items": [], "error": f"{type(e).__name__}: {str(e)[:200]}"}

    groups = await asyncio.gather(*[one(k) for k in kinds])
    return {"groups": groups, "host": _host()}


_TOOLS_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}


async def _list_tools(token: str, path: str) -> list[dict]:
    key = (hashlib.sha256(token.encode()).hexdigest()[:16], path)
    hit = _TOOLS_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < 120:
        return hit[1]
    tools = await GW.mcp_list(token, tool_url(_host(), path))
    _TOOLS_CACHE[key] = (time.monotonic(), tools)
    return tools


@router.get("/tools", operation_id="playground_tools")
async def tools(path: str, x: Ctx = Depends(ctx)):
    """``tools/list`` of one MCP server as the caller."""
    kind = tool_path_kind(path)
    if kind is None:
        raise Problem(400, "TOOL_PATH_INVALID", "지원하지 않는 도구 주소입니다", path[:200])
    try:
        items = await _list_tools(_token(x), path)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        login = "401" in msg or "auth" in msg.lower()
        return {"tools": [], "error": msg[:300], "needs_login": login}
    return {"tools": classify(kind, items), "error": None, "needs_login": False}


# ═══════════════════════════════════════════════════════════════════════════════
# chat (SSE) — one model; the screen runs 2~3 of these side by side to compare
# ═══════════════════════════════════════════════════════════════════════════════
class ToolPick(BaseModel):
    path: str = Field(max_length=500)
    label: str = Field(default="", max_length=200)
    tools: list[str] = Field(min_length=1, max_length=40)


class FunctionDef(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$")
    description: str = Field(default="", max_length=2000)
    parameters: dict = Field(default_factory=lambda: {"type": "object", "properties": {}})


class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=60000)


class Attachment(BaseModel):
    name: str = Field(max_length=300)
    text: str = Field(max_length=200000)


class ChatIn(BaseModel):
    project_key: str
    model: str = Field(max_length=200)
    system: str | None = Field(default=None, max_length=20000)
    messages: list[Msg] = Field(min_length=1, max_length=80)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    stop: list[str] = Field(default=[], max_length=4)
    thinking_budget: int | None = Field(default=None, ge=0, le=64000)
    response_format: Literal["text", "json"] | None = None
    max_tokens: int = Field(default=1024, ge=16, le=32000)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    tools: list[ToolPick] = Field(default=[], max_length=12)
    functions: list[FunctionDef] = Field(default=[], max_length=10)
    attachments: list[Attachment] = Field(default=[], max_length=5)
    workspace: bool = False  # 세션 작업 공간 (Sandbox + session folder in the project volume)
    session_id: str | None = Field(default=None, max_length=80)


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def gateway_text(e: Exception) -> tuple[str, str]:
    s = getattr(e, "status", 0)
    if s == 403:
        return "MODEL_FORBIDDEN", "이 모델이나 도구를 쓸 권한이 없습니다"
    if s == 429:
        return "RATE_LIMITED", "호출 한도에 걸렸습니다 — 잠시 뒤 다시 시도하세요"
    if s == 401:
        return "LOGIN_REQUIRED", "다시 로그인해야 합니다"
    return "MODEL_CALL_FAILED", "모델 호출에 실패했습니다"


async def build_tools(token: str, picks: list[ToolPick], functions: list[FunctionDef],
                      workspace: bool = False) -> tuple[list[dict], dict]:
    """Selected MCP tools (+ inline function definitions · the session workspace) → model tools + where-to-call map."""
    from harness.workspace_tool import TOOL_SPECS

    host = _host()
    taken: set[str] = set()
    model_tools: list[dict] = []
    index: dict[str, dict] = {}
    if workspace:
        for spec in TOOL_SPECS:
            mn = model_tool_name(spec["name"], taken)
            model_tools.append(openai_tool(mn, spec["description"], spec["parameters"]))
            index[mn] = {"kind": "workspace", "raw": spec["name"], "label": "작업 공간", "source": "workspace"}
    lists = await asyncio.gather(*[_list_tools(token, t.path) for t in picks], return_exceptions=True)
    for pick, listed in zip(picks, lists):
        kind = tool_path_kind(pick.path) or ""
        if isinstance(listed, Exception):
            raise Problem(502, "TOOL_LIST_FAILED", f"도구 목록을 읽지 못했습니다 — {pick.label or pick.path}", str(listed)[:300])
        by_name = {t["name"]: t for t in listed}
        for n in pick.tools:
            if tool_block_reason(kind, n):
                raise Problem(400, "TOOL_NOT_ALLOWED", "쓸 수 없는 도구가 있습니다", n)
            t = by_name.get(n)
            if t is None:
                continue
            mn = model_tool_name(n, taken)
            model_tools.append(openai_tool(mn, t.get("description", ""), t.get("input_schema")))
            index[mn] = {"kind": "mcp", "url": tool_url(host, pick.path), "raw": n, "label": pick.label or kind,
                         "source": kind}
    for f in functions:
        mn = model_tool_name(f.name, taken)
        model_tools.append(openai_tool(mn, f.description, f.parameters))
        index[mn] = {"kind": "function_def", "raw": f.name, "label": "함수 정의", "source": "function_def"}
    return model_tools, index


async def _stream_retry(token: str, b: dict, model: str) -> AsyncIterator[dict]:
    """Stream one model call; a refused parameter (400 before any output) is dropped once and remembered."""
    try:
        async for ch in GW.chat_stream(token, b):
            yield ch
        return
    except GatewayError as e:
        bad = param_rejected(str(e)) if e.status == 400 else None
        keys = _param_key(bad) if bad else ()
        if not bad or not any(k in b for k in keys):
            raise
        _LEARNED.setdefault(model, set()).add(bad)
        log.info("model %s refused %s — retrying without it", model, bad)
    async for ch in GW.chat_stream(token, {k: v for k, v in b.items() if k not in keys}):
        yield ch


async def run_turn(x: Ctx, body: ChatIn, model_tools: list[dict], index: dict,
                   ws: Any = None) -> AsyncIterator[tuple[str, dict]]:
    token = _token(x)
    system = body.system or ""
    if body.attachments:
        system += "\n\n" + "\n\n".join(f"[첨부 문서: {a.name}]\n{a.text[:60000]}" for a in body.attachments)
    messages: list[dict] = ([{"role": "system", "content": system.strip()}] if system.strip() else []) + \
                           [m.model_dump() for m in body.messages]
    t0 = time.time_ns()
    mono = time.monotonic()
    usage: dict[str, int] = {}
    answer = ""
    spans: list[dict] = []
    calls = 0
    first_token_ms: int | None = None
    for step in range(MAX_STEPS):
        acc = StreamAcc()
        b = chat_body(body.model, messages, temperature=body.temperature, max_tokens=body.max_tokens,
                      reasoning_effort=body.reasoning_effort, tools=model_tools, top_p=body.top_p, stop=body.stop,
                      thinking_budget=body.thinking_budget, response_format=body.response_format)
        s0 = time.time_ns()
        drop = {k for pid in _LEARNED.get(body.model, set()) for k in _param_key(pid)}
        b = {k: v for k, v in b.items() if k not in drop}
        try:
            async for chunk in _stream_retry(token, b, body.model):
                new = acc.add(chunk)
                if new:
                    if first_token_ms is None:
                        first_token_ms = int((time.monotonic() - mono) * 1000)
                    yield "delta", {"content": new}
        except GatewayError as e:
            code, msg = gateway_text(e)
            spans.append({"kind": "llm", "name": f"model · {step + 1}", "t0": s0, "t1": time.time_ns(), "error": True,
                          "inputs": {"messages": len(messages)}, "outputs": {"error": str(e)[:300]}})
            yield "error", {"code": code, "message": msg, "detail": str(e)[:300]}
            yield "_rec", {"t0": t0, "t1": time.time_ns(), "spans": spans, "answer": answer, "usage": usage,
                           "error": True, "messages": messages}
            return
        usage = merge_usage(usage, acc.usage)
        answer += acc.text
        tcs = acc.tool_calls()
        spans.append({"kind": "llm", "name": f"model · {step + 1}", "t0": s0, "t1": time.time_ns(),
                      "inputs": {"messages": len(messages), "tools": len(model_tools)},
                      "outputs": {"text": acc.text[:2000], "tool_calls": [c["name"] for c in tcs], "usage": acc.usage}})
        if not tcs:
            break
        messages.append({"role": "assistant", "content": acc.text or None,
                         "tool_calls": [{"id": c["id"], "type": "function",
                                         "function": {"name": c["name"], "arguments": c["arguments"]}} for c in tcs]})
        for c in tcs:
            calls += 1
            where = index.get(c["name"]) or {"kind": "unknown", "raw": c["name"], "label": "?"}
            try:
                args = json.loads(c["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            yield "tool_call", {"id": c["id"], "name": where["raw"], "source": where.get("source"),
                                "label": where.get("label"), "arguments": args}
            c0 = time.time_ns()
            if where["kind"] == "function_def":
                text, err = "이 함수는 정의만 있어 실행하지 않았습니다. 받은 인수로 무엇을 할지 사용자에게 알려 주세요.", False
                yield "tool_result", {"id": c["id"], "ok": True, "pending": True, "text": "", "ms": 0}
            elif where["kind"] == "mcp":
                try:
                    res = await GW.mcp_call(token, where["url"], where["raw"], args)
                    text, err = mcp_text(res)
                except Exception as e:  # noqa: BLE001 — the model sees the error and can recover
                    text, err = f"도구 호출 실패: {str(e)[:500]}", True
                yield "tool_result", {"id": c["id"], "ok": not err, "text": text[:SHOW_TOOL_TEXT],
                                      "truncated": len(text) > SHOW_TOOL_TEXT, "ms": (time.time_ns() - c0) // 1_000_000}
            elif where["kind"] == "workspace" and ws is not None:
                try:
                    text, err = await ws.call(where["raw"], args)
                except Exception as e:  # noqa: BLE001
                    text, err = f"작업 공간 호출 실패: {str(e)[:500]}", True
                yield "tool_result", {"id": c["id"], "ok": not err, "text": text[:SHOW_TOOL_TEXT], "workspace": True,
                                      "truncated": len(text) > SHOW_TOOL_TEXT, "ms": (time.time_ns() - c0) // 1_000_000}
            else:
                text, err = f"알 수 없는 도구: {c['name']}", True
                yield "tool_result", {"id": c["id"], "ok": False, "text": text, "ms": 0}
            spans.append({"kind": "tool", "name": where["raw"], "t0": c0, "t1": time.time_ns(), "error": err,
                          "inputs": args, "outputs": {"text": text[:4000]}})
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": text[:MAX_TOOL_TEXT]})
    latency = int((time.monotonic() - mono) * 1000)
    yield "done", {"latency_ms": latency, "first_token_ms": first_token_ms, "usage": usage, "tool_calls": calls,
                   "steps": len([s for s in spans if s["kind"] == "llm"])}
    yield "_rec", {"t0": t0, "t1": time.time_ns(), "spans": spans, "answer": answer, "usage": usage, "error": False,
                   "messages": messages}


@router.post("/chat", operation_id="playground_chat")
async def chat(body: ChatIn, x: Ctx = Depends(ctx)):
    """One answer (SSE): delta · tool_call · tool_result · done · trace · error."""
    p = await _project(x, body.project_key)
    token = _token(x)
    mi = await _model_item(x, p, body.model)
    model_tools, index = await build_tools(token, body.tools, body.functions, body.workspace)
    if body.workspace and not body.session_id:
        body.session_id = f"pg-{uuid.uuid4().hex[:12]}"
    ws = workspace_session(x, p, body.session_id) if body.workspace else None

    async def gen():
        rec = None
        try:
            if ws is not None:
                yield sse("workspace", {"session_id": body.session_id})
            async for ev, data in run_turn(x, body, model_tools, index, ws):
                if ev == "_rec":
                    rec = data
                    continue
                if ev == "done":
                    data["cost"] = estimate_cost(mi.get("price_in"), mi.get("price_out"), data.get("usage"))
                    data["cost_unit"] = "DBU"
                yield sse(ev, data)
        except Exception as e:  # noqa: BLE001
            log.exception("playground chat failed")
            yield sse("error", {"code": "INTERNAL", "message": "답을 만들지 못했습니다", "detail": type(e).__name__})
        if rec:
            rec |= {"model": body.model, "project": p["key"]}
            tr = await asyncio.to_thread(TRACER.write, x.email, body.session_id, rec)
            if tr:
                yield sse("trace", tr)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ═══════════════════════════════════════════════════════════════════════════════
# 세션 작업 공간 — Sandbox (system.ai.sandbox MCP) + session folder in the project volume (harness.workspace_tool)
# ═══════════════════════════════════════════════════════════════════════════════
def workspace_session(x: Ctx, p: dict, session_id: str):
    from harness.workspace_tool import HttpTransport, WorkspaceSession, session_dir

    st = get_state().settings
    root = session_dir(st.catalog, st.project_schema(p["key"]), x.email, session_id)
    token = _token(x)
    return WorkspaceSession(root=root, session_id=session_id, io=HttpTransport(_host(), lambda: token))


SESSION_RE = r"^[A-Za-z0-9_-]{4,80}$"


@router.get("/workspace", operation_id="playground_workspace")
async def workspace(project: str, session: str = Query(pattern=SESSION_RE), x: Ctx = Depends(ctx)):
    """Session workspace: state · expiry · files (read from the volume with the caller's token)."""
    p = await _project(x, project)
    ws = workspace_session(x, p, session)
    try:
        status, files = await asyncio.gather(ws.status(), ws.files())
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "WORKSPACE_READ_FAILED", "작업 공간을 읽지 못했습니다", str(e)[:300]) from e
    return {**status, "files": files, "volume_url": f"{_host()}/explore/data/volumes/" + "/".join(ws.root.split("/")[2:5])}


@router.get("/workspace/file", operation_id="playground_workspace_file")
async def workspace_file(project: str, path: str, session: str = Query(pattern=SESSION_RE), x: Ctx = Depends(ctx)):
    from fastapi.responses import Response
    from urllib.parse import quote

    p = await _project(x, project)
    ws = workspace_session(x, p, session)
    try:
        data = await ws.download(path)
    except ValueError as e:
        raise Problem(400, "PATH_INVALID", str(e)) from e
    except FileNotFoundError as e:
        raise not_found("파일") from e
    name = path.rsplit("/", 1)[-1]
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


class WorkspaceEndIn(BaseModel):
    project_key: str
    session_id: str = Field(pattern=SESSION_RE)


@router.post("/workspace/end", operation_id="playground_workspace_end")
async def workspace_end(body: WorkspaceEndIn, x: Ctx = Depends(ctx)):
    """End the session: delete its sandbox (files stay in the volume)."""
    p = await _project(x, body.project_key)
    return await workspace_session(x, p, body.session_id).end()


# ═══════════════════════════════════════════════════════════════════════════════
# attachments — UC volume + ai_parse_document (native)
# ═══════════════════════════════════════════════════════════════════════════════
TEXT_EXT = (".txt", ".md", ".csv", ".json", ".tsv", ".log", ".yaml", ".yml")
PARSE_EXT = (".pdf", ".docx", ".doc", ".pptx", ".ppt", ".png", ".jpg", ".jpeg")
MAX_UPLOAD = 20 * 1024 * 1024


def parse_sql(path: str) -> str:
    p = path.replace("'", "")
    return ("WITH d AS (SELECT ai_parse_document(content) AS doc FROM read_files('" + p + "', format => 'binaryFile')) "
            "SELECT concat_ws('\\n\\n', transform(try_cast(doc:document:elements AS ARRAY<VARIANT>), "
            "e -> coalesce(try_cast(e:content AS STRING), ''))) AS text, try_cast(doc:error_status AS STRING) AS err FROM d")


@router.post("/attachments", operation_id="playground_attach")
async def attach(project_key: str = Form(...), file: UploadFile = File(...), x: Ctx = Depends(ctx)):
    """Text files are read as-is; documents go to the project volume and through ``ai_parse_document``."""
    p = await _project(x, project_key)
    token = _token(x)
    name = re.sub(r"[^\w.\- ()가-힣]", "_", file.filename or "file")[:120]
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise Problem(413, "FILE_TOO_LARGE", "20MB 이하 파일만 붙일 수 있습니다")
    low = name.lower()
    if low.endswith(TEXT_EXT):
        return {"name": name, "text": data.decode("utf-8", errors="replace")[:200000], "parsed": False, "path": None}
    if not low.endswith(PARSE_EXT):
        raise Problem(400, "FILE_TYPE", "PDF · 워드 · 파워포인트 · 이미지 · 텍스트 파일만 붙일 수 있습니다")
    st = get_state()
    user = re.sub(r"[^A-Za-z0-9._-]", "_", x.email.split("@")[0])
    path = f"/Volumes/{st.settings.catalog}/{st.settings.project_schema(p['key'])}/knowledge/_playground/{user}/{uuid.uuid4().hex[:8]}-{name}"
    try:
        await GW.upload(token, path, data)
    except GatewayError as e:
        raise Problem(403 if e.status in (401, 403) else 502, "UPLOAD_FAILED", "과제 문서 폴더에 올리지 못했습니다", str(e)[:300]) from e
    r = await GW.sql(token, st.settings.warehouse_id, parse_sql(path))
    state = ((r or {}).get("status") or {}).get("state")
    if state != "SUCCEEDED":
        err = (((r or {}).get("status") or {}).get("error") or {}).get("message") or state
        raise Problem(502, "PARSE_FAILED", "문서를 읽지 못했습니다", str(err)[:300])
    row = (((r.get("result") or {}).get("data_array")) or [[None, None]])[0]
    text = row[0] or ""
    if not text.strip():
        raise Problem(422, "PARSE_EMPTY", "문서에서 글자를 찾지 못했습니다", str(row[1] or "")[:300])
    return {"name": name, "text": text[:200000], "parsed": True, "path": path, "chars": len(text)}


# ═══════════════════════════════════════════════════════════════════════════════
# examples (빈 상태) · "코드 받기"
# ═══════════════════════════════════════════════════════════════════════════════
def examples(skill_names: set[str], platform_schema_full: str) -> list[dict]:
    """Starter cards — standard skills + managed tools only (nothing project-specific)."""
    sk_path = f"/ai-gateway/skills/?schema={platform_schema_full}"
    items = [
        {"id": "web", "title": "최신 소식 찾아 요약하기", "question": "이번 주 생성형 AI 업계 주요 소식을 3줄로 요약해 줘",
         "system": "출처를 함께 적고, 모르면 모른다고 답합니다.",
         "tools": [{"path": "/ai-gateway/mcp-services/system.ai.web_search", "label": "웹 검색", "tools": ["web_search"]}]},
        {"id": "code", "title": "계산을 코드로 확인하기", "question": "원금 1억을 연 3.5% 복리로 7년 두면 얼마인지 코드로 계산해 줘",
         "system": "계산은 반드시 코드 실행 도구로 확인하고 결과만 간단히 답합니다.",
         "tools": [{"path": "/api/2.0/mcp/functions/system/ai", "label": "기본 함수", "tools": ["system__ai__python_exec"]}]},
        {"id": "data", "title": "사내 데이터에 질문하기", "question": "내가 볼 수 있는 데이터 중 매출과 관련된 표를 알려 줘",
         "system": "데이터 질문은 데이터 조회 도구로 확인한 뒤 답합니다.",
         "tools": [{"path": "/ai-gateway/mcp-services/system.ai.genie_one_mcp", "label": "Genie One",
                    "tools": ["genie_ask", "genie_poll_response", "genie_get_query_result"]}]},
    ]
    for sid, title, q in (("document-summary", "문서 요약 스킬 써 보기", "아래 글을 문서 요약 스킬로 정리해 줘:\n"),
                          ("ko-en-translation", "번역 스킬 써 보기", "다음 문장을 자연스러운 영어로 옮겨 줘: 다음 주 화요일 회의를 30분 앞당기겠습니다.")):
        if sid in skill_names:
            items.append({"id": sid, "title": title, "question": q,
                          "system": f"먼저 load_skill(full_name=\"{platform_schema_full}.{sid}\") 로 스킬을 불러와 그 절차를 따릅니다.",
                          "tools": [{"path": sk_path, "label": "표준 스킬", "tools": list(SKILL_TOOLS)}]})
    return items


@router.get("/examples", operation_id="playground_examples")
async def get_examples(x: Ctx = Depends(ctx)):
    st = get_state()
    return {"items": examples({s.get("name") for s in st.skills_catalog}, st.settings.platform_schema_full)}


class CodeIn(BaseModel):
    project_key: str
    model: str
    system: str | None = Field(default=None, max_length=20000)
    question: str | None = Field(default=None, max_length=4000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    stop: list[str] = Field(default=[], max_length=4)
    thinking_budget: int | None = Field(default=None, ge=0, le=64000)
    response_format: Literal["text", "json"] | None = None
    max_tokens: int | None = None
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    tools: list[ToolPick] = Field(default=[], max_length=12)
    functions: list[FunctionDef] = Field(default=[], max_length=10)
    skills: list[str] = Field(default=[], max_length=20)
    workspace: bool = False


async def _cfg(body: CodeIn, x: Ctx) -> tuple[dict, dict]:
    p = await _project(x, body.project_key)
    _, _, routed = await _allowed_models(p)
    await _model_item(x, p, body.model)
    for t in body.tools:
        if tool_path_kind(t.path) is None:
            raise Problem(400, "TOOL_PATH_INVALID", "지원하지 않는 도구 주소입니다", t.path[:200])
    cfg = body.model_dump() | {"routed_model": routed}
    cfg["tools"] = [t.model_dump() for t in body.tools]
    cfg["functions"] = [f.model_dump() for f in body.functions]
    return cfg, p


async def code(body: CodeIn, x: Ctx):
    """curl · Python · SQL (ai_query) · notebook source for the current setup (token = placeholder)."""
    cfg, _ = await _cfg(body, x)
    return {"snippets": code_snippets(cfg, _host())}


async def sql_query(body: CodeIn, x: Ctx):
    """Save the ``ai_query`` SQL as the caller's query → open it in the SQL editor (native)."""
    cfg, _ = await _cfg(body, x)
    text = code_snippets(cfg, _host())["sql"]
    st = get_state()
    try:
        q = await GW.api(_token(x), "POST", "/api/2.0/sql/queries", body={"query": {
            "display_name": f"플레이그라운드 일괄 적용 {time.strftime('%m-%d %H:%M')}", "query_text": text,
            "warehouse_id": st.settings.warehouse_id}})
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "QUERY_SAVE_FAILED", "SQL 편집기에 저장하지 못했습니다 — 문장을 복사해 쓰세요", str(e)[:300]) from e
    qid = (q or {}).get("id")
    return {"query_id": qid, "url": f"{_host()}/sql/editor/{qid}" if qid else f"{_host()}/sql/editor"}


async def notebook(body: CodeIn, x: Ctx):
    """Create a notebook in the caller's home folder (Workspace API, caller's token)."""
    cfg, _ = await _cfg(body, x)
    src = code_snippets(cfg, _host())["notebook"]
    path = f"/Users/{x.email}/agent-studio-playground/playground-{time.strftime('%Y%m%d-%H%M%S')}"
    token = _token(x)
    try:
        await GW.api(token, "POST", "/api/2.0/workspace/mkdirs", body={"path": path.rsplit("/", 1)[0]})
        await GW.api(token, "POST", "/api/2.0/workspace/import", body={
            "path": path, "format": "SOURCE", "language": "PYTHON", "overwrite": False,
            "content": base64.b64encode(src.encode()).decode()})
    except Exception as e:  # noqa: BLE001 — e.g. the app has no workspace scope → download instead
        raise Problem(502, "NOTEBOOK_FAILED", "노트북을 만들지 못했습니다 — 파일로 내려받아 가져오세요", str(e)[:300],
                      download=src) from e
    st = await GW.api(token, "GET", "/api/2.0/workspace/get-status", query={"path": path})
    oid = (st or {}).get("object_id")
    return {"path": path, "url": f"{_host()}/editor/notebooks/{oid}" if oid else f"{_host()}/#workspace{path}"}


class SaveIn(CodeIn):
    display_name: str = Field(min_length=1, max_length=80)
    template_id: str = "business-data-assistant"


WORKSPACE_TOOL = {"kind": "sandbox", "id": "workspace", "auth": "user", "risk": "write", "approval": "none",
                  "description": "대화마다 격리된 실행 환경 · 파일 폴더(작업 공간)에서 코드 · 셸을 실행하고 파일을 남긴다"}


def apply_playground(raw: dict, cfg: dict, project_service: str) -> tuple[dict, list[str]]:
    """Template spec → playground settings (model · instructions · tools · skills). Returns the spec + notes."""
    spec = json.loads(json.dumps(raw))
    s = spec["spec"]
    notes: list[str] = []
    s["model"] = {**(s.get("model") or {}), "service": cfg["model"] if cfg["model"] else project_service}
    if cfg.get("max_tokens"):
        s["model"]["max_tokens"] = max(64, min(int(cfg["max_tokens"]), 32000))
    if cfg.get("temperature") is not None and not cfg.get("reasoning_effort"):
        s["model"]["temperature"] = float(cfg["temperature"])
    s["instructions"] = {"text": cfg.get("system") or ""}
    tools, skipped = spec_tools(cfg.get("tools") or [])
    if cfg.get("workspace"):
        tools.append(dict(WORKSPACE_TOOL))
    s["tools"] = tools
    if skipped:
        notes.append("옮기지 못한 도구: " + ", ".join(skipped[:6]) + " — AI 검색은 지식 블록, UC 연결은 연결 메뉴에서 등록 후 붙입니다")
    if cfg.get("functions"):
        notes.append("함수 정의는 시험용이라 옮기지 않았습니다 — UC 함수로 만들어 붙이세요")
    if cfg.get("skills"):
        s["skills"] = [{"ref": r, "loading": "progressive"} for r in cfg["skills"]]
    return spec, notes


async def save_agent(body: SaveIn, x: Ctx):
    """"에이전트로 저장" — the current setup becomes a new agent draft (builder create + draft save)."""
    from agent_spec import validate_spec

    from backend.modules.builder import NewAgent, create_agent

    cfg, p = await _cfg(body, x)
    svc, _, _ = await _allowed_models(p)
    name = slug(body.display_name)
    base = name
    created = None
    for i in range(1, 6):  # name taken → -2, -3 …
        try:
            created = await create_agent(NewAgent(project_key=p["key"], template_id=body.template_id, name=name,
                                                  display_name=body.display_name, prompt=body.system or "", skills=[],
                                                  description="플레이그라운드에서 저장"), x)
            break
        except Problem as e:
            if e.code != "AGENT_EXISTS":
                raise
            name = f"{base[:44]}-{i + 1}"
    if created is None:
        raise Problem(409, "AGENT_EXISTS", "같은 이름의 에이전트가 이미 있습니다", base)
    a = created["agent"]
    spec, notes = apply_playground(a["draft_spec"], cfg, svc)
    before = validate_spec(a["draft_spec"])
    after = validate_spec(spec)
    had = {(e.rule, e.message) for e in before.errors}
    new_errors = [e for e in after.errors if (e.rule, e.message) not in had]
    if new_errors and spec["spec"]["model"]["service"] != svc:  # model override refused → project service
        spec["spec"]["model"]["service"] = svc
        notes.append("이 모델은 에이전트에 바로 쓸 수 없어 과제 기본 모델로 저장했습니다")
        after = validate_spec(spec)
        new_errors = [e for e in after.errors if (e.rule, e.message) not in had]
    if new_errors:
        bad = {e.loc.split(".")[2] for e in new_errors if e.loc.startswith("spec.tools.") and len(e.loc.split(".")) > 2}
        if bad:
            keep = [t for i, t in enumerate(spec["spec"]["tools"]) if str(i) not in bad]
            notes.append(f"붙일 수 없는 도구 {len(spec['spec']['tools']) - len(keep)}개는 뺐습니다")
            spec["spec"]["tools"] = keep
            after = validate_spec(spec)
    async with get_state().engine.begin() as conn:
        await repo.save_draft(conn, a["id"], spec)
        await audit.record(conn, actor=x.email, action="playground.save_agent", target_type="agent", target_id=a["id"],
                           project_id=p["id"], detail={"model": cfg["model"], "tools": len(spec["spec"]["tools"])})
    return {"agent_id": a["id"], "name": name, "notes": notes, "validation": after.model_dump(),
            "open": f"/agents/{a['id']}/build"}


async def code_project(body: CodeIn, framework: str = "openai-agents", x: Ctx = None):
    """Agent Bricks CLI project overlay (LangGraph · OpenAI Agents SDK) as a zip — reuses the builder export."""
    import zipfile

    from fastapi.responses import Response

    from agent_spec import ProjectContext, build_spec
    from backend.modules.authoring import export_files

    if framework not in ("langgraph", "openai-agents"):
        raise Problem(400, "FRAMEWORK_NOT_ALLOWED", "LangGraph · OpenAI Agents SDK 만 내보낼 수 있습니다")
    cfg, p = await _cfg(body, x)
    st = get_state()
    svc, _, _ = await _allowed_models(p)
    t = st.templates.get("business-data-assistant") or next(iter(st.templates.values()))
    pctx = ProjectContext(key=p["key"], catalog=st.settings.catalog, platform_schema=st.settings.platform_schema,
                          schema_prefix=st.settings.project_schema_prefix, data_class=p["data_class"])
    raw = build_spec(t, pctx, name="playground-agent", display_name="플레이그라운드 에이전트", prompt_text=body.system or "",
                     skills=[])
    spec, _ = apply_playground(raw, cfg, svc)
    files = export_files(spec, framework)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, c in files.items():
            z.writestr(n, c)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="playground-{framework}.zip"'})


class ExportIn(CodeIn):
    target: Literal["agent", "cli", "snippets", "sql_editor", "notebook"]
    display_name: str | None = Field(default=None, max_length=80)
    template_id: str = "business-data-assistant"
    framework: Literal["langgraph", "openai-agents"] = "openai-agents"


@router.post("/export", operation_id="playground_export")
async def export(body: ExportIn, x: Ctx = Depends(ctx)):
    """"코드 받기" — agent (Spec draft → workspace) · cli (Agent Bricks CLI zip) · snippets (curl · Python · SQL ·
    notebook text) · sql_editor (saved ai_query) · notebook (workspace notebook)."""
    base = CodeIn(**body.model_dump(include=set(CodeIn.model_fields)))
    if body.target == "agent":
        if not body.display_name:
            raise Problem(400, "NAME_REQUIRED", "에이전트 이름을 적어 주세요")
        r = await save_agent(SaveIn(**base.model_dump(), display_name=body.display_name, template_id=body.template_id), x)
        from fastapi.responses import JSONResponse

        return JSONResponse(r, status_code=201)
    if body.target == "cli":
        return await code_project(base, body.framework, x)
    if body.target == "sql_editor":
        return await sql_query(base, x)
    if body.target == "notebook":
        return await notebook(base, x)
    return await code(base, x)


def can_play(x: Ctx, project: dict) -> bool:
    return bool(project_roles(x, project) & {"owners", "developers", "admin"})
