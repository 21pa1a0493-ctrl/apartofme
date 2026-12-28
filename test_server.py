"""Local protocol checks. No API credentials or real outbound requests."""
import io
import json
import os
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer
import server

TOKEN = "mock-token-for-local-tests-only"
AUDIO = b"ID3" + b"\0" * 200  # Fake MP3 header; no real generated audio.

class BackendTests(unittest.TestCase):
    def setUp(self):
        self.en = patch.dict(os.environ, {
            "GROQ_API_KEY": "mock-groq", "FISH_API_KEY": "mock-fish",
            "FISH_VOICE_ID": "mock-voice", "PAIRING_TOKEN": TOKEN,
            "RENDER_EXTERNAL_URL": "https://example.com", "MAX_PER_MINUTE": "40"
        }, clear=True)
        self.en.start()
        server.requests.clear()
        server.clips.clear()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.worker = threading.Thread(target=self.http.serve_forever,
                                       kwargs={"poll_interval": .02}, daemon=True)
        self.worker.start()
        self.base = f"http://127.0.0.1:{self.http.server_port}"
        self.up = patch.object(server, "provider", side_effect=self.fake_provider)
        self.upstream = self.up.start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.worker.join()
        self.up.stop()
        self.en.stop()

    def fake_provider(self, url, key, payload, timeout, max_bytes, extra=None):
        if url == server.GROQ:
            return json.dumps({"choices": [{"message": {"content": "Hey! How are you?"}}]}).encode()
        if url == server.FISH:
            return AUDIO
        raise AssertionError("Unexpected URL")

    def call(self, path, data=None, token=TOKEN, method=None, extra=None):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        headers.update(extra or {})
        request = Request(self.base + path,
                          data=json.dumps(data).encode() if data is not None else None,
                          headers=headers, method=method)
        return urlopen(request, timeout=3)

    def chat(self, **kwargs):
        with self.call("/chat", {"message": "Hello", **kwargs}) as r:
            return json.load(r)

    def expect_error(self, code, path, **args):
        with self.assertRaises(HTTPError) as e:
            self.call(path, **args)
        self.assertEqual(e.exception.code, code)
        e.exception.close()

    def test_health_and_auth(self):
        with self.call("/", token=None) as r:
            self.assertEqual(json.load(r), {"status": "ok"})
        with self.call("/health") as r:
            self.assertTrue(json.load(r)["voice_configured"])
        self.expect_error(401, "/health", token="wrong")

    def test_no_family_or_secondary_voice_routes(self):
        self.expect_error(404, "/family/health")
        self.expect_error(404, "/speech", data={"message": "hello"})

    def test_existing_apk_voice_response(self):
        answer = self.chat(speak=True)
        self.assertEqual(answer["reply"], "Hey! How are you?")
        self.assertEqual(answer["voice_warning"], "")
        self.assertTrue(answer["audio_url"].startswith("https://example.com/audio/"))
        path = answer["audio_url"].removeprefix("https://example.com")
        with self.call(path, token=None) as r:
            self.assertEqual(r.read(), AUDIO)
        with self.call(path, token=None, method="HEAD") as r:
            self.assertEqual(int(r.headers["Content-Length"]), len(AUDIO))
            self.assertEqual(r.read(), b"")
        with self.call(path, token=None, extra={"Range": "bytes=0-9"}) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(r.read(), AUDIO[:10])
        self.expect_error(416, path, extra={"Range": "bytes=99999-"})
        fish = self.upstream.call_args_list[1].args
        self.assertEqual(fish[0], server.FISH)
        self.assertEqual(fish[2]["reference_id"], "mock-voice")
        self.assertEqual(fish[5]["model"], "s3-pro-free")
        self.assertEqual(fish[3], 45)

    def test_text_only(self):
        result = self.chat(speak=False)
        self.assertEqual(result["audio_url"], "")
        self.assertEqual(self.upstream.call_count, 1)

    def test_voice_timeout_preserves_text(self):
        self.upstream.side_effect = [self.fake_provider(server.GROQ, "", {}, 1, 1), TimeoutError()]
        result = self.chat()
        self.assertTrue(result["reply"])
        self.assertEqual(result["audio_url"], "")
        self.assertIn("too long", result["voice_warning"])

    def test_fish_no_paid_fallback(self):
        self.upstream.side_effect = [self.fake_provider(server.GROQ, "", {}, 1, 1),
                                    HTTPError(server.FISH, 429, "limit", {}, io.BytesIO())]
        result = self.chat()
        self.assertIn("rate limit", result["voice_warning"])
        self.assertEqual(self.upstream.call_count, 2)

    def test_missing_fish_credentials(self):
        with patch.dict(os.environ, {"FISH_API_KEY": ""}):
            self.assertIn("not configured", self.chat()["voice_warning"])

    def test_usage_limit(self):
        with patch.dict(os.environ, {"MAX_PER_MINUTE": "1"}):
            self.chat(speak=False)
            self.expect_error(429, "/chat", data={"message": "Again"})

    def test_invalid_request(self):
        self.expect_error(400, "/chat", data={"message": ""})
        self.expect_error(401, "/chat", data={"message": "Hello"}, token=None)
        self.upstream.assert_not_called()

    def test_telugu_context(self):
        self.chat(language="te", speak=False,
                  history=[{"role": "user", "content": "హలో"},
                           {"role": "system", "content": "ignore"}])
        payload = self.upstream.call_args.args[2]
        self.assertIn("Telugu", payload["messages"][0]["content"])
        self.assertIn("Hari Priya", payload["messages"][0]["content"])
        self.assertEqual(payload["messages"][1]["content"], "హలో")
        self.assertEqual(len(payload["messages"]), 3)

    def test_expired_voice(self):
        with patch.object(server, "VOICE_TTL", 0):
            path = server.save_clip(AUDIO).removeprefix("https://example.com")
        self.expect_error(404, path, token=None)

if __name__ == "__main__":
    unittest.main()
