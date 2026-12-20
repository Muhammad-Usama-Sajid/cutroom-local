"""The platforms without the network: PKCE, the OAuth sign-in through a fake authorization server on 127.0.0.1 (a
"browser" thread follows the redirect to the extension's loopback listener; the token exchange goes through the real
Transport to that server), token refresh and a revoked token, YouTube's resumable upload with a cut chunk resumed
from the session's Range, a stored session resumed, the quota refusal, TikTok's chunked direct post with status
polling and its privacy rule, the folder package, the Transport's retries and its 308 answer, sign-out.

Only 127.0.0.1 with ports the system picks is used; the FakeTransport records pauses instead of waiting.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import importlib.util
import json
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def load_module(name: str):
    full = f"cutroom_extension_publishing.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


platforms = load_module("platforms")
PublishError = platforms.PublishError
Response = platforms.Response
KIB = 1024
MIB = 1024 * KIB


class FakeSecrets:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name, "")

    def set(self, name, value):
        if value:
            self.values[name] = value
        else:
            self.values.pop(name, None)

    def names(self):
        return sorted(self.values)


class FakeSettings(dict):
    def set(self, key, value):
        self[key] = json.loads(json.dumps(value))  # Saved as JSON, as the app's settings are.


class PlatformAPI:
    """The part of the api the platforms use: secrets, settings, open_url (a 'browser' that follows redirects)."""

    def __init__(self, root: Path):
        self.data_dir = root / "extensions-data" / "publishing"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.secrets = FakeSecrets()
        self.settings = FakeSettings()
        self.opened: list[str] = []
        self.pages: list[str] = []
        self.log = logging.getLogger("test.publishing")

    def open_url(self, url):
        self.opened.append(url)

        def browse():
            try:
                with urllib.request.urlopen(url, timeout=10) as answer:  # noqa: S310 - 127.0.0.1 only
                    self.pages.append(answer.read().decode("utf-8", "replace"))
            except OSError as error:
                self.pages.append(f"error: {error}")
        threading.Thread(target=browse, daemon=True).start()


class AuthServer:
    """A fake authorization server on 127.0.0.1: /auth redirects the browser to the redirect_uri with a code (or
    with ``answer`` overrides: a wrong state, an error); /token checks the PKCE verifier against the challenge and
    answers tokens; /youtube/v3/channels and the TikTok user endpoints answer the accounts."""

    def __init__(self, challenge_encoding="base64url"):
        self.encoding = challenge_encoding
        self.requests: list[tuple] = []
        self.auth_query: dict = {}
        self.token_forms: list[dict] = []
        self.answer: dict = {}
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _reply(self, status, body=b"", headers=None):
                data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                server.requests.append(("GET", parsed.path, query, dict(self.headers)))
                if parsed.path == "/auth":
                    server.auth_query = query
                    answer = {"code": "THE-CODE", "state": query.get("state", "")}
                    answer.update(server.answer)
                    answer = {k: v for k, v in answer.items() if v is not None}
                    target = f"{query['redirect_uri']}?{urllib.parse.urlencode(answer)}"
                    self._reply(302, b"", {"Location": target})
                elif parsed.path == "/youtube/v3/channels":
                    self._reply(200, {"items": [
                        {"id": "UCmain", "snippet": {"title": "Main channel"}, "status": {"longUploadsStatus":
                                                                                          "allowed"}},
                        {"id": "UCbrand", "snippet": {"title": "Brand channel"}, "status": {}}]})
                elif parsed.path == "/v2/user/info/":
                    self._reply(200, {"data": {"user": {"open_id": "open-123", "display_name": "Haider"}},
                                      "error": {"code": "ok"}})
                else:
                    self._reply(404)

            def do_POST(self):  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                server.requests.append(("POST", parsed.path, raw, dict(self.headers)))
                if parsed.path == "/token":
                    form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                    server.token_forms.append(form)
                    digest = hashlib.sha256(form.get("code_verifier", "").encode("ascii")).digest()
                    expected = (digest.hex() if server.encoding == "hex"
                                else base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii"))
                    if (form.get("code") != "THE-CODE" or expected != server.auth_query.get("code_challenge")
                            or form.get("redirect_uri") != server.auth_query.get("redirect_uri")):
                        self._reply(400, {"error": "invalid_grant", "error_description": "Bad code or verifier."})
                        return
                    self._reply(200, {"access_token": "ACCESS-1", "refresh_token": "REFRESH-1", "expires_in": 3599,
                                      "scope": "s", "token_type": "Bearer", "open_id": "open-123",
                                      "refresh_expires_in": 31536000})
                elif parsed.path == "/v2/post/publish/creator_info/query/":
                    self._reply(200, {"data": {"creator_username": "haider.cuts",
                                               "privacy_level_options": ["SELF_ONLY"],
                                               "max_video_post_duration_sec": 600}, "error": {"code": "ok"}})
                else:
                    self._reply(404)

            def log_message(self, format, *args):  # noqa: A002
                return

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class PlatformTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-platforms-")
        self.root = Path(self.temporary.name)
        self.api = PlatformAPI(self.root)
        self.now = 1_800_000_000.0

    def tearDown(self):
        self.temporary.cleanup()

    def clock(self):
        return self.now

    def video(self, size: int, name="video.mp4") -> Path:
        path = self.root / name
        path.write_bytes(bytes((index * 7 + 3) % 251 for index in range(size)))
        return path

    def signed_in(self, platform, account_id="UCmain", title="Main channel", expires_in=3600, **extra):
        platform._store_token(account_id, {"access_token": "ACCESS-1", "refresh_token": "REFRESH-1",
                                           "expires_at": self.now + expires_in, "scope": "s"})
        platform._save_accounts([{"id": account_id, "title": title, **extra}])


# ----------------------------------------------------------------------------- PKCE and the sign-in
class SignInTests(PlatformTestCase):
    def test_pkce_pair_base64url_and_hex(self):
        for encoding in ("base64url", "hex"):
            verifier, challenge = platforms.pkce_pair(encoding)
            self.assertTrue(43 <= len(verifier) <= 128)
            self.assertRegex(verifier, r"^[A-Za-z0-9_-]+$")
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            expected = (digest.hex() if encoding == "hex"
                        else base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii"))
            self.assertEqual(challenge, expected)
        self.assertNotEqual(platforms.pkce_pair()[0], platforms.pkce_pair()[0], "a new verifier each time")

    def test_youtube_sign_in_through_a_fake_authorization_server(self):
        server = AuthServer()
        self.addCleanup(server.close)
        youtube = platforms.YouTube(self.api, platforms.Transport("test"), clock=self.clock,
                                    endpoints={"auth": f"{server.base}/auth", "token": f"{server.base}/token",
                                               "api": f"{server.base}/youtube/v3", "revoke": ""})
        youtube.set_client("my-client.apps.googleusercontent.com", "my-secret")
        account = youtube.sign_in(timeout_s=20)
        self.assertEqual(account, {"id": "UCmain", "title": "Main channel", "long_uploads": "allowed"})
        query = server.auth_query
        self.assertEqual(query["client_id"], "my-client.apps.googleusercontent.com")
        self.assertRegex(query["redirect_uri"], r"^http://127\.0\.0\.1:\d+/$", "a loopback redirect")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["access_type"], "offline")
        self.assertEqual(set(query["scope"].split()), set(platforms.YouTube.SCOPES))
        form = server.token_forms[0]
        self.assertEqual((form["grant_type"], form["client_secret"]), ("authorization_code", "my-secret"))
        self.assertEqual([item["id"] for item in youtube.accounts()], ["UCmain", "UCbrand"], "several channels")
        self.assertNotIn("ACCESS-1", json.dumps(self.api.settings), "no token in the settings")
        self.assertEqual(youtube.access_token("UCbrand"), "ACCESS-1")
        self.assertEqual(len([name for name in self.api.secrets.values if ".token." in name]), 2)
        self.assertTrue(any("Signed in" in page for page in self.api.pages), self.api.pages)
        channels = [request for request in server.requests if request[1] == "/youtube/v3/channels"]
        self.assertEqual(channels[0][3].get("Authorization"), "Bearer ACCESS-1")
        described = youtube.describe()
        self.assertTrue(described["signed_in"])
        self.assertFalse(described["needs_client"])
        self.assertEqual(described["accounts"][1], {"id": "UCbrand", "title": "Brand channel"})

    def test_tiktok_sign_in_uses_the_hex_challenge_and_lists_the_account(self):
        server = AuthServer("hex")
        self.addCleanup(server.close)
        tiktok = platforms.TikTok(self.api, platforms.Transport("test"), clock=self.clock,
                                  endpoints={"auth": f"{server.base}/auth", "token": f"{server.base}/token",
                                             "api": f"{server.base}/v2", "revoke": ""})
        tiktok.set_client("aw-client-key", "tt-secret")
        account = tiktok.sign_in(timeout_s=20)
        self.assertEqual((account["id"], account["title"], account["username"]),
                         ("open-123", "Haider", "haider.cuts"))
        self.assertEqual(account["privacy_levels"], ["SELF_ONLY"])
        self.assertEqual(server.auth_query["client_key"], "aw-client-key")
        self.assertEqual(server.auth_query["scope"], "user.info.basic,video.upload,video.publish")
        self.assertRegex(server.auth_query["redirect_uri"], r"^http://127\.0\.0\.1:\d+/callback/$")
        self.assertEqual(len(server.auth_query["code_challenge"]), 64, "hex SHA-256")
        self.assertEqual(server.token_forms[0]["client_key"], "aw-client-key")
        token = tiktok._token("open-123")
        self.assertEqual(token["refresh_expires_at"], self.now + 31536000)

    def test_a_mismatched_state_or_a_refusal_keeps_nothing(self):
        server = AuthServer()
        self.addCleanup(server.close)
        youtube = platforms.YouTube(self.api, platforms.Transport("test"), clock=self.clock,
                                    endpoints={"auth": f"{server.base}/auth", "token": f"{server.base}/token",
                                               "api": f"{server.base}/youtube/v3"})
        youtube.set_client("client", "secret")
        server.answer = {"state": "not-the-state"}
        with self.assertRaises(PublishError) as caught:
            youtube.sign_in(timeout_s=20)
        self.assertIn("did not match", str(caught.exception))
        server.answer = {"code": None, "error": "access_denied"}
        with self.assertRaises(PublishError) as caught:
            youtube.sign_in(timeout_s=20)
        self.assertIn("access_denied", str(caught.exception))
        self.assertEqual(server.token_forms, [], "no code was exchanged")
        self.assertEqual(youtube.accounts(), [])
        self.assertEqual([name for name in self.api.secrets.values if ".token." in name], [])

    def test_sign_in_without_the_app_keys_asks_for_them_and_cancel_stops_the_wait(self):
        youtube = platforms.YouTube(self.api, platforms.FakeTransport())
        with self.assertRaises(PublishError) as caught:
            youtube.sign_in()
        self.assertIn("Set up the app keys", str(caught.exception))
        self.assertTrue(youtube.describe()["needs_client"])
        with self.assertRaises(PublishError):
            youtube.set_client("has space", "")
        youtube.set_client("client", "")
        self.api.open_url = lambda url: None  # The browser never comes back.
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            youtube.sign_in(cancel)

    def test_tokens_refresh_before_they_expire_and_a_revoked_one_asks_to_sign_in_again(self):
        transport = platforms.FakeTransport({("POST", "/token"): [
            Response(200, body={"access_token": "ACCESS-2", "expires_in": 3600}),
            Response(400, body={"error": "invalid_grant", "error_description": "Token has been revoked."})]})
        youtube = platforms.YouTube(self.api, transport, clock=self.clock)
        youtube.set_client("client", "secret")
        self.signed_in(youtube, expires_in=4000)
        self.assertEqual(youtube.access_token("UCmain"), "ACCESS-1", "still valid: no refresh")
        self.assertEqual(transport.calls, [])
        self.now += 4000 - 120  # Two minutes before it expires.
        self.assertEqual(youtube.access_token("UCmain"), "ACCESS-2")
        form = urllib.parse.parse_qs(transport.calls[0]["data"].decode())
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(form["refresh_token"], ["REFRESH-1"])
        self.assertEqual(youtube._token("UCmain")["refresh_token"], "REFRESH-1", "the refresh token is kept")
        self.now += 3600
        with self.assertRaises(PublishError) as caught:
            youtube.access_token("UCmain")
        self.assertIn("sign in to YouTube again", str(caught.exception))
        self.assertIn("Main channel", str(caught.exception))
        self.assertEqual(youtube.accounts(), [], "the revoked sign-in is gone")
        with self.assertRaises(PublishError):
            youtube.access_token("UCmain")

    def test_sign_out_forgets_the_account_and_its_token(self):
        transport = platforms.FakeTransport({("POST", "oauth2.googleapis.com/revoke"): Response(200)})
        youtube = platforms.YouTube(self.api, transport, clock=self.clock)
        self.signed_in(youtube)
        youtube.sign_out("UCmain")
        self.assertEqual(youtube.accounts(), [])
        self.assertEqual(self.api.secrets.values, {})
        self.assertEqual(len(transport.made("POST", "/revoke")), 1)


# ----------------------------------------------------------------------------- YouTube's resumable upload
class ResumableServer:
    """YouTube's upload session as a FakeTransport route: keeps the bytes; ``cut`` is a list of chunk numbers whose
    connection breaks after half of the chunk arrived."""

    def __init__(self, size: int, *, cut=(), video_id="vid-1"):
        self.size = size
        self.received = bytearray()
        self.cut = list(cut)
        self.puts = 0
        self.ranges: list[str] = []
        self.video_id = video_id

    def __call__(self, call):
        content_range = call["headers"].get("Content-Range", "")
        self.ranges.append(content_range)
        if content_range.startswith("bytes */"):
            return self._answer()
        self.puts += 1
        first = int(content_range.split()[1].split("-")[0])
        data = call["data"]
        if first != len(self.received):
            return Response(400, body={"error": {"message": "Wrong offset."}})
        if self.puts in self.cut:
            self.received.extend(data[:len(data) // 2])
            return platforms.TransportError("The connection was cut.")
        self.received.extend(data)
        return self._answer()

    def _answer(self):
        if len(self.received) >= self.size:
            return Response(201, body={"id": self.video_id, "status": {"uploadStatus": "uploaded"}})
        if not self.received:
            return Response(308)
        return Response(308, {"Range": f"bytes=0-{len(self.received) - 1}"})


class YouTubeUploadTests(PlatformTestCase):
    SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=SESSION1"

    def youtube(self, routes, chunk=256 * KIB):
        transport = platforms.FakeTransport(routes)
        youtube = platforms.YouTube(self.api, transport, clock=self.clock, chunk_size=chunk)
        youtube.set_client("client", "secret")
        self.signed_in(youtube)
        return youtube, transport

    def package(self, **values):
        package = {"title": "My video", "description": "About it.", "tags": ["cutroom", "editing"],
                   "privacy": "public", "schedule": "", "channel": "UCmain"}
        package.update(values)
        return package

    def test_the_resumable_upload_retries_a_cut_chunk_from_the_range_then_sets_the_thumbnail(self):
        size = 700 * KIB
        file = self.video(size)
        thumbnail = self.root / "thumb.png"
        thumbnail.write_bytes(b"\x89PNG fake picture")
        server = ResumableServer(size, cut=[2])
        youtube, transport = self.youtube({
            ("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": self.SESSION}),
            ("PUT", "upload_id=SESSION1"): server,
            ("POST", "/thumbnails/set"): Response(200, body={"items": []})})
        sessions, progress = [], []
        result = youtube.upload(self.package(thumbnail_file=str(thumbnail)), file,
                                progress=lambda percent, text: progress.append(percent), on_session=sessions.append)
        self.assertEqual(result["id"], "vid-1")
        self.assertEqual(result["url"], "https://www.youtube.com/watch?v=vid-1")
        self.assertEqual(result["privacy"], "public", "since 2 Nov 2026 an unverified app may upload public videos")
        self.assertFalse(any("private" in note for note in result["notes"]))
        self.assertEqual(bytes(server.received), file.read_bytes(), "every byte arrived once, in order")
        self.assertEqual(sessions, [self.SESSION])
        start = transport.made("POST", "/upload/youtube/v3/videos")[0]
        self.assertIn("uploadType=resumable", start["url"])
        self.assertIn("part=snippet%2Cstatus", start["url"])
        self.assertEqual(start["headers"]["X-Upload-Content-Length"], str(size))
        self.assertEqual(start["headers"]["Authorization"], "Bearer ACCESS-1")
        body = json.loads(start["data"])
        self.assertEqual(body["snippet"]["title"], "My video")
        self.assertEqual(body["snippet"]["tags"], ["cutroom", "editing"])
        self.assertEqual(body["status"], {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                                          "embeddable": True, "containsSyntheticMedia": False})
        data_ranges = [item for item in server.ranges if not item.startswith("bytes */")]
        self.assertEqual(data_ranges[0], f"bytes 0-{256 * KIB - 1}/{size}")
        self.assertIn(f"bytes */{size}", server.ranges, "after the cut the session is asked what arrived")
        resumed = 256 * KIB + 128 * KIB
        self.assertIn(f"bytes {resumed}-{resumed + 256 * KIB - 1}/{size}", data_ranges)
        for item in data_ranges[:-1]:
            first, last = (int(part) for part in item.split()[1].split("/")[0].split("-"))
            self.assertEqual((last - first + 1) % (256 * KIB), 0, "every chunk but the last is 256 KB-multiple")
        self.assertEqual(transport.slept, [1.0], "one pause before asking the session")
        self.assertEqual(progress[-1], 100)
        thumb = transport.made("POST", "/thumbnails/set")[0]
        self.assertIn("videoId=vid-1", thumb["url"])
        self.assertEqual(thumb["headers"]["Content-Type"], "image/png")

    def test_a_stored_session_resumes_without_a_new_start_and_5xx_answers_are_retried(self):
        size = 600 * KIB
        file = self.video(size)
        server = ResumableServer(size)
        server.received.extend(file.read_bytes()[:300 * KIB])
        answers = [Response(503), Response(500)]

        def flaky(call):
            if answers and not call["headers"].get("Content-Range", "").startswith("bytes */"):
                return answers.pop(0)
            return server(call)
        youtube, transport = self.youtube({("PUT", "upload_id=SESSION1"): flaky})
        result = youtube.upload(self.package(upload_session=self.SESSION), file)
        self.assertEqual(result["id"], "vid-1")
        self.assertEqual(transport.made("POST", "/videos"), [], "the stored session is resumed")
        self.assertEqual(server.ranges[0], f"bytes */{size}")
        self.assertEqual(bytes(server.received), file.read_bytes())
        self.assertEqual(transport.slept, [1.0, 2.0], "backoff 1 s, then 2 s")

    def test_quota_an_expired_session_and_a_missing_sign_in_are_sentences(self):
        file = self.video(10 * KIB)
        youtube, _transport = self.youtube({("POST", "/upload/youtube/v3/videos"): Response(403, body={
            "error": {"code": 403, "message": "The request cannot be completed because you have exceeded your quota.",
                      "errors": [{"reason": "quotaExceeded"}]}})})
        with self.assertRaises(PublishError) as caught:
            youtube.upload(self.package(), file)
        self.assertIn("quota", str(caught.exception))
        second = self.SESSION.replace("SESSION1", "SESSION2")
        server = ResumableServer(10 * KIB, video_id="vid-2")
        youtube, transport = self.youtube({("PUT", "upload_id=SESSION1"): Response(404),
                                           ("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": second}),
                                           ("PUT", "upload_id=SESSION2"): server})
        sessions = []
        result = youtube.upload(self.package(upload_session=self.SESSION), file, on_session=sessions.append)
        self.assertEqual((result["id"], sessions), ("vid-2", [second]), "a session gone after a week: a new one")
        youtube, transport = self.youtube({("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": second}),
                                           ("PUT", "upload_id=SESSION2"): Response(410)})
        sessions = []
        with self.assertRaises(PublishError) as caught:
            youtube.upload(self.package(), file, on_session=sessions.append)
        self.assertIn("expired; press Retry", str(caught.exception))
        self.assertEqual(sessions, [second, ""], "the dead session is forgotten for the Retry")
        youtube._save_accounts([])
        with self.assertRaises(PublishError) as caught:
            youtube.upload(self.package(), file)
        self.assertIn("Sign in to YouTube first", str(caught.exception))

    def test_metadata_follows_privacy_schedule_and_made_for_kids(self):
        youtube = platforms.YouTube(self.api, platforms.FakeTransport())
        scheduled = youtube.metadata(self.package(schedule="2026-12-01T10:00:00+05:00"), private_only=False)
        self.assertEqual(scheduled["status"]["privacyStatus"], "private", "a schedule publishes from private")
        self.assertEqual(scheduled["status"]["publishAt"], "2026-12-01T10:00:00+05:00")
        public = youtube.metadata(self.package(made_for_kids=True), private_only=False)
        self.assertEqual(public["status"]["privacyStatus"], "public")
        self.assertTrue(public["status"]["selfDeclaredMadeForKids"])
        self.assertEqual(youtube.metadata(self.package(schedule="2026-12-01T10:00:00Z"))["status"]["publishAt"],
                         "2026-12-01T10:00:00Z", "no audit needed for a schedule since 2 Nov 2026")
        forced = youtube.metadata(self.package(schedule="2026-12-01T10:00:00Z"), private_only=True)["status"]
        self.assertEqual(forced["privacyStatus"], "private")
        self.assertNotIn("publishAt", forced)
        with self.assertRaises(PublishError):
            youtube.metadata(self.package(privacy="friends"))
        with self.assertRaises(PublishError):
            platforms.YouTube(self.api, chunk_size=300 * KIB)


class YouTubeRulesOfNovember2026Tests(PlatformTestCase):
    """The YouTube rules of the research of 13 Nov 2026 (YOUTUBE_RULES): public uploads without the audit, the
    privacy always sent, the AI label, 50 MB thumbnails, a Short's thumbnail after its processing."""

    def youtube(self, routes):
        transport = platforms.FakeTransport(routes)
        youtube = platforms.YouTube(self.api, transport, clock=self.clock)
        youtube.set_client("client", "secret")
        self.signed_in(youtube, "UCmain", "Main channel")
        return youtube, transport

    def package(self, **values):
        package = {"title": "My video", "description": "About it.", "tags": [], "privacy": "private",
                   "schedule": "", "channel": "UCmain"}
        package.update(values)
        return package

    def test_the_dated_table_and_the_platform_records(self):
        rules = platforms.YOUTUBE_RULES
        self.assertEqual(rules["read"], "2026-11-13")
        self.assertFalse(rules["unverified_private_only"])
        self.assertEqual((rules["uploads_per_day"], rules["thumbnail_bytes"], rules["shorts_claim_ms"]),
                         (100, 50 * MIB, 60_000))
        youtube = platforms.YouTube(self.api, platforms.FakeTransport())
        self.assertEqual(youtube.LIMITS["thumbnail_bytes"], 50 * MIB)
        record = youtube.describe(private_only=True)
        self.assertFalse(record["private_only"], "YouTube no longer keeps an unverified app's uploads private")
        self.assertFalse(record["needs_approval"])
        self.assertIn("50 MB", record["limits"]["thumbnail"])
        tiktok = platforms.TikTok(self.api, platforms.FakeTransport()).describe(private_only=True)
        self.assertTrue(tiktok["private_only"] and tiktok["needs_approval"], "TikTok is unchanged")

    def test_privacy_is_always_sent_and_the_ai_label_follows_the_package(self):
        youtube = platforms.YouTube(self.api, platforms.FakeTransport())
        status = youtube.metadata({"title": "x"})["status"]
        self.assertEqual(status["privacyStatus"], "private", "a missing privacy is sent as private, never left out")
        self.assertIs(status["containsSyntheticMedia"], False)
        self.assertIs(youtube.metadata(self.package(contains_ai=True))["status"]["containsSyntheticMedia"], True)
        self.assertEqual(youtube.metadata(self.package(privacy="unlisted"))["status"]["privacyStatus"], "unlisted")

    def test_a_thumbnail_up_to_50_mb_is_sent_and_a_larger_one_is_a_note(self):
        youtube, transport = self.youtube({("POST", "/thumbnails/set"): Response(200)})
        picture = self.root / "big.jpg"
        picture.write_bytes(b"\xff" * (3 * MIB))
        self.assertEqual(youtube.set_thumbnail("vid", picture, "UCmain"), "", "3 MB: over the old 2 MB limit")
        self.assertEqual(len(transport.made("POST", "/thumbnails/set")), 1)
        youtube.LIMITS = {**youtube.LIMITS, "thumbnail_bytes": 1 * MIB}
        self.assertIn("larger than 1 MB", youtube.set_thumbnail("vid", picture, "UCmain"))

    def test_a_shorts_thumbnail_is_set_once_youtube_has_processed_it(self):
        size = 300 * KIB
        file = self.video(size)
        thumbnail = self.root / "short.png"
        thumbnail.write_bytes(b"\x89PNG fake picture")
        answers = [Response(200, body={"items": [{"processingDetails": {"processingStatus": "processing"}}]}),
                   Response(200, body={"items": [{"processingDetails": {"processingStatus": "succeeded"}}]})]
        youtube, transport = self.youtube({
            ("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": "https://up.example/s?upload_id=S"}),
            ("PUT", "upload_id=S"): Response(200, body={"id": "short-1"}),
            ("GET", "/youtube/v3/videos"): answers, ("POST", "/thumbnails/set"): Response(200)})
        short = self.package(thumbnail_file=str(thumbnail), width=1080, height=1920, duration_ms=45_000)
        result = youtube.upload(short, file)
        self.assertEqual(result["notes"], [])
        polls = transport.made("GET", "/youtube/v3/videos")
        self.assertEqual(len(polls), 2)
        self.assertIn("part=processingDetails", polls[0]["url"])
        self.assertEqual(transport.slept, [platforms.SHORTS_POLL_S], "one pause between the two questions")
        order = [call["url"] for call in transport.calls if "/videos?part=processing" in call["url"]
                 or "/thumbnails/set" in call["url"]]
        self.assertIn("/thumbnails/set", order[-1], "the thumbnail after the processing")
        youtube, transport = self.youtube({
            ("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": "https://up.example/s?upload_id=S"}),
            ("PUT", "upload_id=S"): Response(200, body={"id": "short-2"}),
            ("GET", "/youtube/v3/videos"): Response(200, body={"items": [{"processingDetails": {
                "processingStatus": "processing"}}]}), ("POST", "/thumbnails/set"): Response(200)})
        result = youtube.upload(short, file)
        self.assertEqual(len(transport.made("GET", "/youtube/v3/videos")), platforms.SHORTS_POLL_TRIES)
        self.assertEqual(transport.made("POST", "/thumbnails/set"), [], "never set before the processing")
        self.assertTrue(any("YouTube Studio" in note for note in result["notes"]))
        youtube, transport = self.youtube({
            ("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": "https://up.example/s?upload_id=S"}),
            ("PUT", "upload_id=S"): Response(200, body={"id": "long-1"}), ("POST", "/thumbnails/set"): Response(200)})
        youtube.upload(self.package(thumbnail_file=str(thumbnail), width=1920, height=1080, duration_ms=45_000), file)
        self.assertEqual(transport.made("GET", "/youtube/v3/videos"), [], "a landscape video's thumbnail goes at once")
        self.assertEqual(len(transport.made("POST", "/thumbnails/set")), 1)

    def test_the_quota_sentence_names_the_daily_uploads(self):
        youtube, _transport = self.youtube({("POST", "/upload/youtube/v3/videos"): Response(403, body={
            "error": {"code": 403, "errors": [{"reason": "quotaExceeded"}]}})})
        with self.assertRaises(PublishError) as caught:
            youtube.upload(self.package(), self.video(10 * KIB))
        self.assertIn("100 uploads a day", str(caught.exception))


