"""Who asked for what is running right now (carried into every task the request starts)."""

from __future__ import annotations

from contextvars import ContextVar

# One id per user request: "undo that" reverses everything a request did
request_id: ContextVar[str] = ContextVar("astryx_request_id", default="")
# "pc" (typed or spoken here), "phone" (Telegram), "auto" (a trigger or routine)
source: ContextVar[str] = ContextVar("astryx_source", default="pc")
