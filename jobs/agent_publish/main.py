"""agent_publish — place an agent version on the shared harness runtime (plan 7.4 · 7.10 step 0).

Order (Lakebase is the source of truth):
  shell commits agent_versions(status=publishing) + placements(active=false)  →  this job:
  1 experiment per agent, UC trace location fixed on first create (re-run safe)
  2 experiment permissions (runtime SP CAN_EDIT — POC-22, shell SP CAN_EDIT (quality loop), project groups)
  3 UC trace tables: runtime SP MODIFY+SELECT, shell SP SELECT
  4 system prompt → Prompt Registry, alias @production
  5 skills: read descriptions (UC Skills, Volume mirror fallback)
  6 compile placement plan → write the *published copy* to the placements Volume
  → shell reconciler reads this job's result and marks the version published / placement active.

Parameters: --root --spec_b64 --agent_id --agent_version_id --runtime_id --runtime_app --shell_app
--catalog --platform_schema
"""

import argparse
import base64
import json
import logging
import sys

log = logging.getLogger("agent_publish")


def _paths(root: str) -> None:
    for p in ("packages/agent-spec/src", "packages/harness/src", "packages/provisioner/src",
              "packages/platform-core/src", "packages/agent-app-template/src"):
        sys.path.insert(0, f"{root.rstrip('/')}/{p}")


def _app_sp(w, name: str) -> str | None:
    try:
        return w.apps.get(name).service_principal_client_id
    except Exception as e:  # noqa: BLE001
        log.warning("app %s not found: %s", name, e)
        return None


def _slug(name: str) -> str:
    return name.replace("-", "_")


def ensure_experiment(w, catalog: str, schema: str, project_key: str, agent_name: str):
    import mlflow
    from mlflow.entities.trace_location import UnityCatalog

    mlflow.set_tracking_uri("databricks")
    parent = f"/Shared/agent-studio/{project_key}"
    w.workspace.mkdirs(parent)
    path = f"{parent}/{agent_name}"
    existing = mlflow.get_experiment_by_name(path)
    if existing is not None:
        return existing, False
    exp = mlflow.set_experiment(experiment_name=path,
                                trace_location=UnityCatalog(catalog_name=catalog, schema_name=schema,
                                                            table_prefix=_slug(agent_name)))
    return exp, True


def trace_tables(exp, catalog: str, schema: str, agent_name: str) -> list[str]:
    loc = getattr(exp, "trace_location", None)
    names = []
    if loc is not None:
        for attr in ("full_otel_spans_table_name", "full_otel_logs_table_name", "full_annotations_table_name"):
            v = getattr(loc, attr, None)
            if v:
                names.append(v)
    if not names:  # documented naming: <prefix>_otel_spans · _otel_logs · _annotations
        p = f"{catalog}.{schema}.{_slug(agent_name)}"
        names = [f"{p}_otel_spans", f"{p}_otel_logs", f"{p}_annotations"]
    spans = next((n for n in names if n.endswith("_otel_spans")), None)
    if spans:  # metrics table is created too (POC-26) but not exposed on the location object
        names.append(spans[: -len("_otel_spans")] + "_otel_metrics")
        # feedback (👍👎 = log_feedback) reads the trace back: the app SP needs SELECT on the annotations table, which is
        # named <prefix>_otel_annotations (measured 2026-12-15 — app log PERMISSION_DENIED on that table → /feedback 404)
        names.append(spans[: -len("_otel_spans")] + "_otel_annotations")
    return sorted(set(names))


def set_experiment_acl(w, experiment_id: str, *, runtime_sp, shell_sp, owners_group, developers_group):
    from databricks.sdk.service.ml import ExperimentAccessControlRequest as R
    from databricks.sdk.service.ml import ExperimentPermissionLevel as L

    acl = []
    if runtime_sp:
        acl.append(R(service_principal_name=runtime_sp, permission_level=L.CAN_EDIT))
    if shell_sp:
        # CAN_EDIT: the quality loop writes expectations · tags · dataset links; code-app feedback is logged by the shell
        acl.append(R(service_principal_name=shell_sp, permission_level=L.CAN_EDIT))
    acl.append(R(group_name=owners_group, permission_level=L.CAN_EDIT))
    acl.append(R(group_name=developers_group, permission_level=L.CAN_READ))
    w.experiments.update_permissions(experiment_id, access_control_list=acl)  # PATCH = additive
    return [a.as_dict() for a in acl]