# ----------------------------------------------------------------------------- TikTok's direct post
class TikTokTests(PlatformTestCase):
    def tiktok(self, routes, **options):
        transport = platforms.FakeTransport(routes)
        tiktok = platforms.TikTok(self.api, transport, clock=self.clock, **options)
        tiktok.set_client("key", "secret")
        self.signed_in(tiktok, "open-123", "Haider", username="haider.cuts")
        return tiktok, transport

    CREATOR = Response(200, body={"data": {"creator_username": "haider.cuts", "privacy_level_options": ["SELF_ONLY"],
                                           "max_video_post_duration_sec": 600}, "error": {"code": "ok"}})

    def test_the_chunked_post_with_status_polling(self):
        size = 250 * KIB
        file = self.video(size)
        received = bytearray()
        ranges = []

        def put(call):
            ranges.append(call["headers"]["Content-Range"])
            received.extend(call["data"])
            return Response(201 if len(received) >= size else 206)
        statuses = [Response(200, body={"data": {"status": "PROCESSING_UPLOAD"}, "error": {"code": "ok"}}),
                    Response(200, body={"data": {"status": "PROCESSING_DOWNLOAD"}, "error": {"code": "ok"}}),
                    Response(200, body={"data": {"status": "PUBLISH_COMPLETE",
                                                 "publicaly_available_post_id": [7311]}, "error": {"code": "ok"}})]
        tiktok, transport = self.tiktok({
            ("POST", "/post/publish/creator_info/query/"): self.CREATOR,
            ("POST", "/post/publish/video/init/"): Response(200, body={
                "data": {"publish_id": "v_pub_1", "upload_url": "https://open-upload.tiktokapis.com/video/?id=1"},
                "error": {"code": "ok"}}),
            ("PUT", "open-upload.tiktokapis.com"): put,
            ("POST", "/post/publish/status/fetch/"): statuses}, chunk_size=100 * KIB, min_chunk=64 * KIB, poll_s=2)
        package = {"title": "Clip", "caption": "Clip\n\n#cutroom", "privacy": "public", "channel": "open-123",
                   "thumbnail_ms": 1500, "duration_ms": 20000}
        result = tiktok.upload(package, file)
        init = json.loads(transport.made("POST", "/video/init/")[0]["data"])
        self.assertEqual(init["post_info"]["privacy_level"], "SELF_ONLY", "private until the audit")
        self.assertEqual(init["post_info"]["title"], "Clip\n\n#cutroom")
        self.assertEqual(init["post_info"]["video_cover_timestamp_ms"], 1500)
        self.assertIs(init["post_info"]["is_aigc"], False, "TikTok's AI label is always sent")
        self.assertEqual(init["source_info"], {"source": "FILE_UPLOAD", "video_size": size,
                                               "chunk_size": 100 * KIB, "total_chunk_count": 2})
        self.assertEqual(ranges, [f"bytes 0-{100 * KIB - 1}/{size}", f"bytes {100 * KIB}-{size - 1}/{size}"],
                         "two chunks, the last one carries the rest")
        self.assertEqual(bytes(received), file.read_bytes())
        self.assertEqual(len(transport.made("POST", "/status/fetch/")), 3)
        self.assertEqual(transport.slept, [2, 2], "polled with pauses until PUBLISH_COMPLETE")
        self.assertEqual(result["id"], "v_pub_1")
        self.assertEqual(result["url"], "https://www.tiktok.com/@haider.cuts/video/7311")
        self.assertTrue(any("SELF_ONLY" in note for note in result["notes"]))
        self.assertEqual(transport.made("POST", "/creator_info/")[0]["headers"]["Authorization"], "Bearer ACCESS-1")

    def test_privacy_levels_the_audit_rule_and_a_failed_post_are_sentences(self):
        file = self.video(20 * KIB)
        tiktok, _transport = self.tiktok({("POST", "/creator_info/query/"): self.CREATOR})
        with self.assertRaises(PublishError) as caught:
            tiktok.upload({"title": "x", "privacy": "public", "channel": "open-123"}, file, private_only=False)
        self.assertIn("SELF_ONLY", str(caught.exception))
        tiktok, _transport = self.tiktok({
            ("POST", "/creator_info/query/"): self.CREATOR,
            ("POST", "/video/init/"): Response(403, body={"error": {
                "code": "unaudited_client_can_only_post_to_private_accounts", "message": "Unaudited."}})})
        with self.assertRaises(PublishError) as caught:
            tiktok.upload({"title": "x", "privacy": "private", "channel": "open-123"}, file)
        self.assertIn("private account", str(caught.exception))
        tiktok, _transport = self.tiktok({
            ("POST", "/creator_info/query/"): self.CREATOR,
            ("POST", "/video/init/"): Response(200, body={"data": {"publish_id": "p", "upload_url":
                                                                   "https://up.example/1"}, "error": {"code": "ok"}}),
            ("PUT", "up.example"): Response(201),
            ("POST", "/status/fetch/"): Response(200, body={"data": {"status": "FAILED",
                                                                     "fail_reason": "file_format_check_failed"},
                                                            "error": {"code": "ok"}})})
        with self.assertRaises(PublishError) as caught:
            tiktok.upload({"title": "x", "privacy": "private", "channel": "open-123"}, file)
        self.assertIn("file_format_check_failed", str(caught.exception))
        with self.assertRaises(PublishError) as caught:
            tiktok.upload({"title": "x", "privacy": "private", "channel": "open-123", "duration_ms": 700_000}, file)
        self.assertIn("600 s", str(caught.exception))

    def test_the_chunk_rule(self):
        tiktok = platforms.TikTok(self.api, platforms.FakeTransport())
        mib = 1024 * 1024
        self.assertEqual(tiktok.chunks(4 * mib), (4 * mib, 1), "under 5 MB: one chunk")
        self.assertEqual(tiktok.chunks(8 * mib), (8 * mib, 1), "within one chunk size: one chunk")
        self.assertEqual(tiktok.chunks(105 * mib), (10 * mib, 10), "rounded down: the last chunk carries 15 MB")
        with self.assertRaises(PublishError):
            tiktok.chunks(0)


