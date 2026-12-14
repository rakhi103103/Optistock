"""Compatibility entry point.

The real application lives in ``api.main``. This shim lets both
``uvicorn api.main:app`` and ``uvicorn main:app`` start the same server.
The older standalone Favorita-only server that used to live here loaded
sample files at import time and conflicted with the business API routes.
"""
from api.main import app  # noqa: F401