def register_prompt(name: str, text: str, semver: str):
    import mlflow

    mlflow.set_registry_uri("databricks-uc")
    try:
        cur = mlflow.genai.load_prompt(f"prompts:/{name}@production")
        if cur.template == text:
            return cur.version, False
    except Exception:  # noqa: BLE001 — first publish
        pass
    p = mlflow.genai.register_prompt(name=name, template=text, commit_message=f"agent version {semver}",
                                     tags={"agent_studio": "true"})
    mlflow.genai.set_prompt_alias(name=name, alias="production", version=p.version)
    return p.version, True


def discovery_candidates(w, raw: str, mirror: str) -> list[dict] | None:
    """Shell sends compact ``[[ref, risk, scope, used_by], …]`` (job parameters stay small); descriptions are read
    here like pinned skills. Unreadable skills are skipped (the runtime could not load them either)."""
    if not raw.strip():
        return None
    from provisioner.skills import parse_frontmatter, read_skill_file

    out = []
    for row in json.loads(raw)[:150]:
        ref, risk, scope = row[0], row[1], row[2]
        used = row[3] if len(row) > 3 else 0
        try:
            cat, sch, leaf = ref.split(".")
            fm = parse_frontmatter(read_skill_file(w, catalog=cat, schema=sch, name=leaf, mirror_root=mirror))
        except Exception as e:  # noqa: BLE001
            log.warning("discovery candidate %s skipped: %s", ref, type(e).__name__)
            continue
        out.append({"ref": ref, "name": leaf, "risk": risk, "scope": scope, "certified": True, "used_by": used,
                    "description": (fm.get("description") or "").strip()})
    return out


def agent_memory(spec) -> dict:
    """Spec ``memory.long_term`` → plan memory of an agent app (store = the app's own, wired by agentbricks deploy)."""
    lt = spec.spec.memory.long_term
    if lt == "off":
        return {}
    return {"long_term": lt, "team_key": spec.metadata.project, "auto_recall": True,
            "retention_days": spec.spec.memory.retention_days}


