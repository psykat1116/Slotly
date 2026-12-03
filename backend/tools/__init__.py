"""LangChain tools the agent can call, and their registry.

Each tool's docstring is sent to the LLM as its description (see the module
docstrings of :mod:`backend.tools.event_tools` and
:mod:`backend.tools.scheduling_tools`).

Attributes:
    ALL_TOOLS: Every tool the LLM is allowed to call.
    TOOL_MAP: Tool name -> tool object, used to run the LLM's tool calls.
"""

from backend.tools.event_tools import create_event, delete_event, get_calendar_events, update_event
from backend.tools.scheduling_tools import analyse_booking_patterns, find_free_slots

ALL_TOOLS = [
    create_event,
    update_event,
    delete_event,
    get_calendar_events,
    find_free_slots,
    analyse_booking_patterns,
]

TOOL_MAP = {t.name: t for t in ALL_TOOLS}
