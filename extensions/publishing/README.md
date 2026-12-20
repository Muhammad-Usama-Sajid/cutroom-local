# Publish (Cutroom Local extension)

Approve-then-publish to YouTube and TikTok, Instagram and Facebook (waiting for your Meta accounts: until then a
manual export to post by hand), and a folder package to post by hand. A package per platform carries
the export target, the title, the description with the Asset Hub's credits, tags and hashtags, chapters from the
markers, privacy, a schedule and a thumbnail; eleven pre-publish checks look at it; the upload queue sends it with
resumable uploads. **Nothing leaves the PC until you sign in and press Export and Publish**, and a command or an
Auto Edit plan never uploads a package you did not approve - a plan can end with a publish draft waiting for you.
Cutroom works fully without it.

Component: **extension** (`extensions/publishing`, its own version in `VERSION`). It talks to Cutroom through
Extension API v2 with the v2.2 additions of docs/PUBLISHING.md (`api.export`, `api.analyze_loudness`,
`api.markers`, `api.sequence`, `api.transcript`, `api.caption_texts`, `api.spelling_flags`, `api.frame`,
`api.open_url`, the `publishing` permission) and the command layer.

## Before the first upload: what you must start (item 63 a)

**YouTube (changed 2 November 2026):** an app that Google has not verified may now upload **public, unlisted and
scheduled** videos. Cutroom no longer waits for the audit: you choose who can see each video (**private by
default**), and Cutroom always sends that choice - because YouTube now treats a missing choice as public.
**TikTok** still allows only private (`SELF_ONLY`) posts until its app audit passes. The **folder package** is
always there to post by hand. Everything else works from day one.

1. **YouTube.** In the Google Cloud Console create a project, enable the *YouTube Data API v3*, set up the OAuth
   consent screen (scopes `youtube.upload` and `youtube.readonly`) and create an OAuth client of the type
   **Desktop app**. Its client ID and secret go into Accounts > Set up the app keys... in the Publish panel. No
   audit is needed for public uploads any more. Your app may upload **100 videos a day** (uploads have their own
   count since 2025); other calls - a thumbnail is 50 units - share 10 000 units a day. Set the OAuth consent
   screen to **"In production"**: in "Testing" Google lets a sign-in last only 7 days, so you would sign in again
   every week (from memory of Google's OAuth pages, medium confidence; an app not yet verified still works for up
   to 100 users, with a warning screen).
2. **TikTok.** On TikTok for Developers create an app, add **Login Kit** (desktop) and the **Content Posting API**
   with Direct Post, and register the loopback redirect `http://127.0.0.1/callback/` (the extension listens on a
   port the system picks). The client key and secret go into Accounts. Then submit the app for TikTok's **audit**;
   until it passes, posts are private (`SELF_ONLY`) and the account itself may need to be private.
3. After TikTok's approval, tick **My app is approved** under TikTok in the panel's Accounts (the panel shows the
   private-only rule until then); untick it to go back to private uploads. YouTube has no such tick any more.

The client IDs, secrets and keys are **your own registrations** (question 29): the extension ships without any and
asks once. They and the sign-in tokens are kept DPAPI-protected in the extension's data through `api.secrets`
(question 28; Windows Credential Manager is the alternative the master plan names). Until TikTok's approval exists
its posts are private and the folder package is offered beside it (question 30).

## One video, four platforms, one approval (decisions S02, S03, Q10, Q11)

At the top of the panel, **This video** asks what happens when the video is finished: **Export only**, **Publish
when I approve** or **Schedule for a time**, where (YouTube, TikTok, Instagram, Facebook), **who can see it**
(private, unlisted or public - private by default) and **AI-made media** (Automatic, Yes or No: the platforms' AI
label). **Get it ready**
exports the video (once per shape: Instagram Reels are 9:16), writes each platform's title, caption / description
and hashtags - with the AI your video's Local / Paid / Mixed choice allows, within its budget, or on this PC from the
transcript and chapters when no model is available - and checks them. **Approve** shows the finished video (Play),
the texts to edit, the open findings, where and when each goes, who can see it, whether the AI label is on, the
reminders to do in YouTube Studio (for recitation: switch off automatic dubbing), and the export audit's record of
this video with your override. One press of **Approve and publish** (or schedule / export) and Cutroom does the rest without asking
again; nothing is uploaded before it. The **Publish queue** below keeps every item with its state across restarts:
YouTube schedules itself (publishAt, no audit needed); the others are sent by this PC at their time while the PC
and Cutroom are on (Windows is kept awake from an hour before). A failed upload is tried again three times, then waits
for Retry.