def deploy_agent_app(w, a, spec, plan, *, exp, exp_path: str, deployment: str, app: str, schema: str, groups: dict,
                     tables: list[str], shell_sp: str | None) -> list[dict]:
    """Build the agent's project (runtime + harness + pinned plan) → agentbricks deploy → app SP grants · app ACL ·
    scale · pool resource (docs/impl-agent-apps.md 2장)."""
    from agent_app_template import apps as appsmod
    from agent_app_template import pools
    from agent_app_template.build import AppConfig, build_project
    from agent_app_template.deploy import auth_env, deploy, ensure_databricks_cli
    from harness.plan import dumps
    from provisioner import ensure

    steps: list[dict] = []
    import tempfile

    # fresh folder per attempt: the serverless retry can land where the first attempt's folder is not removable
    # (measured 2026-12-15: PermissionError on /tmp/agent-studio-apps/<deployment>) — app · store names stay fixed
    work = tempfile.mkdtemp(prefix="agent-studio-apps-")
    src = f"{work}/{deployment}"
    memory = spec.spec.memory.long_term != "off"
    cfg = AppConfig(deployment=deployment, experiment_name=exp_path, experiment_id=exp.experiment_id,
                    catalog=a.catalog, platform_schema=a.platform_schema, agent_id=a.agent_id, memory=memory)
    man = build_project(src, repo_root=a.root, plan=json.loads(dumps(plan)), config=cfg)
    steps.append({"step": "build", **man})
    env = auth_env(w)
    ensure_databricks_cli(env, work)
    policy = appsmod.CostPolicy.from_dict(json.loads(a.policy_json) if a.policy_json.strip() else None)
    d = deploy(src, deployment, env)
    info = w.apps.get(app)
    app_sp = info.service_principal_client_id
    d.update(url=d.get("url") or info.url, app_sp=app_sp)
    steps.append({"step": "deploy", **d})

    grants = []
    if app_sp:  # least privilege: own project schema (prompts · functions · trace tables), skills volume
        grants.append(ensure.ensure_grants(w, "catalog", a.catalog, app_sp, ["USE_CATALOG"]).as_dict())
        grants.append(ensure.ensure_grants(w, "schema", f"{a.catalog}.{schema}", app_sp,
                                           ["USE_SCHEMA", "EXECUTE"]).as_dict())
        for t in tables:
            try:
                grants.append(ensure.ensure_grants(w, "table", t, app_sp, ["MODIFY", "SELECT"]).as_dict())
            except Exception as e:  # noqa: BLE001
                grants.append({"kind": "grant", "natural_key": t, "action": "deferred", "error": str(e)[:200]})
        grants.append(ensure.ensure_grants(w, "schema", f"{a.catalog}.{a.platform_schema}", app_sp,
                                           ["USE_SCHEMA"]).as_dict())
        grants.append(ensure.ensure_grants(w, "volume", f"{a.catalog}.{a.platform_schema}.skills", app_sp,
                                           ["READ_VOLUME"]).as_dict())
        set_experiment_acl(w, exp.experiment_id, runtime_sp=app_sp, shell_sp=shell_sp,
                           owners_group=groups["owners"], developers_group=groups["developers"])
    steps.append({"step": "app_grants", "grants": grants})
    if not memory and app_sp:  # memory turned off → detach: the app SP loses its store grant (store kept until deleted)
        steps.append({"step": "memory_detach", **detach_memory(w, f"memory-stores/{deployment}-memory", app_sp)})
    acl = appsmod.app_acl(spec.metadata.project, shell_sp=shell_sp, groups=list(groups.values()))
    steps.append({"step": "app_acl", "acl": appsmod.set_app_permissions(w, app, acl)})
    lo, hi = policy.scale(a.agent_id)
    steps.append({"step": "scale", **appsmod.set_scale(w, app, lo, hi)})
    pids = pools.pool_ids(spec.model_dump(mode="json"))
    if pids and a.lakebase_branch and a.lakebase_database:  # role created by Apps; GRANT + mapping by the shell
        res = pools.app_database_resource(a.lakebase_branch, a.lakebase_database)
        cur = [r.as_dict() for r in (info.resources or [])]
        if not any(r.get("name") == res["name"] for r in cur):
            w.api_client.do("POST", f"/api/2.0/apps/{app}/update",
                            body={"app": {"resources": cur + [res]}, "update_mask": "resources"})
        conns = sorted({c for p in pids for c in (json.loads(a.pool_connections_json or "{}").get(p) or [])})
        used = [ensure.ensure_grants(w, "connection", c, app_sp, ["USE_CONNECTION"]).as_dict() for c in conns]
        steps.append({"step": "pools", "pool_ids": pids, "role": app_sp, "resource": res["name"], "connections": used})
    return steps


def detach_memory(w, store: str, app_sp: str) -> dict:
    """Revoke the app SP's grant on its own memory store (agentbricks deploy removes the env but keeps the grant)."""
    from databricks.sdk.service.agentkit import PrincipalType, StorePrincipal

    try:
        w.agent_kit.get_memory_store(store)
    except Exception:  # noqa: BLE001 — memory was never on
        return {"store": store, "exists": False}
    try:
        w.agent_kit.revoke_memory_store_permission(
            store, StorePrincipal(name=app_sp, principal_type=PrincipalType.SERVICE_PRINCIPAL))
        return {"store": store, "exists": True, "revoked": True}
    except Exception as e:  # noqa: BLE001 — already revoked
        return {"store": store, "exists": True, "revoked": False, "detail": str(e)[:200]}


