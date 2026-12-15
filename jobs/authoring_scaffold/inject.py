"""Platform wiring for an Agent Bricks CLI project (ui-plan-v2 5.4.1 "플랫폼 부품").

``agentbricks init`` makes the project; this module adds what Agent Studio needs on top, without importing
the project (pure text in → text out, so the shell's unit tests and the Job use the same code):

- ``agent/studio_spec.py``  values from the Agent Spec / template: model · instructions · pinned skills ·
  knowledge blocks · harness limits (resolved profile) · tools that need approval · project · agent id
- ``agent/studio_platform.py``  framework glue: Skills MCP (request-user identity, only ``load_skill`` ·
  ``get_skill_files``), document search over AI Search with the caller's groups as the ACL filter (POC-27:
  no groups → no search), harness limits (LangGraph middleware · OpenAI ``max_turns``)
- ``agent/agent.py``  a few anchored edits that call the two files. Every anchor must match exactly once;
  a template change fails the scaffold instead of silently skipping the wiring.
- ``agent.toml``  ``[auth.user]`` scopes the wiring needs (Skills MCP → ai-gateway, search → vector search)
- ``AGENTS.md`` · ``.agentstudio.json``  instructions for coding agents · the link back to the platform
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

SKILLS_ALLOWED = ("load_skill", "get_skill_files")
USER_SCOPES = {"skills": "ai-gateway", "knowledge": "vectorsearch.vector-search-indexes"}
FRAMEWORKS = {"langgraph", "openai"}


class AnchorError(RuntimeError):
    """The CLI template no longer has the text this wiring edits (template changed)."""


@dataclass(frozen=True)
class Edit:
    name: str
    pattern: str  # regex, must match exactly once (re.M)
    repl: str


def _py(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, indent=None)


def recursion_limit(h: dict) -> int:
    """Same budget as the shared harness (harness.runner.recursion_limit)."""
    return max(int(h["max_steps"]) * 2 + 1, int(h["model_call_limit"]) * 8 + 10)


def compose_instructions(plat: dict) -> str:
    base = (plat.get("instructions") or "").strip() or "당신은 사내 업무를 돕는 비서입니다."
    parts = [base]
    skills = plat.get("skills") or []
    if skills:
        lines = "\n".join(f"- {s['ref']}" + (f" — {s['description']}" if s.get("description") else "") for s in skills)
        parts.append("## 쓸 수 있는 스킬\n" + lines +
                     "\n일을 시작하기 전에 맞는 스킬을 `load_skill(full_name)` 으로 불러 그 절차대로 합니다."
                     " 보조 파일은 `get_skill_files` 로 읽습니다.")
    if plat.get("knowledge"):
        names = ", ".join(k.get("display_name") or k["name"] for k in plat["knowledge"])
        parts.append(f"## 문서\n사내 문서({names})는 `search_documents` 로 찾고, 답 끝에 근거 문서를 붙입니다.")
    return "\n\n".join(parts)


def studio_spec_py(plan: dict) -> str:
    plat = plan.get("platform") or {}
    h = plat.get("limits") or {}
    skills = plat.get("skills") or []
    schemas = sorted({".".join(s["ref"].split(".")[:2]) for s in skills})
    return "\n".join([
        '"""Agent Studio 연결 값 — 플랫폼에서 만든 값입니다. 코드를 원본으로 정했다면 여기서 고칩니다."""', "",
        f"PROJECT = {_py(plan['project_key'])}",
        f"AGENT_ID = {_py(plan.get('agent_id') or '')}",
        f"MODEL = {_py(plat.get('model') or 'system.ai.claude-sonnet-5-5')}",
        f"INSTRUCTIONS = {_py(compose_instructions(plat))}",
        f"SKILLS = {_py([s['ref'] for s in skills])}  # UC 스킬 — Skills MCP 로 불러옴 (읽기 도구 2개만)",
        f"SKILL_SCHEMAS = {_py(schemas)}",
        f"SKILLS_ALLOWED = {_py(list(SKILLS_ALLOWED))}",
        f"KNOWLEDGE = {_py(plat.get('knowledge') or [])}  # 문서 블록 — AI Search 색인 · 열람 그룹 열",
        f"REQUIRE_APPROVAL = {_py(sorted(plat.get('require_approval') or []))}",
        f"HARNESS_PROFILE = {_py(h.get('profile') or 'readonly@1')}",
        f"MAX_STEPS = {int(h.get('max_steps', 25))}",
        f"MODEL_CALL_LIMIT = {int(h.get('model_call_limit', 14))}",
        f"TOOL_CALL_LIMIT = {int(h.get('tool_call_limit', 5))}",
        f"POLL_CALL_LIMIT = {int(h.get('poll_call_limit', h.get('tool_call_limit', 5)))}",
        f"RECURSION_LIMIT = {recursion_limit({'max_steps': h.get('max_steps', 25), 'model_call_limit': h.get('model_call_limit', 14)})}",
        f"MAX_TURNS = {int(h.get('model_call_limit', 14))}  # OpenAI Agents SDK: 모델 호출 한도 = max_turns",
        "",
    ])


_KNOWLEDGE_CORE = '''

def _search(client, block: dict, query: str, k: int) -> str:
    """AI Search (hybrid) with the caller's groups as the ACL filter — no groups, no search (POC-27)."""
    groups = sorted({g.display for g in (client.current_user.me().groups or []) if g.display})
    if not groups:
        return "열람 그룹이 없어 문서를 찾지 않았습니다."
    acl = block.get("acl_column") or "allowed_groups"
    cols = block.get("columns") or ["chunk_id", "path", "doc_code", "doc_title", "chunk_to_retrieve"]
    r = client.vector_search_indexes.query_index(index_name=block["index"], columns=cols, query_text=query,
                                                 num_results=k, query_type="HYBRID",
                                                 filters_json=json.dumps({acl: groups}))
    names = [c.name for c in (r.manifest.columns or [])] if r.manifest else cols
    out = []
    for row in (r.result.data_array or []) if r.result else []:
        d = dict(zip(names, row))
        head = " · ".join(str(d[c]) for c in ("doc_code", "doc_title", "path") if d.get(c))
        out.append(f"[{head}]\\n{d.get('chunk_to_retrieve') or ''}")
    return "\\n\\n".join(out) or "찾은 문서가 없습니다."


