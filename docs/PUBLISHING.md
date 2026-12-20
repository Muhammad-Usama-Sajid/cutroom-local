# Publishing extension (order of work step 13; Continue Build Instructions section 5, OWNER_REQUESTS 63 a)

The contract the implementers build against, written before the code. Approve-then-publish to YouTube and TikTok:
a per-platform package (export preset, title, description with the Asset Hub's credits, tags and hashtags, chapters
from markers, privacy, schedule, a thumbnail), the pre-publish checks, an upload queue with resumable uploads, and
the commands `publish.prepare` / `publish.check` / `publish.upload` so a recipe or an Auto Edit plan can end with a
publish draft waiting for the owner's approval. Opt-in online: nothing leaves the PC until the owner signs in and
presses Upload. TikTok reviews apps before public posting (the owner starts the TikTok app audit, item 63 a); until
then its posts are private. YouTube no longer does: since 2 November 2026 an unverified API project may upload public
and scheduled videos, and a missing privacy now means public, so the privacy (private by default, the owner's
choice per video) is always sent (`platforms.YOUTUBE_RULES`, read 13 November 2026). Everything else works, and the
**upload package** (the file, the metadata as JSON and text, the thumbnail) is written to a folder the owner can
post by hand.

Package: `extensions/publishing/` (extension.json api_version 2, `command_prefix` "publish", `main.py`,
`publishing.py` the logic without Qt, `platforms.py` one class per platform, `checks.py` the pre-publish checks,
`panel.py`, `VERSION`, `README.md`, `CHANGELOG.md`, `tests/`); `build_publishing.py` makes
`dist/CutroomPublishing-<version>.zip` and, with Inno Setup, `installer/publishing.iss` the installer, like the
Asset Hub. Shipped pre-installed with the editor (build_installer bundles `extensions/`).

## 1. Core additions (Extension API v2.2, additive)

| Call | Permission | What it does |
| --- | --- | --- |
| permission `publishing` | made real: "Upload finished videos to the owner's accounts (sign-in through the platform's own page; nothing is sent before Upload)" | listed by the install dialog and Manage Extensions as the others |
| `api.export(settings, out_path, progress=None, cancel=None) -> Path` | `render` | the app's export of the open project (media_engine.render_project through the same options Export Media uses: `target` one of export_dialog.EXPORT_TARGETS or `width`/`height`/`quality`/`codec`, `fast` default True, the timeline In / Out window, the final content check) - on the calling thread (the extension runs it inside `api.run_job`); refuses with the policy's sentence when the final check blocks |
| `api.analyze_loudness(path) -> dict` | `render` | media_engine.analyze_loudness (integrated LUFS, range, true peak) |
| `api.markers() -> list[{"position_ms", "name"}]`, `api.sequence() -> {"name", "width", "height", "fps", "duration_ms", "in_ms", "out_ms"}` | `read_project` | the open sequence's markers and shape |
| `api.transcript(max_chars=6000) -> str`, `api.caption_texts() -> list[{"start_ms", "end_ms", "text"}]` | `read_project` | the timeline transcript (vidu_window.timeline_transcript) and the caption clips' texts, for titles, descriptions and the spelling flags |
| `api.spelling_flags(texts) -> list[{"text", "wrong", "right"}]` | `read_project` | the words Vidu's memory knows as misspelt (vidu_memory.spell_words with the owner's corrections) |
| `api.frame(at_ms, out_png, height=720) -> Path` | `render` | one frame of the open project for the thumbnail picker (api.render.frame on the project snapshot) |
| `api.secrets` | `network` | exists (v2.1): the OAuth tokens, DPAPI-protected in the extension's data (question 28: Windows Credential Manager instead) |
| `api.open_url(url)` | `network` | the platform's sign-in page in the owner's browser (QDesktopServices); the extension listens on a loopback port for the redirect (`network`) |

Core changes beside the API: `main_window` host services `export_project(settings, out_path, progress, cancel)`
(the export_work of Export Media factored so the dialog and the extension call one function), `markers()`,
`sequence_shape()`, `transcript_text()`, `caption_texts()`, `spelling_flags()`, `frame_at()`, `open_url()`; the
Self-Test's host answers them headlessly (export on the basic fixture, no browser). docs/EXTENSION_API_V2.md gains the
rows ("v2.2 (step 13)").

## 2. Platforms (`platforms.py`)