def retire_shared_copy(w, a, shared_runtime_id: str, agent_id: str) -> bool:
    """The agent moved to its own app → its copy on the shared runtime stops answering (active=false)."""
    import io

    from harness.plan import PlacementPlan, dumps, placement_path

    path = placement_path(f"/Volumes/{a.catalog}/{a.platform_schema}/placements", shared_runtime_id, agent_id)
    try:
        old = PlacementPlan.model_validate(json.loads(w.files.download(path).contents.read()))
    except Exception:  # noqa: BLE001 — never placed on the shared runtime
        return False
    if old.active:
        w.files.upload(path, io.BytesIO(dumps(old.model_copy(update={"active": False}))), overwrite=True)
    return True


def member_copies(read, list_dirs, root: str, member_id: str, shared_runtime_id: str) -> dict | None:
    """Newest *active* published copy of a member agent: the shared runtime first, then every agent app folder
    (``placements/<app>/<id>.json`` — an agent moved to its own app keeps an inactive shared copy)."""
    found = []
    dirs = [shared_runtime_id] + [d for d in list_dirs(root) if d != shared_runtime_id]
    for d in dirs:
        raw = read(f"{root}/{d}/{member_id}.json")
        if raw and raw.get("active", True):
            found.append(raw)
    if not found:
        return None
    best = max(found, key=lambda r: str(r.get("published_at") or ""))
    return {**best, "members": {}, "workflow": best.get("workflow") or {}}  # depth 1 — members do not call further


