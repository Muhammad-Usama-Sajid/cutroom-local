"""Motion asset library (OWNER_REQUESTS 102, 15 November 2026): ready-made professional motion overlays that the
local model picks and fills, never designs (docs/MOTION_ASSETS.md).

  The catalog   resources/motion_assets/catalog.json: one record per asset - id ("<source>:<name>"), source, name,
                category (CATEGORIES), tags, the file inside its source and its SHA-256 and size, format (lottie, svg,
                png, html), duration_ms (0 for a still), width / height / aspect, colour slots, text slots, flags
                ("brand", "text_layer", "loop") and a short description. Licence and credit come from the source
                (SOURCES) or, for a HyperFrames item, from the item itself. It ships with Cutroom, so search works
                with no network and before any download.
  The sources   Every source is pinned: a git commit (Drift-Assets, HyperFrames), a dated file list with a SHA-256
                per file (useAnimations), or one archive with its SHA-256 (Tabler icons from npm, Kenney's two
                packs). A download whose bytes differ from the record is refused and nothing is kept.
                Pixabay and Pexels clips come only on demand, with the owner's own key, one file a request, at most
                DAILY_STOCK_LIMIT a day, their search answers kept 24 hours, their source page shown.
                Never: Lordicon, Mixkit, LottieFiles (REFUSED_SOURCES says why).
  The cache     <data>/motion-assets/: files/<source>/ (the assets), archives/ (a source's pinned archive, kept so
                later assets of that source need no network), licences/<source>.txt (the terms beside the files),
                installed.json (what is here, by id, with its SHA-256), stock_seen.json (stock search answers).
  The filter    blocked_reason(): no emoji faces, memes, people or animals, musical things, alcohol, gambling,
                weapons, other religions' festivals, brand logos (YouTube and Instagram stay, tagged "brand", for
                the owner's own call to action). The shipped catalog was built through it.
  Commands      motion.assets_search (read-only, for planners) and motion.asset_fetch (downloads one asset), as
                Editor methods through attach(); credit_lines() gives Publishing the credit lines of the assets a
                project uses.

The two "cutroom:" test assets (TEST_ASSETS) were written for Cutroom's tests and are CC0 like the rest of this
module's data; they live in this file, so the command examples work with no network.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import re
import tarfile
import tempfile
import threading
import time
import zipfile

FORMAT = "cutroom-motion-assets"
VERSION = 1
FOLDER_NAME = "motion-assets"
CATALOG_PATH = Path(__file__).resolve().parent / "resources" / "motion_assets" / "catalog.json"
CATEGORIES = ("icon", "lower_third", "callout", "arrow", "transition", "infographic", "accent", "light_leak",
              "particles", "scene", "caption_style", "sfx", "font", "object")
ASPECTS = ("16:9", "9:16", "1:1", "4:5", "wide", "tall", "any")
FORMATS = {"lottie": ".json", "svg": ".svg", "png": ".png", "html": ".html", "mp4": ".mp4", "ogg": ".ogg",
           "mp3": ".mp3", "ttf": ".ttf", "webm": ".webm"}
BUNDLED_ROOT = Path(__file__).resolve().parent / "resources" / "motion_assets"
MAX_FILE_BYTES = 60 * 1024 * 1024        # One asset (a stock clip is the largest).
MAX_ARCHIVE_BYTES = 40 * 1024 * 1024     # One pinned archive (Kenney's packs are about 15 MB).
DAILY_STOCK_LIMIT = 25                   # Stock clips a day: Pixabay and Pexels ask for no mass downloads.
STOCK_KEEP_HOURS = 24                    # Pixabay: search answers may be kept 24 hours.
USER_AGENT = "CutroomLocal/1.0 (offline video editor; motion assets)"
ID = re.compile(r"[a-z0-9-]+:[a-z0-9_.-]+")
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
MIT_URL = "https://opensource.org/license/mit/"

DRIFT_PIN = "769f1e257394dca10b2ff4a9c8aac83f58f5e616"        # Drift-Assets main, 30 Oct 2026 (CC0 relicence).
HYPERFRAMES_PIN = "b5f5ab36a1f4b626da9de40adf7e40257967997c"  # heygen-com/hyperframes main, 15 Nov 2026.
FLUENT_EMOJI_PIN = "1ffb34c752ecf5d402f04cfb4b392c77f57c54bc"  # microsoft/fluentui-emoji main, 24 Aug 2026.
TABLER_VERSION = "3.52.0"

# Each source: its licence record (word for word what the owner needs to know) and how a file is fetched.
# kind "files": base + the record's file; "archive": one pinned archive, the file is a member of it;
# "stock": on demand with the owner's key; "builtin": bytes in this module.
SOURCES = {
    "drift": {
        "name": "Drift-Assets (CutWire Studios)", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": "https://github.com/CutWire-Studios/Drift-Assets", "kind": "files", "pin": f"git {DRIFT_PIN}",
        "base": f"https://raw.githubusercontent.com/CutWire-Studios/Drift-Assets/{DRIFT_PIN}/",
        "terms": "Public domain (CC0 1.0): use, change and share freely, also in monetised videos; no credit "
                 "needed. Lottie animations without words: Cutroom draws the words in the text slots."},
    "useanimations": {
        "name": "useAnimations", "licence": "MIT", "licence_url": MIT_URL, "credit": "",
        "home": "https://useanimations.com/", "kind": "files", "pin": "icons.json of 2026-10-11, SHA-256 per file",
        "base": "https://useanimations.com/icons/",
        "terms": "MIT licence (https://useanimations.com/licencing-and-terms): free use, change and share; credit "
                 "is optional. Keep this notice with the files."},
    "tabler": {
        "name": "Tabler Icons", "licence": "MIT", "licence_url": MIT_URL, "credit": "",
        "home": "https://tabler.io/icons", "kind": "archive", "pin": f"@tabler/icons {TABLER_VERSION} (npm)",
        "archive": {"name": f"tabler-icons-{TABLER_VERSION}.tgz",
                    "url": f"https://registry.npmjs.org/@tabler/icons/-/icons-{TABLER_VERSION}.tgz",
                    "sha256": "626620c7d42afd2f294fba167ce4653b5cb946336d186b4991c70b700e5616af",
                    "size": 1299871, "licence_member": "package/LICENSE"},
        "terms": "MIT licence, Copyright (c) 2020-2026 Pawel Kuna: free use, change and share; no credit needed "
                 "in a video. The full licence is kept beside the files."},
    "kenney-particles": {
        "name": "Kenney Particle Pack 1.1", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": "https://kenney.nl/assets/particle-pack", "kind": "archive", "pin": "kenney_particle-pack.zip (1.1)",
        "archive": {"name": "kenney_particle-pack.zip", "kenney_page": "https://kenney.nl/assets/particle-pack",
                    "kenney_id": "6173736574732f7061727469636c652d7061636b",
                    "sha256": "b631d4b07f7002549fdcf155f01141ad482f79f3440e4e301eed49ce5f1d8958",
                    "size": 15001764, "licence_member": "License.txt"},
        "terms": "Public domain (CC0 1.0) by Kenney (www.kenney.nl): use freely, credit is nice but not needed."},
    "kenney-light": {
        "name": "Kenney Light Masks 1.0", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": "https://kenney.nl/assets/light-masks", "kind": "archive", "pin": "kenney_light-masks.zip (1.0)",
        "archive": {"name": "kenney_light-masks.zip", "kenney_page": "https://kenney.nl/assets/light-masks",
                    "kenney_id": "6173736574732f6c696768742d6d61736b73",
                    "sha256": "e1238694d7e49046e42d67f2975be0217861c7cc9bc358383a8e5e583645004f",
                    "size": 15017378, "licence_member": "License.txt"},
        "terms": "Public domain (CC0 1.0) by Kenney (www.kenney.nl): use freely, credit is nice but not needed."},
    "hyperframes": {
        "name": "HyperFrames registry (HeyGen)", "licence": "Apache-2.0",
        "licence_url": "https://www.apache.org/licenses/LICENSE-2.0", "credit": "",
        "home": "https://github.com/heygen-com/hyperframes", "kind": "files", "pin": f"git {HYPERFRAMES_PIN}",
        "base": f"https://raw.githubusercontent.com/heygen-com/hyperframes/{HYPERFRAMES_PIN}/registry/",
        "terms": "Apache License 2.0 (some items 'Apache-2.0 AND MIT' or a font's OFL-1.1, as each record says): "
                 "use and change freely; keep the licence with the files; no credit needed in a video. Rendered by "
                 "the HyperFrames engine (engine.render_layer). Items that load GSAP are left out."},
    # Static SVG icon sets that Cutroom animates itself (flag "icon_svg"): one pinned npm archive each.
    "material": {
        "name": "Material Symbols (Google)", "licence": "Apache-2.0",
        "licence_url": "https://www.apache.org/licenses/LICENSE-2.0", "credit": "",
        "home": "https://fonts.google.com/icons", "kind": "archive", "pin": "@material-symbols/svg-400 0.49.0 (npm)",
        "archive": {"name": "material-symbols-svg-400-0.49.0.tgz",
                    "url": "https://registry.npmjs.org/@material-symbols/svg-400/-/svg-400-0.49.0.tgz",
                    "sha256": "6ff7b8727baecc57c5e0f83e969d440e8fe5dde82ac279b02c98d6c45e67d113", "size": 1939520,
                    "licence_member": "package/LICENSE"},
        "terms": "Apache License 2.0: use and change freely; no credit needed in a video."},
    "phosphor": {
        "name": "Phosphor Icons", "licence": "MIT", "licence_url": MIT_URL, "credit": "",
        "home": "https://phosphoricons.com/", "kind": "archive", "pin": "@phosphor-icons/core 2.1.1 (npm)",
        "archive": {"name": "phosphor-icons-core-2.1.1.tgz",
                    "url": "https://registry.npmjs.org/@phosphor-icons/core/-/core-2.1.1.tgz",
                    "sha256": "313332be6190b724da24107addd781799b48bf76b13963f24501112ffe1baadd", "size": 1443064,
                    "licence_member": "package/LICENSE"},
        "terms": "MIT licence: free use, change and share; no credit needed in a video."},
    "lucide": {
        "name": "Lucide", "licence": "ISC", "licence_url": "https://lucide.dev/license", "credit": "",
        "home": "https://lucide.dev/", "kind": "archive", "pin": "lucide-static 1.73.0 (npm)",
        "archive": {"name": "lucide-static-1.73.0.tgz",
                    "url": "https://registry.npmjs.org/lucide-static/-/lucide-static-1.73.0.tgz",
                    "sha256": "be3b73fa4fc10727c1c2c21dc11bd8d91a36012ce3aa9436eda4c2020021f4d1", "size": 7443690,
                    "licence_member": "package/LICENSE"},
        "terms": "ISC licence (with the MIT part from Feather): free use, change and share; no credit needed."},
    "iconoir": {
        "name": "Iconoir", "licence": "MIT", "licence_url": MIT_URL, "credit": "", "home": "https://iconoir.com/",
        "kind": "archive", "pin": "iconoir 7.12.2 (npm)",
        "archive": {"name": "iconoir-7.12.2.tgz", "url": "https://registry.npmjs.org/iconoir/-/iconoir-7.12.2.tgz",
                    "sha256": "cc25e7f02b817e0b6b08b1b53d02ab3565b78246754487378cb6ac89639b1cca", "size": 757419,
                    "licence_member": "package/LICENSE"},
        "terms": "MIT licence: free use, change and share; no credit needed in a video."},
    "fluent": {
        "name": "Fluent System Icons (Microsoft)", "licence": "MIT",
        "licence_url": "https://github.com/microsoft/fluentui-system-icons/blob/main/LICENSE", "credit": "",
        "home": "https://github.com/microsoft/fluentui-system-icons", "kind": "archive",
        "pin": "@fluentui/svg-icons 1.1.346 (npm)",
        "archive": {"name": "fluentui-svg-icons-1.1.346.tgz",
                    "url": "https://registry.npmjs.org/@fluentui/svg-icons/-/svg-icons-1.1.346.tgz",
                    "sha256": "6426d09c820303ac400a1880a3d0e48e4912d9f137b826389d2329ca0eab0e0f", "size": 2814890},
        "terms": "MIT licence (Copyright (c) 2020 Microsoft Corporation): free use, change and share; no credit "
                 "needed in a video."},
    # Kenney's sound packs (CC0): soft clicks, drops, paper, cards, cloth, soft impacts. Tonal sounds are kept but
    # flagged "borderline" and left out of searches unless asked for (OWNER_REQUESTS 102, research r8).
    **{f"kenney-{slug}": {
        "name": f"Kenney {title}", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": f"https://kenney.nl/assets/{slug}", "kind": "archive", "pin": f"kenney_{slug}.zip",
        "archive": {"name": f"kenney_{slug}.zip", "kenney_page": f"https://kenney.nl/assets/{slug}",
                    "kenney_id": f"assets/{slug}".encode().hex(), "sha256": sha, "size": size},
        "terms": "Public domain (CC0 1.0) by Kenney (www.kenney.nl): use freely, credit is nice but not needed."}
        for slug, title, sha, size in (
            ("ui-audio", "UI Audio", "946fc23a63d535d693eb31b2eabb80c8c28d6351e2186b344ceb71b2cb1d5eb6", 411949),
            ("interface-sounds", "Interface Sounds",
             "f2193d072726d6758a5f7871b2dcc54dcce0d5c35c6f0a62f92549b327c81232", 834536),
            ("impact-sounds", "Impact Sounds", "029d734af1582474edf3a694d1b0cebc97c1c152f2f39fa34d4c2bafc5de77f8",
             800850),
            ("rpg-audio", "RPG Audio", "6dbeaf8544da958d8f2adcb4a4a4b76c1ade34a05f8ab9edccd327da7375f38b", 964837),
            ("casino-audio", "Casino Audio (card sounds only)",
             "f36250766ac5bc378c13708ddf12a23a8e54a3251f8d482c7536e51b5dbafa18", 876839))},
    "freesound": {
        "name": "Freesound (CC0 sounds, copied once)", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": "https://freesound.org/", "kind": "bundled", "pin": "26 sounds copied 15 Nov 2026 (HQ previews)",
        "terms": "Each sound's page showed CC0 1.0 when it was copied (15 November 2026): public domain, no credit "
                 "needed. The files ship with Cutroom in resources/motion_assets/freesound; Cutroom never calls "
                 "Freesound's API."},
    "google-fonts": {
        "name": "Google Fonts (OFL fonts for Urdu and Arabic)", "licence": "OFL-1.1",
        "licence_url": "https://openfontlicense.org/", "credit": "", "home": "https://github.com/google/fonts",
        "kind": "files", "pin": "git cc39c4c2c304bc368c9b7c311ea2bcc6013299fe",
        "base": "https://raw.githubusercontent.com/google/fonts/cc39c4c2c304bc368c9b7c311ea2bcc6013299fe/",
        "terms": "SIL Open Font License 1.1: use in videos freely, no credit needed; the OFL.txt file comes with "
                 "each font. Accent fonts are never for Quran verses (research r9)."},
    "pixabay": {
        "name": "Pixabay", "licence": "Pixabay Content License",
        "licence_url": "https://pixabay.com/service/license-summary/", "credit": "", "home": "https://pixabay.com/",
        "kind": "stock", "pin": "on demand with the owner's key",
        "terms": "Free to use, no credit needed; do not sell or share the clip on its own. Only on demand with "
                 "your own key: no mass downloads, search answers kept 24 hours, the source page is shown."},
    "pexels": {
        "name": "Pexels", "licence": "Pexels License", "licence_url": "https://www.pexels.com/license/",
        "credit": "Video by {creator} on Pexels", "home": "https://www.pexels.com/", "kind": "stock",
        "pin": "on demand with the owner's key",
        "terms": "Free to use, credit not required but Pexels asks to name the creator where possible (Cutroom "
                 "adds it to the description); do not resell the clip unchanged. Only on demand with your own key."},
    "own": {
        "name": "Imported by hand", "licence": "", "licence_url": "", "credit": "", "home": "", "kind": "own",
        "pin": "the owner's own file",
        "terms": "A file the owner downloaded himself; its source, licence and credit are what he wrote at import."},
    "cutroom": {
        "name": "Cutroom test assets", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": "", "kind": "builtin", "pin": "in motion_assets.py",
        "terms": "Written for Cutroom's own tests; public domain (CC0 1.0)."},
    # OWNER_REQUESTS 114 (16 Nov 2026): the UI animations' objects and falling assets ship with Cutroom.
    "fluent-3d": {
        "name": "Microsoft Fluent Emoji 3D (objects only)", "licence": "MIT", "licence_url": MIT_URL, "credit": "",
        "home": "https://github.com/microsoft/fluentui-emoji", "kind": "bundled",
        "pin": f"git {FLUENT_EMOJI_PIN}, 59 object pictures copied 16 Nov 2026, SHA-256 per file",
        "terms": "MIT licence (Copyright (c) Microsoft Corporation): free use, change and share, also in monetised "
                 "videos; no credit needed in a video. Only objects were copied (no faces, people or emoji faces); "
                 "the files and the licence ship in resources/motion_assets/fluent-3d."},
    "cutroom-fx": {
        "name": "Cutroom's own falling assets", "licence": "CC0-1.0", "licence_url": CC0_URL, "credit": "",
        "home": "", "kind": "bundled", "pin": "made by motion_presets.make_falling_assets, 16 Nov 2026",
        "terms": "Drawn by Cutroom itself (falling paper, petals, soft light; 4 s loops); public domain (CC0 1.0). "
                 "The files ship in resources/motion_assets/cutroom-fx."},
}
# Sources the owner may use BY HAND only (he downloads the file himself; import_by_hand records where it is from and
# its licence word for word). Cutroom never fetches from them.
BY_HAND_SOURCES = {
    "lordicon": ("Lordicon", "Lordicon free licence", "Animated icons by Lordicon.com"),
    "lottiefiles": ("LottieFiles", "Lottie Simple License", ""),
    "sonniss": ("Sonniss GDC bundle", "Sonniss GDC Bundle licence v2.0", ""),
    "mixkit": ("Mixkit (Free License items only)", "Mixkit Free License", ""),
    "zapsplat": ("Zapsplat", "Zapsplat Basic licence", "Sound from Zapsplat.com"),
    "pixabay-sfx": ("Pixabay sound effects", "Pixabay Content License", ""),
    "youtube-audio-library": ("YouTube Audio Library (sound effects)", "YouTube Audio Library licence", ""),
    "other": ("Another site", "", ""),
}
# Never, not even by hand: the licence does not allow a monetised channel (or any use at all here).
NEVER_SOURCES = {
    "bbc-remarc": "BBC Sound Effects (RemArc licence) are for personal, educational and research use only - not "
                  "for a monetised channel.",
    "cle": "The CLE Urdu word lists are licensed NonCommercial (CC BY-NC-SA), which does not fit Cutroom's licence.",
    "mixkit-restricted": "Mixkit's Restricted licence allows personal use only - not a monetised channel.",
}
# Sources Cutroom never fetches by itself, with the reason in plain words.
REFUSED_SOURCES = {
    "lordicon": "Lordicon's free licence does not allow automatic download or use inside another program. "
                "Download a Lordicon icon by hand on lordicon.com and import it yourself (with its credit).",
    "mixkit": "Many Mixkit clips have the Restricted licence (personal use only), and Mixkit has no way for a "
              "program to tell them apart. Cutroom does not fetch Mixkit clips.",
    "lottiefiles": "The Lottie Simple License does not allow collecting LottieFiles files into another library. "
                   "Download the file yourself on lottiefiles.com, then import it (File > Import).",
}
REFUSED_HOSTS = {"lordicon.com": "lordicon", "cdn.lordicon.com": "lordicon", "mixkit.co": "mixkit",
                 "assets.mixkit.co": "mixkit", "lottiefiles.com": "lottiefiles",
                 "assets.lottiefiles.com": "lottiefiles",
                 "lottie.host": "lottiefiles"}


class MotionAssetError(ValueError):
    """A motion asset could not be found, fetched or checked; the text is plain English."""


# ----------------------------------------------------------------------------- the content filter
_TOKEN = re.compile(r"[^\W_]+")  # Letters and digits of any script (Urdu words too).
# Each group: (the reason in plain words, words checked in the asset's NAME only, words checked everywhere - name,
# tags and description - and phrases checked everywhere). Words match whole tokens ("bat" never matches
# "battery"). Words that are often innocent in a tag ("cross" for a close button, "bullet" for a list, "face" for a
# clock face) are checked in the name only.
BLOCKED = (
    ("an emoji face or a face", {"face", "faces", "smile", "smiley", "frown", "meh", "mood", "laugh", "laughing",
                                 "crying", "blush", "wink", "grin", "mustache", "moustache"},
     {"emoji", "emojis", "facepalm"}, ("heart eyes", "mind blown")),
    ("a meme", set(), {"meme", "memes"}, ()),
    ("a person", {"person", "people", "user", "users", "man", "woman", "men", "women", "boy", "girl", "baby",
                  "child", "children", "kid", "kids", "friends", "crowd", "avatar", "avatars", "selfie", "body",
                  "lips", "kiss", "mannequin", "accessible", "wheelchair", "walk", "run", "swimming", "yoga",
                  "karate", "skateboarding", "gender", "disabled", "massage", "meeple", "empathize", "pregnant",
                  "family", "group", "groups", "contact", "contacts", "elderly", "hiking", "skiing", "surfing",
                  "sledding", "snowboarding", "kayaking", "rowing", "handball", "kabaddi", "cricket", "gymnastics",
                  "martial", "dancer", "dance", "dancing", "wc", "restroom", "toilet", "bathtub", "shower"},
     {"selfie", "avatars"}, ()),
    ("an animal", {"cat", "cats", "dog", "dogs", "bird", "birds", "fish", "horse", "cow", "pig", "paw", "paws",
                   "bat", "bats", "butterfly", "bug", "spider", "deer", "rabbit", "unicorn", "dragon",
                   "dinosaur", "owl", "duck", "bee", "pet", "pets", "snail", "turtle", "shark", "whale", "octopus",
                   "ears", "ghost", "zombie", "monster", "ufo", "alien", "canary"},
     {"animal", "animals"}, ()),
    ("something musical", {"headphones", "headset", "vinyl", "equalizer", "visualizer", "visualiser", "metronome",
                           "disc", "cd", "album", "clef", "jukebox", "podcasts", "drum", "drums", "airpods"},
     {"music", "musical", "song", "songs", "playlist", "guitar", "piano", "violin", "trumpet", "saxophone",
      "karaoke", "dj", "concert", "melody", "spotify", "soundcloud"}, ("audio visualizer",)),
    ("alcohol", {"gin", "barrel", "grape"}, {"beer", "wine", "cocktail", "champagne", "alcohol", "liquor",
                                             "whisky"}, ()),
    ("gambling", {"dice", "slot", "bet", "clubs", "spade", "diamonds"},
     {"casino", "poker", "lottery", "roulette", "betting", "jackpot"}, ("slot machine", "play card")),
    ("a weapon", {"knife", "muzzle", "bullet", "ammo", "blood", "horns", "crosshair", "sniper", "military",
                  "tank", "missile", "fortress"},
     {"gun", "guns", "pistol", "rifle", "sword", "swords", "grenade", "bomb", "skull", "devil"}, ()),
    ("another religion's festival or symbol", {"pumpkin", "valentine", "valentines", "church", "cross", "bible",
                                               "buddha", "om", "yin", "diya", "rangoli", "witch", "ankh", "sleigh",
                                               "christianity"},
     {"christmas", "xmas", "santa", "easter", "diwali", "halloween", "menorah", "pentagram", "zodiac",
      "horoscope"}, ("lunar new year", "jack o lantern")),
    ("pork", {"ham", "sausage", "meat"}, {"pork", "bacon"}, ()),
    ("smoking", {"lighter", "bong"}, {"smoking", "cigarette", "vape", "cannabis"}, ()),
    ("romance", {"kiss", "romance", "romantic", "flirt"}, {"bikini", "lingerie"}, ()),
)
# Brand names: a logo or a look-alike is left out; YouTube and Instagram stay for the owner's own call to action.
BRANDS = {"tiktok", "facebook", "twitter", "twitch", "discord", "snapchat", "whatsapp", "telegram", "linkedin",
          "reddit", "pinterest", "threads", "spotify", "soundcloud", "apple", "google", "chrome", "github",
          "gitlab", "figma", "framer", "slack", "trello", "behance", "dribbble", "codepen", "codesandbox",
          "pocket", "bluesky", "mastodon", "patreon", "kick", "linktree", "substack", "tumblr", "vimeo",
          "android", "ios", "netflix", "amazon", "paypal", "visa", "mastercard", "microsoft", "windows", "meta",
          "messenger", "claude", "openai", "chatgpt", "airbnb", "uber", "nike", "adidas", "steam", "xbox",
          "playstation", "nintendo", "airplay", "cast"}
ALLOWED_BRANDS = {"youtube", "instagram"}
BRAND_IDS = ("follow-button-x", "twitter-x", "brand-x", "x-follow", "yt-logo", "tiktok-follow")


def tokens(*texts) -> list[str]:
    """The lower-case word tokens of the texts (lists and tuples are read item by item)."""
    found = []
    for text in texts:
        if isinstance(text, (list, tuple, set)):
            found += tokens(*text)
        elif text:
            found += _TOKEN.findall(str(text).casefold())
    return found


def blocked_reason(*texts) -> str:
    """Why an asset with these names, tags and description stays out of the library ("" when it may come in):
    the content filter of OWNER_REQUESTS 102. The first text is the asset's id or name: brand names are looked
    for there only (a logo is named after its brand; a tag such as "pocket" on a wallet is no logo)."""
    words = tokens(*texts)
    joined = " " + " ".join(words) + " "
    single = set(words)
    head = tokens(texts[0]) if texts else []
    for reason, in_name, anywhere, phrases in BLOCKED:
        if set(head) & (in_name | anywhere) or single & anywhere or any(f" {phrase} " in joined
                                                                       for phrase in phrases):
            return reason
    joined_head = " " + " ".join(head) + " "
    if set(head) & BRANDS or any(f" {' '.join(tokens(name))} " in joined_head for name in BRAND_IDS):
        return "a brand logo"
    return ""


def is_brand(*texts) -> bool:
    return bool(set(tokens(*texts)) & ALLOWED_BRANDS)


def refused_source(url: str) -> str:
    """The plain reason a URL's site is never fetched, "" when it may be."""
    host = re.sub(r"^[a-z]+://", "", str(url or "").strip().casefold()).split("/")[0].split(":")[0]
    for name, source in REFUSED_HOSTS.items():
        if host == name or host.endswith("." + name):
            return REFUSED_SOURCES[source]
    return ""


