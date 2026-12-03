"""Test suite. Run ``pytest`` from the project root.

The folders mirror ``backend/``:

- ``agent/``, ``tools/``, ``integrations/``, ``api/``, ``core/``: unit and API tests.
- ``live/``: optional tests against the real Groq LLM (``RUN_LIVE_TESTS=1``).
- ``support/``: shared helpers (frozen clock, fake Google Calendar).
- ``conftest.py``: fixtures applied to every test.
"""
