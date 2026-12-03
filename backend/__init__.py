"""FastAPI backend for the React frontend.

Run in development with::

    uvicorn backend.main:app --reload --port 8000

and the Vite dev server in ``frontend/`` (it proxies ``/api`` and ``/auth``
here). In production, build the frontend once (``npm run build``) and this
backend serves it too, so the whole app runs on one origin.
"""