**Instagram and Facebook** need three things first (the panel's box shows the steps): a Facebook Page, an Instagram
professional account linked to it, and your own Meta developer app (its App ID and secret in "Set up the app
keys..."). Until the live upload is switched on, Cutroom writes the right video file with `caption.txt` (the caption
and hashtags to paste) and `how-to-post.txt` to a folder for you. Details: docs/PUBLISHING.md section 9.

## What it does

The panel ("Publish" in the Window menu):

1. **Accounts.** Sign in to YouTube (several channels) or TikTok in your browser: OAuth 2.0 for installed apps with
   PKCE and a one-time listener on 127.0.0.1 for the redirect. Tokens are renewed five minutes before they expire; a
   revoked sign-in says so and asks you to sign in again. Sign out forgets the account and its token here.
2. **The package.** Platform, channel, export target, title, description (Insert chapters, Insert credits), tags,
   privacy, schedule, the thumbnail (the frame at the playhead, three suggested frames, or a picture). Defaults from
   the project: the title from the project's name (or the sequence's), chapters from the markers by YouTube's rules
   ("0:00 Intro" first, at least three, ascending, each 10 s or longer; only chapter markers - Make Chapters' blue
   markers, or yours that are blue or say "chapter" in the comment; plain named markers only when there are none of
   those; never an orange "Possible: ... - check" verse marker or a marker with a note - and, without any, the
   chapters Make Chapters finds in the transcript), the Asset Hub's credit lines
   (`asset.credits`; none without the Asset Hub), the target by the sequence's shape (vertical: Shorts / TikTok,
   square: square, else 1080p or 4K), hashtags from the Brand Kit's tags when it has them and `#Shorts` for a
   vertical or square YouTube video of three minutes or less.
3. **Write with the model.** A title, a description and tags from the transcript (or the captions) through the
   app's model for the task "publishing", as JSON held to a schema; shown in the form for editing. A free Gemini key
   shows the free-tier notice once first.
4. **Check.** The eleven checks, each finding with a sentence and its fix; "Upload anyway" per finding, never for
   the content policy.
5. **Export and Publish.** One job: export (Cutroom's own export with the content policy's final check), check,
   upload, with progress and Cancel. The queue shows every package with its state (draft, checked, exported,
   uploading, uploaded, failed), Retry for a failed one (a YouTube upload resumes where it stopped), and Open on the
   platform / Open the folder.

### The checks (checks.py)

