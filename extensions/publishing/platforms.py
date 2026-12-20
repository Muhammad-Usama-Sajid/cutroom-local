"""The platforms of the Publishing extension, one class per platform, and the one network object they share
(docs/PUBLISHING.md section 2).

- ``YouTube``: OAuth 2.0 for installed apps (PKCE, a loopback redirect on 127.0.0.1), the scopes youtube.upload and
  youtube.readonly (the channel list); the Data API v3 resumable upload (one POST starts the session, PUTs send
  256 KB-multiple chunks with Content-Range, a 308 answer carries the Range received, a cut connection or a 5xx /
  429 is retried after asking the session how much arrived), then thumbnails.set (a Short's after YouTube has
  processed it); privacy (always sent: private by default, the owner's choice - since 2 Nov 2026 an unverified app
  may upload public videos, YOUTUBE_RULES), publishAt for a schedule, madeForKids, containsSyntheticMedia.
- ``TikTok``: OAuth 2.0 (Login Kit for desktop, PKCE, a loopback redirect), the scopes user.info.basic,
  video.upload and video.publish; the Content Posting API's direct post (creator info for the privacy levels the
  account allows, init with the privacy level, the file in chunks, status polling). Until the app audit passes
  TikTok allows private posts only (SELF_ONLY).
- ``Instagram`` and ``Facebook`` (base ``Meta``): built and waiting for the owner's Meta accounts (decision Q10):
  the setup steps, the limits, Facebook's Reel or Page video; until ``live`` the upload is a manual export (the
  folder package with caption.txt and how-to-post.txt). No code here calls Meta.
- ``Folder``: no sign-in; the upload package (the video, metadata.json, description.txt, the thumbnail) written to
  ``<data_dir>/packages/<date>-<platform>-<name>/`` - the owner's dry run and the fallback before an app approval.

The client id / secret (TikTok: client key / secret) are the owner's own app registrations (question 29), asked
once and kept with ``api.secrets`` (DPAPI, question 28) like the tokens; the account list (no secrets) is in
``api.settings``. Tokens are refreshed five minutes before they expire; a revoked token removes the sign-in and
asks for it again with a sentence.

Network goes through one ``Transport`` (``urllib.request``: timeouts, no redirects followed - a 308 is an answer -,
retries with backoff for 5xx / 429 / a cut connection). Tests use ``FakeTransport`` (canned answers, no waiting) and
a fake authorization server on 127.0.0.1; no test touches the network. The endpoints and answer shapes were written
from the platforms' documentation of November 2026: re-check them before selling (README).
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT_S = 30.0
UPLOAD_TIMEOUT_S = 300.0
MAX_ANSWER_BYTES = 8 * 1024 * 1024
RETRY_STATUSES = (429, 500, 502, 503, 504)
RETRIES = 5
BACKOFF_S = 1.0
MAX_BACKOFF_S = 60.0
REFRESH_MARGIN_S = 300           # A token is refreshed when it expires within five minutes.
SIGN_IN_TIMEOUT_S = 300          # The owner has five minutes on the platform's sign-in page.
KIB = 1024
MIB = 1024 * 1024
GIB = 1024 * MIB
YOUTUBE_CHUNK_UNIT = 256 * KIB   # YouTube's chunks are multiples of 256 KB (the last one excepted).
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
# YouTube's rules that change, in ONE dated table (read 13 November 2026; docs/research/deep-2026-11-13/06 section
# 2.1 and 04 section 2.8). Sources: https://developers.google.com/youtube/v3/revision_history (2 Nov 2026, 3 Nov
# 2026, 14 Sep 2026, 1 Jun 2026, 4 Dec 2025); https://developers.google.com/youtube/v3/docs/videos/insert ;
# https://developers.google.com/youtube/v3/determine_quota_cost ; https://support.google.com/youtube/answer/15424877 .
# Update the values here, not in the code that reads them.
YOUTUBE_RULES = {
    "read": "2026-11-13",
    # 2 Nov 2026: uploads of an unverified API project are no longer locked to private. A missing privacyStatus now
    # means PUBLIC, so Cutroom always sends it.
    "unverified_private_only": False,
    # 1 Jun / 4 Dec 2025: videos.insert has its own bucket - 100 uploads a day for the app (report 06; report 04
    # words it as "about 100 units instead of 1 600"); the other calls share 10 000 units a day.
    "uploads_per_day": 100,
    "units_per_day": 10_000,
    # playlists.insert 50 (report 06 section 2.3, the same quota page); used by linking.py for a series playlist.
    "unit_costs": {"videos.list": 1, "videos.update": 50, "thumbnails.set": 50, "playlistItems.insert": 50,
                   "playlists.insert": 50, "captions.insert": 400},
    "thumbnail_bytes": 50 * MIB,          # 14 Sep 2026: was 2 MB.
    "shorts_thumbnails": True,            # 3 Nov 2026: thumbnails.set takes a Short's thumbnail after processing.
    "shorts_ms": 180_000,                 # Shorts up to three minutes...
    "shorts_claim_ms": 60_000,            # ... but one over a minute with a Content ID claim is blocked worldwide.
}
SHORTS_POLL_S = 15.0                      # A Short's processing is asked every 15 s (videos.list, 1 unit each)...
SHORTS_POLL_TRIES = 20                    # ... for up to five minutes before its thumbnail is set.
SIGNED_IN_PAGE = ("<!doctype html><html><head><meta charset='utf-8'><title>Cutroom Local</title></head>"
                  "<body style='font-family:Segoe UI,sans-serif;margin:3em'><h2>{headline}</h2><p>{text}</p>"
                  "</body></html>")


class PublishError(ValueError):
    """A refusal or a failure of the Publishing extension, as one sentence the owner can act on."""


class TransportError(PublishError):
    """A request that got no answer (the connection was cut, a timeout): worth trying again."""


class NotFound(PublishError):
    """The platform does not know the thing asked about (a playlist deleted in Studio, a removed video)."""


class NeedsPermission(PublishError):
    """The sign-in lacks the permission a call needs (YouTube's youtube.force-ssl for playlists, caption tracks and
    description changes): the owner signs in again."""


# ----------------------------------------------------------------------------- the network
class Response:
    """One HTTP answer: ``status``, ``headers`` (lower-case names) and ``body`` (bytes; a dict or list given here is
    sent as JSON, which is what the tests' canned answers use)."""

    def __init__(self, status: int, headers: dict | None = None, body=b""):
        self.status = int(status)
        self.headers = {str(name).lower(): str(value) for name, value in (headers or {}).items()}
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.body = bytes(body or b"")

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self):
        """The body as JSON ({} when empty); a body that is not JSON is a PublishError."""
        if not self.body.strip():
            return {}
        try:
            return json.loads(self.body.decode("utf-8", "replace"))
        except ValueError as error:
            raise PublishError(f"The platform answered {self.status} with something that is not JSON.") from error

    def __repr__(self) -> str:
        return f"Response({self.status}, {self.headers}, {self.body[:80]!r})"


def with_params(url: str, params: dict | None) -> str:
    if not params:
        return url
    clean = {key: value for key, value in params.items() if value is not None and value != ""}
    joiner = "&" if "?" in url else "?"
    return f"{url}{joiner}{urllib.parse.urlencode(clean, doseq=True)}"


def form_body(fields: dict) -> bytes:
    return urllib.parse.urlencode({key: value for key, value in fields.items() if value is not None}).encode("ascii")


def json_body(value) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


FORM = {"Content-Type": "application/x-www-form-urlencoded"}
JSON = {"Content-Type": "application/json; charset=UTF-8"}


def backoff_s(attempt: int, response: Response | None = None) -> float:
    """1, 2, 4, 8... seconds (at most a minute); a Retry-After in seconds is honoured."""
    if response is not None:
        after = response.headers.get("retry-after", "")
        if after.isdigit():
            return min(MAX_BACKOFF_S, float(after))
    return min(MAX_BACKOFF_S, BACKOFF_S * (2 ** attempt))


