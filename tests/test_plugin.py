"""Tests for the know-fast Hermes plugin. Stdlib unittest only, no network.

The plugin package is loaded by tests/conftest.py the same way Hermes'
PluginManager loads a directory plugin, then aliased as ``know_fast``.
"""

import json
import os
import unittest
from unittest import mock

import know_fast  # noqa: E402
from know_fast import client, tools  # noqa: E402
from know_fast.provider import KnowFastProvider  # noqa: E402

CACHED_PAYLOAD = {
    "cached": True,
    "packet": "# Example\n\nSummary and claims.",
    "viewerUrl": "https://know.fast/abc123def456",
    "markdownUrl": "https://know.fast/abc123def456.md",
    "costUsd": 0.01,
    "runId": "run-known-1",
}

DEFERRED_PAYLOAD = {
    "deferred": True,
    "runId": "run-media-1",
    "viewerUrl": "https://know.fast/deadbeef1234",
}

SYNC_ARTICLE_PAYLOAD = {
    "url": "https://example.com/a",
    "kind": "article",
    "title": "Example Article",
    "markdown": "# Example\n\nBody text.",
    "analysis": {"claims": [{"text": "X is true"}]},
    "costUsd": 0.01,
    "runId": "run-analyze-1",
    "viewerUrl": "https://know.fast/abc123def456",
}


def loads(result):
    """Every handler must return a valid JSON string."""
    assert isinstance(result, str), f"handler returned {type(result)}, not str"
    return json.loads(result)


