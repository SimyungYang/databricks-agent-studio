"""Track L e2e fixtures. Whole directory is skipped unless AS_E2E=local|deployed (so tests/run_tests.py stays offline)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import MODE, Api, make_target  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "track(letter): scenario owned by implementation track A..K")


def pytest_collection_modifyitems(config, items):
    if MODE in ("local", "deployed"):
        return
    here = str(Path(__file__).resolve().parent)
    skip = pytest.mark.skip(reason="e2e — AS_E2E=local|deployed 일 때만")
    for it in items:
        if str(it.fspath).startswith(here):
            it.add_marker(skip)


@pytest.fixture(scope="session")
def target():
    return make_target()


@pytest.fixture(scope="session")
def api(target):
    return Api(target)


@pytest.fixture(scope="session")
def as_user(target):
    """Factory: Api for a simulated caller (local only)."""
    return lambda email: Api(target, as_=email)


@pytest.fixture(scope="session")
def browser():
    pw_mod = pytest.importorskip("playwright.sync_api")
    with pw_mod.sync_playwright() as p:
        b = p.chromium.launch(headless=os.environ.get("AS_E2E_HEADED") != "1")
        yield b
        b.close()


@pytest.fixture()
def page(browser, target):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, extra_http_headers=target.headers or None,
                              locale="ko-KR")
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.errors = errors  # type: ignore[attr-defined]
    yield pg
    ctx.close()