class _Retrying:
    """``send``: one request, tried again after a pause when the answer is a 5xx or a 429 or none came."""

    def send(self, method: str, url: str, *, retries: int = RETRIES, cancel=None, **options) -> Response:
        attempt = 0
        while True:
            _stop_if_cancelled(cancel)
            try:
                response = self.request(method, url, **options)
            except TransportError:
                if attempt >= retries:
                    raise
                self.sleep(backoff_s(attempt))
                attempt += 1
                continue
            if response.status in RETRY_STATUSES and attempt < retries:
                self.sleep(backoff_s(attempt, response))
                attempt += 1
                continue
            return response


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """3xx answers come back as they are: YouTube's 308 "Resume Incomplete" is an answer, not a redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib's hook
        return None


class Transport(_Retrying):
    """``urllib.request`` with the extension's limits: 30 s timeouts (an upload chunk 5 minutes), answers up to 8 MB,
    one user agent, no redirects followed. ``request`` returns every HTTP answer as a Response (errors included);
    only a request that got no answer raises (TransportError, with the host in the sentence)."""

    def __init__(self, user_agent: str, *, timeout: float = TIMEOUT_S, sleep=time.sleep):
        self.user_agent = user_agent
        self.timeout = timeout
        self.sleep = sleep
        self._opener = urllib.request.build_opener(_NoRedirect)

    def request(self, method: str, url: str, *, headers: dict | None = None, data: bytes | None = None,
                params: dict | None = None, timeout: float | None = None) -> Response:
        if not str(url).startswith(("https://", "http://")):
            raise PublishError(f"Only http(s) addresses are used, not {str(url)[:60]!r}.")
        full = with_params(url, params)
        request = urllib.request.Request(full, data=data, method=method.upper(),
                                         headers={"User-Agent": self.user_agent, **(headers or {})})
        host = urllib.parse.urlparse(full).netloc
        try:
            with self._opener.open(request, timeout=timeout or self.timeout) as answer:  # noqa: S310 - http(s) only
                return Response(answer.status, dict(answer.headers.items()), answer.read(MAX_ANSWER_BYTES))
        except urllib.error.HTTPError as error:
            try:
                body = error.read(MAX_ANSWER_BYTES)
            except (OSError, socket.timeout):
                body = b""
            headers = dict(error.headers.items()) if error.headers is not None else {}
            return Response(error.code, headers, body)
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise TransportError(f"{host} could not be reached ({reason}); check the internet connection and "
                                 "press Retry.") from error


class FakeTransport(_Retrying):
    """Canned answers for tests. ``routes`` maps (METHOD, a part of the URL) to a Response, a list of them (one per
    call; the last one repeats), an exception to raise, or a callable(call) -> Response / exception. The longest
    matching URL part wins. Every call is recorded in ``calls`` as {"method", "url", "headers", "data"}; pauses are
    recorded in ``slept`` instead of waited."""

    def __init__(self, routes: dict | None = None):
        self.routes = {(method.upper(), part): answer for (method, part), answer in (routes or {}).items()}
        self.calls: list[dict] = []
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)

    def request(self, method, url, *, headers=None, data=None, params=None, timeout=None) -> Response:
        full = with_params(url, params)
        call = {"method": method.upper(), "url": full, "headers": dict(headers or {}), "data": data}
        self.calls.append(call)
        keys = [key for key in self.routes if key[0] == call["method"] and key[1] in full]
        if not keys:
            raise TransportError(f"No canned answer for {method} {full}.")
        key = max(keys, key=lambda item: len(item[1]))
        answer = self.routes[key]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer) and not isinstance(answer, Response):
            answer = answer(call)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def made(self, method: str, part: str) -> list[dict]:
        """The recorded calls of one method whose URL holds ``part``."""
        return [call for call in self.calls if call["method"] == method.upper() and part in call["url"]]


def _stop_if_cancelled(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Cancelled.")


# ----------------------------------------------------------------------------- OAuth 2.0 with PKCE on the loopback
def pkce_pair(encoding: str = "base64url") -> tuple[str, str]:
    """(code verifier, code challenge) for PKCE with S256: the challenge is SHA-256 of the verifier, base64url
    without padding (RFC 7636, Google) or hex (TikTok's Login Kit for desktop)."""
    verifier = base64.urlsafe_b64encode(os.urandom(48)).rstrip(b"=").decode("ascii")  # 64 unreserved characters
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    if encoding == "hex":
        return verifier, digest.hex()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def new_state() -> str:
    return base64.urlsafe_b64encode(os.urandom(24)).rstrip(b"=").decode("ascii")


class LoopbackReceiver:
    """The one redirect of a sign-in, on 127.0.0.1 at a port the system picks: the platform's page sends the browser
    to ``redirect_uri`` with ``?code=...&state=...`` (or ``?error=...``); the browser is told to go back to Cutroom.
    Requests for other paths (a favicon) get a 404 and the wait goes on."""

    def __init__(self, path: str = "/"):
        self.path = path if path.startswith("/") else "/" + path
        self.query: dict | None = None
        receiver = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - http.server's name
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path.rstrip("/") != receiver.path.rstrip("/"):
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                query = {key: values[0] for key, values in urllib.parse.parse_qs(parsed.query).items()}
                failed = "error" in query or "code" not in query
                page = SIGNED_IN_PAGE.format(
                    headline="The sign-in did not finish" if failed else "Signed in",
                    text=("Go back to Cutroom Local; it says what happened." if failed
                          else "You can close this tab and go back to Cutroom Local."))
                body = page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                receiver.query = query

            def log_message(self, format, *args):  # noqa: A002 - http.server's name; nothing is logged
                return

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.2
        self.port = int(self.server.server_address[1])

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}{self.path}"

    def wait(self, timeout_s: float = SIGN_IN_TIMEOUT_S, cancel=None) -> dict:
        """The redirect's query parameters; the listener is closed afterwards whatever happens."""
        deadline = time.monotonic() + timeout_s
        try:
            while self.query is None:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("The sign-in was cancelled.")
                if time.monotonic() > deadline:
                    raise PublishError(f"No answer came from the sign-in page within {round(timeout_s / 60)} "
                                       "minute(s); press Sign in again.")
                self.server.handle_request()
            return dict(self.query)
        finally:
            self.server.server_close()

    def close(self) -> None:
        self.server.server_close()


def _answer_error(response: Response) -> str:
    """The platform's own words for a refusal (Google: error.message or error_description; TikTok: error.message
    or error_description), short."""
    try:
        data = response.json()
    except PublishError:
        data = {}
    words = ""
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            words = str(error.get("message") or error.get("code") or "")
            reasons = [str(item.get("reason", "")) for item in error.get("errors", []) if isinstance(item, dict)]
            if reasons and reasons[0] and reasons[0] not in words:
                words = f"{words} ({reasons[0]})" if words else reasons[0]
        elif error:
            words = str(data.get("error_description") or error)
    return (words or response.body.decode("utf-8", "replace")[:160] or f"HTTP {response.status}").strip()[:300]


def _reasons(response: Response) -> set[str]:
    """Google's error reasons (quotaExceeded, uploadLimitExceeded...) and TikTok's error code, as a set."""
    try:
        data = response.json()
    except PublishError:
        return set()
    found = set()
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            found.add(str(error.get("code", "")))
            found.update(str(item.get("reason", "")) for item in error.get("errors", []) if isinstance(item, dict))
        elif isinstance(error, str):
            found.add(error)
    return {item for item in found if item}


