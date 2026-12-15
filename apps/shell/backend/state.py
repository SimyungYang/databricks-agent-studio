"""Process state of the shell app. Built in ``app.lifespan`` (or by tests) — never at import time."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.config import Settings
from platform_core.identity import Caller, GroupCache

GroupResolver = Callable[[Caller], Awaitable[frozenset[str]]]


@dataclass
class AppState:
    settings: Settings
    engine: AsyncEngine
    jobs: Any  # platform_core.jobs.JobsGateway (app SP)
    runtime: Any  # backend.runtime_client.RuntimeClient
    templates: dict[str, dict]
    skills_catalog: list[dict]
    group_resolver: GroupResolver
    trace_reader: Callable[[str], Any] | None = None
    groups: GroupCache = field(default_factory=GroupCache)
    started: dict[str, Any] = field(default_factory=dict)


_state: AppState | None = None


def set_state(s: AppState | None) -> None:
    global _state
    _state = s


def get_state() -> AppState:
    if _state is None:
        raise RuntimeError("app state not initialized")
    return _state
