"""Branch tests with an in-memory fake WorkspaceClient: missing → create, present → no-op (2nd run diff 0).

The real-API check is jobs/provisioner_ws run twice against the workspace (tests/test_api.py · notes).
"""

from types import SimpleNamespace

from databricks.sdk.errors import NotFound

from provisioner import ensure
from provisioner.run import ProjectRequest, provision


class FakeApi:
    def __init__(self, state):
        self.s = state
        self.calls = []

    def do(self, method, path, query=None, body=None):
        self.calls.append((method, path))
        s = self.s
        if path == "/api/2.0/identity/groups" and method == "GET":
            name = query["filter"].split('"')[1]
            # loose matching like the real proxy: return near-matches too
            return {"groups": [{"group_id": gid, "group_name": n} for n, gid in s["groups"].items()
                               if name in n or n in name]}
        if path == "/api/2.0/identity/groups" and method == "POST":
            gid = str(1000 + len(s["groups"]))
            s["groups"][body["group_name"]] = gid
            return {"group_id": gid, "group_name": body["group_name"]}
        if path.startswith("/api/2.0/identity/workspace-assignments"):
            if method == "GET":
                pid = path.rsplit("/", 1)[1]
                if pid not in s["assign"]:
                    raise NotFound("no")
                return {}
            s["assign"].add(str(body["principal_id"]))
            return {}
        if path.startswith("/api/2.0/identity/groups/") and "/direct-members" not in path:
            return {"group_id": path.rsplit("/", 1)[1], "account_id": "acct-1"}
        if path.startswith("/api/2.1/unity-catalog/permissions/"):  # raw grants (privileges the SDK enum lacks)
            st, full = path.split("/")[5], path.split("/", 6)[6]
            if method == "GET":
                pr = query["principal"]
                return {"privilege_assignments": [{"principal": pr, "privileges": sorted(
                    s["grants"].get((st, full, pr), set()))}]}
            for ch in body["changes"]:
                s["grants"].setdefault((st, full, ch["principal"]), set()).update(ch["add"])
            s.setdefault("raw_patches", []).append((st, full))
            return {}
        if path == "/api/2.0/preview/accounts/access-control/rule-sets":
            rs = s.setdefault("rule_sets", {})
            if method == "GET":
                return rs.get(query["name"], {"name": query["name"], "etag": "e0", "grant_rules": [
                    {"role": "roles/group.manager", "principals": ["users/o@x.com"]}]})
            rs[body["name"]] = {**body["rule_set"], "etag": "e1"}
            s.setdefault("rule_set_puts", []).append(body["name"])
            return rs[body["name"]]
        if "/direct-members" in path:
            gid = path.split("/")[5]
            if method == "GET":
                pid = path.rsplit("/", 1)[1]
                if (gid, pid) not in s["members"]:
                    raise NotFound("no")
                return {}
            s["members"].add((gid, str(body["principal_id"])))
            return {}
        if path.startswith("/api/2.1/unity-catalog/model-services"):
            if method == "GET":
                name = path.rsplit("/", 1)[1]
                if name.startswith("system.ai."):
                    return {"config": {"routing": {"destinations": [
                        {"pay_per_token_config": {"model": "models/system.ai.databricks-x"}}]}}}
                if name not in s["ms"]:
                    raise NotFound("no")
                return {"id": s["ms"][name], "config": s.setdefault("ms_cfg", {}).get(name, {})}
            if method == "PATCH":
                name = path.rsplit("/", 1)[1]
                masks = (query or {}).get("update_mask", "config").split(",")
                cfg = s.setdefault("ms_cfg", {})
                if masks == ["config"]:
                    cfg[name] = body["config"]
                else:  # granular masks — only those fields change (real API behaviour)
                    cur = cfg.setdefault(name, {})
                    for m in masks:
                        if m == "config.rate_limits":
                            cur["rate_limits"] = body["config"]["rate_limits"]
                        elif m == "config.routing.fallback.destinations":
                            cur.setdefault("routing", {})["fallback"] = body["config"]["routing"]["fallback"]
                        else:
                            raise AssertionError(f"unexpected mask {m}")
                s.setdefault("patches", []).append((name, masks))
                return {"id": s["ms"][name]}
            name = f"{query['parent'].split('/', 1)[1]}.{query['model_service_id']}"
            s["ms"][name] = "ms-1"
            s["ms_body"] = body
            s.setdefault("ms_cfg", {})[name] = body["config"]
            return {"id": "ms-1"}
        if path.startswith("/api/2.1/unity-catalog/entity-tag-assignments"):
            tags = s.setdefault("tags", {})
            if method == "POST":
                tags[(body["entity_type"], body["entity_name"], body["tag_key"])] = body["tag_value"]
                return body
            k =(path.split("/")[5], path.split("/")[6], path.split("/")[8])
            if method == "GET":
                if k not in tags:
                    raise NotFound("no")
                return {"tag_value": tags[k]}
            tags[k] = body["tag_value"]
            return body
        if path.startswith("/api/2.0/sql/warehouses/"):  # project SQL warehouse (T14) — default serverless exists
            return {"name": "Serverless Starter Warehouse", "enable_serverless_compute": True, "state": "RUNNING"}
        if path.startswith("/api/2.0/permissions/warehouses/"):
            return {"access_control_list": [{"group_name": "users", "all_permissions": [{"permission_level": "CAN_USE"}]}]}
        if path.startswith("/api/2.0/permissions/directories/"):
            acl = s.setdefault("dir_acl", {}).setdefault(path.rsplit("/", 1)[1], [])
            if method == "PATCH":
                acl.extend(body["access_control_list"])
                return {}
            return {"access_control_list": [{"group_name": a["group_name"], "all_permissions": [
                {"permission_level": a["permission_level"], "inherited": False}]} for a in acl]}
        if path.startswith("/api/2.1/unity-catalog/policies"):
            pol = s.setdefault("policies", {})
            if method == "POST":
                pol[(body["on_securable_fullname"], body["name"])] = body
                return body
            k = (path.split("/")[6], path.split("/")[7])
            if k not in pol:
                raise NotFound("no")
            if method == "GET":
                return pol[k]
            if method == "DELETE":
                del pol[k]
                return {}
            pol[k] = body
            return body
        raise AssertionError(f"unexpected {method} {path}")