class KnowToolTest(unittest.TestCase):
    def test_cached_packet_answers_directly(self):
        with mock.patch.object(client, "request", return_value=(200, dict(CACHED_PAYLOAD))) as req:
            payload = loads(tools.know({"url": "https://example.com/a"}))
        self.assertEqual(payload["status"], "ready")
        self.assertTrue(payload["cached"])
        self.assertEqual(payload["knowledge"], CACHED_PAYLOAD["packet"])
        self.assertEqual(payload["viewerUrl"], CACHED_PAYLOAD["viewerUrl"])
        self.assertIn("viewerUrl", payload["note"])
        req.assert_called_once_with(
            "POST", "/v1/know", body={"url": "https://example.com/a"}, timeout=150
        )

    def test_fresh_and_lang_forwarded(self):
        with mock.patch.object(client, "request", return_value=(200, dict(CACHED_PAYLOAD))) as req:
            loads(tools.know({"url": "https://example.com/a", "fresh": True, "lang": "en"}))
        self.assertEqual(
            req.call_args.kwargs["body"],
            {"url": "https://example.com/a", "fresh": True, "lang": "en"},
        )

    def test_sync_article_without_packet_returns_payload(self):
        with mock.patch.object(client, "request", return_value=(200, dict(SYNC_ARTICLE_PAYLOAD))):
            payload = loads(tools.know({"url": "https://example.com/a"}))
        self.assertEqual(payload["title"], "Example Article")
        self.assertEqual(payload["markdown"], SYNC_ARTICLE_PAYLOAD["markdown"])
        self.assertIn("viewerUrl", payload["note"])

    def test_deferred_polls_until_knowledge_ready(self):
        calls = []

        def fake_request(method, path, body=None, params=None, timeout=30):
            calls.append((method, path))
            if path == "/v1/know":
                return 200, dict(DEFERRED_PAYLOAD)
            if path == "/v1/runs/run-media-1/job":
                if len([c for c in calls if c[1].endswith("/job")]) < 2:
                    return 200, {"status": "running"}
                return 200, {"knowledgeReady": True, "status": "running"}
            raise AssertionError(f"unexpected request {method} {path}")

        with (
            mock.patch.object(client, "request", side_effect=fake_request),
            mock.patch.object(client, "request_text", return_value="# Knowledge") as text,
            mock.patch.object(tools.time, "sleep") as sleep,
        ):
            payload = loads(tools.know({"url": "https://youtu.be/x"}))
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["knowledge"], "# Knowledge")
        self.assertEqual(payload["viewerUrl"], DEFERRED_PAYLOAD["viewerUrl"])
        text.assert_called_once_with("/deadbeef1234.md", timeout=30)
        sleep.assert_called_with(tools.POLL_INTERVAL_SECONDS)

    def test_deferred_wait_zero_returns_running(self):
        with mock.patch.object(client, "request", return_value=(200, dict(DEFERRED_PAYLOAD))):
            payload = loads(tools.know({"url": "https://youtu.be/x", "wait_seconds": 0}))
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["runId"], "run-media-1")
        self.assertIn("know_status", payload["note"])

    def test_deferred_timeout_returns_running(self):
        def fake_request(method, path, body=None, params=None, timeout=30):
            if path == "/v1/know":
                return 200, dict(DEFERRED_PAYLOAD)
            return 200, {"status": "running"}

        clock = iter(range(0, 100000, 30))
        with (
            mock.patch.object(client, "request", side_effect=fake_request),
            mock.patch.object(tools.time, "sleep"),
            mock.patch.object(tools.time, "monotonic", side_effect=lambda: next(clock)),
        ):
            payload = loads(tools.know({"url": "https://youtu.be/x", "wait_seconds": 60}))
        self.assertEqual(payload["status"], "running")
        self.assertIn("know_status", payload["note"])

    def test_deferred_failed_run(self):
        def fake_request(method, path, body=None, params=None, timeout=30):
            if path == "/v1/know":
                return 200, dict(DEFERRED_PAYLOAD)
            return 200, {"status": "failed", "error": "transcription failed"}

        with mock.patch.object(client, "request", side_effect=fake_request):
            payload = loads(tools.know({"url": "https://youtu.be/x"}))
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"], "transcription failed")

    def test_deferred_nan_and_inf_wait_are_bounded(self):
        # NaN passes a `<= 0` guard and inf never reaches a deadline — both
        # must be normalized so a sync handler cannot loop forever.
        def fake_request(method, path, body=None, params=None, timeout=30):
            if path == "/v1/know":
                return 200, dict(DEFERRED_PAYLOAD)
            return 200, {"status": "running"}

        for bad_wait in ("nan", "inf"):
            clock = iter(range(0, 100000, 30))
            with (
                mock.patch.object(client, "request", side_effect=fake_request),
                mock.patch.object(tools.time, "sleep"),
                mock.patch.object(tools.time, "monotonic", side_effect=lambda: next(clock)),
            ):
                payload = loads(
                    tools.know({"url": "https://youtu.be/x", "wait_seconds": float(bad_wait)})
                )
            self.assertEqual(payload["status"], "running", bad_wait)

    def test_mid_poll_failure_keeps_run_context(self):
        # A transient poll failure AFTER the paid POST must hand back
        # runId/viewerUrl + the free know_status path, never a bare error
        # whose only recovery is re-paying.
        def fake_request(method, path, body=None, params=None, timeout=30):
            if path == "/v1/know":
                return 200, dict(DEFERRED_PAYLOAD)
            raise client.KnowFastError("connection reset")

        with mock.patch.object(client, "request", side_effect=fake_request):
            payload = loads(tools.know({"url": "https://youtu.be/x"}))
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["runId"], "run-media-1")
        self.assertEqual(payload["viewerUrl"], DEFERRED_PAYLOAD["viewerUrl"])
        self.assertIn("know_status", payload["note"])
        self.assertIn("do NOT re-send", payload["note"])

    def test_knowledge_fetch_failure_keeps_run_context(self):
        def fake_request(method, path, body=None, params=None, timeout=30):
            if path == "/v1/know":
                return 200, dict(DEFERRED_PAYLOAD)
            return 200, {"knowledgeReady": True, "status": "running"}

        with (
            mock.patch.object(client, "request", side_effect=fake_request),
            mock.patch.object(
                client, "request_text", side_effect=client.KnowFastError("edge 503")
            ),
        ):
            payload = loads(tools.know({"url": "https://youtu.be/x"}))
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["runId"], "run-media-1")
        self.assertIn("know_status", payload["note"])

    def test_markdown_path_forces_leading_slash(self):
        # A scheme-less viewerUrl must not concatenate into a different host.
        self.assertEqual(tools._markdown_path("know.fast/deadbeef"), "/know.fast/deadbeef.md")
        self.assertEqual(tools._markdown_path("https://know.fast/abc"), "/abc.md")

    def test_missing_url_returns_json_error(self):
        payload = loads(tools.know({}))
        self.assertFalse(payload["success"])
        self.assertIn("url", payload["error"])

    def test_402_surfaces_cent_pricing_and_funding_url(self):
        err = client.KnowFastError(
            "payment required", status=402, body={"fundingUrl": "https://know.fast/fund/abc"}
        )
        with mock.patch.object(client, "request", side_effect=err):
            payload = loads(tools.know({"url": "https://example.com"}))
        self.assertFalse(payload["success"])
        self.assertEqual(payload["status"], 402)
        self.assertIn("$0.01", payload["error"])
        self.assertEqual(payload["fundingUrl"], "https://know.fast/fund/abc")
        self.assertEqual(
            payload["paymentChallenge"], {"fundingUrl": "https://know.fast/fund/abc"}
        )

    def test_429_explains_daily_allowance(self):
        err = client.KnowFastError("allowance", status=429, body={})
        with mock.patch.object(client, "request", side_effect=err):
            payload = loads(tools.know({"url": "https://youtu.be/new"}))
        self.assertFalse(payload["success"])
        self.assertIn("allowance", payload["error"].lower())
        self.assertIn("UTC", payload["error"])

    def test_unexpected_exception_returns_json(self):
        with mock.patch.object(client, "request", side_effect=RuntimeError("boom")):
            payload = loads(tools.know({"url": "https://example.com"}))
        self.assertFalse(payload["success"])
        self.assertIn("boom", payload["error"])

    def test_handlers_accept_kwargs_and_non_dict_args(self):
        payload = loads(tools.know(None, extra=1, agent=object()))
        self.assertFalse(payload["success"])


