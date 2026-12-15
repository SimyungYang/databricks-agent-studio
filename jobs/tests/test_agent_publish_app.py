"""agent_publish --target agent_app helpers (no workspace calls)."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for p in ("packages/agent-app-template/src", "packages/agent-spec/src", "packages/harness/src",
          "packages/platform-core/src", "packages/provisioner/src", "jobs/agent_publish"):
    sys.path.insert(0, str(ROOT / p))

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("agent_publish_main", ROOT / "jobs" / "agent_publish" / "main.py")
job = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(job)


def _spec_obj(long_term="off"):
    return SimpleNamespace(metadata=SimpleNamespace(project="hr-regs"),
                           spec=SimpleNamespace(memory=SimpleNamespace(long_term=long_term, retention_days=90)))


def test_agent_memory_follows_the_spec_toggle():
    assert job.agent_memory(_spec_obj("off")) == {}
    m = job.agent_memory(_spec_obj("per_user"))
    assert m["long_term"] == "per_user" and "store" not in m  # store = the app's own (AGENT_MEMORY_STORE)


class _Files:
    def __init__(self, data: dict):
        self.data, self.uploads = data, {}

    def download(self, path):
        if path not in self.data:
            raise FileNotFoundError(path)
        return SimpleNamespace(contents=io.BytesIO(self.data[path]))

    def upload(self, path, fh, overwrite=False):
        self.uploads[path] = fh.read()


def test_retire_shared_copy_sets_inactive_once():
    plan = {"runtime_id": "rt-std-a", "agent_id": "a1", "agent_name": "n", "display_name": "d", "project_key": "p",
            "agent_version_id": "v", "semver": "0.1.0", "spec_hash": "h", "allowed_groups": [], "experiment_id": "1",
            "model": {}, "prompt": {"text_snapshot": "t"}, "harness": {}}
    path = "/Volumes/c/agent_platform/placements/rt-std-a/a1.json"
    w = SimpleNamespace(files=_Files({path: json.dumps(plan).encode()}))
    a = SimpleNamespace(catalog="c", platform_schema="agent_platform")
    assert job.retire_shared_copy(w, a, "rt-std-a", "a1") is True
    assert json.loads(w.files.uploads[path])["active"] is False
    assert job.retire_shared_copy(w, a, "rt-std-a", "missing") is False


def test_trace_tables_include_otel_annotations_for_feedback():
    """T190D: /feedback reads the trace back → the app SP needs SELECT on <prefix>_otel_annotations."""
    from types import SimpleNamespace

    loc = SimpleNamespace(full_otel_spans_table_name="c.agt_k.a_otel_spans", full_otel_logs_table_name="c.agt_k.a_otel_logs",
                          full_annotations_table_name=None)
    names = job.trace_tables(SimpleNamespace(trace_location=loc), "c", "agt_k", "a")
    assert names == ["c.agt_k.a_otel_annotations", "c.agt_k.a_otel_logs", "c.agt_k.a_otel_metrics", "c.agt_k.a_otel_spans"]
    assert "c.agt_k.zz_x_otel_annotations" in job.trace_tables(SimpleNamespace(trace_location=None), "c", "agt_k", "zz-x")
