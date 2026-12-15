"""세션 작업 공간 — an agent works with files · shell · code during a conversation, on Databricks-native parts only.

| piece                 | Databricks                                                                       |
|-----------------------|----------------------------------------------------------------------------------|
| execution             | Databricks Sandbox through the Unity Gateway MCP ``system.ai.sandbox`` (``run_code``) |
|                       | — caller identity, Gateway policy · tracing apply, one sandbox per session        |
| files                 | a session folder in the project's UC volume (mounted at ``/Volumes`` inside the  |
|                       | sandbox), listed · read · written with the Files API (UC volume permissions)      |
| session record        | ``.session.json`` in that folder (sandbox id · created · expires) — no app table  |
| expiry                | the sandbox stops on its own (24 h after start · idle timeout); the folder shows  |
|                       | "만료" after ``expires_at`` and ``end()`` deletes the sandbox                      |

The model sees four tools: ``workspace_run`` (Python · shell in the session folder), ``workspace_files``,
``workspace_read``, ``workspace_write``. The same class serves the shell playground (``backend.modules.playground``)
and the shared runtime (``build_workspace_tools`` for a Spec tool ``kind: sandbox``).

Transport is injected (``Transport``) so the logic is unit-tested without the network.
"""

from __future__ import annotations

import json
import posixpath
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

SANDBOX_MCP = "/ai-gateway/mcp-services/system.ai.sandbox"
MANIFEST = ".session.json"
TTL_S = 24 * 3600  # Sandbox hard stop: 24 h after each start (docs: sandbox usage guide)
MAX_READ = 20000
MAX_WRITE = 2 * 1024 * 1024
MAX_OUT = 20000
TOOL_NAMES = ("workspace_run", "workspace_files", "workspace_read", "workspace_write")
_SEG = re.compile(r"[^A-Za-z0-9._-]")


# ═══════════════════════════════════════════════════════════════════════════════
# pure rules
# ═══════════════════════════════════════════════════════════════════════════════
def session_dir(catalog: str, schema: str, user_email: str, session_id: str, volume: str = "knowledge") -> str:
    """``/Volumes/<c>/<s>/knowledge/_sessions/<user>/<session>`` — one folder per user · conversation."""
    user = _SEG.sub("_", user_email.split("@")[0])[:64] or "user"
    sid = _SEG.sub("_", session_id)[:80] or "session"
    for part in (catalog, schema, volume):
        if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$", part):
            raise ValueError(f"invalid UC name part: {part!r}")
    return f"/Volumes/{catalog}/{schema}/{volume}/_sessions/{user}/{sid}"


def safe_path(root: str, rel: str) -> str:
    """Relative path inside the session folder → absolute path. Escapes (``..`` · absolute) are refused."""
    rel = (rel or "").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or "\x00" in rel:
        raise ValueError("작업 공간 안의 상대 경로를 적어 주세요 (예: report/summary.md)")
    full = posixpath.normpath(posixpath.join(root, rel))
    if full != root and not full.startswith(root + "/"):
        raise ValueError("작업 공간 밖의 경로는 쓸 수 없습니다")
    if posixpath.basename(full) == MANIFEST:
        raise ValueError("작업 공간 기록 파일은 바꿀 수 없습니다")
    return full


