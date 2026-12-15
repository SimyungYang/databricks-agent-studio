"""Real-workspace harness run (no app): published plan → Genie One MCP + model service + skill + trace.

  AS_IT_HARNESS=1 AS_IT_AGENT_ID=<placed agent id> DATABRICKS_CONFIG_PROFILE=<your-profile> \
  .venv311/bin/python -m pytest tests/integration/test_harness_local.py -s
"""

import asyncio
import os

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_HARNESS") != "1", reason="real workspace test")


def test_turn_end_to_end_with_trace():
    import mlflow
    from databricks.sdk import WorkspaceClient

    from harness.placements import VolumePlacementStore
    from harness.runner import PromptResolver, SkillSource, TurnResult, build_graph, run_turn, user_info

    mlflow.set_tracking_uri("databricks")
    w = WorkspaceClient()
    store = VolumePlacementStore(w.files, "/Volumes/agent_studio/agent_platform/placements",
                                 "rt-std-a")

    async def go():
        plan = await store.get(os.environ["AS_IT_AGENT_ID"])
        user = user_info(w)
        graph = await build_graph(plan, PromptResolver().text(plan), w, SkillSource(lambda: w))
        res = TurnResult()
        tools_called = []
        async for mode, payload in run_turn(
                plan, graph=graph, session_id="it-1", user=user, result=res,
                messages=[{"role": "user", "content": "samples.wanderbricks 데이터에서 예약(bookings) 건수가 가장 많은 도시 3곳을 알려줘"}]):
            if mode == "updates":
                for node in (payload or {}).values():
                    for m in (node or {}).get("messages", []) if isinstance(node, dict) else []:
                        for tc in getattr(m, "tool_calls", None) or []:
                            tools_called.append(tc["name"])
        return plan, res, tools_called

    plan, res, tools_called = asyncio.run(go())
    print("tools:", tools_called)
    print("trace:", res.trace_id)
    print("answer:", res.answer[:800])
    assert res.trace_id and res.answer
    assert "genie_ask" in tools_called
    mlflow.flush_trace_async_logging() if hasattr(mlflow, "flush_trace_async_logging") else None
    t = mlflow.get_trace(res.trace_id)
    assert t is not None
    meta = t.info.trace_metadata or {}
    assert meta.get("mlflow.trace.user") == user_email() and t.info.tags.get("agent_studio.agent_id") == plan.agent_id


def user_email():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().current_user.me().user_name
