import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Depends, FastAPI

from platform_core.db import PgParams, TokenProvider, inject_token
from platform_core.identity import Caller, GroupCache, caller, user_client_from
from platform_core.jobs import JobsGateway, _map_state, emit_result, parse_result
from platform_core.util import uuid7

app = FastAPI()


@app.get("/me")
def me(c: Caller = Depends(caller)):
    return {"email": c.email, "has_token": c.has_token}


async def _get(headers):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as cl:
        return await cl.get("/me", headers=headers)


async def test_caller_requires_email():
    assert (await _get({})).status_code == 401


async def test_caller_ok_with_and_without_token():
    r = await _get({"X-Forwarded-Email": "a@b.com"})
    assert r.status_code == 200 and r.json() == {"email": "a@b.com", "has_token": False}
    r = await _get({"X-Forwarded-Email": "a@b.com", "X-Forwarded-Access-Token": "tok"})
    assert r.json()["has_token"] is True


def test_user_client_requires_token():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        user_client_from(Caller("a@b.com", None))
    assert e.value.status_code == 403


def test_caller_repr_hides_token():
    assert "secret" not in repr(Caller("a@b.com", "secret"))


def test_group_cache_ttl():
    gc = GroupCache(ttl_s=0)
    gc.put("a", {"g"})
    assert gc.get("a") is None
    gc = GroupCache(ttl_s=60)
    gc.put("a", {"g"})
    assert gc.get("a") == frozenset({"g"})


def test_token_provider_caches_and_refreshes():
    n = {"i": 0}

    def issue():
        n["i"] += 1
        return f"t{n['i']}"

    tp = TokenProvider(issue, refresh_s=3600)
    assert tp.current() == "t1" and tp.current() == "t1"
    assert tp.refresh() == "t2" and tp.current() == "t2"
    tp.refresh_s = 0  # stale → current() re-issues even if the background refresher stalled
    assert tp.current() == "t3"


def test_inject_token_sets_password():
    tp = TokenProvider(lambda: "tok-x", refresh_s=3600)
    cparams = {}
    inject_token(tp)(None, None, [], cparams)
    assert cparams["password"] == "tok-x"


async def test_refresher_loop_runs_and_survives_errors():
    import asyncio

    calls = {"n": 0}

    def issue():
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return "t"

    tp = TokenProvider(issue, refresh_s=0)
    task = asyncio.create_task(tp.refresher())
    await asyncio.sleep(0.05)
    task.cancel()
    assert calls["n"] >= 3


def test_pg_url_quotes_user():
    p = PgParams(host="h", user="a@b.com", database="db")
    assert p.url() == "postgresql+psycopg://a%40b.com@h:5432/db"


def test_result_marker_roundtrip(capsys):
    emit_result({"ok": True, "n": 1, "한글": "값"})
    logs = "noise\n" + capsys.readouterr().out + "trailing\n"
    assert parse_result(logs) == {"ok": True, "n": 1, "한글": "값"}
    assert parse_result("nothing") is None and parse_result(None) is None


def _run(life, res=None):
    return SimpleNamespace(state=SimpleNamespace(life_cycle_state=SimpleNamespace(value=life),
                                                 result_state=SimpleNamespace(value=res) if res else None),
                           status=None)


def test_map_state():
    assert _map_state(_run("PENDING")) == "queued"
    assert _map_state(_run("RUNNING")) == "running"
    assert _map_state(_run("TERMINATED", "SUCCESS")) == "succeeded"
    assert _map_state(_run("TERMINATED", "FAILED")) == "failed"
    assert _map_state(_run("INTERNAL_ERROR")) == "failed"


def test_jobs_gateway_reads_result_from_task_logs():
    class FakeJobs:
        def get_run(self, run_id):
            r = _run("TERMINATED", "SUCCESS")
            r.run_page_url = "u"
            r.tasks = [SimpleNamespace(run_id=99)]
            return r

        def get_run_output(self, run_id):
            assert run_id == 99
            return SimpleNamespace(logs='x\nAGENT_STUDIO_RESULT={"a":1}\n', error=None, error_trace=None)

    st = JobsGateway(SimpleNamespace(jobs=FakeJobs())).get(1)
    assert st.state == "succeeded" and st.result == {"a": 1}


def test_uuid7_is_time_ordered_and_v7():
    a = uuid7()
    time.sleep(0.002)
    b = uuid7()
    assert a.version == 7 and b.version == 7 and a < b
