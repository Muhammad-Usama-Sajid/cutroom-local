"""One video to several platforms with ONE final approval, and the persistent publish queue (the owner's decisions
S02, S03, Q10 and Q11 of 12 November 2026; docs/PUBLISHING.md section 9). No Qt.

The order, as the owner decided it:

1. The intent, asked at the start and kept per video (``set_intent``): "export" (export only: the right file and
   its texts for each chosen platform go to a folder; nothing is uploaded), "now" (publish as soon as the owner
   approves) or "schedule" (publish at a time). The platforms are any of YouTube, TikTok, Instagram and Facebook.
2. Get ready (``start`` on the UI thread, then ``make_ready`` in a job): one package per platform (publishing.py),
   the export (once per distinct export target: Instagram's Reels are 9:16), the texts per platform - title,
   caption / description, hashtags (and YouTube's tags) - written by the AI model the video's Local / Paid / Mixed
   mode routes the task "publishing" to, within the video's budget (api.providers.for_video; the provider is made
   on the UI thread by ``texts_ready``, where a paid model asks its consent), or written on this PC from the
   transcript and the chapters when no model is available (``local_texts``); then the pre-publish checks. The
   model writes in the first of the video's title languages (the owner's answer R14, asked at the video's start;
   none stored: the transcript's language) and gives YouTube the others as localizations.
3. The approval (``approval``): the finished video, each platform's texts (editable with ``edit``), its open
   findings, where and when it goes, and the export audit's record of this video with the owner's override (R21).
   ONE ``approve`` (with the findings the owner accepts) - then nothing is asked again. The reminders include
   internal linking's (linking.py: publish the long video first, the YouTube Studio checklist); the composer keeps
   the video's link choices with ``set_links`` (series, playlist, language, localizations, caption tracks).
4. The publish queue (the releases' items in ``<data_dir>/releases.json``, written after every change): each item
   waits, is scheduled, runs, is retried or is done. YouTube publishes a schedule itself (publishAt; since 2 Nov
   2026 an unverified app may, platforms.YOUTUBE_RULES); TikTok and Instagram wait on this PC ("local": they run
   while the PC and Cutroom are on - ``wants_awake`` tells the panel to keep Windows awake with the job queue's
   KeepAwake).
   A failed upload is tried again after RETRY_AFTER_S (three times), then it waits for the owner's Retry. An item
   that was running when Cutroom closed is waiting again on the next start.

Nothing is uploaded before ``approve``: queue items exist only after it, and a queued item publishes the very file
the owner saw. Instagram and Facebook write a manual export (platforms.Meta) until the owner's Meta accounts exist.

Why not job_queue.JobQueue: its items are run by the main window (only the "export" kind exists) and its file is
the core's; a publish item needs the extension's packages, platforms and retries. Its KeepAwake is reused.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_publishing"


def _load_sibling(name: str):
    full = f"{PACKAGE}.{name}"
    module = sys.modules.get(full)
    path = HERE / f"{name}.py"
    if module is not None and getattr(module, "__file__", "") == str(path):
        return module
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Publishing package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


publishing = _load_sibling("publishing")
linking = _load_sibling("linking")
platforms = publishing.platforms
checks = publishing.checks
PublishError = publishing.PublishError

INTENTS = ("export", "now", "schedule")
INTENT_TITLES = {"export": "Export only", "now": "Publish when I approve", "schedule": "Schedule for a time"}
PRIVACY_WORDS = {"private": "private: only you can see it",
                 "unlisted": "unlisted: anyone with the link can see it",
                 "public": "public: everyone can see it"}
INTENT_WORDS = {"export": "Export only: the right file and its texts for each platform go to a folder; nothing is "
                          "uploaded.",
                "now": "Publish: when the video is finished you see it with its texts, approve once, and it is sent.",
                "schedule": "Schedule: you approve once, and it goes out at the time you choose."}
CHOOSABLE = ("youtube", "tiktok", "instagram", "facebook")
RELEASE_STATES = ("preparing", "ready", "approved", "done", "failed", "cancelled")
ITEM_STATES = ("waiting", "scheduled", "running", "retry", "done", "failed", "cancelled")
ACTIVE = ("waiting", "scheduled", "running", "retry")
ITEM_WORDS = {"waiting": "waiting to go", "scheduled": "scheduled", "running": "running", "retry": "will try again",
              "done": "done", "failed": "failed", "cancelled": "cancelled"}
RETRY_AFTER_S = (60, 300, 900)        # Three automatic tries after a failed upload; then the owner's Retry.
KEEP_AWAKE_AHEAD_S = 3600             # Windows is kept awake from an hour before a local schedule.
TEXT_TASK = publishing.TASK
FORMAT = "cutroom-publish-releases"
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()

# ----------------------------------------------------------------------------- the texts per platform
PLATFORM_RULES = {
    "youtube": "youtube: title at most 90 characters, what a viewer would search for; description two to five "
               "short paragraphs about what the viewer learns or sees (no chapters, no links); hashtags 3; tags 5 "
               "to 15 search words of one to three words each.",
    "tiktok": "tiktok: title a short hook of at most 80 characters; description one or two sentences; hashtags 3 "
              "to 5; no tags.",
    "instagram": "instagram: title a short first line of at most 80 characters; description one to three short "
                 "paragraphs; hashtags 5 to 10; no tags.",
    "facebook": "facebook: title at most 80 characters; description one to three short paragraphs; hashtags 1 to "
                "3; no tags.",
    "folder": "folder: title at most 90 characters; description two to four short paragraphs; hashtags 3; tags 5 "
              "to 10.",
}
HASHTAG_CAP = {"youtube": 15, "tiktok": 5, "instagram": 10, "facebook": 5, "folder": 10}
LOCAL_HASHTAGS = {"youtube": 3, "tiktok": 4, "instagram": 6, "facebook": 2, "folder": 3}
DESCRIPTION_CAP = {"youtube": 4500, "folder": 4500}
TEXTS_SYSTEM = ("You write what one video needs on each social platform, from its transcript and its chapters. "
                "Answer with JSON only: {\"platforms\": [{\"platform\": \"...\", \"title\": \"...\", "
                "\"description\": \"...\", \"hashtags\": [\"#...\"], \"tags\": [\"...\"]}]} with one entry for "
                "each platform asked. Be specific and honest: no clickbait, no words in capitals for effect, no "
                "links, never the characters < or >. Write in the language of the transcript. The rules per "
                "platform:\n")
TEXTS_SCHEMA = {"type": "object", "required": ["platforms"], "properties": {"platforms": {
    "type": "array", "items": {"type": "object", "required": ["platform", "title", "description", "hashtags"],
                               "properties": {"platform": {"type": "string"}, "title": {"type": "string"},
                                              "description": {"type": "string"},
                                              "hashtags": {"type": "array", "items": {"type": "string"}},
                                              "tags": {"type": "array", "items": {"type": "string"}}}}}}}
TRANSCRIPT_LANGUAGE = "Write in the language of the transcript."
# The owner's answer R14: the languages of a video's titles are asked at its start (ai_budget.VideoLedger; read with
# linking.video_languages). The first is the language the texts are written in; the others become YouTube's
# localizations (a title and description per language, linking.Linker.add_localizations).
TITLE_LANGUAGE = "Write in {name}: the language chosen for this video's titles."
LOCALIZE_RULE = ("\nyoutube also: \"localizations\": the title and the description in {names} (the video's other "
                 "title languages), one entry each: {{\"language\": \"code\", \"title\": \"...\", \"description\": "
                 "\"...\"}} with the codes {codes}. Say the same as the main title and description; never quote or "
                 "translate a Quran verse in them.")
LOCALIZED_SCHEMA = deepcopy(TEXTS_SCHEMA)
LOCALIZED_SCHEMA["properties"]["platforms"]["items"]["properties"]["localizations"] = {
    "type": "array", "items": {"type": "object", "required": ["language", "title"],
                               "properties": {"language": {"type": "string"}, "title": {"type": "string"},
                                              "description": {"type": "string"}}}}
LOCAL_SOURCE = "Written on this PC from the transcript and the chapters (no AI model was used)."
STOPWORDS = frozenset((
    "the and for that this with you your are was were have has had not but from they them their what when where "
    "which who will would there here about into just like also then than been being its it's our out can could "
    "should very really more most some such only over after before because while these those each other many "
    "much make made get got going know think want need well yeah okay all any how why him her his she he we us "
    "me my one two today now let let's i'm don't it’s you're we're that's thing things something lot little "
    "ہے ہیں کے کی کا اور میں سے کو یہ وہ نہیں پر تھا تھی ایک بھی تو ہم آپ جو کہ کر ہو گا گی "
    "في من على إلى أن ما هذا هذه التي الذي كان كانت عن مع هو هي لا").split())


def _now_text() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _words(seconds: float) -> str:
    """A local time for the owner: "2026-12-01 18:00"."""
    return datetime.fromtimestamp(float(seconds)).strftime("%Y-%m-%d %H:%M")


def keywords(text: str, count: int) -> list[str]:
    """The most frequent words of three letters or more (any script; the common small words left out), as first
    written, the first one seen winning a tie."""
    found = re.findall(r"[^\W\d_][^\W_]{2,}", str(text or ""))
    counts, first = Counter(), {}
    for word in found:
        folded = word.casefold()
        if folded in STOPWORDS:
            continue
        counts[folded] += 1
        first.setdefault(folded, (len(first), word))
    ranked = sorted(counts, key=lambda key: (-counts[key], first[key][0]))
    return [first[key][1] for key in ranked[:count]]


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?۔؟])\s+", re.sub(r"\s+", " ", str(text or "")).strip())
    return [part.strip() for part in parts if part.strip()]


def _cut(text: str, limit: int) -> str:
    """At most ``limit`` characters, cut at a word."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut or text[:limit]