class FakeGrants:
    def __init__(self, state):
        self.s = state

    def get(self, securable_type, full_name, principal=None):
        privs = self.s["grants"].get((securable_type, full_name, principal), set())
        return SimpleNamespace(privilege_assignments=[SimpleNamespace(
            principal=principal, privileges=[SimpleNamespace(value=p) for p in privs])])

    def update(self, securable_type, full_name, changes):
        for ch in changes:
            self.s["grants"].setdefault((securable_type, full_name, ch.principal), set()).update(
                p.value for p in ch.add)


class FakeSchemas:
    def __init__(self, state):
        self.s = state

    def get(self, full):
        if full not in self.s["schemas"]:
            raise NotFound("no")
        return SimpleNamespace(schema_id="sid", full_name=full)

    def create(self, name, catalog_name, comment=None, properties=None):
        self.s["schemas"].add(f"{catalog_name}.{name}")
        return SimpleNamespace(schema_id="sid", full_name=f"{catalog_name}.{name}")


class FakeVolumes:
    def __init__(self, state):
        self.s = state

    def read(self, full):
        if full not in self.s["volumes"]:
            raise NotFound("no")
        return SimpleNamespace(volume_id="vid")

    def create(self, catalog_name, schema_name, name, volume_type, comment=None):
        self.s["volumes"].add(f"{catalog_name}.{schema_name}.{name}")
        return SimpleNamespace(volume_id="vid")


