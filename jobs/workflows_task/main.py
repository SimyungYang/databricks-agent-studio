"""workflows_task — one node of a multi-agent flow running as a Lakeflow Jobs task (docs/impl-workflows.md 5장).

The flow Job is generated from the agent's Spec ``workflow`` by the shell (``/api/workflows/agents/{id}/job``).
Each task runs this script with ``--kind``:
  agent      call a hub / code agent app (OAuth M2M of the flow runner SP — serverless job tokens are rejected
             by the Apps proxy) or a Genie Agent (Conversation API, run-as identity)
  tool       UC function through SQL (run-as identity, UC EXECUTE governs)
  approval   사람 작업 — request file in the project UC Volume, wait for the decision file (timeout = task timeout)
  write_table  append one row to a UC table (SQL, run-as identity)
  judge      yes/no from the project model (Unity Gateway) → "true" / "false" for the next If/else task
  transform · output · join   fill a template
  collect    gather For each iteration outputs     pick   latest round of an "until" loop
Templates ``{{input}} · {{params.x}} · {{nodes.<id>.output}} · {{item}}`` are resolved here: node outputs are read
from the upstream tasks' run output (``AGENT_STUDIO_RESULT=`` line) through the Jobs API — no size limit, any task.
The result is printed as ``AGENT_STUDIO_RESULT={"output", ...}`` and set as task value ``response`` (If/else operands).
"""

import argparse
import base64
import json
import logging
import os
import re
import sys
import time
import uuid

log = logging.getLogger("workflows_task")
MARK = "AGENT_STUDIO_RESULT="
TPL = re.compile(r"\{\{\s*([a-z_]+)(?:\.([a-z0-9_]+))?(?:\.([a-z0-9_]+))?\s*\}\}")
SECRET_SCOPE = os.environ.get("AS_FLOW_SECRET_SCOPE", "agent-studio-flows")
VALUE_MAX = 45_000  # task values must stay under 48 KiB


def b64json(s: str, default):
    if not s:
        return default
    try:
        return json.loads(base64.b64decode(s).decode())
    except Exception:  # noqa: BLE001
        return default


def parse_result(logs):
    for line in reversed((logs or "").splitlines()):
        line = line.strip()
        if line.startswith(MARK):
            try:
                return json.loads(line[len(MARK):])
            except ValueError:
                return None
    return None


