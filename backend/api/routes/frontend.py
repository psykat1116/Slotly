"""Serving the built React app (production: one server, one origin)."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def mount_frontend(app: FastAPI, dist_dir: str) -> bool:
    """Serve ``dist_dir`` (from ``npm run build``) if it exists.

    Real files are served as-is; any other path gets ``index.html``, so
    client-side routes work. ``/api/*`` and ``/auth/*`` never fall back to
    the page, and paths can't escape ``dist_dir`` (``../`` is rejected).

    Must be called **after** the API routers are included, because the
    catch-all route would otherwise shadow them.

    Returns:
        bool: ``True`` if the frontend was mounted.
    """
    dist = Path(dist_dir).resolve()
    if not (dist / "index.html").is_file():
        return False
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory = dist / "assets"), name = "assets")

    @app.get("/{path:path}", include_in_schema = False)
    def spa(path: str):
        """Serve a built file, or index.html for client-side routes."""
        if path.startswith(("api/", "auth/")):
            raise HTTPException(status_code = 404)
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")

    return True