class KnowStatusTest(unittest.TestCase):
    def test_ready_fetches_knowledge(self):
        with (
            mock.patch.object(
                client,
                "request",
                return_value=(200, {"knowledgeReady": True, "status": "running"}),
            ),
            mock.patch.object(client, "request_text", return_value="# Knowledge") as text,
        ):
            payload = loads(
                tools.know_status(
                    {"run_id": "run-media-1", "viewer_url": "https://know.fast/deadbeef1234"}
                )
            )
        self.assertEqual(payload["status"], "ready")
        self.assertEqual(payload["knowledge"], "# Knowledge")
        text.assert_called_once_with("/deadbeef1234.md", timeout=30)

    def test_running_instructs_stay_on_it(self):
        with mock.patch.object(client, "request", return_value=(200, {"status": "running"})):
            payload = loads(tools.know_status({"run_id": "run-media-1"}))
        self.assertEqual(payload["status"], "running")
        self.assertIn("know_status", payload["note"])

    def test_running_note_forbids_scrape_fallback(self):
        # Regression (Hermes 2026-07-08): the agent answered a running result
        # by re-fetching the URL through web_extract, then gave up.
        with mock.patch.object(client, "request", return_value=(200, {"status": "running"})):
            payload = loads(tools.know_status({"run_id": "run-media-1"}))
        self.assertIn("web_extract", payload["note"])
        self.assertIn("web_search", payload["note"])

    def test_missing_run_id(self):
        payload = loads(tools.know_status({}))
        self.assertFalse(payload["success"])
        self.assertIn("run_id", payload["error"])

    def test_ready_without_viewer_url_stays_structured(self):
        with mock.patch.object(
            client, "request", return_value=(200, {"knowledgeReady": True})
        ):
            payload = loads(tools.know_status({"run_id": "run-media-1"}))
        self.assertEqual(payload["status"], "running")
        self.assertEqual(payload["runId"], "run-media-1")
        self.assertIn("know_status", payload["note"])


