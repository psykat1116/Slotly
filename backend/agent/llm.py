"""Calling the Groq LLM safely: one retry for malformed tool calls, and
friendly messages for API errors (rate limit, bad key, network)."""

import groq
from langchain_core.messages import SystemMessage

from backend.agent.prompts import TOOL_FORMAT_RETRY_NOTE


def is_tool_use_failed(err: groq.APIError) -> bool:
    """Check whether Groq rejected the model's tool call as malformed.

    Groq returns HTTP 400 with error code ``tool_use_failed`` when the model
    produces tool arguments that aren't valid JSON for the schema. Groq's
    client does not retry 400s, but asking the model again usually works.

    Args:
        err: The exception raised by the LLM call.

    Returns:
        bool: ``True`` for a 400 whose body or message mentions ``tool_use_failed``.
    """
    return isinstance(err, groq.BadRequestError) and (
        "tool_use_failed" in str(err.body) or "tool_use_failed" in str(err)
    )


def api_error_message(err: groq.APIError) -> str:
    """Turn a Groq API error into a short message for the user.

    Args:
        err: The exception raised by the LLM call. Groq's client has already
            retried rate limits, timeouts, connection errors and 5xx errors
            twice with backoff before raising.

    Returns:
        str: What went wrong and what the user can do about it.
    """
    if isinstance(err, groq.RateLimitError):
        return "The language model's rate limit was reached. Please wait a minute and try again."
    if isinstance(err, groq.AuthenticationError):
        return "The Groq API key is missing or invalid. Check GROQ_API_KEY in your .env file."
    if isinstance(err, groq.APIConnectionError):  # includes APITimeoutError
        return "Couldn't reach the language model service. Check your internet connection and try again."
    if is_tool_use_failed(err):
        return "The language model kept producing an invalid tool call. Please try rephrasing your request."
    return f"The language model service returned an error ({type(err).__name__}). Please try again."


def call_llm(llm, messages: list, retry_note: str | None = TOOL_FORMAT_RETRY_NOTE):
    """Call the LLM, retrying once if Groq rejects a malformed tool call.

    Args:
        llm: The bound chat model (anything with ``.invoke(messages)``).
        messages: The conversation to send. It is not modified.
        retry_note: Instruction added (temporarily) for the retry after a
            ``tool_use_failed`` error. ``None`` disables the retry.

    Returns:
        tuple[AIMessage | None, str | None]: ``(response, None)`` on success,
        or ``(None, user_facing_error_text)`` if the call failed.

    Note:
        Only ``groq.APIError`` is caught. Other exceptions are programming
        errors and are raised normally.
    """
    try:
        return llm.invoke(messages), None
    except groq.APIError as err:
        if not (retry_note and is_tool_use_failed(err)):
            return None, api_error_message(err)
    try:
        return llm.invoke(messages + [SystemMessage(content=retry_note)]), None
    except groq.APIError as err:
        return None, api_error_message(err)