class FakeSPs:
    def __init__(self, state):
        self.s = state

    def list(self, filter, attributes=None):
        name = filter.split('"')[1]
        # SCIM "eq" is exact, but keep a near-match to prove the name is re-checked
        return [SimpleNamespace(id=i, display_name=n, application_id=f"app-{i}") for n, i in self.s["sps"].items()
                if name in n]

    def create(self, display_name, active=True):
        i = 5000 + len(self.s["sps"])
        self.s["sps"][display_name] = i
        return SimpleNamespace(id=i, display_name=display_name, application_id=f"app-{i}")


class FakeWorkspace:
    def __init__(self, state):
        self.s = state

    def get_status(self, path):
        if path not in self.s["dirs"]:
            raise NotFound("no")
        return SimpleNamespace(object_id=self.s["dirs"][path])

    def mkdirs(self, path):
        self.s["dirs"].setdefault(path, 900 + len(self.s["dirs"]))


def fake_client():
    state = {"groups": {"agt-demo-owners-old": "1"}, "assign": set(), "members": set(), "ms": {},
             "grants": {}, "schemas": set(), "volumes": set(), "sps": {"agt-demo-sp-old": 4999}, "dirs": {}}
    users = SimpleNamespace(list=lambda filter, attributes: [SimpleNamespace(id=777)])
    w = SimpleNamespace(api_client=FakeApi(state), grants=FakeGrants(state), schemas=FakeSchemas(state),
                        volumes=FakeVolumes(state), users=users, service_principals=FakeSPs(state),
                        workspace=FakeWorkspace(state))
    return w, state


REQ = ProjectRequest(key="demo", owner_email="o@x.com", model="system.ai.claude-sonnet-5-5", catalog="cat")


def test_first_run_creates_everything():
    w, s = fake_client()
    r = provision(w, REQ)
    assert r["schema"] == "cat.agt_demo" and r["model_service"] == "cat.agt_demo.llm"
    assert set(s["groups"]) >= {"agt-demo-owners", "agt-demo-developers", "agt-demo-users"}
    assert s["volumes"] == {"cat.agt_demo.knowledge", "cat.agt_demo.artifacts"}
    assert ("model_service", "cat.agt_demo.llm", "agt-demo-users") in s["grants"]
    assert s["ms_body"]["config"]["routing"]["destinations"][0]["pay_per_token_config"]["model"] == \
        "models/system.ai.databricks-x"
    assert r["diff_count"] > 10


def test_second_run_is_noop():
    w, s = fake_client()
    provision(w, REQ)
    r2 = provision(w, REQ)
    assert r2["diff_count"] == 0, [x for x in r2["resources"] if x["action"] != "exists"]


def test_loose_group_filter_does_not_match_other_names():
    w, s = fake_client()
    assert ensure.find_account_group(w, "agt-demo-owners") is None  # "agt-demo-owners-old" must not match


def test_grants_only_add_missing():
    w, s = fake_client()
    s["grants"][("schema", "c.s", "g")] = {"USE_SCHEMA"}
    o = ensure.ensure_grants(w, "schema", "c.s", "g", ["USE_SCHEMA", "SELECT"])
    assert o.action == "updated" and o.detail["added"] == ["SELECT"]
    s["grants"][("schema", "c.s", "g2")] = {"ALL_PRIVILEGES"}
    assert ensure.ensure_grants(w, "schema", "c.s", "g2", ["SELECT"]).action == "exists"


def test_model_service_repoint_and_members():
    from dataclasses import replace

    w, s = fake_client()
    provision(w, REQ)
    # repoint: the service exists but routes elsewhere → PATCH (fake returns current dest via GET)
    api = w.api_client
    orig = api.do

    def do(method, path, query=None, body=None):
        if method == "GET" and path.endswith("/cat.agt_demo.llm"):
            return {"id": "ms-1", "config": {"routing": {"destinations": [
                {"pay_per_token_config": {"model": "models/system.ai.databricks-old"}}]}}}
        if method == "PATCH":
            s["patched"] = (path, query, body)
            return {}
        return orig(method, path, query, body)

    api.do = do
    r = provision(w, replace(REQ, members=(("dev@x.com", "developers"),)))
    ms = next(x for x in r["resources"] if x["kind"] == "model_service")
    assert ms["action"] == "updated" and s["patched"][1] == {"update_mask": "config"}
    added = [x for x in r["resources"] if x["kind"] == "group_member" and "dev@x.com" in x["natural_key"]]
    assert {x["natural_key"].split(":")[0] for x in added} == {"agt-demo-developers", "agt-demo-users"}


