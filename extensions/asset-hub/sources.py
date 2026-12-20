"""The online sources of the Asset Hub, one class per source, and the one network object they share.

Every source answers ``search`` with result dicts of the same shape (``RESULT_KEYS``: what the contract's
``asset.search`` returns, plus ``download`` and ``ext`` that the hub keeps for itself: the file URL and its
extension) and ``download`` writes the file for one result. The licence of a result is a name of the ``LICENCES``
table (one table for every source: what the terms allow) with the item's own licence URL beside it; ``credit`` is
the text the licence requires, "" when a credit is optional. Safe search is asked from every source that offers a
parameter (Unsplash ``content_filter=high``, Pixabay ``safesearch=true``, Openverse ``mature=false``); the hub
classifies every picture through the content policy as well.

Network goes through one ``Transport`` (``urllib.request``: 20 s timeouts, 100 MB per file, the extension's user
agent). Tests use ``FakeTransport`` with canned answers; no test touches the network. The answer shapes were written
from the APIs as documented in November 2026 (re-check them before selling: README).
"""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
import shutil
import socket
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT_S = 20.0
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_JSON_BYTES = 8 * 1024 * 1024
RESULT_KEYS = ("source", "id", "kind", "title", "creator", "licence", "licence_url", "credit", "thumbnail", "url",
               "width", "height", "duration_ms", "use")
PRIVATE_KEYS = ("download", "ext")
ALL_KEYS = RESULT_KEYS + PRIVATE_KEYS
# The kinds a result may have; the panel's buttons map to the first five.
KINDS = ("photo", "video", "icon", "audio", "texture", "illustration", "historical", "hdri")
_TAG = re.compile(r"<[^>]+>")
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")

