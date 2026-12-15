"""Where the runtime learns "what am I serving" (plan 7.5).

Source of truth is Lakebase (``builder.placements`` / ``agent_versions``, owned by the shell app).
The runtime reads the **published copy** on the UC Volume through ``PlacementStore`` — never per request:
entries are cached for ``ttl_s`` (30 s) and after expiry only a metadata (HEAD) call checks whether
the file changed (last-modified / size as version tag) before re-downloading.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Protocol

from harness.plan import PlacementPlan, placement_path


class PlacementNotFound(LookupError):
    pass


class PlacementStore(Protocol):
    async def get(self, agent_id: str) -> PlacementPlan: ...

    def invalidate(self, agent_id: str | None = None) -> None: ...


@dataclass
class _Entry:
    plan: PlacementPlan
    version: str
    checked_at: float


class VolumePlacementStore:
    def __init__(self, files_client, volume_root: str, runtime_id: str, ttl_s: float = 30.0,
                 clock=time.monotonic) -> None:
        self.files = files_client  # WorkspaceClient().files (runtime app SP: READ VOLUME)
        self.root = volume_root
        self.runtime_id = runtime_id
        self.ttl_s = ttl_s
        self.clock = clock
        self._cache: dict[str, _Entry] = {}
        self.downloads = 0
        self.head_checks = 0

    def _path(self, agent_id: str) -> str:
        return placement_path(self.root, self.runtime_id, agent_id)

    def _version(self, path: str) -> str:
        self.head_checks += 1
        try:
            md = self.files.get_metadata(path)
        except Exception as e:  # noqa: BLE001
            raise PlacementNotFound(path) from e
        return f"{getattr(md, 'last_modified', '')}:{getattr(md, 'content_length', '')}"

    def _download(self, path: str) -> PlacementPlan:
        self.downloads += 1
        try:
            raw = self.files.download(path).contents.read()
        except Exception as e:  # noqa: BLE001
            raise PlacementNotFound(path) from e
        return PlacementPlan.model_validate(json.loads(raw))

    def _get_sync(self, agent_id: str) -> PlacementPlan:
        path = self._path(agent_id)
        now = self.clock()
        e = self._cache.get(agent_id)
        if e and now - e.checked_at < self.ttl_s:
            return e.plan
        version = self._version(path)
        if e and e.version == version:
            e.checked_at = now
            return e.plan
        plan = self._download(path)
        self._cache[agent_id] = _Entry(plan, version, now)
        return plan

    async def get(self, agent_id: str) -> PlacementPlan:
        plan = await asyncio.to_thread(self._get_sync, agent_id)
        if not plan.active or plan.runtime_id != self.runtime_id:
            raise PlacementNotFound(agent_id)
        return plan

    def invalidate(self, agent_id: str | None = None) -> None:
        if agent_id is None:
            self._cache.clear()
        else:
            self._cache.pop(agent_id, None)

    def cached(self) -> list[dict]:
        return [{"agent_id": k, "ref": v.plan.ref, "version": v.version} for k, v in self._cache.items()]


class FilePlacementStore:
    """Dedicated agent app (docs/impl-agent-apps.md): one plan pinned in the app source, served for that agent only.

    Long-term memory: the plan says *whether* (``memory.long_term``); the store is the app's own one, wired by
    ``agentbricks deploy`` as ``AGENT_MEMORY_STORE`` (bare id) — filled in here when the plan names none."""

    def __init__(self, path: str, agent_id: str | None = None, memory_store_env: str | None = None) -> None:
        raw = json.loads(open(path, encoding="utf-8").read())
        mem = dict(raw.get("memory") or {})
        if mem.get("long_term", "off") != "off" and not mem.get("store") and memory_store_env:
            mem["store"] = memory_store_env if memory_store_env.startswith("memory-stores/") \
                else f"memory-stores/{memory_store_env}"
            raw["memory"] = mem
        self.plan = PlacementPlan.model_validate(raw)
        if agent_id and agent_id != self.plan.agent_id:
            raise ValueError(f"pinned plan is for {self.plan.agent_id}, not {agent_id}")
        self.runtime_id = self.plan.runtime_id

    async def get(self, agent_id: str) -> PlacementPlan:
        if agent_id != self.plan.agent_id or not self.plan.active:
            raise PlacementNotFound(agent_id)
        return self.plan

    def invalidate(self, agent_id: str | None = None) -> None:  # the plan changes only by redeploy
        return None

    def cached(self) -> list[dict]:
        return [{"agent_id": self.plan.agent_id, "ref": self.plan.ref, "version": "pinned"}]


def parse_agent_ref(ref: str) -> tuple[str, str | None]:
    """``<agent_id>@<semver>`` → (agent_id, semver). Semver optional (= currently placed version)."""
    if not ref or not isinstance(ref, str):
        raise ValueError("input.agent_ref is required")
    agent_id, _, ver = ref.partition("@")
    return agent_id, (ver or None)
