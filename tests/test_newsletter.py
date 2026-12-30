"""Offline tests: every external service is faked, so nothing is paid for or sent.

Run: python -m unittest discover tests
"""
import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from email import message_from_bytes, policy
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import generate_image_gemini as gemini  # noqa: E402
import render_newsletter as renderer  # noqa: E402
import research_perplexity as pplx  # noqa: E402
import send_gmail as gmail  # noqa: E402
from common import ToolError, load_brand, write_json  # noqa: E402

KEYS = {"PERPLEXITY_API_KEY": "test", "GEMINI_API_KEY": "test", "NEWSLETTER_TO": "me@example.com"}


def make_issue(folder):
    folder = Path(folder)
    write_json(folder / "research.json", {"sources": [
        {"id": 4, "title": "Sample source A & friends", "url": "https://example.com/a?x=1&y=2"},
        {"id": 9, "title": "Sample source B", "url": "https://www.example.org/b"}]})
    write_json(folder / "content.json", {
        "subject": "Sample issue: a first look", "preview_text": "Placeholder text.",
        "title": "A first look at The Aqua Panda Brief", "date": "2026-12-18",
        "intro": ["This is **placeholder text** to show the design. The real writing will be "
                  "researched for each topic, with a link beside every claim [9]."],
        "sections": [
            {"heading": "The big idea", "paragraphs": [
                "Each section opens with one clear point and explains it in plain words [4].",
                "Short paragraphs keep it easy to read on a phone, and nothing depends on "
                "the pictures loading."],
             "image": {"id": "big-idea", "prompt": "A sample", "aspect_ratio": "4:3",
                       "alt": "Placeholder where the first infographic will go",
                       "caption": "Captions can carry a source too [4]."}},
            {"heading": "Why it matters", "paragraphs": [
                "The second section connects the topic to everyday life, with <tags> & symbols "
                "shown safely."]},
            {"heading": "What to watch next", "paragraphs": [
                "The last section looks ahead and says plainly what is still uncertain [9]."]}],
        "takeaways": ["One point worth remembering.", "One thing to try.",
                      "One question still open [4]."],
        "signoff": "Stay curious, and stay hydrated. See you next time!"})
    (folder / "images").mkdir(exist_ok=True)
    Image.new("RGB", (2048, 1536), load_brand()["colors"]["panel"]).save(
        folder / "images" / "big-idea.png")
    return folder


def reply(body, status=200, content=b""):
    r = mock.Mock(status_code=status, content=content)
    r.json.return_value = body
    return r


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = make_issue(tmp.name)
        for patch in (mock.patch.dict(os.environ, KEYS), mock.patch("time.sleep"),
                      mock.patch("common.load_dotenv")):
            patch.start()
            self.addCleanup(patch.stop)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def edit(self, change):
        path = self.dir / "content.json"
        content = json.loads(path.read_text(encoding="utf-8"))
        change(content)
        write_json(path, content)


class RenderTests(Case):
    def test_output(self):
        renderer.render(self.dir)
        html = (self.dir / "newsletter.html").read_text(encoding="utf-8")
        text = (self.dir / "newsletter.txt").read_text(encoding="utf-8")
        self.assertIn("cid:big-idea", html)
        self.assertIn("&lt;tags&gt; &amp; symbols", html)
        self.assertIn('href="https://example.com/a?x=1&amp;y=2"', html)
        # Source 9 is cited first, so it becomes [1] everywhere.
        self.assertIn("beside every claim [1]", text)
        self.assertIn("1. Sample source B", text)
        self.assertIn('href="https://www.example.org/b" style="color:#17605F;font-size:12px;'
                      'text-decoration:underline;">[1]</a>', html)
        self.assertIn("email_images/big-idea.jpg",
                      (self.dir / "preview.html").read_text(encoding="utf-8"))

    def test_rejects_bad_input(self):
        cases = {
            "no matching source": lambda c: c["intro"].append("Unknown [77]."),
            "alt text": lambda c: c["sections"][0]["image"].update(alt=" "),
            "unique": lambda c: c["sections"][0]["image"].update(id="../x"),
            "missing 'title'": lambda c: c.update(title=""),
        }
        for message, change in cases.items():
            with self.subTest(message):
                make_issue(self.dir)
                self.edit(change)
                with self.assertRaisesRegex(ToolError, message):
                    renderer.render(self.dir)

    def test_missing_image(self):
        (self.dir / "images" / "big-idea.png").unlink()
        with self.assertRaisesRegex(ToolError, "Missing image"):
            renderer.render(self.dir)

    def test_contrast(self):
        def luminance(color):
            parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        c = load_brand()["colors"]
        pairs = [("text", bg) for bg in ("background", "card", "panel", "accent")]
        for fg, bg in pairs + [("link", "card"), ("link", "panel")]:
            hi, lo = sorted((luminance(c[fg]), luminance(c[bg])), reverse=True)
            self.assertGreaterEqual((hi + 0.05) / (lo + 0.05), 4.5, f"{fg} on {bg}")


