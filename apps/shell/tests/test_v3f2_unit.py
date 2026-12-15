"""T190F2 unit tests — 가드레일 걸림 · 부서 · 채널 · Genie 요약 · 문제 찾기 예약 · 검토 요청 · 판정 기준 맞추기 · 알림."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from backend.errors import Problem
from backend.modules import ops
from backend.modules import quality as Q

ROOT = Path(__file__).resolve().parents[3]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ── 대시보드: 부서 · 채널 · 가드레일 · Genie ──────────────────────────────────────────────
def test_dash_filter_dept_projects_and_channel_are_named_params():
    w, p = ops.dash_filter(days=7, projects=["hr-regs", "x'; DROP"], channel="a2a", has_channel=True)
    assert "project_key IN (:pk0, :pk1)" in w and "coalesce(channel, 'unknown') = :channel" in w
    assert "DROP" not in w and {"name": "pk1", "value": "x'; DROP"} in p
    w2, _ = ops.dash_filter(days=7, projects=[])  # 부서에 과제 없음 → 아무 행도 없음
    assert "false" in w2.split(" AND ")
    w3, _ = ops.dash_filter(days=7, channel="a2a")  # 채널 없는 뷰 → 채널 조건 없음
    assert "channel" not in w3


def test_and_drops_day_window():
    c, p = ops._and(project="hr-regs", projects=["a"], agent="regs-helper", channel="api")
    assert c.startswith(" AND project_key = :project") and "agent = :agent" in c and "date_sub" not in c
    assert all(x["name"] != "days" for x in p)
    assert ops._and() == ("", [])


def test_dept_groups_skip_projects_without_dept():
    g = ops.dept_groups([{"key": "b", "dept": "인사팀"}, {"key": "a", "dept": "인사팀"}, {"key": "c", "dept": ""},
                         {"key": "d", "dept": "재무팀"}])
    assert g == [{"dept": "인사팀", "projects": ["a", "b"]}, {"dept": "재무팀", "projects": ["d"]}]


def test_guard_tiles_by_decision():
    assert ops.guard_tiles([{"decision": "deny", "n": "3"}, {"decision": "transformed", "n": 2}, {"decision": "failed", "n": 1}]) == \
        {"hits": 6, "denied": 3, "transformed": 2, "failed": 1}
    assert ops.guard_tiles([])["hits"] == 0


def test_genie_question_and_view():
    assert "범위: 과제 · hr-regs · 최근 30일" in ops.genie_question("과제 · hr-regs", 30)
    v = ops.genie_view({"status": "COMPLETED", "conversation_id": "c1", "message_id": "m1", "attachments": [
        {"text": {"content": "이번 달 비용은 $8 입니다"}}, {"attachment_id": "a1", "query": {"query": "SELECT 1", "description": "d"}}]})
    assert v["done"] and v["text"].startswith("이번 달") and v["sql"] == "SELECT 1" and v["attachment_id"] == "a1"
    assert ops.genie_view({"status": "EXECUTING_QUERY"})["done"] is False


def test_genie_missing_space_is_409(monkeypatch):
    monkeypatch.delenv("AS_DASH_GENIE_SPACE_ID", raising=False)
    with pytest.raises(Problem) as e:
        ops._genie_space()
    assert e.value.status == 409


# ── 동적 뷰 Job: 다섯째 뷰 · Genie 공간 ─────────────────────────────────────────────────
def test_views_job_builds_guardrail_view_and_genie_space():
    m = _load("jobs/quality_dashboard_views/main.py", "qdv_f2")
    sqls = m.build("cat", "agent_platform", "123", "admins", [])
    assert len(sqls) == 5 and "dash_guardrail_hits" in sqls[4]
    g = sqls[4]
    assert "gateway_feature_results.service_policies" in g and "('deny', 'transformed', 'failed')" in g
    assert "is_account_group_member" in g and "workspace_id = '123'" in g
    sp = m.genie_space("cat", "agent_platform")
    ids = [t["identifier"] for t in sp["data_sources"]["tables"]]
    assert ids == sorted(ids) and len(ids) == 5 and sp["version"] == 2
    assert "한국어" in sp["instructions"]["text_instructions"][0]["content"][0]
    assert len(m.grants("cat", "s", "account users")) == 5


# ── 문제 찾기 예약 ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cron,label", [("0 7 * * * ?", "매시 7분"), ("0 30 6 * * ?", "매일 06:30"),
                                        ("0 0 6 ? * MON", "매주 MON 06:00"), ("weird", "weird"), (None, None)])
def test_cron_label(cron, label):
    assert Q.cron_label(cron) == label


# ── 전문가 검토 (라벨링 세션) ──────────────────────────────────────────────────────────
def test_label_questions_presets_custom_and_dedupe():
    qs = Q.label_questions([Q.LabelQ(preset="fact"), Q.LabelQ(preset="fact"),
                            Q.LabelQ(name="cites_source", title="근거 조항이 맞나요?", input="yes_no")])
    assert [q["name"] for q in qs] == ["factual_correct", "cites_source"]
    with pytest.raises(Problem):
        Q.label_questions([Q.LabelQ(name="Bad Name", title="x")])
    with pytest.raises(Problem):
        Q.label_questions([Q.LabelQ(name="ok_name", title=" ")])


def test_dataset_trace_ids_only_rows_from_traces():
    recs = [{"dataset_record_id": "r1", "tags": {"trace_id": "tr-1"}}, {"dataset_record_id": "r2", "tags": {}},
            {"dataset_record_id": "r3", "tags": {"trace_id": "tr-1"}}, {"dataset_record_id": "r4", "tags": {"trace_id": "tr-2"}}]
    assert Q.dataset_trace_ids(recs) == (["tr-1", "tr-2"], 1)
    assert Q.dataset_trace_ids(recs, ["r2", "r4"]) == (["tr-2"], 1)


# ── 판정 기준 맞추기 ─────────────────────────────────────────────────────────────────
def _a(name, v, src, t, why=None):
    return NS(assessment_id=f"{name}{t}", name=name, source=NS(source_type=src, source_id="u"), feedback=NS(value=v),
              expectation=None, rationale=why, create_time_ms=t)


def _info(tid, *assess):
    return NS(trace_id=tid, assessments=list(assess), trace_metadata={}, tags={}, state="OK", request_time=1,
              execution_duration=1, request_preview="질문", response_preview="답")


def test_align_pairs_latest_human_vs_judge_and_agreement():
    infos = [_info("t1", _a("cites", "yes", "LLM_JUDGE", 1), _a("cites", "no", "HUMAN", 2, "조항 없음")),
             _info("t2", _a("cites", "yes", "LLM_JUDGE", 1), _a("cites", "no", "HUMAN", 2), _a("cites", "yes", "HUMAN", 3)),
             _info("t3", _a("cites", "no", "HUMAN", 1)),
             _info("t4", _a("other", "no", "HUMAN", 1))]
    p = Q.align_pairs(infos, "cites")
    assert [x["trace_id"] for x in p] == ["t1", "t2", "t3"]
    assert p[0]["agree"] is False and p[0]["human_rationale"] == "조항 없음"
    assert p[1]["agree"] is True  # 최신 사람 판단(yes)
    assert p[2]["judge"] is None and p[2]["agree"] is None
    assert Q.agreement(p) == 0.5 and Q.agreement([]) is None


def test_recipe_drops_bookkeeping():
    cfg = {"name": "x", "kind": "judge", "instructions": "i", "history": [1], "align": {"a": 1}, "alert": {"id": "z"}, "version": 2}
    assert Q.recipe(cfg) == {"name": "x", "kind": "judge", "instructions": "i", "version": 2}


# ── 알림 (SQL 알림 v2) ───────────────────────────────────────────────────────────────
def test_alert_sql_literals_are_strictly_checked():
    s = Q.alert_sql("cat.agent_platform", "hr-regs", "regs-helper", "cites_source", "day")
    assert "cat.agent_platform.dash_assessments" in s and "INTERVAL 1 DAY" in s and "AS pass_pct" in s
    assert "project_key = 'hr-regs'" in s and "name = 'cites_source'" in s
    for bad in (("cat.x", "hr'regs", "a", "s_s"), ("cat.x", "hr", "a b", "s_s"), ("cat.x", "hr", "a", "S"), ("x;y", "hr", "a", "s_s")):
        with pytest.raises(Problem):
            Q.alert_sql(*bad, "hour")


# ── 판정 이유 한국어 (scorer_lib) ─────────────────────────────────────────────────────
def test_scorer_lib_rationale_language_line_once():
    L = _load("jobs/quality_evaluator/scorer_lib.py", "scorer_lib_f2")
    a = L.with_lang("Judge {{ outputs }}")
    assert "한국어" in a and L.with_lang(a) == a
    assert L.with_lang("x", None) == "x"
    g = L.guidelines_instructions(["근거 조항을 밝힌다"])
    assert "{{ inputs }}" in g and "{{ outputs }}" in g and "<guideline>근거 조항을 밝힌다</guideline>" in g


def test_align_job_distilled_reads_semantic_memory():
    m = _load("jobs/quality_align/main.py", "qalign_f2")
    assert m.distilled(NS(_semantic_memory=[NS(guideline_text="조항 번호가 없으면 아니오")])) == ["조항 번호가 없으면 아니오"]
    assert m.distilled(NS()) == []
    assert m.decode("") is None


# ── 리드 전달 결함 (2026-12-16) ──────────────────────────────────────────────────────
def test_summary_row_from_stored_state_only():
    from backend.modules import quality_summary as S

    rates = lambda e: {"a": {"rate": 1.0}, "b": {"rate": 0.5}}  # noqa: E731
    runs = [{"status": "running", "created_at": "t3", "version_label": "0.3.0", "metrics": {}},
            {"status": "succeeded", "created_at": "t2", "version_label": "0.2.0", "metrics": {}, "gate": {"passed": False, "reason": "x"}}]
    r = S.row_of("a1", 2, runs, rates)
    assert r["gate"] == {"evaluated": True, "passed": False, "reason": "x"}
    assert r["last_eval"]["version"] == "0.3.0" and r["score"] == 75
    assert r["todo"] == ["새 문제 2건", "게시 기준 미달"]
    e = S.row_of("a2", 0, [], rates)
    assert e["gate"]["evaluated"] is False and e["last_eval"] is None and e["todo"] == ["평가하지 않은 버전"]


def test_experiment_from_falls_back_to_placement_then_version():
    from backend.modules import observe as O

    assert O.experiment_from({"experiment_id": "1"}, {"experiment_id": "2"}, None) == "1"
    assert O.experiment_from({"experiment_id": None}, {"experiment_id": "2"}, None) == "2"
    assert O.experiment_from({}, {"experiment_id": ""}, {"compiled": {"experiment_id": "3"}}) == "3"
    assert O.experiment_from({}, None, None) is None


def test_replay_uses_the_hub_runtime_choice(monkeypatch):
    import asyncio

    from backend.modules import hub
    from backend.state import get_state  # noqa: F401

    seen = {}

    async def fake_pl(conn, agent_id):
        return {"runtime_id": "agt-x", "agent_version_id": "v"}

    def fake_pick(st, v, pl):
        seen["v"], seen["pl"] = v, pl
        return "APP_CLIENT"

    class Conn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(hub, "hub_placement", fake_pl)
    monkeypatch.setattr(hub, "runtime_client_for", fake_pick)
    monkeypatch.setattr(Q, "get_state", lambda: NS(engine=NS(connect=lambda: Conn())))
    c = asyncio.run(Q.replay_client("a1", {"compiled": {"runtime_kind": "agent_app"}}))
    assert c == "APP_CLIENT" and seen["pl"]["runtime_id"] == "agt-x"
