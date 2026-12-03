"""Tests for the ReAct loop in backend/agent/loop.py.

The Groq LLM is replaced by ScriptedLLM, which returns pre-written AIMessages,
so these tests are deterministic, free, and never hit Groq's rate limits.
Tools run for real against the FakeCalendar."""

import groq
import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

import backend.agent.loop as agent_module
from backend.agent.loop import ALL_TOOLS, MAX_ITERATIONS, SYSTEM_PROMPT, TOOL_MAP, create_scheduler_agent
from tests.support.clock import FUTURE


class _BoundScriptedLLM:
    """What :meth:`ScriptedLLM.bind_tools` returns: remembers its bind options."""

    def __init__(self, llm: "ScriptedLLM", bind_kwargs: dict):
        """Link to the shared script.

        Args:
            llm: The :class:`ScriptedLLM` that holds the replies.
            bind_kwargs: Options passed to ``bind_tools``, e.g. ``{"tool_choice": "none"}``.
        """
        self._llm = llm
        self._bind_kwargs = bind_kwargs

    def invoke(self, messages):
        """Record which binding was used, then return the next scripted reply.

        Args:
            messages: The conversation the agent sends.

        Returns:
            AIMessage: See :meth:`ScriptedLLM.invoke`.
        """
        self._llm.call_bindings.append(self._bind_kwargs)
        return self._llm.invoke(messages)


class ScriptedLLM:
    """Stand-in for ``ChatGroq(...).bind_tools(...)`` that replays scripted replies.

    It is patched in as the ``ChatGroq`` class and "constructed" by calling
    it. Every ``bind_tools`` result shares the same script, so replies come
    out in order no matter which binding the agent uses.

    Attributes:
        responses: Replies still to be returned, in order.
        calls: A copy of the ``messages`` list from each ``invoke``.
        call_bindings: The ``bind_tools`` options used for each call, e.g.
            ``{}`` for normal calls and ``{"tool_choice": "none"}`` for the
            final summary call.
        init_kwargs: The keyword arguments passed to the "constructor".
        bound_tools: The tool list passed to ``bind_tools``.
    """

    def __init__(self, responses):
        """Store the replies to return.

        Args:
            responses: ``AIMessage`` objects; functions
                ``f(messages) -> AIMessage`` for replies that depend on the
                conversation so far; or exception instances to raise (e.g. a
                Groq rate-limit error).
        """
        self.responses = list(responses)
        self.calls: list[list] = []   # snapshot of `messages` per invoke
        self.call_bindings: list[dict] = []
        self.init_kwargs = None
        self.bound_tools = None

    def __call__(self, **kwargs):     # acts as the ChatGroq constructor
        """Stand in for ``ChatGroq(model=..., temperature=...)``.

        Args:
            **kwargs: Constructor arguments, saved in ``init_kwargs``.

        Returns:
            ScriptedLLM: ``self``.
        """
        self.init_kwargs = kwargs
        return self

    def bind_tools(self, tools, **kwargs):
        """Stand in for ``llm.bind_tools(tools, **kwargs)``.

        Args:
            tools: The tool list, saved in ``bound_tools``.
            **kwargs: Bind options such as ``tool_choice="none"``.

        Returns:
            _BoundScriptedLLM: A handle that records ``kwargs`` on each call.
        """
        self.bound_tools = tools
        return _BoundScriptedLLM(self, kwargs)

    def invoke(self, messages):
        """Return the next scripted reply.

        Args:
            messages: The conversation the agent sends; a copy is appended
                to ``calls``.

        Returns:
            AIMessage: The next scripted reply. If it is a function, it is
            called with ``messages`` and its result is returned.

        Raises:
            BaseException: The next scripted reply, if it is an exception.
            AssertionError: If the agent calls the LLM more times than there
                are scripted replies.
        """
        self.calls.append(list(messages))
        if not self.responses:
            raise AssertionError("LLM called more times than scripted")
        nxt = self.responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt(messages) if callable(nxt) else nxt


