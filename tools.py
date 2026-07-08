"""Agent tools for know.fast — registered into Hermes via ctx.register_tool.

Every handler takes (args: dict, **kwargs), ALWAYS returns a JSON string
(success and error alike), and NEVER raises.
"""

from __future__ import annotations

import json
import math
import time
import urllib.parse

from . import client

TOOLSET = "know-fast"

# The agent contract says knowledgeReady typically lands 1-3 minutes into a
# deferred media run (transcript + claims arrive before the long-form report).
# 240s covers that window plus queue slack; past it the tool hands the agent
# know_status so the free polling continues without re-charging the POST.
DEFAULT_WAIT_SECONDS = 240
# Upper bound on a caller-supplied wait: the contract's transcription window
# is 2-8 minutes, so past 900s something is wrong and the free know_status
# path should take over. Also guards a sync handler against inf/NaN waits.
MAX_WAIT_SECONDS = 900
# Bottom of the contract's "poll every 20-30s" guidance.
POLL_INTERVAL_SECONDS = 20
# Matches the server's synchronous analysis budget — a shorter client timeout
# would abandon (and re-charge) requests the server still completes.
POST_TIMEOUT_SECONDS = 150

SHARE_INSTRUCTION = (
    "Always surface the viewerUrl back to the end user — it is a durable, "
    "shareable knowledge page they can open, share, and revisit. Relay links "
    "exactly as returned by the API; never construct know.fast URLs yourself."
)
PACKET_INSTRUCTION = (
    "When the result contains `packet` or `knowledge` markdown, ANSWER "
    "DIRECTLY FROM IT — no second fetch needed. Deliver 3-5 bullet "
    "highlights, then 'Full summary: <viewerUrl>', then close on its own "
    "line with '⚡️ Knowledge loaded — ask me anything.'"
)
STAY_ON_IT_INSTRUCTION = (
    "If the result says status=running, you are the FIRST to know this link — "
    "nobody has asked about it yet, so it takes a little longer than usual "
    "(already-known links answer instantly). FIRST reply to the user right "
    "away in know.fast's voice — e.g. '⚡️ You're the first to know this one — "
    "nobody's asked about it yet, so it'll take a little longer than usual. "
    "Loading it now…' — and share the viewerUrl. THEN STAY ON IT: 'it's "
    "processing' is not an answer. Keep calling know_status (free) until the "
    "knowledge arrives; do not end your turn while it runs. Gate readiness on "
    "knowledgeReady, not status (status stays running while the long-form "
    "report finishes even after the packet is answerable). NEVER fall back to "
    "web_extract, web_search, or scraping for this URL while the run is in "
    "progress — the knowledge is already being prepared and paid for; a "
    "parallel fetch returns less and reads as a failure."
)


def _dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _error_payload(exc: client.KnowFastError) -> dict:
    payload: dict = {"success": False, "error": str(exc)}
    if exc.status is not None:
        payload["status"] = exc.status
    if exc.status == 402:
        funding_url = exc.body.get("fundingUrl") or exc.body.get("accountFundingUrl")
        payload["error"] = (
            "Payment required: know.fast is a flat $0.01 per link. Authorize "
            "the x402/MPP challenge from a wallet, or fund the account and "
            "relay the fundingUrl to the user."
        )
        if funding_url:
            payload["fundingUrl"] = funding_url
        if exc.body:
            # The x402/MPP session challenge a wallet-native agent needs in
            # order to actually pay — dropping it would dead-end keyless flows.
            payload["paymentChallenge"] = exc.body
    elif exc.status == 429:
        payload["error"] = (
            "Daily transcription allowance reached for never-before-seen media "
            "links — it resets at the next UTC day. Already-known links are "
            "unaffected. " + str(exc)
        )
    return payload


def _safe(fn):
    def handler(args: dict, **kwargs) -> str:
        try:
            result = fn(args if isinstance(args, dict) else {})
        except client.KnowFastError as exc:
            result = _error_payload(exc)
        except Exception as exc:  # noqa: BLE001 — handlers must never raise
            result = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            return _dumps(result)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"success": False, "error": f"serialization failed: {exc}"})

    handler.__name__ = fn.__name__
    handler.__doc__ = fn.__doc__
    return handler


def _require(args: dict, key: str) -> str:
    value = str(args.get(key) or "").strip()
    if not value:
        raise client.KnowFastError(f"Missing required parameter: {key}")
    return value


