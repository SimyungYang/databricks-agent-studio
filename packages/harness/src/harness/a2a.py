"""A2A (Agent2Agent) protocol — client · Agent Card · server helpers (shell gateway, harness runtime, Jobs).

Protocol: A2A **1.0** (https://a2a-protocol.org/latest/specification/, proto ``a2aproject/A2A specification/a2a.proto``).
- Agent Card at ``/.well-known/agent-card.json`` — ``supportedInterfaces[{url, protocolBinding, protocolVersion}]``
- JSON-RPC methods ``SendMessage`` · ``SendStreamingMessage`` · ``GetTask`` · ``CancelTask`` (PascalCase),
  HTTP+JSON paths ``/message:send`` · ``/message:stream`` · ``/tasks/{id}`` · ``/tasks/{id}:cancel``
- ProtoJSON enums: ``ROLE_USER`` · ``TASK_STATE_COMPLETED`` …, Part = exactly one of ``text`` · ``raw`` · ``url`` · ``data``
- Header ``A2A-Version: 1.0``
Readers also accept **0.3** agents (top-level ``url``, ``message/send``, ``kind`` parts, ``completed`` states), so a
client works with both generations. Databricks has no native A2A call protocol yet (UC agent services = registration
and permissions only, Beta) — this module is the minimal protocol layer, nothing is stored.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Iterator

PROTOCOL_VERSION = "1.0"
LEGACY_VERSION = "0.3"
WELL_KNOWN = "/.well-known/agent-card.json"

# ── enums ─────────────────────────────────────────────────────────────────────────────────
STATES = ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING", "TASK_STATE_COMPLETED", "TASK_STATE_FAILED",
          "TASK_STATE_CANCELED", "TASK_STATE_INPUT_REQUIRED", "TASK_STATE_REJECTED", "TASK_STATE_AUTH_REQUIRED")
TERMINAL = frozenset({"TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED"})
INTERRUPTED = frozenset({"TASK_STATE_INPUT_REQUIRED", "TASK_STATE_AUTH_REQUIRED"})
_LEGACY_STATE = {"submitted": "TASK_STATE_SUBMITTED", "working": "TASK_STATE_WORKING",
                 "completed": "TASK_STATE_COMPLETED", "failed": "TASK_STATE_FAILED", "canceled": "TASK_STATE_CANCELED",
                 "cancelled": "TASK_STATE_CANCELED", "input-required": "TASK_STATE_INPUT_REQUIRED",
                 "rejected": "TASK_STATE_REJECTED", "auth-required": "TASK_STATE_AUTH_REQUIRED"}
STATE_LABEL = {"TASK_STATE_SUBMITTED": "접수", "TASK_STATE_WORKING": "처리 중", "TASK_STATE_COMPLETED": "완료",
               "TASK_STATE_FAILED": "실패", "TASK_STATE_CANCELED": "취소", "TASK_STATE_INPUT_REQUIRED": "사람 입력 대기",
               "TASK_STATE_REJECTED": "거절", "TASK_STATE_AUTH_REQUIRED": "인증 필요"}

# JSON-RPC method names per version; incoming names (either generation) map to one canonical verb.
METHODS = {PROTOCOL_VERSION: {"send": "SendMessage", "stream": "SendStreamingMessage", "get": "GetTask",
                              "cancel": "CancelTask"},
           LEGACY_VERSION: {"send": "message/send", "stream": "message/stream", "get": "tasks/get",
                            "cancel": "tasks/cancel"}}
INCOMING = {"SendMessage": "send", "message/send": "send", "SendStreamingMessage": "stream", "message/stream": "stream",
            "GetTask": "get", "tasks/get": "get", "CancelTask": "cancel", "tasks/cancel": "cancel",
            "ListTasks": "list", "tasks/list": "list", "GetExtendedAgentCard": "card",
            "agent/getAuthenticatedExtendedCard": "card", "SubscribeToTask": "subscribe", "tasks/resubscribe": "subscribe"}

# JSON-RPC error codes (spec 5.4 / 0.3 table)
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
TASK_NOT_FOUND, TASK_NOT_CANCELABLE, PUSH_NOT_SUPPORTED, UNSUPPORTED_OPERATION = -32001, -32002, -32003, -32004
CONTENT_TYPE_NOT_SUPPORTED, INVALID_AGENT_RESPONSE, EXTENDED_CARD_NOT_CONFIGURED = -32005, -32006, -32007


def norm_state(s: Any) -> str:
    """Any generation's state → 1.0 enum name (unknown → TASK_STATE_UNSPECIFIED)."""
    v = str(s or "").strip()
    if v.upper() in STATES:
        return v.upper()
    return _LEGACY_STATE.get(v.lower(), "TASK_STATE_UNSPECIFIED")


