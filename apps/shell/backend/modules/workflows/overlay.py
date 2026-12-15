"""내보낸 흐름을 코드 프로젝트에 얹기 (T190J2) — pure, unit-tested on the real Agent Bricks CLI LangGraph template.

The code scaffold (Agent Bricks CLI ``agentbricks init --framework langgraph`` + Agent Studio wiring) leaves an
``agent/agent.py`` whose ``create_agent_graph`` builds a ReAct agent. Overlaying a flow =
  1. drop ``agent/flow_graph.py`` · ``agent/flow.json`` · ``FLOW.md`` (langgraph_io.project_files)
  2. one anchored edit: ``create_agent_graph`` returns ``create_flow_graph(checkpointer=checkpointer())`` first.
Idempotent (a second overlay changes nothing). The scaffold Job can call :func:`overlay` with the files of
``GET /api/workflows/agents/{id}/export`` (plan field ``flow_files``) — same result as the shell's 'Workspace 에 얹기'.
"""

from __future__ import annotations

import re

MARK = "# Agent Studio 흐름 (agent/flow_graph.py)"
ANCHOR = re.compile(r'(async def create_agent_graph\([^)]*\)[^:]*:\n(?:    """.*?"""\n)?)', re.S)
INSERT = (f"    {MARK} — 그린 흐름을 그대로 돌립니다. 흐름을 빼려면 이 세 줄을 지우세요\n"
          "    from agent.flow_graph import create_flow_graph\n\n"
          "    return create_flow_graph(checkpointer=checkpointer())\n")


class OverlayError(ValueError):
    pass


def patch_agent_py(src: str) -> tuple[str, bool]:
    """→ (patched source, changed). Raises OverlayError when ``create_agent_graph`` is not found exactly once."""
    if MARK in src or "create_flow_graph(" in src:
        return src, False
    hits = ANCHOR.findall(src)
    if len(hits) != 1:
        raise OverlayError(f"agent/agent.py 에서 create_agent_graph 를 찾지 못했습니다 ({len(hits)}곳) — "
                           "Agent Bricks CLI LangGraph 프로젝트인지 확인하세요")
    if "checkpointer" not in src:
        raise OverlayError("agent/agent.py 에 checkpointer 가 없습니다 — LangGraph 템플릿이 아닙니다")
    return ANCHOR.sub(lambda m: m.group(1) + INSERT, src, count=1), True


def overlay(files: dict[str, str], flow_files: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Project files (rel path → text) + exported flow files → (files to write, what changed)."""
    if "agent/agent.py" not in files:
        raise OverlayError("agent/agent.py 가 없습니다 — 코드로 만들기(LangGraph)로 만든 프로젝트 폴더를 고르세요")
    out: dict[str, str] = {}
    done: list[str] = []
    patched, changed = patch_agent_py(files["agent/agent.py"])
    if changed:
        out["agent/agent.py"] = patched
        done.append("agent/agent.py — create_agent_graph 가 흐름 그래프를 돌려줌")
    for rel, text in flow_files.items():
        if files.get(rel) != text:
            out[rel] = text
            done.append(f"{rel} — {'바꿈' if rel in files else '새로'}")
    return out, done
