"""Shared pieces of the track L e2e suite: target (local · deployed), API client, track gate, cross-screen checks.

Targets
- ``AS_E2E=deployed`` — https://agent-studio-shell-…databricksapps.com, CLI profile through SDK default auth
  (``Authorization`` header for both httpx and the browser context). One identity only (the CLI user).
- ``AS_E2E=local`` — ``local_server.py`` (API :8710 · UI :5710). Role simulation with ``as_=<email>``.
Write steps (register a project · publish · approve) run only with ``AS_E2E_WRITE=1`` and only on ``zz-`` keys.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

HERE = Path(__file__).resolve().parent
DEPLOYED = os.environ.get("AS_SHELL_URL", "https://agent-studio-shell-<workspace-id>.aws.databricksapps.com")
PROFILE = os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")
MODE = os.environ.get("AS_E2E", "")
WRITE = os.environ.get("AS_E2E_WRITE") == "1"
# The one project key track L writes into — local (dev-slice) and deployed (운영 Lakebase) use different keys so the
# workspace resources the provisioner makes for one never collide with the other. Deployed writes: zz-e2e-* only (리드 12-16).
ZZ = os.environ.get("AS_E2E_PROJECT", "zz-e2e-d" if MODE == "deployed" else "zz-e2e-l")
REPORT = Path(os.environ.get("AS_E2E_REPORT", "/tmp/t190l/consistency.jsonl"))

# Track status — a track's scenarios run as xfail (non-strict) until the track is marked done here or in
# AS_E2E_TRACKS=B,C… . XPASS = already works; XFAIL = not yet (the reason is in the report).
TRACKS_FILE = HERE / "tracks_done.txt"


def tracks_done() -> set[str]:
    done = set(os.environ.get("AS_E2E_TRACKS", "").replace(" ", "").split(",")) - {""}
    if TRACKS_FILE.exists():
        done |= {ln.split("#")[0].strip() for ln in TRACKS_FILE.read_text().splitlines()} - {""}
    return done


def track(letter: str):
    """Decorator: scenario owned by track <letter>. Not done → xfail(strict=False) so it still runs and reports."""
    if letter in tracks_done():
        return pytest.mark.track(letter)

    def deco(fn):
        fn = pytest.mark.track(letter)(fn)
        return pytest.mark.xfail(strict=False, reason=f"트랙 {letter} 구현 중 (tracks_done.txt 에 없음)")(fn)

    return deco


def need_write():
    if not WRITE:
        pytest.skip("쓰기 단계 — AS_E2E_WRITE=1 일 때만 (zz- 과제)")
    if MODE == "deployed" and not ZZ.startswith("zz-e2e-"):
        pytest.fail(f"배포본 쓰기는 과제 키 zz-e2e-* 만 (지금 {ZZ})")


def blocked(step: str, why: str):
    """배포본 쓰기 흐름이 막힌 지점 — 기록하고 xfail (막힌 지점까지만 돌림, 리드 12-16)."""
    record("blocked", step=step, why=why)
    pytest.xfail(f"막힘 — {step}: {why}")


@dataclass
class Target:
    mode: str
    api_base: str
    ui_base: str
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def local(self) -> bool:
        return self.mode == "local"


def auth_headers() -> dict[str, str]:
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient(profile=PROFILE).config.authenticate()


def make_target() -> Target:
    if MODE == "deployed":
        return Target("deployed", DEPLOYED, DEPLOYED, auth_headers())
    if MODE == "local":
        api = os.environ.get("AS_E2E_API", "http://127.0.0.1:8710")
        return Target("local", api, os.environ.get("AS_E2E_UI", "http://127.0.0.1:5710"))
    raise RuntimeError("AS_E2E must be 'local' or 'deployed'")


class ApiError(AssertionError):
    pass


class Api:
    """httpx client. ``as_`` (local only) = simulated caller e-mail (groups from roles.json)."""

    def __init__(self, t: Target, as_: str | None = None):
        self.t = t
        h = dict(t.headers)
        if as_:
            if not t.local:
                pytest.skip("역할 바꿔 보기는 로컬에서만 (배포본은 CLI 사용자 한 명)")
            h["X-E2E-As"] = as_
        self.c = httpx.Client(base_url=t.api_base, headers=h, timeout=float(os.environ.get("AS_E2E_TIMEOUT", "120")))

    def req(self, method: str, path: str, expect=(200,), **kw):
        r = self.c.request(method, path, **kw)
        if r.status_code not in expect:
            raise ApiError(f"{method} {path} → {r.status_code} {r.text[:500]}")
        ct = r.headers.get("content-type", "")
        return r.json() if "json" in ct else r.text

    def get(self, path, **kw):
        return self.req("GET", path, **kw)

    def post(self, path, **kw):
        return self.req("POST", path, **kw)

    def items(self, path, key="items"):
        d = self.get(path)
        return d.get(key, []) if isinstance(d, dict) else d

    def wait_job(self, run_id, timeout_s=900):
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            j = self.get(f"/api/core/jobs/{run_id}")
            if j.get("state") in ("succeeded", "failed"):
                return j
            time.sleep(8)
        raise ApiError(f"job {run_id} not finished in {timeout_s}s")


# ---------- cross-screen value check ("같은 값 대조") ----------

def record(kind: str, **kv):
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with REPORT.open("a") as f:
        f.write(json.dumps({"at": time.strftime("%H:%M:%S"), "mode": MODE, "kind": kind, **kv}, ensure_ascii=False) + "\n")


def same(label: str, values: dict[str, object]):
    """All places must show the same value. Records every comparison; fails with the full table on mismatch."""
    distinct = {json.dumps(v, ensure_ascii=False, sort_keys=True, default=str) for v in values.values()}
    ok = len(distinct) <= 1
    record("same", label=label, ok=ok, values={k: v for k, v in values.items()})
    assert ok, f"[{label}] 화면마다 값이 다름: " + " · ".join(f"{k}={v}" for k, v in values.items())


NUM = re.compile(r"(\d[\d,]*)\s*(건|개|명)")


def num_near(text: str, anchor: str, unit: str = "") -> int | None:
    """First number (optionally with unit 건/개/명) shown right after ``anchor`` in a screen's innerText."""
    i = text.find(anchor)
    if i < 0:
        return None
    m = re.search(r"(\d[\d,]*)\s*" + (re.escape(unit) if unit else ""), text[i + len(anchor): i + len(anchor) + 80])
    return int(m.group(1).replace(",", "")) if m else None