def test_model_service_rate_limits_keep_and_replace():
    from provisioner.ensure import ensure_model_service, limits_of

    have = [{"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "tokens": "1000"}]
    calls = []

    class Api:
        def do(self, method, path, query=None, body=None):
            calls.append((method, path, query, body))
            if method == "GET" and path.endswith("system.ai.m"):
                return {"config": {"routing": {"destinations": [{"pay_per_token_config": {"model": "models/system.ai.databricks-m"}}]}}}
            if method == "GET":
                return {"id": "ms", "config": {"routing": {"destinations": [
                    {"pay_per_token_config": {"model": "models/system.ai.databricks-m"}}]}, "rate_limits": have}}
            return {}

    w = SimpleNamespace(api_client=Api())
    assert ensure_model_service(w, "c.s", "llm", "system.ai.m", None).action == "exists"  # None = keep
    assert ensure_model_service(w, "c.s", "llm", "system.ai.m", limits_of({"config": {"rate_limits": have}})).action == "exists"
    new = [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 5}]
    o = ensure_model_service(w, "c.s", "llm", "system.ai.m", new)
    patch = [c for c in calls if c[0] == "PATCH"][-1]
    assert o.action == "updated" and patch[3]["config"]["rate_limits"] == new
    assert patch[3]["config"]["routing"]["destinations"][0]["name"] == "system.ai.databricks-m"  # route kept


# ── governance: cost tag · policy tier · budget ─────────────────────────────────────
from provisioner import governance  # noqa: E402

STRICT = {"id": "strict", "allowed_models": ["system.ai.claude-sonnet-5-5"],
          "pii": {"action": "MASK", "classifiers": ["email_address", "phone_number"]}, "user_tokens_per_min": 20000}


def test_cost_tags_on_schema_and_model_service():
    w, s = fake_client()
    provision(w, REQ)
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_project")] == "demo"
    assert s["tags"][("model-services", "cat.agt_demo.llm", "agent_studio_project")] == "demo"


def test_tier_applies_tag_pii_policy_and_token_cap_then_noop():
    from dataclasses import replace

    w, s = fake_client()
    req = replace(REQ, tier=STRICT)
    r = provision(w, req)
    assert r["tier"] == "strict" and s["tags"][("schemas", "cat.agt_demo", "agent_studio_tier")] == "strict"
    pol = s["policies"][("cat.agt_demo.llm", "agent_studio_pii")]
    sd = pol["service"]["builtin"]["sensitive_data"]
    assert sd["action"] == "MASK" and pol["policy_type"] == "POLICY_TYPE_SERVICE"
    assert [c["classifier_name"] for c in sd["classifiers"]] == [
        "classifiers/system.data_classification.email_address", "classifiers/system.data_classification.phone_number"]
    user = [x for x in s["ms_cfg"]["cat.agt_demo.llm"]["rate_limits"] if x["key"] == "RATE_LIMIT_KEY_USER_DEFAULT"]
    assert user == [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE",
                     "tokens": 20000}]
    assert provision(w, req)["diff_count"] == 0  # idempotent
    # tier without PII → the guardrail is removed (desired state)
    r3 = provision(w, replace(REQ, tier={**STRICT, "id": "std", "pii": None}))
    assert ("cat.agt_demo.llm", "agent_studio_pii") not in s["policies"]
    assert any(x["kind"] == "service_policy" and x["action"] == "updated" for x in r3["resources"])


def test_tier_rejects_model_outside_allowed_list():
    from dataclasses import replace

    import pytest

    w, _ = fake_client()
    with pytest.raises(ValueError, match="not allowed"):
        provision(w, replace(REQ, model="system.ai.gpt-5-5", tier=STRICT))