def aspect_of(width, height) -> str:
    """"16:9", "9:16", "1:1", "4:5", else "wide" / "tall"; "any" when the size is unknown."""
    try:
        width, height = float(width or 0), float(height or 0)
    except (TypeError, ValueError):
        return "any"
    if width <= 0 or height <= 0:
        return "any"
    ratio = width / height
    for name, value in (("16:9", 16 / 9), ("9:16", 9 / 16), ("1:1", 1.0), ("4:5", 0.8)):
        if abs(ratio - value) / value < 0.03:
            return name
    return "wide" if ratio > 1 else "tall"


# ----------------------------------------------------------------------------- the two built-in test assets
_TEST_LOTTIE = {
    "v": "5.7.4", "fr": 30, "ip": 0, "op": 45, "w": 200, "h": 200, "nm": "Cutroom test glow dot", "assets": [],
    "layers": [{"ty": 4, "nm": "dot", "ind": 1, "ip": 0, "op": 45, "st": 0,
                "ks": {"o": {"a": 1, "k": [{"t": 0, "s": [0], "o": {"x": [0.3], "y": [0]}, "i": {"x": [0.2],
                                                                                              "y": [1]}},
                                           {"t": 10, "s": [100]}, {"t": 35, "s": [100]}, {"t": 45, "s": [0]}]},
                       "p": {"a": 0, "k": [100, 100, 0]}, "a": {"a": 0, "k": [0, 0, 0]},
                       "s": {"a": 1, "k": [{"t": 0, "s": [40, 40, 100], "o": {"x": [0.3], "y": [0]},
                                            "i": {"x": [0.2], "y": [1.4]}}, {"t": 12, "s": [100, 100, 100]}]},
                       "r": {"a": 0, "k": 0}},
                "shapes": [{"ty": "gr", "it": [{"ty": "el", "p": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [80, 80]}},
                                               {"ty": "fl", "c": {"a": 0, "k": [1, 0.85, 0.3, 1]},
                                                "o": {"a": 0, "k": 100}},
                                               {"ty": "tr", "p": {"a": 0, "k": [0, 0]}, "a": {"a": 0, "k": [0, 0]},
                                                "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0},
                                                "o": {"a": 0, "k": 100}}]}]}]}
