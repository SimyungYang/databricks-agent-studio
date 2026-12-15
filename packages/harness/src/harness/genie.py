"""Genie Agent calls with the request user's client (conversation API) — used by the ``genie_agent`` tool and by
``harness.mode = passthrough`` (no model in the loop: question → Genie → answer, +0.8 s vs. direct)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import mlflow
from mlflow.entities import SpanType


@dataclass
class GenieAnswer:
    text: str
    conversation_id: str | None = None
    message_id: str | None = None
    sql: list[str] = field(default_factory=list)
    status: str = "COMPLETED"

    def as_tool_text(self) -> str:
        out = self.text or "(Genie 가 텍스트 답을 주지 않았습니다)"
        if self.sql:
            out += "\n\n근거 SQL:\n" + "\n".join(f"```sql\n{q}\n```" for q in self.sql)
        return out


def answer_from_message(msg: Any) -> GenieAnswer:
    texts, sql = [], []
    for a in getattr(msg, "attachments", None) or []:
        if getattr(a, "text", None) is not None and getattr(a.text, "content", None):
            texts.append(a.text.content)
        q = getattr(a, "query", None)
        if q is not None:
            if getattr(q, "description", None):
                texts.append(q.description)
            if getattr(q, "query", None):
                sql.append(q.query)
    status = getattr(getattr(msg, "status", None), "value", None) or str(getattr(msg, "status", "COMPLETED"))
    err = getattr(msg, "error", None)
    if err and not texts:
        texts.append(f"Genie 오류: {getattr(err, 'error', err)}")
    return GenieAnswer(text="\n\n".join(texts), conversation_id=getattr(msg, "conversation_id", None),
                       message_id=getattr(msg, "message_id", None) or getattr(msg, "id", None), sql=sql, status=status)


async def ask_genie(user_client, space_id: str, question: str, conversation_id: str | None = None,
                    timeout_s: int = 110) -> GenieAnswer:
    def _call():
        g = user_client.genie
        if conversation_id:
            return g.create_message_and_wait(space_id, conversation_id, question, timeout=timedelta(seconds=timeout_s))
        return g.start_conversation_and_wait(space_id, question, timeout=timedelta(seconds=timeout_s))

    with mlflow.start_span(name="genie.ask", span_type=SpanType.TOOL) as sp:
        sp.set_inputs({"space_id": space_id, "question": question})
        ans = answer_from_message(await asyncio.to_thread(_call))
        sp.set_attributes({"genie.space_id": space_id, "genie.conversation_id": ans.conversation_id or "",
                           "genie.message_id": ans.message_id or "", "genie.status": ans.status})
        sp.set_outputs({"text": ans.text[:2000], "sql": ans.sql})
    return ans
