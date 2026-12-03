"""The JSON API used by the chat page.

| Method & path                | Auth          | Purpose |
|------------------------------|---------------|---------|
| ``GET  /api/health``         | -             | Liveness check. |
| ``GET  /api/me``             | cookie        | ``{email, csrf_token}``, or 401. |
| ``GET  /api/conversation``   | cookie        | Saved chat messages for the window. |
| ``DELETE /api/conversation`` | cookie + CSRF | Start a new conversation. |
| ``POST /api/chat``           | cookie + CSRF | Run one turn; streams Server-Sent Events. |

Chat stream events (``text/event-stream``):

- ``event: tool_start`` / ``tool_end``: ``{"name": ..., "ok": ...}``, for the
  live progress list.
- ``event: reply``: ``{"text": ...}``, the final answer.
- ``event: error``: ``{"message": ...}``, a safe, generic message.
"""

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from backend.agent import SYSTEM_PROMPT
from backend.api.deps import csrf_session, current_session, get_settings, get_store
from backend.api.schemas import ChatRequest, ConversationResponse, MeResponse, OkResponse
from backend.db.store import Session, display_messages

router = APIRouter(prefix = "/api", tags = ["chat"])


@router.get("/health", response_model = OkResponse)
def health():
    return OkResponse()


@router.get("/me", response_model = MeResponse)
def me(session: Session = Depends(current_session)):
    """Who is signed in, plus the CSRF token for state-changing requests."""
    return MeResponse(email = session.email, csrf_token = session.csrf_token)


@router.get("/conversation", response_model = ConversationResponse)
def get_conversation(request: Request, session: Session = Depends(current_session)):
    """The saved conversation, as chat-window messages."""
    history = get_store(request).load_history(session.email, SYSTEM_PROMPT)
    return {"messages": display_messages(history)}


@router.delete("/conversation", response_model = OkResponse)
def clear_conversation(request: Request, session: Session = Depends(csrf_session)):
    """Forget the conversation and start a new one."""
    get_store(request).clear_history(session.email)
    return OkResponse()


@router.post("/chat")
async def chat(request: Request, body: ChatRequest, session: Session = Depends(csrf_session)):
    """Run one agent turn and stream progress and the reply as SSE.

    The turn runs in a worker thread (it makes blocking network calls);
    its progress events cross back to this event loop through a queue.

    Responses:
        200: ``text/event-stream`` (see module docstring).
        409: A previous message from this user is still running.
        422: Message empty or too long.
        429: More than ``rate_limit_per_minute`` messages in a minute.
    """
    if len(body.message) > get_settings(request).max_message_chars:
        raise HTTPException(status_code = 422, detail = "Message is too long.")
    if not request.app.state.rate_limiter.allow(session.email):
        raise HTTPException(status_code = 429, detail = "Too many messages. Please wait a minute.")

    service = request.app.state.chat_service
    if not service.try_begin(session.email):
        raise HTTPException(status_code = 409, detail = "Still working on your previous message.")

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def emit(kind: str, data: dict) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, (kind, data))

    def work() -> None:
        try:
            service.run_turn(session, body.message, emit)
        finally:
            emit("done", {})

    loop.run_in_executor(None, work)

    async def events():
        while True:
            kind, data = await queue.get()
            if kind == "done":
                break
            yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"

    return StreamingResponse(
        events(),
        media_type = "text/event-stream",
        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