def search_documents_impl(workspace_client_for, query: str, k: int = 5) -> str:
    if not KNOWLEDGE:
        return "연결된 문서가 없습니다."
    client = _user_client(workspace_client_for, "knowledge")
    return "\\n\\n".join(_search(client, b, query, max(1, min(int(k), 10))) for b in KNOWLEDGE)
'''

_COMMON_HEAD = '''"""Agent Studio 플랫폼 연결 — 스킬(Skills MCP) · 문서 검색(AI Search) · 실행 한도.

요청 사용자 신원(OBO)으로 부릅니다. 로컬(`agentbricks dev`)에서는 프로필 신원으로 부릅니다.
"""

import asyncio
import json

from databricks_agentkit import workspace_client
from databricks_agentkit.runtime import mcp_auth

from agent.studio_spec import (KNOWLEDGE, MODEL_CALL_LIMIT, POLL_CALL_LIMIT, SKILL_SCHEMAS, SKILLS_ALLOWED,
                               TOOL_CALL_LIMIT)


def _user_client(workspace_client_for, integration: str):
    return mcp_auth.resolve_mcp_workspace_client("user", integration, workspace_client_for, workspace_client)


def _skills_url(client) -> str:
    # one Skills MCP endpoint is enough: load_skill(full_name) reads any schema the caller may read
    return f"{client.config.host.rstrip('/')}/ai-gateway/skills/?schema={SKILL_SCHEMAS[0]}"