def test_merge_tier_limits_keeps_lower_project_limit():
    m = "RATE_LIMIT_RENEWAL_PERIOD_MINUTE"
    base = [{"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": m, "tokens": 2_000_000},
            {"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": m, "requests": 120},
            {"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": m, "tokens": 5000}]
    out = governance.merge_tier_limits(base, 20000)
    assert out[:2] == base[:2] and out[2]["tokens"] == 5000
    assert governance.merge_tier_limits(base[:2], 20000)[-1]["tokens"] == 20000
    assert governance.merge_tier_limits(base, None) == base


def test_pii_body_validates():
    import pytest

    with pytest.raises(ValueError):
        governance.pii_policy_body("c.s.llm", ["kr_rrn"], "MASK")
    with pytest.raises(ValueError):
        governance.pii_policy_body("c.s.llm", ["email_address"], "REDACT")


def test_budget_body_thresholds_and_block():
    b = governance.budget_body("demo", 1234567890123456, 500, 80, "block", ["O@x.com", "o@x.com", "dev@x.com"])
    assert b["display_name"] == "agent-studio · demo" and b["resource_type"] == "BUDGET_RESOURCE_TYPE_UNITY_AI_GATEWAY"
    assert b["filter"]["tags"] == [{"key": "agent_studio_project", "value": {"operator": "IN", "values": ["demo"]}}]
    low, high = b["alert_configurations"]
    assert low["quantity_threshold"] == "400.00" and high["quantity_threshold"] == "500.00"
    assert all(a["action_type"] == "EMAIL_NOTIFICATION" for a in low["action_configurations"])
    assert {"action_type": "BLOCK_USAGE"} in high["action_configurations"]
    v = governance._budget_view(b)
    assert v == {"id": None, "monthly_usd": 500.0, "alert_pct": 80, "action": "block",
                 "recipients": ["dev@x.com", "o@x.com"]}
    alert_only = governance.budget_body("demo", 1, 500, 80, "alert", ["o@x.com"])
    assert {"action_type": "BLOCK_USAGE"} not in alert_only["alert_configurations"][1]["action_configurations"]


def test_budget_pending_without_account_credentials(monkeypatch):
    from dataclasses import replace

    for k in governance.ACCOUNT_ENV:
        monkeypatch.delenv(k, raising=False)
    w, _ = fake_client()
    r = provision(w, replace(REQ, workspace_id=1, budget={"monthly_usd": 300, "alert_pct": 80, "action": "alert"}))
    assert r["budget"]["state"] == "pending" and r["budget"]["reason"] == "account_credentials_missing"
    assert r["budget"]["monthly_usd"] == 300.0 and r["budget"]["recipients"] == ["o@x.com"]


def test_ensure_budget_create_exists_update():
    store = {}

    class Api:
        def do(self, method, path, query=None, body=None):
            if method == "GET":
                return {"budgets": list(store.values())}
            if method == "POST":
                store["b1"] = {**body["budget"], "budget_configuration_id": "b1"}
                return {"budget": store["b1"]}
            store["b1"] = body["budget"]
            return {"budget": store["b1"]}

    a = SimpleNamespace(api_client=Api(), config=SimpleNamespace(account_id="acc"))
    body = governance.budget_body("demo", 1, 100, 80, "alert", ["o@x.com"])
    assert governance.ensure_budget(a, "demo", body).action == "created"
    assert governance.ensure_budget(a, "demo", body).action == "exists"
    o = governance.ensure_budget(a, "demo", governance.budget_body("demo", 1, 200, 80, "block", ["o@x.com"]))
    assert o.action == "updated" and store["b1"]["budget_configuration_id"] == "b1" and o.detail["monthly_usd"] == 200.0