# ----------------------------------------------------------------------------- the platforms
class Platform:
    """One place to publish: its sign-in (OAuth 2.0 with PKCE and a loopback redirect), its accounts, its limits,
    its upload. ``api`` is the extension's api (secrets, settings, open_url); ``transport`` the network."""

    id = ""
    title = ""
    online = True
    needs_sign_in = True
    client_labels = ("Client ID", "Client secret")
    approval = ""                        # The platform's app review that lifts the private-only rule.
    private_until_approved = True        # Uploads stay private until the owner ticks that the app was approved.
    registration = ""                    # Where the owner registers the app (the client id comes from there).
    SCOPES: tuple = ()
    ENDPOINTS: dict = {}
    REDIRECT_PATH = "/"
    CHALLENGE = "base64url"
    LIMITS: dict = {}
    LIMIT_WORDS: dict = {}

    def __init__(self, api, transport=None, *, endpoints: dict | None = None, clock=time.time):
        self.api = api
        self.transport = transport or Transport("CutroomLocal-Publishing")
        self.endpoints = {**self.ENDPOINTS, **(endpoints or {})}
        self.clock = clock

    # -- the owner's app registration (question 29) -------------------------------------------
    def _secret(self, name: str) -> str:
        secrets = getattr(self.api, "secrets", None)
        if secrets is None:
            raise PublishError("This Cutroom cannot keep sign-ins for extensions (api.secrets is missing); update "
                               "Cutroom Local.")
        try:
            return str(secrets.get(name) or "")
        except ValueError as error:
            raise PublishError(f"The stored {self.title} sign-in could not be read on this PC ({error}); sign in "
                               "again.") from error

    def _set_secret(self, name: str, value: str) -> None:
        secrets = getattr(self.api, "secrets", None)
        if secrets is None:
            raise PublishError("This Cutroom cannot keep sign-ins for extensions (api.secrets is missing); update "
                               "Cutroom Local.")
        try:
            secrets.set(name, value)
        except ValueError as error:
            raise PublishError(f"The {self.title} sign-in could not be stored on this PC ({error}).") from error

    def client(self) -> dict:
        return {"id": self._secret(f"{self.id}.client_id"), "secret": self._secret(f"{self.id}.client_secret")}

    def has_client(self) -> bool:
        return bool(self.client()["id"])

    def set_client(self, client_id: str, client_secret: str = "") -> None:
        """The owner's own app registration (the client id / key and its secret), kept with api.secrets."""
        client_id, client_secret = str(client_id or "").strip(), str(client_secret or "").strip()
        for label, value in zip(self.client_labels, (client_id, client_secret)):
            if len(value) > 512 or any(ch.isspace() for ch in value):
                raise PublishError(f"The {self.title} {label.lower()} is one line of text without spaces.")
        if not client_id:
            raise PublishError(f"Enter the {self.client_labels[0].lower()} of {self.registration}.")
        self._set_secret(f"{self.id}.client_id", client_id)
        self._set_secret(f"{self.id}.client_secret", client_secret)

    # -- accounts and tokens ----------------------------------------------------------------------
    def _all_accounts(self) -> dict:
        stored = self.api.settings.get("accounts", {}) or {}
        return dict(stored) if isinstance(stored, dict) else {}

    def accounts(self) -> list[dict]:
        """The signed-in accounts (YouTube: channels; TikTok: the account), without secrets."""
        return [dict(item) for item in self._all_accounts().get(self.id, []) if isinstance(item, dict)]

    def account(self, account_id: str = "") -> dict:
        """One signed-in account (the first when no id is given); a sentence when none is."""
        listed = self.accounts()
        if not listed:
            raise PublishError(f"Sign in to {self.title} first (Accounts in the Publish panel).")
        if not account_id:
            return listed[0]
        for item in listed:
            if item.get("id") == account_id:
                return item
        raise PublishError(f"The {self.title} account '{account_id}' is not signed in; choose another or sign in.")

    def _save_accounts(self, listed: list[dict]) -> None:
        stored = self._all_accounts()
        stored[self.id] = listed
        self.api.settings.set("accounts", stored)

    def _token_name(self, account_id: str) -> str:
        return f"{self.id}.token.{hashlib.sha1(str(account_id).encode('utf-8')).hexdigest()[:20]}"

    def _token(self, account_id: str) -> dict:
        raw = self._secret(self._token_name(account_id))
        try:
            token = json.loads(raw) if raw else {}
        except ValueError:
            token = {}
        return token if isinstance(token, dict) else {}

    def _store_token(self, account_id: str, token: dict) -> None:
        self._set_secret(self._token_name(account_id), json.dumps(token))

    def _token_record(self, answer: dict, previous: dict | None = None) -> dict:
        """The stored form of a token answer: the access token, the refresh token (kept when a refresh sends none),
        and when each expires (seconds since 1970)."""
        now = self.clock()
        previous = previous or {}
        record = {"access_token": str(answer.get("access_token", "")),
                  "refresh_token": str(answer.get("refresh_token") or previous.get("refresh_token", "")),
                  "expires_at": now + float(answer.get("expires_in", 3600) or 3600),
                  "scope": str(answer.get("scope", previous.get("scope", "")))}
        if answer.get("refresh_expires_in"):
            record["refresh_expires_at"] = now + float(answer["refresh_expires_in"])
        elif previous.get("refresh_expires_at"):
            record["refresh_expires_at"] = previous["refresh_expires_at"]
        if not record["access_token"]:
            raise PublishError(f"{self.title} sent no access token; sign in again.")
        return record

    def sign_in(self, cancel=None, *, timeout_s: float = SIGN_IN_TIMEOUT_S, client: dict | None = None) -> dict:
        """The platform's sign-in in the owner's browser (api.open_url) with PKCE and a loopback redirect; the
        token is kept with api.secrets and the account (or channels) listed. Answers the first account."""
        client = client or self.client()
        if not client.get("id"):
            raise PublishError(f"Set up the app keys first: {self.title} needs the {self.client_labels[0].lower()} "
                               f"of {self.registration} (Accounts > Set up the app keys...).")
        verifier, challenge = pkce_pair(self.CHALLENGE)
        state = new_state()
        receiver = LoopbackReceiver(self.REDIRECT_PATH)
        try:
            params = self.auth_params(client, receiver.redirect_uri, state, challenge)
            url = with_params(self.endpoints["auth"], params)
            opener = getattr(self.api, "open_url", None)
            if opener is None:
                raise PublishError("This Cutroom cannot open the sign-in page for extensions (api.open_url is "
                                   "missing); update Cutroom Local.")
            opener(url)
            query = receiver.wait(timeout_s, cancel)
        finally:
            receiver.close()
        if query.get("error"):
            words = query.get("error_description") or query["error"]
            raise PublishError(f"The {self.title} sign-in was not completed ({words}); press Sign in to try again.")
        if query.get("state") != state:
            raise PublishError(f"The {self.title} sign-in answer did not match the request (state), so nothing was "
                               "kept; press Sign in again.")
        code = query.get("code", "")
        if not code:
            raise PublishError(f"The {self.title} sign-in page sent no code; press Sign in again.")
        response = self.transport.send("POST", self.endpoints["token"], headers=dict(FORM), cancel=cancel,
                                       data=form_body(self.token_form(client, code, verifier, receiver.redirect_uri)))
        answer = response.json() if response.body else {}
        if not response.ok or not isinstance(answer, dict) or answer.get("error"):
            raise PublishError(f"{self.title} refused the sign-in ({_answer_error(response)}); check the app keys "
                               "and press Sign in again.")
        token = self._token_record(answer)
        found = self.accounts_for(token["access_token"], answer)
        if not found:
            raise PublishError(f"{self.title} signed in, but the account has no channel to upload to; create one "
                               "first.")
        listed = {item["id"]: item for item in self.accounts()}
        for item in found:
            listed[item["id"]] = item
            self._store_token(item["id"], token)
        self._save_accounts(list(listed.values()))
        return found[0]

    def sign_out(self, account_id: str) -> None:
        """Forget the account and its token here (the platform's own revoke is asked too; a failure there is
        ignored: the token is gone from this PC either way)."""
        token = self._token(account_id)
        if token.get("access_token") and self.endpoints.get("revoke"):
            try:
                self.revoke(token)
            except (PublishError, OSError):
                pass
        self._set_secret(self._token_name(account_id), "")
        self._save_accounts([item for item in self.accounts() if item.get("id") != account_id])

    def revoke(self, token: dict) -> None:
        return None

    def access_token(self, account_id: str, *, force_refresh: bool = False) -> str:
        """A valid access token for the account, refreshed when it expires within five minutes (or when asked)."""
        token = self._token(account_id)
        if not token.get("access_token"):
            raise PublishError(f"The {self.title} sign-in of this account is gone from this PC; sign in to "
                               f"{self.title} again (Accounts in the Publish panel).")
        if force_refresh or float(token.get("expires_at", 0)) - self.clock() < REFRESH_MARGIN_S:
            token = self._refresh(account_id, token)
        return token["access_token"]

    def _refresh(self, account_id: str, token: dict) -> dict:
        refresh = token.get("refresh_token", "")
        title = next((item.get("title", account_id) for item in self.accounts() if item.get("id") == account_id),
                     account_id)
        if not refresh or (token.get("refresh_expires_at") and float(token["refresh_expires_at"]) < self.clock()):
            self._signed_out(account_id)
            raise PublishError(f"The {self.title} sign-in of '{title}' has expired; sign in to {self.title} again "
                               "in the Publish panel's Accounts.")
        client = self.client()
        response = self.transport.send("POST", self.endpoints["token"], headers=dict(FORM),
                                       data=form_body(self.refresh_form(client, refresh)))
        answer = response.json() if response.body else {}
        error = answer.get("error") if isinstance(answer, dict) else None
        if response.status in (400, 401) or error in ("invalid_grant", "invalid_token", "unauthorized_client"):
            self._signed_out(account_id)
            raise PublishError(f"{self.title} signed Cutroom out of '{title}' (the permission was revoked or it "
                               f"expired); sign in to {self.title} again in the Publish panel's Accounts.")
        if not response.ok or not isinstance(answer, dict) or error:
            raise PublishError(f"{self.title} did not renew the sign-in ({_answer_error(response)}); press Retry.")
        fresh = self._token_record(answer, token)
        self._store_token(account_id, fresh)
        return fresh

    def _signed_out(self, account_id: str) -> None:
        self._set_secret(self._token_name(account_id), "")
        self._save_accounts([item for item in self.accounts() if item.get("id") != account_id])

    # -- what the subclasses say -------------------------------------------------------------------
    def auth_params(self, client: dict, redirect_uri: str, state: str, challenge: str) -> dict:
        raise NotImplementedError

    def token_form(self, client: dict, code: str, verifier: str, redirect_uri: str) -> dict:
        raise NotImplementedError

    def refresh_form(self, client: dict, refresh_token: str) -> dict:
        raise NotImplementedError

    def accounts_for(self, access_token: str, answer: dict) -> list[dict]:
        raise NotImplementedError

    def upload(self, package: dict, file, progress=None, cancel=None) -> dict:
        raise NotImplementedError

    def describe(self, private_only: bool = True) -> dict:
        """The platform for the panel: id, title, whether signed in, the accounts, whether the app keys are missing,
        the limits in words, the private-only rule."""
        try:
            needs_client = self.needs_sign_in and not self.has_client()
        except PublishError:
            needs_client = True
        listed = self.accounts() if self.needs_sign_in else []
        private_only = bool(private_only and self.online and self.private_until_approved)
        return {"id": self.id, "title": self.title, "signed_in": bool(listed),
                "accounts": [{"id": item["id"], "title": item.get("title", item["id"])} for item in listed],
                "needs_client": needs_client, "needs_sign_in": self.needs_sign_in, "online": self.online,
                "limits": dict(self.LIMIT_WORDS), "private_only": private_only,
                "needs_approval": bool(self.online and self.private_until_approved),
                "approval": self.approval, "client_labels": list(self.client_labels)}


def _report(progress, percent: float, text: str) -> None:
    """Progress as (percent, text); a callable that takes one value gets the percent."""
    if progress is None:
        return
    try:
        progress(int(percent), text)
    except TypeError:
        progress(int(percent))


def _read_chunk(path: Path, offset: int, length: int) -> bytes:
    with open(path, "rb") as stream:
        stream.seek(offset)
        return stream.read(length)


