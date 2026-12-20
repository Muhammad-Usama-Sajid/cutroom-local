# 06 - Creators, publishing, internal linking and growth (research of 13 November 2026)

Topic: what Islamic / Urdu / Arabic creators (Bayan and Quran channels, documentary and Shorts makers) need in
2025-2026; platform policy changes; internal linking between the owner's own videos; Urdu / Arabic SEO;
multilingual audio; thumbnails; the analytics loop; publishing automation. What Cutroom should add so the owner's
videos grow, and what it must never do.

Read first: docs/PUBLISHING.md, extensions/publishing/README.md, docs/DECISIONS.md (R15, R17, S02, S03, Q10, Q11,
X2, X3, 27, 29), plan v2 (B7 "Publishing composer", B11, Phase C, the deferred row "Translation and dubbing"),
CAPABILITY_REGISTER (ext.publishing, publish.four-platforms, ai.shorts-finder, deferred.translation-dubbing), the
code of extensions/publishing (platforms.py YouTube.metadata, TikTok post_info, publishing.suggested_frames,
chapters_from_markers) and shorts_finder.topic_boundaries.

Note on method: about 30 web searches and 15 page fetches (official YouTube Data API revision history, YouTube Help,
TikTok developer docs, Meta's creator blog, news). The shared web-search budget ran out near the end, so a few
points (WhatsApp Status limits, Instagram 2026 limits, Quran.com / QUL timing data) are marked "not verified".

---

## 1. Top 10 recommendations (ranked by value to this owner divided by effort)

| Rank | Item | Gap in Cutroom today | Licence | Hardware | Effort | Value |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **Bring the YouTube rules up to date** (API changes of Dec 2025 - Nov 2026): unverified API projects may now upload public and scheduled videos; uploads have their own quota (100 a day); thumbnails up to 50 MB; custom thumbnails for Shorts through the API | platforms.py / README still say "every upload private until the audit", "about six uploads a day", "thumbnail up to 2 MB", and Shorts get no thumbnail | own code, platform API | none | S | Very high: the owner can publish publicly now, without waiting for Google's audit |
| 2 | **Policy checks before publishing**: set YouTube `status.containsSyntheticMedia` and TikTok `is_aigc` from Cutroom's own provenance record; block a Short over 60 s that holds third-party audio (a nasheed not owned); warn to switch off YouTube automatic dubbing for recitation videos | no AI-disclosure field is sent; the music-licence check does not know the 60 s Content ID rule; nothing about auto-dubbing | own code | none | S | Very high: protects monetisation and the Quran |
| 3 | **Chapters written for him**: from the transcript's topic boundaries (shorts_finder.topic_boundaries already exists) and, in recitation videos, from the recognised surah / ayah ranges ("2:15 Surah Al-Mulk 1-5") | chapters come only from markers the owner placed by hand | own code | CPU, seconds | S | High: chapters feed search "key moments" and help long Bayans |
| 4 | **Shorts-to-long linking pack**: every Short cut by Find Shorts carries "Full Bayan: youtu.be/ID?t=SECONDS" in its description and a first comment (posted by API; pin by hand), the long video's description lists its Shorts; the queue publishes the long video first; a Studio checklist for "Related video" | Cutroom already knows which long sequence and which time range each Short came from (X2), but publishing does not use it | own code; needs scope `youtube.force-ssl` | none | M | High: this is the main internal-linking lever for a Bayan channel |
| 5 | **Originality guard** (reused / inauthentic content): before approval, compare the new video with the last 10-20 published packages (same template, same background, same nasheed, same length, same title pattern) and check authorship (is the main voice the owner's own? are sources downloaded from other channels?) | nothing checks repetition or reuse; Auto Edit and Find Shorts can make many similar Shorts quickly | own code | CPU | M | Very high: YouTube's reused-content rule removes money from the whole channel |
| 6 | **Urdu / Arabic SEO done properly**: `snippet.defaultLanguage`, title / description `localizations` (ur, en, ar, optionally hi), a title pattern of native script + Roman Urdu / English keyword, a glossary of Islamic spelling variants (Hadees / Hadith, Yaseen / Yasin / Ya-Sin, Bayan / Bayaan) for tags, tags kept short (no stuffing) | texts are written per platform but in one language; no localizations; no language fields | own code | none (local or paid model, per video mode) | S-M | High |
| 7 | **Upload Cutroom's exact captions as YouTube caption tracks** (Urdu, Arabic verse text, English), not only burned in | captions exist in the project but are never sent | own code; `captions.insert` (400 quota units) with `youtube.force-ssl` | none | M | Medium-high: YouTube's own Urdu captions are weak; uploaded text is searchable and accessible |
| 8 | **Playlists, series and end screens**: add each upload to a playlist (series, scholar, surah, topic); "Part 2" links written into Part 1's description when Part 2 goes live; an "end-screen zone" template for the last 20 s and a Studio checklist (end screens and cards cannot be set by the API) | none | own code; `playlistItems.insert`, `videos.update` (50 units each) | none | M | Medium-high |
| 9 | **Thumbnail composer**: the best-scored frame + a title in Urdu Nastaliq / Arabic / English + the Brand Kit, three variants exported for YouTube's "Test & Compare" (Studio only), a readability check at phone size, a 9:16 cover for Shorts | only a frame is chosen (suggested_frames); no text, no variants | own code; fonts by licence (Q19) | CPU | M | High |
| 10 | **Retention lane (the analytics loop)**: read the YouTube Analytics audience-retention curve (`audienceWatchRatio`, `relativeRetentionPerformance` by `elapsedVideoTimeRatio`) of each video Cutroom published and draw it under the sequence it came from; the big drops become Vidu suggestions ("intros over 25 s lose a third of viewers") - never a suggestion to cut recitation | nothing reads analytics | own code; scope `yt-analytics.readonly` | none | L | High over months: edits learn from real viewers |

Small extras that fit inside the items above: TikTok "send to inbox" (drafts) as an alternative to Direct Post;
`brand_organic_toggle` on TikTok when he promotes his own work; the export never carries another app's watermark
(Meta penalises it - Cutroom already exports clean files).

---

## 2. Detailed findings

### 2.1 YouTube API changes that make Cutroom's publishing rules out of date (rank 1)

What it is. The official YouTube Data API revision history shows four changes after Cutroom's publishing code was
written from November 2026 knowledge of older docs:

- **2 November 2026**: videos uploaded with `videos.insert` from **unverified API projects are no longer locked to
  private**; this reverses the 28 July 2020 policy. If no privacy status is sent the video defaults to **public**.
  The videos.insert page now says: "Videos uploaded from unverified API projects are not restricted to private
  viewing mode."
- **1 June / 4 December 2025 / today's quota page**: `videos.insert` now has **its own bucket: 1 unit per call, 100
  calls a day** (was about 1 600 units, so about six uploads a day). Other calls share 10 000 units a day:
  `videos.update` 50, `thumbnails.set` 50, `playlistItems.insert` 50, `commentThreads.insert` 50,
  `captions.insert` 400.
- **14 September 2026**: thumbnail upload limit **2 MB -> 50 MB**; **11 September 2026**: 1080p / 1440p / 4K
  thumbnail sizes.
- **3 November 2026**: `thumbnails.set` accepts **custom thumbnails for Shorts** after processing; the thumbnail
  resource gains `shortsAspectRatio`.

Why it matters. The README says "until your app is approved, every upload is private" and the release flow keeps
YouTube schedules on the PC until the "My app is approved" tick. For YouTube this is no longer true: the owner can
publish public and use YouTube's own `publishAt` today. (TikTok is unchanged: unaudited clients still post only
private - TikTok docs updated 27 October 2026. Meta needs App Review.)

Gap and what to do. Change `YouTube.metadata(private_only=...)`, the panel's private-only notice, the "approved"
gate for YouTube scheduling (release.py line ~425, ~543), LIMITS `thumbnail_bytes` and the README tables. Always
send `privacyStatus` explicitly (Cutroom already does - keep it, because the default is now public). Send the
Shorts thumbnail after processing finishes (poll `videos.list` processingDetails, then `thumbnails.set`).

One caution (from memory of Google's OAuth docs, medium confidence): a Google Cloud OAuth consent screen left in
"Testing" status gives refresh tokens that expire after 7 days, so the owner would have to sign in weekly. Setting
the consent screen to "In production" (unverified apps may still be used by up to 100 users with a warning screen)
avoids that. This is separate from the YouTube API audit. Worth one line in the setup steps.

Licence: own code. Hardware: none. Effort: S (half a day with tests). Confidence: high (official docs).
Sources: https://developers.google.com/youtube/v3/revision_history (entries 2 Nov 2026, 3 Nov 2026, 14 Sep 2026,
1 Jun 2026, 4 Dec 2025); https://developers.google.com/youtube/v3/docs/videos/insert ;
https://developers.google.com/youtube/v3/determine_quota_cost ;
https://developers.tiktok.com/doc/content-posting-api-reference-direct-post (updated 27 Oct 2026).

### 2.2 The monetisation rules that matter most for Bayan clips and Quran videos (ranks 2 and 5)

What the rules say (official YouTube Help, YPP policies page, read 13 Nov 2026):

- **Reused content** - allowed "if viewers can tell that there's a meaningful difference" from the original, and
  content "that primarily features the uploading creator" is allowed. **Not allowed**: "Content downloaded or copied
  from another online source without any substantive modifications", "Content uploaded many times by other
  creators", "Clips of moments ... edited together with little or no narrative", "Short videos you compiled from
  other social media websites". **It applies to the channel as a whole**: a few bad videos can remove monetisation
  from every video.
- **Inauthentic content** (the old "repetitious content", renamed 15 July 2025, rewritten in July 2026 into three
  groups): (1) generic or repetitive content - "Image slideshows, templated storylines, or scrolling text with
  minimal or no narrative, commentary, or educational value", "AI-generated content made with generic or unoriginal
  templates giving the impression of mass production"; (2) unsatisfying or off-putting content (shock, deceptive
  realistic fakes); (3) AI personas presenting themselves as human experts on health, legal, financial or political
  matters. YouTube: "channels uploading this content will not be allowed to monetize." Same intro / outro is fine
  "but the bulk of your content is different."
