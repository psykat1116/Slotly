"""Application entry point: builds the FastAPI app from its parts.

Run with::

    uvicorn backend.main:app --reload --reload-dir backend --port 8000

Architecture: **backend-for-frontend**. The browser never sees a Google
token. It only holds an ``HttpOnly`` session cookie; this server keeps the
(encrypted) tokens and runs the agent on the user's behalf.

How the pieces fit:

- ``core/config.py``: settings from the environment.
- ``db/store.py``: sessions and saved conversations (SQLite).
- ``api/routes/``: HTTP endpoints (``auth``, ``chat``, built ``frontend``).
- ``services/chat.py``: runs agent turns (locking, history, errors).
- ``agent/``: the LLM loop; ``tools/``: what it can do;
  ``integrations/``: Google Calendar and Google sign-in.
"""

import logging
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.agent import create_scheduler_agent
from backend.api.rate_limit import RateLimiter
from backend.api.routes import auth, chat
from backend.api.routes.frontend import mount_frontend
from backend.core.config import Settings, load_settings
from backend.db.store import Store
from backend.integrations.google_oauth import PendingSignIns
from backend.services.chat import ChatService


def create_app(
    settings: Settings | None = None,
    *,
    agent_factory: Callable = create_scheduler_agent,
    store: Store | None = None,
) -> FastAPI:
    """Build the FastAPI application.

    Args:
        settings: Configuration; read from the environment if omitted.
        agent_factory: Creates the ``run_agent`` function. Called once, on
            the first chat message (so the server can start without a Groq
            key). Tests pass a scripted fake.
        store: Session/conversation storage; created from ``settings`` if
            omitted.

    Returns:
        FastAPI: The app. Shared objects live on ``app.state``: ``settings``,
        ``store``, ``pending`` (sign-ins in progress), ``rate_limiter`` and
        ``chat_service``.
    """
    # Show this app's log messages (e.g. why a sign-in failed) in the same
    # terminal as uvicorn's, unless logging was already configured.
    if not logging.getLogger().handlers:
        logging.basicConfig(level = logging.INFO, format = "%(levelname)s:     [%(name)s] %(message)s")

    settings = settings or load_settings()
    store = store or Store(
        settings.database_path,
        settings.encryption_key,
        session_ttl_seconds = settings.session_days * 86400,
        max_turns = settings.max_turns_kept,
    )

    app = FastAPI(title = "AI Meeting Scheduler", docs_url = "/api/docs", openapi_url = "/api/openapi.json")
    app.state.settings = settings
    app.state.store = store
    app.state.pending = PendingSignIns()
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.chat_service = ChatService(store, agent_factory)

    app.include_router(auth.router)
    app.include_router(chat.router)

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        return JSONResponse({"detail": "Not found."}, status_code = 404)

    # Last: its catch-all route must not shadow the API.
    mount_frontend(app, settings.frontend_dist)
    return app


def __getattr__(name: str):
    """Build ``backend.main:app`` lazily, so importing this module in tests
    doesn't read the environment or open ``scheduler.db``."""
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
