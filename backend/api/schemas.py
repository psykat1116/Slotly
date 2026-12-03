"""Request and response bodies of the JSON API."""

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """Body of ``POST /api/chat``."""

    message: str = Field(min_length = 1, max_length = 2000)


class MeResponse(BaseModel):
    """``GET /api/me``: who is signed in, and the CSRF token for writes."""

    email: str
    csrf_token: str


class ChatMessageOut(BaseModel):
    """One message as shown in the chat window."""

    role: str
    content: str


class ConversationResponse(BaseModel):
    """``GET /api/conversation``."""

    messages: list[ChatMessageOut]


class OkResponse(BaseModel):
    """Generic success reply."""

    ok: bool = True
