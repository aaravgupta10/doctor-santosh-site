import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import ai_generator as ai
import publish


class EmptyQueueTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, GEMINI_API_KEY="test"))
        self.enterContext(patch.object(publish, "ROOT_DIR", str(root)))
        self.enterContext(patch.object(ai, "ROOT_DIR", str(root)))
        for attr in ("BLOG_HTML_FILE", "SITEMAP_FILE"):
            src = Path(getattr(publish, attr))
            self.enterContext(patch.object(publish, attr, shutil.copy(src, root)))
        queue = root / "topics.json"
        queue.write_text(json.dumps([dict(t, published=True) for t in ai.CLINICAL_VAULT_TOPICS]))
        for module in (ai, publish):
            self.enterContext(patch.object(module, "TOPICS_FILE", queue))

    @patch("urllib.request.urlopen")
    def test_primary_model_cannot_overwrite_blog_index(self, request):
        topic = dict(ai.CLINICAL_VAULT_TOPICS[0], slug="blog")
        self.assertFalse(ai.validate_topic_schema(topic))
        topic["slug"] = "new-post"
        parts = [{"text": json.dumps(topic)}]
        request.return_value = io.BytesIO(json.dumps({"candidates": [{"content": {"parts": parts}}]}).encode())
        self.assertEqual(ai.generate_with_gemini("test")["slug"], "new-post")
        req = request.call_args.args[0]
        self.assertTrue(req.full_url.endswith("/gemini-3.5-flash-lite:generateContent"))
        self.assertEqual(req.get_header("X-goog-api-key"), "test")

    @patch("urllib.request.urlopen")
    def test_recover_from_missing_model(self, request):
        def respond(req, timeout):
            if "/gemini-3.1-flash-lite:" not in req.full_url:
                raise HTTPError(req.full_url, 404, "Not Found", {}, None)
            slug = f"test-post-{request.call_count}"
            topic = dict(ai.CLINICAL_VAULT_TOPICS[0], slug=slug, title=slug)
            parts = [{"text": json.dumps(topic)}]
            return io.BytesIO(json.dumps({"candidates": [{"content": {"parts": parts}}]}).encode())

        request.side_effect = respond
        self.assertTrue(publish.publish("2026-12-18"))
        first, second, third = publish.load_topics()[-3:]
        self.assertEqual(first["published_date"], "2026-12-18")
        self.assertFalse(second["published"] or third["published"])
        page = first["slug"] + ".html"
        self.assertTrue((Path(publish.ROOT_DIR) / page).is_file())
        for path in (publish.BLOG_HTML_FILE, publish.SITEMAP_FILE):
            self.assertIn(page, Path(path).read_text(encoding="utf-8"))

    @patch("urllib.request.urlopen")
    def test_all_models_missing(self, request):
        request.side_effect = HTTPError("test", 404, "Not Found", {}, None)
        before = publish.load_topics()
        self.assertFalse(publish.publish("2026-12-18"))
        self.assertEqual(before, publish.load_topics())
        self.assertEqual(request.call_count, 2)