'''

_LANGGRAPH = _COMMON_HEAD + _KNOWLEDGE_CORE + '''

async def skill_tools(workspace_client_for=None) -> list:
    """Skills MCP tools — only load_skill · get_skill_files (the per-skill and write tools are dropped)."""
    if not SKILL_SCHEMAS:
        return []
    from databricks_langchain import DatabricksMCPServer, DatabricksMultiServerMCPClient

    client = _user_client(workspace_client_for, "skills")
    server = DatabricksMCPServer(name="studio_skills", url=_skills_url(client), workspace_client=client, timeout=60.0)
    tools = await DatabricksMultiServerMCPClient([server]).get_tools()
    return [t for t in tools if t.name in SKILLS_ALLOWED]


def knowledge_tools(workspace_client_for=None) -> list:
    if not KNOWLEDGE:
        return []
    from langchain_core.tools import StructuredTool

    async def search_documents(query: str, k: int = 5) -> str:
        """사내 문서를 찾습니다. query = 찾을 내용, k = 가져올 조각 수(최대 10)."""
        return await asyncio.to_thread(search_documents_impl, workspace_client_for, query, k)

    return [StructuredTool.from_function(coroutine=search_documents, name="search_documents",
                                         description="사내 문서를 찾아 근거 조각을 돌려줍니다.")]


def limit_middleware(tool_names: list[str]) -> list:
    """Harness profile limits — same middleware as the shared harness (model calls · per-tool calls)."""
    from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware

    mw = [ModelCallLimitMiddleware(run_limit=MODEL_CALL_LIMIT, exit_behavior="end")]
    for n in tool_names:
        lim = POLL_CALL_LIMIT if n.endswith("_poll_response") else TOOL_CALL_LIMIT
        mw.append(ToolCallLimitMiddleware(tool_name=n, run_limit=lim))
    return mw
'''

_OPENAI = _COMMON_HEAD + _KNOWLEDGE_CORE + '''

def skill_servers(workspace_client_for=None) -> list:
    """Skills MCP server with a static filter — only load_skill · get_skill_files."""
    if not SKILL_SCHEMAS:
        return []
    from agents.mcp import create_static_tool_filter
    from databricks_openai.agents import McpServer

    client = _user_client(workspace_client_for, "skills")
    return [McpServer(url=_skills_url(client), name="studio_skills", workspace_client=client, timeout=60.0,
                      tool_filter=create_static_tool_filter(allowed_tool_names=list(SKILLS_ALLOWED)))]


def knowledge_tools(workspace_client_for=None) -> list:
    if not KNOWLEDGE:
        return []
    from agents import function_tool

    async def search_documents(query: str, k: int = 5) -> str:
        """사내 문서를 찾습니다.

        Args:
            query: 찾을 내용
            k: 가져올 조각 수(최대 10)
        """
        return await asyncio.to_thread(search_documents_impl, workspace_client_for, query, k)

    return [function_tool(search_documents)]
