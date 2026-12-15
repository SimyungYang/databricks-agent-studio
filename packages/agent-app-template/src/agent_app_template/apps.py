"""Agent app permissions · scale · idle policy (docs/impl-agent-apps.md 2장 7~8단계 · 3장)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

ROLES = ("owners", "developers", "users")


def app_acl(project_key: str, *, shell_sp: str | None, groups: list[str] | None = None) -> list[dict]:
    """CAN_USE for the project groups that may chat (publish scope), CAN_MANAGE for the shell SP (start · stop ·
    status). The deployer stays the app owner (Apps keeps the creator's CAN_MANAGE)."""
    gs = groups if groups is not None else [f"agt-{project_key}-{r}" for r in ROLES]
    acl = [{"group_name": g, "permission_level": "CAN_USE"} for g in sorted(set(gs))]
    if shell_sp:
        acl.append({"service_principal_name": shell_sp, "permission_level": "CAN_MANAGE"})
    return acl


def set_app_permissions(w, app: str, acl: list[dict]) -> list[dict]:
    from databricks.sdk.service.apps import AppAccessControlRequest, AppPermissionLevel

    reqs = [AppAccessControlRequest(group_name=a.get("group_name"), service_principal_name=a.get("service_principal_name"),
                                    user_name=a.get("user_name"), permission_level=AppPermissionLevel(a["permission_level"]))
            for a in acl]
    w.apps.update_permissions(app, access_control_list=reqs)  # PATCH = additive
    return acl


@dataclass
class CostPolicy:
    """Admin settings (관리 콘솔 › 실행 서버). Standard apps cannot go below 1 instance (measured 2026-12-11)."""
    idle_stop: bool = True
    idle_minutes: int = 120
    min_instances: int = 1
    max_instances: int = 1
    always_on: list[str] = field(default_factory=list)  # agent ids approved to stay on (admin, cost shown)
    # Apps scale to zero (min 0) — rejected today ("Instance count must be between 1 and 5"), announced as coming.
    # One flag switches every agent app to min 0 on its next publish / policy apply; idle stop then turns off.
    scale_to_zero: bool = False

    def scale(self, agent_id: str | None = None) -> tuple[int, int]:
        if self.scale_to_zero and agent_id not in self.always_on:
            lo = 0
        else:
            lo = max(1, min(5, int(self.min_instances)))
        return lo, max(lo, 1, min(5, int(self.max_instances)))

    def stops_idle(self) -> bool:
        return self.idle_stop and not self.scale_to_zero

    @classmethod
    def from_dict(cls, d: dict | None) -> CostPolicy:
        d = d or {}
        return cls(idle_stop=bool(d.get("idle_stop", True)), idle_minutes=max(15, int(d.get("idle_minutes", 120))),
                   min_instances=int(d.get("min_instances", 1)), max_instances=int(d.get("max_instances", 1)),
                   always_on=[str(x) for x in d.get("always_on") or []],
                   scale_to_zero=bool(d.get("scale_to_zero", False)))

    def as_dict(self) -> dict:
        lo = max(1, min(5, int(self.min_instances)))
        return {"idle_stop": self.idle_stop, "idle_minutes": self.idle_minutes, "min_instances": lo,
                "max_instances": max(lo, min(5, int(self.max_instances))), "always_on": sorted(set(self.always_on)),
                "scale_to_zero": self.scale_to_zero}


def set_scale(w, app: str, lo: int, hi: int) -> dict:
    """Apps autoscaling (min · max instances) through an app update (same call as ``agentbricks deploy --instances``).
    Fails soft — a min of 0 is rejected until Apps scale to zero ships; the caller then keeps idle stop."""
    try:
        w.api_client.do("POST", f"/api/2.0/apps/{app}/update",
                        body={"app": {"compute_min_instances": lo, "compute_max_instances": hi},
                              "update_mask": "compute_min_instances,compute_max_instances"})
        return {"ok": True, "min": lo, "max": hi}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "min": lo, "max": hi, "error": str(e)[:300]}


def idle_candidates(apps: list[dict], last_used: dict[str, datetime | None], policy: CostPolicy,
                    now: datetime) -> list[dict]:
    """Apps to stop: running, not always-on, no chat since ``idle_minutes`` (never used → measured from deploy)."""
    if not policy.stops_idle():
        return []
    cut = now - timedelta(minutes=policy.idle_minutes)
    out = []
    for a in apps:
        if a.get("agent_id") in policy.always_on or a.get("compute_state") not in ("ACTIVE", "STARTING"):
            continue
        seen = last_used.get(a.get("agent_id")) or a.get("deployed_at")
        if seen is None or seen < cut:
            out.append(a)
    return out


def wake_state(app_state: str | None, compute_state: str | None) -> dict:
    """What the hub shows before a turn: ``ready`` · ``waking`` (start requested / starting) · ``stopped`` · ``error``."""
    if compute_state == "ACTIVE" and app_state == "RUNNING":
        return {"state": "ready"}
    if compute_state in ("STOPPED", "STOPPING", None):
        return {"state": "stopped"}
    if compute_state in ("STARTING", "UPDATING") or app_state in ("DEPLOYING", "STARTING", "UNAVAILABLE"):
        return {"state": "waking"}  # compute up, the active deployment is (re)starting
    return {"state": "error", "detail": f"{app_state}/{compute_state}"}
