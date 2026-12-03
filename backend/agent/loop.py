"""The ReAct-style agent loop: LLM -> tool calls -> tool results -> LLM ...

Importing this module calls ``load_dotenv()``, which loads ``GROQ_API_KEY``
from ``.env`` into the environment for :class:`ChatGroq`.

Attributes:
    MAX_ITERATIONS: Maximum tool rounds per user message. A normal booking
        needs 2 and the conflict workflow 4–5, so 10 leaves headroom.
"""

import datetime

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_groq import ChatGroq

from backend.agent.llm import call_llm
from backend.agent.prompts import FINAL_SUMMARY_NOTE, MAX_STEPS_FALLBACK, SYSTEM_PROMPT
from backend.integrations.google_calendar import load_user_timezone
from backend.tools import ALL_TOOLS, TOOL_MAP

load_dotenv()

MAX_ITERATIONS = 10


def create_scheduler_agent():
    """Create the scheduling agent and return a function that runs one chat turn.

    Sets up a Groq-hosted ``openai/gpt-oss-120b`` model with ``temperature=0``
    (deterministic answers) and binds :data:`ALL_TOOLS` to it, so the model
    can request tool calls.

    Returns:
        Callable[[str, list | None], tuple[str, list]]: The ``run_agent``
        function. See its docstring for details.

    Raises:
        groq.GroqError: If ``GROQ_API_KEY`` is not set.

    Example:
        >>> agent = create_scheduler_agent()
        >>> reply, history = agent("What's on tomorrow?")
        >>> reply, history = agent("Move the first one to 3pm", history)
    """
    llm = ChatGroq(
        model="openai/gpt-oss-120b",
        temperature=0,
    )

    llm_with_tools = llm.bind_tools(ALL_TOOLS)
    # Same tools in the schema (the history refers to them), but calling them is forbidden.
    llm_no_tools = llm.bind_tools(ALL_TOOLS, tool_choice="none")

    def run_agent(user_input: str, history: list = None, on_event=None) -> tuple[str, list]:
        """Run one user turn through the ReAct loop.

        Loop (up to :data:`MAX_ITERATIONS` rounds):

        1. Send all messages to the LLM.
        2. If the reply has no tool calls, it is the final answer; return it.
        3. Otherwise run each requested tool, append its result as a
           ``ToolMessage``, and go back to step 1.

        If the limit is reached, one more LLM call is made with tool calling
        disabled, so the model can tell the user what the last round's tools
        actually did (e.g. that an event *was* created).

        The current date, time, weekday and time zone (the user's own, from
        Google Calendar settings) are prepended to ``user_input`` so the
        model can resolve words like "tomorrow".

        Args:
            user_input: The user's message as typed.
            history: The message list returned by the previous call, or
                ``None`` to start a new conversation with a fresh system prompt.
            on_event: Optional progress callback ``on_event(kind, data)``,
                used by the web backend to show live progress. Called with
                ``("tool_start", {"name": tool_name})`` before each tool runs
                and ``("tool_end", {"name": tool_name, "ok": bool})`` after
                it. Tool arguments and results are not passed. Errors raised
                by the callback are ignored, so it can never break a turn.

        Returns:
            tuple[str, list]: ``(reply_text, updated_history)``. Pass
            ``updated_history`` back in on the next call to continue the
            conversation.

        Note:
            Nothing is raised for expected failures:

            - Tool exceptions (including Pydantic validation errors) and
              unknown tool names are sent back to the LLM as text so it can
              recover.
            - Groq API errors (rate limit, network, bad key) end the turn
              with a user-facing explanation as the reply. A malformed tool
              call (``tool_use_failed``) is retried once first.
            - If the final no-tools call also fails, a fixed message warns
              that some actions may already have happened.

            Each tool call and result is printed to stdout for debugging.
        """
        def emit(kind: str, data: dict) -> None:
            """Report progress to ``on_event`` without ever failing the turn."""
            if on_event is None:
                return
            try:
                on_event(kind, data)
            except Exception:
                pass

        tz = load_user_timezone()
        now_str = datetime.datetime.now(tz=tz).strftime("%Y-%m-%d %H:%M %Z (%A)") + f", time zone {tz.key}"

        messages = list(history) if history else [SystemMessage(content=SYSTEM_PROMPT)]
        messages.append(
            HumanMessage(content=f"[Current date/time: {now_str}]\n\n{user_input}")
        )

        for _ in range(MAX_ITERATIONS):
            response, error = call_llm(llm_with_tools, messages)
            if error:
                return error, messages
            messages.append(response)

            if not response.tool_calls:
                return response.content, messages

            for tool_call in response.tool_calls:
                tool_name = tool_call["name"]
                tool_args = tool_call["args"]
                tool_id = tool_call["id"]

                print(f"\n[Agent] → Calling tool '{tool_name}' with args: {tool_args}")
                emit("tool_start", {"name": tool_name})
                ok = False
                if tool_name in TOOL_MAP:
                    try:
                        result = TOOL_MAP[tool_name].invoke(tool_args)
                        ok = True
                    except Exception as e:
                        result = f"Tool error: {e}"
                else:
                    result = f"Unknown tool: {tool_name}"

                print(f"[Agent] ← Tool result: {result}")
                emit("tool_end", {"name": tool_name, "ok": ok})
                messages.append(
                    ToolMessage(
                        content=str(result),
                        tool_call_id=tool_id,
                    )
                )

        # Limit reached. The last round's tools have run (side effects included)
        # but the model hasn't seen their results, so ask it to summarise.
        summary, error = call_llm(
            llm_no_tools, messages + [SystemMessage(content=FINAL_SUMMARY_NOTE)], retry_note=None
        )
        if error or not (summary.content or "").strip():
            return MAX_STEPS_FALLBACK, messages
        # Store only the text, so history never ends with unanswered tool calls.
        messages.append(AIMessage(content=summary.content))
        return summary.content, messages

    return run_agent