_TEST_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
             'stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 2.5l2.9 6.1 6.6.8-4.9 '
             '4.6 1.3 6.6L12 17.3l-5.9 3.3 1.3-6.6-4.9-4.6 6.6-.8z"/></svg>\n')
TEST_FILES = {"cutroom:test-glow-dot": json.dumps(_TEST_LOTTIE, separators=(",", ":")).encode("utf-8"),
              "cutroom:test-star": _TEST_SVG.encode("utf-8")}
TEST_ASSETS = (
    {"id": "cutroom:test-glow-dot", "source": "cutroom", "name": "Test glow dot", "category": "accent",
     "tags": ["test", "dot", "glow", "pop", "circle"], "file": "test-glow-dot.json", "format": "lottie",
     "sha256": hashlib.sha256(TEST_FILES["cutroom:test-glow-dot"]).hexdigest(),
     "size": len(TEST_FILES["cutroom:test-glow-dot"]), "duration_ms": 1500, "width": 200, "height": 200,
     "aspect": "1:1", "colour_slots": {"primary": "#ffd94d"}, "description": "A warm dot pops in, holds, fades."},
    {"id": "cutroom:test-star", "source": "cutroom", "name": "Test star", "category": "icon",
     "tags": ["test", "star", "outline"], "file": "test-star.svg", "format": "svg",
     "sha256": hashlib.sha256(TEST_FILES["cutroom:test-star"]).hexdigest(),
     "size": len(TEST_FILES["cutroom:test-star"]),
     "duration_ms": 0, "width": 24, "height": 24, "aspect": "1:1", "colour_slots": {"line": "currentColor"},
     "description": "A five-point outline star."},
)

# The starter pack: about 40 small assets for the owner's first heavy motion-graphics videos (icons for spoken key
# words, lower thirds, callouts, arrows, transitions, infographics, a light sweep and a few soft sounds). Kenney's
# light and particle packs (15 MB each) and the fonts come on demand, the first time one is used.
STARTER_PACK = (
    "tabler:heart", "tabler:home", "tabler:book", "tabler:clock", "tabler:star", "tabler:building-mosque",
    "tabler:moon-stars", "tabler:sun", "tabler:hourglass", "tabler:bulb", "tabler:gift", "tabler:map-pin",
    "tabler:calendar", "tabler:sparkles", "tabler:leaf", "tabler:droplet",
    "useanimations:heart", "useanimations:star", "useanimations:book-open", "useanimations:clock",
    "useanimations:home", "useanimations:check-circle", "useanimations:arrow-right-circle",
    "drift:lower-third-minimal-line", "drift:lower-third-modern-bar", "drift:lower-third-quote-bar",
    "drift:lower-third-luxury-gold-line", "drift:callout-circle-scribble", "drift:underline-scribble",
    "drift:arrow-curved-swoosh", "drift:highlight-marker-swipe", "drift:circle-iris", "drift:brush-reveal",
    "drift:shape-wipe-diagonal", "drift:radial-progress", "drift:hourglass-flip", "drift:map-pin-drop",
    "drift:ramadan-crescent-lanterns", "drift:sparkles-twinkle",
    "hyperframes:shimmer-sweep", "hyperframes:lens-flare",
    "freesound:60013", "freesound:506546", "freesound:464302", "freesound:84322",
)

# Words the owner (or a transcript) says -> the words assets are tagged with (English, Roman Urdu, Urdu).
KEYWORDS = {
    "family": ("home", "house", "heart", "hands"), "khandan": ("home", "heart"), "خاندان": ("home", "heart"),
    "home": ("home", "house"), "ghar": ("home", "house"), "گھر": ("home", "house"),
    "love": ("heart",), "mohabbat": ("heart",), "pyar": ("heart",), "محبت": ("heart",),
    "book": ("book", "books", "notebook"), "kitab": ("book",), "کتاب": ("book",), "quran": ("book",),
    "knowledge": ("book", "bulb"), "ilm": ("book", "bulb"), "read": ("book",),
    "time": ("clock", "hourglass", "calendar", "alarm"), "waqt": ("clock", "hourglass"),
    "وقت": ("clock", "hourglass"),
    "prayer": ("mosque", "moon", "clock"), "namaz": ("mosque", "clock"), "salah": ("mosque", "clock"),
    "نماز": ("mosque", "clock"), "dua": ("moon", "stars", "sparkles"),
    "mosque": ("mosque",), "masjid": ("mosque",), "مسجد": ("mosque",),
    "ramadan": ("crescent", "lantern", "lanterns", "moon"), "ramzan": ("crescent", "lantern", "moon"),
    "رمضان": ("crescent", "lantern", "moon"), "eid": ("crescent", "moon", "stars", "gift"),
    "star": ("star", "stars", "sparkle", "sparkles"), "sitara": ("star",), "ستارہ": ("star",),
    "light": ("light", "sun", "sparkle", "glow", "flare", "shine"), "noor": ("light", "glow", "sparkle"),
    "روشنی": ("light", "glow"), "patience": ("hourglass", "clock"), "sabr": ("hourglass", "clock"),
    "صبر": ("hourglass",), "water": ("droplet", "water", "wave"), "pani": ("droplet", "water"),
    "پانی": ("droplet", "water"), "charity": ("gift", "coin", "coins"), "sadaqah": ("gift", "coin"),
    "صدقہ": ("gift", "coin"), "money": ("coin", "coins", "cash", "wallet"),
    "travel": ("map", "route", "plane", "pin"),
    "journey": ("map", "route", "pin"), "safar": ("map", "route"), "سفر": ("map", "route"),
    "idea": ("bulb", "idea"), "think": ("bulb", "thought"), "question": ("question", "help"),
    "warning": ("alert", "warning", "exclamation"), "success": ("check", "success", "badge"),
    "done": ("check",), "subscribe": ("bell", "subscribe", "notification"), "nature": ("leaf", "tree", "plant"),
    "rain": ("rain", "cloud", "droplet"), "barish": ("rain", "cloud"), "night": ("moon", "stars"),
    "raat": ("moon", "stars"), "sun": ("sun", "sunrise"), "morning": ("sun", "sunrise"),
    "heart": ("heart",), "dil": ("heart",), "دل": ("heart",), "mother": ("heart", "home"), "ammi": ("heart", "home"),
    "father": ("home", "heart"), "abbu": ("home", "heart"), "glow": ("glow", "light", "sparkle"),
    "shine": ("shimmer", "shine", "glint", "sweep"), "sparkle": ("sparkle", "sparkles", "star", "magic"),
}


# ----------------------------------------------------------------------------- the catalog
# What most records of a source share; the catalog leaves these out of each record (the file stays small) and
# load_catalog() puts them back. "{name}" is the part of the id after the source.
SOURCE_DEFAULTS = {
    "tabler": {"format": "svg", "file": "package/icons/outline/{name}.svg", "duration_ms": 0, "width": 24,
               "height": 24, "aspect": "1:1", "colour_slots": {"line": "currentColor"}, "category": "icon"},
    "useanimations": {"format": "lottie", "file": "{name}.json", "width": 32, "height": 32, "aspect": "1:1",
                      "colour_slots": {"line": "currentColor"}, "category": "icon"},
    "kenney-particles": {"format": "png", "file": "PNG (Transparent)/{name}.png", "duration_ms": 0,
                         "category": "particles",
                         "description": "A particle sprite on transparency for sparkles, glow and bursts."},
    "kenney-light": {"format": "png", "file": "Transparent/{name}.png", "duration_ms": 0, "category": "light_leak",
                     "description": "A soft light shape on transparency: screen it over footage for a light leak "
                                    "or glow."},
    "drift": {"format": "lottie"},
    "hyperframes": {"format": "html"},
    "material": {"format": "svg", "file": "package/outlined/{name}.svg", "duration_ms": 0, "width": 24, "height": 24,
                 "aspect": "1:1", "colour_slots": {"fill": "currentColor"}, "category": "icon", "flags": ["icon_svg"]},
    "phosphor": {"format": "svg", "file": "package/assets/regular/{name}.svg", "duration_ms": 0, "width": 24,
                 "height": 24, "aspect": "1:1", "colour_slots": {"fill": "currentColor"}, "category": "icon",
                 "flags": ["icon_svg"]},
    "lucide": {"format": "svg", "file": "package/icons/{name}.svg", "duration_ms": 0, "width": 24, "height": 24,
               "aspect": "1:1", "colour_slots": {"line": "currentColor"}, "category": "icon", "flags": ["icon_svg"]},
    "iconoir": {"format": "svg", "file": "package/icons/regular/{name}.svg", "duration_ms": 0, "width": 24,
                "height": 24, "aspect": "1:1", "colour_slots": {"line": "currentColor"}, "category": "icon",
                "flags": ["icon_svg"]},
    "fluent": {"format": "svg", "file": "package/icons/{name}_24_regular.svg", "duration_ms": 0, "width": 24,
               "height": 24, "aspect": "1:1", "colour_slots": {"fill": "currentColor"}, "category": "icon",
               "flags": ["icon_svg"]},
    **{f"kenney-{slug}": {"format": "ogg", "category": "sfx", "file": "Audio/{name}.ogg"}
       for slug in ("ui-audio", "interface-sounds", "impact-sounds", "rpg-audio", "casino-audio")},
    "freesound": {"format": "mp3", "category": "sfx"},
    "google-fonts": {"format": "ttf", "category": "font", "duration_ms": 0, "aspect": "any"},
    "fluent-3d": {"format": "png", "file": "fluent-3d/{name}.png", "category": "object", "duration_ms": 0,
                  "width": 256, "height": 256, "aspect": "1:1",
                  "description": "A 3D-looking object picture on transparency (Microsoft Fluent Emoji 3D) for the "
                                 "object_sticker overlay."},
}
SOURCE_DEFAULTS["tabler"]["flags"] = ["icon_svg"]


def _defaults(record: dict) -> dict:
    name = record["id"].split(":", 1)[-1]
    return {key: value.replace("{name}", name) if isinstance(value, str) else value
            for key, value in SOURCE_DEFAULTS.get(record.get("source", ""), {}).items()}