def _q(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def wrap_code(code: str, language: str, root: str) -> str:
    """Run in the session folder (created if missing) — the folder is the shared file area."""
    if language == "sh":
        return f"mkdir -p {_q(root)} && cd {_q(root)} && {{\n{code}\n}}"
    return f"import os as _os\n_os.makedirs({root!r}, exist_ok=True)\n_os.chdir({root!r})\n{code}"


def new_manifest(session_id: str, now: float | None = None) -> dict[str, Any]:
    t = time.time() if now is None else now
    return {"session_id": session_id, "sandbox_id": None, "created_at": t, "expires_at": t + TTL_S, "ended": False,
            "runs": 0}


def state_of(m: dict | None, now: float | None = None) -> str:
    """none · ready (no sandbox yet) · running · ended · expired."""
    if not m:
        return "none"
    t = time.time() if now is None else now
    if m.get("ended"):
        return "ended"
    if t >= float(m.get("expires_at") or 0):
        return "expired"
    return "running" if m.get("sandbox_id") else "ready"


def files_view(entries: list[dict], root: str) -> list[dict]:
    """Files API directory entries → [{path (relative), size, modified, dir}] without the manifest."""
    out = []
    for e in entries:
        p = (e.get("path") or "").rstrip("/")
        rel = p[len(root):].lstrip("/") if p.startswith(root) else posixpath.basename(p)
        if not rel or rel == MANIFEST:
            continue
        out.append({"path": rel, "size": e.get("file_size"), "modified": e.get("last_modified"),
                    "dir": bool(e.get("is_directory"))})
    return sorted(out, key=lambda f: (not f["dir"], f["path"]))


def run_output(result: dict) -> tuple[str, bool, str | None]:
    """MCP ``run_code`` result → (text, is_error, sandbox_id)."""
    sc = result.get("structuredContent") or {}
    text = sc.get("output")
    if text is None:
        text = "\n".join(c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text")
    err = bool(result.get("isError")) or (sc.get("outcome") not in (None, "succeeded"))
    if sc.get("exit_code") not in (None, 0):
        err = True
    return (text or "")[:MAX_OUT], err, sc.get("sandbox_id")


def is_gone(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in ("not found", "does not exist", "not owned", "deleted", "stopped", "no such sandbox"))


TOOL_SPECS: list[dict[str, Any]] = [
    {"name": "workspace_run",
     "description": "이 대화의 작업 공간(격리된 실행 환경)에서 Python 또는 셸 코드를 실행한다. 현재 폴더가 작업 공간 폴더라 "
                    "여기에 만든 파일은 사용자가 내려받을 수 있다. 같은 대화에서는 Python 변수가 이어진다.",
     "parameters": {"type": "object", "properties": {
         "code": {"type": "string", "description": "실행할 코드 또는 셸 명령"},
         "language": {"type": "string", "enum": ["python", "sh"], "description": "python(기본) 또는 sh"}},
         "required": ["code"]}},
    {"name": "workspace_files", "description": "작업 공간 폴더의 파일 목록(경로 · 크기)을 본다.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "workspace_read", "description": "작업 공간의 글자 파일 하나를 읽는다 (앞 2만 자).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "작업 공간 안의 상대 경로"}},
                    "required": ["path"]}},
    {"name": "workspace_write", "description": "작업 공간에 글자 파일을 쓴다 (있으면 덮어씀). 사용자가 내려받을 결과물을 남길 때.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string", "description": "작업 공간 안의 상대 경로 (예: out/report.md)"},
         "content": {"type": "string", "description": "파일 내용"}}, "required": ["path", "content"]}},
]


# ═══════════════════════════════════════════════════════════════════════════════
# session
# ═══════════════════════════════════════════════════════════════════════════════
class Transport(Protocol):
    async def mcp_call(self, name: str, args: dict) -> dict: ...  # system.ai.sandbox tools/call → result
    async def get(self, path: str) -> bytes | None: ...  # Files API download (None = missing)
    async def put(self, path: str, data: bytes) -> None: ...  # Files API upload (overwrite)
    async def ls(self, path: str) -> list[dict]: ...  # Files API directory contents ([] = missing)
    async def mkdirs(self, path: str) -> None: ...