def emit(result: dict) -> None:
    print(MARK + json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")), flush=True)


class Outputs:
    """Reads other tasks' outputs of THIS run (refs: node id → [task_key, value_key])."""

    def __init__(self, w, run_id: int | None, refs: dict):
        self.w, self.run_id, self.refs = w, run_id, refs
        self._tasks = None
        self._cache: dict[str, dict] = {}

    def tasks(self) -> dict:
        if self._tasks is None:
            self._tasks = {}
            if self.run_id:
                run = self.w.jobs.get_run(run_id=int(self.run_id))
                for t in run.tasks or []:
                    self._tasks[t.task_key] = t
        return self._tasks

    def result_of(self, task_key: str) -> dict:
        if task_key in self._cache:
            return self._cache[task_key]
        t = self.tasks().get(task_key)
        res: dict = {}
        if t is not None and t.run_id:
            try:
                res = parse_result(self.w.jobs.get_run_output(run_id=t.run_id).logs) or {}
            except Exception as e:  # noqa: BLE001 — skipped / excluded tasks have no output
                log.info("no output for %s: %s", task_key, type(e).__name__)
        self._cache[task_key] = res
        return res

    def value(self, node_id: str) -> str:
        tk, vk = self.refs.get(node_id, [node_id, "response"])
        res = self.result_of(tk)
        if vk == "response":
            return str(res.get("output") or "")
        return str((res.get("values") or {}).get(vk) or "")


def state_value(key: str, spec: dict, outs: Outputs) -> str:
    """{{state.<칸>}} in a Job: the outputs of the nodes that write that 칸 (append = all as a JSON list, else the last)."""
    f = (spec or {}).get(key) or {}
    vals = [outs.value(w) for w in f.get("writers") or []]
    vals = [v for v in vals if v != ""]
    if f.get("reducer") == "append":
        return json.dumps(vals, ensure_ascii=False)
    return vals[-1] if vals else ""


def render(text: str, *, inp: str, params: dict, outs: Outputs, item: str | None = None, state: dict | None = None) -> str:
    def sub(m):
        a, b, c = m.group(1), m.group(2), m.group(3)
        if a == "input" and b is None:
            return inp
        if a == "state" and b and c is None and state is not None:
            return state_value(b, state, outs)
        if a == "item" and b is None:
            return item or ""
        if a == "params" and b:
            return str(params.get(b, ""))
        if a == "nodes" and b and c == "output":
            return outs.value(b)
        return m.group(0)
    return TPL.sub(sub, text or "")


def shape_output(node: dict, text: str) -> str:
    out = node.get("output") or {}
    if out.get("format") != "json" or not out.get("path"):
        return text
    try:
        cur = json.loads(text)
        for part in out["path"].split("."):
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        return cur if isinstance(cur, str) else json.dumps(cur, ensure_ascii=False)
    except (ValueError, KeyError, IndexError, TypeError):
        return text


# ── identities ──────────────────────────────────────────────────────────────────────────────────────
def m2m_token(w) -> str:
    """OAuth token of the flow runner SP (client id · secret in the secret scope) — accepted by the Apps proxy."""
    try:
        cid = w.dbutils.secrets.get(SECRET_SCOPE, "client-id")
        sec = w.dbutils.secrets.get(SECRET_SCOPE, "client-secret")
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"흐름 실행용 서비스 주체가 아직 없습니다 — 시크릿 범위 {SECRET_SCOPE} "
                           f"(관리자 작업 6) [{type(e).__name__}]") from e
    import httpx

    r = httpx.post(f"{w.config.host.rstrip('/')}/oidc/v1/token", auth=(cid, sec),
                   data={"grant_type": "client_credentials", "scope": "all-apis"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def call_agent_app(w, url: str, agent_ref: str, text: str, timeout: float) -> dict:
    import httpx

    if not url:
        raise RuntimeError("에이전트 앱 주소가 없습니다 — 대상 에이전트를 게시했는지 확인하세요")
    body = {"id": str(uuid.uuid4()), "session_id": f"flow-{uuid.uuid4()}", "stream": False,
            "input": {"agent_ref": agent_ref, "channel": "flow", "messages": [{"role": "user", "content": text}]}}
    r = httpx.post(f"{url.rstrip('/')}/api/invocations", json=body, timeout=timeout,
                   headers={"Authorization": f"Bearer {m2m_token(w)}"})
    if r.status_code >= 400:
        raise RuntimeError(f"에이전트 HTTP {r.status_code}: {r.text[:300]}")
    out = r.json().get("output") or {}
    return {"answer": out.get("answer") or "", "trace_id": out.get("trace_id")}


def call_genie(w, space_id: str, text: str) -> dict:
    msg = w.genie.start_conversation_and_wait(space_id, text)
    parts = []
    for att in getattr(msg, "attachments", None) or []:
        if getattr(att, "text", None) and att.text.content:
            parts.append(att.text.content)
        if getattr(att, "query", None):
            q = att.query
            parts.append((q.description or "") + (f"\n```sql\n{q.query}\n```" if q.query else ""))
    return {"answer": "\n\n".join(p for p in parts if p) or (getattr(msg, "content", "") or "")}


def function_sql(ref: str, args: dict):
    if not re.match(r"^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+$", ref):
        raise ValueError("함수 이름이 올바르지 않습니다")
    names = [k for k in args if re.match(r"^[a-z_][a-z0-9_]{0,63}$", k)]
    return (f"SELECT {ref}(" + ", ".join(f"{k} => :{k}" for k in names) + ") AS result",
            [(k, args[k] if isinstance(args[k], str) else json.dumps(args[k], ensure_ascii=False)) for k in names])


def call_function(w, warehouse_id: str, ref: str, args_text: str) -> str:
    from databricks.sdk.service.sql import StatementParameterListItem

    try:
        args = json.loads(args_text) if args_text.strip().startswith("{") else {}
    except ValueError:
        args = {}
    sql, params = function_sql(ref, args)
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=warehouse_id, wait_timeout="50s",
                                                parameters=[StatementParameterListItem(name=k, value=v) for k, v in params])
    if r.status and r.status.error:
        raise RuntimeError(r.status.error.message or "SQL 오류")
    rows = (r.result.data_array if r.result else None) or []
    return str(rows[0][0]) if rows and rows[0] else ""


EFFORT_TOKENS = {"low": 2048, "medium": 8192, "high": 16384}


def effort_body(model: str, effort: str) -> dict:
    """생각 깊이 — same params as the shell preview (Claude = adaptive thinking + output_config.effort, others
    reasoning_effort, auto = nothing)."""
    if not effort or effort == "auto":
        return {}
    if "claude" in (model or "").lower():
        return {"thinking": {"type": "adaptive"}, "output_config": {"effort": effort}, "max_tokens": EFFORT_TOKENS[effort] + 4096}
    return {"reasoning_effort": effort}


def read_skill(w, ref: str) -> str:
    """스킬 본문 — UC 스킬 묶음 SKILL.md (run-as identity 가 읽을 수 있어야 함). 머리말은 뺌."""
    c, s, name = ref.split(".", 2)
    text = w.files.download(f"/Skills/{c}/{s}/{name}/SKILL.md").contents.read().decode("utf-8")
    return re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S).strip()