def expand(record: dict) -> dict:
    """A catalog record with its source's shared fields filled in."""
    return {**_defaults(record), **record}


def compact(record: dict) -> dict:
    """A record without the fields its source shares (the reverse of expand)."""
    shared = _defaults(record)
    return {key: value for key, value in record.items() if key not in shared or shared[key] != value}


def load_catalog(path=None) -> dict:
    """The shipped catalog ({"format", "version", "built", "assets": [...]}); MotionAssetError when it is damaged."""
    target = Path(path) if path else CATALOG_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise MotionAssetError(f"The motion asset catalog cannot be read ({target.name}): {error}") from error
    if data.get("format") != FORMAT or not isinstance(data.get("assets"), list):
        raise MotionAssetError(f"{target.name} is not a Cutroom motion asset catalog.")
    data["assets"] = [expand(record) for record in data["assets"]]
    return data


def licence_of(entry: dict) -> dict:
    """{"licence", "licence_url", "credit", "source_name", "terms"} of an asset: its own licence when the record has
    one (a HyperFrames item), else its source's."""
    source = SOURCES.get(entry.get("source", ""), {})
    credit = str(entry.get("credit", source.get("credit", "")) or "")
    if "{creator}" in credit:
        creator = str(entry.get("creator") or "").strip()
        credit = credit.replace("{creator}", creator) if creator else ""
    return {"licence": str(entry.get("licence") or source.get("licence", "")),
            "licence_url": str(source.get("licence_url", "")), "credit": credit,
            "source_name": str(source.get("name", entry.get("source", ""))), "terms": str(source.get("terms", ""))}


def _haystack(entry: dict) -> tuple[set, set, set]:
    name = set(tokens(entry["id"].split(":", 1)[-1], entry.get("name", "")))
    tags = set(tokens(entry.get("tags", []), entry.get("category", "").replace("_", " ")))
    words = set(tokens(entry.get("description", "")))
    return name, tags, words


_SHIPPED: list = []
_HAYSTACKS: dict = {}   # Asset ids are unique (an imported file's id holds its SHA-256), so one cache serves all.


def shipped_assets() -> list[dict]:
    """The shipped catalog's records, read once per run (the records are never changed in place)."""
    if not _SHIPPED:
        _SHIPPED[:] = load_catalog()["assets"]
    return list(_SHIPPED)


def score(entry: dict, words: list[str], haystack=None) -> float:
    """How well an asset matches the query words: a tag or name hit 3, a description hit 1; a word's synonyms
    (KEYWORDS) half as much. 0 when no word matches."""
    if not words:
        return 1.0
    name, tags, description = haystack or _haystack(entry)
    total = 0.0
    for word in words:
        best = 3.0 if word in tags or word in name else 1.0 if word in description else 0.0
        if not best:
            for synonym in KEYWORDS.get(word, ()):
                best = max(best, 1.5 if synonym in tags or synonym in name else 0.5 if synonym in description else 0)
        total += best
    return total


class Http:
    """The network for downloads: urllib with a cookie jar (Kenney's download link needs the page's cookie), a
    timeout and a size limit. Tests pass a fake with the same get()."""

    def __init__(self, timeout: float = 60.0):
        import http.cookiejar
        import urllib.request
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(self, url: str, headers: dict | None = None, params: dict | None = None,
            limit: int = MAX_FILE_BYTES) -> bytes:
        import urllib.error
        import urllib.parse
        import urllib.request
        if params:
            url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(params)}"
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with self._opener.open(request, timeout=self.timeout) as answer:
                length = int(answer.headers.get("Content-Length") or 0)
                if length > limit:
                    raise MotionAssetError(f"The file is {length // 1_048_576} MB, more than Cutroom takes "
                                           f"({limit // 1_048_576} MB).")
                data = answer.read(limit + 1)
        except urllib.error.HTTPError as error:
            raise MotionAssetError(f"The site answered {error.code} ({error.reason}).") from error
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            raise MotionAssetError(f"No connection to the site ({getattr(error, 'reason', error)}). Check the "
                                   "internet and try again.") from error
        if len(data) > limit:
            raise MotionAssetError(f"The file is larger than Cutroom takes ({limit // 1_048_576} MB).")
        return data

    def get_json(self, url: str, headers: dict | None = None, params: dict | None = None):
        try:
            return json.loads(self.get(url, headers, params, limit=8 * 1024 * 1024))
        except ValueError as error:
            if isinstance(error, MotionAssetError):
                raise
            raise MotionAssetError("The site's answer was not readable.") from error


