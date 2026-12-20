"""The paid add-ons Cutroom can connect, in one registry (Settings > Connections; the owner's request of 13 November
2026: "if the user wants, they connect it and activate the paid part; otherwise everything works free"; deep
research report 07, rank 1, and the combined report's section 3).

  Registry   SERVICES: one Service per paid service the research recommends, grouped by job (GROUPS: Plans and
             vision, Transcription, Voice, Translation, Backup). Each says what it is for in Cutroom, its price
             (price_line: from model_catalog's dated rows where the model is listed there, else from PRICES below,
             each with the date it was read and its source), what leaves this PC, the free path Cutroom uses
             without it (``fallback``) and the features it switches on, each with its own free path.
  Live       Only services Cutroom already calls can be connected: Gemini, Claude and OpenAI (ai_providers). Their
             key is the one Auto Edit > Model Settings uses (AISettings.key / set_key, kept by secret_store in
             Windows Credential Manager), and Test is ai_providers.check_key - the model list, then one tiny request,
             every failure in plain words, the key never shown.
  Coming     Every other service is listed as "coming": no key field and no test, because Cutroom does not call it
             yet and an API call that cannot be tested offline is not invented here.
  Status     not connected / connected / key failed (the last Test said the key does not work) / over budget (the
             open video uses this service and has spent its whole budget, ai_budget.VideoLedger) / coming. The last
             Test is kept in <data>/ai/connections.json: its kind and date, never the key.
  Spending   month_spent(): what the paid requests of every video cost this month, per provider, from the video
             ledgers (<data>/ai/budgets).

Nothing here sends anything by itself: only Test sends, when the owner presses it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import time

import ai_budget
import ai_providers
import model_catalog

CHECKED = "2026-11-13"   # The date the PRICES rows below were read (docs/research/deep-2026-11-13/07).
STATE_FILE = "connections.json"
PLAN_TOKENS = (60_000, 6_000)  # An Auto Edit plan of a one-hour talk: tokens in, out (report 07, section 2.2).

GROUPS = (("plans", "Plans and vision"), ("transcription", "Transcription"), ("voice", "Voice"),
          ("translation", "Translation"), ("backup", "Backup"))
GROUP_TITLES = dict(GROUPS)

NOT_CONNECTED, CONNECTED, KEY_FAILED, OVER_BUDGET, COMING = (
    "not_connected", "connected", "key_failed", "over_budget", "coming")
STATE_TITLES = {NOT_CONNECTED: "Not connected", CONNECTED: "Connected", KEY_FAILED: "Key failed",
                OVER_BUDGET: "Over budget", COMING: "Coming"}
# The kinds of a Test (ai_providers.KeyCheck.kind) that mean the key itself does not work. A rate limit, a busy
# service, no network or an unknown model say nothing against the key.
FAILED_KINDS = frozenset({"wrong_key", "no_credit", "no_api_access", "not_sent", "refused", "failed"})

# Prices of services that model_catalog does not list (no model id is billed): words, the date read, the source.
PRICES = {
    "openrouter": ("each model has its own price (openrouter.ai/models); a 5.5% fee on credit purchases (reported "
                   "October 2026); some free models, about 50 requests a day", CHECKED,
                   "https://openrouter.ai/pricing"),
    "azure_speech": ("free tier F0: 500 000 characters of voice a month, with Urdu voices (ur-PK); paid about $16 "
                     "per million characters (a third-party page, unverified)", CHECKED,
                     "https://azure.microsoft.com/pricing/details/cognitive-services/speech-services"),
    "deepl": ("API Free: 500 000 characters a month; Pro $5.49 a month plus $25 per million characters (G2, January "
              "2026); Urdu is not confirmed, Arabic is", CHECKED, "https://www.g2.com/products/deepl-api/pricing"),
    "backblaze_b2": ("the first 10 GB free, then about $6.95 per TB a month; 100 GB is about $0.70 a month (October "
                     "2026 report)", CHECKED, "https://upstash.com/blog/backblaze-b2-pricing-explained-2026"),
    "cloudflare_r2": ("10 GB free, then $15 per TB a month, no download fees (2026 report)", CHECKED,
                      "https://tech-insider.org/cloudflare-r2-vs-s3-vs-backblaze-b2-2026"),
}


class ConnectionsError(ValueError):
    """A connection could not be made or changed; the text is plain English and never holds a key."""


@dataclass(frozen=True)
class Feature:
    name: str        # What the service switches on.
    free: str        # What Cutroom does for it without the service.


@dataclass(frozen=True)
class Service:
    id: str
    title: str
    group: str                       # A GROUPS id.
    purpose: str                     # What it is for in Cutroom.
    fallback: str                    # The free / local path Cutroom uses without it.
    leaves: str                      # What leaves this PC when it is used.
    features: tuple = ()             # (Feature, ...)
    live: bool = False               # Cutroom calls it today: Connect, Test, Disconnect.
    provider: str = ""               # The ai_providers id of a live service (its key and its spending).
    price_model: str = ""            # A model_catalog id for the price line ...
    price_unit: str = "tokens"       # ... "tokens" or a model_catalog.UNITS name.
    paid: bool = True                # Shows the "$" mark.
    key_page: str = ""               # Where the owner makes a key.
    note: str = ""                   # A warning or a hint, plain words.
    coming: str = ""                 # For a service that is not live: what is still to be built.
    catalog_provider: str = field(default="")  # model_catalog's provider id when it differs from ``id``.


_PLANS_FEATURES = (
    Feature("Auto Edit plans and the Auto Edit team", "Local AI on this PC, or Cutroom's rules planner"),
    Feature("Looking at frames (vision)", "a local vision model when the PC can run one, else no vision"),
    Feature("Shorts ranking", "local AI ranks the Shorts"),
)
# The Gemini "one key" pack (deep research report 07, rank 22): only what Cutroom does with the key today. Watching
# the whole video with its sound is not built (vision sends at most 8 still frames).
_GEMINI_FEATURES = _PLANS_FEATURES + (
    Feature("Voice-over: narration read from your script (Edit > Generate Voice-over..., Paid or Mixed videos; "
            "never Quran recitation, never anyone's voice)", "you record the line yourself"),
    Feature("Caption translation (Translate captions in a Paid or Mixed video)",
            "the local translation model when it is installed, else the captions stay in the spoken language"),
    Feature("Titles, descriptions and hashtags (Publishing)", "Cutroom writes them from the transcript on this PC"),
)

SERVICES = (
    Service("gemini", "Gemini (Google)", "plans",
            "One Google key for Auto Edit plans, the team, the Shorts ranking, looking at frames, the voice-over "
            "(text to speech), caption translation and the publishing texts. The Asset Hub can make pictures with "
            "a Gemini key of its own.",
            "Local AI on this PC (Qwen), or Cutroom's rules planner.",
            "The plan request as text (the transcript with times, clip and track names, your goal). Still frames "
            "(at most 8 small pictures) only after you agree once. For a voice-over, the words of your script. "
            "Never your video or sound files.",
            _GEMINI_FEATURES, live=True, provider="gemini", price_model="gemini-3.8-flash",
            key_page="https://aistudio.google.com/apikey",
            note="A free Gemini key works too, but Google may use what you send to improve its products: use it "
                 "for public text only. Prepaid credit in AI Studio is a hard limit outside Cutroom."),
    Service("claude", "Claude (Anthropic)", "plans",
            "Anthropic's Claude for Auto Edit plans, the team, the Shorts ranking and looking at frames.",
            "Local AI on this PC (Qwen), or Cutroom's rules planner.",
            "The plan request as text (the transcript with times, clip and track names, your goal). Still frames "
            "(at most 8 small pictures) only after you agree once. Never your video or sound files.",
            _PLANS_FEATURES, live=True, provider="claude", price_model="claude-opus-5-5",
            key_page="https://console.anthropic.com/settings/keys",
            note="A Claude.ai subscription (Pro or Max) does not include API use; the key and its credit come "
                 "from console.anthropic.com."),
    Service("openai", "OpenAI", "plans",
            "OpenAI's models for Auto Edit plans, the team, the Shorts ranking and looking at frames.",
            "Local AI on this PC (Qwen), or Cutroom's rules planner.",
            "The plan request as text (the transcript with times, clip and track names, your goal). Still frames "
            "(at most 8 small pictures) only after you agree once. Never your video or sound files.",
            _PLANS_FEATURES, live=True, provider="openai", price_model="gpt-5-mini",
            key_page="https://platform.openai.com/api-keys",
            note="ChatGPT Plus does not include API use; the key and its billing come from platform.openai.com."),
    Service("openrouter", "OpenRouter", "plans",
            "One key for many models (DeepSeek, Qwen, Mistral, Llama, Claude, Gemini) for plans.",
            "Local AI on this PC (Qwen), or Cutroom's rules planner.",
            "The plan request as text, like any paid AI brain.",
            (Feature("Plans with many other models", "Local AI on this PC, or the rules planner"),),
            coming="A preset with OpenRouter's model list and prices. It already works as \"OpenAI-compatible "
                   "server\" in Auto Edit > Model Settings, with the address https://openrouter.ai/api/v1.",
            note="Free models there may keep your prompts: public text only."),
    Service("groq", "Groq (cloud Whisper)", "transcription",
            "Very fast cloud Whisper: a one-hour talk in less than a minute. Cutroom would align the words on this "
            "PC.",
            "Whisper on this PC (slower, no cost, nothing leaves the PC).",
            "The sound of the recording (compressed, one channel).",
            (Feature("Fast transcription", "Whisper on this PC"),),
            price_model="whisper-large-v3-turbo", price_unit="audio_hour",
            coming="Cloud transcription is not built: decision X7 keeps transcription on this PC until you decide "
                   "otherwise (a per-video choice in Paid mode, off by default)."),
    Service("deepgram", "Deepgram Nova-3", "transcription",
            "Cloud transcription with Urdu and Arabic models.",
            "Whisper on this PC (slower, no cost, nothing leaves the PC).",
            "The sound of the recording.",
            (Feature("Cloud transcription in Urdu and Arabic", "Whisper on this PC"),),
            price_model="nova-3", price_unit="audio_hour",
            note="$200 of free credit at sign-up (reported). Urdu accuracy is not tested yet.",
            coming="Cloud transcription is not built: decision X7 keeps transcription on this PC."),
    Service("elevenlabs", "ElevenLabs", "voice",
            "Premium narration and a scratch voice in Urdu, Arabic and English.",
            "Record the line yourself with your microphone.",
            "The words to be read (the narration text).",
            (Feature("Narration voice and scratch voice", "you record the line yourself"),),
            price_model="eleven_v3", price_unit="1k_chars",
            note="The Free plan is not for commercial use. Never used for Quran recitation or for another person's "
                 "voice.",
            coming="Cutroom has no voice (text to speech) command yet."),
    Service("azure_speech", "Azure Speech", "voice",
            "Microsoft's neural voices, with Urdu voices, inside a free monthly allowance.",
            "Record the line yourself with your microphone.",
            "The words to be read (the narration text).",
            (Feature("Narration voice in Urdu", "you record the line yourself"),),
            note="Needs an Azure account. Never used for Quran recitation.",
            coming="Cutroom has no voice (text to speech) command yet."),
    Service("deepl", "DeepL", "translation",
            "Machine translation of caption text.",
            "Captions stay in the spoken language; translation with the local AI on this PC is still to come. Quran "
            "lines come only from Tanzil's translations, never from a machine.",
            "The caption text to translate (never the Quran's text).",
            (Feature("Caption translation", "the local AI on this PC, when caption translation is built"),),
            coming="Caption translation is not built yet (a deferred row of plan v2)."),
    Service("backblaze_b2", "Backblaze B2", "backup",
            "Cloud backup of your projects (and media only if you choose).",
            "A copy on this PC or a USB drive: File > Collect Project, or Archive Project (ZIP).",
            "Your project files, encrypted before upload with a passphrase only you know.",
            (Feature("Cloud backup", "Collect Project or Archive Project to a drive you choose"),),
            coming="Cloud backup is not built yet."),
    Service("cloudflare_r2", "Cloudflare R2", "backup",
            "Cloud backup of your projects, with no download fees.",
            "A copy on this PC or a USB drive: File > Collect Project, or Archive Project (ZIP).",
            "Your project files, encrypted before upload with a passphrase only you know.",
            (Feature("Cloud backup", "Collect Project or Archive Project to a drive you choose"),),
            coming="Cloud backup is not built yet."),
)
BY_ID = {service.id: service for service in SERVICES}


def service(service_id: str) -> Service:
    try:
        return BY_ID[service_id]
    except KeyError:
        raise ConnectionsError(f"Cutroom does not know a service called '{service_id}'.") from None


def by_group() -> list:
    """[(group title, [Service, ...]), ...] in the GROUPS order."""
    return [(title, [item for item in SERVICES if item.group == group]) for group, title in GROUPS]


def price_line(item: Service, today: str | None = None) -> str:
    """The price in plain words with the date it was read, and an announced change ("doubles on ...")."""
    today = today or time.strftime("%Y-%m-%d")
    if item.price_model:
        provider = item.catalog_provider or item.id
        row = model_catalog.find(item.price_model, provider)
        if row is not None:
            read = model_catalog.date_words(row.read)
            if item.price_unit == "tokens":
                into = model_catalog.price(row.id, "input", today, provider)
                out = model_catalog.price(row.id, "output", today, provider)
                plan = (PLAN_TOKENS[0] * into + PLAN_TOKENS[1] * out) / 1_000_000
                words = (f"{ai_budget.usd(into)} for a million tokens in, {ai_budget.usd(out)} out ({row.id}): "
                         f"about {ai_budget.usd(plan)} for the plan of a one-hour talk")
                change = model_catalog.next_change(row.id, today, provider)
                if change is not None and change.input is not None:
                    words += (f"; from {model_catalog.date_words(change.date)} {ai_budget.usd(change.input)} / "
                              f"{ai_budget.usd(change.output)}")
                return f"{words} (read {read})."
            value, _note = ai_budget.unit_price(provider, row.id, item.price_unit, today)
            return f"{ai_budget.usd(value)} for {model_catalog.UNITS[item.price_unit]} ({row.id}) (read {read})."
    if item.id in PRICES:
        words, read, _source = PRICES[item.id]
        return f"{words[0].upper()}{words[1:]} (read {model_catalog.date_words(read)})."
    return "No price is listed yet."


def price_source(item: Service) -> str:
    if item.price_model:
        provider = item.catalog_provider or item.id
        return model_catalog.SOURCES.get(provider, ("", ""))[1]
    return PRICES.get(item.id, ("", "", ""))[2]


@dataclass(frozen=True)
class Status:
    state: str     # NOT_CONNECTED, CONNECTED, KEY_FAILED, OVER_BUDGET or COMING
    words: str     # One plain sentence.

    @property
    def title(self) -> str:
        return STATE_TITLES[self.state]


@dataclass(frozen=True)
class TestResult:
    works: bool
    kind: str
    message: str


class Connections:
    """The connections of one data folder: keys through AISettings (secret_store), the last Test of each service,
    the month's spending from the video ledgers. ``transport`` replaces the network in tests (ai_providers.check_key's
    transport)."""

    def __init__(self, data_dir, settings: ai_providers.AISettings | None = None, *, transport=None):
        self.data_dir = Path(data_dir)
        self.settings = settings if settings is not None else ai_providers.AISettings(data_dir)
        self.ledger = ai_budget.VideoLedger(data_dir)
        self.transport = transport

    # -- the last Test (never a key)
    def _state_path(self) -> Path:
        return self.data_dir / "ai" / STATE_FILE

    def _tests(self) -> dict:
        try:
            value = json.loads(self._state_path().read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _record(self, service_id: str, record: dict | None) -> None:
        tests = self._tests()
        if record is None:
            if service_id not in tests:
                return
            tests.pop(service_id, None)
        else:
            tests[service_id] = record
        path = self._state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(tests, indent=1), encoding="utf-8")
        os.replace(temporary, path)

    def last_test(self, service_id: str) -> dict:
        """{"works", "kind", "at", "message"} of the last Test, {} when none."""
        record = self._tests().get(service_id)
        return dict(record) if isinstance(record, dict) else {}

    # -- keys
    def connected(self, service_id: str) -> bool:
        item = service(service_id)
        return item.live and bool(self.settings.key(item.provider))

    def where(self, service_id: str = "") -> str:
        """Where the key is (or would be) kept, in plain words."""
        item = BY_ID.get(service_id)
        return self.settings.key_place(item.provider if item and item.live else "")

    def connect(self, service_id: str, key: str) -> str:
        """Keep the pasted key for a live service; the sentence says where. The last Test is forgotten."""
        item = service(service_id)
        if not item.live:
            raise ConnectionsError(f"{item.title} is coming: Cutroom does not use it yet, so it takes no key.")
        key = (key or "").strip()
        if not key:
            raise ConnectionsError("Paste the key first. Nothing was kept.")
        if len(key) > 512:
            raise ConnectionsError("This is too long for an API key (was more than the key copied?). Nothing was "
                                   "kept.")
        problem = ai_providers.key_problem(item.provider, key)
        if problem:
            raise ConnectionsError(ai_providers.hide_key(problem.replace(" Nothing was sent.", " Nothing was kept."),
                                                         key))
        try:
            self.settings.set_key(item.provider, key)
        except ai_providers.ProviderError as error:
            raise ConnectionsError(f"The key could not be kept on this PC: {ai_providers.hide_key(str(error), key)}") \
                from None
        self._record(service_id, None)
        return (f"{item.title} is connected ({ai_providers.key_ending(key)}). Press Test to check it. The key is "
                f"kept in: {self.where(service_id)}")

    def disconnect(self, service_id: str) -> str:
        item = service(service_id)
        if not item.live:
            return f"{item.title} is not connected."
        try:
            self.settings.set_key(item.provider, "")
        except ai_providers.ProviderError as error:
            raise ConnectionsError(f"The key could not be removed: {error}") from None
        self._record(service_id, None)
        return f"{item.title} is disconnected; its key is deleted from this PC. Cutroom uses the free path again."

    def test(self, service_id: str) -> TestResult:
        """One tiny request with the stored key (ai_providers.check_key); never raises, never shows the key."""
        item = service(service_id)
        if not item.live:
            return TestResult(False, "coming", f"{item.title} is coming: there is nothing to test yet.")
        key = self.settings.key(item.provider)
        if not key:
            return TestResult(False, "not_sent", f"{item.title} is not connected: press Connect and paste your key "
                                                 "first. Nothing was sent.")
        choice = self.settings.choice("plan")
        model = choice.get("model") if choice.get("provider") == item.provider else ""
        model = model or ai_providers.PROVIDERS[item.provider].model
        check = ai_providers.check_key(item.provider, key=key, model=model, transport=self.transport)
        message = ai_providers.hide_key(check.message, key)
        self._record(service_id, {"works": bool(check.ok), "kind": check.kind, "message": message,
                                  "at": time.strftime("%Y-%m-%d %H:%M")})
        return TestResult(bool(check.ok), check.kind, message)

    # -- money
    def month_spent(self, month: str | None = None) -> dict:
        """{provider: US dollars} that the paid requests of every video cost in ``month`` ("YYYY-MM", this month
        when not given), from the video ledgers."""
        month = month or time.strftime("%Y-%m")
        totals: dict[str, float] = {}
        folder = self.ledger.folder
        if not folder.is_dir():
            return totals
        for path in sorted(folder.glob("*.json")):
            for request in self.ledger.read(path.stem)["requests"]:
                if not isinstance(request, dict) or not str(request.get("at", "")).startswith(month):
                    continue
                try:
                    value = max(0.0, float(request.get("usd") or 0.0))
                except (TypeError, ValueError):
                    continue
                provider = str(request.get("provider") or "")
                totals[provider] = round(totals.get(provider, 0.0) + value, 6)
        return totals

    def spent_words(self, service_id: str, month: str | None = None) -> str:
        item = service(service_id)
        if not item.live:
            return ""
        spent = self.month_spent(month).get(item.provider, 0.0)
        return f"Spent this month: {ai_budget.usd(spent)}."

    def _over_budget(self, item: Service, project_id: str | None) -> str:
        if not project_id or not item.live:
            return ""
        record = self.ledger.read(project_id)
        if record["mode"] not in ("paid", "mixed") or record["spent_usd"] < record["budget_usd"]:
            return ""
        paid = self.settings.paid_choice()
        if not paid or paid.get("provider") != item.provider:
            return ""
        return (f"This video has spent its whole budget ({ai_budget.usd(record['spent_usd'])} of "
                f"{ai_budget.usd(record['budget_usd'])}), so its paid requests stop and ask you first. Raise the "
                "budget in Auto Edit > Model Settings > Advanced, or let the video use Local AI.")

    # -- status
    def status(self, service_id: str, project_id: str | None = None) -> Status:
        item = service(service_id)
        if not item.live:
            return Status(COMING, f"Coming: {item.coming}" if item.coming else "Coming: not built in Cutroom yet.")
        if not self.connected(service_id):
            return Status(NOT_CONNECTED, f"Not connected. Cutroom uses the free path: {item.fallback}")
        over = self._over_budget(item, project_id)
        if over:
            return Status(OVER_BUDGET, over)
        last = self.last_test(service_id)
        if last and not last.get("works") and last.get("kind") in FAILED_KINDS:
            return Status(KEY_FAILED, str(last.get("message") or "The last test said this key does not work."))
        if last.get("works"):
            return Status(CONNECTED, f"Connected; the test on {last.get('at', '')} worked.")
        return Status(CONNECTED, "Connected. Press Test to check the key with one tiny request.")

    def asset_hub_own_gemini_key(self) -> bool:
        """True when the Asset Hub extension keeps a Gemini key of its own (its secrets file lists the name; the
        value is never read here)."""
        for folder in ("extensions-data", "extensions"):
            for path in (self.data_dir / folder / "asset-hub" / "secrets.json",
                         self.data_dir / folder / "asset-hub" / "data" / "secrets.json"):
                try:
                    names = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(names, dict) and names.get("gemini"):
                    return True
        return False


def check_registry() -> list[str]:
    """Problems of the registry (a test runs it): every service and every feature names a free path, every live
    service is an ai_providers provider, every group is known, every price line has a date."""
    problems = []
    for item in SERVICES:
        if item.group not in GROUP_TITLES:
            problems.append(f"{item.id}: unknown group {item.group}")
        if not item.fallback.strip():
            problems.append(f"{item.id}: no free fallback")
        if not item.features or any(not feature.free.strip() for feature in item.features):
            problems.append(f"{item.id}: a feature without a free path")
        if item.live and item.provider not in ai_providers.PROVIDERS:
            problems.append(f"{item.id}: not an ai_providers provider")
        if not item.live and not item.coming:
            problems.append(f"{item.id}: not live and not marked coming")
        if "read " not in price_line(item):
            problems.append(f"{item.id}: the price line has no date")
    return problems


__all__ = ["BY_ID", "CHECKED", "COMING", "CONNECTED", "Connections", "ConnectionsError", "Feature", "GROUPS",
           "GROUP_TITLES", "KEY_FAILED", "NOT_CONNECTED", "OVER_BUDGET", "PRICES", "SERVICES", "STATE_TITLES",
           "Service", "Status", "TestResult", "by_group", "check_registry", "price_line", "price_source", "service"]