def pin_members(w, a, plan, shared_runtime_id: str):
    """감독형 · 흐름 members → their published plans inside this plan (``plan.members``). An agent app only has its own
    plan, so without this a flow or a 감독형 member in an agent app had nothing to run (T190D2)."""
    from harness.plan import member_ids

    ids = member_ids(plan)
    if not ids:
        return plan, {"step": "members", "pinned": [], "missing": []}
    root = f"/Volumes/{a.catalog}/{a.platform_schema}/placements"

    def read(path: str):
        try:
            return json.loads(w.files.download(path).contents.read())
        except Exception:  # noqa: BLE001 — not placed there
            return None

    def list_dirs(r: str) -> list[str]:
        try:
            return [e.name for e in w.files.list_directory_contents(r) if getattr(e, "is_directory", False) and e.name]
        except Exception:  # noqa: BLE001
            return []

    pinned, missing = {}, []
    for mid in ids:
        cp = member_copies(read, list_dirs, root, mid, shared_runtime_id)
        if cp is None:
            missing.append(mid)
        else:
            pinned[mid] = cp
    step = {"step": "members", "pinned": [{"id": k, "semver": v.get("semver"), "runtime_id": v.get("runtime_id")}
                                          for k, v in pinned.items()], "missing": missing}
    return plan.model_copy(update={"members": pinned}), step


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k in ("root", "spec_b64", "agent_id", "agent_version_id", "runtime_id", "runtime_app", "shell_app",
              "catalog", "platform_schema"):
        ap.add_argument(f"--{k}", required=k not in ("shell_app",))
    ap.add_argument("--memory_json", default="", help="plan.memory from the shell (memory rules → store); '' = none")
    ap.add_argument("--discovery_json", default="", help="skills.auto_discover candidates from the shell (filtered library)")
    ap.add_argument("--mode", default="publish", choices=["publish", "preview"],
                    help="preview = draft snapshot for the builder's preview chat: own experiment (<name>__preview), "
                         "placement key <agent_id>~preview, owners · developers only, no Prompt Registry, no memory")
    ap.add_argument("--target", default="agent_app", choices=["agent_app", "shared"],
                    help="agent_app = the agent's own Databricks App (user decision 2026-12-11); shared = shared runtime")
    ap.add_argument("--policy_json", default="", help="cost policy from the admin console (agent_app_template.apps.CostPolicy)")
    ap.add_argument("--retire_shared", default="1", help="1 = the shared-runtime copy stops answering after the move")
    ap.add_argument("--pool_connections_json", default="", help='{"<pool_id>": ["<uc connection>", …]} from the shell')
    ap.add_argument("--lakebase_branch", default="")
    ap.add_argument("--lakebase_database", default="")
    a = ap.parse_args(argv)
    _paths(a.root)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from databricks.sdk import WorkspaceClient

    from agent_spec import AgentSpec
    from harness.plan import PlanPrompt, compile_shared, dumps, placement_path
    from platform_core.jobs import emit_result
    from provisioner import ensure
    from provisioner.skills import parse_frontmatter, read_skill_file

    try:
        spec = AgentSpec.model_validate(json.loads(base64.b64decode(a.spec_b64).decode("utf-8")))
        m = spec.metadata
        schema = f"agt_{m.project.replace('-', '_')}"
        groups = {r: f"agt-{m.project}-{r}" for r in ("owners", "developers", "users")}
        w = WorkspaceClient()
        runtime_sp, shell_sp = _app_sp(w, a.runtime_app), _app_sp(w, a.shell_app) if a.shell_app else None
        steps: list[dict] = []

        preview = a.mode == "preview"
        if preview:  # builders only — the draft never reaches hub users (harness spec Q3)
            groups = {r: g for r, g in groups.items() if r != "users"}
        exp_name = f"{m.name}__preview" if preview else m.name
        placement_id = f"{a.agent_id}~preview" if preview else a.agent_id
        dedicated = a.target == "agent_app" and not preview  # previews stay on the shared runtime
        if dedicated:
            from agent_app_template.naming import app_name, deployment_name

            deployment = deployment_name(m.name, a.agent_id, spec.spec.runtime.deployment_name)
            agent_app = app_name(deployment)
            shared_runtime_id, a.runtime_id = a.runtime_id, agent_app  # plan copy: placements/<app>/<agent_id>.json
            runtime_sp = _app_sp(w, agent_app)  # None on the first deploy → granted after deploy

        # 1 experiment + UC trace location (preview: separate experiment so drafts never mix with published traces)
        exp, created = ensure_experiment(w, a.catalog, schema, m.project, exp_name)
        steps.append({"step": "experiment", "experiment_id": exp.experiment_id, "created": created})

        # 2 experiment ACL
        steps.append({"step": "experiment_acl", "acl": set_experiment_acl(
            w, exp.experiment_id, runtime_sp=runtime_sp, shell_sp=shell_sp,
            owners_group=groups["owners"], developers_group=groups["developers"])})
        steps[-1]["mode"] = a.mode

        # 3 UC grants for the platform app SPs (schema + trace tables)
        tables = trace_tables(exp, a.catalog, schema, exp_name)
        grants = []
        # shell SP: CREATE_TABLE (evaluation dataset eval_<agent>) · CREATE_FUNCTION (new instruction versions, step 5)
        schema_privs = {runtime_sp: ["USE_SCHEMA", "EXECUTE"],
                        shell_sp: ["USE_SCHEMA", "EXECUTE", "CREATE_TABLE", "CREATE_FUNCTION"]}
        for sp, table_privs in ((runtime_sp, ["MODIFY", "SELECT"]), (shell_sp, ["SELECT"])):
            if not sp:
                continue
            grants.append(ensure.ensure_grants(w, "catalog", a.catalog, sp, ["USE_CATALOG"]).as_dict())
            grants.append(ensure.ensure_grants(w, "schema", f"{a.catalog}.{schema}", sp, schema_privs[sp]).as_dict())
            for t in tables:
                try:
                    grants.append(ensure.ensure_grants(w, "table", t, sp, table_privs).as_dict())
                except Exception as e:  # noqa: BLE001 — table created lazily on first trace
                    grants.append({"kind": "grant", "natural_key": t, "action": "deferred", "error": str(e)[:200]})
        if runtime_sp:  # published copies + skills (an agent app has its plan pinned → skills only)
            grants.append(ensure.ensure_grants(w, "schema", f"{a.catalog}.{a.platform_schema}", runtime_sp,
                                               ["USE_SCHEMA", "EXECUTE"]).as_dict())
            for v in (("skills",) if dedicated else ("placements", "skills")):
                grants.append(ensure.ensure_grants(w, "volume", f"{a.catalog}.{a.platform_schema}.{v}",
                                                   runtime_sp, ["READ_VOLUME"]).as_dict())
        steps.append({"step": "grants", "tables": tables, "grants": grants})

        # 4 prompt registry
        text = spec.spec.instructions.text or ""
        prompt_name = f"{a.catalog}.{schema}.{_slug(m.name)}_system"
        if preview:  # draft text as-is; the registry keeps only published versions
            prompt = PlanPrompt(text_snapshot=text)
        elif spec.spec.instructions.prompt_ref and not text:
            import mlflow

            mlflow.set_registry_uri("databricks-uc")
            p = mlflow.genai.load_prompt(spec.spec.instructions.prompt_ref)
            prompt = PlanPrompt(uri=spec.spec.instructions.prompt_ref, name=p.name, version=int(p.version),
                                text_snapshot=p.template)
        else:
            version, new = register_prompt(prompt_name, text, m.version)
            prompt = PlanPrompt(uri=f"prompts:/{prompt_name}@production", name=prompt_name,
                                version=int(version), text_snapshot=text)
            steps.append({"step": "prompt", "name": prompt_name, "version": int(version), "registered": new})

        # 5 skills — descriptions only; the runtime loads bodies on demand
        descs = {}
        mirror = f"/Volumes/{a.catalog}/{a.platform_schema}/skills"
        for sk in spec.spec.skills:
            cat, sch, leaf = sk.ref.split(".")
            md = read_skill_file(w, catalog=cat, schema=sch, name=leaf, mirror_root=mirror)
            descs[sk.ref] = (parse_frontmatter(md).get("description") or "").strip()
        steps.append({"step": "skills", "count": len(descs)})

        # 6 compile + write the published copy
        plan = compile_shared(spec, runtime_id=a.runtime_id, agent_id=placement_id,
                              agent_version_id=a.agent_version_id, experiment_id=exp.experiment_id,
                              allowed_groups=list(groups.values()), prompt=prompt, skill_descriptions=descs,
                              discovery_candidates=discovery_candidates(w, a.discovery_json, mirror))
        if plan.skill_discovery:
            steps.append({"step": "skill_discovery", "candidates": len(plan.skill_discovery.get("candidates") or [])})
        if dedicated:  # own store per agent app (store id comes from AGENT_MEMORY_STORE at runtime)
            plan = plan.model_copy(update={"memory": agent_memory(spec)})
        elif a.memory_json.strip() and not preview:
            plan = plan.model_copy(update={"memory": json.loads(a.memory_json)})
        plan, mstep = pin_members(w, a, plan, shared_runtime_id if dedicated else a.runtime_id)
        steps.append(mstep)
        import io

        path = placement_path(f"/Volumes/{a.catalog}/{a.platform_schema}/placements", a.runtime_id, placement_id)
        w.files.upload(path, io.BytesIO(dumps(plan)), overwrite=True)
        if dedicated:
            steps += deploy_agent_app(w, a, spec, plan, exp=exp, exp_path=f"/Shared/agent-studio/{m.project}/{exp_name}",
                                      deployment=deployment, app=agent_app, schema=schema, groups=groups,
                                      tables=tables, shell_sp=shell_sp)
            runtime_sp = next((s_["app_sp"] for s_ in steps if s_.get("step") == "deploy"), runtime_sp)
            steps.append({"step": "retire_shared", "runtime_id": shared_runtime_id,
                          "retired": a.retire_shared == "1" and retire_shared_copy(w, a, shared_runtime_id, placement_id)})
        result = {"ok": True, "experiment_id": exp.experiment_id, "plan_path": path, "plan_etag": plan.etag(),
                  "prompt": prompt.model_dump(exclude={"text_snapshot"}), "allowed_groups": plan.allowed_groups,
                  "runtime_sp": runtime_sp, "steps": steps, "spec_hash": plan.spec_hash, "mode": a.mode,
                  "agent_ref": plan.ref if not preview else placement_id,
                  "runtime_kind": "agent_app" if dedicated else "shared", "runtime_id": a.runtime_id,
                  "trace_tables": tables}
        if dedicated:
            d = next(s_ for s_ in steps if s_.get("step") == "deploy")
            result.update(app_name=agent_app, app_url=d.get("url"), app_sp=d.get("app_sp"),
                          memory_store=d.get("memory_store"), deployment=deployment,
                          pools=next((s_ for s_ in steps if s_.get("step") == "pools"), None))
    except Exception as e:
        emit_result({"ok": False, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