def _hashtag(word: str) -> str:
    return "#" + (word[:1].upper() + word[1:] if word[:1].isascii() else word)


def local_texts(platform: str, material: str, chapters: list, working_title: str) -> dict:
    """The texts of one platform without a model: the working title (or the transcript's first sentence), the
    transcript's first sentences, the chapters' names, hashtags and tags from its most frequent words."""
    sentences = _sentences(material)
    title = str(working_title or "").strip()
    if not title or title == "My video":
        title = _cut(sentences[0], 90) if sentences else "My video"
    names = [str(item.get("title", "")) for item in chapters or [] if str(item.get("title", "")).strip()]
    names = [name for name in names if name.casefold() != "intro"]
    opening = _cut(" ".join(sentences[:2]), 300)
    if platform in ("youtube", "folder"):
        parts = [opening] if opening else []
        if names:
            parts.append("In this video: " + ", ".join(names) + ".")
        description = "\n\n".join(parts)
    else:
        description = _cut(sentences[0] if sentences and sentences[0] != title else " ".join(sentences[1:2]), 220)
    words = keywords(f"{title} {material} {' '.join(names)}", 10)
    hashtags = publishing.clean_hashtags([_hashtag(word) for word in words[:LOCAL_HASHTAGS.get(platform, 3)]])
    tags = publishing.clean_tags(words[:10]) if platform in ("youtube", "folder") else []
    return {"title": re.sub(r"[<>]", "", title)[:100], "description": re.sub(r"[<>]", "", description),
            "hashtags": hashtags, "tags": tags}


def clean_texts(platform: str, answer: dict) -> dict:
    """A model's texts for one platform held to the platform's shape: no < >, the title 100 characters, the hashtags
    and tags cleaned and capped."""
    title = re.sub(r"[<>]", "", re.sub(r"\s+", " ", str(answer.get("title") or ""))).strip()[:100]
    description = re.sub(r"[<>]", "", str(answer.get("description") or "")).strip()
    description = description[:DESCRIPTION_CAP.get(platform, 1800)]
    hashtags = publishing.clean_hashtags(answer.get("hashtags") or [])[:HASHTAG_CAP.get(platform, 10)]
    tags = publishing.clean_tags(answer.get("tags") or [])[:15] if platform in ("youtube", "folder") else []
    return {"title": title, "description": description, "hashtags": hashtags, "tags": tags}