# ----------------------------------------------------------------------------- licences
# One table: what each licence allows. "redistribution" is False for every one of them (no asset is ever handed on
# as a standalone file); "share_alike" and "no_derivatives" are the CC conditions the guard looks at.
LICENCES = {
    "Pexels License": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                       "no_derivatives": False, "url": "https://www.pexels.com/license/"},
    "Unsplash License": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                         "no_derivatives": False, "url": "https://unsplash.com/license"},
    "Pixabay Content License": {"commercial": True, "attribution": False, "redistribution": False,
                                "share_alike": False, "no_derivatives": False,
                                "url": "https://pixabay.com/service/license-summary/"},
    "Flaticon Free License": {"commercial": True, "attribution": True, "redistribution": False, "share_alike": False,
                              "no_derivatives": False, "url": "https://www.flaticon.com/legal"},
    "CC0": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
            "no_derivatives": False, "url": "https://creativecommons.org/publicdomain/zero/1.0/"},
    "Public domain": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                      "no_derivatives": False, "url": "https://creativecommons.org/publicdomain/mark/1.0/"},
    "CC BY": {"commercial": True, "attribution": True, "redistribution": False, "share_alike": False,
              "no_derivatives": False, "url": "https://creativecommons.org/licenses/by/4.0/"},
    "CC BY-SA": {"commercial": True, "attribution": True, "redistribution": False, "share_alike": True,
                 "no_derivatives": False, "url": "https://creativecommons.org/licenses/by-sa/4.0/"},
    "CC BY-ND": {"commercial": True, "attribution": True, "redistribution": False, "share_alike": False,
                 "no_derivatives": True, "url": "https://creativecommons.org/licenses/by-nd/4.0/"},
    "CC BY-NC": {"commercial": False, "attribution": True, "redistribution": False, "share_alike": False,
                 "no_derivatives": False, "url": "https://creativecommons.org/licenses/by-nc/4.0/"},
    "CC BY-NC-SA": {"commercial": False, "attribution": True, "redistribution": False, "share_alike": True,
                    "no_derivatives": False, "url": "https://creativecommons.org/licenses/by-nc-sa/4.0/"},
    "CC BY-NC-ND": {"commercial": False, "attribution": True, "redistribution": False, "share_alike": False,
                    "no_derivatives": True, "url": "https://creativecommons.org/licenses/by-nc-nd/4.0/"},
    "MIT": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
            "no_derivatives": False, "url": "https://opensource.org/license/mit"},
    "Apache 2.0": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                   "no_derivatives": False, "url": "https://www.apache.org/licenses/LICENSE-2.0"},
    "ISC": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
            "no_derivatives": False, "url": "https://opensource.org/license/isc-license-txt"},
    "MPL 2.0": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                "no_derivatives": False, "url": "https://www.mozilla.org/MPL/2.0/"},
    "OFL 1.1": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                "no_derivatives": False, "url": "https://openfontlicense.org/"},
    "GPL": {"commercial": True, "attribution": True, "redistribution": False, "share_alike": True,
            "no_derivatives": False, "url": "https://www.gnu.org/licenses/gpl-3.0.html"},
    "Unlicense": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                  "no_derivatives": False, "url": "https://unlicense.org/"},
    "Generated": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                  "no_derivatives": False, "url": "https://ai.google.dev/gemini-api/terms"},
    "Placeholder": {"commercial": True, "attribution": False, "redistribution": False, "share_alike": False,
                    "no_derivatives": False, "url": ""},
}
# How the sources name their licences -> the table's names (lower case, without versions).
_LICENCE_ALIASES = {
    "cc0": "CC0", "cc0 1.0": "CC0", "cc-0": "CC0", "cc zero": "CC0", "creative commons 0": "CC0",
    "public domain": "Public domain", "pdm": "Public domain", "public domain mark": "Public domain",
    "by": "CC BY", "cc by": "CC BY", "cc-by": "CC BY", "attribution": "CC BY",
    "by-sa": "CC BY-SA", "cc by-sa": "CC BY-SA", "cc-by-sa": "CC BY-SA", "attribution sharealike": "CC BY-SA",
    "by-nd": "CC BY-ND", "cc by-nd": "CC BY-ND", "cc-by-nd": "CC BY-ND", "attribution noderivatives": "CC BY-ND",
    "by-nc": "CC BY-NC", "cc by-nc": "CC BY-NC", "cc-by-nc": "CC BY-NC", "attribution noncommercial": "CC BY-NC",
    "by-nc-sa": "CC BY-NC-SA", "cc by-nc-sa": "CC BY-NC-SA", "cc-by-nc-sa": "CC BY-NC-SA",
    "attribution noncommercial sharealike": "CC BY-NC-SA",
    "by-nc-nd": "CC BY-NC-ND", "cc by-nc-nd": "CC BY-NC-ND", "cc-by-nc-nd": "CC BY-NC-ND",
    "attribution noncommercial noderivatives": "CC BY-NC-ND",
    "mit": "MIT", "mit license": "MIT", "apache": "Apache 2.0", "apache-2.0": "Apache 2.0",
    "apache 2.0": "Apache 2.0", "apache license": "Apache 2.0", "isc": "ISC", "mpl": "MPL 2.0", "mpl-2.0": "MPL 2.0",
    "ofl": "OFL 1.1", "ofl-1.1": "OFL 1.1", "sil open font license": "OFL 1.1",
    "gpl": "GPL", "gpl-2.0": "GPL", "gpl-3.0": "GPL", "unlicense": "Unlicense",
    "pexels license": "Pexels License", "unsplash license": "Unsplash License",
    "pixabay content license": "Pixabay Content License", "pixabay license": "Pixabay License",
    "flaticon free license": "Flaticon Free License", "flaticon": "Flaticon Free License",
    "generated": "Generated", "placeholder": "Placeholder",
}
_CC_URL = re.compile(r"creativecommons\.org/(licenses|publicdomain)/([a-z-]+)/(\d\.\d)")


def normalize_licence(name: str, url: str = "") -> tuple[str, str]:
    """(table name, licence url) for a licence as a source names it: "CC BY-SA 4.0", "by-nc", "cc0", "Apache-2.0",
    "http://creativecommons.org/licenses/by/4.0/"... The version goes into the URL; an unknown name stays as given
    (the guard refuses it as unknown)."""
    text = html.unescape(_TAG.sub("", str(name or ""))).strip()
    link = str(url or "").strip()
    found = _CC_URL.search(link) or _CC_URL.search(text)
    if found and not text.lower().startswith(("pixabay", "pexels", "unsplash", "flaticon")):
        family, version = found.group(2), found.group(3)
        if not link:
            link = f"https://creativecommons.org/{found.group(1)}/{family}/{version}/"
        if found.group(1) == "publicdomain":
            return ("CC0" if family == "zero" else "Public domain"), link
        canonical = _LICENCE_ALIASES.get(family, "")
        if canonical:
            return canonical, link
    lowered = re.sub(r"\s+", " ", text.lower()).replace("licence", "license").replace("-only", "").strip()
    version = ""
    match = re.search(r"\b(\d\.\d)\b", lowered)
    if match:
        version = match.group(1)
        lowered = (lowered[:match.start()] + lowered[match.end():]).strip(" -")
    for suffix in (" license", " only", " international", " unported"):
        if lowered.endswith(suffix) and lowered not in _LICENCE_ALIASES:
            lowered = lowered[:-len(suffix)].strip(" -")
    canonical = _LICENCE_ALIASES.get(lowered, "")
    if not canonical and lowered.startswith("cc "):
        canonical = _LICENCE_ALIASES.get(lowered[3:], "")
    if not canonical:
        return text, link
    if not link:
        base = LICENCES[canonical]["url"]
        if version and canonical.startswith("CC BY"):
            link = re.sub(r"\d\.\d/$", f"{version}/", base)
        else:
            link = base
    return canonical, link


