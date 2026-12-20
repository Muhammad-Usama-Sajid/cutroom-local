# Changelog: Publish (extension)

## Unreleased

- The description's credits now also name the motion assets the video uses: the files of its media and of its
  motion overlays (glowing icons, Lottie animations, light pictures from the motion asset library), each credit
  once, word for word (motion_overlay.credit_lines). CC0 and MIT assets need no line and add none.
- The originality guard is lighter for a video made mostly from your own recordings (80 % or more of the talk time
  is only your own): its warnings never stop the approval, similar uploads warn from 5 a week (not 3) and take 4
  points (not 8); other scholars' clips count as before (owner's answer R15 / 97; docs/PUBLISHING.md section 11).
- Chapters in the description come from one place in the core (chapters.decide): chapter markers, else named
  markers that look like sections, else the transcript; the panel says which markers were used or skipped and why
  (question 110).
- Titles and descriptions are written in the video's first title language (asked with Local / Paid / Mixed, R14);
  with two or more, YouTube gets localizations (never a translated Quran verse); the video's default language
  follows the first title language when you set none.
- The Self-Test's example of publish.upload exports 2 seconds (an In / Out package), not the whole 32-second test
  timeline: 7.4 s -> 2.6 s, well under its 8 s budget. The test project's own export now follows a package's In / Out
  range, as Cutroom's export does.

## 0.2.0 (2026-11-12)

Four platforms, one final approval, a persistent publish queue (plan v2 B11; decisions S02, S03, Q10, Q11; docs/
PUBLISHING.md section 9). Needs Extension API v2.5 for the AI mode routing and the export audit (older cores: the
texts are written on this PC and the audit line says there is no record).

- Instagram and Facebook: built and waiting for your Meta accounts (a Facebook Page, an Instagram professional
  account, your own Meta developer app - the setup box shows the steps); meanwhile a manual export with the right
  file (Reels 9:16) and caption.txt / how-to-post.txt; their limits in the checks; the package state "written".
- The intent per video (Export only, Publish when I approve, Schedule for a time), Get it ready (one export per
  shape, the texts per platform, the checks), ONE approval that shows the video, the texts to edit, the findings,
  where and when each goes and the export audit's override; nothing is uploaded before it.
- The texts per platform through the video's Local / Paid / Mixed mode and budget (api.providers.for_video), or on
  this PC from the transcript and the chapters.
- The publish queue (releases.json): waiting, scheduled, running, retry, done, failed, cancelled; YouTube's own
  schedule once its app is approved, the others sent by this PC at their time; three automatic retries; an
  interrupted item goes again after a restart; Windows kept awake while due (job_queue.KeepAwake).

## 0.1.0 (2026-11-07)

First release, built against Extension API v2 with the v2.2 rows of docs/PUBLISHING.md (order of work step 13).

- Packages per platform (YouTube, TikTok, a folder) in the extension's `packages.json`: export target, title,
  description, tags and hashtags, chapters, credits, privacy, schedule, made for kids, the thumbnail; the states
  draft, checked, exported, uploading, uploaded, failed.
- Defaults from the project: the title from the project's (or the sequence's) name, chapters from the markers by
  YouTube's rules (0:00 Intro first, at least three, ascending, each 10 s or longer), the Asset Hub's credits
  (`asset.credits`), the export target by the sequence's shape, hashtags from the Brand Kit and #Shorts.
- Write with the model: title, description and tags from the transcript through `api.providers.make("publishing")`
  (JSON held to a schema; the provider made on the UI thread; the free-tier notice once).
- Eight pre-publish checks (loudness at -14 LUFS, caption spelling with Vidu's memory, unsafe zones, black frames,
  missing assets, platform limits, music licences, the content policy) with a sentence and a fix each; "upload
  anyway" per finding, never for the content policy.
- YouTube: OAuth 2.0 for installed apps with PKCE and a loopback redirect, several channels, token refresh and a
  revoked sign-in asked again, the Data API v3 resumable upload (256 KB-multiple chunks, a cut connection resumed
  from the session's Range, retries with backoff for 5xx / 429), thumbnails.set, privacy, publishAt, madeForKids.
- TikTok: Login Kit for desktop (PKCE, loopback), the Content Posting API's direct post (creator info, init with the
  privacy level, chunked upload, status polling); SELF_ONLY until the app audit.
- The folder package: the video, metadata.json, description.txt and the thumbnail, to post by hand.
- Private until the platforms approve the app (question 30); the owner's own app keys (question 29), DPAPI-protected
  with the tokens (question 28).
- The command-layer commands publish.prepare, publish.check, publish.upload and publish.list with examples on the
  fixture `publishing`; a command never uploads to an online platform a package the owner did not approve.
- The Self-Test's install check: prepare and check on the fixture, export / check / write / list / remove through
  the host; no network, no sign-in.
- Package build (`build_publishing.py`: the tests first, then the zip and the Inno Setup installer).