- **Enforcement is real**: an industry timeline reports the first big enforcement wave in January 2026.
- **YPP entry bar rises on 1 February 2027** for new applicants: 8 000 watch hours in 365 days or 20 million Shorts
  views in 90 days (today 4 000 / 10 million); 1 000 subscribers unchanged; channels already in YPP are not
  affected; applications sent before 23:59 UTC 31 January 2027 are judged by the old bar (YouTube blog, 10 Aug 2026).
- **AI labels**: disclosure of realistic altered or synthetic content has been required since 2024; on 27 May 2026
  YouTube began labelling undisclosed photorealistic AI itself (C2PA and SynthID signals). The label alone does not
  change reach or money; hiding it can lead to penalties. API field: `status.containsSyntheticMedia` (since 30 Oct
  2024). TikTok: `is_aigc` in post_info; TikTok has labelled over 3 billion videos and reads C2PA (10 Jul 2026).
- **Meta** (14 July 2025): accounts that repeatedly repost others' content lose monetisation for a time and get
  less reach on everything; "simply stitching together clips or adding your watermark does not qualify as meaningful
  enhancement"; avoid visible third-party watermarks; captions with no links and no more than five hashtags do best.
- **Shorts longer than 1 minute** with any active Content ID claim are **blocked worldwide** until the claim is
  resolved (YouTube Help "Understand three-minute YouTube Shorts"). A Short with a claimed nasheed or a claimed
  recitation recording becomes unwatchable, not just unmonetised.