@dataclass
class WorkspaceSession:
    root: str
    session_id: str
    io: Transport

    async def manifest(self) -> dict | None:
        raw = await self.io.get(f"{self.root}/{MANIFEST}")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    async def _save(self, m: dict) -> None:
        await self.io.put(f"{self.root}/{MANIFEST}", json.dumps(m).encode())

    async def _ensure(self) -> dict:
        m = await self.manifest()
        st = state_of(m)
        if st in ("none", "expired", "ended"):
            await self.io.mkdirs(self.root)
            m = new_manifest(self.session_id) | ({"previous_sandbox": m.get("sandbox_id")} if m else {})
            await self._save(m)
        return m  # type: ignore[return-value]

    async def run(self, code: str, language: str = "python") -> tuple[str, bool]:
        if language not in ("python", "sh"):
            language = "python"
        if not (code or "").strip():
            return "실행할 코드가 없습니다", True
        m = await self._ensure()
        args = {"code": wrap_code(code, language, self.root), "language": language}
        if m.get("sandbox_id"):
            args["sandbox_id"] = m["sandbox_id"]
        res = await self.io.mcp_call("run_code", args)
        text, err, sbx = run_output(res)
        if err and m.get("sandbox_id") and is_gone(text):  # stopped / removed → a fresh sandbox, same folder
            args.pop("sandbox_id", None)
            res = await self.io.mcp_call("run_code", args)
            text, err, sbx = run_output(res)
        if sbx and sbx != m.get("sandbox_id"):
            m["sandbox_id"] = sbx
        m["runs"] = int(m.get("runs") or 0) + 1
        m["last_run_at"] = time.time()
        await self._save(m)
        return text, err

    async def files(self) -> list[dict]:
        out: list[dict] = []
        stack = [self.root]
        while stack and len(out) < 500:
            d = stack.pop()
            for f in files_view(await self.io.ls(d), self.root):
                out.append(f)
                if f["dir"]:
                    stack.append(f"{self.root}/{f['path']}")
        return sorted(out, key=lambda f: f["path"])

    async def read(self, rel: str) -> str:
        raw = await self.io.get(safe_path(self.root, rel))
        if raw is None:
            raise FileNotFoundError(rel)
        return raw[:MAX_READ * 4].decode("utf-8", errors="replace")[:MAX_READ]

    async def download(self, rel: str) -> bytes:
        raw = await self.io.get(safe_path(self.root, rel))
        if raw is None:
            raise FileNotFoundError(rel)
        return raw

    async def write(self, rel: str, content: str) -> str:
        data = (content or "").encode()
        if len(data) > MAX_WRITE:
            raise ValueError("2MB 이하만 쓸 수 있습니다")
        full = safe_path(self.root, rel)
        await self._ensure()
        await self.io.mkdirs(posixpath.dirname(full))
        await self.io.put(full, data)
        return full[len(self.root) + 1:]

    async def status(self) -> dict:
        m = await self.manifest()
        return {"state": state_of(m), "sandbox_id": (m or {}).get("sandbox_id"), "created_at": (m or {}).get("created_at"),
                "expires_at": (m or {}).get("expires_at"), "runs": (m or {}).get("runs", 0), "root": self.root}

    async def end(self) -> dict:
        """Delete the sandbox (compute + sandbox-local state); the files in the volume stay until removed."""
        m = await self.manifest()
        if not m:
            return {"state": "none"}
        if m.get("sandbox_id") and not m.get("ended"):
            try:
                await self.io.mcp_call("delete_sandbox", {"sandbox_id": m["sandbox_id"]})
            except Exception:  # noqa: BLE001 — already gone
                pass
        m["ended"] = True
        m["ended_at"] = time.time()
        await self._save(m)
        return {"state": "ended"}

    async def call(self, name: str, args: dict) -> tuple[str, bool]:
        """Dispatch one model tool call → (text for the model, error flag)."""
        try:
            if name == "workspace_run":
                return await self.run(str(args.get("code") or ""), str(args.get("language") or "python"))
            if name == "workspace_files":
                fs = await self.files()
                if not fs:
                    return "작업 공간이 비어 있습니다", False
                return "\n".join(f"{f['path']}{'/' if f['dir'] else ''}  {f['size'] or ''}" for f in fs), False
            if name == "workspace_read":
                return await self.read(str(args.get("path") or "")), False
            if name == "workspace_write":
                p = await self.write(str(args.get("path") or ""), str(args.get("content") or ""))
                return f"저장했습니다: {p}", False
        except FileNotFoundError as e:
            return f"파일이 없습니다: {e}", True
        except ValueError as e:
            return str(e), True
        return f"알 수 없는 작업 공간 도구: {name}", True