def tool_call(name, args, call_id="call_1"):
    """Build an LLM reply that asks for exactly one tool call.

    Args:
        name: Tool name, e.g. ``"create_event"``.
        args: Arguments for the tool, as a dict.
        call_id: ID that links the call to its ``ToolMessage`` result.

    Returns:
        AIMessage: Empty text with one entry in ``tool_calls``.
    """
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def answer(text):
    """Build a final LLM reply with no tool calls, which ends the agent loop.

    Args:
        text: The reply the user should see.

    Returns:
        AIMessage: A message with ``content=text``.
    """
    return AIMessage(content=text)


_GROQ_REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def groq_error(cls, status=400, code=None):
    """Build a Groq SDK exception like the ones ``ChatGroq.invoke`` raises.

    Args:
        cls: The ``groq`` exception class, e.g. ``groq.RateLimitError``.
        status: HTTP status for status errors (ignored for connection errors).
        code: Optional Groq error code placed in the body, e.g. ``"tool_use_failed"``.

    Returns:
        groq.APIError: The exception instance (not raised).
    """
    if issubclass(cls, groq.APIConnectionError):
        return cls(request=_GROQ_REQUEST)
    body = {"error": {"message": "scripted failure", "code": code}} if code else None
    return cls(f"Error code: {status}", response=httpx.Response(status, request=_GROQ_REQUEST), body=body)


@pytest.fixture
def make_agent(monkeypatch):
    """Fixture that builds a real agent driven by a :class:`ScriptedLLM`.

    Args:
        monkeypatch: pytest's monkeypatch fixture, used to replace ``ChatGroq``.

    Returns:
        Callable[..., tuple]: ``factory(*responses) -> (run_agent, llm)``.

    Example:
        >>> agent, llm = make_agent(tool_call("get_calendar_events", {...}), answer("Done"))
        >>> reply, history = agent("What's on Thursday?")
    """
    def factory(*responses):
        llm = ScriptedLLM(responses)
        monkeypatch.setattr(agent_module, "ChatGroq", llm)
        return create_scheduler_agent(), llm

    return factory


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_tool_registry_is_complete():
    """All six tools are registered, and TOOL_MAP has no duplicate names."""
    assert set(TOOL_MAP) == {
        "create_event", "update_event", "delete_event",
        "get_calendar_events", "find_free_slots", "analyse_booking_patterns",
    }
    assert len(TOOL_MAP) == len(ALL_TOOLS)


def test_every_tool_has_a_docstring_for_the_llm():
    """Every tool has a meaningful description, since the LLM relies on it to pick tools."""
    for t in ALL_TOOLS:
        assert t.description and len(t.description) > 40, t.name


def test_every_tool_parameter_has_a_schema_description():
    """parse_docstring=True puts each Args: entry into the JSON schema the LLM sees.

    Fails if a parameter is added without documenting it under Args:.
    """
    from langchain_core.utils.function_calling import convert_to_openai_tool

    for t in ALL_TOOLS:
        fn = convert_to_openai_tool(t)["function"]
        assert "Args:" not in fn["description"], f"{t.name}: Args leaked into description"
        for name, prop in fn["parameters"].get("properties", {}).items():
            assert prop.get("description"), f"{t.name}.{name} has no description"


def test_date_parameters_tell_the_llm_the_format():
    """Every date parameter tells the model to use YYYY-MM-DD."""
    from langchain_core.utils.function_calling import convert_to_openai_tool

    for t in ALL_TOOLS:
        props = convert_to_openai_tool(t)["function"]["parameters"].get("properties", {})
        for name, prop in props.items():
            if name in {"date", "new_date", "repeat_until"}:
                assert "YYYY-MM-DD" in prop["description"], f"{t.name}.{name}"


def _schema_patterns(tool_obj) -> dict[str, str]:
    """Map each parameter of a tool to the regex ``pattern`` in its JSON schema.

    Args:
        tool_obj: A LangChain tool.

    Returns:
        dict[str, str]: Parameter name → pattern, only for parameters that
        have one (looking inside ``anyOf`` for optional parameters).
    """
    from langchain_core.utils.function_calling import convert_to_openai_tool

    props = convert_to_openai_tool(tool_obj)["function"]["parameters"].get("properties", {})
    found = {}
    for name, prop in props.items():
        for variant in [prop, *prop.get("anyOf", [])]:
            if "pattern" in variant:
                found[name] = variant["pattern"]
    return found


