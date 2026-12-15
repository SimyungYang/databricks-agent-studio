"""authoring_scaffold Job — Agent Bricks CLI 코드 프로젝트 만들기 (R14, ui-plan-v2 5.4.1).

Serverless task. Input = one scaffold plan (JSON, base64) built by the shell:

1. ``agentbricks init --framework … --server … [--disable-chat-app] --name … --session-store/--memory-store`` (fixed
   store names → idempotent across the serverless automatic retry, PoC-02)
2. ``agentbricks tools add sandbox | mcp <svc> | uc-function <c.s.f> | genie-agent <id> | genie-one``
3. ``agentbricks tracing bind --experiment-name …`` · ``memory unbind`` when long-term memory is off
4. platform wiring (``inject.wire``: Skills MCP · document search · harness limits · instructions · model)
   + flow overlay when the plan carries ``flow_files`` (an Agent Studio flow exported as LangGraph, T190K3)
5. checks: ``agentbricks doctor`` + byte-compile + the wiring edits all applied
6. destination: ``zip`` → UC volume file · ``git`` → workspace Git folder (remote given) or workspace folder ·
   ``deploy`` → ``agentbricks deploy --no-wait`` + ``deployments wait`` with the real Databricks CLI first on PATH

Last stdout line: ``AGENT_STUDIO_RESULT=<json>`` (platform_core.jobs contract). Re-runs on the same plan reuse the
same folder · zip path · app name · stores.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import zipfile



def _here() -> str:
    """Serverless spark_python_task has no ``__file__`` → the bundle passes ``--root`` (other jobs do the same)."""
    for a in sys.argv:
        if a.startswith("--root=") and len(a) > 7:
            return os.path.join(a[7:], "jobs", "authoring_scaffold")
    try:
        return os.path.dirname(os.path.abspath(__file__))
    except NameError:
        return os.getcwd()


sys.path.insert(0, _here())

import inject  # noqa: E402

CLI_VER = "1.30.0"
WORK = "/tmp/agent-studio-scaffold"
RESULT_MARKER = "AGENT_STUDIO_RESULT="
SKIP_DIRS = {".venv", "__pycache__", "node_modules", "mlruns", ".pytest_cache", ".git"}
SKIP_FILES = {".env"}
TOOL_ARGS = {"sandbox": lambda t: [], "genie-one": lambda t: [], "mcp": lambda t: [t["service"]],
             "uc-function": lambda t: [t["function"]], "genie-agent": lambda t: [t["space_id"]]}


def log(*a):
    print("[scaffold]", *a, flush=True)


def emit(result: dict) -> None:
    print(RESULT_MARKER + json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")), flush=True)


class StepError(RuntimeError):
    def __init__(self, step: str, msg: str):
        super().__init__(msg)
        self.step = step


def auth_env() -> dict:
    """Job identity token for the CLI subprocesses (values never printed)."""
    from databricks.sdk import WorkspaceClient

    cfg = WorkspaceClient().config
    bearer = cfg.authenticate()["Authorization"].split(" ", 1)[1]
    # auth vars are replaced; the runtime-version vars stay — without them MLflow (deploy's tracing setup) falls back
    # to reading /databricks/DBR_VERSION, which a serverless subprocess may not open (EACCES → deployed without tracing)
    keep = {"DATABRICKS_RUNTIME_VERSION", "DATABRICKS_ENV_VERSION"}
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATABRICKS_") or k in keep}
    home = f"{WORK}/home"
    os.makedirs(home, exist_ok=True)
    env.update({"DATABRICKS_HOST": cfg.host, "DATABRICKS_TOKEN": bearer, "AGENTBRICKS_DISABLE_AGENT_HINT": "1",
                "MLFLOW_DISABLE_AGENT_HINT": "1", "HOME": home, "MLFLOW_TRACKING_URI": "databricks"})
    return env


def ensure_databricks_cli(env: dict) -> str:
    """Serverless ships a blocking ``databricks`` shim → download the real CLI for this CPU, first on PATH (PoC-02)."""
    import platform
    import urllib.request

    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    d = f"{WORK}/bin"
    p = f"{d}/databricks"
    if not os.path.exists(p):
        url = f"https://github.com/databricks/cli/releases/download/v{CLI_VER}/databricks_cli_{CLI_VER}_linux_{arch}.zip"
        data = urllib.request.urlopen(url, timeout=120).read()
        os.makedirs(d, exist_ok=True)
        zipfile.ZipFile(io.BytesIO(data)).extract("databricks", d)
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    env["PATH"] = d + os.pathsep + env.get("PATH", "")
    if shutil.which("databricks", path=env["PATH"]) != p:
        raise StepError("cli", "databricks CLI still resolves to the shim")
    v = subprocess.run([p, "--version"], capture_output=True, text=True)
    if v.returncode != 0:
        raise StepError("cli", f"downloaded CLI not executable: {v.stderr[:200]}")
    log("databricks CLI", v.stdout.strip(), arch)
    return p


def agentbricks() -> str:
    return shutil.which("agentbricks") or os.path.join(os.path.dirname(sys.executable), "agentbricks")


def run(step: str, cmd: list[str], env: dict, cwd: str = WORK, check: bool = True) -> subprocess.CompletedProcess:
    log(step, "$", " ".join(cmd))
    t = time.time()
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd=cwd)
    out = (r.stdout + r.stderr)[-2500:]
    log(f"{step} exit={r.returncode} ({time.time() - t:.1f}s)")
    print(out, flush=True)
    if check and r.returncode != 0:
        raise StepError(step, out[-600:])
    return r


def init_args(plan: dict, src: str) -> list[str]:
    name = plan["name"]
    a = ["init", "--framework", plan["framework"], "--server", plan.get("server", "agentbricks"), "--name", name]
    if not plan.get("chat_app", True):
        a.append("--disable-chat-app")
    if plan.get("server", "agentbricks") == "agentbricks":
        a += ["--session-store", f"{name}-sessions", "--memory-store", f"{name}-memory"]
    return a + [src]


def tool_args(t: dict, src: str) -> list[str]:
    kind = t["kind"]
    a = ["tools", "add", kind, *TOOL_ARGS[kind](t)]
    if t.get("name"):
        a += ["--name", t["name"]]
    if t.get("auth") in ("user", "app"):
        a += ["--auth", t["auth"]]
    return a + ["--source", src]


def scaffold(plan: dict, env: dict) -> tuple[str, list[dict]]:
    ab = agentbricks()
    src = os.path.join(WORK, plan["name"])
    shutil.rmtree(src, ignore_errors=True)  # idempotent: the serverless retry starts from a clean folder
    os.makedirs(WORK, exist_ok=True)
    steps = []
    run("init", [ab, "-o", "json", *init_args(plan, src)], env)
    steps.append({"step": "init", "ok": True})
    for t in plan.get("tools") or []:
        run(f"tools:{t['kind']}", [ab, "-o", "json", *tool_args(t, src)], env)
        steps.append({"step": f"tools add {t['kind']}", "ok": True})
    exp = (plan.get("platform") or {}).get("experiment")
    if exp:
        run("tracing", [ab, "-o", "json", "tracing", "bind", "--experiment-name", exp, "--source", src], env)
        steps.append({"step": "tracing bind", "ok": True, "detail": exp})
    if plan.get("server", "agentbricks") == "agentbricks" and not (plan.get("platform") or {}).get("memory"):
        run("memory", [ab, "-o", "json", "memory", "unbind", "--source", src], env)
        steps.append({"step": "memory unbind", "ok": True})
    w = inject.wire(src, plan)
    steps.append({"step": "platform wiring", "ok": True, "detail": ",".join(w["edits"])})
    if plan.get("flow_files"):
        done = flow_overlay(src, plan["flow_files"])
        steps.append({"step": "flow overlay", "ok": True, "detail": "; ".join(done) or "변경 없음"})
    return src, steps


def _overlay_module():
    """흐름 얹기 규칙 = 셸의 ``workflows/overlay.py`` 하나 (트랙 J2, 순수 함수). 번들은 ``apps/shell/dist_app`` 를 함께
    올리므로 배포본은 그 사본을, 로컬 시험은 원본 트리를 씀 — 규칙을 여기 다시 쓰지 않음."""
    import importlib.util

    root = os.path.dirname(os.path.dirname(_here()))
    for rel in ("apps/shell/dist_app/backend/modules/workflows/overlay.py", "apps/shell/backend/modules/workflows/overlay.py"):
        p = os.path.join(root, rel)
        if os.path.exists(p):
            spec = importlib.util.spec_from_file_location("as_flow_overlay", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            return mod
    raise StepError("flow overlay", "흐름 얹기 규칙(workflows/overlay.py)을 찾지 못했습니다 — 셸 번들을 다시 배포하세요")


def flow_overlay(src: str, flow_files: dict[str, str]) -> list[str]:
    """흐름 에이전트에서 만든 코드 프로젝트 (T190K3 · J 요청): 내보낸 ``agent/flow_graph.py`` · ``flow.json`` · ``FLOW.md`` 를
    얹고 ``create_agent_graph`` 가 ``create_flow_graph(checkpointer=checkpointer())`` 를 돌려주게 한 곳 고침 (멱등).
    ``flow_files`` = ``GET /api/workflows/agents/{id}/export`` 의 files — 셸이 계획에 담아 보냄."""
    OV = _overlay_module()
    cur = {}
    for rel in ("agent/agent.py", *flow_files):
        p = os.path.join(src, rel)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                cur[rel] = f.read()
    try:
        files, done = OV.overlay(cur, flow_files)
    except OV.OverlayError as e:
        raise StepError("flow overlay", str(e)) from e
    for rel, text in files.items():
        p = os.path.join(src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    return done


def checks(src: str, env: dict) -> list[dict]:
    import py_compile

    out = []
    r = run("doctor", [agentbricks(), "-o", "json", "doctor", src], env, check=False)
    try:
        d = json.loads(r.stdout)
        bad = [c["id"] for c in d.get("checks", []) if c.get("status") == "fail"]
        out.append({"item": "agentbricks doctor", "ok": bool(d.get("onboarded")) and not bad, "detail": ",".join(bad)})
    except json.JSONDecodeError:
        out.append({"item": "agentbricks doctor", "ok": r.returncode == 0, "detail": r.stdout[-200:]})
    errs = []
    for root, _dirs, files in os.walk(src):
        if any(s in root for s in (".venv", "node_modules")):
            continue
        for f in files:
            if f.endswith(".py"):
                try:
                    py_compile.compile(os.path.join(root, f), doraise=True)
                except py_compile.PyCompileError as e:
                    errs.append(f"{f}: {e.msg[:120]}")
    out.append({"item": "파이썬 구문", "ok": not errs, "detail": "; ".join(errs[:5])})
    m = json.load(open(os.path.join(src, ".agentstudio.json"), encoding="utf-8"))
    out.append({"item": "플랫폼 연결", "ok": len(m.get("wiring") or []) == 7, "detail": ",".join(m.get("wiring") or [])})
    return out


def files_of(src: str) -> dict[str, bytes]:
    """Project files to hand over — no local env (.env holds a profile name), virtualenv, caches or dev state."""
    out = {}
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel_root = os.path.relpath(root, src)
        for f in files:
            rel = os.path.normpath(os.path.join(rel_root, f))
            if f in SKIP_FILES or f.endswith(".pyc") or (rel.startswith(".agentbricks/") and f != "project.toml"):
                continue
            out[rel] = open(os.path.join(root, f), "rb").read()
    return out


def make_zip(name: str, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in sorted(files.items()):
            z.writestr(f"{name}/{rel}", data)
    return buf.getvalue()


def to_volume(w, dest: dict, name: str, files: dict[str, bytes]) -> dict:
    path = f"{dest['volume_dir'].rstrip('/')}/{name}.zip"
    data = make_zip(name, files)
    w.files.upload(path, io.BytesIO(data), overwrite=True)
    return {"kind": "zip", "path": path, "bytes": len(data), "files": len(files)}


def to_workspace(w, dest: dict, files: dict[str, bytes]) -> dict:
    """Git folder when a remote is given (files land as uncommitted changes → the user commits with their own Git
    credential in the Git dialog); otherwise a workspace folder."""
    from databricks.sdk.service.workspace import ImportFormat

    path = dest["workspace_dir"].rstrip("/")
    out: dict = {"kind": "git", "path": path, "git": False}
    if dest.get("git_url"):
        try:
            existing = next(iter(w.repos.list(path_prefix=path)), None)
            repo = existing if existing and existing.path == path else w.repos.create(
                url=dest["git_url"], provider=dest.get("git_provider") or "gitHub", path=path)
            out.update(git=True, repo_id=repo.id, git_url=dest["git_url"], branch=getattr(repo, "branch", None))
        except Exception as e:  # noqa: BLE001 — no Git credential / private remote → plain folder + reason
            out["git_error"] = f"{type(e).__name__}: {str(e)[:300]}"
            path = path + "-files"
            out["path"] = path
    w.workspace.mkdirs(path)
    for rel, data in sorted(files.items()):
        full = f"{path}/{rel}"
        parent = full.rsplit("/", 1)[0]
        if parent != path:
            w.workspace.mkdirs(parent)
        w.workspace.upload(full, io.BytesIO(data), format=ImportFormat.AUTO, overwrite=True)
    out["files"] = len(files)
    return out


def ensure_experiment(w, name: str | None) -> str | None:
    """Trace experiment made before deploy (PoC-02: Job deploys did not get one) — parent folder + experiment."""
    if not name:
        return None
    w.workspace.mkdirs(name.rsplit("/", 1)[0])
    try:
        return w.experiments.get_by_name(experiment_name=name).experiment.experiment_id
    except Exception:  # noqa: BLE001 — not found → create
        return w.experiments.create_experiment(name=name).experiment_id


def app_experiment(w, app: str) -> str | None:
    a = w.apps.get(app)
    for r in a.resources or []:
        if getattr(r, "experiment", None) is not None and r.experiment.experiment_id:
            return str(r.experiment.experiment_id)
    return None


def deploy(plan: dict, src: str, env: dict) -> dict:
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    ensure_databricks_cli(env)
    exp_id = ensure_experiment(w, (plan.get("platform") or {}).get("experiment"))
    ab = agentbricks()
    name = plan["name"]
    app = f"agent-bricks-{name}"
    args = [ab, "-o", "json", "deploy", name, "--no-wait", "--source", src, "--allow-user-scope-update"]
    run("deploy", args, env)
    t = time.time()
    while True:
        r = run("deploy:wait", [ab, "-o", "json", "deployments", "wait", app, "--source", src], env, check=False)
        if r.returncode == 0:
            break
        if r.returncode != 75:  # 75 = still deploying
            raise StepError("deploy", (r.stdout + r.stderr)[-600:])
        if time.time() - t > 1500:
            raise StepError("deploy", "deployments wait timed out (25 min)")
    log_file = os.path.join(src, ".agentbricks", f"deploy-{app}.log")
    if os.path.exists(log_file):  # tracing is best-effort inside deploy → keep its error for the check below
        import re

        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", open(log_file, encoding="utf-8", errors="replace").read())
        i = text.find("Tracing setup failed")
        if i >= 0:
            log("deploy tracing error:", re.sub(r"[│\s]+", " ", text[i:i + 900]))
    a = w.apps.get(app)
    bound = app_experiment(w, app)
    return {"kind": "deploy", "app_name": app, "url": a.url, "seconds": round(time.time() - t),
            "state": getattr(getattr(a.app_status, "state", None), "value", None),
            "experiment_id": bound or exp_id, "trace_bound": bool(bound)}


def experiment_id(name: str | None) -> str | None:
    if not name:
        return None
    try:
        from databricks.sdk import WorkspaceClient

        e = WorkspaceClient().experiments.get_by_name(experiment_name=name)
        return e.experiment.experiment_id if e and e.experiment else None
    except Exception:  # noqa: BLE001 — created at deploy; zip / git destinations have none yet
        return None


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan_b64", required=True)
    ap.add_argument("--root", default="")
    a, _ = ap.parse_known_args(argv)
    plan = json.loads(base64.b64decode(a.plan_b64).decode())
    dest = plan.get("destination") or {"kind": "zip"}
    result: dict = {"ok": False, "name": plan.get("name"), "framework": plan.get("framework"),
                    "project_key": plan.get("project_key"), "agent_id": plan.get("agent_id"),
                    "destination": dest.get("kind"), "plan_hash": inject.plan_hash(plan), "steps": []}
    try:
        from databricks.sdk import WorkspaceClient

        w = WorkspaceClient()
        env = auth_env()
        src, steps = scaffold(plan, env)
        result["steps"] = steps
        result["checks"] = checks(src, env)
        if not all(c["ok"] for c in result["checks"]):
            raise StepError("checks", "검사 실패: " + ", ".join(c["item"] for c in result["checks"] if not c["ok"]))
        files = files_of(src)
        outputs = []
        if dest.get("volume_dir"):  # a zip is always kept (download · re-import), whatever the destination
            outputs.append(to_volume(w, dest, plan["name"], files))
        if dest.get("kind") == "git":
            outputs.append(to_workspace(w, dest, files))
        if dest.get("kind") == "deploy":
            d = deploy(plan, src, env)
            outputs.append(d)
            result["steps"].append({"step": "deploy", "ok": True})
            result["checks"].append({"item": "트레이스 실험 연결", "ok": d["trace_bound"],
                                     "detail": d.get("experiment_id") or "앱 리소스에 실험 없음"})
        result["outputs"] = outputs
        result["experiment"] = (plan.get("platform") or {}).get("experiment")
        result["experiment_id"] = next((o.get("experiment_id") for o in outputs if o.get("experiment_id")), None) \
            or experiment_id(result["experiment"])
        result["ok"] = True
    except StepError as e:
        result.update(error=str(e)[:1500], failed_step=e.step)
    except inject.AnchorError as e:
        result.update(error=str(e), failed_step="platform wiring")
    except Exception as e:  # noqa: BLE001 — report, the shell shows the failed step + log link
        result.update(error=f"{type(e).__name__}: {str(e)[:1200]}", failed_step="unexpected")
    emit(result)
    if not result["ok"]:
        raise SystemExit(1)
    return result


if __name__ == "__main__":
    main()
