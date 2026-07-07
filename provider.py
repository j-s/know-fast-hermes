"""Hermes WebSearchProvider backed by know.fast — links in, knowledge out.

Extract-only provider: no search, but extract() returns the know.fast
knowledge packet (or full knowledge markdown) for each URL.
"""

from __future__ import annotations

import json
import logging

from . import client, tools

logger = logging.getLogger("know_fast")

try:  # Hermes installs `agent` as a top-level module.
    from agent.web_search_provider import WebSearchProvider

    HERMES_AVAILABLE = True
except Exception:  # pragma: no cover — exercised only outside Hermes
    HERMES_AVAILABLE = False

    class WebSearchProvider:  # type: ignore[no-redef]
        """Stub base class so this package imports standalone (tests, CI)."""


class KnowFastProvider(WebSearchProvider):
    @property
    def name(self) -> str:
        return "know-fast"

    @property
    def display_name(self) -> str:
        return "⚡️ know.fast"

    def is_available(self) -> bool:
        return bool(client.api_key())

    def supports_search(self) -> bool:
        return False

    def supports_extract(self) -> bool:
        return True

    def extract(self, urls, **kwargs):
        if isinstance(urls, str):
            urls = [urls]
        try:
            urls = list(urls)
        except TypeError:
            return {"success": False, "error": f"extract() expects a list of URLs, got {type(urls).__name__}"}
        if not self.is_available():
            return {"success": False, "error": "KNOW_FAST_API_KEY is not set. " + client.KEY_HINT}

        results = []
        for url in urls:
            entry = {
                "url": url,
                "title": "",
                "content": "",
                "raw_content": "",
                "metadata": {},
            }
            try:
                # wait_seconds=0: web_extract may carry several URLs and this
                # loop is sequential — inheriting the tool's 240s media wait
                # per URL could block Hermes for many minutes. Deferred media
                # returns runId/viewerUrl in metadata for follow-up instead.
                payload = json.loads(tools.know({"url": url, "wait_seconds": 0}))
                if payload.get("success") is False:
                    entry["error"] = str(payload.get("error"))
                else:
                    content = (
                        payload.get("knowledge")
                        or payload.get("packet")
                        or payload.get("markdown")
                        or payload.get("transcript")
                        or ""
                    )
                    entry["title"] = payload.get("title") or ""
                    entry["content"] = content
                    entry["raw_content"] = content
                    entry["metadata"] = {
                        "status": payload.get("status"),
                        "cached": payload.get("cached"),
                        "costUsd": payload.get("costUsd"),
                        "runId": payload.get("runId"),
                        "viewerUrl": payload.get("viewerUrl"),
                        "markdownUrl": payload.get("markdownUrl"),
                        "note": payload.get("note"),
                    }
            except Exception as exc:  # noqa: BLE001 — keep per-URL failures contained
                entry["error"] = f"{type(exc).__name__}: {exc}"
            results.append(entry)
        return results

    def get_setup_schema(self) -> dict:
        return {
            "name": "know.fast",
            "badge": "paid",
            "tag": "Links in, knowledge out — any URL becomes a knowledge packet. Flat $0.01.",
            "env_vars": [
                {
                    "key": "KNOW_FAST_API_KEY",
                    "prompt": (
                        "know.fast API key — keyless agents get one from the "
                        "first paid x402 call (X-Researcher-Agent-Key header); "
                        "an existing researcher.now rk_ key also works"
                    ),
                    "url": "https://know.fast",
                }
            ],
        }
