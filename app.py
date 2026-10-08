"""Vercel entrypoint: exposes the FastAPI app (web UI + /api) from server/toy_server.

Locally, run the server with `python -m toy_server` from the server/ folder instead.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "server"))

from toy_server.main import app  # noqa: E402

__all__ = ["app"]