def test_date_and_time_parameters_enforce_format_in_schema():
    """Every date/time parameter carries a regex pattern, so the schema enforces the format."""
    date_params = {"date", "new_date", "repeat_until"}
    time_params = {"start_time", "new_start_time"}
    for t in ALL_TOOLS:
        patterns = _schema_patterns(t)
        for name in t.args:
            if name in date_params:
                assert patterns.get(name) == r"^\d{4}-\d{2}-\d{2}$", f"{t.name}.{name}"
            if name in time_params:
                assert patterns.get(name) == r"^([01]\d|2[0-3]):[0-5]\d$", f"{t.name}.{name}"


@pytest.mark.parametrize(
    "field, value",
    [("date", "17/01/2030"), ("date", "2030-1-17"), ("date", "tomorrow"),
     ("start_time", "3pm"), ("start_time", "9:00"), ("start_time", "24:00"), ("start_time", "15:00:00")],
)
def test_badly_formatted_date_or_time_is_rejected_before_the_tool_runs(cal, field, value):
    """Pydantic rejects a wrongly formatted date/time before any calendar call is made."""
    import pydantic

    args = {"title": "X", "date": FUTURE, "start_time": "15:00", "duration_minutes": 30, field: value}
    with pytest.raises(pydantic.ValidationError, match="should match pattern"):
        TOOL_MAP["create_event"].invoke(args)
    assert cal.list_calls == [] and cal.inserted == []


def test_llm_is_configured_deterministically(make_agent):
    """The agent uses gpt-oss-120b at temperature 0 and binds every tool."""
    _, llm = make_agent()
    assert llm.init_kwargs == {"model": "openai/gpt-oss-120b", "temperature": 0}
    assert llm.bound_tools == ALL_TOOLS


# --------------------------------------------------------------------------- #
# Loop mechanics
# --------------------------------------------------------------------------- #
def test_plain_answer_needs_one_llm_call(make_agent):
    """A reply without tool calls ends the loop after one LLM call; history starts with the system prompt."""
    run, llm = make_agent(answer("Hi! How can I help?"))
    text, history = run("hello")
    assert text == "Hi! How can I help?"
    assert len(llm.calls) == 1
    assert isinstance(history[0], SystemMessage) and history[0].content == SYSTEM_PROMPT
    assert isinstance(history[1], HumanMessage)
    assert history[-1].content == "Hi! How can I help?"


def test_current_ist_time_is_injected_into_user_message(make_agent):
    """The current date/time, weekday and time zone are prefixed to the user's message."""
    run, llm = make_agent(answer("ok"))
    run("book something tomorrow")
    human = llm.calls[0][-1]
    assert human.content.startswith(
        "[Current date/time: 2030-01-15 11:00 IST (Tuesday), time zone Asia/Kolkata]"
    )
    assert human.content.endswith("book something tomorrow")


def test_injected_time_uses_the_users_own_zone(make_agent, set_user_tz):
    """A London user sees London time: 11:00 IST is 05:30 GMT on the same day."""
    from tests.support.clock import LONDON

    set_user_tz(LONDON)
    run, llm = make_agent(answer("ok"))
    run("hi")
    assert llm.calls[0][-1].content.startswith(
        "[Current date/time: 2030-01-15 05:30 GMT (Tuesday), time zone Europe/London]"
    )


def test_tool_call_then_answer(cal, make_agent, capsys):
    """A tool call is executed, its result is fed back to the LLM, and the final answer is returned."""
    run, llm = make_agent(
        tool_call("create_event", {"title": "Review", "date": FUTURE, "start_time": "15:00", "duration_minutes": 30}),
        answer("Booked!"),
    )
    text, history = run("Book a review on Thursday at 3pm")

    assert text == "Booked!"
    assert len(cal.inserted) == 1 and cal.inserted[0]["summary"] == "Review"

    tool_msg = history[3]
    assert isinstance(tool_msg, ToolMessage)
    assert tool_msg.tool_call_id == "call_1"
    assert "created" in tool_msg.content
    # The second LLM call must see the tool result.
    assert isinstance(llm.calls[1][-1], ToolMessage)
    assert "Calling tool 'create_event'" in capsys.readouterr().out


