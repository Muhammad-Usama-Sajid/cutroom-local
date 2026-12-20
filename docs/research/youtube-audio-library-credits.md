# Music credits - YouTube Audio Library, Pixabay, Free Music Archive, ccMixter

Research date: 14 November 2026. Web research only; no code was changed. Every source was read on 14 November 2026.
This answers OWNER_REQUESTS 94 ("for some sounds we need to attribute the author, so we need to check that and add
it to our description"). docs/research/NASHEED_SOURCES.md (13 Nov) covers which sources are allowed at all; this
report covers only **credits**.

## Short answer

- The YouTube Audio Library marks each track's licence in a **"License type"** column. Tracks under the standard
  "YouTube Audio Library license" need **no credit**. Tracks under **Creative Commons** show a CC icon; clicking it
  opens a pop-up with ready attribution text and a **Copy** button. That text must go into the video's description.
- I found **no public API and no export list** for the Audio Library, and **no source that says what the downloaded
  MP3's file name or tags contain**. So Cutroom cannot recognise an Audio Library file for sure from the file alone.
- **Best method for Cutroom:**
  (a) at import, ask once "Where is this sound from?" (YouTube Audio Library / Pixabay / Free Music Archive /
  ccMixter / my own / other); for the Audio Library, ask "Attribution required?" and, if yes, let the owner **paste the
  text from YouTube's Copy button**; remember the answer by the file's SHA-256 so the question is never asked twice;
  (b) store the pasted text **word for word** with the sound (title, artist, licence, date);
  (c) Publishing adds every stored credit to the description, and the publish check **blocks** a CC-BY sound with no
  credit text (a warning is not enough: the licence requires it).
- Pixabay needs no credit. Free Music Archive and ccMixter: per track; CC BY needs title, author, source and licence;
  **NC licences are not allowed on a monetised channel**; **ND licences cannot be put in a video at all**.

## 1. YouTube Audio Library

Source: YouTube Help, "Use music and sound effects from the Audio Library",
https://support.google.com/youtube/answer/3376882?hl=en

What the page says (quoted):

- "If you're using a track with a Creative Commons license, you must credit the artist in your video's description."
- To find them: use the filter bar and choose "Attribution required". Tracks that need no credit: "Attribution not
  required".
- The "License type" column shows a Creative Commons icon for these tracks; clicking it opens a pop-up window with
  the attribution text. "In the pop-up window, click Copy to copy the attribution text." "You can now paste this info
  in your video's description."
- Audio Library music also gets a "Music in this Video" section on the watch page, but "the attribution info is still
  required in your video's description."
- Download: hover over the track's date and click DOWNLOAD; the file is an MP3.
- Music filters: track title, genre, mood, artist name, attribution, duration.

The exact credit text: I could not open the Audio Library (it needs a signed-in YouTube Studio). A search summary
of a Fast Company article (https://www.fastcompany.com/90804862/free-music-for-youtube-videos; the page itself
returned 403) gives this example: "Merry Go – Silent Film Light by Kevin MacLeod is licensed under a Creative Commons
Attribution 4.0 license." followed by the licence URL and the source link. vidIQ
(https://vidiq.com/blog/post/royalty-free-music-youtube-audio-library/, updated 16 Feb 2026) names the licence
values "YouTube Audio Library License" and "Creative Commons - Attribution (CC BY 4.0)". So the text is about
three lines: `<Title> by <Artist> is licensed under a Creative Commons Attribution 4.0 license.` /
licence URL / artist link.
**Cutroom must not rebuild this text; it keeps what the owner copies.**

File names and tags: **not verified.** No source says whether the MP3 carries title, artist or licence in its ID3
tags or file name. To settle it: the owner downloads one "Attribution required" track and one "Attribution not
required" track, and Cutroom reads them with `ffprobe -show_format` (tags) and looks at the names.

API / export: none found. The YouTube Data API (https://developers.google.com/youtube/v3) has no Audio Library
resource; ytmusicapi and similar tools are for YouTube Music, unofficial, and out of scope.

Use outside YouTube: the Help page promises nothing. vidIQ says standard-licence tracks may be used on any platform,
but that is a blog, not YouTube; NASHEED_SOURCES.md quotes YouTube: "YouTube can't give legal guidance, including
guidance on issues with music that can occur off the platform." Treat Audio Library music as **YouTube only**.

## 2. The licence rule behind the credit (CC BY 4.0)

Creative Commons Attribution 4.0, legal code (https://creativecommons.org/licenses/by/4.0/legalcode.en):

- Section 3(a)(1): keep the creator's name, a copyright notice, a notice that refers to the licence, the disclaimer
  notice and "a URI or hyperlink to the Licensed Material to the extent reasonably practicable" (when the licensor
  supplied them); "indicate if You modified the Licensed Material"; and "indicate the Licensed Material is licensed
  under this Public License", with the licence text or a link to it.
- Section 3(a)(2): this may be done "in any reasonable manner based on the medium, means, and context".
- Section 1(a): for a "musical work, performance, or sound recording", "Adapted Material is always produced where the
  Licensed Material is synched in timed relation with a moving image." So music in a video counts as **modified**.
  My reading (not legal advice): the credit should also say the music was edited, for example a last line
  "Music trimmed and mixed for this video."

Creative Commons' own advice (https://wiki.creativecommons.org/wiki/Best_practices_for_attribution): give Title,
Author, Source, License ("TASL"); for background music in a video, "include attribution both in the description box
and in the podcast recording or the video recording itself".

## 3. Other free music and nasheed sources

### Pixabay Music

- Credit: **not required**. Licence summary (https://pixabay.com/service/license-summary/): "Use Content without
  having to attribute the author"; credit is "always appreciated". FAQ (https://pixabay.com/service/faq/):
  "Attribution or revenue sharing isn't required"; suggested form "by [Contributor] via [Pixabay]".
- Proof of licence: "License certificates are available for tracks registered with YouTube's Content ID." For other
  tracks keep "the download link, file name, and the Pixabay Content License summary".
- Content ID: "some contributors or their distributors may choose to register their tracks with Content ID"; a claim
  "May affect monetisation, visibility, or regional availability."
- Cutroom: store the track page URL and the contributor; add the optional credit line if the owner wants it; keep
  the certificate file when there is one. Automatic downloading is forbidden by Pixabay's terms (NASHEED_SOURCES.md).

### Free Music Archive

Licence guide: https://freemusicarchive.org/License_Guide

- Credit: "A proper attribution not only includes the name of the song, and the name of the artist" but "where it
  was retrieved from and the licence information for others to find." Its example has four lines: Title, Author,
  Source, Licence, each with a link.
- Commercial use: CC BY, CC BY-SA, CC BY-ND and CC0: "You can use it for commercial purposes". CC BY-NC,
  CC BY-NC-SA, CC BY-NC-ND: "You cannot use it for commercial purposes." "A commercial use is one primarily intended
  for commercial advantage or monetary compensation."
- Video: for CC BY-ND and CC BY-NC-ND, "You cannot put this song in a video or other derivative work."
- So on a **monetised** channel only **CC BY, CC BY-SA and CC0** tracks are usable; CC BY-SA may also require the
  video to carry the same licence (share-alike), so prefer CC BY or CC0.
- The licence is shown "on the song page of the FMA artist".

### ccMixter

Page: https://ccmixter.org/how-to-attribute-ccmixter-tracks

- Where: "Be sure to give credit in the video or app or game itself", and a link "in the YouTube description field or
  on the webpage where you embed your video".
- Sample text (three lines): "Music "cafe connection" by morgantj featuring Morusque" /
  "Available at ccMixter.org http://ccmixter.org/files/morgantj/18947" /
  "Under CC BY license http://creativecommons.org/licenses/by/3.0/"
- Licences: CC BY "Allows Commercial Use"; CC BY NC "Noncomercial Use Only" (spelling as on the page). So only CC BY
  tracks for a monetised channel.
- Caution (secondary source, https://www.osnews.com/story/20575/guide-to-creative-commons-media-for-videographers/):
  some remixes contain samples of commercial songs, which the CC licence of the remix cannot clear.

## 4. Design for Cutroom (a, b, c)

### (a) Recognise where a sound came from

1. **Ask once at import** for any audio file that is not the owner's own recording: a small chooser "Where is this
   sound from?" with the sources above. Default "Not sure" (the publish check then warns).
2. **Remember by content**: key the answer by the file's SHA-256 (not its name), in a small credits register in the
   user data folder, so the same track imported again in another project is known at once.
3. **Hints only, never proof**: if the file's tags or name look like an Audio Library download (to be confirmed with a
   real file, section 1), preselect "YouTube Audio Library". The owner still confirms.
4. **Paste to recognise**: if the owner pastes text containing "is licensed under a Creative Commons Attribution",
   set the licence to CC BY and read the title and artist from "<Title> by <Artist>" for display only.

### (b) Keep the required credit text

Store per sound: source, licence ("YouTube Audio Library license", "CC BY 4.0", "Pixabay Content License", "CC0" ...),
title, artist, source URL, the **credit text exactly as pasted**, date recorded, and the file's SHA-256. Asset Hub
already keeps credits for its sounds; reuse that record shape so one Publishing path serves both.

### (c) Add it to the YouTube description at upload

1. Publishing collects every sound **used on the exported timeline** (not every imported file) and appends a
   "Music" block to the description: each credit text word for word, one blank line between them, and for CC BY
   sounds the line "Music trimmed and mixed for this video." (section 2).
2. Publish check: a used sound marked "attribution required" with **no credit text** blocks the upload with a plain
   message ("This sound needs a credit line. Paste it from YouTube Audio Library."). An "NC" or "ND" licence on a
   monetised channel blocks it too. "Not sure" gives a warning.
3. Audio Library sounds on a non-YouTube publish target (TikTok, Instagram, Facebook): warning "YouTube Audio Library
   music is only known to be safe on YouTube."
4. Optional, following Creative Commons' advice: an end-card line "Music: <Title> by <Artist>" for CC BY tracks.

## What I could not verify

- The exact Audio Library attribution text (needs a signed-in YouTube Studio); only a search summary was seen.
- Whether downloaded Audio Library MP3s carry title, artist or licence in their tags or file name.
- Whether any official API or export of the Audio Library exists (none found).
- The ccMixter per-track "how to credit" link mentioned in a search summary (not seen on the page I read).