class ResearchTests(Case):
    GOOD = {"status": "completed", "error": None, "usage": {"cost": {"total_cost": 0.01}},
            "output": [{"type": "search_results", "results": [
                            {"id": 1, "url": "https://example.com", "title": "T", "snippet": "s"}]},
                       {"type": "message", "content": [{"text": "Fact [web:1]. Other [2]."}]}]}

    def run_with(self, response):
        with mock.patch("requests.post", side_effect=[response]) as post:
            result = pplx.research(self.dir, "t", "", "medium", "week")
        return result, post

    def test_success(self):
        result, post = self.run_with(reply(self.GOOD))
        self.assertEqual(result["text"], "Fact [1]. Other [2].")
        self.assertEqual(result["unmatched_citations"], ["2"])
        self.assertEqual(post.call_args.kwargs["json"]["tools"][0]["filters"],
                         {"search_recency_filter": "week"})

    def test_failures(self):
        clash = json.loads(json.dumps(self.GOOD))
        clash["output"].append({"type": "search_results", "results": [
            {"id": 1, "url": "https://other.example", "title": "X", "snippet": ""}]})
        for response, message in (
                (reply({"error": {"message": "bad key"}}, 401), "bad key"),
                (reply({"status": "incomplete", "output": []}), "incomplete"),
                (reply(clash), "more than one page"),
                (requests.Timeout("slow"), "may still have been charged")):
            with self.subTest(message), self.assertRaisesRegex(ToolError, message):
                self.run_with(response)

    def test_missing_key(self):
        os.environ["PERPLEXITY_API_KEY"] = ""
        with mock.patch("requests.post") as post, self.assertRaisesRegex(ToolError, "not set"):
            pplx.research(self.dir, "t", "", "medium", None)
        post.assert_not_called()