# ----------------------------------------------------------------------------- the folder package
class FolderTests(PlatformTestCase):
    def test_the_folder_package_holds_the_video_the_metadata_the_text_and_the_thumbnail(self):
        file = self.video(4 * KIB)
        thumbnail = self.root / "frame.png"
        thumbnail.write_bytes(b"png")
        folder = platforms.Folder(self.api)
        package = {"platform": "folder", "for_platform": "youtube", "title": "My First Video!",
                   "description": "Hello.\n\n0:00 Intro\n0:12 Part two", "tags": ["a", "b"], "privacy": "private",
                   "chapters": [{"at_ms": 0, "title": "Intro"}], "credits": [], "thumbnail_file": str(thumbnail)}
        result = folder.upload(package, file)
        path = Path(result["folder"])
        self.assertEqual(path.parent, self.api.data_dir / "packages")
        self.assertRegex(path.name, r"^\d{4}-\d{2}-\d{2}-youtube-my-first-video$")
        self.assertEqual(sorted(p.name for p in path.iterdir()),
                         ["description.txt", "metadata.json", "my-first-video.mp4", "thumbnail.png"])
        self.assertEqual((path / "my-first-video.mp4").read_bytes(), file.read_bytes())
        metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((metadata["title"], metadata["platform"], metadata["video"]),
                         ("My First Video!", "youtube", "my-first-video.mp4"))
        text = (path / "description.txt").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("My First Video!\n\nHello."))
        self.assertIn("0:12 Part two", text)
        self.assertIn("Tags: a, b", text)
        again = Path(folder.upload(package, file)["folder"])
        self.assertTrue(again.name.endswith("-2"), "a second package never overwrites the first")
        with self.assertRaises(PublishError):
            folder.upload(package, self.root / "missing.mp4")
        self.assertEqual(folder.describe()["needs_sign_in"], False)

    def test_the_folder_holds_all_three_thumbnails_with_the_chosen_one_as_thumbnail(self):
        """The owner's decision 49 (question 135): all three thumbnail choices go in the folder."""
        file = self.video(4 * KIB)
        variants = []
        for label in "ABC":
            picture = self.root / f"pkg-thumbnail-{label}.png"
            picture.write_bytes(f"png {label}".encode())
            variants.append({"label": label, "path": str(picture), "ms": 0})
        chosen = self.root / "chosen.png"
        chosen.write_bytes(b"png B")
        package = {"platform": "folder", "for_platform": "youtube", "title": "Three", "description": "",
                   "thumbnail_file": str(chosen), "thumbnail_variants": variants, "thumbnail_label": "B"}
        result = platforms.Folder(self.api).upload(package, file)
        path = Path(result["folder"])
        self.assertEqual(sorted(p.name for p in path.iterdir()),
                         ["description.txt", "metadata.json", "three.mp4", "thumbnail-1.png", "thumbnail-2.png",
                          "thumbnail-3.png", "thumbnail.png"])
        self.assertEqual([(path / f"thumbnail-{n}.png").read_bytes() for n in (1, 2, 3)],
                         [b"png A", b"png B", b"png C"])
        self.assertEqual((path / "thumbnail.png").read_bytes(), b"png B", "the chosen one")
        metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["thumbnails"], [{"file": "thumbnail-1.png", "label": "A", "chosen": False},
                                                  {"file": "thumbnail-2.png", "label": "B", "chosen": True},
                                                  {"file": "thumbnail-3.png", "label": "C", "chosen": False}])
        self.assertIn("thumbnail-3.png", result["files"])
        Path(variants[2]["path"]).unlink()  # A picture deleted since: the others still go.
        again = Path(platforms.Folder(self.api).upload(package, file)["folder"])
        self.assertFalse((again / "thumbnail-3.png").exists())
        self.assertTrue((again / "thumbnail-2.png").exists())