What this means for the owner, plainly:
- Clips of **his own** Bayans are safe ("primarily features the uploading creator").
- Clips of **other scholars' or reciters'** recordings are the biggest risk: they are usually "uploaded many times by
  other creators", and they can carry Content ID claims. They need permission and real added value (his own
  explanation, translation, context), not just captions.
- A **Quran recitation channel** that puts every recitation on the same still background with the same template is
  close to "image slideshows ... with minimal narrative" and "minimal variation across videos". Variety of visuals,
  the translation line, a short explanation (tafsir context) and his own voice keep it safe.
- **Batch Shorts** from one talk with the same look, the same nasheed and the same hook pattern, posted many per day,
  looks "mass produced". Fewer, better Shorts with different openings are safer and also rank better.

Recommendation (rank 2, S): extend checks.py with:
1. `ai_disclosure`: when the timeline holds generated or AI-altered realistic media (the Generate extension's
   provenance record, voice cloning, face replacement, generated B-roll), set `containsSyntheticMedia: true` on
   YouTube and `is_aigc: true` on TikTok, and show it in the approval. Captions, cuts, colour, denoise, upscaling
   and AI planning do **not** require it (YouTube's examples).
2. `shorts_claim_risk`: a vertical YouTube video longer than 60 s whose audio includes a library sound or nasheed
   not recorded as the owner's own -> a finding "Shorts over one minute with a claim are blocked worldwide; trim to
   60 s or use your own / cleared audio".
3. `auto_dubbing`: a video with protected recitation ranges -> a note in the approval: "YouTube's automatic dubbing
   (Urdu and Arabic are dubbed into English) would put a machine voice over the recitation. Turn on 'Publish
   manually' in Studio > Settings > Content > Automatic dubbing, or switch it off for this video." No API controls
   this, so a reminder is all Cutroom can do.

Recommendation (rank 5, M): an **originality guard** check that never blocks (except as the owner decides) but
warns plainly:
- similarity to the last N packages: same template / Style DNA preset, same background media hash, same nasheed,
  same caption style, same title pattern, same length bucket -> "This Short looks like your last 6 - change the
  opening, the background or the look";
- authorship: share of the timeline whose sound is a source not marked "my recording" (a new per-source flag
  "recorded by me / licensed / other channel"); over a threshold -> "Most of this video is someone else's recording:
  add your own commentary or record permission";
- daily volume: more than X Shorts from the same long video on the same day -> suggest spacing them out (the queue
  can do it).
Licence: own code. Hardware: hashes and features Cutroom already computes. Confidence: high on the rules, medium on
how YouTube measures similarity (not public).

Sources: https://support.google.com/youtube/answer/1311392 (YPP policies, read 13 Nov 2026);
https://www.tubefilter.com/2026/07/13/youtube-inauthentic-content-monetization-policy-update/ (13 Jul 2026);
https://air.io/en/monetization/youtube-monetization-policy-changes-2026-a-complete-dated-timeline (third-party
timeline, 2026); https://blog.google/intl/en-mena/product-updates/connect-communicate/new-opportunities-to-earn-and-changes-to-the-youtube-partner-program/
(10 Aug 2026); https://www.musicbusinessworldwide.com/youtube-will-now-automatically-detect-and-label-ai-videos-even-when-creators-dont-disclose-it/
(May 2026); https://creators.facebook.com/blog/combating-unoriginal-content (14 Jul 2025);
https://support.google.com/youtube/answer/15424877 (three-minute Shorts and Content ID);
https://support.google.com/youtube/answer/15569972 (automatic dubbing); https://newsroom.tiktok.com/helping-people-spot-and-understand-ai-generated-content-on-tiktok-my?lang=en-MY (10 Jul 2026).