'''


def studio_platform_py(framework: str) -> str:
    return {"langgraph": _LANGGRAPH, "openai": _OPENAI}[framework]


IMPORT = "from agent import studio_platform, studio_spec  # Agent Studio\n"

EDITS: dict[str, list[Edit]] = {
    "langgraph": [
        Edit("import", r"^(from agent\.mcps import build_mcp_servers\n)", r"\1" + IMPORT),
        Edit("model", r'^MODEL = resolve_model_service\(\) or "[^"\n]+"$', "MODEL = resolve_model_service() or studio_spec.MODEL"),
        Edit("approval", r"^REQUIRE_APPROVAL = (\{[^\n]*\})$",
             r"REQUIRE_APPROVAL = {**\1, **dict.fromkeys(studio_spec.REQUIRE_APPROVAL, True)}"),
        Edit("tools", r"^(        \*mcp,\n)(    \])$",
             r"\1        *await studio_platform.skill_tools(workspace_client_for),\n"
             r"        *studio_platform.knowledge_tools(workspace_client_for),\n\2"),
        Edit("limits", r"^(    endpoint = model or MODEL\n)",
             r"    middleware = [*middleware, *studio_platform.limit_middleware([t.name for t in tools])]\n\1"),
        Edit("instructions", r"^(        middleware=middleware,\n        checkpointer=checkpointer\(\),\n)",
             r"        system_prompt=studio_spec.INSTRUCTIONS,\n\1"),
        Edit("recursion", r"^(    config = thread_config\(session_id, actor\)\n)",
             r'\1    config["recursion_limit"] = studio_spec.RECURSION_LIMIT\n'),
    ],
    "openai": [
        Edit("import", r"^(from agent\.mcps import build_mcp_servers\n)", r"\1" + IMPORT),
        Edit("model", r'^MODEL = resolve_model_service\(\) or "[^"\n]+"$', "MODEL = resolve_model_service() or studio_spec.MODEL"),
        Edit("approval", r"^REQUIRE_APPROVAL = (\{[^\n]*\})$", r"REQUIRE_APPROVAL = \1 | set(studio_spec.REQUIRE_APPROVAL)"),
        Edit("instructions", r'^(        )instructions="[^"\n]*",$', r"\1instructions=studio_spec.INSTRUCTIONS,"),
        Edit("tools", r"^(            \*genie_tools\(workspace_client_for=workspace_client_for\),\n)(        \],)$",
             r"\1            *studio_platform.knowledge_tools(workspace_client_for),\n\2"),
        Edit("skills", r"build_mcp_servers\(\), require_approval=",
             "[*build_mcp_servers(), *studio_platform.skill_servers(workspace_client_for)], require_approval="),
        Edit("limits", r"^(                session=session_store\(session_id, actor\),\n)",
             r"\1                max_turns=studio_spec.MAX_TURNS,\n"),
    ],
}


def patch_agent(framework: str, src: str) -> tuple[str, list[str]]:
    """Apply every anchored edit; raise AnchorError naming the edits whose anchor is missing or ambiguous."""
    if "studio_platform" in src:  # already wired (idempotent re-run on the same folder)
        return src, []
    bad, done = [], []
    for e in EDITS[framework]:
        n = len(re.findall(e.pattern, src, flags=re.M))
        if n != 1:
            bad.append(f"{e.name}({n})")
            continue
        src = re.sub(e.pattern, e.repl, src, count=1, flags=re.M)
        done.append(e.name)
    if bad:
        raise AnchorError("agent/agent.py 연결 위치를 찾지 못했습니다: " + ", ".join(bad))
    return src, done


def merge_auth_scopes(toml_text: str, scopes: list[str]) -> str:
    """Add ``[auth.user]`` (required + additional_api_scopes) — keeps scopes the CLI already wrote."""
    if not scopes:
        return toml_text
    m = re.search(r"^\[auth\.user\]\n((?:(?!^\[).*\n?)*)", toml_text, flags=re.M)
    if not m:
        sc = ", ".join(f'"{s}"' for s in sorted(set(scopes)))
        sep = "" if toml_text.endswith("\n") else "\n"
        return (f"{toml_text}{sep}\n# Agent Studio 연결(스킬 · 문서 검색)을 요청 사용자 신원으로 부르는 범위\n"
                f"[auth.user]\nrequired = true\nadditional_api_scopes = [{sc}]\n")
    body = m.group(1)
    cur = re.search(r"^additional_api_scopes\s*=\s*\[(.*?)\]", body, flags=re.M | re.S)
    have = re.findall(r'"([^"]+)"', cur.group(1)) if cur else []
    line = "additional_api_scopes = [" + ", ".join(f'"{s}"' for s in sorted(set(have) | set(scopes))) + "]"
    if cur:
        body2 = body[:cur.start()] + line + body[cur.end():]
    else:
        body2 = body.rstrip("\n") + "\n" + line + "\n"
    if not re.search(r"^required\s*=", body2, flags=re.M):
        body2 = "required = true\n" + body2
    return toml_text[:m.start(1)] + body2 + toml_text[m.end(1):]


def needed_scopes(plan: dict) -> list[str]:
    plat = plan.get("platform") or {}
    out = []
    if plat.get("skills"):
        out.append(USER_SCOPES["skills"])
    if plat.get("knowledge"):
        out.append(USER_SCOPES["knowledge"])
    return out


def agents_md(plan: dict, original: str) -> str:
    plat = plan.get("platform") or {}
    lines = ["## Agent Studio 연결", "",
             f"이 프로젝트는 Agent Studio 과제 `{plan['project_key']}` 의 코드 에이전트입니다.", "",
             "- 지시문 · 모델 · 스킬 · 문서 · 실행 한도 값: `agent/studio_spec.py`",
             "- 스킬(Skills MCP) · 문서 검색 · 실행 한도 연결: `agent/studio_platform.py`",
             "- 스킬은 `load_skill` · `get_skill_files` 두 도구만 씁니다. 다른 Skills MCP 도구를 열지 않습니다",
             "- 문서 검색은 질문한 사람의 그룹으로만 거릅니다. 필터를 모델이 바꾸게 하지 않습니다",
             f"- 실행 기록 실험: `{plat.get('experiment') or '(agent.toml [tracing])'}`", ""]
    return (original.rstrip("\n") + "\n\n" if original.strip() else "") + "\n".join(lines)


def manifest(plan: dict, edits: list[str]) -> str:
    keep = {k: plan.get(k) for k in ("project_key", "agent_id", "template_id", "name", "display_name", "framework",
                                     "server", "chat_app", "tools", "requested_by")}
    keep["platform"] = {k: (plan.get("platform") or {}).get(k) for k in ("model", "experiment", "memory")}
    keep["platform"]["skills"] = [s["ref"] for s in (plan.get("platform") or {}).get("skills") or []]
    keep["platform"]["knowledge"] = [k["name"] for k in (plan.get("platform") or {}).get("knowledge") or []]
    keep["platform"]["profile"] = ((plan.get("platform") or {}).get("limits") or {}).get("profile")
    keep["wiring"] = edits
    keep["plan_hash"] = plan_hash(plan)
    return json.dumps(keep, ensure_ascii=False, indent=1) + "\n"


def plan_hash(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def wire(project_dir: str, plan: dict) -> dict:
    """Write the platform files into an ``agentbricks init`` project. Returns what changed."""
    import os

    fw = plan["framework"]
    if fw not in FRAMEWORKS:
        raise ValueError(f"framework {fw}")
    p = lambda *a: os.path.join(project_dir, *a)  # noqa: E731
    with open(p("agent", "agent.py"), encoding="utf-8") as f:
        src = f.read()
    new, edits = patch_agent(fw, src)
    with open(p("agent", "agent.py"), "w", encoding="utf-8") as f:
        f.write(new)
    with open(p("agent", "studio_spec.py"), "w", encoding="utf-8") as f:
        f.write(studio_spec_py(plan))
    with open(p("agent", "studio_platform.py"), "w", encoding="utf-8") as f:
        f.write(studio_platform_py(fw))
    with open(p("agent.toml"), encoding="utf-8") as f:
        toml = f.read()
    with open(p("agent.toml"), "w", encoding="utf-8") as f:
        f.write(merge_auth_scopes(toml, needed_scopes(plan)))
    md = open(p("AGENTS.md"), encoding="utf-8").read() if os.path.exists(p("AGENTS.md")) else ""
    if "## Agent Studio 연결" not in md:
        with open(p("AGENTS.md"), "w", encoding="utf-8") as f:
            f.write(agents_md(plan, md))
    with open(p(".agentstudio.json"), "w", encoding="utf-8") as f:
        f.write(manifest(plan, edits))
    return {"edits": edits, "scopes": needed_scopes(plan)}