def legacy_state(s: str) -> str:
    inv = {v: k for k, v in _LEGACY_STATE.items() if k != "cancelled"}
    return inv.get(norm_state(s), "unknown")


def norm_role(r: Any) -> str:
    v = str(r or "").lower()
    return "ROLE_AGENT" if "agent" in v else "ROLE_USER"


class A2AError(Exception):
    def __init__(self, code: int, message: str, data: Any = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.data, self.status = code, message, data, status


# ── Agent Card ────────────────────────────────────────────────────────────────────────────
def card_url_of(url: str) -> str:
    """Base URL or card URL → card URL (``…/.well-known/agent-card.json`` unless it already ends in ``.json``)."""
    u = url.strip()
    if u.split("?")[0].endswith(".json"):
        return u
    return u.rstrip("/") + WELL_KNOWN


def card_version(card: dict) -> str:
    if card.get("supportedInterfaces"):
        v = str((card["supportedInterfaces"][0] or {}).get("protocolVersion") or PROTOCOL_VERSION)
        return LEGACY_VERSION if v.startswith("0.") else PROTOCOL_VERSION
    return LEGACY_VERSION


def interfaces_of(card: dict) -> list[dict]:
    """[{url, binding, version}] in the card's preference order (1.0 list, or 0.3 url + additionalInterfaces)."""
    out: list[dict] = []
    for i in card.get("supportedInterfaces") or []:
        if i.get("url"):
            out.append({"url": i["url"], "binding": str(i.get("protocolBinding") or "JSONRPC").upper(),
                        "version": str(i.get("protocolVersion") or PROTOCOL_VERSION)})
    if not out and card.get("url"):
        out.append({"url": card["url"], "binding": str(card.get("preferredTransport") or "JSONRPC").upper(),
                    "version": str(card.get("protocolVersion") or "0.3.0")})
        for i in card.get("additionalInterfaces") or []:
            if i.get("url") and i["url"] != card["url"]:
                out.append({"url": i["url"], "binding": str(i.get("transport") or "JSONRPC").upper(),
                            "version": str(card.get("protocolVersion") or "0.3.0")})
    return out


def pick_interface(card: dict) -> dict:
    """JSONRPC first (widest support), then HTTP+JSON. gRPC is not spoken here."""
    ifs = interfaces_of(card)
    for want in ("JSONRPC", "HTTP+JSON"):
        for i in ifs:
            if i["binding"] == want:
                return i | {"version": LEGACY_VERSION if i["version"].startswith("0.") else PROTOCOL_VERSION}
    raise A2AError(UNSUPPORTED_OPERATION, "에이전트 카드에 JSONRPC · HTTP+JSON 주소가 없습니다",
                   [i["binding"] for i in ifs])


def card_summary(card: dict) -> dict:
    """People-readable view of any card (hub · registry)."""
    caps = card.get("capabilities") or {}
    return {"name": card.get("name"), "description": card.get("description") or "", "version": card.get("version"),
            "protocol_version": card_version(card), "provider": (card.get("provider") or {}).get("organization"),
            "streaming": bool(caps.get("streaming")), "interfaces": interfaces_of(card),
            "skills": [{"id": s.get("id"), "name": s.get("name"), "description": s.get("description") or "",
                        "tags": s.get("tags") or [], "examples": s.get("examples") or []}
                       for s in card.get("skills") or []],
            "input_modes": card.get("defaultInputModes") or [], "output_modes": card.get("defaultOutputModes") or [],
            "auth": sorted((card.get("securitySchemes") or {}).keys())}


def databricks_security(host: str) -> tuple[dict, list[dict]]:
    """Databricks OAuth (users: authorization code + PKCE, service principals: client credentials) and plain bearer
    (a Databricks OAuth access token from ``databricks auth token``). Apps ingress validates the token."""
    h = host.rstrip("/")
    if h and not h.startswith("http"):
        h = "https://" + h
    schemes = {
        "databricks_oauth": {"oauth2SecurityScheme": {
            "description": "Databricks OAuth — 사용자(U2M) · 서비스 주체(M2M). 앱 CAN_USE 와 과제 그룹이 필요합니다",
            "flows": {"authorizationCode": {"authorizationUrl": f"{h}/oidc/v1/authorize", "tokenUrl": f"{h}/oidc/v1/token",
                                            "scopes": {"all-apis": "Databricks API"}, "pkceRequired": True},
                      "clientCredentials": {"tokenUrl": f"{h}/oidc/v1/token", "scopes": {"all-apis": "Databricks API"}}},
            "oauth2MetadataUrl": f"{h}/oidc/.well-known/oauth-authorization-server"}},
        "bearer": {"httpAuthSecurityScheme": {"scheme": "Bearer", "bearerFormat": "Databricks OAuth access token",
                                              "description": "Authorization: Bearer <Databricks OAuth 토큰>"}}}
    reqs = [{"schemes": {"databricks_oauth": {"list": ["all-apis"]}}}, {"schemes": {"bearer": {"list": []}}}]
    return schemes, reqs


def build_card(*, name: str, description: str, url: str, version: str, skills: list[dict],
               provider: str = "Agent Studio", provider_url: str = "", host: str = "", streaming: bool = True,
               documentation_url: str | None = None, rest_url: str | None = None,
               input_modes: list[str] | None = None, output_modes: list[str] | None = None) -> dict:
    """A2A 1.0 AgentCard (required: name · description · supportedInterfaces · version · capabilities · default modes
    · skills). ``url`` = JSON-RPC endpoint, ``rest_url`` = HTTP+JSON base (optional)."""
    schemes, reqs = databricks_security(host)
    ifs = [{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": PROTOCOL_VERSION}]
    if rest_url:
        ifs.append({"url": rest_url, "protocolBinding": "HTTP+JSON", "protocolVersion": PROTOCOL_VERSION})
    card: dict[str, Any] = {
        "name": name, "description": description or name, "supportedInterfaces": ifs,
        "provider": {"organization": provider, "url": provider_url or url}, "version": version or "0.0.0",
        "capabilities": {"streaming": streaming, "pushNotifications": False, "extendedAgentCard": False},
        "securitySchemes": schemes, "securityRequirements": reqs,
        "defaultInputModes": input_modes or ["text/plain", "application/json"],
        "defaultOutputModes": output_modes or ["text/plain", "application/json"],
        "skills": [{"id": s.get("id") or s["name"], "name": s["name"], "description": s.get("description") or s["name"],
                    "tags": list(s.get("tags") or []), **({"examples": list(s["examples"])[:5]} if s.get("examples") else {})}
                   for s in skills] or [{"id": "chat", "name": name, "description": description or name, "tags": ["chat"]}]}
    if documentation_url:
        card["documentationUrl"] = documentation_url
    return card


def legacy_card(card: dict) -> dict:
    """1.0 card → 0.3 shape (for 0.3-only clients: top-level ``url`` · ``preferredTransport`` · ``protocolVersion``)."""
    ifs = interfaces_of(card)
    out = {k: v for k, v in card.items() if k not in ("supportedInterfaces", "securityRequirements", "securitySchemes")}
    out |= {"protocolVersion": "0.3.0", "url": ifs[0]["url"] if ifs else "",
            "preferredTransport": ifs[0]["binding"] if ifs else "JSONRPC",
            "additionalInterfaces": [{"url": i["url"], "transport": i["binding"]} for i in ifs],
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}, "security": [{"bearer": []}]}
    return out


# ── messages · parts ──────────────────────────────────────────────────────────────────────
def text_part(text: str, version: str = PROTOCOL_VERSION) -> dict:
    return {"kind": "text", "text": text} if version == LEGACY_VERSION else {"text": text}


def data_part(data: Any, version: str = PROTOCOL_VERSION) -> dict:
    return {"kind": "data", "data": data} if version == LEGACY_VERSION else {"data": data}


def make_message(text: str = "", *, data: Any = None, role: str = "user", context_id: str | None = None,
                 task_id: str | None = None, version: str = PROTOCOL_VERSION, message_id: str | None = None) -> dict:
    parts = ([text_part(text, version)] if text else []) + ([data_part(data, version)] if data is not None else [])
    legacy = version == LEGACY_VERSION
    m: dict[str, Any] = {"messageId": message_id or str(uuid.uuid4()), "parts": parts,
                         "role": (role if role in ("user", "agent") else "user") if legacy else norm_role(role)}
    if legacy:
        m["kind"] = "message"
    if context_id:
        m["contextId"] = context_id
    if task_id:
        m["taskId"] = task_id
    return m


def part_text(p: dict) -> str | None:
    if "text" in p and (p.get("kind") in (None, "text")):
        return str(p["text"])
    return None


def parts_text(parts: list[dict] | None) -> str:
    return "\n".join(t for t in (part_text(p) for p in parts or []) if t)


def parts_data(parts: list[dict] | None) -> list[Any]:
    return [p["data"] for p in parts or [] if "data" in p and p.get("kind") in (None, "data")]


def parse_incoming(params: dict) -> dict:
    """SendMessage params (either generation) → {text, data, context_id, task_id, message_id, config}."""
    if not isinstance(params, dict) or not isinstance(params.get("message"), dict):
        raise A2AError(INVALID_PARAMS, "params.message 가 필요합니다")
    m = params["message"]
    parts = m.get("parts")
    if not isinstance(parts, list) or not parts:
        raise A2AError(INVALID_PARAMS, "message.parts 가 비었습니다")
    for p in parts:
        if not isinstance(p, dict):
            raise A2AError(INVALID_PARAMS, "part 형식이 잘못되었습니다")
        if ("raw" in p or "url" in p or p.get("kind") == "file") and "text" not in p and "data" not in p:
            raise A2AError(CONTENT_TYPE_NOT_SUPPORTED, "파일 part 는 아직 받지 않습니다 — text · data 로 보내세요")
    data = parts_data(parts)
    return {"text": parts_text(parts), "data": data[0] if len(data) == 1 else (data or None),
            "context_id": m.get("contextId"), "task_id": m.get("taskId"), "message_id": m.get("messageId"),
            "config": params.get("configuration") or {}}


# ── tasks · events (server side) ──────────────────────────────────────────────────────────
def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def status_json(state: str, text: str | None = None, *, data: Any = None, version: str = PROTOCOL_VERSION,
                context_id: str | None = None, task_id: str | None = None) -> dict:
    st: dict[str, Any] = {"state": norm_state(state) if version != LEGACY_VERSION else legacy_state(state),
                          "timestamp": _now_iso()}
    if text or data is not None:
        st["message"] = make_message(text or "", data=data, role="agent", version=version, context_id=context_id,
                                     task_id=task_id)
    return st


def artifact_json(text: str, *, name: str = "answer", artifact_id: str | None = None, data: Any = None,
                  version: str = PROTOCOL_VERSION) -> dict:
    parts = ([text_part(text, version)] if text else []) + ([data_part(data, version)] if data is not None else [])
    return {"artifactId": artifact_id or f"{name}-{uuid.uuid4().hex[:8]}", "name": name, "parts": parts}


def task_json(task_id: str, context_id: str, state: str, *, text: str = "", status_text: str | None = None,
              status_data: Any = None, history: list[dict] | None = None, metadata: dict | None = None,
              version: str = PROTOCOL_VERSION) -> dict:
    t: dict[str, Any] = {"id": task_id, "contextId": context_id,
                         "status": status_json(state, status_text, data=status_data, version=version,
                                               context_id=context_id, task_id=task_id)}
    if text:
        t["artifacts"] = [artifact_json(text, artifact_id=f"answer-{task_id}", version=version)]
    if history:
        t["history"] = history
    if metadata:
        t["metadata"] = metadata
    if version == LEGACY_VERSION:
        t["kind"] = "task"
    return t


def send_result(task: dict, version: str = PROTOCOL_VERSION) -> dict:
    """SendMessageResponse: 1.0 wraps (``{"task": …}``), 0.3 returns the Task itself (``kind: task``)."""
    return task if version == LEGACY_VERSION else {"task": task}


def stream_event(kind: str, body: dict, version: str = PROTOCOL_VERSION) -> dict:
    """StreamResponse — exactly one of task · message · statusUpdate · artifactUpdate (0.3: ``kind`` inline)."""
    if version == LEGACY_VERSION:
        k = {"task": "task", "message": "message", "statusUpdate": "status-update",
             "artifactUpdate": "artifact-update"}[kind]
        return body | {"kind": k}
    return {kind: body}


def status_update(task_id: str, context_id: str, state: str, text: str | None = None, *, data: Any = None,
                  final: bool = False, version: str = PROTOCOL_VERSION) -> dict:
    body: dict[str, Any] = {"taskId": task_id, "contextId": context_id,
                            "status": status_json(state, text, data=data, version=version, context_id=context_id,
                                                  task_id=task_id)}
    if version == LEGACY_VERSION:
        body["final"] = final
    return stream_event("statusUpdate", body, version)


def artifact_update(task_id: str, context_id: str, text: str, *, artifact_id: str, append: bool,
                    last_chunk: bool, version: str = PROTOCOL_VERSION) -> dict:
    body = {"taskId": task_id, "contextId": context_id, "append": append, "lastChunk": last_chunk,
            "artifact": artifact_json(text, artifact_id=artifact_id, version=version)}
    return stream_event("artifactUpdate", body, version)


def rpc_ok(rid: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def rpc_err(rid: Any, code: int, message: str, data: Any = None) -> dict:
    e: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": e}


def version_of_request(method: str, header: str | None) -> str:
    """Reply in the caller's generation: 0.3 method names or ``A2A-Version: 0.3`` / empty header with legacy names."""
    if method in ("message/send", "message/stream", "tasks/get", "tasks/cancel", "tasks/resubscribe",
                  "agent/getAuthenticatedExtendedCard"):
        return LEGACY_VERSION
    if header and header.strip().startswith("0."):
        return LEGACY_VERSION
    return PROTOCOL_VERSION


# ── results (client side) ─────────────────────────────────────────────────────────────────
@dataclass
class A2AResult:
    state: str
    text: str = ""
    task_id: str | None = None
    context_id: str | None = None
    artifacts: list[dict] = field(default_factory=list)
    status_text: str = ""
    status_data: list[Any] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def needs_input(self) -> bool:
        return self.state in INTERRUPTED

    @property
    def output(self) -> str:
        """Text for the next step: answer text, else artifact data as JSON, else the status message."""
        if self.text:
            return self.text
        datas = [d for a in self.artifacts for d in a.get("data") or []]
        if datas:
            return json.dumps(datas[0] if len(datas) == 1 else datas, ensure_ascii=False)
        return self.status_text

    def as_dict(self) -> dict:
        return {"state": self.state, "state_label": STATE_LABEL.get(self.state, self.state), "text": self.text,
                "output": self.output, "task_id": self.task_id, "context_id": self.context_id,
                "artifacts": self.artifacts, "status_text": self.status_text, "status_data": self.status_data,
                "needs_input": self.needs_input}


def _artifacts(task: dict) -> list[dict]:
    return [{"id": a.get("artifactId"), "name": a.get("name"), "text": parts_text(a.get("parts")),
             "data": parts_data(a.get("parts"))} for a in task.get("artifacts") or []]


def parse_send_result(result: Any) -> A2AResult:
    """SendMessageResponse (1.0 ``{task}``/``{message}`` or 0.3 Task/Message with ``kind``) → A2AResult."""
    if not isinstance(result, dict):
        raise A2AError(INVALID_AGENT_RESPONSE, "에이전트 응답 형식이 잘못되었습니다")
    if "task" in result and isinstance(result["task"], dict):
        return parse_task(result["task"])
    if "message" in result and isinstance(result["message"], dict) and "parts" not in result:
        return parse_message(result["message"])
    if result.get("kind") == "message" or ("parts" in result and "role" in result):
        return parse_message(result)
    if "status" in result:
        return parse_task(result)
    raise A2AError(INVALID_AGENT_RESPONSE, "에이전트 응답에 task · message 가 없습니다")


def parse_message(m: dict) -> A2AResult:
    return A2AResult(state="TASK_STATE_COMPLETED", text=parts_text(m.get("parts")), task_id=m.get("taskId"),
                     context_id=m.get("contextId"),
                     artifacts=[{"id": None, "name": "message", "text": parts_text(m.get("parts")),
                                 "data": parts_data(m.get("parts"))}] if parts_data(m.get("parts")) else [],
                     raw=m)


def parse_task(t: dict) -> A2AResult:
    st = t.get("status") or {}
    sm = st.get("message") or {}
    arts = _artifacts(t)
    text = "\n".join(a["text"] for a in arts if a["text"])
    return A2AResult(state=norm_state(st.get("state")), text=text, task_id=t.get("id"), context_id=t.get("contextId"),
                     artifacts=arts, status_text=parts_text(sm.get("parts")), status_data=parts_data(sm.get("parts")),
                     raw=t)


class StreamAccumulator:
    """Folds StreamResponse events (either generation) into one A2AResult."""

    def __init__(self) -> None:
        self.r = A2AResult(state="TASK_STATE_SUBMITTED")
        self._arts: dict[str, dict] = {}

    def feed(self, ev: dict) -> dict:
        """Returns a normalized event {type: task|message|status|artifact, …}."""
        kind = ev.get("kind")
        if "task" in ev and isinstance(ev["task"], dict) or kind == "task":
            t = ev["task"] if "task" in ev else ev
            p = parse_task(t)
            self.r.task_id, self.r.context_id, self.r.state = p.task_id, p.context_id, p.state
            for a in t.get("artifacts") or []:
                self._arts[a.get("artifactId") or str(len(self._arts))] = a
            return {"type": "task", "state": p.state, "task_id": p.task_id}
        if "message" in ev and isinstance(ev["message"], dict) or kind == "message":
            m = ev["message"] if "message" in ev else ev
            self.r.text += parts_text(m.get("parts"))
            self.r.state = "TASK_STATE_COMPLETED"
            self.r.context_id = self.r.context_id or m.get("contextId")
            return {"type": "message", "text": parts_text(m.get("parts"))}
        if "statusUpdate" in ev or kind == "status-update":
            u = ev.get("statusUpdate") or ev
            st = u.get("status") or {}
            self.r.state = norm_state(st.get("state"))
            self.r.task_id = self.r.task_id or u.get("taskId")
            self.r.context_id = self.r.context_id or u.get("contextId")
            sm = st.get("message") or {}
            if sm:
                self.r.status_text = parts_text(sm.get("parts"))
                self.r.status_data = parts_data(sm.get("parts"))
            return {"type": "status", "state": self.r.state, "text": self.r.status_text}
        if "artifactUpdate" in ev or kind == "artifact-update":
            u = ev.get("artifactUpdate") or ev
            a = u.get("artifact") or {}
            aid = a.get("artifactId") or "answer"
            chunk = parts_text(a.get("parts"))
            if u.get("append") and aid in self._arts:
                parts = list(self._arts[aid].get("parts") or [])
                for p in a.get("parts") or []:  # streamed text chunks continue the last text part
                    if parts and part_text(p) is not None and part_text(parts[-1]) is not None:
                        parts[-1] = dict(parts[-1], text=part_text(parts[-1]) + part_text(p))
                    else:
                        parts.append(p)
                self._arts[aid]["parts"] = parts
            else:
                self._arts[aid] = dict(a)
            self.r.task_id = self.r.task_id or u.get("taskId")
            return {"type": "artifact", "text": chunk, "artifact_id": aid, "last_chunk": bool(u.get("lastChunk"))}
        return {"type": "unknown", "raw": ev}

    def result(self) -> A2AResult:
        arts = _artifacts({"artifacts": list(self._arts.values())})
        if arts:
            self.r.artifacts = arts
            self.r.text = "\n".join(a["text"] for a in arts if a["text"]) or self.r.text
        return self.r


# ── transport ─────────────────────────────────────────────────────────────────────────────
HttpFn = Callable[[str, str, dict | None, dict], tuple[int, bytes]]
"""(method, url_or_path, json_body, headers) → (status, body). Lets the UC connection proxy carry the call."""


def uc_connection_http(user_client, connection: str, base_path: str = "") -> HttpFn:
    """Calls through a UC HTTP connection (``serving_endpoints.http_request`` — credentials stay in UC, the caller
    needs USE CONNECTION). Paths are relative to the connection host; streaming is not available on this path."""
    from databricks.sdk.service.serving import ExternalFunctionRequestHttpMethod as M

    def _do(method: str, url: str, body: dict | None, headers: dict) -> tuple[int, bytes]:
        from urllib.parse import urlparse

        path = urlparse(url).path if url.startswith("http") else url
        hdr = {k: v for k, v in headers.items() if k.lower() != "authorization"}
        try:
            r = user_client.serving_endpoints.http_request(
                connection_name=connection, method=M(method.upper()), path=path or base_path or "/",
                headers=json.dumps(hdr), json=json.dumps(body) if body is not None else None)
        except Exception as e:  # noqa: BLE001 — proxy errors carry the remote status in the message
            msg = str(e)
            raise A2AError(INTERNAL_ERROR, f"UC 연결 {connection} 호출 실패: {msg[:300]}") from e
        raw = r.contents.read() if r.contents is not None else b""
        return 200, raw

    return _do


class A2AClient:
    """Minimal A2A client (sync + async streaming). ``token`` → ``Authorization: Bearer``; ``http`` overrides
    transport (UC connection proxy). The card is read once per client."""

    def __init__(self, card_url: str | None = None, *, card: dict | None = None, token: str | None = None,
                 headers: dict | None = None, timeout: float = 120.0, http: HttpFn | None = None,
                 transport=None, async_transport=None) -> None:
        if not card_url and not card:
            raise ValueError("card_url 또는 card 가 필요합니다")
        self.card_url = card_url_of(card_url) if card_url else None
        self._card = card
        self.token = token
        self.extra = dict(headers or {})
        self.timeout = timeout
        self.http = http
        self._transport, self._atransport = transport, async_transport
        self._rid = 0

    # headers · card
    def headers(self, version: str = PROTOCOL_VERSION, accept: str = "application/json") -> dict:
        h = {"Content-Type": "application/json", "Accept": accept, "A2A-Version": version} | self.extra
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def card(self) -> dict:
        if self._card is None:
            st, raw = self._request("GET", self.card_url or "", None, self.headers())
            if st >= 400:
                raise A2AError(INTERNAL_ERROR, f"에이전트 카드를 읽지 못했습니다 (HTTP {st})", raw[:300].decode("utf-8", "replace"), st)
            try:
                c = json.loads(raw)
            except ValueError as e:
                raise A2AError(INVALID_AGENT_RESPONSE, "에이전트 카드가 JSON 이 아닙니다") from e
            if not isinstance(c, dict) or not c.get("name"):
                raise A2AError(INVALID_AGENT_RESPONSE, "에이전트 카드에 name 이 없습니다")
            self._card = c
        return self._card

    @property
    def endpoint(self) -> dict:
        return pick_interface(self.card())

    def _request(self, method: str, url: str, body: dict | None, headers: dict) -> tuple[int, bytes]:
        if self.http is not None:
            return self.http(method, url, body, headers)
        import httpx

        with httpx.Client(timeout=self.timeout, follow_redirects=True, transport=self._transport) as c:
            r = c.request(method, url, json=body, headers=headers)
            return r.status_code, r.content

    # JSON-RPC / REST
    def _rpc(self, verb: str, params: dict) -> Any:
        ep = self.endpoint
        v = ep["version"]
        if ep["binding"] == "HTTP+JSON":
            return self._rest(verb, params, ep)
        self._rid += 1
        body = {"jsonrpc": "2.0", "id": self._rid, "method": METHODS[v][verb], "params": params}
        st, raw = self._request("POST", ep["url"], body, self.headers(v))
        return self._unwrap(st, raw)

    def _rest(self, verb: str, params: dict, ep: dict) -> Any:
        base = ep["url"].rstrip("/")
        if verb == "send":
            st, raw = self._request("POST", f"{base}/message:send", params, self.headers(ep["version"]))
        elif verb == "get":
            st, raw = self._request("GET", f"{base}/tasks/{params['id']}", None, self.headers(ep["version"]))
        elif verb == "cancel":
            st, raw = self._request("POST", f"{base}/tasks/{params['id']}:cancel", {}, self.headers(ep["version"]))
        else:
            raise A2AError(UNSUPPORTED_OPERATION, f"HTTP+JSON {verb} 미지원")
        if st >= 400:
            raise A2AError(INTERNAL_ERROR, f"HTTP {st}", raw[:300].decode("utf-8", "replace"), st)
        return json.loads(raw or b"{}")

    @staticmethod
    def _unwrap(status: int, raw: bytes) -> Any:
        try:
            d = json.loads(raw or b"{}")
        except ValueError as e:
            raise A2AError(INVALID_AGENT_RESPONSE, f"HTTP {status} — JSON 이 아닌 응답",
                           raw[:300].decode("utf-8", "replace"), status) from e
        if isinstance(d, dict) and d.get("error"):
            e = d["error"]
            raise A2AError(int(e.get("code", INTERNAL_ERROR)), str(e.get("message", "")), e.get("data"), status)
        if status >= 400:
            raise A2AError(INTERNAL_ERROR, f"HTTP {status}", d, status)
        return d.get("result") if isinstance(d, dict) else d

    def send(self, text: str = "", *, data: Any = None, context_id: str | None = None, task_id: str | None = None,
             accepted_output_modes: list[str] | None = None) -> A2AResult:
        v = self.endpoint["version"]
        params: dict[str, Any] = {"message": make_message(text, data=data, context_id=context_id, task_id=task_id, version=v)}
        cfg: dict[str, Any] = {"acceptedOutputModes": accepted_output_modes or ["text/plain", "application/json"]}
        if v == LEGACY_VERSION:
            cfg["blocking"] = True
        params["configuration"] = cfg
        return parse_send_result(self._rpc("send", params))

    def get_task(self, task_id: str, history_length: int | None = None) -> A2AResult:
        p: dict[str, Any] = {"id": task_id}
        if history_length is not None:
            p["historyLength"] = history_length
        return parse_send_result({"task": self._rpc("get", p)} if self.endpoint["version"] != LEGACY_VERSION
                                 else self._rpc("get", p))

    def cancel(self, task_id: str) -> A2AResult:
        r = self._rpc("cancel", {"id": task_id})
        return parse_send_result({"task": r} if isinstance(r, dict) and "status" in r and "kind" not in r else r)

    async def astream(self, text: str = "", *, data: Any = None, context_id: str | None = None,
                      task_id: str | None = None) -> AsyncIterator[dict]:
        """SendStreamingMessage → normalized events; the last one is ``{"type": "result", "result": A2AResult}``.
        Falls back to SendMessage when the card says no streaming (or the transport is the UC proxy)."""
        card = self.card()
        ep = self.endpoint
        if self.http is not None or not (card.get("capabilities") or {}).get("streaming"):
            import asyncio

            r = await asyncio.to_thread(self.send, text, data=data, context_id=context_id, task_id=task_id)
            yield {"type": "status", "state": r.state, "text": r.status_text}
            yield {"type": "result", "result": r}
            return
        import httpx

        v = ep["version"]
        msg = make_message(text, data=data, context_id=context_id, task_id=task_id, version=v)
        if ep["binding"] == "HTTP+JSON":
            url, body = ep["url"].rstrip("/") + "/message:stream", {"message": msg}
        else:
            self._rid += 1
            url, body = ep["url"], {"jsonrpc": "2.0", "id": self._rid, "method": METHODS[v]["stream"],
                                    "params": {"message": msg}}
        acc = StreamAccumulator()
        async with httpx.AsyncClient(timeout=self.timeout, transport=self._atransport) as c:
            async with c.stream("POST", url, json=body, headers=self.headers(v, "text/event-stream")) as r:
                if r.status_code >= 400:
                    raw = await r.aread()
                    self._unwrap(r.status_code, raw)
                ctype = r.headers.get("content-type", "")
                if "event-stream" not in ctype:  # server answered without streaming
                    res = parse_send_result(self._unwrap(r.status_code, await r.aread()))
                    yield {"type": "result", "result": res}
                    return
                async for data_line in _sse_data(r.aiter_lines()):
                    try:
                        d = json.loads(data_line)
                    except ValueError:
                        continue
                    if ep["binding"] != "HTTP+JSON":
                        if d.get("error"):
                            e = d["error"]
                            raise A2AError(int(e.get("code", INTERNAL_ERROR)), str(e.get("message", "")), e.get("data"))
                        d = d.get("result") or {}
                    yield acc.feed(d)
        yield {"type": "result", "result": acc.result()}


async def _sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    buf: list[str] = []
    async for line in lines:
        if line == "":
            if buf:
                yield "\n".join(buf)
                buf = []
            continue
        if line.startswith("data:"):
            buf.append(line[5:].lstrip())
    if buf:
        yield "\n".join(buf)


def iter_sse_data(lines: Iterator[str]) -> Iterator[str]:
    buf: list[str] = []
    for line in lines:
        if line == "":
            if buf:
                yield "\n".join(buf)
                buf = []
            continue
        if line.startswith("data:"):
            buf.append(line[5:].lstrip())
    if buf:
        yield "\n".join(buf)


# ── one-call helpers · harness tool ───────────────────────────────────────────────────────
def _auth_headers(auth: Any) -> tuple[str | None, dict]:
    if auth is None:
        return None, {}
    if isinstance(auth, str):
        return auth.removeprefix("Bearer ").strip() or None, {}
    if isinstance(auth, dict):
        tok = auth.get("token") or auth.get("bearer")
        return (str(tok) if tok else None), {k: v for k, v in (auth.get("headers") or {}).items()}
    raise TypeError("auth 는 토큰 문자열 · {'token', 'headers'} · None")


def a2a_call(agent: str, message: str = "", *, context_id: str | None = None, task_id: str | None = None,
             data: Any = None, auth: Any = None, card: dict | None = None, http: HttpFn | None = None,
             timeout: float = 120.0) -> dict:
    """Call one A2A agent once (blocking SendMessage). ``agent`` = card URL or base URL. ``auth`` = Bearer token
    (user OBO, flow SP M2M) or {'token', 'headers'}. Resume an ``input-required`` task with the same context_id ·
    task_id and the decision in ``data``. Returns A2AResult.as_dict() (+ agent name)."""
    tok, hdr = _auth_headers(auth)
    c = A2AClient(agent if not card else None, card=card, token=tok, headers=hdr, timeout=timeout, http=http)
    r = c.send(message, data=data, context_id=context_id, task_id=task_id)
    return r.as_dict() | {"agent": c.card().get("name")}


def a2a_tool(t: dict, user_client=None, *, token: str | None = None, http: HttpFn | None = None):
    """Spec tool ``kind: a2a`` with ``agent: https://…`` → LangChain StructuredTool (runner.build_tools).

    - ``t['connection']`` set → the call goes through that UC HTTP connection (credentials in UC, USE CONNECTION)
    - else Bearer = ``token`` or the user's OBO token (Databricks-hosted A2A agents: same-workspace Apps)
    Keeps the remote context per tool instance so follow-up questions continue the same A2A conversation."""
    from langchain_core.tools import StructuredTool

    url = str(t.get("agent") or "")
    if not url.startswith("https://"):
        raise ValueError("a2a 도구 agent 는 https:// 카드 주소여야 합니다 (hub:// 는 하위 에이전트)")
    if http is None and t.get("connection") and user_client is not None:
        http = uc_connection_http(user_client, t["connection"])
    if token is None and http is None and user_client is not None:
        try:
            token = user_client.config.token or (user_client.config.authenticate() or {}).get(
                "Authorization", "").removeprefix("Bearer ").strip() or None
        except Exception:  # noqa: BLE001 — anonymous agent
            token = None
    state: dict[str, str | None] = {"context_id": None}

    async def _call(question: str) -> str:
        import asyncio

        try:
            r = await asyncio.to_thread(a2a_call, url, question, context_id=state["context_id"], auth=token,
                                        card=t.get("card"), http=http, timeout=float(t.get("timeout_s") or 120))
        except A2AError as e:
            return f"[A2A 오류 {e.code}] {e.message}"
        state["context_id"] = r.get("context_id") or state["context_id"]
        if r["needs_input"]:
            return f"[{r['state_label']}] {r['status_text'] or r['output']}"
        if r["state"] != "TASK_STATE_COMPLETED":
            return f"[{r['state_label']}] {r['status_text'] or r['output']}"
        return r["output"]

    name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in f"a2a_{t.get('id') or 'agent'}")[:64]
    return StructuredTool.from_function(coroutine=_call, name=name,
                                        description=t.get("description") or "외부 A2A 에이전트에게 일을 맡기고 답을 받는다")