# ═══════════════════════════════════════════════════════════════════════════════
# HTTP transport (caller token) · LangChain tools for the shared runtime
# ═══════════════════════════════════════════════════════════════════════════════
class HttpTransport:
    """Files API + Unity Gateway MCP with a bearer token (the request user's)."""

    def __init__(self, host: str, token_fn: Callable[[], Awaitable[str] | str]) -> None:
        self.host = host.rstrip("/")
        self._token_fn = token_fn

    async def _h(self) -> dict[str, str]:
        t = self._token_fn()
        if hasattr(t, "__await__"):
            t = await t  # type: ignore[assignment]
        return {"Authorization": f"Bearer {t}"}

    async def mcp_call(self, name: str, args: dict) -> dict:
        import httpx

        h = await self._h() | {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        url = self.host + SANDBOX_MCP
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(url, headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "agent-studio-workspace", "version": "0.1"}}})
            r.raise_for_status()
            sid = r.headers.get("mcp-session-id")
            hh = h | ({"Mcp-Session-Id": sid} if sid else {})
            await c.post(url, headers=hh, json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            r = await c.post(url, headers=hh, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                    "params": {"name": name, "arguments": args}})
            r.raise_for_status()
        msg = _rpc(r)
        if "error" in msg:
            return {"isError": True, "content": [{"type": "text", "text": (msg["error"] or {}).get("message", "MCP error")}]}
        return msg.get("result") or {}

    async def get(self, path: str) -> bytes | None:
        import httpx
        from urllib.parse import quote

        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.get(f"{self.host}/api/2.0/fs/files{quote(path)}", headers=await self._h())
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.content

    async def put(self, path: str, data: bytes) -> None:
        import httpx
        from urllib.parse import quote

        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.put(f"{self.host}/api/2.0/fs/files{quote(path)}?overwrite=true", content=data,
                            headers=await self._h() | {"Content-Type": "application/octet-stream"})
        r.raise_for_status()

    async def ls(self, path: str) -> list[dict]:
        import httpx
        from urllib.parse import quote

        out, token = [], None
        async with httpx.AsyncClient(timeout=60) as c:
            for _ in range(10):
                r = await c.get(f"{self.host}/api/2.0/fs/directories{quote(path)}", headers=await self._h(),
                                params={"page_token": token} if token else None)
                if r.status_code == 404:
                    return []
                r.raise_for_status()
                d = r.json()
                out += d.get("contents") or []
                token = d.get("next_page_token")
                if not token:
                    break
        return out

    async def mkdirs(self, path: str) -> None:
        import httpx
        from urllib.parse import quote

        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.put(f"{self.host}/api/2.0/fs/directories{quote(path)}", headers=await self._h())
        if r.status_code not in (200, 201, 204, 409):
            r.raise_for_status()


def _rpc(r) -> dict:
    if "text/event-stream" in r.headers.get("content-type", ""):
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
        return {"error": {"message": "empty SSE response"}}
    return r.json()


def for_user_client(user_client, root: str, session_id: str) -> WorkspaceSession:
    """Session bound to a per-request OBO ``WorkspaceClient`` (shared runtime)."""
    def token() -> str:
        h = user_client.config.authenticate()
        return (h.get("Authorization") or "").removeprefix("Bearer ")

    return WorkspaceSession(root=root, session_id=session_id, io=HttpTransport(user_client.config.host, token))


async def build_workspace_tools(session: WorkspaceSession) -> list:
    """LangChain tools for the shared runtime (Spec tool ``kind: sandbox``). Wire-up lives in ``runner.build_tools``."""
    from langchain_core.tools import StructuredTool

    async def _run(code: str, language: str = "python") -> str:
        text, err = await session.run(code, language)
        return ("[오류] " if err else "") + text

    async def _files() -> str:
        return (await session.call("workspace_files", {}))[0]

    async def _read(path: str) -> str:
        return (await session.call("workspace_read", {"path": path}))[0]

    async def _write(path: str, content: str) -> str:
        return (await session.call("workspace_write", {"path": path, "content": content}))[0]

    fns = {"workspace_run": _run, "workspace_files": _files, "workspace_read": _read, "workspace_write": _write}
    return [StructuredTool.from_function(coroutine=fns[s["name"]], name=s["name"], description=s["description"])
            for s in TOOL_SPECS]