def test_guard_config_and_policy_lifecycle():
    from dataclasses import replace

    cfg = governance.guard_config({"kr_pii": ["rrn", "frn"], "prompt_attack": True},
                                  {"banned_words": ["경쟁사A", " ", "경쟁사A"], "banned_topics": {"인사": ["연봉"], "빈": []},
                                   "refusal": " 답할 수 없습니다 "})
    assert cfg == {"kr_pii": "frn,rrn", "prompt_attack": "on", "banned_words": "경쟁사A",
                   "banned_topics": '{"인사": ["연봉"]}', "refusal": "답할 수 없습니다"}
    assert governance.guard_config({}, {}) == {}
    w, s = fake_client()
    guard = {"function": "cat.agent_platform.agent_studio_guard", "config": cfg, "mode": "ENFORCE"}
    provision(w, replace(REQ, tier={**STRICT, "guard": guard}))
    pol = s["policies"][("cat.agt_demo.llm", "agent_studio_guard")]
    fn = pol["service"]["custom"]["python_function"]
    assert fn["function_name"] == "functions/cat.agent_platform.agent_studio_guard" and fn["config"] == cfg
    assert pol["service"]["phases"] == ["PRE_CALL", "POST_CALL"] and pol["service"]["mode"] == "ENFORCE"
    assert provision(w, replace(REQ, tier={**STRICT, "guard": guard}))["diff_count"] == 0
    r = provision(w, replace(REQ, tier={**STRICT, "guard": {**guard, "mode": "LOG"}}))
    assert any(x["natural_key"].endswith("agent_studio_guard") and x["action"] == "updated" for x in r["resources"])
    provision(w, replace(REQ, tier={**STRICT, "guard": None}))
    assert ("cat.agt_demo.llm", "agent_studio_guard") not in s["policies"]
    provision(w, replace(REQ, tier=STRICT))  # no "guard" key → untouched (none exists → no call)


def test_project_sp_folder_and_dept_tag():
    from dataclasses import replace

    w, s = fake_client()
    r = provision(w, replace(REQ, dept="생산기술팀"))
    assert r["service_principal"]["name"] == "agt-demo-sp" and r["service_principal"]["application_id"].startswith("app-")
    assert s["sps"]["agt-demo-sp"] != 4999  # the near-match "agt-demo-sp-old" is not reused
    sp_id = str(s["sps"]["agt-demo-sp"])
    assert (s["groups"]["agt-demo-developers"], sp_id) in s["members"] and (s["groups"]["agt-demo-users"], sp_id) in s["members"]
    assert r["folder"]["path"] == "/Shared/agent-studio/demo"
    acl = s["dir_acl"][str(s["dirs"]["/Shared/agent-studio/demo"])]
    assert {(a["group_name"], a["permission_level"]) for a in acl} == {
        ("agt-demo-owners", "CAN_MANAGE"), ("agt-demo-developers", "CAN_EDIT"), ("agt-demo-users", "CAN_READ")}
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_dept")] == "생산기술팀"
    assert s["tags"][("model-services", "cat.agt_demo.llm", "agent_studio_dept")] == "생산기술팀"
    r2 = provision(w, replace(REQ, dept="생산기술팀"))
    assert r2["diff_count"] == 0, [x for x in r2["resources"] if x["action"] != "exists"]


def test_without_sp_and_folder():
    from dataclasses import replace

    w, s = fake_client()
    r = provision(w, replace(REQ, with_sp=False, with_folder=False))
    assert r["service_principal"] is None and r["folder"] is None and "agt-demo-sp" not in s["sps"]


# ── T190B2: approval values (profile · guardrail set · conditions) · per-service limits · fallbacks ─────────────
GSET = {"id": "pii", "label": "개인정보 강화", "enabled": True,
        "pii": {"action": "MASK", "classifiers": ["email_address", "phone_number"]},
        "guard": {"function": "cat.agent_platform.agent_studio_guard", "mode": "ENFORCE",
                  "tier": {"kr_pii": ["rrn", "mobile"], "prompt_attack": True}}}