### 2.3 Internal linking for a video channel (ranks 3, 4, 8)

What the platforms offer and what can be automated:

| Link type | Set by API? | What Cutroom can do |
| --- | --- | --- |
| Description links (to the long video, to Part 1 / Part 2, to playlists) | Yes (`videos.insert` / `videos.update`, 50 units) | write them automatically, update older videos when a new part goes live |
| Timestamped deep link (`youtu.be/ID?t=754`) | Yes (text) | Find Shorts knows each Short's source range -> "Full Bayan from 12:34" |
| Chapters | Yes (description lines "0:00 Name"; first at 0:00, at least 3, each 10 s or longer) | already from markers; add topic boundaries and verse ranges |
| Playlists / series | Yes (`playlists.insert`, `playlistItems.insert`, 50 units each) | add each upload to "Series: ...", "Surah ...", "Shorts from ..." |
| Comment with links | Post yes (`commentThreads.insert`, 50); **pin: Studio only** (no pin in the public API, to my knowledge) | post the comment; the approval checklist says "pin it" |
| Shorts "Related video" link | **Studio only** (not in the Data API) | checklist item with the link to paste; YouTube introduced it in 2023; creators report modest traffic, so a pinned comment is used beside it |
| End screens (last 5-20 s, video at least 25 s, up to 4 elements, templates in Studio, not for made-for-kids) | **Studio only** | an "end-screen zone" template that keeps the last 20 s clear of captions and lower thirds and shows where the boxes go; a checklist "Apply template in Studio" |
| Cards (in-video links at a time) | **Studio only** | a list of suggested card times: when the speaker mentions a topic of an earlier video (later, with a local index of his own transcripts) |

New scopes: playlists, comments and caption tracks need `youtube.force-ssl` (or `youtube`), which Cutroom does not
request today (`youtube.upload`, `youtube.readonly`). Adding a scope means signing in again; for one owner that is
fine.

Chapters (rank 3, S): Cutroom has `shorts_finder.topic_boundaries(sentences, pauses)` and the verse recogniser
(commit 1075956). A "Write chapters" button: topic boundaries -> chapter names from the first sentence (local) or a
model in the video's mode; for recitation, one chapter per surah or per verse group. YouTube's chapter rules already
live in `chapters_from_markers`, so the new code only produces markers (one undo) and lets the existing path write
them. Confidence: high.

Shorts-to-long pack (rank 4, M): the publish queue gets a dependency "waits for the long video's id"; when the long
video is live, each Short's description and first comment get "Full Bayan: https://youtu.be/<id>?t=<s>", and the long
video's description gets "Short clips of this Bayan:" with links (videos.update). Two items for the approval
checklist: "Set Related video on each Short in Studio" and "Pin the comment". This is the internal linking the
owner asked for, and it rewards viewers instead of tricking them.

Series (rank 8, M): a "Series" field in the This video box (name, part number). On publish: the playlist is
created once and reused; Part N's description links Part N-1; Part N-1's description is updated with "Next part:".
End-screen zone template: one data template in the Template browser plus a check that captions are not under the
end-screen boxes in the last 20 s.

Sources: https://support.google.com/youtube/answer/6388789 (end screens, read 13 Nov 2026);
https://searchengineland.com/youtube-enables-linking-shorts-long-form-videos-430655 (related video link, 2023);
https://outlierkit.com/resources/youtube-shorts-to-long-form/ (creator advice, 2026, low confidence);
https://developers.google.com/youtube/v3/determine_quota_cost .

