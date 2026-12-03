"""Running agent turns for signed-in users, independent of HTTP.

The API layer (``backend/api/routes/chat.py``) only deals with requests and
the event stream; this service owns the agent, per-user locking and saving
the conversation.
"""

import collections
import logging
import threading
from typing import Callable

from backend.agent import SYSTEM_PROMPT
from backend.db.store import Session, Store
from backend.integrations.google_calendar import signed_in_as

log = logging.getLogger(__name__)

#: Progress callback: ``emit(kind, data)`` with kind ``tool_start``,
#: ``tool_end``, ``reply`` or ``error``.
Emit = Callable[[str, dict], None]

GENERIC_ERROR = "Something went wrong while handling your message. Please try again."


class ChatService:
    """Runs one agent turn at a time per user.

    Args:
        store: Where conversations and sessions are saved.
        agent_factory: Creates the ``run_agent`` function. Called once, on the
            first message, so the server can start without a Groq key.
    """

    def __init__(self, store: Store, agent_factory: Callable):
        self._store = store
        self._agent_factory = agent_factory
        self._agent = None
        self._agent_lock = threading.Lock()
        self._user_locks: dict[str, threading.Lock] = collections.defaultdict(threading.Lock)
        self._user_locks_guard = threading.Lock()

    def _get_agent(self):
        with self._agent_lock:
            if self._agent is None:
                self._agent = self._agent_factory()
            return self._agent

    def try_begin(self, email: str) -> bool:
        """Reserve the user's turn. ``False`` if a turn is already running.

        Every successful call must be followed by :meth:`run_turn`, which
        releases the reservation when it finishes.
        """
        with self._user_locks_guard:
            lock = self._user_locks[email]
        return lock.acquire(blocking = False)

    def run_turn(self, session: Session, message: str, emit: Emit) -> None:
        """Run one turn for ``session`` and report through ``emit``.

        Blocking (LLM and Google calls), so call it from a worker thread.
        ``signed_in_as`` is entered here, *inside* that thread, because
        context variables don't carry over to executor threads.

        Never raises: failures are logged and reported as an ``error`` event.
        """
        try:
            history = self._store.load_history(session.email, SYSTEM_PROMPT)
            with signed_in_as(session.user):
                reply, messages = self._get_agent()(message, history, on_event = emit)
            self._store.save_history(session.email, messages)
            self._store.update_session_user(session)
            emit("reply", {"text": reply})
        except Exception:
            log.exception("Chat turn failed for %s", session.email)
            emit("error", {"message": GENERIC_ERROR})
        finally:
            with self._user_locks_guard:
                lock = self._user_locks[session.email]
            lock.release()