| Check | Fails when | Fix |
| --- | --- | --- |
| Loudness | the export is not -14 LUFS +-1 LU (or silent) | Auto Edit's `audio.normalize_loudness` |
| Caption spelling | a caption, the title or the description holds a misspelling Vidu's memory knows | the Captions panel's Find and Replace |
| Unsafe zones | text of a vertical video reaches the bottom 20 % or the right 12 % below the top 30 % (rules_engine's numbers) | move the layer |
| Black frames | a sampled frame of the export is black (brightest pixel under 24) where the timeline has a picture | the gap at that time |
| Missing assets | a file the timeline uses is missing | Relink |
| Platform limits | length, file size, title / description / tag lengths, `<` `>` on YouTube, the Shorts shape and length | the export target or the text |
| Music licence | a sound from the asset library has no licence record, or one the Asset Hub does not know as allowing video use | record the licence or replace the music |
| Content policy | the export's final content check stopped it | cannot be overridden |
| AI-made label | you chose **No** but an AI-generated picture (Asset Hub licence "Generated") is on the timeline; otherwise it only says whether YouTube's `containsSyntheticMedia` and TikTok's `is_aigc` go on (Automatic: on when generated media is used) | choose Yes / Automatic, or Upload anyway for abstract patterns |
| Shorts and Content ID | a YouTube Short (vertical or square, 3 minutes or less) over **1 minute** uses sound that is not your own (a library sound, music, a nasheed not from your own folder): YouTube blocks such a Short worldwide while a Content ID claim stands | trim to 1:00, or use your own / cleared sound |
| Automatic dubbing | never blocks: a YouTube video with a protected range (recitation, quotations) gets the reminder to turn on "Publish manually" in Studio > Settings > Content > Automatic dubbing (no API controls it) | a to-do line in the approval |

The AI label, the Shorts rule and the dubbing reminder follow the research of 13 November 2026
(docs/research/deep-2026-11-13/06-creators-publishing-linking.md section 2.2, with its YouTube Help and TikTok
sources). Captions, cuts, colour, noise removal and AI planning do not need the AI label.

### Limits per platform (researched November 2026 - re-check before selling)

| Platform | Limits |
| --- | --- |
| YouTube | title 100 characters (no `<` `>`), description 5 000 bytes, tags 500 characters in all, 12 hours or 256 GB, 15 minutes until the channel is phone-verified; Shorts: vertical or square and 3 minutes or less (over 1 minute only with your own or cleared sound); thumbnail JPEG / PNG up to 50 MB (needs a verified channel), Shorts too (set once YouTube has processed the Short); 100 uploads a day for your app; privacy always sent, private by default |
| TikTok | caption 2 200 characters with the hashtags, 10 minutes (the account's own maximum from the creator info), chunks of 5 to 64 MB, private until the audit |
| Folder | none: `<data>/extensions-data/publishing/packages/<date>-<platform>-<name>/` with the video, `metadata.json`, `description.txt` (title, description with chapters and credits, tags) and the thumbnail |

The endpoints and answer shapes in platforms.py were written from the platforms' documentation of November 2026
(YouTube Data API v3 resumable upload, thumbnails.set, videos.list processingDetails; TikTok Content Posting API
direct post, creator info, status fetch; Google's and TikTok's OAuth endpoints). YouTube's rules that change
(public uploads without the audit, the upload quota, the thumbnail size, Shorts thumbnails, the one-minute Content ID
rule) are in ONE dated table, `platforms.YOUTUBE_RULES` (read 13 November 2026, with its source links). TikTok's desktop PKCE challenge is the hex SHA-256 of the verifier
(Google's the base64url one). **Re-check each before selling.**

## Commands (command layer; fixture `publishing`)

| Command | What it does | Example (expect same: the project never changes) |
| --- | --- | --- |
| `publish.prepare` | a package (platform youtube / tiktok / folder, title, description, tags, privacy, schedule, target, thumbnail_ms) | `{"platform": "folder", "title": "Test"}` |
| `publish.check` | the findings of a package | `{"package_id": "@package"}` |
| `publish.upload` | export, check, upload: the folder package is written; an online upload only for a package you approved in the panel (a retry) | `{"package_id": "@package", "upload_anyway": ["spelling:wacthing", "loudness"]}` |
| `publish.list` | the queue with the states | `{}` |

The fixture `publishing` is the basic editor with a picture until 32 s, two markers (12 s, 22 s), a caption whose
text holds a misspelling its own memory knows ("wacthing"), the playhead at 2 s, its own temporary data folder and a
small test export (320x180, 10 fps) - no window, no network, never the owner's data.

The install check (`self_check`): on the fixture a folder package is prepared (chapters Intro, Part two, Part
three) and checked (the misspelling found); through the host a small folder package is exported with `api.export`,
checked (the loudness measured), written, listed and removed. No network, no sign-in.

## Files

`extension.json` (api_version 2, `command_prefix` "publish"), `main.py` (activate, self_check), `publishing.py`
(the logic, no Qt), `platforms.py` (YouTube, TikTok, Instagram, Facebook, Folder, the Transport and its
FakeTransport, the loopback listener), `checks.py` (the eleven checks), `release.py` (the intent, the texts per
platform, the one approval, the publish queue; no Qt), `panel.py` (the PySide6 panel), `release_panel.py` (its
This video / Approve / Publish queue part and the Instagram and Facebook setup box), `tests/`.

## Tests and build

```
$env:QT_QPA_PLATFORM='offscreen'; .\.venv\Scripts\python.exe -B -m unittest discover -s extensions/publishing/tests -t extensions/publishing
.\.venv\Scripts\python.exe build_publishing.py [--no-installer] [--skip-tests]
```

No test touches the network: the platforms are tested with a fake transport and, for the sign-in, a fake
authorization server on 127.0.0.1 (ports the system picks). `build_publishing.py` runs the tests first and refuses
to build on a failure, then makes `dist/CutroomPublishing-<version>.zip` and, with Inno Setup,
`CutroomPublishing-Setup-<version>.exe` (installer/publishing.iss).
