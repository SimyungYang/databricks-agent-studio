"""Unit tests for the skills_publish · skills_test job code (pure parts — no network)."""

import importlib.util
from pathlib import Path

import pytest

from backend.modules import skills as sk

REPO = Path(__file__).resolve().parents[3]


def _load(job: str):
    spec = importlib.util.spec_from_file_location(f"job_{job}", REPO / "jobs" / job / "main.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PUB = _load("skills_publish")
TEST = _load("skills_test")


def _files():
    md = sk.compose_skill_md(name="zz-x", description="연차를 물을 때 사용한다. 트리거 - 연차", body="# t\n본문\n",
                             project="zz-test", version="0.1.0")
    return {"SKILL.md": md, "ref/detail.md": "상세 표"}


def test_publish_payload_and_hash_match_the_shell():
    files = _files()
    params = sk.encode_payload({"files": files, "content_hash": sk.content_hash(files)})
    got = PUB.decode_payload(params)
    assert got["files"] == files and PUB.content_hash(files) == sk.content_hash(files) == got["content_hash"]


def test_publish_bundle_written_and_linted(tmp_path):
    import sys

    sys.path.insert(0, str(REPO / "packages/provisioner/src"))
    from provisioner import skills

    d = PUB.write_bundle(_files(), tmp_path, "zz-x")
    b = skills.lint(d)
    assert b.name == "zz-x" and set(b.files) == {"SKILL.md", "ref/detail.md"}
    with pytest.raises(ValueError):
        PUB.write_bundle({"../x": "y"}, tmp_path, "zz-y")


def test_publish_rpc_json():
    assert PUB.rpc_json("text/event-stream", 'event: message\ndata: {"result": {"tools": []}}\n') == {"result": {"tools": []}}
    assert PUB.rpc_json("application/json", '{"id": 2}') == {"id": 2}


def test_test_payload_roundtrip_and_prompt():
    p = {"skill": {"name": "zz-x", "description": "d", "body": "b"}, "cases": [{"question": "q", "should_trigger": True}]}
    assert TEST.decode_payload(sk.encode_payload(p)) == p
    msgs = TEST.trigger_messages({"name": "zz-x", "description": "연차"}, [{"name": "other", "description": "기타"}], "q", 1)
    assert "- zz-x: 연차" in msgs[0]["content"] and "- other: 기타" in msgs[0]["content"] and msgs[1]["content"] == "q"
    tool = TEST.load_skill_tool(["zz-x", "other"])
    assert tool["function"]["parameters"]["properties"]["name"]["enum"] == ["zz-x", "other"]


def test_called_skills_and_judge_parse():
    msg = {"tool_calls": [{"function": {"name": "load_skill", "arguments": '{"name": "zz-x"}'}},
                          {"function": {"name": "other_tool", "arguments": "{}"}},
                          {"function": {"name": "load_skill", "arguments": "not json"}}]}
    assert TEST.called_skills(msg) == ["zz-x"] and TEST.called_skills({"content": "hi"}) == []
    assert TEST.parse_judge('설명 {"winner": "b", "reason": "r"}') == {"winner": "B", "reason": "r"}
    assert TEST.parse_judge("garbage")["winner"] == "tie"


def test_summarize():
    rows = [{"should_trigger": True, "triggered": True, "quality": {"winner": "with"}},
            {"should_trigger": True, "triggered": False, "quality": {"winner": "tie"}},
            {"should_trigger": False, "triggered": False},
            {"should_trigger": False, "triggered": True},
            {"should_trigger": False, "triggered": False, "error": "x"}]
    s = TEST.summarize(rows)
    assert s["runs"] == 5 and s["trigger_accuracy"] == 0.4 and s["passed"] is False
    assert (s["should_trigger_hit"], s["should_trigger_total"]) == (1, 2)
    assert (s["should_not_trigger_false"], s["should_not_trigger_total"]) == (1, 3)
    assert (s["with_skill_wins"], s["ties"], s["errors"]) == (1, 1, 1)


def test_run_case_with_fake_gateway():
    class FakeGW:
        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, max_tokens=0):
            return {"tool_calls": [{"function": {"name": "load_skill", "arguments": '{"name": "zz-x"}'}}]}

        def text(self, messages, max_tokens=0):
            self.n += 1
            if "평가자" in messages[0]["content"]:
                # the "with" answer is the one containing the marker
                a = messages[1]["content"].split("## 답 A")[1].split("## 답 B")[0]
                return '{"winner": "%s", "reason": "x"}' % ("A" if "MARK" in a else "B")
            return "MARK 답" if any("불러온 스킬" in m["content"] for m in messages) else "그냥 답"

    skill = {"name": "zz-x", "description": "d", "body": "본문"}
    for idx in range(4):  # both A/B orders
        row = TEST.run_case(FakeGW(), skill, [], {"question": "q", "should_trigger": True}, 0, idx)
        assert row["triggered"] and row["quality"]["winner"] == "with", row
    row = TEST.run_case(FakeGW(), skill, [], {"question": "q", "should_trigger": False}, 0, 0)
    assert row["triggered"] and "quality" not in row