def with_skills(messages: list, bodies: dict) -> list:
    if not bodies:
        return messages
    head = "\n\n".join(f"따를 스킬 — {ref.split('.')[-1]}\n{b[:6000]}" for ref, b in bodies.items())
    if messages and messages[0].get("role") == "system":
        return [{"role": "system", "content": head + "\n\n---\n" + str(messages[0]["content"])}, *messages[1:]]
    return [{"role": "system", "content": head}, *messages]


def chat(w, model: str, messages: list, effort: str = "auto") -> str:
    """모델 호출 노드 — Unity AI Gateway (run-as identity)."""
    if not model:
        raise RuntimeError("과제 모델 서비스가 없어 모델을 부를 수 없습니다")
    body = {"model": model, "messages": messages, "max_tokens": 2048}
    extra = effort_body(model, effort)
    try:
        r = w.api_client.do("POST", "/ai-gateway/mlflow/v1/chat/completions", body={**body, **extra}) if extra else None
    except Exception as e:  # noqa: BLE001 — model without reasoning params → its default depth
        log.info("reasoning params refused (%s) — default depth", type(e).__name__)
        r = None
    if r is None:
        r = w.api_client.do("POST", "/ai-gateway/mlflow/v1/chat/completions", body=body)
    c = ((r.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    if isinstance(c, list):
        c = "".join(p.get("text", "") for p in c if isinstance(p, dict))
    return str(c)


SQL_INPUT = re.compile(r"(?<![:\w]):input\b")


def run_sql(w, warehouse_id: str, sql: str, params: dict | None = None) -> str:
    """코드(SQL) 노드 — rows as JSON (first 200), run-as identity (UC governs). ``params`` = bound ``:input``."""
    from databricks.sdk.service.sql import StatementParameterListItem

    ps = [StatementParameterListItem(name=k, value=str(v)) for k, v in (params or {}).items()] or None
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=warehouse_id, wait_timeout="50s",
                                                parameters=ps)
    if r.status and r.status.error:
        raise RuntimeError(r.status.error.message or "SQL 오류")
    cols = [c.name for c in (r.manifest.schema.columns or [])] if r.manifest and r.manifest.schema else []
    rows = ((r.result.data_array if r.result else None) or [])[:200]
    return json.dumps([dict(zip(cols, row, strict=False)) for row in rows], ensure_ascii=False)


def run_python(code: str, *, r, inp: str, params: dict, item) -> str:
    """코드(Python) 노드 — the builder's own code in the Job (run-as identity). Same contract as the exported LangGraph
    node: reads ``state["input"]`` · ``render("{{nodes.x.output}}")`` and leaves its answer in ``result``."""
    env = {"state": {"input": inp, "item": item, "params": params}, "render": r, "json": json, "result": None}
    exec(compile(code, "<flow code node>", "exec"), env)  # noqa: S102 — runs in the flow's own Job, as its run-as identity
    res = env.get("result")
    return res if isinstance(res, str) else json.dumps(res, ensure_ascii=False, default=str)


def judge(w, model: str, question: str, text: str) -> bool:
    if not model:
        raise RuntimeError("과제 모델 서비스가 없어 판정할 수 없습니다")
    msgs = [{"role": "system", "content": "질문에 '예' 또는 '아니오' 한 단어로만 답하세요."},
            {"role": "user", "content": f"{question}\n\n---\n{text[:6000]}"}]
    r = w.api_client.do("POST", "/ai-gateway/mlflow/v1/chat/completions",
                        body={"model": model, "messages": msgs, "max_tokens": 16})
    c = ((r.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    if isinstance(c, list):
        c = "".join(p.get("text", "") for p in c if isinstance(p, dict))
    return c.strip().lower().startswith(("예", "네", "yes", "true", "y", "맞"))


def num(v):
    try:
        return float(str(v).strip().replace(",", ""))
    except ValueError:
        return None


def evaluate(cond: dict, left: str, right: str, w, model: str, question: str) -> bool:
    op = cond.get("op", "eq")
    if op == "judge":
        return judge(w, model, question, left)
    if op == "contains":
        return right.lower() in left.lower()
    ln, rn = num(left), num(right)
    if op in ("eq", "ne"):
        same = (ln == rn) if ln is not None and rn is not None else left.strip() == right.strip()
        return same if op == "eq" else not same
    if ln is None or rn is None:
        raise RuntimeError("숫자 비교에 숫자가 아닌 값이 있습니다")
    return {"gt": ln > rn, "ge": ln >= rn, "lt": ln < rn, "le": ln <= rn}[op]


def human_task(w, decision_dir: str, run_id, task_key: str, node: dict, message: str, timeout_s: int,
               poll_s: float = 15, clock=time.time, sleep=time.sleep) -> dict:
    """사람 작업 단계: write a request file to the project's UC Volume, wait for the decision file the shell writes
    with the deciding user's own token (UC WRITE VOLUME governs who may answer — no app table)."""
    import io

    if not decision_dir:
        raise RuntimeError("사람 작업 폴더(UC 볼륨)가 정해지지 않았습니다")
    base = f"{decision_dir.rstrip('/')}/{run_id}"
    req = {"run_id": str(run_id), "task_key": task_key, "node": node.get("id"), "name": node.get("name"),
           "task": node.get("task") or "approve", "choices": node.get("choices") or [], "message": message[:4000],
           "approvers": node.get("approvers") or [], "requested_at": int(clock())}
    w.files.upload(f"{base}/{task_key}.request.json", io.BytesIO(json.dumps(req, ensure_ascii=False).encode()), overwrite=True)
    t_end = clock() + max(60, timeout_s - 30)
    while clock() < t_end:
        try:
            got = w.files.download(f"{base}/{task_key}.decision.json")
            d = json.loads(got.contents.read().decode())
            return d
        except Exception as e:  # noqa: BLE001 — not decided yet (404)
            if "404" not in str(e) and "NOT_FOUND" not in str(e).upper() and "does not exist" not in str(e):
                log.info("decision read: %s", type(e).__name__)
        sleep(poll_s)
    raise RuntimeError("사람 작업 대기 시간이 지났습니다")


def insert_row(w, warehouse_id: str, table: str, values: dict) -> str:
    from databricks.sdk.service.sql import StatementParameterListItem

    if not re.match(r"^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+$", table):
        raise ValueError("표 이름이 올바르지 않습니다")
    cols = [c for c in values if re.match(r"^[a-z_][a-z0-9_]{0,63}$", c)]
    sql = f"INSERT INTO {table} (" + ", ".join(f"`{c}`" for c in cols) + ") VALUES (" + ", ".join(f":{c}" for c in cols) + ")"
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=warehouse_id, wait_timeout="50s",
                                                parameters=[StatementParameterListItem(name=c, value=str(values[c])) for c in cols])
    if r.status and r.status.error:
        raise RuntimeError(r.status.error.message or "SQL 오류")
    return f"{table} 에 1행을 썼습니다"


# ── main ────────────────────────────────────────────────────────────────────────────────────────────
def run(a, w) -> dict:
    payload = b64json(a.payload_b64, {})
    refs = b64json(a.refs_b64, {})
    params = b64json(a.params_b64, {}) or {}
    node = payload.get("node") or {}
    outs = Outputs(w, a.run_id, refs)
    kind = a.kind
    item = a.item if a.item not in (None, "", "{{input}}") else None

    def r(text: str) -> str:
        return render(text, inp=a.input or "", params=params, outs=outs, item=item, state=payload.get("state"))

    if kind == "agent":
        t = node.get("target") or {}
        text = r(node.get("input") or "{{input}}")
        src, ref = t.get("source"), t.get("ref") or ""
        if src == "genie":
            res = call_genie(w, ref.removeprefix("genie://"), text)
        elif src in ("hub", "code"):
            res = call_agent_app(w, payload.get("app_url") or "", payload.get("agent_ref") or ref.removeprefix("hub://"),
                                 text, float(node.get("timeout_s") or 600))
        else:
            raise RuntimeError("외부 A2A 에이전트는 배치에서 아직 부를 수 없습니다")
        return {"output": shape_output(node, res["answer"]), "trace_id": res.get("trace_id"), "input": text[:2000]}
    if kind == "tool":
        tl = node.get("tool") or {}
        if tl.get("kind") != "uc_function":
            raise RuntimeError("배치에서는 UC 함수 도구만 부를 수 있습니다")
        text = r(node.get("input") or "{}")
        return {"output": shape_output(node, call_function(w, a.warehouse_id, tl.get("ref", ""), text)), "input": text[:2000]}
    if kind == "approval":
        msg = r(node.get("message") or node.get("input") or "{{input}}")
        d = human_task(w, payload.get("decision_dir") or "", a.run_id, a.task_key, node, msg, int(node.get("timeout_s") or 3600))
        if d.get("decision") != "approve":
            raise RuntimeError(f"{d.get('by') or '담당자'} 님이 반려했습니다" + (f": {d['comment']}" if d.get("comment") else ""))
        out = d.get("value") if (node.get("task") in ("input", "choose") and d.get("value")) else msg
        return {"output": str(out), "decided_by": d.get("by"), "decision": "approve"}
    if kind == "llm":
        text = r(node.get("input") or "{{input}}")
        msgs = ([{"role": "system", "content": r(node.get("instructions") or "")}] if (node.get("instructions") or "").strip()
                else []) + [{"role": "user", "content": text}]
        msgs = with_skills(msgs, {ref: read_skill(w, ref) for ref in (node.get("skills") or [])[:5]})
        return {"output": shape_output(node, chat(w, node.get("model") or payload.get("model_service") or "", msgs,
                                                  node.get("effort") or "auto")), "input": text[:2000]}
    if kind == "code":
        lang = node.get("lang") or "set"
        if lang == "set":
            return {"output": r(node.get("template") or "")}
        if lang == "sql":
            code = node.get("code") or ""
            if SQL_INPUT.search(code):  # :input = 넘길 입력을 묶은 값으로 (SQL 글에 끼우지 않음)
                return {"output": run_sql(w, a.warehouse_id, r(code), {"input": r(node.get("input") or "{{input}}")})}
            return {"output": run_sql(w, a.warehouse_id, r(code))}
        return {"output": run_python(node.get("code") or "", r=r, inp=a.input or "", params=params, item=item)}
    if kind == "write_table":
        vals = {c: r(t) for c, t in (node.get("columns") or {}).items()}
        return {"output": insert_row(w, a.warehouse_id, node.get("table") or "", vals)}
    if kind == "judge":
        cond = payload.get("condition") or {}
        ok = evaluate(cond, r(cond.get("left", "")), r(cond.get("right", "")), w, payload.get("model_service") or "",
                      r(cond.get("judge_prompt") or ""))
        return {"output": "true" if ok else "false"}
    if kind in ("transform", "output", "join"):
        return {"output": r(node.get("template") or "{{input}}")}
    if kind == "collect":
        each = outs.tasks().get(payload.get("each_task"))
        results = []
        if each is not None and each.run_id:
            er = w.jobs.get_run(run_id=each.run_id)
            for it in getattr(er, "iterations", None) or []:
                try:
                    res = parse_result(w.jobs.get_run_output(run_id=it.run_id).logs) or {}
                except Exception:  # noqa: BLE001
                    res = {}
                results.append(res.get("output") or "")
        return {"output": json.dumps(results, ensure_ascii=False), "rounds": len(results)}
    if kind == "pick":
        rounds = payload.get("rounds") or []
        body = payload.get("body") or []
        for k in range(len(rounds), 0, -1):
            keys = rounds[k - 1]
            vals = {b: str(outs.result_of(keys[b]).get("output") or "") for b in body}
            if body and outs.result_of(keys[body[-1]]):
                return {"output": vals[body[-1]], "values": vals, "rounds": k}
        return {"output": "", "values": {}, "rounds": 0}
    raise RuntimeError(f"모르는 노드 종류 {kind}")


def main(argv=None) -> dict:
    p = argparse.ArgumentParser()
    for k in ("root", "kind", "payload_b64", "refs_b64", "input", "params_b64", "run_id", "task_key", "warehouse_id",
              "item"):
        p.add_argument(f"--{k}", default="")
    a, _ = p.parse_known_args(argv)
    logging.basicConfig(level=logging.INFO)
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    t0 = time.time()
    try:
        res = run(a, w)
    except Exception as e:  # noqa: BLE001 — the task fails; the shell shows the message on the node
        emit({"ok": False, "error": f"{type(e).__name__}: {str(e)[:500]}"})
        raise
    res = {"ok": True, **res, "ms": int((time.time() - t0) * 1000)}
    try:
        w.dbutils.jobs.taskValues.set(key="response", value=str(res.get("output") or "")[:VALUE_MAX])
    except Exception as e:  # noqa: BLE001 — outside a job run (local test)
        log.info("task value not set: %s", type(e).__name__)
    emit(res)
    return res


if __name__ == "__main__":
    main(sys.argv[1:])