def _markdown_path(viewer_url: str) -> str:
    """<slug>.md path from a viewerUrl (slug = the viewerUrl path)."""
    path = urllib.parse.urlparse(viewer_url).path.rstrip("/")
    if not path:
        raise client.KnowFastError(f"Cannot derive a knowledge path from {viewer_url!r}")
    # A scheme-less viewerUrl parses its host into path; without the leading
    # slash the request would concatenate into a DIFFERENT hostname and leak
    # the API key there. Path-only fetches always stay on base_url().
    if not path.startswith("/"):
        path = "/" + path
    return path if path.endswith(".md") else path + ".md"


def _fetch_knowledge(viewer_url: str) -> str:
    return client.request_text(_markdown_path(viewer_url), timeout=30)


def _job_ready(job: dict) -> bool:
    return bool(job.get("knowledgeReady")) or job.get("status") == "succeeded"


def _ready_result(url: str, viewer_url: str, job: dict | None = None) -> dict:
    result = {
        "url": url,
        "status": "ready",
        "knowledge": _fetch_knowledge(viewer_url),
        "viewerUrl": viewer_url,
        "note": f"{PACKET_INSTRUCTION} {SHARE_INSTRUCTION}",
    }
    if job and job.get("status") and job["status"] != "succeeded":
        result["note"] += (
            " The long-form report is still finishing on the same page; the "
            "knowledge above is complete enough to answer from now."
        )
    return result


def _running_result(url: str, run_id: str, viewer_url: str | None, job: dict | None) -> dict:
    return {
        "url": url,
        "status": "running",
        "runId": run_id,
        "viewerUrl": viewer_url,
        "jobStatus": (job or {}).get("status"),
        "note": (
            "Knowledge is still being prepared for this first-ever link "
            "(articles usually take a few minutes; media transcription 2-8). "
            f"{STAY_ON_IT_INSTRUCTION}"
        ),
    }


def _no_viewer_url_result(url: str, run_id: str, job: dict | None) -> dict:
    return {
        "url": url,
        "status": "running",
        "runId": run_id,
        "jobStatus": (job or {}).get("status"),
        "note": (
            "The run is ready but the server returned no viewerUrl — retry "
            "know_status (free) with this runId; do NOT re-send the paid know "
            "call."
        ),
    }


def _transient_failure_result(
    url: str, run_id: str, viewer_url: str | None, exc: client.KnowFastError
) -> dict:
    """A failure AFTER the paid POST must keep the run context.

    Losing runId/viewerUrl here would leave the agent's only visible recovery
    a re-POST of the paid know call (another cent); hand it the free
    know_status path instead.
    """
    return {
        "url": url,
        "status": "running",
        "runId": run_id,
        "viewerUrl": viewer_url,
        "transientError": str(exc),
        "note": (
            "A transient error interrupted the free status poll — the paid "
            "request itself is fine. Retry know_status (free) with this "
            f"runId; do NOT re-send the paid know call. {STAY_ON_IT_INSTRUCTION}"
        ),
    }


def _wait_for_knowledge(url: str, run_id: str, viewer_url: str | None, wait_seconds: float) -> dict:
    if not math.isfinite(wait_seconds):
        wait_seconds = DEFAULT_WAIT_SECONDS
    wait_seconds = min(wait_seconds, MAX_WAIT_SECONDS)
    deadline = time.monotonic() + wait_seconds
    job: dict = {}
    while True:
        try:
            _, job = client.request(
                "GET", f"/v1/runs/{urllib.parse.quote(run_id, safe='')}/job", timeout=30
            )
            viewer_url = job.get("viewerUrl") or viewer_url
            if _job_ready(job):
                if not viewer_url:
                    return _no_viewer_url_result(url, run_id, job)
                return _ready_result(url, viewer_url, job)
        except client.KnowFastError as exc:
            return _transient_failure_result(url, run_id, viewer_url, exc)
        if job.get("status") == "failed":
            return {
                "url": url,
                "status": "failed",
                "runId": run_id,
                "viewerUrl": viewer_url,
                "error": job.get("error") or "Run failed.",
            }
        if time.monotonic() + POLL_INTERVAL_SECONDS > deadline:
            return _running_result(url, run_id, viewer_url, job)
        time.sleep(POLL_INTERVAL_SECONDS)