class GeminiTests(Case):
    def setUp(self):
        super().setUp()
        self.png = self.dir / "images" / "big-idea.png"
        self.png.unlink()

    @staticmethod
    def picture(color):
        buffer = io.BytesIO()
        Image.new("RGB", (8, 6), color).save(buffer, "PNG")
        return base64.b64encode(buffer.getvalue()).decode()

    def success(self):
        # A draft image inside a thought step, then the final image.
        return {"id": "I1", "status": "completed", "steps": [
            {"type": "thought", "summary": [{"type": "image", "data": self.picture("blue")}]},
            {"type": "model_output", "content": [
                {"type": "image", "mime_type": "image/png", "data": self.picture("red")}]}]}

    def run_with(self, *replies, **kwargs):
        with mock.patch("requests.post", side_effect=replies) as post:
            try:
                gemini.generate(self.dir, **kwargs)
            finally:
                self.calls = post.call_args_list

    def state(self):
        return json.loads((self.dir / "images" / "tasks.json").read_text())["big-idea"]["state"]

    def test_success_then_skip(self):
        self.run_with(reply(self.success()))
        with Image.open(self.png) as saved:
            self.assertEqual(saved.getpixel((0, 0)), (255, 0, 0))
        sent = self.calls[0].kwargs
        self.assertEqual(sent["headers"]["x-goog-api-key"], "test")
        body = sent["json"]
        self.assertEqual(body["model"], "gemini-nano-banana-3")
        self.assertEqual(body["response_format"]["image_size"], "2K")
        self.assertEqual(body["response_format"]["aspect_ratio"], "4:3")
        self.assertEqual(body["input"][1]["type"], "image")
        self.assertIn("red panda", body["input"][0]["text"])
        self.assertEqual(self.state(), "done")
        self.run_with()
        self.assertEqual(self.calls, [])

    def test_http_error(self):
        error = reply({"error": {"code": 403, "message": "Billing required",
                                 "status": "PERMISSION_DENIED"}}, 403)
        with self.assertRaisesRegex(ToolError, "Billing required.*billing is set up"):
            self.run_with(error)
        self.assertEqual(self.state(), "rejected")

    def test_refusal_without_image(self):
        refusal = {"status": "completed", "steps": [{"type": "model_output", "content": [
            {"type": "text", "text": "I can't make that."}]}]}
        with self.assertRaisesRegex(ToolError, "can't make that"):
            self.run_with(reply(refusal))
        self.assertEqual(self.state(), "failed")
        self.assertFalse(self.png.exists())

    def test_lost_connection_is_not_repeated(self):
        with self.assertRaisesRegex(ToolError, "may have been charged"):
            self.run_with(requests.Timeout("slow"))
        with self.assertRaisesRegex(ToolError, "interrupted"):
            self.run_with()
        self.run_with(reply(self.success()), only="big-idea", force=True)
        self.assertTrue(self.png.exists())

    def test_image_limit(self):
        def four_images(content):
            for i in range(4):
                content["sections"].append({"heading": f"H{i}", "paragraphs": ["p"], "image": {
                    "id": f"x{i}", "prompt": "p", "alt": "a"}})
        self.edit(four_images)
        with self.assertRaisesRegex(ToolError, "limit is 3"):
            self.run_with()
        self.assertEqual(self.calls, [])

    def test_missing_key(self):
        os.environ["GEMINI_API_KEY"] = ""
        with self.assertRaisesRegex(ToolError, "not set"):
            self.run_with()
        self.assertEqual(self.calls, [])


class GmailTests(Case):
    def setUp(self):
        super().setUp()
        renderer.render(self.dir)
        self.service = mock.MagicMock()
        self.execute = self.service.users().messages().send().execute
        self.execute.return_value = {"id": "M1"}
        patch = mock.patch("send_gmail.gmail_service", return_value=self.service)
        self.signin = patch.start()
        self.addCleanup(patch.stop)

    def test_dry_run_sends_nothing(self):
        self.assertIsNone(gmail.send(self.dir))
        self.signin.assert_not_called()
        self.assertFalse((self.dir / "sent.json").exists())

    def test_sends_once(self):
        self.assertEqual(gmail.send(self.dir, True), "M1")
        with self.assertRaisesRegex(ToolError, "Not sending it again"):
            gmail.send(self.dir, True)
        self.execute.assert_called_once()

    def test_message_structure(self):
        message = message_from_bytes(gmail.build_message(self.dir, "me@example.com").as_bytes(),
                                     policy=policy.default)
        cids = {p["Content-ID"] for p in message.walk() if p.get_content_maintype() == "image"}
        self.assertEqual(cids, {"<logo>", "<big-idea>"})
        self.assertIn("The Aqua Panda Brief", message["From"])
        self.assertIsNotNone(message.get_body(("plain",)))

    def test_lost_connection_blocks_resend(self):
        self.execute.side_effect = ConnectionError("gone")
        with self.assertRaisesRegex(ToolError, "Check your inbox"):
            gmail.send(self.dir, True)
        with self.assertRaisesRegex(ToolError, "unconfirmed"):
            gmail.send(self.dir, True)

    def test_refusal_can_be_retried(self):
        from googleapiclient.errors import HttpError
        self.execute.side_effect = HttpError(SimpleNamespace(status=403, reason="no"), b"{}")
        with self.assertRaisesRegex(ToolError, "refused"):
            gmail.send(self.dir, True)
        self.assertFalse((self.dir / "sent.json").exists())

    def test_stale_preview(self):
        later = (self.dir / "email.json").stat().st_mtime + 10
        os.utime(self.dir / "content.json", (later, later))
        with self.assertRaisesRegex(ToolError, "changed after the preview"):
            gmail.send(self.dir, True)

    def test_missing_recipient(self):
        os.environ["NEWSLETTER_TO"] = ""
        with self.assertRaisesRegex(ToolError, "not set"):
            gmail.send(self.dir, True)


if __name__ == "__main__":
    unittest.main()