def test_parallel_tool_calls_each_get_a_tool_message(cal, make_agent):
    """Several tool calls in one reply each get their own ToolMessage, in order."""
    both = AIMessage(content="", tool_calls=[
        {"name": "get_calendar_events", "args": {"date": FUTURE}, "id": "a"},
        {"name": "analyse_booking_patterns", "args": {}, "id": "b"},
    ])
    run, _ = make_agent(both, answer("done"))
    _, history = run("what's on Thursday and what are my habits?")
    tool_msgs = [m for m in history if isinstance(m, ToolMessage)]
    assert [m.tool_call_id for m in tool_msgs] == ["a", "b"]


def test_conflict_workflow_end_to_end(cal, make_agent):
    """Mirrors the system-prompt workflow: create -> conflict -> patterns -> slots -> answer."""
    cal.add_event("Existing", FUTURE, "15:00", "16:00")
    run, llm = make_agent(
        tool_call("create_event", {"title": "Sync", "date": FUTURE, "start_time": "15:00", "duration_minutes": 60}, "c1"),
        tool_call("analyse_booking_patterns", {}, "c2"),
        tool_call("find_free_slots", {"date": FUTURE, "duration_minutes": 60}, "c3"),
        answer("3pm is taken. How about 4pm or 9am?"),
    )
    text, history = run("Sync Thursday 3pm")
    results = {m.tool_call_id: m.content for m in history if isinstance(m, ToolMessage)}
    assert "Conflict detected" in results["c1"]
    assert "16:00 – 17:00 IST" in results["c3"]
    assert cal.inserted == []
    assert len(llm.calls) == 4


def test_unknown_tool_is_reported_back_to_llm(make_agent):
    """A call to a non-existent tool is reported to the LLM instead of crashing."""
    run, _ = make_agent(tool_call("send_email", {"to": "x"}), answer("sorry"))
    _, history = run("email bob")
    assert history[3].content == "Unknown tool: send_email"


def test_tool_exception_is_caught_and_reported(cal, make_agent):
    """A schema-format error reaches the LLM as 'Tool error: ...' so it can retry."""
    bad = {"title": "X", "date": "17/01/2030", "start_time": "15:00", "duration_minutes": 30}
    run, _ = make_agent(tool_call("create_event", bad), answer("Bad date, please retry"))
    text, history = run("book")
    assert history[3].content.startswith("Tool error:")
    assert "should match pattern" in history[3].content
    assert text == "Bad date, please retry"


def test_impossible_date_passes_schema_but_strptime_rejects_it(cal, make_agent):
    """2030-02-30 has the right shape, so the schema accepts it; strptime then raises inside the tool."""
    bad = {"title": "X", "date": "2030-02-30", "start_time": "15:00", "duration_minutes": 30}
    run, _ = make_agent(tool_call("create_event", bad), answer("That date doesn't exist"))
    _, history = run("book")
    assert history[3].content.startswith("Tool error:")
    assert "should match pattern" not in history[3].content
    assert cal.inserted == []


def test_invalid_tool_arguments_are_caught(cal, make_agent):
    """Missing required tool arguments are reported as a tool error and nothing is booked."""
    run, _ = make_agent(tool_call("create_event", {"title": "X"}), answer("need more info"))
    _, history = run("book")
    assert history[3].content.startswith("Tool error:")
    assert cal.inserted == []


def _ten_rounds_ending_with_a_booking():
    """Scripted replies: 9 harmless tool rounds, then a create_event in round 10.

    Returns:
        list[AIMessage]: ``MAX_ITERATIONS`` tool-call replies.
    """
    rounds = [tool_call("get_calendar_events", {"date": FUTURE}, f"c{i}") for i in range(MAX_ITERATIONS - 1)]
    rounds.append(tool_call(
        "create_event", {"title": "Late booking", "date": FUTURE, "start_time": "15:00", "duration_minutes": 30}, "last",
    ))
    return rounds