# ----------------------------------------------------------------------------- errors and the transport
class HubError(ValueError):
    """A refusal or a failure in words the owner can act on."""


def safe_name(text: str, limit: int = 80) -> str:
    """A file-name-safe form of an id or title."""
    cleaned = _SAFE.sub("-", str(text or "")).strip("-.")
    return (cleaned or "item")[:limit]


def _words(text: str) -> str:
    return html.unescape(_TAG.sub(" ", str(text or ""))).strip()


class Transport:
    """urllib.request with the hub's limits: JSON answers up to 8 MB, files up to ``max_bytes`` (100 MB), 20 s
    timeouts, one user agent. Every failure is a HubError sentence (the status, the host, the limit)."""

    def __init__(self, user_agent: str, *, timeout: float = TIMEOUT_S, max_bytes: int = MAX_DOWNLOAD_BYTES):
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_bytes = max_bytes

    @staticmethod
    def _url(url: str, params: dict | None) -> str:
        if not params:
            return url
        clean = {key: value for key, value in params.items() if value is not None and value != ""}
        joiner = "&" if "?" in url else "?"
        return f"{url}{joiner}{urllib.parse.urlencode(clean, doseq=True)}"

    def _open(self, url: str, headers: dict | None = None, data: bytes | None = None):
        if not str(url).startswith(("https://", "http://")):
            raise HubError(f"Only http(s) addresses are fetched, not {str(url)[:60]!r}.")
        request = urllib.request.Request(url, data=data, headers={"User-Agent": self.user_agent, **(headers or {})})
        if data is not None:
            request.add_header("Content-Type", "application/json")
        host = urllib.parse.urlparse(url).netloc
        try:
            return urllib.request.urlopen(request, timeout=self.timeout)  # noqa: S310 - http(s) only, checked above
        except urllib.error.HTTPError as error:
            status = error.code
            if status in (401, 403):
                raise HubError(f"{host} refused the key ({status}): check the key under Keys....") from error
            if status == 429:
                raise HubError(f"{host} is rate-limited right now (429): try again in a minute.") from error
            raise HubError(f"{host} answered {status} {error.reason}.") from error
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise HubError(f"{host} could not be reached ({reason}); check the internet connection.") from error

    def _read_json(self, response, host: str):
        try:
            raw = response.read(MAX_JSON_BYTES + 1)
        except (OSError, socket.timeout) as error:
            raise HubError(f"{host} stopped answering ({error}).") from error
        if len(raw) > MAX_JSON_BYTES:
            raise HubError(f"{host} sent an answer larger than 8 MB; the request was dropped.")
        try:
            return json.loads(raw.decode("utf-8", "replace") or "null")
        except ValueError as error:
            raise HubError(f"{host} did not answer with JSON ({error}).") from error

    def get_json(self, url: str, headers: dict | None = None, params: dict | None = None):
        full = self._url(url, params)
        with self._open(full, headers) as response:
            return self._read_json(response, urllib.parse.urlparse(full).netloc)

    def post_json(self, url: str, body: dict, headers: dict | None = None, params: dict | None = None):
        full = self._url(url, params)
        data = json.dumps(body).encode("utf-8")
        with self._open(full, headers, data) as response:
            return self._read_json(response, urllib.parse.urlparse(full).netloc)

    def download(self, url: str, target, max_bytes: int | None = None, headers: dict | None = None) -> Path:
        """The file at ``url`` written to ``target`` (parents made), at most ``max_bytes``; a larger file is dropped
        and nothing is left behind."""
        limit = int(max_bytes or self.max_bytes)
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        host = urllib.parse.urlparse(url).netloc
        temporary = target.with_name(target.name + ".part")
        with self._open(url, headers) as response:
            length = response.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > limit:
                raise HubError(f"The file at {host} is {int(length) / 1024 / 1024:.0f} MB; the limit is "
                               f"{limit // (1024 * 1024)} MB.")
            total = 0
            try:
                with open(temporary, "wb") as stream:
                    while True:
                        chunk = response.read(1 << 16)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > limit:
                            raise HubError(f"The file at {host} is larger than {limit // (1024 * 1024)} MB; "
                                           "the download was stopped.")
                        stream.write(chunk)
            except (OSError, socket.timeout) as error:
                temporary.unlink(missing_ok=True)
                raise HubError(f"The download from {host} failed ({error}).") from error
            except HubError:
                temporary.unlink(missing_ok=True)
                raise
        temporary.replace(target)
        return target


