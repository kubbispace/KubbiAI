"""HTTP helpers for the contexts' routes: actor resolution, bodies, ids and domain errors.

Identity comes only from the gateway session; `Web.actor` asks the identity context to turn the
session's subject into an `Actor` with roles read from the database on every request.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from kubbiai.platform.shared.application.viewer import VIEWER
from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import DomainError, Invalid

API = "/kubbi/platform/api"


def number(value: str | None, name="id") -> int | None:
    if value in (None, ""):
        return None
    if not re.fullmatch(r"\d{1,12}", value):
        raise Invalid("invalid_" + name)
    return int(value)


async def parse(request: Request, model):
    try:
        raw = await request.json()
    except ValueError:
        raise Invalid("invalid_json") from None
    try:
        return model.model_validate(raw)
    except ValidationError as error:
        location = ".".join(str(part) for part in error.errors()[0]["loc"])
        raise Invalid("invalid_request:" + location if location else "invalid_request") from None


async def call(function, *args, **kwargs):
    """Blocking use cases (database) run in a worker thread, never on the event loop."""
    return await asyncio.to_thread(function, *args, **kwargs)


class Web:
    """What every context's routes need from the composition root."""

    def __init__(self, resolve: Callable[[Request], Actor]):
        self.resolve = resolve

    async def actor(self, request: Request) -> Actor:
        actor = await asyncio.to_thread(self.resolve, request)
        # The request's own task: `call` hands it to the use case's thread, nothing else sees it.
        VIEWER.set(actor)
        return actor


def install_error_handler(app):
    @app.exception_handler(DomainError)
    async def domain_error(_request, error: DomainError):
        # A busy tool says when to try again (ADR 0010); every other error is only its code.
        retry_after = getattr(error, "retry_after", None)
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        return JSONResponse({"detail": error.code}, status_code=error.status, headers=headers)