class YouTube(Platform):
    """YouTube Data API v3: OAuth 2.0 for installed apps, the resumable upload, the thumbnail."""

    id = "youtube"
    title = "YouTube"
    approval = "the YouTube Data API verification (Google's audit of the app)"
    # Since 2 Nov 2026 an unverified app may upload public and scheduled videos (YOUTUBE_RULES): the privacy is the
    # owner's choice per video, private by default, always sent.
    private_until_approved = bool(YOUTUBE_RULES["unverified_private_only"])
    registration = "your own OAuth client in the Google Cloud Console (application type \"Desktop app\")"
    SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly")
    # Playlists, caption tracks and description changes (linking.py) need youtube.force-ssl: asked at the next
    # sign-in once the owner ticks one of them (api.settings "youtube_manage"; owner question 10: ask at first use).
    MANAGE_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
    MANAGE_SCOPES = (MANAGE_SCOPE, "https://www.googleapis.com/auth/youtube",
                     "https://www.googleapis.com/auth/youtubepartner")
    ENDPOINTS = {"auth": "https://accounts.google.com/o/oauth2/v2/auth",
                 "token": "https://oauth2.googleapis.com/token",
                 "revoke": "https://oauth2.googleapis.com/revoke", "api": "https://www.googleapis.com/youtube/v3",
                 "upload": "https://www.googleapis.com/upload/youtube/v3"}
    REDIRECT_PATH = "/"
    LIMITS = {"title": 100, "description": 5000, "tags": 500, "length_ms": 12 * 3600 * 1000, "size_bytes": 256 * GIB,
              "shorts_ms": YOUTUBE_RULES["shorts_ms"], "shorts_claim_ms": YOUTUBE_RULES["shorts_claim_ms"],
              "unverified_ms": 15 * 60 * 1000, "thumbnail_bytes": YOUTUBE_RULES["thumbnail_bytes"],
              "uploads_per_day": YOUTUBE_RULES["uploads_per_day"]}
    LIMIT_WORDS = {"title": "100 characters", "description": "5,000 characters", "tags": "500 characters in all",
                   "length": "12 hours or 256 GB",
                   "chapters": "the first at 0:00, at least three, each 10 s or longer",
                   "shorts": "vertical or square, 3 minutes or under; over 1 minute only with sound that is yours "
                             "or cleared (a Content ID claim blocks it)",
                   "thumbnail": f"a JPEG or PNG up to {YOUTUBE_RULES['thumbnail_bytes'] // MIB} MB (1280x720 or "
                                "larger), Shorts too",
                   "uploads": f"{YOUTUBE_RULES['uploads_per_day']} a day for your app",
                   "privacy": "private, unlisted or public - your choice for each video, private by default"}
    PRIVACY = ("private", "unlisted", "public")
    CATEGORY = "22"                      # People & Blogs: the default of YouTube's own upload page.

    def __init__(self, api, transport=None, *, endpoints=None, clock=time.time, chunk_size: int = 32 * 256 * KIB):
        super().__init__(api, transport, endpoints=endpoints, clock=clock)
        if chunk_size <= 0 or chunk_size % YOUTUBE_CHUNK_UNIT:
            raise PublishError("A YouTube upload chunk is a multiple of 256 KB.")
        self.chunk_size = chunk_size

    def scopes(self) -> tuple:
        """The scopes asked at sign-in: upload and read, and youtube.force-ssl once the owner wants playlists,
        caption tracks or description links."""
        settings = getattr(self.api, "settings", None)
        wants = bool(settings.get("youtube_manage", False)) if settings is not None else False
        return self.SCOPES + ((self.MANAGE_SCOPE,) if wants else ())

    def auth_params(self, client, redirect_uri, state, challenge):
        return {"client_id": client["id"], "redirect_uri": redirect_uri, "response_type": "code",
                "scope": " ".join(self.scopes()), "state": state, "code_challenge": challenge,
                "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent select_account"}

    def token_form(self, client, code, verifier, redirect_uri):
        return {"client_id": client["id"], "client_secret": client["secret"] or None, "code": code,
                "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect_uri}

    def refresh_form(self, client, refresh_token):
        return {"client_id": client["id"], "client_secret": client["secret"] or None,
                "refresh_token": refresh_token, "grant_type": "refresh_token"}

    def revoke(self, token):
        self.transport.request("POST", self.endpoints["revoke"], headers=dict(FORM),
                               data=form_body({"token": token.get("refresh_token") or token["access_token"]}))

    def accounts_for(self, access_token, answer):
        """The channels of the signed-in Google account (channels.list mine=true): id, title, whether long uploads
        (over 15 minutes) are allowed."""
        response = self.transport.send("GET", f"{self.endpoints['api']}/channels",
                                       params={"part": "snippet,status", "mine": "true", "maxResults": 50},
                                       headers={"Authorization": f"Bearer {access_token}"})
        if not response.ok:
            raise PublishError(f"YouTube did not list the channels ({_answer_error(response)}); press Sign in "
                               "again.")
        found = []
        for item in (response.json() or {}).get("items", []) or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            snippet = item.get("snippet") or {}
            status = item.get("status") or {}
            found.append({"id": str(item["id"]), "title": str(snippet.get("title") or item["id"]),
                          "long_uploads": str(status.get("longUploadsStatus", ""))})
        return found

    # -- the upload ------------------------------------------------------------------------------
    def metadata(self, package: dict, private_only: bool | None = None) -> dict:
        """videos.insert's body: snippet (title, description, tags, category) and status (privacy, publishAt,
        madeForKids, containsSyntheticMedia). privacyStatus is ALWAYS sent - since 2 Nov 2026 a missing one means
        public - and is the package's (private by default). A schedule needs privacy private (YouTube publishes it at
        publishAt). ``private_only`` (None: the platform's rule, off since 2 Nov 2026) keeps an upload private and
        unscheduled. containsSyntheticMedia is YouTube's "altered or synthetic content" disclosure
        (checks.ai_label; report 06 section 2.2: required for realistic AI media, field since 30 Oct 2024)."""
        if private_only is None:
            private_only = self.private_until_approved
        privacy = str(package.get("privacy") or "private")
        if privacy not in self.PRIVACY:
            raise PublishError(f"YouTube's privacy is private, unlisted or public, not '{privacy}'.")
        schedule = str(package.get("schedule") or "")
        status = {"privacyStatus": "private" if (private_only or schedule) else privacy,
                  "selfDeclaredMadeForKids": bool(package.get("made_for_kids", False)),
                  "embeddable": True, "containsSyntheticMedia": bool(package.get("contains_ai", False))}
        if schedule and not private_only:
            status["publishAt"] = schedule
        snippet = {"title": str(package.get("title", "")), "description": str(package.get("description", "")),
                   "tags": [str(tag) for tag in package.get("tags", []) or []],
                   "categoryId": str(package.get("category") or self.CATEGORY)}
        body = {"snippet": snippet, "status": status}
        # The video's language and its titles / descriptions in other languages (linking.py; report 06 section
        # 2.4: snippet.defaultLanguage and localizations.<lang>.title / .description on videos.insert).
        language = str(package.get("default_language") or "")
        if language:
            snippet["defaultLanguage"] = language
        localized = {str(code): {"title": str(texts.get("title", ""))[:self.LIMITS["title"]],
                                 "description": str(texts.get("description", ""))[:self.LIMITS["description"]]}
                     for code, texts in dict(package.get("localizations") or {}).items()
                     if isinstance(texts, dict) and str(texts.get("title", "")).strip() and code != language}
        if localized and language:
            body["localizations"] = localized
        return body

    def upload(self, package: dict, file, progress=None, cancel=None, *, private_only: bool | None = None,
               on_session=None) -> dict:
        """The resumable upload of ``file`` with the package's metadata, then its thumbnail (a Short's once YouTube
        has processed it). ``package`` may carry ``upload_session`` (a session URL of an earlier try: the upload
        resumes there); ``on_session(url)`` is told the new session so a Retry can resume. Answers {"id", "url",
        "privacy", "notes"}."""
        if private_only is None:
            private_only = self.private_until_approved
        file = Path(file)
        if not file.is_file():
            raise PublishError("The exported video is missing; press Export and Publish again.")
        size = file.stat().st_size
        if size <= 0:
            raise PublishError("The exported video is empty; press Export and Publish again.")
        account_id = self.account(package.get("channel", ""))["id"]
        token = self.access_token(account_id)
        body = self.metadata(package, private_only)
        session = str(package.get("upload_session") or "")
        offset = 0
        video = None
        if session:
            video, offset = self._status(session, size, token)
            if video is None and offset < 0:
                session, offset = "", 0     # The session is gone (expired after a week): a new one.
        if video is None and not session:
            session = self._start(body, size, account_id, cancel)
            if on_session is not None:
                on_session(session)
            token = self.access_token(account_id)
        failures = 0
        while video is None:
            _stop_if_cancelled(cancel)
            length = min(self.chunk_size, size - offset)
            chunk = _read_chunk(file, offset, length)
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "video/mp4",
                       "Content-Length": str(len(chunk)),
                       "Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{size}"}
            try:
                response = self.transport.request("PUT", session, headers=headers, data=chunk,
                                                  timeout=UPLOAD_TIMEOUT_S)
            except TransportError:
                response = None
            if response is not None and response.status in (200, 201):
                video = response.json()
                break
            if response is not None and response.status == 308:
                offset = self._next_offset(response)
                failures = 0
                _report(progress, 100 * offset / size, f"Uploading to YouTube: {offset * 100 // size} %")
                continue
            if response is not None and response.status == 401:
                token = self.access_token(account_id, force_refresh=True)
                failures += 1
                if failures > RETRIES:
                    raise PublishError("YouTube kept refusing the sign-in during the upload; sign in again and press "
                                       "Retry.")
                continue
            if response is not None and response.status in (404, 410):
                if on_session is not None:
                    on_session("")
                raise PublishError("YouTube's upload session expired; press Retry to start the upload again.")
            if response is None or response.status in RETRY_STATUSES:
                failures += 1
                if failures > RETRIES:
                    raise PublishError("The upload to YouTube kept failing (the connection or YouTube's servers); "
                                       "press Retry later: it resumes where it stopped.")
                self.transport.sleep(backoff_s(failures - 1, response))
                video, offset = self._status(session, size, token)
                if video is None and offset < 0:
                    if on_session is not None:
                        on_session("")
                    raise PublishError("YouTube's upload session expired; press Retry to start the upload again.")
                continue
            self._refuse(response, "the upload")
        ident = str((video or {}).get("id", ""))
        if not ident:
            raise PublishError("YouTube finished the upload but sent no video id; look in YouTube Studio.")
        _report(progress, 100, "Uploaded to YouTube.")
        notes = []
        thumbnail = package.get("thumbnail_file") or ""
        if thumbnail and Path(thumbnail).is_file():
            note = ""
            if self.is_short(package):
                note = self.wait_processed(ident, account_id, cancel)
            if not note:
                note = self.set_thumbnail(ident, Path(thumbnail), account_id)
            if note:
                notes.append(note)
        privacy = body["status"]["privacyStatus"]
        if private_only and str(package.get("privacy") or "private") != "private":
            notes.append(f"Uploaded as private: YouTube keeps uploads of an app private until {self.approval} is "
                         "done; change the privacy in YouTube Studio.")
        if private_only and package.get("schedule"):
            notes.append("Not scheduled: an app before its verification uploads private videos only; schedule it "
                         "in YouTube Studio.")
        return {"id": ident, "url": f"https://www.youtube.com/watch?v={ident}", "privacy": privacy, "notes": notes}

    def _start(self, body: dict, size: int, account_id: str, cancel=None) -> str:
        """videos.insert with uploadType=resumable: the session URL (the Location header)."""
        for attempt in range(2):
            token = self.access_token(account_id, force_refresh=attempt > 0)
            headers = {"Authorization": f"Bearer {token}", **JSON, "X-Upload-Content-Length": str(size),
                       "X-Upload-Content-Type": "video/mp4"}
            parts = "snippet,status,localizations" if body.get("localizations") else "snippet,status"
            response = self.transport.send("POST", f"{self.endpoints['upload']}/videos", headers=headers,
                                           params={"uploadType": "resumable", "part": parts},
                                           data=json_body(body), cancel=cancel)
            if response.status == 401 and attempt == 0:
                continue
            if response.ok and response.headers.get("location"):
                return response.headers["location"]
            if response.ok:
                raise PublishError("YouTube did not start the upload (no session address came back); press Retry.")
            self._refuse(response, "the upload")
        raise PublishError("YouTube refused the sign-in; sign in again and press Retry.")

    def _status(self, session: str, size: int, token: str) -> tuple[dict | None, int]:
        """Ask the session how much arrived (PUT with Content-Range bytes */size): (the video when the upload is
        complete, the next offset); offset -1 when the session is gone."""
        for attempt in range(RETRIES + 1):
            try:
                response = self.transport.request("PUT", session, data=b"",
                                                  headers={"Authorization": f"Bearer {token}", "Content-Length": "0",
                                                           "Content-Range": f"bytes */{size}"})
            except TransportError:
                self.transport.sleep(backoff_s(attempt))
                continue
            if response.status in (200, 201):
                return response.json(), size
            if response.status == 308:
                return None, self._next_offset(response)
            if response.status in (404, 410):
                return None, -1
            if response.status in RETRY_STATUSES:
                self.transport.sleep(backoff_s(attempt, response))
                continue
            self._refuse(response, "the upload")
        raise PublishError("YouTube could not say how much of the upload arrived; press Retry later: it resumes "
                           "where it stopped.")

    @staticmethod
    def _next_offset(response: Response) -> int:
        """A 308's Range "bytes=0-N" means N + 1 bytes arrived; no Range means none did."""
        found = re.fullmatch(r"\s*bytes=0-(\d+)\s*", response.headers.get("range", ""))
        return int(found.group(1)) + 1 if found else 0

    def _refuse(self, response: Response, what: str):
        reasons = _reasons(response)
        if "quotaExceeded" in reasons or "dailyLimitExceeded" in reasons:
            raise PublishError(f"YouTube's daily upload quota for this app is used up (quotaExceeded; about "
                               f"{YOUTUBE_RULES['uploads_per_day']} uploads a day); try again tomorrow, or ask "
                               "Google for more quota in the Cloud Console.")
        if "uploadLimitExceeded" in reasons:
            raise PublishError("This YouTube channel has reached its upload limit for now (uploadLimitExceeded); try "
                               "again in 24 hours.")
        if response.status == 403:
            raise PublishError(f"YouTube refused {what} ({_answer_error(response)}); check that the channel may "
                               "upload and that the app keys have the YouTube Data API enabled.")
        raise PublishError(f"YouTube refused {what} ({response.status}: {_answer_error(response)}).")

    def is_short(self, package: dict) -> bool:
        """A vertical or square video of three minutes or less: YouTube shows it as a Short."""
        width, height = int(package.get("width", 0) or 0), int(package.get("height", 0) or 0)
        duration = int(package.get("duration_ms", 0) or 0)
        return bool(width and height and height >= width and 0 < duration <= self.LIMITS["shorts_ms"])

    def wait_processed(self, video_id: str, account_id: str, cancel=None) -> str:
        """Wait until YouTube has processed an uploaded Short (videos.list part=processingDetails, 1 quota unit a
        call, every SHORTS_POLL_S): since 3 Nov 2026 thumbnails.set takes a Short's thumbnail only then. "" when
        it is processed, else a note (the upload stands; the thumbnail is set in YouTube Studio)."""
        later = ("YouTube was still processing the Short, so its thumbnail was not set; choose it in YouTube Studio "
                 "(Shorts can have a custom thumbnail since 3 November 2026).")
        for attempt in range(SHORTS_POLL_TRIES):
            if cancel is not None and cancel.is_set():
                return later      # The video is uploaded already: a Cancel now only skips the thumbnail.
            try:
                token = self.access_token(account_id)
                response = self.transport.send("GET", f"{self.endpoints['api']}/videos",
                                               params={"part": "processingDetails", "id": video_id},
                                               headers={"Authorization": f"Bearer {token}"})
            except PublishError:
                return later
            if not response.ok:
                return later
            items = (response.json() or {}).get("items") or []
            details = (items[0] if items and isinstance(items[0], dict) else {}).get("processingDetails") or {}
            state = str(details.get("processingStatus") or "")
            if state == "succeeded":
                return ""
            if state in ("failed", "terminated"):
                return (f"YouTube could not process the Short ({state}), so its thumbnail was not set; look in "
                        "YouTube Studio.")
            if attempt + 1 < SHORTS_POLL_TRIES:
                self.transport.sleep(SHORTS_POLL_S)
        return later

    def set_thumbnail(self, video_id: str, picture: Path, account_id: str) -> str:
        """thumbnails.set; "" when it was taken, else a note (a channel without phone verification may not set
        custom thumbnails: the upload stands, the note says what to do)."""
        data = picture.read_bytes()
        if len(data) > self.LIMITS["thumbnail_bytes"]:
            return (f"The thumbnail is larger than {self.LIMITS['thumbnail_bytes'] // MIB} MB, so YouTube's own frame "
                    "is used; choose a smaller picture.")
        kind = "image/png" if picture.suffix.lower() == ".png" else "image/jpeg"
        token = self.access_token(account_id)
        response = self.transport.send("POST", f"{self.endpoints['upload']}/thumbnails/set",
                                       params={"videoId": video_id}, data=data,
                                       headers={"Authorization": f"Bearer {token}", "Content-Type": kind,
                                                "Content-Length": str(len(data))})
        if response.ok:
            return ""
        return (f"YouTube did not take the thumbnail ({_answer_error(response)}); custom thumbnails need a "
                "phone-verified channel - set it in YouTube Studio.")

    # -- playlists, caption tracks, description changes (linking.py; need youtube.force-ssl) -----------
    def can_manage(self, account_id: str) -> bool | None:
        """Whether the account's sign-in has a scope that manages videos (youtube.force-ssl or youtube); None
        when the stored token does not say (an older sign-in: the call is tried)."""
        try:
            scope = str(self._token(account_id).get("scope", "") or "")
        except PublishError:
            return None
        if not scope.strip():
            return None
        return bool(set(scope.split()) & set(self.MANAGE_SCOPES))

    def _manage(self, method: str, path: str, account_id: str, what: str, *, params=None, body=None,
                data: bytes | None = None, headers: dict | None = None, base: str = "api") -> dict:
        """One Data API call for the linking extras: the token renewed once on a 401; a missing permission, a
        missing thing and the quota each a sentence."""
        for attempt in range(2):
            token = self.access_token(account_id, force_refresh=attempt > 0)
            sent = {"Authorization": f"Bearer {token}", **(headers or (JSON if body is not None else {}))}
            response = self.transport.send(method, f"{self.endpoints[base]}/{path}", params=params, headers=sent,
                                           data=json_body(body) if body is not None else data)
            if response.status == 401 and attempt == 0:
                continue
            if response.ok:
                return response.json() or {}
            reasons = _reasons(response)
            if response.status == 403 and reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
                raise NeedsPermission(f"YouTube did not allow {what}: Cutroom needs the permission to manage your "
                                      "videos (youtube.force-ssl); sign in to YouTube again in the Publish panel's "
                                      "Accounts.")
            if "quotaExceeded" in reasons or "dailyLimitExceeded" in reasons:
                raise PublishError(f"YouTube's daily API units for this app are used up, so {what} waits; do it in "
                                   "YouTube Studio or try again tomorrow.")
            if response.status == 404:
                raise NotFound(f"YouTube does not know it any more ({_answer_error(response)}).")
            raise PublishError(f"YouTube refused {what} ({response.status}: {_answer_error(response)}).")
        raise PublishError("YouTube refused the sign-in; sign in again.")

    def create_playlist(self, account_id: str, title: str, privacy: str = "private", language: str = "") -> str:
        """playlists.insert (50 units): the new playlist's id."""
        snippet = {"title": str(title)[:150], "description": ""}
        if language:
            snippet["defaultLanguage"] = language
        privacy = privacy if privacy in self.PRIVACY else "private"
        answer = self._manage("POST", "playlists", account_id, "the playlist", params={"part": "snippet,status"},
                              body={"snippet": snippet, "status": {"privacyStatus": privacy}})
        ident = str(answer.get("id") or "")
        if not ident:
            raise PublishError("YouTube made the playlist but sent no id; look in YouTube Studio.")
        return ident

    def add_to_playlist(self, account_id: str, playlist_id: str, video_id: str) -> None:
        """playlistItems.insert (50 units): the video at the end of the playlist."""
        self._manage("POST", "playlistItems", account_id, "adding the video to the playlist",
                     params={"part": "snippet"},
                     body={"snippet": {"playlistId": playlist_id,
                                       "resourceId": {"kind": "youtube#video", "videoId": video_id}}})

    def insert_caption(self, account_id: str, video_id: str, language: str, name: str, data: bytes) -> str:
        """captions.insert (400 units): an SRT / VTT file as a caption track (multipart: the snippet as JSON, then
        the file). The track's id."""
        boundary = f"cutroom{new_state()[:16]}"
        meta = json_body({"snippet": {"videoId": video_id, "language": language, "name": str(name)[:150],
                                      "isDraft": False}})
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n").encode("ascii") + meta + \
            (f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n").encode("ascii") + bytes(data) + \
            f"\r\n--{boundary}--\r\n".encode("ascii")
        answer = self._manage("POST", "captions", account_id, "the caption track", base="upload",
                              params={"uploadType": "multipart", "part": "snippet"}, data=body,
                              headers={"Content-Type": f"multipart/related; boundary={boundary}",
                                       "Content-Length": str(len(body))})
        return str(answer.get("id") or "")

    WRITABLE_SNIPPET = ("title", "description", "categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")

    def append_lines(self, account_id: str, video_id: str, lines) -> bool:
        """Add the lines a published video's description lacks (videos.list 1 unit, then videos.update 50): the
        description as it is NOW on YouTube (the owner's Studio edits stay) with the missing lines at its end.
        False when every line is there already."""
        answer = self._manage("GET", "videos", account_id, "reading the video", params={"part": "snippet",
                                                                                         "id": video_id})
        items = answer.get("items") or []
        if not items or not isinstance(items[0], dict):
            raise NotFound("YouTube does not know that video any more.")
        current = items[0].get("snippet") or {}
        text = str(current.get("description") or "")
        missing = [str(line) for line in lines if str(line).strip() and str(line) not in text]
        if not missing:
            return False
        joined = text.rstrip() + ("\n\n" if text.strip() else "") + "\n".join(missing)
        if len(joined) > self.LIMITS["description"]:
            raise PublishError(f"the description would pass YouTube's {self.LIMITS['description']:,} characters")
        snippet = {name: current[name] for name in self.WRITABLE_SNIPPET if name in current}
        snippet["description"] = joined
        snippet.setdefault("categoryId", self.CATEGORY)
        snippet.setdefault("title", "")
        self._manage("PUT", "videos", account_id, "the description change", params={"part": "snippet"},
                     body={"id": video_id, "snippet": snippet})
        return True


