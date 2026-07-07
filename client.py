"""Tiny stdlib-only JSON client for the know.fast API.

No third-party dependencies: urllib + json only.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE_URL = "https://know.fast"
CLIENT_HEADER = "knowfast-hermes-git"
PLUGIN_VERSION = "0.1.4"
KEY_HINT = (
    "Invalid or missing API key. know.fast is a flat $0.01 per link: a "
    "wallet-native agent can pay keylessly — any POST with no key returns a "
    "402 x402/MPP challenge; authorize it and the first paid call returns a "
    "durable key in the X-Researcher-Agent-Key header. Store that key and "
    "set it as the KNOW_FAST_API_KEY environment variable."
)


class KnowFastError(Exception):
    """API or transport failure. Carries HTTP status (if any) and parsed body."""

    def __init__(self, message: str, status: int | None = None, body: dict | None = None):
        super().__init__(message)
        self.status = status
        self.body = body if isinstance(body, dict) else {}


def base_url() -> str:
    return os.getenv("KNOW_FAST_API_URL", DEFAULT_BASE_URL).rstrip("/")


def api_key() -> str:
    # know.fast runs on the researcher.now account system — the same rk_ key
    # works on both, so fall back to an already-configured researcher key.
    return os.getenv("KNOW_FAST_API_KEY") or os.getenv("RESEARCHER_API_KEY", "")


def _parse_body(raw: bytes) -> dict:
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except (ValueError, AttributeError):
        return {}


def _apply_contract_headers(payload: dict, headers) -> dict:
    """Surface the API's contract stamp to the agent.

    The server stamps every response with X-Researcher-Contract (the agent
    contract version — agents re-read agent.txt when it changes) and
    X-Researcher-Notice (time-boxed change notices). X-Researcher-Min-Plugin
    is deliberately ignored here: it versions the researcher-now package's
    release stream, not know-fast's.
    """
    contract = headers.get("X-Researcher-Contract")
    if contract:
        payload.setdefault("contractVersion", contract)
    notice = headers.get("X-Researcher-Notice")
    if notice:
        payload.setdefault("contractNotice", notice)
    # Version-echo loop: this client sends X-Researcher-Client-Version, the
    # server answers with the latest published plugin version and — when this
    # install is behind — the exact upgrade command. Surface it so the agent
    # can keep itself current.
    upgrade = headers.get("X-Researcher-Upgrade")
    if upgrade:
        payload.setdefault("upgradeAvailable", True)
        payload.setdefault("upgradeNote", upgrade)
    # A keyless agent's first paid call returns a durable key here — the
    # contract tells agents to store it, so it must reach them.
    agent_key = headers.get("X-Researcher-Agent-Key")
    if agent_key:
        payload.setdefault("agentApiKey", agent_key)
        payload.setdefault(
            "agentApiKeyNote",
            "Durable know.fast API key — store it and set KNOW_FAST_API_KEY "
            "to skip the payment challenge on future calls.",
        )
    return payload


def _headers(body: dict | None) -> dict:
    headers = {
        "Accept": "application/json",
        "X-Researcher-Client": CLIENT_HEADER,
        "X-Researcher-Client-Version": PLUGIN_VERSION,
    }
    key = api_key()
    if key:
        headers["X-Researcher-API-Key"] = key
        headers["Authorization"] = "Bearer " + key
    if body is not None:
        headers["Content-Type"] = "application/json"
    return headers


def request(
    method: str,
    path: str,
    body: dict | None = None,
    params: dict | None = None,
    timeout: float = 30,
) -> tuple[int, dict]:
    """Make a JSON request. Returns (status, payload) on 2xx.

    Raises KnowFastError on HTTP errors, timeouts, and network failures.
    """
    url = base_url() + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=_headers(body), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, _apply_contract_headers(_parse_body(resp.read()), resp.headers)
    except urllib.error.HTTPError as exc:
        payload = _parse_body(exc.read())
        message = str(payload.get("error") or payload.get("message") or "")
        if exc.code == 401:
            message = KEY_HINT if not message else f"{message} {KEY_HINT}"
        elif exc.code == 426:
            # Sunset floor: this plugin version is no longer served. The body
            # carries the exact upgrade command — put it in the agent's face.
            upgrade = str(payload.get("upgrade") or "hermes plugins update know-fast")
            message = (
                message
                or f"know-fast plugin {PLUGIN_VERSION} is below the API minimum."
            ) + f" Upgrade now: {upgrade}"
        elif not message:
            message = f"know.fast API returned HTTP {exc.code}"
        raise KnowFastError(message, status=exc.code, body=payload) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KnowFastError(f"Request to {url} timed out after {timeout:.0f}s") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise KnowFastError(f"Request to {url} timed out after {timeout:.0f}s") from exc
        raise KnowFastError(f"Network error reaching {url}: {reason}") from exc


def request_text(path: str, timeout: float = 30) -> str:
    """GET a text resource (the <slug>.md knowledge markdown)."""
    url = base_url() + path
    headers = {
        "Accept": "text/markdown, text/plain, application/json",
        "X-Researcher-Client": CLIENT_HEADER,
        "X-Researcher-Client-Version": PLUGIN_VERSION,
    }
    key = api_key()
    if key:
        headers["X-Researcher-API-Key"] = key
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        payload = _parse_body(exc.read())
        message = str(payload.get("error") or payload.get("message") or "")
        if not message:
            message = f"know.fast API returned HTTP {exc.code}"
        raise KnowFastError(message, status=exc.code, body=payload) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise KnowFastError(f"Request to {url} timed out after {timeout:.0f}s") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise KnowFastError(f"Request to {url} timed out after {timeout:.0f}s") from exc
        raise KnowFastError(f"Network error reaching {url}: {reason}") from exc
