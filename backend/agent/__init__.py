"""The scheduling agent.

Modules:
    prompts: System prompt and one-off instructions for the LLM.
    llm: Groq call with retry and user-friendly error messages.
    loop: :func:`create_scheduler_agent`, the ReAct loop over the tools.
"""

from backend.agent.loop import MAX_ITERATIONS, create_scheduler_agent
from backend.agent.prompts import SYSTEM_PROMPT

__all__ = ["MAX_ITERATIONS", "SYSTEM_PROMPT", "create_scheduler_agent"]