### 2.4 Urdu / Arabic SEO and multilingual audio (ranks 6 and 7, and the deferred dubbing row)

What creators do (agency and creator guides 2025-2026; low-to-medium confidence, no official data): Pakistani
viewers search a lot in Roman Urdu; the usual advice is a bilingual title (native script plus the Roman Urdu or
English keyword), native script first for Arabic content, tags that cover both the script and the transliteration
people type, the main keyword early in the title, and YouTube's own autocomplete to find real queries. Islamic terms
have many spellings (Hadees / Hadith / Hadis; Yaseen / Yasin / Ya-Sin; Rehman / Rahman), so a glossary of variants
is valuable for tags and descriptions - but YouTube's spam policy forbids excessive tags and keyword stuffing, so the
variants go in a short tag list and natural description sentences, not in long lists.

API facts: `videos.insert` accepts `snippet.defaultLanguage` and `localizations.<lang>.title / .description`;
viewers whose YouTube language is English see the English title of an Urdu Bayan. Cutroom does not send any of
these today. Language codes also tell YouTube what the speech language is, which matters for automatic captions and
dubbing (`defaultAudioLanguage` was not in the insert list on the docs page; check `videos.update` or set it in
Studio).

Idea worth asking the owner about: Urdu Bayans are understood by many Hindi speakers. A Hindi (Devanagari) localized
title and a Hindi caption track could open that audience. Urdu-to-Devanagari transliteration is mostly mechanical,
but Islamic terms need care. Medium value, M effort, depends on the owner's wish.

Caption tracks (rank 7): Cutroom has exact Urdu captions, Tanzil verse text and Kanzul Iman lines. Uploading them
as tracks (`captions.insert`, 400 units, timing required since April 2024) makes the words searchable and lets
viewers switch languages; YouTube's automatic Urdu captions are poor. Keep Quran text exactly as Tanzil's (X3).

Multilingual audio and auto-dubbing (official YouTube Help, read 13 Nov 2026): automatic dubbing reached all
creators in February 2026 (27 languages reported). **Urdu and Arabic are source languages only, dubbed into English
only**; Arabic is a target only for English and Spanish sources. Not eligible: videos over 120 minutes, music-only,
copyright claims, very fast speech. Dubs cannot be edited; "Publish manually" lets the owner review them first.
Lip sync is an experimental opt-in. Localized (per-language) thumbnails exist alongside multi-language audio (pilot
June 2025, reported launch March 2026; not verified on an official page). Uploading your own audio track is a
**Studio-only** step - no Data API endpoint was found.

What this means: an Urdu Bayan may get an English machine dub automatically - useful for reach, but **recitation and
Arabic du'as inside a Bayan would be dubbed too**. Rank 2's warning covers this. A proper solution fits the deferred
"YouTube Localization extension" row: Cutroom exports an English (or Arabic) audio track in which the recitation
ranges keep the original Arabic sound and only the speech is replaced (by the owner's own recorded translation, or a
licensed voice later), and a matching per-language thumbnail; the owner uploads it in Studio. Effort M (owner's own
voice) to L (AI voice, consent, licences). Stays deferred unless the owner asks.

Sources: https://developers.google.com/youtube/v3/docs/videos/insert ; https://support.google.com/youtube/answer/15569972
(automatic dubbing, languages); https://www.indiatvnews.com/technology/news/youtube-auto-dubbing-feature-expands-to-all-users-now-supports-27-languages-2026-02-05-1029070
(5 Feb 2026); https://vidiq.com/blog/post/multilingual-thumbnail-feature-youtube/ (2025);
https://huzi-pk-web-v4.pages.dev/blog/guides/urdu-roman-urdu-seo-basics-2026 (blog, low confidence);
https://alsheikhmedia-staging.pages.dev/en/blog/video-seo-arabic-content-youtube-mena/ (blog, low confidence).

### 2.5 Thumbnails and "Test & Compare" (rank 9)

Facts: YouTube Studio's Test & Compare tests up to three thumbnails, three titles, or title-and-thumbnail pairs
(titles added at Made on YouTube, 16 Sep 2025; thumbnail testing used over 15 million times since 2023). It is in
desktop Studio only and is not in the Data API; YouTube judges mainly by watch time (sources disagree on details).
Shorts custom thumbnails are now settable by API (3 Nov 2026). Localized thumbnails per language exist.

Cutroom today: `suggested_frames` picks three frames by its thumbnail score (sharpness, exposure, face size) - a good
start - but makes no designed thumbnail.