class ProviderTest(unittest.TestCase):
    def test_identity_and_capabilities(self):
        p = KnowFastProvider()
        self.assertEqual(p.name, "know-fast")
        self.assertEqual(p.display_name, "⚡️ know.fast")
        self.assertFalse(p.supports_search())
        self.assertTrue(p.supports_extract())

    def test_is_available_accepts_either_key(self):
        p = KnowFastProvider()
        with mock.patch.dict(os.environ, {"KNOW_FAST_API_KEY": "rk_test"}, clear=True):
            self.assertTrue(p.is_available())
        with mock.patch.dict(os.environ, {"RESEARCHER_API_KEY": "rk_test"}, clear=True):
            self.assertTrue(p.is_available())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(p.is_available())

    def test_setup_schema(self):
        schema = KnowFastProvider().get_setup_schema()
        self.assertEqual(schema["name"], "know.fast")
        self.assertEqual(schema["badge"], "paid")
        self.assertEqual(schema["env_vars"][0]["key"], "KNOW_FAST_API_KEY")

    def test_extract_does_not_block_on_deferred_media(self):
        # The provider loop is sequential — it must not inherit the tool's
        # media wait per URL. Deferred returns immediately with run context.
        p = KnowFastProvider()
        with mock.patch.dict(os.environ, {"KNOW_FAST_API_KEY": "rk_test"}):
            with (
                mock.patch.object(client, "request", return_value=(200, dict(DEFERRED_PAYLOAD))),
                mock.patch.object(tools.time, "sleep") as sleep,
            ):
                results = p.extract(["https://youtu.be/x"])
        sleep.assert_not_called()
        self.assertEqual(results[0]["metadata"]["runId"], "run-media-1")
        self.assertEqual(results[0]["metadata"]["viewerUrl"], DEFERRED_PAYLOAD["viewerUrl"])

    def test_extract_deferred_is_a_wait_state_not_a_dead_url(self):
        # Regression (Hermes 2026-07-08): a deferred first-ever link returned
        # empty content with no error — indistinguishable from a failed
        # scrape, so the calling agent fell back to web_search instead of
        # polling know_status.
        p = KnowFastProvider()
        with mock.patch.dict(os.environ, {"KNOW_FAST_API_KEY": "rk_test"}):
            with (
                mock.patch.object(client, "request", return_value=(200, dict(DEFERRED_PAYLOAD))),
                mock.patch.object(tools.time, "sleep"),
            ):
                entry = p.extract(["https://youtu.be/x"])[0]
        self.assertEqual(entry["content"], "")
        self.assertIn("NOT a dead URL", entry["error"])
        self.assertIn("know_status", entry["error"])
        self.assertIn(DEFERRED_PAYLOAD["runId"], entry["error"])

    def test_extract_maps_packet_to_content(self):
        p = KnowFastProvider()
        with mock.patch.dict(os.environ, {"KNOW_FAST_API_KEY": "rk_test"}):
            with mock.patch.object(client, "request", return_value=(200, dict(CACHED_PAYLOAD))):
                results = p.extract(["https://example.com/a"])
        entry = results[0]
        self.assertEqual(entry["content"], CACHED_PAYLOAD["packet"])
        self.assertEqual(entry["raw_content"], CACHED_PAYLOAD["packet"])
        self.assertEqual(entry["metadata"]["viewerUrl"], CACHED_PAYLOAD["viewerUrl"])
        self.assertEqual(entry["metadata"]["costUsd"], 0.01)
        self.assertNotIn("error", entry)

    def test_extract_per_url_errors(self):
        p = KnowFastProvider()

        def fake_request(method, path, body=None, **kw):
            if body and body.get("url") == "https://bad.example":
                raise client.KnowFastError("could not fetch", status=422)
            return 200, dict(CACHED_PAYLOAD)

        with mock.patch.dict(os.environ, {"KNOW_FAST_API_KEY": "rk_test"}):
            with mock.patch.object(client, "request", side_effect=fake_request):
                results = p.extract(["https://bad.example", "https://example.com/a"])
        self.assertEqual(results[0]["error"], "could not fetch")
        self.assertEqual(results[0]["content"], "")
        self.assertNotIn("error", results[1])

    def test_extract_without_key_returns_failure_dict(self):
        p = KnowFastProvider()
        with mock.patch.dict(os.environ, {}, clear=True):
            result = p.extract(["https://example.com"])
        self.assertEqual(result["success"], False)
        self.assertIn("KNOW_FAST_API_KEY", result["error"])


class ClientTest(unittest.TestCase):
    def test_key_fallback_to_researcher(self):
        with mock.patch.dict(os.environ, {"RESEARCHER_API_KEY": "rk_r"}, clear=True):
            self.assertEqual(client.api_key(), "rk_r")
        with mock.patch.dict(
            os.environ, {"RESEARCHER_API_KEY": "rk_r", "KNOW_FAST_API_KEY": "rk_k"}, clear=True
        ):
            self.assertEqual(client.api_key(), "rk_k")

    def test_base_url_override(self):
        with mock.patch.dict(os.environ, {"KNOW_FAST_API_URL": "http://localhost:4100/"}, clear=True):
            self.assertEqual(client.base_url(), "http://localhost:4100")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(client.base_url(), "https://know.fast")


class RegisterTest(unittest.TestCase):
    def test_register_without_hermes_logs_and_returns(self):
        ctx = mock.Mock()
        with mock.patch("know_fast.provider.HERMES_AVAILABLE", False):
            with self.assertLogs("know_fast", level="WARNING"):
                know_fast.register(ctx)
        ctx.register_web_search_provider.assert_not_called()
        ctx.register_tool.assert_not_called()

    def test_register_with_hermes_registers_provider_and_tools(self):
        ctx = mock.Mock()
        with mock.patch("know_fast.provider.HERMES_AVAILABLE", True):
            know_fast.register(ctx)
        ctx.register_web_search_provider.assert_called_once()
        provider = ctx.register_web_search_provider.call_args.args[0]
        self.assertIsInstance(provider, KnowFastProvider)
        names = [c.args[0] for c in ctx.register_tool.call_args_list]
        self.assertEqual(names, ["know", "know_status"])
        for call in ctx.register_tool.call_args_list:
            name, toolset, schema, handler = call.args
            self.assertEqual(toolset, "know-fast")
            self.assertEqual(schema["name"], name)
            self.assertEqual(schema["parameters"]["type"], "object")
            self.assertTrue(callable(handler))
            self.assertFalse(call.kwargs["is_async"])
            self.assertIn("viewerUrl", call.kwargs["description"])
            self.assertTrue(call.kwargs["emoji"])


if __name__ == "__main__":
    unittest.main()
