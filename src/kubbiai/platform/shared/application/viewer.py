"""Who the response being built is for.

Only `Web.actor` sets it, after the gateway session turned into a person of the organization; the
use case runs in a worker thread that inherits it. Background work (runner, outbox, agents, the
model proxy) never has a viewer, so what is shown only to members never leaves the organization.
"""

from __future__ import annotations

from contextvars import Context, ContextVar, copy_context

from kubbiai.platform.shared.domain.actor import Actor

VIEWER: ContextVar[Actor | None] = ContextVar("platform_viewer", default=None)


def member_viewing() -> bool:
    return VIEWER.get() is not None


def background() -> Context:
    """The context for a task a request starts (a run, a sync): everything but the viewer."""
    context = copy_context()
    context.run(VIEWER.set, None)
    return context
