"""Gzip for TBC's own text assets (JS, CSS, locale JSON) - and nothing else.

Deliberately path-scoped instead of a plain app-wide GZipMiddleware: recordings
and HLS segments are already compressed and rely on byte ranges, MCP responses
may be long-lived streams, and compressing HTML that contains the CSRF token
next to reflected input would open the door to BREACH-style attacks.
"""
from __future__ import annotations

from typing import Any

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware

COMPRESSIBLE_SUFFIXES = (".css", ".js", ".json", ".svg")


def _is_text_asset(path: str) -> bool:
    if not path.endswith(COMPRESSIBLE_SUFFIXES):
        return False
    return path.startswith("/static/") or (path.startswith("/design/") and "/static/" in path)


class AssetCompressionMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app
        # Level 6 is within a few percent of level 9's size at a fraction of the CPU time.
        self._gzip = GZipMiddleware(app, minimum_size=1024, compresslevel=6)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        # A gzipped partial response would no longer match its Content-Range.
        if scope["type"] == "http" and _is_text_asset(scope["path"]) and "range" not in Headers(scope=scope):
            await self._gzip(scope, receive, send)
            return
        await self.app(scope, receive, send)