def test_loop_limit_makes_a_final_no_tools_call_that_reports_what_happened(cal, make_agent):
    """After 10 rounds, one extra call with tools disabled lets the model report round 10's booking."""
    def summary(messages):
        # The model must see round 10's result and the "no more tools" instruction.
        assert any(isinstance(m, ToolMessage) and m.tool_call_id == "last" and "created" in m.content
                   for m in messages)
        assert isinstance(messages[-1], SystemMessage) and "tool-call limit" in messages[-1].content
        return answer("I booked 'Late booking' at 15:00 but couldn't finish everything else.")

    run, llm = make_agent(*_ten_rounds_ending_with_a_booking(), summary)
    text, history = run("loop forever")

    assert len(cal.inserted) == 1                       # round 10's side effect really happened
    assert text == "I booked 'Late booking' at 15:00 but couldn't finish everything else."
    assert len(llm.calls) == MAX_ITERATIONS + 1
    assert llm.call_bindings[-1] == {"tool_choice": "none"}
    assert all(b == {} for b in llm.call_bindings[:-1])
    # History keeps the summary as plain text; the temporary instruction is not saved.
    assert isinstance(history[-1], AIMessage) and history[-1].content == text and not history[-1].tool_calls
    assert not any(isinstance(m, SystemMessage) and "tool-call limit" in m.content for m in history)


def test_loop_limit_falls_back_to_fixed_warning_if_summary_call_fails(cal, make_agent):
    """If the summary call itself fails, the user is warned that actions may already have happened."""
    run, llm = make_agent(*_ten_rounds_ending_with_a_booking(), groq_error(groq.RateLimitError, 429))
    text, _ = run("loop forever")
    assert "maximum number of reasoning steps" in text
    assert "may already have been carried out" in text
    assert len(cal.inserted) == 1


def test_loop_limit_falls_back_if_summary_is_empty(cal, make_agent):
    """An empty summary reply also falls back to the fixed warning."""
    run, _ = make_agent(*_ten_rounds_ending_with_a_booking(), answer(""))
    text, _ = run("loop forever")
    assert "may already have been carried out" in text


# --------------------------------------------------------------------------- #
# Groq API errors
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "error, expected",
    [
        (groq_error(groq.RateLimitError, 429), "rate limit"),
        (groq_error(groq.AuthenticationError, 401), "GROQ_API_KEY"),
        (groq_error(groq.APIConnectionError), "Couldn't reach"),
        (groq_error(groq.APITimeoutError), "Couldn't reach"),
        (groq_error(groq.InternalServerError, 500), "InternalServerError"),
    ],
)
def test_api_errors_become_a_reply_instead_of_crashing(make_agent, error, expected):
    """Groq errors end the turn with an explanation instead of raising."""
    run, llm = make_agent(error)
    text, history = run("hello")
    assert expected in text
    assert len(llm.calls) == 1                        # no retry: Groq's client already retried
    assert isinstance(history[-1], HumanMessage)      # the user's message is kept


def test_api_error_after_tool_round_keeps_tool_results_in_history(cal, make_agent):
    """A failure on the second LLM call still returns the tool results already gathered."""
    run, _ = make_agent(
        tool_call("get_calendar_events", {"date": FUTURE}),
        groq_error(groq.RateLimitError, 429),
    )
    text, history = run("what's on Thursday?")
    assert "rate limit" in text
    assert isinstance(history[-1], ToolMessage)


def test_conversation_continues_after_an_api_error(make_agent):
    """The history returned with an error can be passed into the next turn."""
    run, llm = make_agent(groq_error(groq.RateLimitError, 429), answer("Hi again"))
    _, h1 = run("hello")
    text, _ = run("hello again", h1)
    assert text == "Hi again"
    assert sum(isinstance(m, SystemMessage) for m in llm.calls[1]) == 1


def test_malformed_tool_call_is_retried_once_with_a_hint(make_agent):
    """A 400 tool_use_failed is retried once with a temporary hint, which isn't saved."""
    run, llm = make_agent(groq_error(groq.BadRequestError, 400, "tool_use_failed"), answer("ok"))
    text, history = run("book something")
    assert text == "ok"
    assert len(llm.calls) == 2
    assert isinstance(llm.calls[1][-1], SystemMessage) and "not valid" in llm.calls[1][-1].content
    assert not any(isinstance(m, SystemMessage) and "not valid" in m.content for m in history)