class FakeTransport:
    """Canned answers for tests: ``answers`` maps a URL substring to JSON (or a callable of the full URL); ``files``
    maps a substring to bytes. Every call is recorded in ``calls`` as (method, url, headers, params or body)."""

    def __init__(self, answers: dict | None = None, files: dict | None = None):
        self.answers = dict(answers or {})
        self.files = dict(files or {})
        self.calls: list[tuple] = []
        self.max_bytes = MAX_DOWNLOAD_BYTES

    def _match(self, table: dict, url: str):
        for key in sorted(table, key=len, reverse=True):
            if key in url:
                value = table[key]
                return value(url) if callable(value) else value
        raise HubError(f"No canned answer for {url}.")

    def get_json(self, url, headers=None, params=None):
        full = Transport._url(url, params)
        self.calls.append(("GET", full, dict(headers or {}), dict(params or {})))
        return self._match(self.answers, full)

    def post_json(self, url, body, headers=None, params=None):
        full = Transport._url(url, params)
        self.calls.append(("POST", full, dict(headers or {}), body))
        return self._match(self.answers, full)

    def download(self, url, target, max_bytes=None, headers=None) -> Path:
        self.calls.append(("DOWNLOAD", url, dict(headers or {}), {}))
        data = self._match(self.files, url)
        limit = int(max_bytes or self.max_bytes)
        if len(data) > limit:
            raise HubError(f"The file at {urllib.parse.urlparse(url).netloc} is larger than "
                           f"{limit // (1024 * 1024)} MB; the download was stopped.")
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target


# ----------------------------------------------------------------------------- the sources
def result(source: str, ident, kind: str, title: str, *, creator: str = "", licence: str = "", licence_url: str = "",
           credit: str = "", thumbnail: str = "", url: str = "", width=0, height=0, duration_ms=0, use: str = "",
           download: str = "", ext: str = "") -> dict:
    """One result with every key of the shape (RESULT_KEYS + the hub's private download keys)."""
    terms = LICENCES.get(licence)
    if not use:
        use = "unknown" if terms is None else ("commercial" if terms["commercial"] else "noncommercial")
    return {"source": source, "id": str(ident), "kind": kind, "title": _words(title)[:200] or str(ident),
            "creator": _words(creator)[:120], "licence": licence, "licence_url": licence_url or "",
            "credit": _words(credit)[:400], "thumbnail": thumbnail or "", "url": url or "",
            "width": int(width or 0), "height": int(height or 0), "duration_ms": int(duration_ms or 0), "use": use,
            "download": download or "", "ext": ext or ""}


def _ext_of(url: str, default: str) -> str:
    path = urllib.parse.urlparse(str(url or "")).path
    suffix = Path(path).suffix.lower()
    return suffix if suffix in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".mp4", ".webm", ".mov", ".mp3",
                                ".ogg", ".wav", ".flac", ".m4a", ".hdr", ".exr") else default


