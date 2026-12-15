"""application/problem+json errors (plan 6.1)."""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse


class Problem(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str = "", **extra) -> None:
        super().__init__(title)
        self.status, self.code, self.title, self.detail, self.extra = status, code, title, detail, extra


async def problem_handler(request: Request, exc: Problem) -> JSONResponse:
    body = {"type": f"/problems/{exc.code.lower()}", "title": exc.title, "detail": exc.detail,
            "code": exc.code, "status": exc.status, **exc.extra}
    return JSONResponse(body, status_code=exc.status, media_type="application/problem+json")


def not_found(what: str) -> Problem:
    return Problem(404, "NOT_FOUND", f"{what} 을(를) 찾을 수 없습니다")


def forbidden(detail: str = "") -> Problem:
    return Problem(403, "ACCESS_REQUIRED", "권한이 없습니다", detail)