def test_malformed_tool_call_twice_gives_up_politely(make_agent):
    """If the retry also fails, the user gets a message instead of an exception."""
    err = groq_error(groq.BadRequestError, 400, "tool_use_failed")
    run, llm = make_agent(err, groq_error(groq.BadRequestError, 400, "tool_use_failed"))
    text, _ = run("book something")
    assert "invalid tool call" in text
    assert len(llm.calls) == 2


def test_other_bad_requests_are_not_retried(make_agent):
    """A 400 that isn't tool_use_failed is reported without a retry."""
    run, llm = make_agent(groq_error(groq.BadRequestError, 400, "context_length_exceeded"))
    text, _ = run("hello")
    assert "BadRequestError" in text
    assert len(llm.calls) == 1


def test_programming_errors_are_not_swallowed(make_agent):
    """Only Groq API errors are caught; a bug in our own code still raises."""
    run, _ = make_agent(RuntimeError("bug"))
    with pytest.raises(RuntimeError, match="bug"):
        run("hello")


# --------------------------------------------------------------------------- #
# Multi-turn memory
# --------------------------------------------------------------------------- #
def test_history_carries_over_between_turns(make_agent):
    """Passing history back in continues the same conversation with a single system prompt."""
    run, llm = make_agent(answer("first"), answer("second"))
    _, h1 = run("turn one")
    _, h2 = run("turn two", h1)

    second_call = llm.calls[1]
    assert sum(isinstance(m, SystemMessage) for m in second_call) == 1
    assert [m.content for m in second_call[:3]] == [m.content for m in h1]
    assert second_call[-1].content.endswith("turn two")
    assert len(h2) == len(h1) + 2


def test_passed_in_history_is_not_mutated(make_agent):
    """The caller's history list is copied, not modified in place."""
    run, _ = make_agent(answer("first"), answer("second"))
    _, h1 = run("turn one")
    snapshot = list(h1)
    run("turn two", h1)
    assert h1 == snapshot


def test_none_history_starts_fresh_conversation(make_agent):
    """Passing history=None starts a new conversation (system prompt + new message only)."""
    run, llm = make_agent(answer("a"), answer("b"))
    _, h1 = run("one")
    run("two", None)
    assert len(llm.calls[1]) == 2  # system + new human only


# --------------------------------------------------------------------------- #
# Progress events (on_event), used by the web backend's live progress line
# --------------------------------------------------------------------------- #
def test_on_event_reports_each_tool_call(cal, make_agent):
    """tool_start / tool_end are reported for every tool, with success flags."""
    run, _ = make_agent(
        tool_call("get_calendar_events", {"date": FUTURE}, "c1"),
        tool_call("no_such_tool", {}, "c2"),
        answer("done"),
    )
    events = []
    text, _ = run("what's on?", None, on_event=lambda kind, data: events.append((kind, data)))
    assert text == "done"
    assert events == [
        ("tool_start", {"name": "get_calendar_events"}),
        ("tool_end", {"name": "get_calendar_events", "ok": True}),
        ("tool_start", {"name": "no_such_tool"}),
        ("tool_end", {"name": "no_such_tool", "ok": False}),
    ]


def test_on_event_does_not_leak_arguments_or_results(cal, make_agent):
    """Only tool names reach the callback: no emails, titles or calendar data."""
    run, _ = make_agent(
        tool_call("create_event", {"title": "Secret interview", "date": FUTURE, "start_time": "15:00",
                                   "duration_minutes": 30, "attendee_emails": ["x@y.com"]}),
        answer("ok"),
    )
    events = []
    run("book", None, on_event=lambda kind, data: events.append(data))
    assert all(set(d) <= {"name", "ok"} for d in events)


def test_failing_on_event_callback_never_breaks_the_turn(cal, make_agent):
    """A broken progress callback is ignored; the booking still happens."""
    run, _ = make_agent(
        tool_call("create_event", {"title": "Sync", "date": FUTURE, "start_time": "15:00", "duration_minutes": 30}),
        answer("Booked"),
    )

    def broken(kind, data):
        raise RuntimeError("browser went away")

    text, _ = run("book", None, on_event=broken)
    assert text == "Booked" and len(cal.inserted) == 1