def test_guardrail_set_on_schema_then_noop_then_change():
    from dataclasses import replace

    w, s = fake_client()
    r = provision(w, replace(REQ, profile="readonly@1", guard_set=GSET,
                             conditions={"trial_until": "2027-03-15", "no_external": True}))
    pii = s["policies"][("cat.agt_demo", "agent_studio_set_pii")]
    assert pii["on_securable_type"] == "SCHEMA" and pii["for_securable_type"] == "MODEL_SERVICE"
    assert pii["service"]["builtin"]["sensitive_data"]["action"] == "MASK" and pii["service"]["rank"] == 3
    g = s["policies"][("cat.agt_demo", "agent_studio_set_guard")]
    assert g["service"]["custom"]["python_function"]["config"] == {"kr_pii": "mobile,rrn", "prompt_attack": "on"}
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_profile")] == "readonly@1"
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_guard_set")] == "pii"
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_trial_until")] == "2027-03-15"
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_no_external")] == "true"
    assert r["guard_set"]["state"] == "applied" and len(r["guard_set"]["policies"]) == 2
    r2 = provision(w, replace(REQ, profile="readonly@1", guard_set=GSET,
                              conditions={"trial_until": "2027-03-15", "no_external": True}))
    assert r2["diff_count"] == 0, [x for x in r2["resources"] if x["action"] != "exists"]
    # a set without the Python part → the guard policy goes away, the PII one is updated in place
    r3 = provision(w, replace(REQ, guard_set={**GSET, "id": "base", "guard": None,
                                               "pii": {"action": "BLOCK", "classifiers": ["email_address"]}}))
    assert ("cat.agt_demo", "agent_studio_set_guard") not in s["policies"]
    assert s["policies"][("cat.agt_demo", "agent_studio_set_pii")]["service"]["builtin"]["sensitive_data"]["action"] == "BLOCK"
    assert r3["guard_set"]["id"] == "base"


def test_guardrail_set_preview_off_writes_nothing():
    from dataclasses import replace

    w, s = fake_client()
    r = provision(w, replace(REQ, guard_set={**GSET, "enabled": False}))
    assert not s.get("policies")
    assert r["guard_set"] == {"id": "pii", "state": "pending", "policies": []}
    assert s["tags"][("schemas", "cat.agt_demo", "agent_studio_guard_set")] == "pii"  # the choice is recorded


def test_service_limits_and_fallbacks_granular_then_noop():
    from dataclasses import replace

    w, s = fake_client()
    provision(w, REQ)
    lim = [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 60},
           {"key": "RATE_LIMIT_KEY_USER_GROUP", "principal": "agt-demo-users", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_HOUR",
            "tokens": 500000}]
    r = provision(w, replace(REQ, services={"llm": {"rate_limits": lim, "fallbacks": ["system.ai.claude-haiku-5-5"]}}))
    cfg = s["ms_cfg"]["cat.agt_demo.llm"]
    assert cfg["routing"]["destinations"]  # untouched by the granular PATCH
    assert [d["name"] for d in cfg["routing"]["fallback"]["destinations"]] == ["system.ai.databricks-x"]
    assert ensure.limits_of({"config": cfg}) == ensure.limits_of({"config": {"rate_limits": lim}})
    assert s["patches"][-1][1] == ["config.rate_limits", "config.routing.fallback.destinations"]
    assert r["services"]["llm"]["fallbacks"] == ["system.ai.databricks-x"]
    r2 = provision(w, replace(REQ, services={"llm": {"rate_limits": lim, "fallbacks": ["system.ai.claude-haiku-5-5"]}}))
    assert r2["diff_count"] == 0
    # only fallbacks → limits kept, one mask
    provision(w, replace(REQ, services={"llm": {"rate_limits": None, "fallbacks": []}}))
    assert s["patches"][-1][1] == ["config.routing.fallback.destinations"]
    assert ensure.limits_of({"config": s["ms_cfg"]["cat.agt_demo.llm"]}) == ensure.limits_of({"config": {"rate_limits": lim}})


