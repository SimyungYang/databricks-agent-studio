"""세션 작업 공간: paths stay inside the session folder · one sandbox per session · files from the volume."""
import asyncio
import json

import pytest

from harness import workspace_tool as wt

ROOT = "/Volumes/c/agt_x/knowledge/_sessions/kim/s1"


class FakeIO:
    def __init__(self, gone_once=False):
        self.files: dict[str, bytes] = {}
        self.calls: list[tuple[str, dict]] = []
        self.dirs: set[str] = set()
        self.gone_once = gone_once

    async def mcp_call(self, name, args):
        self.calls.append((name, args))
        if name == "run_code":
            if self.gone_once and args.get("sandbox_id"):
                self.gone_once = False
                return {"isError": True, "content": [{"type": "text", "text": "Sandbox not found"}]}
            sid = args.get("sandbox_id") or f"sbx-{len(self.calls)}"
            self.files[f"{ROOT}/out.txt"] = b"hello"
            return {"isError": False, "structuredContent": {"sandbox_id": sid, "output": "ok\n", "outcome": "succeeded",
                                                            "exit_code": 0}}
        return {"isError": False, "content": []}

    async def get(self, path):
        return self.files.get(path)

    async def put(self, path, data):
        self.files[path] = data

    async def ls(self, path):
        out, seen = [], set()
        for p, d in self.files.items():
            if p.startswith(path + "/"):
                rest = p[len(path) + 1:]
                head = rest.split("/")[0]
                if head in seen:
                    continue
                seen.add(head)
                is_dir = "/" in rest
                out.append({"path": f"{path}/{head}" + ("/" if is_dir else ""), "is_directory": is_dir,
                            "file_size": None if is_dir else len(d)})
        return out

    async def mkdirs(self, path):
        self.dirs.add(path)


def test_session_dir_and_safe_path():
    assert wt.session_dir("c", "agt_x", "kim.lee@x.com", "s/1") == "/Volumes/c/agt_x/knowledge/_sessions/kim.lee/s_1"
    with pytest.raises(ValueError):
        wt.session_dir("c;drop", "s", "a@b", "x")
    assert wt.safe_path(ROOT, "./out/a.md") == f"{ROOT}/out/a.md"
    assert wt.safe_path(ROOT, ".hidden") == f"{ROOT}/.hidden"
    for bad in ("../x", "/etc/passwd", "a/../../x", "", wt.MANIFEST):
        with pytest.raises(ValueError):
            wt.safe_path(ROOT, bad)


def test_wrap_code_runs_in_folder():
    sh = wt.wrap_code("ls", "sh", "/Volumes/c/s/v/it's")
    assert sh.startswith("mkdir -p '/Volumes/c/s/v/it'\"'\"'s' && cd ")
    py = wt.wrap_code("print(1)", "python", ROOT)
    assert f"_os.chdir({ROOT!r})" in py and py.endswith("print(1)")


def test_state_and_outputs():
    m = wt.new_manifest("s1", now=100)
    assert wt.state_of(None) == "none" and wt.state_of(m, now=101) == "ready"
    assert wt.state_of(m | {"sandbox_id": "x"}, now=101) == "running"
    assert wt.state_of(m, now=100 + wt.TTL_S) == "expired" and wt.state_of(m | {"ended": True}) == "ended"
    assert wt.run_output({"structuredContent": {"output": "x", "exit_code": 1, "sandbox_id": "s"}}) == ("x", True, "s")
    assert wt.run_output({"content": [{"type": "text", "text": "bad"}], "isError": True})[1] is True
    assert wt.is_gone("Sandbox not found") and not wt.is_gone("ZeroDivisionError")


def test_run_reuses_one_sandbox_and_records_manifest():
    io = FakeIO()
    s = wt.WorkspaceSession(ROOT, "s1", io)
    text, err = asyncio.run(s.run("print(1)"))
    assert text == "ok\n" and not err and ROOT in io.dirs
    asyncio.run(s.run("ls", "sh"))
    runs = [a for n, a in io.calls if n == "run_code"]
    assert "sandbox_id" not in runs[0] and runs[1]["sandbox_id"] == "sbx-1" and runs[1]["language"] == "sh"
    st = asyncio.run(s.status())
    assert st["state"] == "running" and st["runs"] == 2 and st["sandbox_id"] == "sbx-1"


def test_run_recreates_when_sandbox_gone():
    io = FakeIO(gone_once=True)
    s = wt.WorkspaceSession(ROOT, "s1", io)
    io.files[f"{ROOT}/{wt.MANIFEST}"] = json.dumps(wt.new_manifest("s1") | {"sandbox_id": "old"}).encode()
    text, err = asyncio.run(s.run("print(1)"))
    assert not err and asyncio.run(s.status())["sandbox_id"] != "old"


def test_files_read_write_end():
    io = FakeIO()
    s = wt.WorkspaceSession(ROOT, "s1", io)
    assert asyncio.run(s.call("workspace_files", {}))[0] == "작업 공간이 비어 있습니다"
    assert asyncio.run(s.call("workspace_write", {"path": "out/r.md", "content": "# 보고"})) == ("저장했습니다: out/r.md", False)
    fs = asyncio.run(s.files())
    assert [f["path"] for f in fs] == ["out", "out/r.md"] and fs[0]["dir"]  # manifest hidden
    assert asyncio.run(s.call("workspace_read", {"path": "out/r.md"})) == ("# 보고", False)
    assert asyncio.run(s.call("workspace_read", {"path": "nope.txt"}))[1] is True
    assert asyncio.run(s.call("workspace_read", {"path": "../x"}))[1] is True
    asyncio.run(s.run("x"))
    assert asyncio.run(s.end()) == {"state": "ended"}
    assert ("delete_sandbox", {"sandbox_id": "sbx-1"}) in io.calls
    assert asyncio.run(s.status())["state"] == "ended"
    asyncio.run(s.run("y"))  # a new run after end → new manifest, new sandbox
    assert asyncio.run(s.status())["state"] == "running"


def test_tool_specs_names_safe():
    assert [t["name"] for t in wt.TOOL_SPECS] == list(wt.TOOL_NAMES)
    for t in wt.TOOL_SPECS:
        assert t["parameters"]["type"] == "object"