def _items(data, key: str) -> list:
    value = data.get(key) if isinstance(data, dict) else None
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _int(value, default=0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


class Source:
    """One online source: ``search`` turns the API's answer into results; ``download`` writes one result's file."""

    id = ""
    title = ""
    kinds: tuple = ()
    needs_key = False
    key_help = ""          # Where to get the free key, in words with the URL.
    browser_only = False   # Flaticon: no API; the browser import records the credit.
    credit_template = ""   # Browser imports: "Icon by {author} on Flaticon".

    def search(self, transport, query: str, kind: str, limit: int, key: str = "") -> list:
        raise HubError(f"{self.title} cannot be searched from here.")

    def download(self, transport, result: dict, target, key: str = "") -> Path:
        url = result.get("download") or ""
        if not url:
            raise HubError(f"'{result.get('title', '')}' has no file to download at {self.title}.")
        return transport.download(url, target)

    def _check_key(self, key: str) -> str:
        if self.needs_key and not str(key or "").strip():
            raise HubError(f"{self.title} needs a free key: Keys... ({self.key_help}).")
        return str(key or "").strip()

    def _check_kind(self, kind: str) -> str:
        if kind not in self.kinds:
            raise HubError(f"{self.title} has no {kind}s; it offers {', '.join(self.kinds)}.")
        return kind


class Pexels(Source):
    id, title, kinds, needs_key = "pexels", "Pexels", ("photo", "video"), True
    key_help = "https://www.pexels.com/api/ (a free key after signing in)"
    LICENCE = "Pexels License"

    def search(self, transport, query, kind, limit, key=""):
        key, kind = self._check_key(key), self._check_kind(kind)
        headers = {"Authorization": key}
        if kind == "photo":
            data = transport.get_json("https://api.pexels.com/v1/search", headers,
                                      {"query": query, "per_page": limit, "orientation": ""})
            results = []
            for item in _items(data, "photos"):
                src = item.get("src") or {}
                title = item.get("alt") or f"Pexels photo {item.get('id')}"
                results.append(result(self.id, item.get("id"), "photo", title,
                                      creator=item.get("photographer", ""), licence=self.LICENCE,
                                      licence_url=LICENCES[self.LICENCE]["url"],
                                      thumbnail=src.get("medium") or src.get("small", ""), url=item.get("url", ""),
                                      width=item.get("width"), height=item.get("height"),
                                      download=src.get("large2x") or src.get("original", ""),
                                      ext=_ext_of(src.get("original", ""), ".jpg")))
            return results
        data = transport.get_json("https://api.pexels.com/videos/search", headers, {"query": query, "per_page": limit})
        results = []
        for item in _items(data, "videos"):
            files = sorted((f for f in item.get("video_files", []) if isinstance(f, dict)),
                           key=lambda f: _int(f.get("width")) * _int(f.get("height")), reverse=True)
            chosen = next((f for f in files if _int(f.get("width")) <= 1920), files[-1] if files else {})
            user = item.get("user") or {}
            results.append(result(self.id, item.get("id"), "video", f"Pexels video {item.get('id')}",
                                  creator=user.get("name", ""), licence=self.LICENCE,
                                  licence_url=LICENCES[self.LICENCE]["url"], thumbnail=item.get("image", ""),
                                  url=item.get("url", ""), width=chosen.get("width") or item.get("width"),
                                  height=chosen.get("height") or item.get("height"),
                                  duration_ms=_int(item.get("duration")) * 1000, download=chosen.get("link", ""),
                                  ext=".mp4"))
        return results


class Unsplash(Source):
    id, title, kinds, needs_key = "unsplash", "Unsplash", ("photo",), True
    key_help = "https://unsplash.com/developers (a free Access Key of a demo app)"
    LICENCE = "Unsplash License"

    def search(self, transport, query, kind, limit, key=""):
        key, kind = self._check_key(key), self._check_kind(kind)
        data = transport.get_json("https://api.unsplash.com/search/photos", {"Authorization": f"Client-ID {key}",
                                                                              "Accept-Version": "v1"},
                                  {"query": query, "per_page": limit, "content_filter": "high"})
        results = []
        for item in _items(data, "results"):
            urls, links, user = item.get("urls") or {}, item.get("links") or {}, item.get("user") or {}
            title = item.get("description") or item.get("alt_description") or f"Unsplash photo {item.get('id')}"
            results.append(result(self.id, item.get("id"), "photo", title,
                                  creator=user.get("name", ""), licence=self.LICENCE,
                                  licence_url=LICENCES[self.LICENCE]["url"], thumbnail=urls.get("small", ""),
                                  url=links.get("html", ""), width=item.get("width"), height=item.get("height"),
                                  download=links.get("download_location") or urls.get("full", ""), ext=".jpg"))
        return results

    def download(self, transport, result, target, key=""):
        """Unsplash asks apps to call the photo's download_location first; its answer carries the file URL."""
        key = self._check_key(key)
        url = result.get("download") or ""
        if "api.unsplash.com" in url:
            answer = transport.get_json(url, {"Authorization": f"Client-ID {key}", "Accept-Version": "v1"})
            url = (answer or {}).get("url", "") if isinstance(answer, dict) else ""
        if not url:
            raise HubError(f"Unsplash gave no file for '{result.get('title', '')}'.")
        return transport.download(url, target)


class Pixabay(Source):
    id, title, kinds, needs_key = "pixabay", "Pixabay", ("photo", "video"), True
    key_help = "https://pixabay.com/api/docs/ (the key shown after signing in)"
    LICENCE = "Pixabay Content License"

    def search(self, transport, query, kind, limit, key=""):
        key, kind = self._check_key(key), self._check_kind(kind)
        params = {"key": key, "q": query, "safesearch": "true", "per_page": max(3, min(200, limit))}
        if kind == "photo":
            data = transport.get_json("https://pixabay.com/api/", None, {**params, "image_type": "photo"})
            results = []
            for item in _items(data, "hits"):
                title = item.get("tags") or f"Pixabay image {item.get('id')}"
                results.append(result(self.id, item.get("id"), "photo", title,
                                      creator=item.get("user", ""), licence=self.LICENCE,
                                      licence_url=LICENCES[self.LICENCE]["url"],
                                      thumbnail=item.get("webformatURL", ""),
                                      url=item.get("pageURL", ""), width=item.get("imageWidth"),
                                      height=item.get("imageHeight"),
                                      download=item.get("largeImageURL") or item.get("webformatURL", ""),
                                      ext=_ext_of(item.get("largeImageURL", ""), ".jpg")))
            return results
        data = transport.get_json("https://pixabay.com/api/videos/", None, params)
        results = []
        for item in _items(data, "hits"):
            videos = item.get("videos") or {}
            chosen = videos.get("large") or videos.get("medium") or videos.get("small") or {}
            title = item.get("tags") or f"Pixabay video {item.get('id')}"
            results.append(result(self.id, item.get("id"), "video", title,
                                  creator=item.get("user", ""), licence=self.LICENCE,
                                  licence_url=LICENCES[self.LICENCE]["url"], thumbnail=chosen.get("thumbnail", ""),
                                  url=item.get("pageURL", ""), width=chosen.get("width"), height=chosen.get("height"),
                                  duration_ms=_int(item.get("duration")) * 1000, download=chosen.get("url", ""),
                                  ext=".mp4"))
        return results


def _credit_cc(title: str, creator: str, licence: str, url: str) -> str:
    """The credit a CC licence asks for (title, creator, licence, link); "" for CC0 and the public domain."""
    terms = LICENCES.get(licence)
    if terms is None or not terms["attribution"]:
        return ""
    who = f" by {creator}" if creator else ""
    return f"\"{title}\"{who} is licensed under {licence}" + (f" ({url})" if url else "")


class Openverse(Source):
    id, title, kinds = "openverse", "Openverse", ("photo", "illustration", "audio")
    key_help = "no key needed (anonymous requests are rate-limited)"

    def search(self, transport, query, kind, limit, key=""):
        kind = self._check_kind(kind)
        params = {"q": query, "mature": "false", "page_size": limit}
        if kind == "audio":
            data = transport.get_json("https://api.openverse.org/v1/audio/", None, params)
            results = []
            for item in _items(data, "results"):
                licence, link = normalize_licence(item.get("license", ""), item.get("license_url", ""))
                title = item.get("title") or f"Openverse audio {item.get('id')}"
                results.append(result(self.id, item.get("id"), "audio", title, creator=item.get("creator", ""),
                                      licence=licence, licence_url=link,
                                      credit=_credit_cc(title, item.get("creator", ""), licence, link),
                                      thumbnail=item.get("thumbnail", ""), url=item.get("foreign_landing_url", ""),
                                      duration_ms=item.get("duration"), download=item.get("url", ""),
                                      ext=_ext_of(item.get("url", ""), f".{item.get('filetype') or 'mp3'}")))
            return results
        if kind == "illustration":
            params["category"] = "illustration"
        data = transport.get_json("https://api.openverse.org/v1/images/", None, params)
        results = []
        for item in _items(data, "results"):
            licence, link = normalize_licence(item.get("license", ""), item.get("license_url", ""))
            title = item.get("title") or f"Openverse image {item.get('id')}"
            results.append(result(self.id, item.get("id"), kind, title, creator=item.get("creator", ""),
                                  licence=licence, licence_url=link,
                                  credit=_credit_cc(title, item.get("creator", ""), licence, link),
                                  thumbnail=item.get("thumbnail", ""), url=item.get("foreign_landing_url", ""),
                                  width=item.get("width"), height=item.get("height"), download=item.get("url", ""),
                                  ext=_ext_of(item.get("url", ""), f".{item.get('filetype') or 'jpg'}")))
        return results


class Wikimedia(Source):
    id, title, kinds = "wikimedia", "Wikimedia Commons", ("photo", "illustration", "historical")
    key_help = "no key needed"

    def search(self, transport, query, kind, limit, key=""):
        kind = self._check_kind(kind)
        words = query if kind == "photo" else f"{query} {'drawing' if kind == 'illustration' else 'historical'}"
        data = transport.get_json("https://commons.wikimedia.org/w/api.php", None, {
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrsearch": words,
            "gsrlimit": limit, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 400,
            "iiextmetadatafilter": "LicenseShortName|Artist|Credit|LicenseUrl|ImageDescription"})
        pages = (data.get("query") or {}).get("pages") if isinstance(data, dict) else None
        results = []
        for page in sorted((pages or {}).values(), key=lambda p: _int(p.get("index"), 0)):
            infos = page.get("imageinfo") or []
            info = infos[0] if infos and isinstance(infos[0], dict) else {}
            if not str(info.get("mime", "")).startswith("image/") or info.get("mime") == "image/svg+xml":
                continue
            meta = info.get("extmetadata") or {}

            def field(name):
                value = meta.get(name)
                return _words(value.get("value", "")) if isinstance(value, dict) else ""
            licence, link = normalize_licence(field("LicenseShortName"), field("LicenseUrl"))
            title = re.sub(r"^File:", "", str(page.get("title", ""))).rsplit(".", 1)[0]
            artist = field("Artist") or field("Credit")
            results.append(result(self.id, page.get("title") or page.get("pageid"), kind, title, creator=artist,
                                  licence=licence, licence_url=link, credit=_credit_cc(title, artist, licence, link),
                                  thumbnail=info.get("thumburl", ""), url=info.get("descriptionurl", ""),
                                  width=info.get("width"), height=info.get("height"), download=info.get("url", ""),
                                  ext=_ext_of(info.get("url", ""), ".jpg")))
        return results


class Iconify(Source):
    id, title, kinds = "iconify", "Iconify", ("icon",)
    key_help = "no key needed"

    def search(self, transport, query, kind, limit, key=""):
        kind = self._check_kind(kind)
        data = transport.get_json("https://api.iconify.design/search", None, {"query": query, "limit": max(32, limit)})
        collections = data.get("collections") if isinstance(data, dict) else {}
        results = []
        for name in (data.get("icons") if isinstance(data, dict) else []) or []:
            if not isinstance(name, str) or ":" not in name:
                continue
            prefix, icon = name.split(":", 1)
            info = (collections or {}).get(prefix) or {}
            terms = info.get("license") or {}
            licence, link = normalize_licence(terms.get("spdx") or terms.get("title", ""), terms.get("url", ""))
            author = (info.get("author") or {}).get("name", "")
            set_name = info.get("name") or prefix
            credit = ""
            if LICENCES.get(licence, {}).get("attribution"):
                credit = f"{set_name} icons by {author or prefix} ({licence}" + (f", {link})" if link else ")")
            results.append(result(self.id, name, "icon", f"{icon} ({set_name})", creator=author, licence=licence,
                                  licence_url=link, credit=credit,
                                  thumbnail=f"https://api.iconify.design/{prefix}/{icon}.svg?height=96",
                                  url=f"https://icon-sets.iconify.design/{prefix}/{icon}/",
                                  download=f"https://api.iconify.design/{prefix}/{icon}.svg", ext=".svg"))
            if len(results) >= limit:
                break
        return results


class Freesound(Source):
    id, title, kinds, needs_key = "freesound", "Freesound", ("audio",), True
    key_help = "https://freesound.org/apiv2/apply/ (a free key; the HQ preview MP3 is what is downloaded)"

    def search(self, transport, query, kind, limit, key=""):
        key, kind = self._check_key(key), self._check_kind(kind)
        data = transport.get_json("https://freesound.org/apiv2/search/text/", {"Authorization": f"Token {key}"}, {
            "query": query, "page_size": limit,
            "fields": "id,name,username,license,previews,duration,url,images,tags"})
        results = []
        for item in _items(data, "results"):
            licence, link = normalize_licence(item.get("license", ""), item.get("license", ""))
            previews, images = item.get("previews") or {}, item.get("images") or {}
            name = item.get("name") or f"Freesound {item.get('id')}"
            credit = ""
            if LICENCES.get(licence, {}).get("attribution"):
                credit = (f"\"{name}\" by {item.get('username', '')} on Freesound ({licence}"
                          + (f", {link})" if link else ")"))
            results.append(result(self.id, item.get("id"), "audio", name, creator=item.get("username", ""),
                                  licence=licence, licence_url=link, credit=credit,
                                  thumbnail=images.get("waveform_m", ""), url=item.get("url", ""),
                                  duration_ms=round(float(item.get("duration") or 0) * 1000),
                                  download=previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3", ""),
                                  ext=".mp3"))
        return results


class PolyHaven(Source):
    id, title, kinds = "polyhaven", "Poly Haven", ("texture", "hdri")
    key_help = "no key needed"

    def search(self, transport, query, kind, limit, key=""):
        """Poly Haven lists every asset of a type; the query's words are matched here (name, tags, categories)."""
        kind = self._check_kind(kind)
        data = transport.get_json("https://api.polyhaven.com/assets", None,
                                  {"t": "textures" if kind == "texture" else "hdris"})
        words = [word for word in str(query or "").lower().split() if word]
        results = []
        for slug, item in (data.items() if isinstance(data, dict) else []):
            if not isinstance(item, dict):
                continue
            text = " ".join([slug, str(item.get("name", "")), *map(str, item.get("tags") or []),
                             *map(str, item.get("categories") or [])]).lower()
            if words and not all(word in text for word in words):
                continue
            authors = ", ".join(str(a) for a in (item.get("authors") or {}))
            name = item.get("name") or slug
            results.append(result(self.id, slug, kind, name, creator=authors, licence="CC0",
                                  licence_url=LICENCES["CC0"]["url"], thumbnail=item.get("thumbnail_url", ""),
                                  url=f"https://polyhaven.com/a/{slug}",
                                  download=f"https://api.polyhaven.com/files/{slug}", ext=".jpg"))
            if len(results) >= limit:
                break
        return results

    def download(self, transport, result, target, key=""):
        """The files list names the 1k diffuse JPG of a texture, or the tonemapped JPG of an HDRI (the .hdr itself
        is not a picture the library takes)."""
        files = transport.get_json(result.get("download") or f"https://api.polyhaven.com/files/{result['id']}")
        url = ""
        if isinstance(files, dict):
            if result.get("kind") == "hdri":
                url = (files.get("tonemapped") or {}).get("url", "")
            else:
                for channel in ("Diffuse", "diffuse", "Color", "color", "Albedo"):
                    sizes = files.get(channel) or {}
                    chosen = sizes.get("1k") or sizes.get("2k") or {}
                    url = (chosen.get("jpg") or {}).get("url", "")
                    if url:
                        break
        if not url:
            raise HubError(f"Poly Haven lists no JPG for '{result.get('title', '')}'.")
        return transport.download(url, target)


class Flaticon(Source):
    """No free API (Premium only): the owner downloads in the browser and Import From Browser Download records the
    credit the Flaticon licence asks for."""

    id, title, kinds, browser_only = "flaticon", "Flaticon", ("icon",), True
    key_help = "no API: download in the browser, then Import From Browser Download (the credit is recorded)"
    credit_template = "Icon by {author} on Flaticon"
    LICENCE = "Flaticon Free License"

    def search(self, transport, query, kind, limit, key=""):
        raise HubError("Flaticon has no free API: search it in the browser (https://www.flaticon.com/), download the "
                       "icon and use Import From Browser Download; the credit \"Icon by <author> on Flaticon\" is "
                       "recorded with it.")


SOURCES = (Pexels(), Unsplash(), Pixabay(), Openverse(), Wikimedia(), Iconify(), Freesound(), PolyHaven(), Flaticon())
BY_ID = {source.id: source for source in SOURCES}


def by_id(ident: str) -> Source:
    source = BY_ID.get(str(ident or ""))
    if source is None:
        raise HubError(f"Unknown source '{ident}'; the sources are library, {', '.join(BY_ID)}.")
    return source


def copy_file(path, target) -> Path:
    """A local file 'downloaded' into the downloads folder (browser imports, the samples)."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, target)
    return target


__all__ = ["ALL_KEYS", "BY_ID", "FakeTransport", "Flaticon", "Freesound", "HubError", "Iconify", "KINDS", "LICENCES",
           "MAX_DOWNLOAD_BYTES", "Openverse", "Pexels", "Pixabay", "PolyHaven", "PRIVATE_KEYS", "RESULT_KEYS",
           "SOURCES", "Source", "Transport", "Unsplash", "Wikimedia", "by_id", "copy_file", "normalize_licence",
           "result", "safe_name"]