def test_route_change_keeps_fallbacks():
    from dataclasses import replace

    w, s = fake_client()
    provision(w, REQ)
    provision(w, replace(REQ, services={"llm": {"fallbacks": ["system.ai.claude-haiku-5-5"]}}))
    s["ms_cfg"]["cat.agt_demo.llm"]["routing"]["destinations"][0]["pay_per_token_config"]["model"] = "models/system.ai.other"
    provision(w, REQ)  # repoints back to the project model with update_mask=config
    cfg = s["ms_cfg"]["cat.agt_demo.llm"]
    assert cfg["routing"]["fallback"]["destinations"][0]["name"] == "system.ai.databricks-x"


def test_service_config_rejects_more_than_five_fallbacks():
    import pytest

    w, s = fake_client()
    provision(w, REQ)
    with pytest.raises(ValueError):
        ensure.ensure_service_config(w, "cat.agt_demo.llm", None, [f"system.ai.m{i}" for i in range(6)])


def test_shell_sp_is_group_manager_of_the_three_groups_only():
    from dataclasses import replace

    w, s = fake_client()
    r = provision(w, replace(REQ, shell_sp="app-123"))
    assert len(s["rule_set_puts"]) == 3
    for role in ("owners", "developers", "users"):
        name = f"accounts/acct-1/groups/{s['groups'][f'agt-demo-{role}']}/ruleSets/default"
        rules = s["rule_sets"][name]["grant_rules"]
        assert rules == [{"role": "roles/group.manager", "principals": ["servicePrincipals/app-123", "users/o@x.com"]}]
        assert s["rule_sets"][name]["etag"] == "e1"
    assert r["group_managers"]["groups"] == ["agt-demo-owners", "agt-demo-developers", "agt-demo-users"]
    r2 = provision(w, replace(REQ, shell_sp="app-123"))
    assert r2["diff_count"] == 0 and len(s["rule_set_puts"]) == 3
    assert provision(w, REQ)["group_managers"] is None  # no shell SP given (local run) → no rule-set call


def test_shell_sp_gets_create_service_on_the_project_schema_only():
    """T190B3: the shell makes agt_<과제>.<모델 키> — CREATE SERVICE (+ USE SCHEMA) on this schema, raw REST, idempotent."""
    from dataclasses import replace

    w, s = fake_client()
    r = provision(w, replace(REQ, shell_sp="app-123"))
    assert s["grants"][("schema", "cat.agt_demo", "app-123")] == {"USE_SCHEMA", "CREATE_SERVICE"}
    assert s["raw_patches"] == [("schema", "cat.agt_demo")]  # nowhere else (no catalog-wide grant)
    assert r["shell_schema_grant"] == {"principal": "app-123", "privileges": ["USE_SCHEMA", "CREATE_SERVICE"]}
    r2 = provision(w, replace(REQ, shell_sp="app-123"))
    assert r2["diff_count"] == 0 and len(s["raw_patches"]) == 1
    w2, s2 = fake_client()
    assert provision(w2, REQ)["shell_schema_grant"] is None and "raw_patches" not in s2  # local run: no shell SP


def test_owners_manage_the_project_model_service():
    w, s = fake_client()
    provision(w, REQ)
    assert {"EXECUTE", "MANAGE"} <= s["grants"][("model_service", "cat.agt_demo.llm", "agt-demo-owners")]
    assert "MANAGE" not in s["grants"][("model_service", "cat.agt_demo.llm", "agt-demo-developers")]


def test_raw_grant_adds_only_missing():
    w, s = fake_client()
    s["grants"][("schema", "c.s", "sp")] = {"USE_SCHEMA"}
    o = ensure.ensure_grants_raw(w, "schema", "c.s", "sp", ["USE_SCHEMA", "CREATE_SERVICE"])
    assert o.action == "updated" and o.detail["added"] == ["CREATE_SERVICE"]
    assert ensure.ensure_grants_raw(w, "schema", "c.s", "sp", ["CREATE_SERVICE"]).action == "exists"
