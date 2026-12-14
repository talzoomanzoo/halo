"""Firecrawl API contracts, bounded research, failures, and frozen replay."""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from persona import firecrawl_research as research  # noqa: E402


class FirecrawlResearchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.dict(os.environ, {"FIRECRAWL_API_KEY": "private-test-key"}))

    def config(self, **overrides):
        path = self.root / "config.json"
        path.write_text(json.dumps({"queries": ["office records"], **overrides}))
        return research.load_config(path)

    def test_config_rejects_unknown_fields_secrets_and_unbounded_inputs(self):
        for overrides in (
            {"api_key": "should-not-be-here"},
            {"search_limit": True},
            {"crawl_limit": 0},
            {"timeout_seconds": 601},
            {"max_pages": 21},
            {"queries": [" "]},
            {"queries": []},
            {"crawl_urls": ["file:///etc/passwd"]},
            {"crawl_urls": ["https://user:password@example.com/"]},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.config(**overrides)

    def test_search_requests_markdown_and_parses_v2_web_results(self):
        client = research.FirecrawlClient(30)
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(
            {
                "success": True,
                "data": {"web": [{"url": "https://example.com", "markdown": "Notes"}]},
            }
        ).encode()
        with patch.object(client.opener, "open", return_value=response) as opened:
            pages = client.search("office records", 2)
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, research.API_URL + "/search")
        self.assertEqual(request.get_header("Authorization"), "Bearer private-test-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["query"], "office records")
        self.assertEqual(payload["limit"], 2)
        self.assertEqual(payload["scrapeOptions"]["formats"], ["markdown"])
        self.assertEqual(pages[0]["markdown"], "Notes")

    def test_http_error_does_not_expose_body_or_key(self):
        client = research.FirecrawlClient(30)
        error = HTTPError(research.API_URL, 429, "private-test-key", {}, io.BytesIO(b"private-test-key"))
        with patch.object(client.opener, "open", side_effect=error), self.assertRaises(RuntimeError) as raised:
            client.search("records", 1)
        self.assertIn("429", str(raised.exception))
        self.assertNotIn("private-test-key", str(raised.exception))

    def test_crawl_waits_then_collects_same_job_pagination(self):
        client = research.FirecrawlClient(30)
        responses = [
            {"success": True, "id": "job-1"},
            {"status": "scraping", "data": []},
            {"status": "completed", "data": [{"markdown": "first"}], "next": research.API_URL + "/crawl/job-1?skip=1"},
            {"status": "completed", "data": [{"markdown": "second"}]},
        ]
        with patch.object(client, "request", side_effect=responses) as request, patch.object(research.time, "sleep"):
            pages, job = client.crawl("https://example.com", 2)
        self.assertEqual(job, "job-1")
        self.assertEqual([p["markdown"] for p in pages], ["first", "second"])
        self.assertEqual(request.call_args_list[-1].args[0], "/crawl/job-1?skip=1")
        payload = request.call_args_list[0].args[1]
        self.assertEqual(payload["limit"], 2)
        self.assertFalse(payload["allowExternalLinks"])

    def test_crawl_refuses_foreign_pagination_and_cancels(self):
        client = research.FirecrawlClient(30)
        with (
            patch.object(
                client,
                "request",
                side_effect=[
                    {"id": "job-1"},
                    {"status": "completed", "data": [], "next": "https://other.example/crawl/job-1"},
                    {"success": True},
                ],
            ) as request,
            self.assertRaisesRegex(RuntimeError, "pagination"),
        ):
            client.crawl("https://example.com", 2)
        self.assertEqual(request.call_args.kwargs["method"], "DELETE")
        self.assertEqual(request.call_args.args[0], "/crawl/job-1")

    def test_timeout_cancels_crawl(self):
        client = research.FirecrawlClient(1)
        with patch.object(client, "request", side_effect=[{"id": "job-1"}, {"success": True}]) as request:
            with patch.object(research.time, "monotonic", side_effect=[0, 2]):
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    client.crawl("https://example.com", 2)
        self.assertEqual(request.call_args.kwargs["method"], "DELETE")

    def test_research_is_bounded_deduplicated_and_reused_without_credentials(self):
        config = self.config(crawl_urls=["https://example.com"], max_chars_per_page=5, max_pages=2)
        path = self.root / "research.json"
        with (
            patch.object(
                research.FirecrawlClient,
                "search",
                return_value=[
                    {"url": "https://example.com/one", "title": "One", "markdown": "long source text"},
                ],
            ),
            patch.object(
                research.FirecrawlClient,
                "crawl",
                return_value=(
                    [
                        {"metadata": {"sourceURL": "https://example.com/one"}, "markdown": "duplicate"},
                        {"metadata": {"sourceURL": "https://example.com/two"}, "markdown": "second"},
                        {"metadata": {"sourceURL": "https://example.com/three"}, "markdown": "third"},
                    ],
                    "job-1",
                ),
            ),
        ):
            record = research.collect_research(config, path)
        self.assertEqual(len(record["pages"]), 2)
        self.assertEqual(record["pages"][0]["text"], "long ")
        self.assertTrue(record["pages"][0]["truncated"])
        self.assertEqual(record["crawl_jobs"], [{"url": "https://example.com", "id": "job-1"}])
        self.assertNotIn("private-test-key", path.read_text())
        with patch.dict(os.environ, {}, clear=True), patch.object(research, "FirecrawlClient") as client:
            self.assertEqual(research.collect_research(config, path), record)
            client.assert_not_called()
        with self.assertRaisesRegex(ValueError, "differs"):
            research.collect_research(config | {"search_limit": 1}, path)

    def test_failed_or_empty_research_does_not_save_a_bundle(self):
        config = self.config()
        path = self.root / "research.json"
        with patch.object(research.FirecrawlClient, "search", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "no usable"):
                research.collect_research(config, path)
        self.assertFalse(path.exists())
        with patch.object(research.FirecrawlClient, "search", side_effect=RuntimeError("API unavailable")):
            with self.assertRaisesRegex(RuntimeError, "API unavailable"):
                research.collect_research(config, path)
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