def _localizations(item: dict, others: list[str]) -> dict:
    """{code: {"title", "description"}} of a model's YouTube entry, only in the languages asked (``others``), held to
    YouTube's limits; an entry without a title is left out."""
    found = {}
    for entry in item.get("localizations") or [] if isinstance(item.get("localizations"), list) else []:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("language") or "").strip().lower()
        texts = clean_texts("youtube", entry)
        if code in others and code not in found and texts["title"]:
            found[code] = {"title": texts["title"], "description": texts["description"]}
    return found


def write_texts(platform_ids, material: str, chapters: list, working_title: str, duration_ms: int,
                provider=None, languages=None) -> tuple[dict, str]:
    """({platform: {"title", "description", "hashtags", "tags"}}, where the texts came from). One request to the
    model for every platform; a platform the model left out, or a model that failed, gets the local texts.
    ``languages``: the video's title languages (R14; linking.video_languages, the first the main one) - the model
    writes in the first, and YouTube's entry gets "localizations" ({code: {"title", "description"}}) in the
    others. None or []: the language of the transcript, as before."""
    platform_ids = list(dict.fromkeys(platform_ids))
    languages = [code for code in dict.fromkeys(languages or []) if code in linking.LANGUAGES]
    others = languages[1:] if "youtube" in platform_ids else []
    written, notes = {}, ""
    if provider is not None and str(material or "").strip():
        rules = "\n".join(PLATFORM_RULES.get(ident, PLATFORM_RULES["folder"]) for ident in platform_ids)
        system, schema = TEXTS_SYSTEM, TEXTS_SCHEMA
        if languages:
            system = system.replace(TRANSCRIPT_LANGUAGE, TITLE_LANGUAGE.format(name=linking.LANGUAGES[languages[0]]))
        if others:
            names = " and ".join(linking.LANGUAGES[code] for code in others)
            rules += LOCALIZE_RULE.format(names=names, codes=", ".join(others))
            schema = LOCALIZED_SCHEMA
        chapter_lines = publishing.chapters_text(chapters)
        prompt = (f"Platforms: {', '.join(platform_ids)}. The video is {checks.clock(duration_ms)} long; its working "
                  f"title is '{working_title}'." + (f"\nIts chapters:\n{chapter_lines}" if chapter_lines else "")
                  + f"\n\nTranscript:\n{str(material)[:publishing.TRANSCRIPT_CHARS]}")
        try:
            answer = provider.complete_json(system + rules, prompt, schema)
        except InterruptedError as error:   # The video's budget stopped the paid request (ai_budget.BudgetStop).
            notes = f"{str(error).strip()} The texts were written on this PC instead."
        except (ValueError, RuntimeError, OSError) as error:
            notes = f"The AI model did not answer ({str(error).strip()[:160]}); the texts were written on this PC."
        else:
            for item in (answer or {}).get("platforms", []) if isinstance(answer, dict) else []:
                ident = str((item or {}).get("platform", "")).strip().lower() if isinstance(item, dict) else ""
                if ident in platform_ids and ident not in written:
                    texts = clean_texts(ident, item)
                    if texts["title"] or texts["description"]:
                        written[ident] = texts
                        if ident == "youtube" and others and _localizations(item, others):
                            texts["localizations"] = _localizations(item, others)
    missing = [ident for ident in platform_ids if ident not in written]
    for ident in missing:
        written[ident] = local_texts(ident, material, chapters, working_title)
    if provider is None or not str(material or "").strip():
        source = LOCAL_SOURCE if str(material or "").strip() else \
            "There is no transcript or caption yet: the texts start from the title only (no AI model was used)."
    elif notes:
        source = notes
    elif missing:
        source = (f"Written by the AI model; {', '.join(missing)} written on this PC (the model left "
                  f"{'it' if len(missing) == 1 else 'them'} out).")
    else:
        source = "Written by the AI model of this video's AI mode."
    left = [code for code in others if code not in (written.get("youtube") or {}).get("localizations", {})]
    if left:
        names = " and ".join(linking.LANGUAGES[code] for code in left)
        source += (f" No YouTube title in {names} was written: type it in the links, under Titles in other "
                   "languages.")
    return written, source


