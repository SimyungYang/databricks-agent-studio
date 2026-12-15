"""Harness profile versions on a UC volume → the same registry as the built-ins (R15 · resolve)."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from agent_spec import profile_store as S
from agent_spec import profiles as P
from agent_spec import validate_spec


def test_build_dump_parse_register_round_trip():
    base = P.PROFILES["readonly@1"]
    doc = S.build("readonly", 2, label="조회형 v2", base_values=base, changes={"model_call_limit": 20, "max_steps": 30},
                  meta={"created_by": "a@x.com", "note": "한도 올림"})
    assert doc["ref"] == "readonly@2" and doc["values"]["model_call_limit"] == 20
    assert doc["values"]["retry"] == base["retry"]  # not editable → kept
    back = S.parse(S.dump(doc))
    assert back == doc
    assert S.register(back) is True
    try:
        assert P.resolve("readonly@2", {"tool_call_limit": 7})["model_call_limit"] == 20
        assert P.check_overrides("readonly@2", {"max_steps": 99}) != []  # ranges still apply
        spec = {"metadata": {"name": "x-agent", "display_name": "x", "project": "zz-test", "owner_group": "agt-zz-test-owners"},
                "spec": {"model": {"service": "c.s.llm"}, "instructions": {"text": "hi"},
                         "harness": {"profile": "readonly@2", "overrides": {"tool_call_limit": 6}}}}
        assert validate_spec(spec).ok
    finally:
        P.PROFILES.pop("readonly@2", None)
        P.LABELS.pop("readonly@2", None)


def test_only_enforced_keys_are_editable_and_ranges_checked():
    with pytest.raises(ValueError, match="강제하지 않는"):
        S.build("p1", 1, label="x", base_values=P.PROFILES["readonly@1"], changes={"retry": 1})
    with pytest.raises(ValueError, match="정수"):
        S.build("p1", 1, label="x", base_values=P.PROFILES["readonly@1"], changes={"max_steps": 999})
    with pytest.raises(ValueError, match="ID"):
        S.build("P_1", 1, label="x", base_values={})
    assert set(S.EDITABLE) <= set(P.FIELD_BY_KEY)


def test_builtins_never_replaced_and_bad_files_skipped():
    fake = dict(S.builtin_docs()[0])
    fake["values"] = dict(fake["values"], max_steps=5)
    assert S.register(fake) is False and P.PROFILES[fake["ref"]]["max_steps"] != 5
    assert {d["ref"] for d in S.builtin_docs()} == {"readonly@1", "action@1", "external@1"}
    assert S.register_texts(["id: x\nversion: 1\nref: y@1\n", ":::"]) == []
    assert S.split_ref("action@12") == ("action", 12)
    with pytest.raises(ValueError):
        S.split_ref("action")
    assert S.version_path("/Volumes/c/s/v/hp/", "action", 3) == "/Volumes/c/s/v/hp/action/v0003.yaml"


def test_load_volume_with_files_api_shape():
    doc = S.build("night", 1, label="야간", base_values=P.PROFILES["action@1"], changes={"hitl_policy": "all_tools"})
    files = {"/b/night/v0001.yaml": S.dump(doc).encode()}

    class Files:
        def list_directory_contents(self, path):
            if path == "/b":
                return [SimpleNamespace(path="/b/night", is_directory=True)]
            return [SimpleNamespace(path=p, is_directory=False) for p in files if p.startswith(path + "/")]

        def download(self, path):
            return SimpleNamespace(contents=io.BytesIO(files[path]))

    try:
        assert S.load_volume(SimpleNamespace(files=Files()), "/b") == ["night@1"]
        assert P.resolve("night@1", {})["hitl_policy"] == "all_tools"
    finally:
        P.PROFILES.pop("night@1", None)
        P.LABELS.pop("night@1", None)

    class Missing:
        def list_directory_contents(self, path):
            raise FileNotFoundError(path)

    assert S.load_volume(SimpleNamespace(files=Missing()), "/nope") == []