| Platform | Sign-in | Upload | Limits and fields |
| --- | --- | --- | --- |
| YouTube | OAuth 2.0 for installed apps (PKCE, loopback redirect), scope youtube.upload + youtube.readonly for the channel list; several channels | Data API v3 resumable upload (videos.insert, 256 KB-multiple chunks, retry with the range header), then thumbnails.set (a Short's once videos.list says it is processed), privacy private / unlisted / public (always sent), publishAt for a schedule, madeForKids false unless set, containsSyntheticMedia from the AI-made label | title 100 chars, description 5 000, tags 500 chars in all, chapters = description lines "0:00 Name" (first at 0:00, at least three, ascending); 12 h / 256 GB; Shorts: vertical or square, 3 minutes or under (over 1 minute only with own / cleared sound); thumbnail up to 50 MB; 100 uploads a day |
| TikTok | OAuth 2.0 (Login Kit, PKCE, loopback redirect), scope video.upload + video.publish | Content Posting API: direct post (init with the privacy level and is_aigc, chunked upload of the file, status polling); until the app audit passes only private posts (SELF_ONLY) are allowed by TikTok | caption 2 200 chars with hashtags, 10 min (longer with a trusted app), vertical recommended; a sound without a licence record is refused by the check |
| Folder (always available) | none | writes the package to `<data_dir>/packages/<date>-<platform>-<name>/`: the video, `metadata.json`, `description.txt` (title, description with chapters and credits, tags), the thumbnail | the owner's dry run and the fallback when no app approval exists yet |

Network: `urllib.request` through one Transport (timeouts, retries with backoff for 5xx / 429, resumable uploads by
range) with a FakeTransport in tests; the tokens refreshed before they expire; a revoked token asks for the sign-in
again with a sentence. No test touches the network; the OAuth flow is tested with a fake authorization server on
the loopback port.

## 3. The package (`publishing.prepare(platform, options) -> Package`)

A `Package` is data (JSON in the extension's data folder, `packages.json`): platform, channel, export target, title,
description, tags / hashtags, chapters, privacy, schedule, thumbnail (a frame time or a picture file), the rendered
file path once exported, the check results, the state (draft / checked / exported / uploading / uploaded / failed)
and the platform's video id and URL after an upload. Defaults from the project: the title from the project or
sequence name (a model may write a better one through `api.providers.make("publishing")` when the owner asks:
title, description, tags from the transcript; the free-tier notice as in the Asset Hub); chapters from the chapter
markers (`publishing.chapter_markers`: Make Chapters' tagged blue markers or the owner's blue / "chapter" markers;
plain point markers only when none of those exist; never an uncertain verse marker "Possible: ... - check" or a
note), else from the transcript (`chapters.from_project`) (the Brand Kit's intro counted), the credits from the Asset Hub (`asset.credits` through `api.run_command` when the
Asset Hub is installed, else none), the export target by the sequence shape (vertical -> Shorts / TikTok, else
YouTube 1080p or 4K), hashtags from the Brand Kit's tags when it has them.

## 4. The checks (`checks.py`; `publish.check` runs them on the package; each a finding with a sentence and a fix)

1. Loudness: the exported file's integrated LUFS against -14 (platform default; ±1 LU) - fix: Auto Edit's
   audio.normalize_loudness.
2. Caption spelling: Vidu's known misspellings in the caption texts - fix: the Captions panel's find and replace.
3. Unsafe zones: text inside the Shorts / TikTok button areas (rules_engine's safe-zone rule, same numbers) - fix:
   move the layer.
4. Black frames: sampled frames of the export that are black where the timeline has a picture (the Self-Test's
   `_covered` / `BLACK_MAX` method) - fix: the gap at that time.
5. Missing assets: sources whose files are missing (the project's relink list) - fix: Relink.
6. Platform limits: length, size, title / description / tag lengths, aspect ratio for Shorts - fix: the export target
   or the text.
7. Music licence: every audio source that is a library asset with no licence record, or a licence that forbids
   video use (the Asset Hub's guard when installed) - fix: record the licence or replace the music.
8. The content policy's final export check already ran inside the export; its refusal is a check too.
9. AI-made label (`ai_disclosure`): YouTube's `containsSyntheticMedia` and TikTok's `is_aigc` are always sent, on
   when the owner says Yes, or (Automatic, the default) when an asset-library file with the licence "Generated" is
   on the timeline; No with such a file on the timeline is a finding (upload anyway for abstract patterns).
10. Shorts and Content ID (`shorts_claim`): a YouTube Short over one minute whose sound is not the owner's own (a
   library sound, a source marked music, a nasheed not from his own folder) - YouTube blocks it worldwide while a
   claim stands - fix: trim to 1:00 or use own / cleared sound.
11. Automatic dubbing (`auto_dubbing`): a YouTube video with a protected range gets a never-blocking reminder to set
   "Publish manually" in Studio (no API controls it), shown as a to-do line in the approval.
12. Originality (`reused_content`) and 13. Similar uploads (`repetitive`): warnings from the originality guard
   (section 11); they never stop an upload unless the owner turns strict blocking on.
Rules 9-11: docs/research/deep-2026-11-13/06-creators-publishing-linking.md section 2.2 (read 13 November 2026).
A package with a failed check cannot be uploaded until the owner ticks "upload anyway" for that finding (never for
the content policy).

## 5. Commands (registered through `api.register_command`; fixture `publishing`: the basic editor with two
markers, a caption clip with a known misspelling, the playhead at 2 s)

| Command | Args | Result | Example |
| --- | --- | --- | --- |
| `publish.prepare` | `platform` (youtube / tiktok / folder), `title`, `description`, `tags` (list), `privacy` (private default / unlisted / public), `schedule` (ISO time or ""), `target` (an export target name or ""), `thumbnail_ms` | the package id and the package - no project change (expect same) | `{"platform": "folder", "title": "Test"}` expect same |
| `publish.check` | `package_id` | the findings list (expect same) | on the example package |
| `publish.upload` | `package_id`, `upload_anyway` (list of finding ids) | the platform's video id / URL or the folder path; TikTok private until its app approval - the example uses the folder platform and writes the package (expect same: the project is unchanged; the extension's data changes) | |
| `publish.list` | - | the packages with their states | |

## 6. The panel (`panel.py`; `api.add_panel("publish", "Publish", factory)`; the Window menu toggle; the Editing
and Auto Edit workspaces)

Accounts (Sign in to YouTube / TikTok; the channels; Sign out); the package form (platform, channel, export target,
title, description with "Insert chapters" and "Insert credits", tags, privacy, schedule, the thumbnail picker: the
current frame, three suggested frames, or a picture file; "Write with the model" fills title / description / tags
and shows them for editing); Check (the findings with their fixes, "upload anyway" per finding); Export and Upload
(one job: export, check, upload, with progress and cancel; the queue below shows every package with its state, a
Retry for a failed one, Open on the platform / Open the folder); every refusal is a sentence. Nothing is sent
before the owner presses Upload; the first upload to a platform shows the platform's limits and the private-only
rule once.

## 7. Self-check and tests

`self_check(api)`: prepares a folder package on the fixture, checks it (the known misspelling found, the loudness
of the export measured, the two markers as chapters), exports and writes the folder package, lists it, removes it -
no network, no sign-in. The extension's tests (fake transport, fake authorization server on the loopback): the OAuth
flows, the resumable upload with a retried chunk, the chunked TikTok post with status polling, the package defaults
from the project (chapters, credits, the target by shape), every check with a failing and a passing case, the
limits per platform, the folder package's files, the panel's buttons (offscreen), the install like the Asset Hub's.
Core tests: `api.export` on a test host, `analyze_loudness`, `markers` / `sequence` / `transcript` /
`caption_texts` / `spelling_flags` / `frame`, the Self-Test host's answers, the factored export used by Export Media
(the dialog's tests unchanged).

## 8. Questions (QUESTIONS/OPEN.md 28-30, defaults in use)

28. Tokens are DPAPI-protected in the extension's data (api.secrets), the same protection as the model keys; the
    master plan names Windows Credential Manager. Default: DPAPI; say "Credential Manager" for the extra step.
29. The YouTube client id / secret and the TikTok client key are the owner's (from the app registrations of item
    63 a); the extension ships without them and asks once in Accounts. Default: the owner's own registrations.
30. Until TikTok's approval exists, its posts are private and the folder package is offered beside it. Default:
    both. (YouTube: no longer needed since 2 November 2026; owner question 8 of the research of 13 November -
    default: stop forcing private, with an explicit privacy choice, private by default, and one approval.)

## 9. Four platforms, one final approval, the publish queue (plan v2 B11; decisions S02, S03, Q10, Q11, R18, R21)

Added on 12 November 2026 (`release.py` the logic, `release_panel.py` the panel's part; tests `test_release.py`).

**Instagram and Facebook (S02, Q10).** `platforms.Instagram` and `platforms.Facebook` (base `platforms.Meta`) are
built and marked **"Waiting for your Meta accounts"** (`live = False`). The setup the owner needs, shown in the
panel's "Instagram and Facebook" box with plain steps and ticks he sets: (1) a Facebook Page, (2) an Instagram
professional account (Creator or Business) linked to that Page, (3) his own Meta developer app (type Business, the
products Facebook Login for Business and Instagram) whose App ID and App secret go into "Set up the app keys..."
(kept with `api.secrets` for both platforms; the app step counts as done once the App ID is in). Meta's App Review
of the publishing permissions comes before public posts. Until the live upload is switched on, publishing to them
writes a **manual export** to `<data_dir>/packages/<date>-<platform>-<name>/`: the video (Instagram: always the
Vertical 1080x1920 target, Reels are 9:16; Facebook: vertical for a vertical sequence, else the sequence's shape),
`caption.txt` (title, description, credits and hashtags - only the text to paste), `description.txt`,
`metadata.json`, the cover picture and `how-to-post.txt` (the steps, and the time when the video is scheduled). The
package state is `written` ("written for you to post by hand"). No code calls Meta: the live calls to build later
are listed in `LIVE_STEPS` (Instagram: the REELS container with a resumable upload, its status_code, media_publish;
Facebook: video_reels in three phases or a Page video, both with scheduled_publish_time). TikTok, Instagram and
Facebook packages also get `caption.txt` in a folder package.

| Platform | Limits checked (researched November 2026 - re-check before going live) |
| --- | --- |
| Instagram | Reels 9:16 (a wider export is a finding), 3 s to 15 min, 300 MB, caption 2,200 characters with the hashtags, 30 hashtags |
| Facebook | a Reel is vertical and 3 to 90 s (otherwise a Page video), 240 min, 10 GB, title 255 characters |

**The texts per platform (S02, Q11, R18).** "Get it ready" writes a title, a caption / description and hashtags
for every chosen platform (YouTube also gets search tags) in ONE request, with each platform's rules
(`release.PLATFORM_RULES`), from the transcript (or the captions) and the chapters. The model is the one the
video's Local / Paid / Mixed mode routes the task `publishing` to, held to the video's budget: Extension API v2.5
`api.providers.for_video(task)` (extensions.py) asks the window's `video_provider(task)` (main_window.py, one
method): Auto Edit's `video_mode()` (asked once per video), `AISettings.routed_choice(task, mode)` (in Mixed the
task stays on this PC), the consent of a paid provider, and `ai_budget.GuardedProvider` with Auto Edit's budget
question. No routing (an older core), a refusal, no model, a failed answer or a stop at the budget: the texts are
written **on this PC** (`release.local_texts`: the working title or the first sentence, the first sentences, the
chapters' names, hashtags and tags from the most frequent words in any script), and the approval says so. Nothing
is paid silently. The single-package "Write with the model" uses `for_video` too when the core has it.

**The intent and the one approval (S03, Q11).** The panel's "This video" box asks what happens with the video when
it is finished - **Export only**, **Publish when I approve** or **Schedule for a time** - with the platforms
(YouTube, TikTok, Instagram, Facebook), the time, who can see it (private by default) and the AI-made label
(automatic, yes or no); it is kept per video (`api.settings["intents"][project id]`).
"Get it ready" makes one package per platform, exports once per export target, writes the texts and runs the
checks; the plan is then `ready`. The approval shows the finished video (Play), each platform's texts to edit, its
open findings with "Upload anyway" where allowed (never the content policy), where and when it goes, and the
export audit's newest record of this video with the owner's override (`api.export_audits(project_id)`, v2.5:
`<data>/export_audits.jsonl`, decision R21) - recorded again in the approval. ONE button ("Approve and publish /
schedule / export") approves; it is refused with a sentence, approving nothing, while a finding is open or an online
platform has no keys or sign-in. After it nothing is asked again. **Nothing is uploaded before it**: queue items
exist only after the approval, and they publish the very file the owner saw (no new export).

**The publish queue (Q11).** `<data_dir>/releases.json` (written atomically after every change) holds each plan
with its items: `waiting`, `scheduled`, `running`, `retry`, `done`, `failed`, `cancelled`. Scheduling: YouTube
publishes the time itself (publishAt; no audit needed since 2 November 2026); TikTok, Instagram and Facebook (until
live) wait **on this PC** - sent at their time while the PC and Cutroom are on. The panel's
timer (30 s) runs the next due item, one at a time; Windows is kept awake (job_queue.KeepAwake) while an item runs
or waits, or a local schedule or retry is due within the hour. A failed upload is tried again after 1, 5 and 15
minutes (YouTube resumes its session), then waits for Retry. An item that was running when Cutroom closed goes
again on the next start. Each result is a notice in the status bar. `job_queue.JobQueue` itself is not used: its
items are run by the main window (only the "export" kind) and its file is the core's.

Not yet: the live Meta upload (waits for the owner's accounts, OWNER_REQUESTS item 87); the publish export does not
run the core's export audit (api.export is Export Media's work without it - the checks cover loudness and black
frames); Complete Edit's end does not open the approval by itself (the panel shows a ready plan when it opens).

## 10. Internal linking between the owner's own videos (combined research report of 13 November 2026, ranks 17-18)

Added on 13 November 2026 (`linking.py` the logic, the composer's "YouTube links" box in `release_panel.py`; tests
`test_linking.py`). Sources: docs/research/deep-2026-11-13/06-creators-publishing-linking.md section 2.3 (what the
API can and cannot set), 04 section 2.9 (the "Release Kit" idea); the quota costs are in `platforms.YOUTUBE_RULES`.

**What was made from what.** `<data_dir>/links.json` keeps one record per sequence of a project: its shape and
length, the sequence it was made from with the time it starts there, the owner's choices and what was published
(YouTube id, link, title, the export's In point). The parent is found from the clips (`linking.derive`): Find
Shorts' Short is a copy of the main edit with what is before and after removed, so its media sits in the longer
sequence at one time offset (at least 60 % of it, and the parent at least 1.2 times as long; graphics are ignored -
they are copied per sequence). A vertical one of three minutes or less is a "short", another is a "part" ("clip"),
a sequence something was made from is "long". The record is read on the UI thread when a package is prepared; the
package keeps a snapshot (`link`) and the project's id.

**Descriptions (YouTube only).** A Short gets "Full Bayan: https://www.youtube.com/watch?v=ID&t=754s" once the long
video is on YouTube (the time counted from the long video's published In point); the long video gets "Short clips of
this Bayan:" with each published Short; a series gets "Series: name - part N", "Previous part", "Next part" and "All
parts" (the playlist). Lines already in the owner's text are not repeated. TikTok, Instagram and Facebook get none.

**Order.** A Short (or part) whose long video is not on YouTube yet gets the reminder "Publish the full Bayan first"
in the approval - never blocking. Published anyway, it goes without the line, and gets it later (below).

**Older videos.** With "Link it in older videos" (on by default), after an upload the older linked videos get the
missing line: the long video lists the new Short, an older Short gets its Full Bayan line, the previous part gets
"Next part". Cutroom reads the description as it is on YouTube now (videos.list, 1 unit) and adds only missing
lines at its end (videos.update, 50 units), so the owner's Studio edits stay; at most 10 videos per upload.

**Series and playlists.** A series name and part per video (part "next" = the next free number). The playlist is
made (playlists.insert, 50) and the video added (playlistItems.insert, 50) only when "Add to the series playlist"
is ticked; the playlist's id is kept per channel and reused, a deleted one is made again once.

**Languages and caption tracks.** The video's language (Urdu, Arabic or English - no Hindi until the owner says,
question 14) goes as `snippet.defaultLanguage`; titles and descriptions in the other languages as `localizations`
(the upload then asks `part=snippet,status,localizations`), each description with the link lines. "Upload my
captions too" sends the timeline's caption clips as they are (the SRT that subtitles.py exports, shifted to the
export's In point) as a caption track in the video's language (captions.insert, 400 units, multipart). A translated
caption file (SRT / VTT in another language) is sent only with the tick "I checked this translation"; Cutroom never
translates a track itself here. `snippet.defaultAudioLanguage` is not sent (report 06: not on the insert page;
unverified).

**YouTube Studio checklist.** End screens, cards, a Short's Related video and pinned comments have no API (report
06), so the approval lists them as reminders to copy: "Set this Short's Related video to the full bayan: <link>",
"Post this comment and pin it: Full Bayan: <link>&t=Ns", "Set the end screen: link the full bayan / the playlist",
"Add a card at 0:15 to part N-1", and what the extras cost of YouTube's 10,000 daily units. After the upload the
package's `checklist` holds the same lines plus any extra that could not be done.

**Permission.** Playlists, caption tracks and description changes need `youtube.force-ssl`. Ticking one of them
(or keeping links on for a linked video) sets `api.settings["youtube_manage"]`, and the next YouTube sign-in asks
for it (owner question 10: ask at first use). A sign-in without it: nothing is called, a note says to sign in again,
and each extra becomes a checklist line. A refused or failed extra never fails the upload.

Not yet: one plan per project at a time (releases are keyed by the project, so a Short is published after its long
video's plan is done, not in the same queue run); no comment is posted by the API (commentThreads.insert - the
owner pastes and pins it); a renamed sequence loses its record; no "stale" marks after a transcript edit (report 04's
Release Kit); the cards are a fixed suggestion (0:15, the previous part), not found from the transcript.

## 11. The originality guard (`originality.py`; combined research report of 13 November 2026, rank 23)

Why: YouTube's reused-content and inauthentic-content rules (and Meta's unoriginal-content penalty) take the money
from the whole channel (report 06 section 2.2). Clips of the owner's own recordings are safe; clips of other
scholars' talks need permission and real added value; many near-identical Shorts look mass-produced.

**What Cutroom measures** (`project_facts`, kept in the package's facts as `originality`): the timeline in
one-second steps - which recordings play (a talk's picture or speech; not music, effects, ambience, stills, graphics
or the asset library's stock), where captions, titles, graphics, stills or stock are on top, the cuts, a new order
of a talk's parts, the look (text styles, graphics) and the music files.

**Who recorded each source**: a per-file answer kept in `<data_dir>/originality.json` (by the file's path, so it
counts in every project): my own recording / another scholar's talk - with permission / another scholar's talk.
Not set counts as another scholar's talk (owner question 97's strict default). The composer's checks step has one
choice per recording and the strict tick; a change runs the two checks again at once (`recheck_originality`).

**The score (0-100)**: each second of someone else's recording is a risk - in full with nothing added, 60 % with
only captions / titles / graphics, 15 % with the owner's own recording playing (his voice-over or introduction); a
talk with permission weighs 60 %, his own 0. Chapters (+3), a translated caption track (+5), a new order (+5) and
one cut a minute or more (+2) add points; each similar upload of the last 7 days takes 8 (at most 40). Below 70:
`reused_content` warns with the reasons and what to add ("add your own introduction or commentary", a translation,
chapters, mark who recorded it). `repetitive` warns at 3 similar uploads in 7 days on the same platform (the same
look, nasheed, talk, length, title pattern, words), at a second upload from the same talk on one day (question 12:
one a day), or at the eighth in a week. Only approved or sent packages are compared.

**Never blocking by default** (question 15): both are passed-style findings with `"warning": True` and the report in
`"originality"`; with strict blocking on they are ordinary findings that Upload anyway accepts. Nothing is uploaded
by the guard. The numbers are Cutroom's own (YouTube publishes no thresholds): `originality.RULES`, dated 13 Nov 2026,
with its sources.

**The lighter rule for his own recordings** (owner's answer R15 / 97 of 14 November: the Bayans he cuts are mostly
his own; question 154): a video is "mostly his own" when, in 80 % or more of the time a talk plays, only his own
recordings play (his voice over another scholar's talk does not count). Then its two warnings never block, even with
strict blocking on (`originality.blocks()`); similar uploads warn from 5 in 7 days (not 3) and each takes 4 points
(not 8). Other scholars' clips in the same video are scored exactly as before; one Short a day from one talk stays
(decision 52); the content policy does not change; the owner's strict tick stays as he set it. The report carries
`lighter` (used, share, words) and `blocks`; the composer's checks step shows one plain line only when the rule is
used. Files not marked still count as another scholar's talk.

Not yet: the old package panel (panel.py) shows the warnings with its "Passed:" prefix; nothing hears whose voice it
is (a voice-over counts as the owner's only when its file is marked "my own recording"); no picture similarity (the
same background is seen only as the same graphic or still file); no command for agents to mark a source.