class OfflineHttp:
    """No network at all (command examples, the Self-Test): every request is refused in plain words."""

    def get(self, url, headers=None, params=None, limit=MAX_FILE_BYTES):
        raise MotionAssetError("No network here: this asset is not in the cache yet.")

    def get_json(self, url, headers=None, params=None):
        raise MotionAssetError("No network here: this asset is not in the cache yet.")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class MotionAssets:
    """The motion asset library of one data folder: search the catalog, fetch an asset into the cache.
    ``data_dir`` None: search only (no cache). ``http``: the network (Http by default). ``catalog``: the asset
    records (the shipped catalog by default); ``extra`` records are added (the fixture's test assets)."""

    def __init__(self, data_dir=None, *, http=None, catalog: list | None = None, extra=(), keys: dict | None = None):
        self.root = Path(data_dir) / FOLDER_NAME if data_dir is not None else None
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.http = http if http is not None else Http()
        # The shipped catalog comes with the two built-in test assets (no network: examples and agents' dry runs);
        # search shows them only when asked for source "cutroom".
        records = list(catalog) if catalog is not None else [*shipped_assets(), *TEST_ASSETS]
        self._entries = {record["id"]: record for record in [*records, *extra]}
        self._keys = dict(keys or {})       # Stock keys given directly (tests); else read from the data folder.
        self._lock = threading.RLock()
        self._words = _HAYSTACKS            # id -> (name, tag, description words), shared, made on first search.
        self._entries.update(self._read_json("own.json").get("assets", {}))  # Files the owner imported by hand.

    # ------------------------------------------------------------------ records
    def entries(self) -> list[dict]:
        return list(self._entries.values())

    def entry(self, asset_id: str) -> dict:
        record = self._entries.get(str(asset_id or "").strip())
        if record is None and str(asset_id).split(":", 1)[0] in ("pixabay", "pexels"):
            record = self._stock_seen().get(str(asset_id))
        if record is None:
            raise MotionAssetError(f"There is no motion asset '{asset_id}'. Search with motion.assets_search first.")
        return record

    def counts(self) -> dict:
        """{category: number of assets} of the catalog."""
        found = {category: 0 for category in CATEGORIES}
        for record in self._entries.values():
            found[record["category"]] = found.get(record["category"], 0) + 1
        return found

    # ------------------------------------------------------------------ search
    def search(self, query: str = "", *, category: str = "", source: str = "", aspect: str = "", limit: int = 12,
               include_brand: bool = False, animated: bool | None = None,
               include_borderline: bool = False) -> list[dict]:
        """The best matching records, best first: every query word (or one of its KEYWORDS) must match unless
        nothing matches every word, then the records matching the most words. Brand assets only when asked
        (include_brand, or the query names YouTube / Instagram / subscribe); "borderline" sounds (tonal: bells,
        chimes, synth tones) only with include_borderline."""
        if category and category not in CATEGORIES:
            raise MotionAssetError(f"A category is one of: {', '.join(CATEGORIES)}.")
        if aspect and aspect not in ASPECTS:
            raise MotionAssetError(f"An aspect is one of: {', '.join(ASPECTS)}.")
        words = tokens(query)
        include_brand = include_brand or bool(set(words) & (ALLOWED_BRANDS | {"subscribe", "brand"}))
        installed = self.installed()
        found = []
        for record in self._entries.values():
            if category and record["category"] != category or source and record["source"] != source or (
                    record["source"] == "cutroom" and source != "cutroom"):
                continue
            if aspect and record.get("aspect", "any") not in (aspect, "any"):
                continue
            flags = record.get("flags", ())
            if "brand" in flags and not include_brand or "borderline" in flags and not include_borderline:
                continue
            if animated is not None and bool(record.get("duration_ms")) != animated:
                continue
            haystack = self._words.get(record["id"])
            if haystack is None:
                haystack = self._words[record["id"]] = _haystack(record)
            value = score(record, words, haystack)
            hits = sum(1 for word in words if score(record, [word], haystack) > 0)
            if value > 0:
                found.append((hits, value, record))
        if words and found:
            most = max(hits for hits, _value, _record in found)
            found = [item for item in found if item[0] == most]
        found.sort(key=lambda item: (-item[1], record_rank(item[2]), item[2]["id"] not in installed, item[2]["id"]))
        return [record for _hits, _value, record in found[:max(1, min(int(limit), 100))]]

    def describe(self, record: dict, installed: dict | None = None) -> dict:
        """One search hit for a planner: what the asset is, where it is from, its licence and credit, its slots."""
        terms = licence_of(record)
        installed = self.installed() if installed is None else installed
        hit = {"id": record["id"], "name": record.get("name", ""), "category": record["category"],
               "source": terms["source_name"], "licence": terms["licence"], "credit": terms["credit"],
               "format": record.get("format", ""), "tags": list(record.get("tags", []))[:8],
               "duration_ms": int(record.get("duration_ms", 0) or 0), "aspect": record.get("aspect", "any"),
               "colour_slots": dict(record.get("colour_slots", {})),
               "text_slots": sorted(record.get("text_slots", {})), "flags": list(record.get("flags", [])),
               "description": record.get("description", "")[:200], "installed": record["id"] in installed}
        if record.get("page_url"):
            hit["page_url"] = record["page_url"]
        return hit

    # ------------------------------------------------------------------ the cache
    def _need_root(self) -> Path:
        if self.root is None:
            raise MotionAssetError("Cutroom's data folder is not known here, so nothing can be downloaded. Open "
                                   "Cutroom's window (or give a data folder) and try again.")
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root

    def _read_json(self, name: str) -> dict:
        if self.root is None:
            return {}
        with self._lock:  # Windows cannot replace a file another thread is reading.
            try:
                data = json.loads((self.root / name).read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                return {}

    def _write_json(self, name: str, data: dict) -> None:
        root = self._need_root()
        with self._lock:
            descriptor, temporary = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=root)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump(data, stream, indent=1, ensure_ascii=False)
                for attempt in range(5):  # A virus scanner may hold the old file a moment.
                    try:
                        os.replace(temporary, root / name)
                        break
                    except PermissionError:
                        if attempt == 4:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            finally:
                Path(temporary).unlink(missing_ok=True)

    def installed(self) -> dict:
        """{asset id: {"path" (inside the cache), "sha256", "size", "date"}} of what is in the cache."""
        return dict(self._read_json("installed.json").get("assets", {}))

    def path_of(self, asset_id: str) -> Path | None:
        """The cached file of an asset, None when it is not in the cache (or was changed or removed)."""
        record = self.installed().get(asset_id)
        if not record or self.root is None:
            return None
        path = self.root / record["path"]
        try:
            if path.stat().st_size != record["size"]:
                return None
        except OSError:
            return None
        return path

    @staticmethod
    def _write_file(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".asset.", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def _store(self, record: dict, data: bytes, extra: dict | None = None, extra_files=()) -> dict:
        """Keep an asset's bytes in the cache: files/<source>/<name><suffix>, or with extra files (a HyperFrames
        item's script, a font's OFL.txt) files/<source>/<name>/<file> with the extra files beside it."""
        root = self._need_root()
        source, name = record["id"].split(":", 1)
        suffix = FORMATS.get(record.get("format", ""), Path(record.get("file", "")).suffix or ".bin")
        if extra_files:
            folder = f"files/{source}/{name}"
            relative = f"{folder}/{Path(record.get('file') or name).stem}{suffix}"
            for path, content in extra_files:
                if ".." in Path(path).parts or Path(path).is_absolute():
                    raise MotionAssetError(f"'{record['id']}' names a file outside its folder.")
                self._write_file(root / folder / path, content)
        else:
            relative = f"files/{source}/{name}{suffix}"
        target = root / relative
        self._write_file(target, data)
        with self._lock:
            index = self._read_json("installed.json")
            assets = index.setdefault("assets", {})
            assets[record["id"]] = {"path": relative, "sha256": _sha256(data), "size": len(data), "date": _now(),
                                    "source": source, **(extra or {})}
            index["format"] = FORMAT
            self._write_json("installed.json", index)
        return assets[record["id"]]

    def _licence_note(self, source_id: str, text: str = "") -> None:
        """licences/<source>.txt beside the files: the source's terms (and its licence file when it has one)."""
        source = SOURCES[source_id]
        folder = self._need_root() / "licences"
        folder.mkdir(exist_ok=True)
        target = folder / f"{source_id}.txt"
        if target.is_file() and not text:
            return
        lines = [f"{source['name']} - {source['licence']} ({source['licence_url']})", f"From: {source['home']}",
                 f"Pinned: {source['pin']}", "", source["terms"]]
        target.write_text("\n".join(lines) + ("\n\n" + text if text else "") + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ fetching
    def fetch(self, asset_id: str) -> dict:
        """Bring one asset into the cache (a download the first time, checked against its SHA-256; offline after
        that) and return {id, path, sha256, size, cached, name, category, licence, credit, source, format}."""
        record = self.entry(asset_id)
        source = SOURCES.get(record["source"])
        if source is None:
            raise MotionAssetError(f"'{asset_id}' comes from an unknown source.")
        path = self.path_of(record["id"])
        cached = path is not None
        if not cached:
            kind = source["kind"]
            extras = []
            if kind == "builtin":
                data = TEST_FILES[record["id"]]
            elif kind == "bundled":
                try:
                    data = (BUNDLED_ROOT / record["file"]).read_bytes()
                except OSError as error:
                    raise MotionAssetError(f"The file of '{record['id']}' is missing from Cutroom's folder. "
                                           "Install Cutroom again.") from error
            elif kind == "files":
                url = source["base"] + record["file"]
                reason = refused_source(url)
                if reason:
                    raise MotionAssetError(reason)
                data = self.http.get(url)
                folder = record["file"].rsplit("/", 1)[0] + "/" if "/" in record["file"] else ""
                for path, sha256, _size in record.get("extra_files", []):
                    content = self.http.get(source["base"] + folder + path)
                    if _sha256(content) != sha256:
                        raise MotionAssetError(f"A downloaded file of '{record['id']}' ({path}) is not the pinned "
                                               "one (its SHA-256 differs), so nothing was kept.")
                    extras.append((path, content))
            elif kind == "archive":
                data = self._member(record["source"], record["file"])
            elif kind == "own":
                raise MotionAssetError(f"The file of '{record['id']}' is no longer in the cache. Import it again.")
            else:
                return self.fetch_stock(record["id"])
            if record.get("sha256") and _sha256(data) != record["sha256"]:
                raise MotionAssetError(f"The downloaded file of '{record['id']}' is not the pinned one (its "
                                       "SHA-256 differs), so it was not kept. The source may have changed it.")
            self._store(record, data, extra_files=extras)
            if source["kind"] not in ("archive", "own"):
                self._licence_note(record["source"])
            path = self.path_of(record["id"])
        terms = licence_of(record)
        stored = self.installed()[record["id"]]
        return {"id": record["id"], "path": str(path), "sha256": stored["sha256"], "size": stored["size"],
                "cached": cached, "name": record.get("name", ""), "category": record["category"],
                "format": record.get("format", ""), "licence": terms["licence"], "credit": terms["credit"],
                "source": terms["source_name"]}

    def _archive(self, source_id: str) -> Path:
        """The source's pinned archive in the cache, downloaded and checked once."""
        spec = SOURCES[source_id]["archive"]
        folder = self._need_root() / "archives"
        folder.mkdir(exist_ok=True)
        target = folder / spec["name"]
        with self._lock:
            if target.is_file() and target.stat().st_size == spec["size"]:
                return target
            if spec.get("kenney_page"):
                self.http.get(spec["kenney_page"], limit=4 * 1024 * 1024)  # The page's cookie.
                answer = self.http.get_json(f"https://kenney.nl/download-link/{spec['kenney_id']}",
                                            {"Referer": spec["kenney_page"]})
                url = str((answer or {}).get("url", "")) if isinstance(answer, dict) else ""
                if not url.startswith("https://kenney.nl/download/"):
                    raise MotionAssetError("Kenney's site gave no download link. Try again later.")
            else:
                url = spec["url"]
            data = self.http.get(url, {"Referer": spec.get("kenney_page", "")} if spec.get("kenney_page") else None,
                                 limit=MAX_ARCHIVE_BYTES)
            if len(data) != spec["size"] or _sha256(data) != spec["sha256"]:
                raise MotionAssetError(f"The downloaded {spec['name']} is not the pinned one (its SHA-256 differs), "
                                       "so it was not kept. The source may have changed it.")
            temporary = target.with_name(target.name + ".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, target)
            notice = self._read_member(target, spec["licence_member"]).decode("utf-8", "replace") \
                if spec.get("licence_member") else ""
            self._licence_note(source_id, notice)
            return target

    @staticmethod
    def _read_member(archive: Path, member: str) -> bytes:
        try:
            if archive.suffix == ".tgz":
                with tarfile.open(archive, "r:gz") as bundle:
                    stream = bundle.extractfile(member)
                    if stream is None:
                        raise KeyError(member)
                    return stream.read()
            with zipfile.ZipFile(archive) as bundle:
                return bundle.read(member)
        except (KeyError, OSError, tarfile.TarError, zipfile.BadZipFile) as error:
            raise MotionAssetError(f"{member} is not in {archive.name}.") from error

    def _member(self, source_id: str, member: str) -> bytes:
        return self._read_member(self._archive(source_id), member)

    def fetch_many(self, asset_ids, progress=None, cancel=None, workers: int = 4) -> dict:
        """Fetch several assets (the starter pack), ``workers`` at a time; one that fails does not stop the rest.
        ``progress(done, total, id)`` is called on the calling thread. Returns {"fetched", "cached", "failed":
        {id: reason}, "bytes" (downloaded, archives included), "seconds"}."""
        import concurrent.futures
        start = time.perf_counter()
        before = self._cache_bytes()
        fetched, cached, failed = [], [], {}
        ids = list(dict.fromkeys(asset_ids))

        def one(asset_id):
            if cancel is not None and cancel():
                return asset_id, None
            try:
                return asset_id, self.fetch(asset_id)["cached"]
            except MotionAssetError as error:
                return asset_id, str(error)

        with concurrent.futures.ThreadPoolExecutor(max(1, min(int(workers), 8))) as pool:
            jobs = [pool.submit(one, asset_id) for asset_id in ids]
            for number, job in enumerate(concurrent.futures.as_completed(jobs)):
                asset_id, answer = job.result()
                if isinstance(answer, str):
                    failed[asset_id] = answer
                elif answer is not None:
                    (cached if answer else fetched).append(asset_id)
                if progress is not None:
                    progress(number + 1, len(ids), asset_id)
        return {"fetched": sorted(fetched), "cached": sorted(cached), "failed": failed,
                "bytes": self._cache_bytes() - before, "seconds": round(time.perf_counter() - start, 2)}

    def fetch_starter_pack(self, progress=None, cancel=None) -> dict:
        return self.fetch_many(STARTER_PACK, progress, cancel)

    def _cache_bytes(self) -> int:
        if self.root is None or not self.root.is_dir():
            return 0
        return sum(path.stat().st_size for path in self.root.rglob("*") if path.is_file())

    # ------------------------------------------------------------------ stock clips (Pixabay, Pexels)
    def stock_key(self, provider: str) -> str:
        """The owner's own key for Pixabay / Pexels: given to this library, else Cutroom's key store, else the
        Asset Hub's (where Keys... keeps it). "" when none is stored."""
        if provider in self._keys:
            return str(self._keys[provider] or "")
        if self.data_dir is None:
            return ""
        try:
            import secret_store
            key = secret_store.Secrets(self.data_dir).get(provider)
            if key:
                return key
        except Exception:  # A missing or unreadable store is "no key here" (never an error with a key in it).
            pass
        try:
            import base64
            from ai_providers import _dpapi
            stored = json.loads((self.data_dir / "extensions-data" / "asset-hub" / "secrets.json")
                                .read_text(encoding="utf-8")).get(provider)
            return _dpapi(base64.b64decode(stored), protect=False).decode("utf-8") if stored else ""
        except Exception:
            return ""

    def _stock_seen(self) -> dict:
        """The stock search answers of the last STOCK_KEEP_HOURS hours, by id."""
        data = self._read_json("stock_seen.json").get("results", {})
        limit = datetime.now() - timedelta(hours=STOCK_KEEP_HOURS)
        found = {}
        for ident, record in data.items():
            try:
                if datetime.fromisoformat(record["seen"]) >= limit:
                    found[ident] = record
            except (KeyError, TypeError, ValueError):
                continue
        return found

    def search_stock(self, provider: str, query: str, limit: int = 8) -> list[dict]:
        """Video clips on Pixabay or Pexels for the words, with the owner's own key (one request). The answers are
        kept 24 hours (so motion.asset_fetch can bring one in) and never shared."""
        if provider not in ("pixabay", "pexels"):
            raise MotionAssetError("Stock clips come from 'pixabay' or 'pexels'.")
        words = " ".join(tokens(query))[:100]
        if not words:
            raise MotionAssetError("Give a few words to search for.")
        key = self.stock_key(provider)
        if not key:
            raise MotionAssetError(f"No {SOURCES[provider]['name']} key is stored. Add your own free key in Asset "
                                   "Hub > Keys..., then search again.")
        limit = max(3, min(int(limit), 20))
        results = []
        if provider == "pixabay":
            data = self.http.get_json("https://pixabay.com/api/videos/", None,
                                      {"key": key, "q": words, "safesearch": "true", "per_page": limit})
            for item in (data or {}).get("hits", []) if isinstance(data, dict) else []:
                videos = item.get("videos") or {}
                chosen = videos.get("medium") or videos.get("large") or videos.get("small") or {}
                results.append(self._stock_record(provider, item.get("id"), str(item.get("tags", "")),
                                                  str(item.get("user", "")), str(item.get("pageURL", "")),
                                                  str(chosen.get("url", "")), item.get("duration"),
                                                  chosen.get("width"), chosen.get("height")))
        else:
            data = self.http.get_json("https://api.pexels.com/videos/search", {"Authorization": key},
                                      {"query": words, "per_page": limit})
            for item in (data or {}).get("videos", []) if isinstance(data, dict) else []:
                files = sorted((f for f in item.get("video_files", []) if isinstance(f, dict) and f.get("link")),
                               key=lambda f: int(f.get("width") or 0), reverse=True)
                chosen = next((f for f in files if int(f.get("width") or 0) <= 1920), files[-1] if files else {})
                results.append(self._stock_record(provider, item.get("id"), str(item.get("url", "")).rstrip("/")
                                                  .rsplit("/", 1)[-1].replace("-", " "),
                                                  str((item.get("user") or {}).get("name", "")),
                                                  str(item.get("url", "")), str(chosen.get("link", "")),
                                                  item.get("duration"), chosen.get("width"), chosen.get("height")))
        results = [record for record in results if record["download"] and not blocked_reason(record["tags"])]
        if self.root is not None:
            with self._lock:
                seen = self._stock_seen()
                seen.update({record["id"]: record for record in results})
                self._write_json("stock_seen.json", {"format": FORMAT, "results": seen})
        return results

    @staticmethod
    def _stock_record(provider, ident, words, creator, page, download, seconds, width, height) -> dict:
        try:
            duration = int(float(seconds or 0) * 1000)
        except (TypeError, ValueError):
            duration = 0
        tags = [word for word in tokens(words) if len(word) > 1][:12]
        return {"id": f"{provider}:{int(ident)}", "source": provider, "name": f"{SOURCES[provider]['name']} clip "
                f"{int(ident)}", "category": "scene", "tags": tags, "format": "mp4", "file": "", "sha256": "",
                "duration_ms": duration, "width": int(width or 0), "height": int(height or 0),
                "aspect": aspect_of(width, height), "creator": creator[:120], "page_url": page[:300],
                "download": download, "seen": _now(), "description": f"By {creator} on {SOURCES[provider]['name']}."}

    def fetch_stock(self, asset_id: str) -> dict:
        """Bring one stock clip seen in a search of the last 24 hours into the cache (one file; at most
        DAILY_STOCK_LIMIT a day). Its source page and creator are kept for the credit."""
        record = self._stock_seen().get(asset_id)
        if record is None:
            raise MotionAssetError(f"'{asset_id}' was not in a stock search of the last {STOCK_KEEP_HOURS} hours. "
                                   "Search again, then fetch it.")
        path = self.path_of(asset_id)
        if path is None:
            today = datetime.now().date().isoformat()
            done = sum(1 for item in self.installed().values()
                       if item.get("source") == record["source"] and str(item.get("date", "")).startswith(today))
            if done >= DAILY_STOCK_LIMIT:
                raise MotionAssetError(f"{done} clips from {SOURCES[record['source']]['name']} were fetched today; "
                                       "its terms ask for no mass downloads. Try again tomorrow.")
            reason = refused_source(record["download"])
            if reason:
                raise MotionAssetError(reason)
            data = self.http.get(record["download"])
            self._store(record, data, {"creator": record.get("creator", ""), "page_url": record.get("page_url", "")})
            self._licence_note(record["source"])
            path = self.path_of(asset_id)
            cached = False
        else:
            cached = True
        stored = self.installed()[asset_id]
        terms = licence_of(record)
        return {"id": asset_id, "path": str(path), "sha256": stored["sha256"], "size": stored["size"],
                "cached": cached, "name": record["name"], "category": record["category"], "format": "mp4",
                "licence": terms["licence"], "credit": terms["credit"], "source": terms["source_name"],
                "page_url": record.get("page_url", "")}

    # ------------------------------------------------------------------ files the owner downloaded by hand
    IMPORT_KINDS = {".json": ("lottie", "accent"), ".lottie": ("lottie", "accent"), ".svg": ("svg", "icon"),
                    ".png": ("png", "accent"), ".webp": ("png", "accent"), ".wav": ("wav", "sfx"),
                    ".mp3": ("mp3", "sfx"), ".ogg": ("ogg", "sfx"), ".flac": ("flac", "sfx"), ".ttf": ("ttf", "font"),
                    ".otf": ("otf", "font"), ".mp4": ("mp4", "scene"), ".mov": ("mov", "scene"),
                    ".webm": ("webm", "scene")}

    def import_by_hand(self, path, source: str, *, licence: str = "", credit: str = "", url: str = "",
                       name: str = "", category: str = "", tags=()) -> dict:
        """Add a file the owner downloaded himself (Lordicon, LottieFiles, Sonniss, Mixkit, Zapsplat ...) to the
        library: copied into the cache, its source, licence and credit kept word for word as he wrote them.
        Refused: a source that is never allowed (NEVER_SOURCES), a licence that does not allow a monetised
        channel, a file the content filter keeps out. Returns the fetch() answer of the new asset."""
        source = str(source or "").strip().casefold()
        if source in NEVER_SOURCES:
            raise MotionAssetError(NEVER_SOURCES[source])
        if source not in BY_HAND_SOURCES:
            raise MotionAssetError(f"Where is the file from? One of: {', '.join(BY_HAND_SOURCES)}.")
        title, default_licence, default_credit = BY_HAND_SOURCES[source]
        licence = str(licence or default_licence).strip()[:200]
        if source == "mixkit" and "restricted" in licence.casefold():
            raise MotionAssetError(NEVER_SOURCES["mixkit-restricted"])
        from asset_library import licence_refusal
        refusal = licence_refusal({"licence": licence, "name": name or Path(str(path)).name})
        if refusal:
            raise MotionAssetError(refusal)
        file = Path(path)
        kind = self.IMPORT_KINDS.get(file.suffix.casefold())
        if kind is None:
            raise MotionAssetError(f"Choose a file of one of these kinds: {', '.join(sorted(self.IMPORT_KINDS))}.")
        try:
            data = file.read_bytes()
        except OSError as error:
            raise MotionAssetError(f"The file cannot be read: {error}") from error
        if not data or len(data) > MAX_FILE_BYTES:
            raise MotionAssetError(f"The file is empty or larger than {MAX_FILE_BYTES // 1_048_576} MB.")
        name = str(name or file.stem).strip()[:120]
        reason = blocked_reason(name, list(tags))
        if reason:
            raise MotionAssetError(f"Cutroom keeps this out of the motion library: it looks like {reason}.")
        if category and category not in CATEGORIES:
            raise MotionAssetError(f"A category is one of: {', '.join(CATEGORIES)}.")
        digest = _sha256(data)
        slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:40] or "file"
        record = {"id": f"own:{slug}-{digest[:8]}", "source": "own", "by_hand": source, "name": name,
                  "category": category or kind[1], "tags": _clean_tags(name, list(tags), title)[:12],
                  "format": kind[0], "file": file.name, "sha256": digest, "size": len(data), "licence": licence,
                  "credit": str(credit or default_credit).replace("\r\n", "\n").strip()[:500],
                  "page_url": str(url or "").strip()[:300], "aspect": "any",
                  "description": f"Imported by hand from {title}."}
        with self._lock:
            self._store(record, data, {"by_hand": source})
            own = self._read_json("own.json")
            own.setdefault("assets", {})[record["id"]] = record
            own["format"] = FORMAT
            self._write_json("own.json", own)
            self._entries[record["id"]] = record
        return self.fetch(record["id"])

    # ------------------------------------------------------------------ credits
    def credit_lines(self, paths) -> list[str]:
        """The description's credit lines of the cached assets among ``paths`` (the files a project uses): each
        asset's credit once, in order; "" credits (CC0, MIT, Apache, Pixabay) add nothing."""
        if self.root is None:
            return []
        by_path = {}
        for asset_id, stored in self.installed().items():
            by_path[os.path.normcase(os.path.abspath(self.root / stored["path"]))] = (asset_id, stored)
        lines = []
        for path in paths:
            found = by_path.get(os.path.normcase(os.path.abspath(str(path))))
            if found is None:
                continue
            asset_id, stored = found
            record = self._entries.get(asset_id) or {"id": asset_id, "source": stored.get("source", ""),
                                                     "creator": stored.get("creator", "")}
            record = {**record, "creator": stored.get("creator") or record.get("creator", "")}
            credit = licence_of(record)["credit"].strip()
            if credit and credit not in lines:
                lines.append(credit)
        return lines


def record_rank(record: dict) -> int:
    """Among equal scores: animated before still, Lottie before other formats."""
    return (0 if record.get("duration_ms") else 2) + (0 if record.get("format") == "lottie" else 1)


# ----------------------------------------------------------------------------- the data folder and the commands
DATA_DIR: Path | None = None


def configure(data_dir) -> None:
    """The data folder whose motion-assets/ cache the commands use (the window sets it at start)."""
    global DATA_DIR
    DATA_DIR = Path(data_dir) if data_dir is not None else None


def data_dir() -> Path | None:
    """configure()'s folder, else the open window's data folder (ai_local's install folder <data>/ai), else
    CUTROOM_DATA_DIR; None when none is known."""
    if DATA_DIR is not None:
        return Path(DATA_DIR)
    import sys
    ai_local = sys.modules.get("ai_local")
    folder = getattr(ai_local, "_FOLDER", None) if ai_local is not None else None
    if folder is not None:
        return Path(folder).parent
    configured = os.environ.get("CUTROOM_DATA_DIR")
    return Path(configured) if configured else None


_SHARED: dict = {}


def library_of(editor) -> MotionAssets:
    """The editor's motion asset library: its own ``motion_asset_library`` when set (a fixture's), else one on
    the data folder (data_dir()), kept per folder."""
    own = getattr(editor, "motion_asset_library", None)
    if own is not None:
        return own
    folder = data_dir()
    if folder is None:  # A run outside the window (headless.configure, the MCP server): its template library's
        store = getattr(editor, "template_store", None)  # folder is <data>/templates.
        root = getattr(store, "root", None)
        if root is not None and Path(root).name == "templates":
            folder = Path(root).parent
    key = str(folder) if folder is not None else ""
    if key not in _SHARED:
        _SHARED[key] = MotionAssets(folder)
    return _SHARED[key]


def motion_assets_search(self, query: str = "", category: str = "", source: str = "", aspect: str = "",
                         limit: int = 12, include_brand: bool = False, online: bool = False,
                         include_borderline: bool = False) -> dict:
    """motion.assets_search: ready-made motion assets for the words (read-only)."""
    library = library_of(self)
    hits = library.search(query, category=category, source=source, aspect=aspect, limit=limit,
                          include_brand=include_brand, include_borderline=include_borderline)
    installed = library.installed()
    result = {"hits": [library.describe(record, installed) for record in hits], "total": len(library.entries()),
              "categories": list(CATEGORIES), "note": ""}
    if not hits:
        result["note"] = "Nothing matched. Try a simpler word (heart, book, clock, light) or another category."
    if online:
        stock, notes = [], []
        for provider in ("pexels", "pixabay"):
            if not library.stock_key(provider):
                notes.append(f"No {SOURCES[provider]['name']} key is stored.")
                continue
            try:
                stock += [library.describe(record, installed) for record in library.search_stock(provider, query)]
            except MotionAssetError as error:
                notes.append(f"{SOURCES[provider]['name']}: {error}")
        result["stock"] = stock
        result["note"] = " ".join(part for part in (result["note"], *notes) if part)
    return result


def motion_asset_fetch(self, asset_id: str) -> dict:
    """motion.asset_fetch: one asset into the cache (offline after the first time)."""
    if not isinstance(asset_id, str) or not ID.fullmatch(asset_id.strip()):
        raise MotionAssetError("An asset id looks like 'tabler:heart' or 'drift:circle-iris' (from "
                               "motion.assets_search).")
    return library_of(self).fetch(asset_id.strip())


def motion_asset_import(self, path: str, source: str, licence: str = "", credit: str = "", url: str = "",
                        name: str = "", category: str = "") -> dict:
    """motion.asset_import: a file the owner downloaded by hand into the motion library (owner-only)."""
    return library_of(self).import_by_hand(path, source, licence=licence, credit=credit, url=url, name=name,
                                           category=category)


METHODS = {"motion_assets_search": motion_assets_search, "motion_asset_fetch": motion_asset_fetch,
           "motion_asset_import": motion_asset_import}


def attach(editor_class) -> None:
    """Give the Editor motion.assets_search, motion.asset_fetch and motion.asset_import, with
    ``motion_asset_library`` (None: the library on data_dir())."""
    if "motion_asset_library" not in editor_class.__dict__:
        editor_class.motion_asset_library = None
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def fixture_library(folder) -> MotionAssets:
    """The command examples' library: the shipped catalog plus the two test assets, a temporary cache, no
    network (the test assets are in this file)."""
    return MotionAssets(folder, http=OfflineHttp(), extra=TEST_ASSETS, keys={"pixabay": "", "pexels": ""})


def credit_lines(project, folder=None) -> list[str]:
    """The credit lines of the motion assets a project uses (its sources' files in the cache), for Publishing's
    description; [] when the data folder is unknown."""
    folder = Path(folder) if folder is not None else data_dir()
    if folder is None:
        return []
    paths = [str(getattr(source, "path", "") or "") for source in getattr(project, "sources", [])]
    return MotionAssets(folder, http=OfflineHttp()).credit_lines([path for path in paths if path])


# ----------------------------------------------------------------------------- building the catalog
# The shipped catalog is made once from each source's own metadata (docs/MOTION_ASSETS.md, "Building the
# catalog"); every record passes blocked_reason first.
DRIFT_CATEGORY = {"lower-thirds": "lower_third", "callouts": "callout", "call-to-action": "accent",
                  "reactions": "accent", "broadcast": "accent", "app-ui": "accent", "devices": "accent",
                  "status-icons": "icon", "transitions": "transition", "infographics": "infographic",
                  "seasonal": "accent"}
PARTICLE_WORDS = {"confetti", "sparkle", "sparkles", "fireworks", "snowfall", "rain", "petal", "leaves", "burst",
                  "glitter", "bubbles", "balloons"}


def _entry(**fields) -> dict:
    """A catalog record with its empty fields left out (the catalog stays small)."""
    return {key: value for key, value in fields.items() if value not in ("", None, [], {}, ())}


def _clean_tags(*groups) -> list[str]:
    seen = []
    for word in tokens(*groups):
        if len(word) > 1 and word not in seen and not word.isdigit():
            seen.append(word)
    return seen[:16]


def drift_entries(meta_by_folder: dict) -> list[dict]:
    """Records of Drift-Assets from {"lottie/<category>/<id>": {"meta": asset.json, "files": {file: {sha256,
    size, text_layers}}}}: one per variant (the first variant is "drift:<id>", the others "drift:<id>--<variant>")."""
    found = []
    for folder, data in sorted(meta_by_folder.items()):
        meta, files = data["meta"], data["files"]
        group = folder.split("/")[1]
        if group not in DRIFT_CATEGORY:
            continue
        variants = meta.get("variants") or [{"id": "", "file": meta["file"]}]
        for number, variant in enumerate(variants):
            ident = meta["id"] + ("" if number == 0 else f"--{variant['id']}")
            name = meta["name"] + ("" if number == 0 else f" - {variant.get('name', variant['id'])}")
            description = str(variant.get("description") or meta.get("description", ""))
            texts = (ident, meta["name"], meta.get("tags", []), description)
            if blocked_reason(*texts):
                continue
            category = DRIFT_CATEGORY[group]
            words = set(tokens(ident, meta.get("tags", [])))
            if category == "callout" and "arrow" in words:
                category = "arrow"
            elif category == "accent" and words & PARTICLE_WORDS:
                category = "particles"
            elif group == "broadcast" and words & {"countdown", "timer", "poll"}:
                category = "infographic"
            file_info = files.get(variant["file"], {})
            width, height = variant.get("width", meta["width"]), variant.get("height", meta["height"])
            areas = variant.get("textAreas") or meta.get("textAreas") or (
                {"text": variant.get("textArea") or meta.get("textArea")} if (variant.get("textArea") or
                                                                             meta.get("textArea")) else {})
            flags = [flag for flag, on in (("brand", is_brand(ident, meta["name"])),  # Names only: tags are loose.
                                            ("text_layer", file_info.get("text_layers")),
                                            ("loop", (variant.get("playback") or meta.get("playback")) == "loop"))
                     if on]
            if group == "call-to-action":
                flags.append("cta")
            found.append(_entry(
                id=f"drift:{ident}", source="drift", name=name, category=category,
                tags=_clean_tags(meta.get("tags", []), group.replace("-", " ")),
                file=f"{folder}/{variant['file']}", format="lottie", sha256=file_info.get("sha256", ""),
                size=file_info.get("size", 0), duration_ms=int(round(float(variant.get("duration", meta["duration"]))
                                                                     * 1000)),
                width=width, height=height, aspect=aspect_of(width, height),
                colour_slots=dict(variant.get("slots") or meta.get("slots") or {}),
                text_slots={key: list(box) for key, box in areas.items() if box},
                playback=variant.get("playback") or meta.get("playback", ""), flags=flags,
                description=description[:240]))
    return found


def useanimations_entries(icons: list, hashes: dict) -> list[dict]:
    """Records of useAnimations from its icons.json list and {id: {sha256, size, text_layers}}."""
    found = []
    for icon in icons:
        ident = icon["id"]
        texts = (ident, icon.get("title", ""), icon.get("keywords", []))
        if blocked_reason(ident, icon.get("title", "")) or ident not in hashes:  # Names only: loose keywords.
            continue
        words = set(tokens(ident))
        category = "arrow" if words & {"arrow", "chevron", "chevrons", "corner"} else "icon"
        flags = [flag for flag, on in (("brand", is_brand(ident)), ("loop", icon.get("interaction") == "loop"),
                                        ("text_layer", hashes[ident].get("text_layers"))) if on]
        found.append(_entry(
            id=f"useanimations:{ident}", source="useanimations", name=icon.get("title", ident), category=category,
            tags=_clean_tags(icon.get("keywords", []), icon.get("category", "")), file=f"{ident}.json",
            format="lottie", sha256=hashes[ident]["sha256"], size=hashes[ident]["size"],
            duration_ms=int(icon.get("durationMs") or 0), width=icon.get("width"), height=icon.get("height"),
            aspect=aspect_of(icon.get("width"), icon.get("height")), colour_slots={"line": "currentColor"},
            flags=flags, description=f"Animated line icon ({icon.get('interaction', 'loop')})."))
    return found


def tabler_entries(icons: dict, hashes: dict) -> list[dict]:
    """Records of Tabler's outline icons from its icons.json ({name: {category, tags, styles}}) and
    {name: {sha256, size}} of package/icons/outline/<name>.svg."""
    found = []
    for name, icon in sorted(icons.items()):
        if "outline" not in (icon.get("styles") or {}) or name not in hashes:
            continue
        category_name = str(icon.get("category") or "")
        if category_name in ("Brand", "Animals", "Gender", "Zodiac", "Mood", "Games") and not is_brand(name):
            continue
        if blocked_reason(name) and not (category_name == "Brand" and is_brand(name)):  # Names only: loose tags.
            continue
        category = "arrow" if category_name == "Arrows" else "icon"
        found.append(_entry(
            id=f"tabler:{name}", source="tabler", name=name.replace("-", " ").capitalize(), category=category,
            tags=_clean_tags(name, icon.get("tags", []), category_name)[:10],
            file=f"package/icons/outline/{name}.svg", format="svg", sha256=hashes[name]["sha256"],
            size=hashes[name]["size"], duration_ms=0, width=24, height=24, aspect="1:1",
            colour_slots={"line": "currentColor"}, flags=["brand", "icon_svg"] if is_brand(name) else ["icon_svg"]))
    return found


KENNEY_SKIP = {"muzzle", "scorch", "dirt", "symbol"}   # Gun flashes, burn marks, dirt, unclear symbols.


def kenney_entries(source_id: str, members: dict) -> list[dict]:
    """Records of a Kenney pack from {member path: {sha256, size, width, height}}: the particles' "PNG
    (Transparent)" pictures, the light masks' "Transparent" ones."""
    found = []
    for member, info in sorted(members.items()):
        stem = Path(member).stem.casefold()
        words = tokens(stem)
        if set(words) & KENNEY_SKIP or blocked_reason(stem):
            continue
        light = source_id == "kenney-light"
        tags = _clean_tags(words, "light mask glow leak overlay" if light else "particle sprite glow overlay")
        found.append(_entry(
            id=f"{source_id}:{stem}", source=source_id, name=stem.replace("_", " ").capitalize(),
            category="light_leak" if light else "particles", tags=tags,
            file=member, format="png", sha256=info["sha256"], size=info["size"], duration_ms=0,
            width=info.get("width"), height=info.get("height"), aspect=aspect_of(info.get("width"), info.get("height")),
            description=("A soft light shape on transparency: screen it over footage for a light leak or glow."
                         if light else "A particle sprite on transparency for sparkles, glow and bursts.")))
    return found


HF_TRANSITION = {"wipe", "transition", "transitions", "fade", "slide", "parallax", "shared", "dissolve", "through"}
HF_CAPTION = {"caption", "captions", "subtitle", "subtitles", "typography", "text", "kinetic", "letters", "typewriter",
              "words"}
HF_LIGHT = {"flare", "godrays", "glow", "light", "sun", "prism", "aurora", "edge"}


def hyperframes_entries(items: list) -> list[dict]:
    """Records of the HyperFrames registry from [{"item": registry-item.json, "files": {path: {sha256, size}},
    "gsap": bool}]: blocks and components only, never an item that loads GSAP or looks like a brand."""
    found = []
    for data in items:
        item = data["item"]
        if item.get("type") not in ("hyperframes:block", "hyperframes:component") or data.get("gsap"):
            continue
        name = item["name"]
        texts = (name, item.get("title", ""), item.get("tags", []), item.get("description", ""))
        if blocked_reason(*texts) or is_brand(*texts):
            continue
        main = item["files"][0]["path"]
        info = data["files"].get(main)
        if info is None:
            continue
        named = set(tokens(name))
        words = named | set(tokens(item.get("tags", []), item.get("family", "")))
        dims = item.get("dimensions") or {}
        if name.startswith("lt-") or "lower" in words and "third" in words:
            category = "lower_third"
        elif named & HF_TRANSITION or item.get("family") == "transitions" or "transition" in words:
            category = "transition"
        elif name.startswith("caption") or item.get("family") in ("text-effects", "typography") or words & HF_CAPTION:
            category = "caption_style"
        elif named & {"confetti"}:
            category = "particles"
        elif named & HF_LIGHT:
            category = "light_leak"
        elif item["type"] == "hyperframes:block":
            category = "scene"
        else:
            category = "accent"
        variables = item.get("variables") or []
        folder = "blocks" if item["type"] == "hyperframes:block" else "components"
        found.append(_entry(
            id=f"hyperframes:{name}", source="hyperframes", name=str(item.get("title", name)), category=category,
            tags=_clean_tags(item.get("tags", []), item.get("family", "")), file=f"{folder}/{name}/{main}",
            format="html", sha256=info["sha256"], size=info["size"],
            duration_ms=int(round(float(item.get("duration") or 0) * 1000)), width=dims.get("width"),
            height=dims.get("height"), aspect=aspect_of(dims.get("width"), dims.get("height")),
            licence=str(item.get("license") or ""),
            colour_slots={v["id"]: str(v.get("default", "")) for v in variables if v.get("type") == "color"},
            text_slots={v["id"]: [] for v in variables if v.get("type") == "string" and v.get("role") == "content"},
            extra_files=[[path, info["sha256"], info["size"]] for path, info in sorted(data["files"].items())
                         if path != main],
            description=str(item.get("description", ""))[:240]))
    return found


# The static SVG icon sets: (archive member of an icon, how the id's name is made from it).
ICON_SETS = {
    "material": (r"package/outlined/([a-z0-9_]+)\.svg", "{name}"),
    "phosphor": (r"package/assets/regular/([a-z0-9-]+)\.svg", "{name}"),
    "lucide": (r"package/icons/([a-z0-9-]+)\.svg", "{name}"),
    "iconoir": (r"package/icons/regular/([a-z0-9-]+)\.svg", "{name}"),
    "fluent": (r"package/icons/([a-z0-9_]+)_24_regular\.svg", "{name}"),
}


def icon_set_entries(source_id: str, names, tags: dict | None = None, skip=()) -> list[dict]:
    """Records of a static SVG icon set (flag "icon_svg": Cutroom animates it): one per icon name, its tags from
    the set's own list when it has one (``tags``: {name: [words]}), else from the name. The archive's SHA-256
    pins every file, so a record keeps no SHA-256 of its own. ``skip``: names the set marks as brands, people
    or animals."""
    tags = tags or {}
    found = []
    for name in sorted(set(names)):
        if name in skip or blocked_reason(name.replace("_", "-")):  # Names only: the sets' tags are loose.
            continue
        words = set(tokens(name.replace("_", " ")))
        category = "arrow" if words & {"arrow", "arrows", "chevron", "chevrons"} else "icon"
        found.append(_entry(id=f"{source_id}:{name}", source=source_id, name=name.replace("_", " ").replace(
            "-", " ").capitalize(), category=category, tags=_clean_tags(name.replace("_", " "),
                                                                        tags.get(name, []))[:8]))
    return found


def ogg_duration_ms(data: bytes) -> int:
    """An Ogg Vorbis file's length from its last page's granule position and the rate in its first header."""
    first = data.find(b"\x01vorbis")
    last = data.rfind(b"OggS")
    if first < 0 or last < 0 or len(data) < last + 14:
        return 0
    rate = int.from_bytes(data[first + 12:first + 16], "little")
    granule = int.from_bytes(data[last + 6:last + 14], "little")
    return int(granule * 1000 / rate) if rate > 0 and granule < 2 ** 62 else 0


# Kenney sound files: the first word of the name decides. Kept and calm: clicks, ticks, drops, scrolls, toggles,
# switches, paper / book / card / cloth sounds, soft and wooden impacts, footsteps. "borderline": tonal sounds
# (bells, glass, chimes, synth tones; research r8) - kept but out of searches unless asked. Left out: weapons,
# punches, gambling chips and dice.
SFX_CALM = {"click", "mouseclick", "mouserelease", "switch", "tick", "drop", "scroll", "toggle", "scratch", "book",
            "cloth", "card", "cards", "impactsoft", "impactgeneric", "impactplank", "impactwood", "impactmining",
            "footstep",
            "creak", "door", "metalclick", "metallatch", "handlecoins", "handlesmallleather", "dropleather",
            "belthandle", "clothbelt"}
SFX_LEAVE_OUT = {"drawknife", "knifeslice", "chop", "impactpunch", "chip", "chips", "dice", "die", "preview"}


def kenney_sound_entries(source_id: str, members: dict) -> list[dict]:
    """Records of a Kenney sound pack from {member path: {sha256, size, duration_ms}}."""
    found = []
    for member, info in sorted(members.items()):
        stem = Path(member).stem
        spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem).replace("_", " ").replace("-", " ")
        words = tokens(spaced)
        head = re.split(r"[_\-\d]", stem.casefold())[0]   # "bookFlip1" -> "bookflip", "impactSoft_heavy" -> ...

        def starts(names) -> bool:
            return any(head.startswith(name) for name in names)
        if not words or starts(SFX_LEAVE_OUT) or set(words) & SFX_LEAVE_OUT or blocked_reason(stem):
            continue
        flags = [] if starts(SFX_CALM) else ["borderline"]
        kind = ("click" if starts({"click", "mouseclick", "mouserelease", "switch", "tick", "toggle", "metalclick"})
                else "paper" if starts({"book", "card", "scroll", "scratch"})
                else "whoosh" if starts({"cloth"}) else "impact" if starts({"impact", "drop"}) else "")
        ident = stem.casefold().replace(" ", "-")
        found.append(_entry(
            id=f"{source_id}:{ident}", source=source_id, name=" ".join(words).capitalize(), category="sfx",
            tags=_clean_tags(words, kind, "sound effect"), file=member if member != f"Audio/{ident}.ogg" else "",
            sha256=info["sha256"], size=info["size"], duration_ms=info.get("duration_ms", 0), flags=flags,
            description=("A soft non-musical sound." if not flags else
                         "A tonal sound (bell, glass or synth tone): borderline, out of searches by default.")))
    return found


def freesound_entries(manifest: list) -> list[dict]:
    """Records of the Freesound CC0 sounds copied once (resources/motion_assets/freesound, research r8)."""
    found = []
    for item in manifest:
        title = str(item["title"])
        flags = ["borderline"] if item.get("note") == "borderline" else []
        found.append(_entry(
            id=f"freesound:{int(item['id'])}", source="freesound", name=title[:80],
            tags=_clean_tags(item["kind"], title, item.get("note", ""), "sound effect"),
            file=f"freesound/{item['file']}", sha256=item["sha256"], size=item["size"],
            page_url=item["page"], creator=item["user"], flags=flags,
            description=f"{item['kind'].capitalize()} sound by {item['user']} on Freesound (CC0)."))
    return found


FALLING_VIDEOS = (  # cutroom-fx: (name, format, title, tags, flags, description) - motion_presets.make_falling_assets
    ("falling-paper", "webm", "Falling paper", ["falling", "paper", "pages", "sheets", "notes", "loop"],
     ["loop", "alpha", "falling"], "White paper sheets fall and turn (a 4 s loop with transparency)."),
    ("falling-petals", "webm", "Falling petals", ["falling", "petals", "flowers", "blossom", "spring", "loop"],
     ["loop", "alpha", "falling"], "Pink and white petals fall and spin (a 4 s loop with transparency)."),
    ("floating-light", "mp4", "Floating light", ["light", "glow", "dust", "bokeh", "sparkle", "noor", "floating",
                                                 "loop"],
     ["loop", "black", "falling"], "Soft warm light dots drift and twinkle on black (a 4 s loop; black is "
                                   "see-through, light adds)."))


def object_entries(manifest: dict) -> list[dict]:
    """Records of the Fluent Emoji 3D objects shipped in resources/motion_assets/fluent-3d (its manifest.json:
    {"pin", "objects": [{name, title, upstream, sha256, size, tags}]}), each checked against its file."""
    found = []
    for item in manifest["objects"]:
        data = (BUNDLED_ROOT / "fluent-3d" / f"{item['name']}.png").read_bytes()
        if _sha256(data) != item["sha256"]:
            raise MotionAssetError(f"The shipped object picture {item['name']}.png changed.")
        title = item["title"] if item["name"] == item["title"].lower().replace(" ", "-") else \
            item["name"].replace("-", " ").capitalize()
        found.append(_entry(
            id=f"fluent-3d:{item['name']}", source="fluent-3d", name=f"{title} (3D)",
            tags=list(dict.fromkeys([*item["tags"], "3d", "object", "sticker"])), sha256=item["sha256"],
            size=item["size"],
            page_url=f"https://github.com/microsoft/fluentui-emoji/blob/{manifest['pin']}/{item['upstream']}"))
    return found


def falling_entries() -> list[dict]:
    """Records of Cutroom's own falling-asset videos (resources/motion_assets/cutroom-fx)."""
    found = []
    for name, kind, title, tags, flags, words in FALLING_VIDEOS:
        data = (BUNDLED_ROOT / "cutroom-fx" / f"{name}.{kind}").read_bytes()
        found.append(_entry(id=f"cutroom-fx:{name}", source="cutroom-fx", name=title, category="particles",
                            tags=list(tags), file=f"cutroom-fx/{name}.{kind}", format=kind, sha256=_sha256(data),
                            size=len(data), duration_ms=4000, width=720, height=1280, aspect="9:16",
                            flags=list(flags), description=words))
    return found


# The fonts research r9 named for Urdu / Arabic display (Gulzar, Noto and Amiri ship in resources/fonts already).
FONTS = {
    "scheherazadenew": ("Scheherazade New", "arabic_text", "Naskh for Arabic text with full marks (duas, hadith)."),
    "lateef": ("Lateef", "arabic_text", "Simple Naskh; small labels only."),
    "reemkufi": ("Reem Kufi", "accent_only", "Accent: short Arabic / Urdu labels, chapter cards. Never verses."),
    "marhey": ("Marhey", "accent_only", "Accent: soft rounded display, 1-3 words, Shorts stamps. Never verses."),
    "lalezar": ("Lalezar", "accent_only", "Accent: heavy Persian display, 1-3 words. Never verses."),
    "rakkas": ("Rakkas", "accent_only", "Accent: heavy display, numbers or one word. Never verses."),
    "kufam": ("Kufam", "accent_only", "Accent: geometric Kufi, English and Arabic in one family. Never verses."),
}


def font_entries(files: dict) -> list[dict]:
    """Records of the fonts from {"ofl/<family>/<file>": {sha256, size}}: one per font file, with its folder's
    OFL.txt as an extra file. Every one is flagged never_verse (Quran text keeps Amiri Quran)."""
    found = []
    for path, info in sorted(files.items()):
        parts = path.split("/")
        if len(parts) != 3 or not path.endswith(".ttf") or parts[1] not in FONTS:
            continue
        family, role, note = FONTS[parts[1]]
        licence = files.get(f"ofl/{parts[1]}/OFL.txt")
        stem = Path(parts[2]).stem
        ident = re.sub(r"[^a-z0-9]+", "-", stem.casefold()).strip("-")
        style = re.sub(r"\[.*?\]", "", stem.split("-", 1)[1]) if "-" in stem else "Variable"
        found.append(_entry(
            id=f"google-fonts:{ident}", source="google-fonts", name=f"{family} {style or 'Variable'}".strip(),
            tags=_clean_tags(family, style, "font urdu arabic", "accent" if role == "accent_only" else "naskh"),
            file=path, sha256=info["sha256"], size=info["size"], flags=[role, "never_verse"],
            extra_files=[["OFL.txt", licence["sha256"], licence["size"]]] if licence else [], description=note))
    return found


def build_catalog(entries) -> dict:
    """The catalog document of the records (sorted by id, one record an id)."""
    unique = {}
    for record in entries:
        record = expand(record)  # A builder may leave out what the source shares (SOURCE_DEFAULTS).
        if record.get("category") not in CATEGORIES or not ID.fullmatch(record["id"]):
            raise MotionAssetError(f"Bad catalog record {record.get('id')}.")
        unique.setdefault(record["id"], record)
    return {"format": FORMAT, "version": VERSION, "built": datetime.now().date().isoformat(),
            "pins": {source: spec["pin"] for source, spec in SOURCES.items() if spec["kind"] in ("files", "archive")},
            "assets": [unique[ident] for ident in sorted(unique)]}


def write_catalog(document: dict, path=None) -> Path:
    """Write the catalog compactly: one record a line (reviewable diffs, small file)."""
    target = Path(path) if path else CATALOG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    head = {key: value for key, value in document.items() if key != "assets"}
    lines = [json.dumps(compact(record), ensure_ascii=False, separators=(",", ":")) for record in document["assets"]]
    text = json.dumps(head, ensure_ascii=False)[:-1] + ',"assets":[\n' + ",\n".join(lines) + "\n]}\n"
    target.write_text(text, encoding="utf-8")
    return target


def png_size(data: bytes) -> tuple[int, int]:
    """A PNG's width and height from its header ((0, 0) when it is not a PNG)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        return 0, 0
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def build_from_folder(work) -> dict:
    """The catalog from a work folder holding each source's metadata as docs/MOTION_ASSETS.md describes:
    drift_meta.json, useanimations_icons.json + useanimations_meta.json, the Tabler .tgz, the two Kenney zips and
    hyperframes/registry (a checkout at HYPERFRAMES_PIN)."""
    import re as _re
    work = Path(work)
    entries = drift_entries(json.loads((work / "drift_meta.json").read_text(encoding="utf-8")))
    entries += useanimations_entries(json.loads((work / "useanimations_icons.json").read_text(encoding="utf-8"))
                                     ["icons"], json.loads((work / "useanimations_meta.json").read_text(
                                         encoding="utf-8")))
    tgz = work / SOURCES["tabler"]["archive"]["name"]
    if _sha256(tgz.read_bytes()) != SOURCES["tabler"]["archive"]["sha256"]:
        raise MotionAssetError("The Tabler archive is not the pinned one.")
    hashes, icons = {}, {}
    with tarfile.open(tgz, "r:gz") as bundle:
        for member in bundle.getmembers():
            if member.isfile() and member.name.startswith("package/icons/outline/") and member.name.endswith(".svg"):
                data = bundle.extractfile(member).read()
                hashes[Path(member.name).stem] = {"sha256": _sha256(data), "size": len(data)}
            elif member.name == "package/icons.json":
                icons = json.loads(bundle.extractfile(member).read())
    entries += tabler_entries(icons, hashes)
    for source_id, prefix in (("kenney-particles", "PNG (Transparent)/"), ("kenney-light", "Transparent/")):
        spec = SOURCES[source_id]["archive"]
        archive = work / spec["name"]
        if _sha256(archive.read_bytes()) != spec["sha256"]:
            raise MotionAssetError(f"{spec['name']} is not the pinned one.")
        members = {}
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                if name.startswith(prefix) and name.count("/") == 1 and name.endswith(".png"):
                    data = bundle.read(name)
                    width, height = png_size(data)
                    members[name] = {"sha256": _sha256(data), "size": len(data), "width": width, "height": height}
        entries += kenney_entries(source_id, members)
    items = []
    registry = work / "hyperframes" / "registry"
    for path in sorted(registry.glob("*/*/registry-item.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        files, text = {}, ""
        for file in item.get("files", []):
            target = path.parent / file["path"]
            if target.is_file():
                data = target.read_bytes()
                files[file["path"]] = {"sha256": _sha256(data), "size": len(data)}
                text += data.decode("utf-8", "replace")
        gsap = bool(_re.search(r"<script[^>]+src=[^>]*gsap|import[^;]*gsap|require\([^)]*gsap", text, _re.I))
        items.append({"item": item, "files": files, "gsap": gsap})
    entries += hyperframes_entries(items)
    entries += _icon_sets_from(work)
    for slug in ("ui-audio", "interface-sounds", "impact-sounds", "rpg-audio", "casino-audio"):
        spec = SOURCES[f"kenney-{slug}"]["archive"]
        archive = work / spec["name"]
        if _sha256(archive.read_bytes()) != spec["sha256"]:
            raise MotionAssetError(f"{spec['name']} is not the pinned one.")
        members = {}
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                if name.startswith("Audio/") and name.endswith(".ogg"):
                    data = bundle.read(name)
                    members[name] = {"sha256": _sha256(data), "size": len(data), "duration_ms": ogg_duration_ms(data)}
        entries += kenney_sound_entries(f"kenney-{slug}", members)
    manifest = json.loads((work / "freesound_manifest.json").read_text(encoding="utf-8"))
    for item in manifest:
        if _sha256((BUNDLED_ROOT / "freesound" / item["file"]).read_bytes()) != item["sha256"]:
            raise MotionAssetError(f"The copied Freesound file {item['file']} changed.")
    entries += freesound_entries(manifest)
    fonts = {}
    for path in sorted((work / "fonts").rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            fonts[path.relative_to(work / "fonts").as_posix()] = {"sha256": _sha256(data), "size": len(data)}
    entries += font_entries(fonts)
    entries += object_entries(json.loads((BUNDLED_ROOT / "fluent-3d" / "manifest.json").read_text(encoding="utf-8")))
    entries += falling_entries()
    return build_catalog(entries)


def _icon_sets_from(work: Path) -> list[dict]:
    """The five static icon sets from their pinned npm archives in the work folder."""
    entries = []
    for source_id, (pattern, _name) in ICON_SETS.items():
        spec = SOURCES[source_id]["archive"]
        archive = work / spec["name"]
        if _sha256(archive.read_bytes()) != spec["sha256"]:
            raise MotionAssetError(f"{spec['name']} is not the pinned one.")
        names, tags, skip = [], {}, set()
        with tarfile.open(archive, "r:gz") as bundle:
            for member in bundle.getmembers():
                found = re.fullmatch(pattern, member.name)
                if member.isfile() and found:
                    names.append(found.group(1))
                elif member.name == "package/tags.json":       # Lucide: {name: [words]}.
                    tags = json.loads(bundle.extractfile(member).read())
                elif member.name == "package/dist/index.mjs":  # Phosphor: name, categories and tags per icon.
                    text = bundle.extractfile(member).read().decode("utf-8", "replace")
                    for item in re.finditer(r'name: "([a-z0-9-]+)",\s*pascal_name: "[^"]*",\s*categories: '
                                            r'\[([^\]]*)\][^{}]*?tags: \[([^\]]*)\]', text):
                        words = re.findall(r'"([^"]*)"', item.group(3))
                        tags[item.group(1)] = words
                        if "BRAND" in item.group(2) or "PEOPLE" in item.group(2) and blocked_reason(
                                item.group(1), words):
                            skip.add(item.group(1))
        if source_id == "material":
            names = [name for name in names if not name.endswith("-fill")]
        entries += icon_set_entries(source_id, names, tags, skip)
    return entries


def main(argv=None) -> int:
    """python motion_assets.py --build-catalog <work folder> | --starter-pack <data folder>"""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "--build-catalog":
        document = build_from_folder(args[1])
        path = write_catalog(document)
        counts = {}
        for record in document["assets"]:
            counts[record["category"]] = counts.get(record["category"], 0) + 1
        print(f"{len(document['assets'])} assets -> {path}: {counts}")
        return 0
    if len(args) == 2 and args[0] == "--starter-pack":
        library = MotionAssets(args[1])
        result = library.fetch_starter_pack(lambda done, total, ident: print(f"{done}/{total} {ident}"))
        print(json.dumps({key: result[key] for key in ("bytes", "seconds", "failed")}, indent=1))
        print(f"{len(result['fetched'])} fetched, {len(result['cached'])} already here")
        return 0 if not result["failed"] else 1
    print(main.__doc__)
    return 2


__all__ = ["ASPECTS", "CATEGORIES", "DAILY_STOCK_LIMIT", "Http", "KEYWORDS", "MotionAssetError", "MotionAssets",
           "OfflineHttp", "REFUSED_SOURCES", "SOURCES", "STARTER_PACK", "TEST_ASSETS", "TEST_FILES", "aspect_of",
           "attach", "blocked_reason", "build_catalog", "build_from_folder", "configure", "credit_lines", "data_dir",
           "drift_entries", "fixture_library", "hyperframes_entries", "is_brand", "kenney_entries", "library_of",
           "licence_of", "load_catalog", "refused_source", "score", "tabler_entries", "tokens",
           "useanimations_entries", "write_catalog"]

if __name__ == "__main__":
    raise SystemExit(main())