# ----------------------------------------------------------------------------- the store
class ReleaseStore:
    """releases.json in the extension's data folder: the releases with their queue items, written atomically after
    every change, one lock per file (the panel reads while a job writes)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "releases.json"
        key = os.path.normcase(str(self.path))
        with _LOCKS_GUARD:
            self.lock = _LOCKS.setdefault(key, threading.RLock())

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            return []
        return [item for item in data.get("releases", []) if isinstance(item, dict) and item.get("id")]

    def _write(self, releases: list[dict]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".releases.{uuid.uuid4().hex[:8]}.tmp")
        try:
            temporary.write_text(json.dumps({"format": FORMAT, "version": 1, "releases": releases}, indent=1,
                                            ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            raise PublishError(f"The publish queue could not be saved ({error}); check the free disk space.") \
                from error
        finally:
            temporary.unlink(missing_ok=True)

    def all(self) -> list[dict]:
        with self.lock:
            return self._read()

    def get(self, release_id: str) -> dict:
        with self.lock:
            for release in self._read():
                if release["id"] == release_id:
                    return release
        raise PublishError("That publish plan is no longer in the queue; get the video ready again.")

    def add(self, release: dict) -> dict:
        with self.lock:
            releases = self._read()
            releases.append(release)
            self._write(releases)
        return deepcopy(release)

    def change(self, release_id: str, function) -> dict:
        """``function(release)`` changes the release in place (under the lock); the release is saved and returned."""
        with self.lock:
            releases = self._read()
            for release in releases:
                if release["id"] == release_id:
                    function(release)
                    release["updated"] = _now_text()
                    self._write(releases)
                    return deepcopy(release)
        raise PublishError("That publish plan is no longer in the queue; get the video ready again.")

    def update(self, release_id: str, **changes) -> dict:
        return self.change(release_id, lambda release: release.update(deepcopy(changes)))

    def update_item(self, release_id: str, platform: str, **changes) -> dict:
        def apply(release):
            item = next((entry for entry in release.get("items", []) if entry.get("platform") == platform), None)
            if item is None:
                raise PublishError(f"The plan has no {platform} item.")
            item.update(deepcopy(changes))
        return self.change(release_id, apply)

    def recover(self) -> int:
        """Items that were running when Cutroom closed wait again (with a note); returns how many."""
        with self.lock:
            releases = self._read()
            count = 0
            for release in releases:
                for item in release.get("items", []):
                    if item.get("status") == "running":
                        item.update(status="waiting", run_at=0, interrupted=True,
                                    message="Cutroom closed while this was running; it goes again.")
                        count += 1
            if count:
                self._write(releases)
            return count


# ----------------------------------------------------------------------------- the releases
class Releases:
    """The plan of one video to its platforms and the queue, on the extension's ``pub`` (publishing.Publisher)."""

    def __init__(self, pub, *, clock=time.time):
        self.pub = pub
        self.clock = clock
        self._writer = None            # The provider texts_ready made on the UI thread (None: the local texts).
        self._writer_note = ""
        self._recovered: set[str] = set()

    # -- the store and the video ------------------------------------------------------------------
    def store(self, editor=None) -> ReleaseStore:
        store = ReleaseStore(self.pub.view(editor).data_dir)
        if store.path.as_posix() not in self._recovered:
            self._recovered.add(store.path.as_posix())
            store.recover()
        return store

    def video(self, editor=None) -> tuple[str, str]:
        """(the open video's project id, its name)."""
        project = self.pub.view(editor).project()
        return str(getattr(project, "id", "") or ""), str(getattr(project, "name", "") or "")

    # -- 1. the intent, per video -----------------------------------------------------------------
    def _intents(self) -> dict:
        stored = self.pub.api.settings.get("intents", {}) or {}
        return dict(stored) if isinstance(stored, dict) else {}

    def intent(self, editor=None, project_id: str | None = None) -> dict | None:
        """The publishing intent chosen for this video ({"intent", "platforms", "schedule", "privacy", "ai_media",
        "asked"}), None when it was not asked yet. An older record reads as private and automatic."""
        key = project_id if project_id is not None else self.video(editor)[0]
        found = self._intents().get(key)
        if not (isinstance(found, dict) and found.get("intent") in INTENTS):
            return None
        return {"privacy": "private", "ai_media": "auto", **found}

    def set_intent(self, intent: str, platform_ids, schedule: str = "", editor=None,
                   project_id: str | None = None, *, privacy: str = "private", ai_media="auto") -> dict:
        """Keep what should happen with this video when it is finished: the intent, the platforms, for a schedule
        the time (at least 15 minutes ahead), who may see it (private by default; YouTube honours it since 2 Nov
        2026, TikTok keeps it private until its app audit) and the AI-made label (auto, yes or no)."""
        if privacy not in publishing.PRIVACY:
            raise PublishError(f"Who can see it is private, unlisted or public, not '{privacy}'.")
        ai_media = publishing._ai_media(ai_media)
        if intent not in INTENTS:
            raise PublishError("Choose Export only, Publish when I approve, or Schedule for a time.")
        chosen = [str(ident) for ident in platform_ids or []]
        unknown = [ident for ident in chosen if ident not in CHOOSABLE]
        if unknown:
            raise PublishError(f"The platforms are YouTube, TikTok, Instagram and Facebook, not {unknown[0]}.")
        chosen = [ident for ident in CHOOSABLE if ident in chosen]
        if intent != "export" and not chosen:
            raise PublishError("Choose at least one platform to publish to.")
        when = publishing.parse_schedule(schedule) if intent == "schedule" else ""
        if intent == "schedule" and not when:
            raise PublishError("Choose the date and time to publish at.")
        key = project_id if project_id is not None else self.video(editor)[0]
        record = {"intent": intent, "platforms": chosen, "schedule": when, "privacy": privacy, "ai_media": ai_media,
                  "asked": _now_text()}
        intents = self._intents()
        intents[key] = record
        self.pub.api.settings.set("intents", intents)
        return dict(record)

    # -- 1b. the links of this video (internal linking, linking.py) ---------------------------------
    def _open_sequence(self, editor=None) -> tuple:
        view = self.pub.view(editor)
        project = view.project()
        return view, project, str(getattr(project, "id", "") or ""), str(view.sequence(project).get("name", "") or "")

    def links(self, editor=None) -> dict:
        """The open video's links for the composer (UI thread): what it was made from or what was made from it in
        a sentence, and the owner's choices (series, part, playlist, language, titles in other languages, caption
        tracks, links added to older videos)."""
        view, project, project_id, sequence = self._open_sequence(editor)
        return self.pub.linking.summary(view, project, project_id, sequence)

    def set_links(self, values: dict, editor=None) -> dict:
        """Keep the owner's link choices for the open video (the composer's Save); a sentence when one is wrong.
        Ticking a playlist, a caption track or links asks YouTube's youtube.force-ssl at the next sign-in."""
        view, project, project_id, sequence = self._open_sequence(editor)
        self.pub.linking.sync(view, project, project_id)
        return self.pub.linking.set_options(view, project_id, sequence, values)

    # -- 2. get ready -----------------------------------------------------------------------------
    def current(self, editor=None, project_id: str | None = None) -> dict | None:
        """This video's newest plan that is not finished or cancelled (preparing, ready or approved)."""
        key = project_id if project_id is not None else self.video(editor)[0]
        found = [release for release in self.store(editor).all() if release.get("project_id") == key
                 and release.get("state") in ("preparing", "ready", "approved")]
        return deepcopy(max(found, key=lambda release: release.get("created", ""))) if found else None

    def start(self, editor=None) -> dict:
        """The plan of this video from its intent (UI thread): one package per platform, nothing exported yet. An
        earlier plan of the video that was never approved is replaced."""
        project_id, name = self.video(editor)
        chosen = self.intent(editor, project_id)
        if chosen is None:
            raise PublishError("First choose what happens with this video: Export only, Publish when I approve, or "
                               "Schedule for a time.")
        if chosen["intent"] == "schedule":
            publishing.parse_schedule(chosen["schedule"])   # Still at least 15 minutes ahead?
        old = self.current(editor, project_id)
        if old is not None and old["state"] == "approved":
            raise PublishError("This video's approved plan is still in the publish queue; cancel it there first.")
        if old is not None:
            self.cancel(old["id"], editor)
        targets = chosen["platforms"] or ["folder"]
        packages = {}
        for ident in targets:
            options = {"privacy": chosen["privacy"], "ai_media": chosen["ai_media"]}
            if ident == "youtube" and chosen["intent"] == "schedule" and self._by_platform("youtube"):
                options["schedule"] = chosen["schedule"]   # YouTube publishes at the time itself (publishAt).
            packages[ident] = self.pub.prepare(ident, options, editor=editor)["id"]
        release = {"id": uuid.uuid4().hex[:12], "project_id": project_id, "project": name,
                   "intent": chosen["intent"], "platforms": list(targets), "schedule": chosen["schedule"],
                   "packages": packages, "items": [], "state": "preparing", "texts_source": "", "video": "",
                   "error": "", "approval": {}, "created": _now_text(), "updated": _now_text()}
        return self.store(editor).add(release)

    def texts_ready(self) -> str:
        """On the UI thread, before make_ready's job: the provider of the task "publishing" for this video's Local
        / Paid / Mixed mode and budget (api.providers.for_video: the mode is asked once per video, a paid model
        asks its consent here). No routing in this Cutroom, a refusal or no model: the local texts (nothing is
        paid). Returns the words for the panel."""
        self._writer, self._writer_note = None, ""
        providers = getattr(self.pub.api, "providers", None)
        for_video = getattr(providers, "for_video", None)
        if not callable(for_video):
            self._writer_note = ("This Cutroom cannot route the texts through the video's AI mode; they are written "
                                 "on this PC.")
            return self._writer_note
        try:
            made = for_video(TEXT_TASK)
        except ValueError as error:
            self._writer_note = f"{str(error).strip()} The texts are written on this PC."
            return self._writer_note
        choice = made.get("choice") or {}
        if str(choice.get("provider", "")) in ("", "none"):
            self._writer_note = "No AI model is set for this task; the texts are written on this PC."
            return self._writer_note
        self._writer = made.get("provider")
        where = "paid AI, within this video's budget" if made.get("leaves_pc") else "AI on this PC"
        self._writer_note = f"The texts are written by {made.get('title') or choice.get('provider')} ({where})."
        return self._writer_note

    def make_ready(self, release_id: str, progress=None, cancel=None, editor=None) -> dict:
        """The job of Get ready: the export (once per export target), the texts per platform, the checks. The
        plan is then "ready" for the owner's approval; nothing is uploaded."""
        view = self.pub.view(editor)
        store = self.store(editor)
        packages = publishing.PackageStore(view.data_dir)
        release = store.get(release_id)
        if release["state"] != "preparing":
            raise PublishError("This plan is ready already; approve it, or get the video ready again.")
        ids = dict(release["packages"])
        try:
            exported: dict[str, str] = {}
            count = max(1, len(ids))
            for index, (ident, package_id) in enumerate(ids.items()):
                publishing._stop_if_cancelled(cancel)
                package = packages.get(package_id)
                key = json.dumps(self.pub._export_settings(package), sort_keys=True)
                if key in exported and Path(exported[key]).is_file():
                    packages.update(package_id, file=exported[key], exported_at=_now_text(), state="exported",
                                    export_error="", error="")
                    continue
                written = self.pub.export(package_id, publishing._scaled(progress, 70 * index / count, 70 / count,
                                                                           f"Exporting the video for {ident}"),
                                          cancel, editor=editor)
                exported[key] = str(written)
            publishing._report(progress, 72, "Writing the titles, captions and hashtags...")
            first = packages.get(next(iter(ids.values())))
            material = str(first.get("transcript") or "").strip()
            if not material:
                captions = (first.get("facts") or {}).get("captions") or []
                material = "\n".join(str(item.get("text", "")) for item in captions
                                     if str(item.get("text", "")).strip())
            languages = linking.video_languages(view, release["project_id"])["title"]   # R14
            written_texts, source = write_texts(list(ids), material, first.get("chapters") or [],
                                                str(first.get("title") or ""), int(first.get("duration_ms") or 0),
                                                self._writer, languages)
            for ident, package_id in ids.items():
                package = packages.get(package_id)
                texts = written_texts[ident]
                hashtags = publishing.clean_hashtags(list(package.get("hashtags") or []) + texts["hashtags"])
                packages.update(package_id, title=texts["title"] or package["title"],
                                description=texts["description"], hashtags=hashtags[:max(len(package.get(
                                    "hashtags") or []), HASHTAG_CAP.get(ident, 10))], tags=texts["tags"])
                if texts.get("localizations"):   # YouTube's titles in the video's other title languages (R14).
                    packages.update(package_id, link=self.pub.linking.add_localizations(
                        view, packages.get(package_id), texts["localizations"]))
            for index, package_id in enumerate(ids.values()):
                publishing._stop_if_cancelled(cancel)
                self.pub.check(package_id, publishing._scaled(progress, 80 + 20 * index / count, 20 / count,
                                                             "Checking"), cancel, editor=editor)
        except InterruptedError:
            store.update(release_id, error="Cancelled while getting ready; press Get it ready again.")
            raise
        except PublishError as error:
            store.update(release_id, error=str(error))
            raise
        source = " ".join(part for part in (self._writer_note if self._writer is None else "", source) if part)
        video = next(iter(exported.values()), "")
        return store.update(release_id, state="ready", texts_source=source, video=video, error="")

    # -- 3. the approval --------------------------------------------------------------------------
    def schedule_words(self, release: dict, ident: str) -> str:
        """Where and when a platform's item goes, in words."""
        intent = release.get("intent")
        title = self.pub.platform(ident).title if ident != "folder" else "the folder"
        if intent == "export":
            return f"Written to a folder for {title}; nothing is uploaded."
        platform = self.pub.platform(ident)
        if getattr(platform, "manual", False) and not getattr(platform, "live", False):
            when = f", to post at {self._when(release['schedule'])}" if intent == "schedule" else ""
            return (f"{platform.title}: {platform.PENDING.lower()}, so the video and its caption are written to a "
                    f"folder for you to post by hand{when}.")
        if intent == "now":
            return f"Sent to {title} as soon as you approve."
        if self._by_platform(ident):
            return f"Sent to {title} now; {title} publishes it at {self._when(release['schedule'])}."
        return (f"Cutroom sends it to {title} at {self._when(release['schedule'])}, while this PC and Cutroom are "
                "on.")

    def privacy_words(self, release: dict, ident: str, package: dict) -> str:
        """Who can see the upload, in words (YouTube and TikTok; "" for the others and for Export only)."""
        if release.get("intent") == "export" or ident not in ("youtube", "tiktok"):
            return ""
        if self.pub.private_only(ident):
            return (f"Who can see it: private - {self.pub.platform(ident).title} keeps it private until its app "
                    "audit passes.")
        if ident == "youtube" and release.get("intent") == "schedule":
            return "Who can see it: private until the time above, then public."
        privacy = str(package.get("privacy") or "private")
        return f"Who can see it: {PRIVACY_WORDS.get(privacy, privacy)}."

    @staticmethod
    def ai_words(ident: str, package: dict) -> str:
        """The AI-made label as it will be sent, in words."""
        on = checks.ai_label(package, package.get("facts") or {})
        label = checks.LABEL_WORDS.get(ident, "the AI-made label")
        return f"AI-made label: {'on' if on else 'off'} - {label}."

    @staticmethod
    def _when(schedule: str) -> str:
        try:
            return datetime.fromisoformat(schedule).astimezone().strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            return str(schedule or "")

    def _by_platform(self, ident: str) -> bool:
        """Whether the platform publishes a schedule itself: YouTube (publishAt; since 2 Nov 2026 an unverified app
        may too - platforms.YOUTUBE_RULES); Facebook once live."""
        if ident == "youtube":
            return not self.pub.private_only("youtube")
        platform = self.pub.platform(ident)
        return getattr(platform, "scheduling", lambda: "local")() == "platform"

    def audit_words(self, record: dict | None) -> str:
        """The export audit's record of this video in one sentence, with the owner's override (decision R21)."""
        if not record:
            return "The export audit has no record of this video yet."
        left = "; ".join(str(item.get("text", "")) for item in record.get("left") or [] if item.get("text"))
        when = str(record.get("time", ""))
        if record.get("override"):
            override = record["override"]
            return (f"The export audit of {when} still found: {left or 'problems'}. You kept that export anyway on "
                    f"{override.get('time', '')} (a recorded override).")
        if record.get("status") in ("passed", "repaired"):
            return f"The export audit of {when} passed{' after its repair' if record['status'] == 'repaired' else ''}."
        if left:
            return f"The export audit of {when} warned: {left}."
        return f"The export audit of {when}: {record.get('status', 'no result')}."

    def approval(self, release_id: str, editor=None) -> dict:
        """What the final approval shows: the finished video, each platform's texts, open findings and schedule,
        the export audit's record of this video with the override, the button's words."""
        view = self.pub.view(editor)
        release = self.store(editor).get(release_id)
        packages = publishing.PackageStore(view.data_dir)
        rows = []
        for ident, package_id in release["packages"].items():
            package = packages.get(package_id)
            findings = [item for item in package.get("findings") or [] if not item.get("ok")]
            reminders = [str(item.get("message", "")) for item in package.get("findings") or []
                         if item.get("reminder")]
            rows.append({"platform": ident, "title_words": self.pub.platform(ident).title if ident != "folder"
                         else "Folder", "package_id": package_id, "title": package.get("title", ""),
                         "description": package.get("description", ""),
                         "hashtags": list(package.get("hashtags") or []), "tags": list(package.get("tags") or []),
                         "findings": findings, "target": package.get("target", ""), "file": package.get("file", ""),
                         "when": self.schedule_words(release, ident), "reminders": reminders,
                         "privacy_words": self.privacy_words(release, ident, package),
                         "ai_words": self.ai_words(ident, package),
                         # YouTube's titles in the video's other languages, as they will be sent (R14).
                         "localizations": deepcopy(((package.get("link") or {}).get("options") or {}).get(
                             "localizations") or {}) if ident == "youtube" else {},
                         "caption": publishing.tiktok_caption(package) if ident in platforms.CAPTION_PLATFORMS
                         else ""})
        audits = view.export_audits(release["project_id"])
        audit = audits[0] if audits else None
        button = {"export": "Approve and export", "now": "Approve and publish",
                  "schedule": "Approve and schedule"}[release["intent"]]
        first = packages.get(next(iter(release["packages"].values())))
        return {"release": deepcopy(release), "video": release.get("video", ""),
                "duration_ms": int(first.get("duration_ms") or 0), "rows": rows, "audit": audit,
                "audit_words": self.audit_words(audit), "texts_source": release.get("texts_source", ""),
                "button": button, "intent_words": INTENT_WORDS[release["intent"]]}

    def edit(self, release_id: str, platform: str, values: dict, editor=None) -> dict:
        """The owner's change to one platform's texts before the approval (title, description, hashtags, tags)."""
        release = self.store(editor).get(release_id)
        if release["state"] != "ready":
            raise PublishError("Only a plan waiting for your approval can change.")
        package_id = release["packages"].get(platform)
        if not package_id:
            raise PublishError(f"The plan has no {platform} package.")
        options = {key: values[key] for key in ("title", "description", "hashtags", "tags") if key in values}
        return self.pub.update(package_id, options, editor)

    def approve(self, release_id: str, upload_anyway: dict | None = None, editor=None) -> dict:
        """The ONE final approval (UI thread). Refused, with nothing approved, while a finding is open that the
        owner did not accept (never the content policy) or an online platform is not signed in. Then the queue
        items exist: they run without asking again."""
        view = self.pub.view(editor)
        store = self.store(editor)
        packages = publishing.PackageStore(view.data_dir)
        release = store.get(release_id)
        if release["state"] != "ready":
            raise PublishError("This plan is not waiting for an approval.")
        accepted = {ident: [str(item) for item in ids or []] for ident, ids in (upload_anyway or {}).items()}
        now = self.clock()
        run_at = 0.0
        if release["intent"] == "schedule":
            moment = datetime.fromisoformat(release["schedule"])
            run_at = moment.timestamp()
            if run_at <= now:
                raise PublishError("The time to publish has passed; choose a new time and get the video ready again.")
        for ident, package_id in release["packages"].items():
            package = packages.get(package_id)
            stopping = checks.blocking(package.get("findings") or [], accepted.get(ident, []))
            title = self.pub.platform(ident).title if ident != "folder" else "The folder"
            if stopping:
                first = stopping[0]
                tail = ("It cannot be overridden: fix it and get the video ready again."
                        if not first.get("overridable", True) else "Fix it, or tick Upload anyway for it.")
                raise PublishError(f"Not approved: {title}: {first['message']} {tail}")
            platform = self.pub.platform(ident)
            if release["intent"] != "export" and platform.needs_sign_in:
                if not platform.has_client():
                    raise PublishError(f"Not approved: set up the {platform.title} app keys first (Accounts).")
                platform.account(package.get("channel", ""))   # Signed in? A sentence when not.
        audits = view.export_audits(release["project_id"])
        audit = audits[0] if audits else None
        items = []
        for ident, package_id in release["packages"].items():
            platform = self.pub.platform(ident)
            changes = {"approved": True, "upload_anyway": accepted.get(ident, [])}
            manual = getattr(platform, "manual", False) and not getattr(platform, "live", False)
            if release["intent"] == "export":
                kind, status, at, how = "folder", "waiting", 0.0, "folder"
            elif manual:
                kind, status, at, how = "manual", "waiting", 0.0, "manual"
                changes["post_at"] = self._when(release["schedule"]) if release["intent"] == "schedule" else ""
            elif release["intent"] == "schedule" and not self._by_platform(ident):
                kind, status, at, how = "upload", "scheduled", run_at, "local"
                changes["schedule"] = ""
            else:
                kind, status, at = "upload", "waiting", 0.0
                how = "platform" if release["intent"] == "schedule" else "now"
                changes["schedule"] = release["schedule"] if how == "platform" else ""
            packages.update(package_id, **changes)
            items.append({"platform": ident, "package_id": package_id, "kind": kind, "status": status,
                          "run_at": at, "schedule": how, "attempts": 0, "message": "", "error": "", "url": "",
                          "folder": "", "started": "", "finished": "", "interrupted": False})
        approval = {"time": _now_text(), "by": "owner", "upload_anyway": accepted,
                    "audit": {"id": (audit or {}).get("id", ""), "status": (audit or {}).get("status", ""),
                              "override": deepcopy((audit or {}).get("override"))},
                    "audit_words": self.audit_words(audit)}
        return store.update(release_id, state="approved", items=items, approval=approval)

    def cancel(self, release_id: str, editor=None) -> dict:
        """Cancel a plan: one waiting for its approval goes with its packages; an approved one stops every item
        that has not run (a running one finishes)."""
        store = self.store(editor)
        release = store.get(release_id)
        if release["state"] in ("preparing", "ready"):
            for package_id in release["packages"].values():
                try:
                    self.pub.remove(package_id, editor)
                except PublishError:
                    pass

        def apply(record):
            record["state"] = "cancelled" if record["state"] in ("preparing", "ready") else record["state"]
            for item in record.get("items", []):
                if item["status"] in ("waiting", "scheduled", "retry"):
                    item.update(status="cancelled", message="Cancelled by you.")
            self._settle(record)
        return store.change(release_id, apply)

    # -- 4. the queue -----------------------------------------------------------------------------
    def queue(self, editor=None) -> list[dict]:
        """Every item of every approved plan, with its plan's video and intent: active ones first by their time,
        then the finished ones, newest first."""
        listed = []
        for release in self.store(editor).all():
            for item in release.get("items", []):
                listed.append({**deepcopy(item), "release_id": release["id"], "project": release.get("project", ""),
                               "intent": release.get("intent", ""), "release_state": release.get("state", "")})
        active = sorted((item for item in listed if item["status"] in ACTIVE),
                        key=lambda item: (item["status"] != "running", float(item.get("run_at") or 0)))
        finished = sorted((item for item in listed if item["status"] not in ACTIVE),
                          key=lambda item: item.get("finished", ""), reverse=True)
        return active + finished

    def item_words(self, item: dict) -> str:
        """One queue line: the platform, the video, the state and when / why."""
        title = self.pub.platform(item["platform"]).title if item["platform"] != "folder" else "Folder"
        words = f"{title} - {item.get('project') or 'video'}: {ITEM_WORDS.get(item['status'], item['status'])}"
        if item["status"] == "scheduled" and item.get("run_at"):
            words += f" for {_words(item['run_at'])} (sent by this PC)"
        elif item["status"] == "retry" and item.get("run_at"):
            words += f" at {_words(item['run_at'])} (try {int(item.get('attempts') or 0) + 1})"
        elif item["status"] == "done":
            for extra in (item.get("message"), item.get("url") or item.get("folder")):
                words += f" - {extra}" if extra else ""
        if item["status"] in ("failed", "retry", "cancelled") and item.get("error"):
            words += f" - {item['error']}"
        return words

    def next_due(self, editor=None) -> tuple[str, str] | None:
        """(release id, platform) of the item to run now, or None (one item runs at a time)."""
        now = self.clock()
        items = self.queue(editor)
        if any(item["status"] == "running" for item in items):
            return None
        for item in items:
            if item["status"] == "waiting" or (item["status"] in ("scheduled", "retry")
                                               and float(item.get("run_at") or 0) <= now):
                return item["release_id"], item["platform"]
        return None

    def wants_awake(self, editor=None) -> bool:
        """Whether Windows should stay awake: an item runs or waits, or a local schedule or a retry is due within
        the hour (the job queue's KeepAwake; Cutroom never wakes a sleeping PC)."""
        now = self.clock()
        for item in self.queue(editor):
            if item["status"] in ("running", "waiting"):
                return True
            if item["status"] in ("scheduled", "retry") and float(item.get("run_at") or 0) - now <= KEEP_AWAKE_AHEAD_S:
                return True
        return False

    def run_item(self, release_id: str, platform: str, progress=None, cancel=None, editor=None) -> dict:
        """Run one queue item (in a job): the folder written, the manual export written, or the upload (the
        approved file, the owner's accepted findings). A failed upload is tried again later (RETRY_AFTER_S), then
        waits for Retry. Returns the item with a "notice" sentence for the owner."""
        store = self.store(editor)
        release = store.get(release_id)
        if release["state"] != "approved":
            raise PublishError("Only an approved plan runs.")
        item = next((entry for entry in release["items"] if entry["platform"] == platform), None)
        if item is None:
            raise PublishError(f"The plan has no {platform} item.")
        attempts = int(item.get("attempts") or 0) + 1
        store.update_item(release_id, platform, status="running", attempts=attempts, started=_now_text(),
                          message="", error="", interrupted=False)
        packages = publishing.PackageStore(self.pub.view(editor).data_dir)
        package_id = item["package_id"]
        title = self.pub.platform(platform).title if platform != "folder" else "The folder"
        try:
            if item["kind"] == "folder":
                folder = self.pub.write_folder(package_id, progress, cancel, editor=editor)
                result = {"url": "", "folder": folder}
                packages.update(package_id, folder=folder)
            else:
                package = packages.get(package_id)
                if package["state"] == "failed":
                    result = self.pub.retry(package_id, progress, cancel, editor=editor)
                else:
                    result = self.pub.publish(package_id, package.get("upload_anyway", []), progress, cancel, editor,
                                              reuse_export=True)
        except InterruptedError:
            changed = self._finish(store, release_id, platform, status="cancelled",
                                   error="Cancelled; press Retry to send it again.")
            changed["notice"] = f"{title}: cancelled."
            return changed
        except PublishError as error:
            message = str(error)
            package = packages.get(package_id)
            if package.get("state") == "failed" and attempts <= len(RETRY_AFTER_S):
                at = self.clock() + RETRY_AFTER_S[attempts - 1]
                changed = self._finish(store, release_id, platform, status="retry", run_at=at, error=message,
                                       finished="")
                changed["notice"] = f"{title}: {message} Cutroom tries again at {_words(at)}."
            else:
                changed = self._finish(store, release_id, platform, status="failed", error=message)
                changed["notice"] = f"{title}: {message} Press Retry in the publish queue."
            return changed
        changed = self._finish(store, release_id, platform, status="done", url=str(result.get("url", "")),
                               folder=str(result.get("folder", "")), error="",
                               message="Written for you to post by hand." if item["kind"] == "manual" else "")
        where = changed.get("url") or changed.get("folder") or ""
        verb = {"folder": "written to a folder", "manual": "written for you to post by hand"}.get(item["kind"],
                                                                                                  "published")
        changed["notice"] = f"{title}: {verb}{f' ({where})' if where else ''}."
        return changed

    def _finish(self, store: ReleaseStore, release_id: str, platform: str, **changes) -> dict:
        changes.setdefault("finished", _now_text())

        def apply(release):
            item = next(entry for entry in release["items"] if entry["platform"] == platform)
            item.update(changes)
            self._settle(release)
        release = store.change(release_id, apply)
        item = next(entry for entry in release["items"] if entry["platform"] == platform)
        return {**item, "release_id": release_id, "project": release.get("project", "")}

    @staticmethod
    def _settle(release: dict) -> None:
        """An approved plan whose items all finished is done (or failed when one failed)."""
        items = release.get("items", [])
        if release.get("state") == "approved" and items and all(item["status"] not in ACTIVE for item in items):
            release["state"] = "failed" if any(item["status"] == "failed" for item in items) else "done"

    def retry(self, release_id: str, platform: str, editor=None) -> dict:
        """The owner's Retry: a failed, cancelled or waiting-to-retry item goes again at once (three new tries)."""
        def apply(release):
            item = next((entry for entry in release.get("items", []) if entry["platform"] == platform), None)
            if item is None or item["status"] not in ("failed", "cancelled", "retry"):
                raise PublishError("Only a failed, cancelled or retrying item can be retried.")
            item.update(status="waiting", run_at=0, attempts=0, error="", message="", finished="")
            if release["state"] in ("done", "failed"):
                release["state"] = "approved"
        return self.store(editor).change(release_id, apply)

    def cancel_item(self, release_id: str, platform: str, editor=None) -> dict:
        """Take one item out of the queue before it runs (a running one finishes)."""
        def apply(release):
            item = next((entry for entry in release.get("items", []) if entry["platform"] == platform), None)
            if item is None or item["status"] not in ("waiting", "scheduled", "retry"):
                raise PublishError("Only an item that has not started can be cancelled.")
            item.update(status="cancelled", message="Cancelled by you.", finished=_now_text())
            self._settle(release)
        return self.store(editor).change(release_id, apply)


__all__ = ["ACTIVE", "CHOOSABLE", "INTENTS", "INTENT_TITLES", "INTENT_WORDS", "ITEM_STATES", "KEEP_AWAKE_AHEAD_S",
           "LOCAL_SOURCE", "RELEASE_STATES", "RETRY_AFTER_S", "ReleaseStore", "Releases", "clean_texts", "keywords",
           "local_texts", "write_texts"]