Recommendation: a "Thumbnail" step in the composer (plan B7 "Publishing composer" is the right home, so no new
module, decision 23): a data template (frame, title text, Brand Kit colours, optional scholar name strip, optional
surah calligraphy for recitation) rendered by the existing template engine; three variants that differ strongly
(different frame, different 3-5 word text, different layout - near-identical variants give no winner); a readability
check at 168x94 px and at mobile size using the readability rules of commit 1125b80; an Urdu Nastaliq font chosen by
licence (Q19: e.g. Noto Nastaliq Urdu is OFL; Jameel Noori Nastaleeq's licence is unclear - warn). Files named A / B
/ C for the owner to load into Test & Compare by hand; A is sent with the upload. For Shorts, a 9:16 cover sent after
processing.

Islamic point for the owner: some audiences do not like faces (especially of women) or living beings in
thumbnails; a "no faces" option that uses calligraphy, mosque B-roll or text-only layouts should exist. Never put
Quran text in a place where it is cropped, overlaid by a play button, or shown with a mistake - the thumbnail text
must come from Tanzil too when it is Quran.

Licence: own code; fonts per licence. Hardware: CPU. Effort: M. Confidence: high on the API, medium on what
converts. Sources: https://blog.youtube/news-and-events/youtube-studio-made-on-youtube-2025/ (16 Sep 2025);
https://www.tubefilter.com/2025/07/16/youtube-feature-test-and-compare-titles-thumbnails/ (16 Jul 2025);
https://developers.google.com/youtube/v3/revision_history (3 Nov 2026, 14 Sep 2026).

### 2.6 The analytics loop: retention fed back into editing (rank 10)

Facts: the YouTube Analytics API audience-retention report needs one video id per request, the dimension
`elapsedVideoTimeRatio` (the curve in 1 % steps), metrics `audienceWatchRatio`, `relativeRetentionPerformance`,
`startedWatching`, `stoppedWatching`, `totalSegmentImpressions`, optional filters `audienceType`,
`subscribedStatus`, `youtubeProduct`; OAuth scope `yt-analytics.readonly`. Shorts: since 31 March 2025 `views`
counts every start and replay; `engagedViews` keeps the old count. The Shorts "viewed vs swiped away" figure is shown
in Studio; I did not find it in the API. YouTube's "Ask Studio" (Sept 2025) answers analytics questions inside
Studio, but it does not touch the edit.

Why it matters: no consumer editor connects "where viewers left" to "what was on the timeline at that second".
Cutroom can, because it published the file itself and keeps the project: the export is the sequence 1:1, so 37 % of
the video is a known time on the timeline.

Recommendation: (1) after a published video is 48 hours old, fetch its retention curve (once a day for a week,
then weekly) and store it beside the package; (2) a **retention lane** under the timeline of that sequence, with the
top three drops marked and the Auto Edit "what changed" reasons shown at those times (commit 76bab06); (3) Vidu
turns patterns over many videos into suggestions through its existing suggestion inbox ("Your Shorts lose half the
viewers when the first line is a greeting"); never an automatic edit; **never a suggestion to shorten or cut
recitation or Quran citations** (R07, R17, 27); (4) Find Shorts may use the long video's retention peaks as one more
signal of interest (the "re-watched" bumps). Privacy: read-only, data stays on the PC. Check the YouTube API Services
Developer Policies on how long API data may be stored (I recall rules about refreshing stored data; verify before
building).

Licence: own code. Hardware: none. Effort: L (fetch M, the timeline lane and Vidu rules M). Confidence: high on the
API; medium on how much it changes his edits (depends on his view counts - small videos have noisy curves).
Sources: https://developers.google.com/youtube/analytics/channel_reports (audience retention);
https://developers.google.com/youtube/analytics/revision_history (engagedViews, 2025);
https://blog.youtube/news-and-events/youtube-studio-made-on-youtube-2025/ .

### 2.7 How successful Islamic channels edit, and the closest competing tool

Observed workflow (freelance gig descriptions, CapCut resource pages, creator courses; anecdotal, no hard data):
short reminder clips cut from lectures, big readable captions (many watch without sound), hadith or ayah on screen,
B-roll of nature and mosques, a nasheed or vocals-only bed, a strong first line, then the long Bayan for those who
want more. Shorts length: Shorts may be up to 3 minutes (since 15 Oct 2024), but creators report weaker swipe-through
for long Shorts; the first 1-2 seconds decide "viewed vs swiped away" (vendor blogs, low confidence). Cutroom's Find
Shorts already puts meaning first and the hook second (R17) - keep it.

The closest competitor for recitation videos is **Quran Caption** (github.com/zonetecde/QuranCaption): Svelte + Tauri
+ Rust + Python desktop app; AI segments a recitation verse by verse, handles mid-verse cuts, silence, Basmala and
Isti'adha detection; 100+ translations in 40+ languages; an "AI translation trimmer" that shortens a translation when
only part of a verse is recited; reciter-name calligraphy, surah name, verse numbers; exports for YouTube, Reels,
TikTok. 306 stars, release QC-3.8.50 on 8 November 2026, very active. **Licence: CC BY-NC 4.0 - non-commercial and
not GPL-compatible. Do not copy code; ideas only.** Two ideas to note for the Quran researcher and the owner: the
Isti'adha / Basmala detection and the partial-verse translation (which conflicts with "no paraphrase" of Kanzul Iman
unless the owner allows showing the full verse's translation for a partial recitation - see Open questions). Other
tools found (QVM, rebinf/QuranVideoMaker, GT-SQRM reels maker, Quran Studios) are smaller; licences not checked.

Creator complaints about AI clipping tools (review sites and competitor blogs 2025-2026, medium-low confidence):
OpusClip's clips miss the real hook or cut context, subtitles drift, the "virality score" does not predict results,
scheduled posts fail and accounts disconnect, and billing / cancellation is the most common complaint; creators
often spend more time fixing AI clips than cutting by hand. These are exactly the points where Cutroom is different:
offline, no credits, faithful-meaning gate, editable timeline, its own Watch pass.

Sources: https://github.com/zonetecde/QuranCaption (LICENCE file: CC BY-NC 4.0; GitHub API pushed_at 8 Nov 2026);
https://www.eesel.ai/blog/opusclip-reviews (2025); https://bigvu.tv/blog/opus-clip-tested-2026-where-ai-wins-40-percent-discard
(2026, competitor); https://support.google.com/youtube/answer/15424877 ;
https://www.capcut.com/resource/ramadan-tiktok-video ; https://fiverr.com/omar_irfan/create-short-islamic-reminder-reels-from-lectures-quotes-or-hadiths .

### 2.8 Publishing automation and cross-posting

Cutroom already has the right design (one approval, a persistent queue, four platforms, local scheduling, retries).
Points from the research:
- **YouTube** can now publish and schedule itself without the audit (2.1). Use `publishAt` for every YouTube schedule
  so the PC need not be on.
- **TikTok**: Direct Post stays private until the audit. The "upload to inbox" flow (`video.upload` scope,
  `/v2/post/publish/inbox/video/init/`) sends the video to the owner's TikTok drafts; he finishes and posts in the
  app. That gives public posts from Cutroom's file before the audit (whether the inbox flow itself needs the audit is
  not stated on the page, updated 4 Aug 2026 - test it). Also set `video_cover_timestamp_ms` from the thumbnail
  frame and `brand_organic_toggle` when he promotes his own work.
- **Meta**: post the same video across his own Pages is allowed; never post a file with another app's watermark;
  keep captions plain with at most five hashtags (Meta's own advice, 14 Jul 2025).
- **Instagram** 2026 changes (Reels up to 20 minutes, originality penalties on photos and carousels, trial Reels
  scheduling) come from blogs only - **not verified**; re-check Meta's docs when the live upload is built.
- **WhatsApp Channels / Status** are a large Islamic distribution channel in Pakistan; I could not verify the current
  Status video length (search budget ended). A "WhatsApp" export preset (vertical, small file) would be cheap; there
  is no posting API for Channels.
  *Added 14 Nov 2026 (the owner asked for a WhatsApp preset for his groups, R17):* WhatsApp's Help Center page "How
  to send media, contacts, or location" (https://faq.whatsapp.com/453914586839706, read 14 Nov 2026) says: "For
  users with a faster internet connection, the default video size limit is 100MB and 720p resolution. For users with
  a slower internet connection, the default video size limit is 64MB and 480p resolution." and "For documents, the
  maximum file size allowed is 2 GB." Older copies said 16 MB for all media; third-party pages still repeat that.
  Cutroom's preset (export_defaults.WHATSAPP, Export Media > Preset > WhatsApp group) keeps every file under 60 MB at
  720p and splits a long talk into parts, never inside recitation. Status length was not re-checked.
- Open-source schedulers: Postiz is AGPL and already marked SKIP in plan v2; nothing else is needed - Cutroom's own
  queue is better integrated.

Sources: https://developers.tiktok.com/doc/content-posting-api-get-started-upload-content (4 Aug 2026);
https://developers.tiktok.com/doc/content-posting-api-reference-direct-post (27 Oct 2026);
https://creators.facebook.com/blog/combating-unoriginal-content ;
https://www.socialpilot.co/de/blog/instagram-reels-algorithm (blog, low confidence).

### 2.9 Optional: Content Credentials (C2PA) on exports

YouTube and TikTok read C2PA metadata; YouTube can show "captured with a camera" for authenticated camera footage, and
uses C2PA to apply AI labels. Writing an honest C2PA manifest ("edited in Cutroom; these sources; these AI steps")
with the c2pa tools (MIT / Apache-2.0, needs a signing certificate) would make disclosure automatic and prove
authorship. Value medium-low for one owner today; effort M; worth revisiting with rank 5. Confidence: medium.

---

## 3. Where Cutroom is already ahead or on par

- **Approve-then-publish to four platforms** with one approval, a persistent queue, retries, resumable YouTube
  uploads and local scheduling (B11) - on par with paid schedulers and better integrated (the same file the owner
  watched is uploaded).
- **Per-platform texts in the video's Local / Paid / Mixed mode with a budget**, and a local fallback - ahead of
  cloud tools that charge credits.
- **Chapters by YouTube's rules**, eight pre-publish checks (loudness -14 LUFS, spelling, safe zones, black frames,
  missing media, limits, music licence, content policy) - ahead of most editors.
- **Find Shorts with a fidelity gate** (meaning first, hook second, no anger optimisation, R17) - ahead of OpusClip,
  whose main complaint is out-of-context clips.
- **Exact Quran verse captions from Tanzil with protection** and the Kanzul Iman line - on par with Quran Caption on
  the captions, ahead on protection and full editing; and GPL where Quran Caption is non-commercial.
- **Nasheed library and muting under recitation** (B14) - unique among general editors.
- **The Watch pass** (render audit) and **Text Behind the Subject / Shorts looks** - on par with CapCut-level Shorts
  features, offline.
- **Clean exports** (no watermark) and **separate Shorts sequences** (X2) - exactly what Meta's and YouTube's
  originality rules prefer.

---

## 4. Things Cutroom must NOT do (risk of demonetisation or harm)

1. **Never mass-produce near-identical videos**: no "make 30 Shorts and post them all today" with one template, one
   nasheed and one hook pattern; no recitation-on-the-same-still-background series without variety and value.
   (Inauthentic content; channel-wide demonetisation.)
2. **Never present someone else's recording as the owner's**: no automatic clipping of other scholars' Bayans or
   famous reciters' recordings downloaded from YouTube, and no "Find Shorts" on such files without a permission
   record and added commentary. (Reused content, Content ID, Meta's unoriginal-content penalty.)
3. **Never hide AI**: if generated or AI-altered realistic media is in the video, the disclosure fields go on.
   Never generate images of prophets, companions or sacred figures; never generate realistic "footage" of real
   events or places presented as real.
4. **Never clone a scholar's voice or face**, and never make an "AI scholar" persona that gives religious rulings.
   (Likeness removal requests; the AI-persona rule; Islamic ethics.)
5. **Never auto-cut or speed up recitation to improve retention**, even when analytics shows a drop there (R07, 27).
6. **No keyword stuffing**: no long tag lists, no unrelated trending tags, no misleading titles or thumbnails;
   no rage or controversy hooks (R17).
7. **No engagement manipulation**: no automatic comments on other people's videos, no sub4sub, no view exchanges,
   no posting the same video to several YouTube channels.
8. **Never post a file with another platform's watermark** to Reels / Facebook.
9. **Never publish a Short over 60 s with uncleared audio** (blocked worldwide if claimed).
10. **Never upload without the owner's approval** (S03, 29) - and now that YouTube defaults to public, always send
    the privacy status explicitly.

---

## 5. Open questions for the owner

1. Are the Bayans you clip **your own recordings**, or also other scholars' talks? If others', do you have their
   permission? (This decides how strict the originality guard should be.) Default: warn, never block.
2. Is your channel **already in the YouTube Partner Program**? If not, and you are close to 4 000 hours or 10 million
   Shorts views, apply before 31 January 2027 (the bar doubles on 1 February 2027).
3. YouTube now lets unverified apps upload **public** videos. Shall Cutroom drop the "private until approved" rule
   for YouTube? Default: yes, with privacy always chosen in the approval (never left to YouTube's default).
4. May Cutroom ask for the extra YouTube permissions (`youtube.force-ssl` for playlists, comments and caption
   tracks; `yt-analytics.readonly` for retention)? Default: ask at the first use of each feature.
5. Automatic dubbing: should your recitation videos have YouTube's English auto-dub **off**? Default: Cutroom
   reminds you to set "Publish manually" for any video with recitation.
6. Thumbnails: are **faces** (yours, a scholar's) acceptable, or should Cutroom default to calligraphy / scenery /
   text-only thumbnails?
7. When only **part of a verse** is recited, should the Kanzul Iman line show the **whole verse's** translation, or
   is a trimmed translation acceptable? (Trimming is a kind of editing of the translation; default: whole verse.)
8. Titles: Urdu script, Roman Urdu, English - which order do you want? Do you want **Hindi (Devanagari)**
   localized titles and captions for Indian viewers? Default: Urdu script + Roman Urdu keyword; English
   localization; no Hindi until you say.
9. Do you post on **WhatsApp Channels / Status**? Default: add a WhatsApp export preset only if yes.