class TikTok(Platform):
    """TikTok: Login Kit for desktop and the Content Posting API's direct post."""

    id = "tiktok"
    title = "TikTok"
    client_labels = ("Client key", "Client secret")
    approval = "the TikTok app audit (TikTok's review of the Content Posting API use)"
    registration = "your own app on TikTok for Developers (Login Kit and the Content Posting API)"
    SCOPES = ("user.info.basic", "video.upload", "video.publish")
    ENDPOINTS = {"auth": "https://www.tiktok.com/v2/auth/authorize/",
                 "token": "https://open.tiktokapis.com/v2/oauth/token/",
                 "revoke": "https://open.tiktokapis.com/v2/oauth/revoke/", "api": "https://open.tiktokapis.com/v2"}
    REDIRECT_PATH = "/callback/"
    CHALLENGE = "hex"
    LIMITS = {"caption": 2200, "length_ms": 10 * 60 * 1000, "size_bytes": 4 * GIB, "min_chunk": 5 * MIB,
              "max_chunk": 64 * MIB}
    LIMIT_WORDS = {"caption": "2,200 characters with the hashtags", "length": "10 minutes (longer for some accounts)",
                   "shape": "vertical recommended (1080x1920)",
                   "privacy": "private (SELF_ONLY) until the app audit passes",
                   "sound": "every library sound needs a licence record"}
    # The panel's privacy -> TikTok's privacy_level (an unlisted video has no TikTok twin: friends only).
    PRIVACY = {"private": "SELF_ONLY", "unlisted": "MUTUAL_FOLLOW_FRIENDS", "public": "PUBLIC_TO_EVERYONE"}
    DONE = "PUBLISH_COMPLETE"
    WORKING = ("PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD", "SEND_TO_USER_INBOX")

    def __init__(self, api, transport=None, *, endpoints=None, clock=time.time, chunk_size: int = 10 * MIB,
                 min_chunk: int = 5 * MIB, poll_s: float = 3.0, polls: int = 100):
        super().__init__(api, transport, endpoints=endpoints, clock=clock)
        self.chunk_size = int(chunk_size)
        self.min_chunk = int(min_chunk)        # TikTok's 5 MB; a test sets a smaller one to see several chunks.
        self.max_chunk = int(self.LIMITS["max_chunk"])
        self.poll_s = poll_s
        self.polls = polls

    def auth_params(self, client, redirect_uri, state, challenge):
        return {"client_key": client["id"], "scope": ",".join(self.SCOPES), "response_type": "code",
                "redirect_uri": redirect_uri, "state": state, "code_challenge": challenge,
                "code_challenge_method": "S256"}

    def token_form(self, client, code, verifier, redirect_uri):
        return {"client_key": client["id"], "client_secret": client["secret"] or None, "code": code,
                "grant_type": "authorization_code", "redirect_uri": redirect_uri, "code_verifier": verifier}

    def refresh_form(self, client, refresh_token):
        return {"client_key": client["id"], "client_secret": client["secret"] or None,
                "grant_type": "refresh_token", "refresh_token": refresh_token}

    def revoke(self, token):
        client = self.client()
        self.transport.request("POST", self.endpoints["revoke"], headers=dict(FORM),
                               data=form_body({"client_key": client["id"], "client_secret": client["secret"] or None,
                                               "token": token["access_token"]}))

    def _api(self, method: str, path: str, token: str, body: dict | None = None, params=None) -> dict:
        """One Content Posting / user API call; TikTok's error object turned into a sentence."""
        response = self.transport.send(method, f"{self.endpoints['api']}{path}", params=params,
                                       headers={"Authorization": f"Bearer {token}", **JSON},
                                       data=json_body(body) if body is not None else None)
        data = response.json() if response.body else {}
        error = data.get("error") if isinstance(data, dict) else None
        code = str(error.get("code", "")) if isinstance(error, dict) else ""
        if response.ok and code in ("", "ok"):
            return data.get("data") or {}
        if code == "unaudited_client_can_only_post_to_private_accounts":
            raise PublishError("TikTok lets an app that has not passed its audit post only to a private account: "
                               "make the TikTok account private, or post by hand from the folder package.")
        if code in ("access_token_invalid", "token_not_authorized_for_specified_scope", "scope_not_authorized"):
            raise _Unauthorized(f"TikTok refused the sign-in ({code}); sign in to TikTok again.")
        if code == "spam_risk_too_many_posts":
            raise PublishError("TikTok's daily post limit for this account is reached; try again tomorrow.")
        if code == "privacy_level_option_mismatch":
            raise PublishError("TikTok does not allow that privacy for this account now; choose private.")
        if code == "rate_limit_exceeded" or response.status == 429:
            raise PublishError("TikTok is rate-limiting the app right now; press Retry in a minute.")
        raise PublishError(f"TikTok refused the request ({code or response.status}: {_answer_error(response)}).")

    def accounts_for(self, access_token, answer):
        data = self._api("GET", "/user/info/", access_token, params={"fields": "open_id,display_name"})
        user = data.get("user") or {}
        ident = str(user.get("open_id") or answer.get("open_id") or "")
        if not ident:
            return []
        account = {"id": ident, "title": str(user.get("display_name") or "TikTok account"), "username": ""}
        try:
            info = self._api("POST", "/post/publish/creator_info/query/", access_token, body={})
            account["username"] = str(info.get("creator_username", ""))
            account["privacy_levels"] = [str(level) for level in info.get("privacy_level_options", []) or []]
            account["max_seconds"] = int(info.get("max_video_post_duration_sec", 0) or 0)
        except PublishError:
            pass  # The account is signed in either way; the creator info is asked again before each post.
        return [account]

    def _call(self, account_id: str, method: str, path: str, body=None, params=None) -> dict:
        try:
            return self._api(method, path, self.access_token(account_id), body, params)
        except _Unauthorized:
            return self._api(method, path, self.access_token(account_id, force_refresh=True), body, params)

    def chunks(self, size: int) -> tuple[int, int]:
        """(chunk size, chunk count) by TikTok's rule: a file under 5 MB goes in one chunk; else chunks of 5 to 64 MB,
        their count rounded down, the last one carrying the rest."""
        if size <= 0:
            raise PublishError("The exported video is empty; export it again.")
        if size < self.min_chunk or size <= self.chunk_size:
            return size, 1
        chunk = max(self.min_chunk, min(self.max_chunk, self.chunk_size))
        return chunk, max(1, size // chunk)

    def caption(self, package: dict) -> str:
        """The post's caption: the title, the description and the hashtags (what the limits check counts)."""
        return str(package.get("caption") or package.get("title") or "")

    def upload(self, package: dict, file, progress=None, cancel=None, *, private_only: bool = True,
               on_session=None) -> dict:
        file = Path(file)
        if not file.is_file():
            raise PublishError("The exported video is missing; press Export and Publish again.")
        size = file.stat().st_size
        account = self.account(package.get("channel", ""))
        account_id = account["id"]
        info = self._call(account_id, "POST", "/post/publish/creator_info/query/", body={})
        allowed = [str(level) for level in info.get("privacy_level_options", []) or []]
        wanted = "private" if private_only else str(package.get("privacy") or "private")
        level = self.PRIVACY.get(wanted)
        if level is None:
            raise PublishError(f"TikTok's privacy is private, unlisted (friends) or public, not '{wanted}'.")
        if allowed and level not in allowed:
            raise PublishError(f"TikTok allows {', '.join(allowed)} for this account now, not {level}; choose "
                               "private (SELF_ONLY) until the app audit passes.")
        limit_s = int(info.get("max_video_post_duration_sec", 0) or 0)
        duration_ms = int(package.get("duration_ms", 0) or 0)
        if limit_s and duration_ms > limit_s * 1000:
            raise PublishError(f"This TikTok account takes videos up to {limit_s} s; the video is "
                               f"{duration_ms // 1000} s. Shorten it or choose another platform.")
        chunk, count = self.chunks(size)
        post_info = {"title": self.caption(package), "privacy_level": level, "disable_duet": False,
                     "disable_comment": False, "disable_stitch": False,
                     "video_cover_timestamp_ms": int(package.get("thumbnail_ms") or 0),
                     # TikTok's AI-generated content label (checks.ai_label; report 06 section 2.2, TikTok newsroom
                     # 10 Jul 2026): always sent, true when the video holds realistic AI-made media.
                     "is_aigc": bool(package.get("contains_ai", False))}
        source_info = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
        init = self._call(account_id, "POST", "/post/publish/video/init/",
                          body={"post_info": post_info, "source_info": source_info})
        publish_id, upload_url = str(init.get("publish_id", "")), str(init.get("upload_url", ""))
        if not publish_id or not upload_url:
            raise PublishError("TikTok did not start the post (no upload address came back); press Retry.")
        if on_session is not None:
            on_session(publish_id)
        for index in range(count):
            first = index * chunk
            last = size - 1 if index == count - 1 else first + chunk - 1
            data = _read_chunk(file, first, last - first + 1)
            headers = {"Content-Type": "video/mp4", "Content-Length": str(len(data)),
                       "Content-Range": f"bytes {first}-{last}/{size}"}
            for attempt in range(RETRIES + 1):
                _stop_if_cancelled(cancel)
                try:
                    response = self.transport.request("PUT", upload_url, headers=headers, data=data,
                                                      timeout=UPLOAD_TIMEOUT_S)
                except TransportError:
                    response = None
                if response is not None and response.status in (200, 201, 206):
                    break
                if response is not None and response.status not in RETRY_STATUSES:
                    raise PublishError(f"TikTok refused a part of the video ({response.status}: "
                                       f"{_answer_error(response)}); press Retry.")
                if attempt == RETRIES:
                    raise PublishError("The upload to TikTok kept failing (the connection or TikTok's servers); "
                                       "press Retry later.")
                self.transport.sleep(backoff_s(attempt, response))
            _report(progress, 90 * (last + 1) / size, f"Uploading to TikTok: part {index + 1} of {count}")
        status = {}
        for _poll in range(self.polls):
            _stop_if_cancelled(cancel)
            status = self._call(account_id, "POST", "/post/publish/status/fetch/", body={"publish_id": publish_id})
            state = str(status.get("status", ""))
            if state == self.DONE:
                break
            if state == "FAILED":
                reason = status.get("fail_reason") or "no reason given"
                raise PublishError(f"TikTok could not publish the video ({reason}); press Retry, or post it by hand "
                                   "from the folder package.")
            _report(progress, 95, "TikTok is processing the video...")
            self.transport.sleep(self.poll_s)
        notes = []
        state = str(status.get("status", ""))
        if state != self.DONE:
            notes.append("TikTok is still processing the video; it appears on your profile when it is done.")
        username = str(account.get("username") or info.get("creator_username") or "")
        posts = status.get("publicaly_available_post_id") or status.get("publicly_available_post_id") or []
        url = ""
        if posts and username:
            url = f"https://www.tiktok.com/@{username}/video/{posts[0]}"
        elif username:
            url = f"https://www.tiktok.com/@{username}"
        if private_only and str(package.get("privacy") or "private") != "private":
            notes.append(f"Posted as private (SELF_ONLY): TikTok allows only private posts until {self.approval} "
                         "passes.")
        _report(progress, 100, "Posted to TikTok.")
        return {"id": publish_id, "url": url, "privacy": level, "notes": notes, "state": state or "unknown"}


class _Unauthorized(PublishError):
    """TikTok refused the access token: renewed once, then the sentence stands."""


def safe_name(text: str, limit: int = 60) -> str:
    cleaned = SAFE_NAME.sub("-", str(text or "")).strip("-._")
    return (cleaned[:limit].rstrip("-._") or "video").lower()


class Folder(Platform):
    """The upload package on disk: the video, metadata.json, description.txt and the thumbnail (with all three
    thumbnails made for it as thumbnail-1/2/3, decision 49), in ``<root>/<date>-<platform>-<name>/`` (``root``:
    ``<data_dir>/packages``)."""

    id = "folder"
    title = "Folder (post by hand)"
    online = False
    needs_sign_in = False
    LIMIT_WORDS = {"summary": "No limits: the video, the metadata (JSON and text) and the thumbnail go to a folder "
                              "you can post by hand."}

    def __init__(self, api, root=None, **options):
        super().__init__(api, **options)
        self.root = Path(root) if root is not None else Path(api.data_dir) / "packages"

    def has_client(self) -> bool:
        return True

    def accounts(self) -> list[dict]:
        return []

    def extra_files(self, package: dict, metadata: dict) -> dict:
        """More text files for the package folder ({name: text}); the manual export of a Meta platform adds its
        how-to-post note here."""
        return {}

    @staticmethod
    def thumbnail_choices(package: dict) -> list[dict]:
        """The thumbnails made for the package (the composer's A, B, C, publishing.make_thumbnails) whose pictures
        are still there, in their order: [{"path", "label", "chosen"}] ("chosen": the one the owner took)."""
        chosen = str(package.get("thumbnail_label") or "")
        return [{"path": str(item["path"]), "label": str(item.get("label") or ""),
                 "chosen": bool(chosen) and item.get("label") == chosen}
                for item in package.get("thumbnail_variants") or []
                if isinstance(item, dict) and item.get("path") and Path(str(item["path"])).is_file()]

    def folder_for(self, package: dict) -> Path:
        stamp = datetime.now().strftime("%Y-%m-%d")
        base = f"{stamp}-{safe_name(package.get('for_platform') or package.get('platform') or 'folder', 20)}-" \
               f"{safe_name(package.get('title') or 'video', 50)}"
        folder = self.root / base
        number = 2
        while folder.exists():
            folder = self.root / f"{base}-{number}"
            number += 1
        return folder

    def upload(self, package: dict, file, progress=None, cancel=None, *, private_only: bool = True,
               on_session=None) -> dict:
        """Write the package folder; answers {"id": "", "url": "", "folder": path, "files": [names]}."""
        file = Path(file)
        if not file.is_file():
            raise PublishError("The exported video is missing; press Export and Publish again.")
        _stop_if_cancelled(cancel)
        folder = self.folder_for(package)
        folder.mkdir(parents=True)
        try:
            name = safe_name(package.get("title") or "video") + (file.suffix.lower() or ".mp4")
            _report(progress, 10, "Copying the video into the package folder...")
            shutil.copyfile(file, folder / name)
            _stop_if_cancelled(cancel)
            files = [name]
            thumbnail = package.get("thumbnail_file") or ""
            thumbnail_name = ""
            if thumbnail and Path(thumbnail).is_file():
                thumbnail_name = "thumbnail" + Path(thumbnail).suffix.lower()
                shutil.copyfile(thumbnail, folder / thumbnail_name)
                files.append(thumbnail_name)
            # The owner's decision 49 (14 November 2026, question 135): ALL THREE thumbnails go in the folder
            # (thumbnail-1, -2, -3: A, B, C), the chosen one also as "thumbnail" above.
            choices = []
            for number, item in enumerate(self.thumbnail_choices(package), start=1):
                choice = f"thumbnail-{number}{Path(item['path']).suffix.lower()}"
                shutil.copyfile(item["path"], folder / choice)
                choices.append({"file": choice, "label": item["label"], "chosen": item["chosen"]})
                files.append(choice)
            metadata = {"format": "cutroom-publish-package", "version": 1,
                        "platform": package.get("for_platform") or package.get("platform", "folder"),
                        "title": package.get("title", ""), "description": package.get("description", ""),
                        "tags": list(package.get("tags", []) or []),
                        "hashtags": list(package.get("hashtags", []) or []),
                        "chapters": list(package.get("chapters", []) or []),
                        "credits": list(package.get("credits", []) or []),
                        "privacy": package.get("privacy", "private"), "schedule": package.get("schedule", ""),
                        "made_for_kids": bool(package.get("made_for_kids", False)),
                        "contains_ai": bool(package.get("contains_ai", False)),
                        "caption": package.get("caption", ""), "video": name, "thumbnail": thumbnail_name,
                        "thumbnails": choices, "target": package.get("target", ""), "duration_ms": int(package.get("duration_ms", 0) or 0),
                        "project": package.get("project", ""), "sequence": package.get("sequence", ""),
                        "written": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")}
            (folder / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
            tags = ", ".join(metadata["tags"])
            text = f"{metadata['title']}\n\n{metadata['description']}\n" + (f"\nTags: {tags}\n" if tags else "")
            (folder / "description.txt").write_text(text, encoding="utf-8")
            files += ["metadata.json", "description.txt"]
            if metadata["platform"] in CAPTION_PLATFORMS and str(metadata["caption"]).strip():
                # The caption with its hashtags, alone in its file: what the owner pastes into the app.
                (folder / "caption.txt").write_text(str(metadata["caption"]).strip() + "\n", encoding="utf-8")
                files.append("caption.txt")
            for name, text in (self.extra_files(package, metadata) or {}).items():
                (folder / name).write_text(text, encoding="utf-8")
                files.append(name)
        except OSError as error:
            shutil.rmtree(folder, ignore_errors=True)
            raise PublishError(f"The package folder could not be written ({error}); check the free disk space.") \
                from error
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        _report(progress, 100, "The package folder is written.")
        return {"id": "", "url": "", "folder": str(folder), "files": files, "notes": []}


class _ManualFolder(Folder):
    """The Folder writer of a platform whose live upload waits (Instagram, Facebook): its own how-to-post note."""

    def __init__(self, api, platform: "Meta", root=None):
        super().__init__(api, root=root)
        self.platform = platform

    def extra_files(self, package: dict, metadata: dict) -> dict:
        return {"how-to-post.txt": self.platform.how_to_post(package, metadata)}


class Meta(Platform):
    """Instagram and Facebook: Meta's Graph API, built and WAITING for the owner's Meta accounts (decision Q10).

    What the owner needs first (``SETUP``): a Facebook Page, an Instagram professional account linked to that Page,
    and his own Meta developer app (its App ID and App secret, kept with api.secrets like the other platforms'
    keys). Until those exist and the live upload is switched on (``live``), ``upload`` writes a manual export:
    the right file (``target``: Reels are 9:16) with caption.txt (the caption and hashtags to paste), metadata.json,
    description.txt, the cover picture and how-to-post.txt - nothing is sent. The live calls this class will make
    are written down in ``LIVE_STEPS`` and docs/PUBLISHING.md section 9; no code here calls the network."""

    online = True                         # The platform's limits are checked.
    needs_sign_in = False                 # Until the live upload exists there is nothing to sign in to.
    live = False
    manual = True
    client_labels = ("App ID", "App secret")
    PENDING = "Waiting for your Meta accounts"
    registration = "your own Meta developer app (developers.facebook.com, the app type Business)"
    approval = "Meta's App Review of the publishing permissions"
    DEVELOPERS_URL = "https://developers.facebook.com/apps/"
    SETUP = (
        ("page", "A Facebook Page",
         "On Facebook, open the menu, choose Pages, then Create new Page. Give it the channel's name. A personal "
         "profile cannot publish through the API; a Page can."),
        ("instagram", "An Instagram professional account linked to the Page",
         "In the Instagram app: Settings, Account type and tools, Switch to professional account (Creator or "
         "Business). Then in the Page's settings: Linked accounts, Instagram, Connect."),
        ("app", "Your own Meta developer app",
         "On developers.facebook.com: My Apps, Create App, the type Business. Add the products Facebook Login for "
         "Business and Instagram. Copy the App ID and the App secret into Set up the app keys... here. Meta must "
         "review the publishing permissions (App Review) before posts can be public."),
    )
    ENDPOINTS = {"auth": "https://www.facebook.com/v21.0/dialog/oauth",
                 "token": "https://graph.facebook.com/v21.0/oauth/access_token",
                 "api": "https://graph.facebook.com/v21.0", "upload": "https://rupload.facebook.com"}

    def __init__(self, api, transport=None, *, root=None, **options):
        super().__init__(api, transport, **options)
        self.root = Path(root) if root is not None else Path(api.data_dir) / "packages"

    def has_client(self) -> bool:
        try:
            return bool(self.client()["id"])
        except PublishError:
            return False

    def accounts(self) -> list[dict]:
        return []

    def setup_state(self) -> dict:
        """The owner's three setup steps as he ticked them ({step id: bool}); the app step is also done once the
        App ID is entered."""
        stored = (self.api.settings.get("meta_setup", {}) or {}) if getattr(self.api, "settings", None) else {}
        state = {ident: bool(stored.get(ident, False)) for ident, _title, _how in self.SETUP}
        state["app"] = state["app"] or self.has_client()
        return state

    def kind(self, package: dict) -> str:
        """What the post is on the platform: "reel" (Instagram always; Facebook for a vertical video of 90 s or
        less) or "video" (Facebook's regular Page video)."""
        return "reel"

    def target_for(self, width: int, height: int) -> str:
        return VERTICAL_TARGET

    def scheduling(self) -> str:
        """"platform" when the platform's API publishes at a time itself, "local" when Cutroom waits for it."""
        return "local"

    def how_to_post(self, package: dict, metadata: dict) -> str:
        """how-to-post.txt: the plain steps for posting the manual export by hand."""
        when = str(package.get("post_at") or package.get("schedule") or "")
        lines = [f"Post this video on {self.title} by hand ({self.PENDING.lower()}: Cutroom cannot upload to "
                 f"{self.title} yet).", "",
                 f"1. Open {self.title} and start a new {'Reel' if self.kind(package) == 'reel' else 'video post'}.",
                 f"2. Choose the video file {metadata.get('video', '')} from this folder.",
                 "3. Open caption.txt, copy all of it and paste it as the caption (the hashtags are in it).",
                 "4. Choose thumbnail.png (or thumbnail.jpg) as the cover, if the app asks for one."]
        if package.get("contains_ai"):
            lines.append("   The video holds realistic AI-made media: turn on the 'AI info' label before you post.")
        if when:
            lines.append(f"5. Post it at {when}, or use {self.title}'s own scheduling for that time.")
        else:
            lines.append("5. Post it.")
        lines += ["", "Limits: " + "; ".join(f"{key}: {value}" for key, value in self.LIMIT_WORDS.items())]
        return "\n".join(lines) + "\n"

    def upload(self, package: dict, file, progress=None, cancel=None, *, private_only: bool = True,
               on_session=None) -> dict:
        """The manual export while the live upload waits for the owner's Meta accounts (nothing is sent)."""
        if self.live:   # Switched on only when the owner's accounts exist and the live calls are built and tested.
            raise PublishError(f"The live {self.title} upload is not built yet; the manual export is used.")
        result = _ManualFolder(self.api, self, root=self.root).upload(package, file, progress, cancel)
        result["manual"] = True
        result["notes"] = [f"Written for you to post by hand: the live {self.title} upload is "
                           f"{self.PENDING.lower()}."]
        return result

    def describe(self, private_only: bool = True) -> dict:
        record = super().describe(private_only)
        record.update(live=self.live, manual=True, pending="" if self.live else self.PENDING,
                      has_keys=self.has_client(), registration=self.registration,
                      setup=[{"id": ident, "title": title, "how": how, "done": self.setup_state()[ident]}
                             for ident, title, how in self.SETUP],
                      scheduling=self.scheduling(), developers_url=self.DEVELOPERS_URL, private_only=False,
                      needs_approval=False)
        return record


VERTICAL_TARGET = "Vertical 1080x1920 (Shorts / Reels / TikTok)"
FACEBOOK_REEL_MS = 90_000


class Instagram(Meta):
    """Instagram Reels (Graph API content publishing, when live: POST /{ig-user-id}/media with media_type REELS
    and a resumable upload, poll the container's status_code until FINISHED, POST /{ig-user-id}/media_publish).
    The API has no scheduled publishing: a schedule waits on this PC (``scheduling`` "local")."""

    id = "instagram"
    title = "Instagram"
    LIMITS = {"caption": 2200, "hashtags": 30, "length_ms": 15 * 60 * 1000, "min_ms": 3000, "size_bytes": 300 * MIB}
    LIMIT_WORDS = {"shape": "Reels are vertical 9:16 (1080x1920)", "length": "3 seconds to 15 minutes",
                   "size": "300 MB", "caption": "2,200 characters with the hashtags", "hashtags": "30 at most"}
    LIVE_STEPS = ("Facebook Login for Business: the scopes instagram_basic, instagram_content_publish, "
                  "pages_show_list, pages_read_engagement; the Page's linked Instagram account id",
                  "POST /{ig-user-id}/media (media_type REELS, upload_type resumable, caption) -> a container id",
                  "the file to rupload.facebook.com/ig-api-upload/{container}",
                  "GET /{container}?fields=status_code until FINISHED", "POST /{ig-user-id}/media_publish")


class Facebook(Meta):
    """Facebook Page videos (when live: Reels through POST /{page-id}/video_reels in three phases, a longer or
    wider video through POST /{page-id}/videos; both take scheduled_publish_time, so a schedule is the
    platform's own once live)."""

    id = "facebook"
    title = "Facebook"
    LIMITS = {"caption": 63206, "title": 255, "length_ms": 240 * 60 * 1000, "size_bytes": 10 * GIB,
              "reel_ms": FACEBOOK_REEL_MS, "min_ms": 3000}
    LIMIT_WORDS = {"shape": "Reels are vertical 9:16 and 3 to 90 seconds; other videos post as Page videos",
                   "length": "240 minutes for a Page video", "size": "10 GB", "title": "255 characters"}
    LIVE_STEPS = ("Facebook Login for Business: the scopes pages_show_list, pages_manage_posts, "
                  "pages_read_engagement; the Page's own access token",
                  "Reels: POST /{page-id}/video_reels upload_phase start -> rupload.facebook.com/video-upload/"
                  "{video_id} -> upload_phase finish with video_state PUBLISHED or SCHEDULED",
                  "Page video: POST /{page-id}/videos (resumable), published false with scheduled_publish_time for a "
                  "schedule")

    def kind(self, package: dict) -> str:
        width, height = int(package.get("width", 0) or 0), int(package.get("height", 0) or 0)
        duration = int(package.get("duration_ms", 0) or 0)
        return "reel" if height > width and 0 < duration <= FACEBOOK_REEL_MS else "video"

    def target_for(self, width: int, height: int) -> str:
        return VERTICAL_TARGET if height > width else ""

    def scheduling(self) -> str:
        return "platform" if self.live else "local"


CAPTION_PLATFORMS = ("tiktok", "instagram", "facebook")
PLATFORMS = {"youtube": YouTube, "tiktok": TikTok, "instagram": Instagram, "facebook": Facebook, "folder": Folder}


__all__ = ["CAPTION_PLATFORMS", "Facebook", "FakeTransport", "Folder", "Instagram", "LoopbackReceiver", "Meta",
           "PLATFORMS", "Platform", "PublishError", "Response",
           "TikTok", "Transport", "TransportError", "YouTube", "backoff_s", "form_body", "json_body", "pkce_pair",
           "safe_name", "with_params"]