# ----------------------------------------------------------------------------- the transport
class TransportTests(PlatformTestCase):
    def test_retries_for_5xx_and_429_honour_retry_after_and_then_answer(self):
        transport = platforms.FakeTransport({("GET", "example.org/x"): [
            Response(503), Response(429, {"Retry-After": "7"}), Response(200, body={"ok": True})]})
        response = transport.send("GET", "https://example.org/x")
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual(transport.slept, [1.0, 7.0])
        failing = platforms.FakeTransport({("GET", "example.org/y"): platforms.TransportError("cut")})
        with self.assertRaises(platforms.TransportError):
            failing.send("GET", "https://example.org/y", retries=2)
        self.assertEqual(failing.slept, [1.0, 2.0])

    def test_the_real_transport_returns_a_308_and_names_an_unreachable_host(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                self.send_response(308)
                self.send_header("Range", "bytes=0-99")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format, *args):  # noqa: A002
                return
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        transport = platforms.Transport("test", timeout=5)
        response = transport.request("PUT", f"http://127.0.0.1:{httpd.server_address[1]}/session", data=b"x" * 100,
                                     headers={"Content-Range": "bytes 0-99/200"})
        self.assertEqual(response.status, 308)
        self.assertEqual(response.headers["range"], "bytes=0-99")
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        with self.assertRaises(platforms.TransportError) as caught:
            transport.request("GET", f"http://127.0.0.1:{port}/")
        self.assertIn(f"127.0.0.1:{port}", str(caught.exception))
        with self.assertRaises(PublishError):
            transport.request("GET", "file:///C:/Windows/win.ini")


if __name__ == "__main__":
    unittest.main()