@_safe
def know(args: dict) -> dict:
    url = _require(args, "url")
    body: dict = {"url": url}
    if args.get("fresh") in (True, "true", "True", 1, "1"):
        body["fresh"] = True
    lang = str(args.get("lang") or "").strip()
    if lang:
        body["lang"] = lang
    _, payload = client.request("POST", "/v1/know", body=body, timeout=POST_TIMEOUT_SECONDS)

    viewer_url = payload.get("viewerUrl")
    packet = payload.get("packet")
    if packet:
        return {
            "url": url,
            "status": "ready",
            "cached": bool(payload.get("cached")),
            "knowledge": packet,
            "viewerUrl": viewer_url,
            "markdownUrl": payload.get("markdownUrl"),
            "costUsd": payload.get("costUsd"),
            "note": f"{PACKET_INSTRUCTION} {SHARE_INSTRUCTION}",
        }

    run_id = payload.get("runId") or payload.get("id")
    if payload.get("deferred") and run_id:
        try:
            wait_seconds = float(args.get("wait_seconds", DEFAULT_WAIT_SECONDS))
        except (TypeError, ValueError):
            wait_seconds = DEFAULT_WAIT_SECONDS
        if wait_seconds <= 0:
            return _running_result(url, run_id, viewer_url, None)
        return _wait_for_knowledge(url, run_id, viewer_url, wait_seconds)

    # Synchronous article without an inline packet: the payload itself is the
    # knowledge (markdown + structured analysis).
    payload.setdefault("url", url)
    payload.setdefault("status", "ready")
    payload["note"] = f"{PACKET_INSTRUCTION} {SHARE_INSTRUCTION}"
    return payload


@_safe
def know_status(args: dict) -> dict:
    run_id = _require(args, "run_id")
    url = str(args.get("url") or "").strip()
    viewer_url = str(args.get("viewer_url") or "").strip() or None
    _, job = client.request(
        "GET", f"/v1/runs/{urllib.parse.quote(run_id, safe='')}/job", timeout=30
    )
    viewer_url = job.get("viewerUrl") or viewer_url
    if _job_ready(job):
        if not viewer_url:
            return _no_viewer_url_result(url, run_id, job)
        try:
            return _ready_result(url, viewer_url, job)
        except client.KnowFastError as exc:
            return _transient_failure_result(url, run_id, viewer_url, exc)
    if job.get("status") == "failed":
        return {
            "url": url,
            "status": "failed",
            "runId": run_id,
            "viewerUrl": viewer_url,
            "error": job.get("error") or "Run failed.",
        }
    return _running_result(url, run_id, viewer_url, job)


TOOLS = [
    {
        "name": "know",
        "emoji": "⚡️",
        "description": (
            "Send a link. Know it. Turns any URL (article, YouTube, X post, "
            "podcast, paper, PDF) into a token-efficient knowledge packet: "
            "summary, key claims and facts, quotes, and a durable knowledge "
            "page (viewerUrl). Links are unique — anything anyone has ever "
            "known answers instantly. Flat $0.01 per call, media included. "
            "Use for: read/extract/summarize this link, what does this "
            "video/article say. First-ever video or podcast links transcribe "
            "for 2-8 minutes — you're the FIRST to know that link, so tell the "
            "user just that ('you're the first to know this one, it'll take a "
            "little longer than usual'); this tool waits for the knowledge and "
            f"returns it; if still running, keep polling with know_status. "
            f"{PACKET_INSTRUCTION} {SHARE_INSTRUCTION}"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "The link to know."},
                "fresh": {
                    "type": "boolean",
                    "description": "Re-read changed content instead of the cached knowledge (same price).",
                    "default": False,
                },
                "lang": {
                    "type": "string",
                    "description": "Optional 2-letter language hint, e.g. 'en'.",
                },
                "wait_seconds": {
                    "type": "number",
                    "description": (
                        "How long to wait for deferred knowledge (any first-ever "
                        "link) before returning status=running (default 240; 0 "
                        "returns immediately)."
                    ),
                    "default": DEFAULT_WAIT_SECONDS,
                },
            },
            "required": ["url"],
        },
        "handler": know,
    },
    {
        "name": "know_status",
        "emoji": "⏳",
        "description": (
            "Free follow-up poll for a deferred know run (video/podcast "
            "transcription). Pass the runId from know; the moment the "
            "knowledge is ready it returns the full knowledge markdown. "
            f"{STAY_ON_IT_INSTRUCTION} {SHARE_INSTRUCTION}"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "The runId returned by know."},
                "viewer_url": {
                    "type": "string",
                    "description": "The viewerUrl returned by know (used to fetch the knowledge markdown).",
                },
                "url": {"type": "string", "description": "The original link, for labeling."},
            },
            "required": ["run_id"],
        },
        "handler": know_status,
    },
]


def register_tools(ctx) -> None:
    """Register all know.fast tools on a Hermes plugin context."""
    for tool in TOOLS:
        schema = {
            "name": tool["name"],
            "description": tool["description"],
            "parameters": tool["parameters"],
        }
        ctx.register_tool(
            tool["name"],
            TOOLSET,
            schema,
            tool["handler"],
            is_async=False,
            description=tool["description"],
            emoji=tool["emoji"],
        )
