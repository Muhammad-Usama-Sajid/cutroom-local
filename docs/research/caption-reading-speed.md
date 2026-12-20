# Caption reading speed - published numbers and what Cutroom should use

Research date: 14 November 2026. Web research plus one measurement on the repository's Quran text. No code was
changed. Every source below was read on 14 November 2026.

What Cutroom does now (subtitles.py, "Caption timing"): reading speed `READING_CPS` = 17 characters a second for
Latin script, 14 for Devanagari (Hindi), 13 for Arabic script (Urdu, Arabic); shortest caption 833 ms (5/6 s);
longest 7 s; at least 2 frames between captions; the reading time may keep a caption up to 0.6 s after its words.
Vidu's rules (rules_engine.py) use 42 characters a line, 2 lines, and 17 cps as the "too fast" limit.
`reading_ms` counts every character of the text, spaces and marks included.

## Short answer

- The published **maximum** speeds for adults are: Netflix English 20 cps, Netflix Arabic 20 cps, Netflix Hindi
  22 cps, Netflix English subtitle templates and several other languages 17 cps. BBC: 160-180 words a minute
  (about 14-17 cps in English).
  Netflix has **no Urdu guide** that I could find. I found **no subtitle study for Urdu or Nastaliq**.
- Cutroom's numbers are **comfort targets**, used to keep a caption on screen longer. They should stay below the
  published maximums. They do.
- **One real problem:** Quran text in the Uthmani script is **47 % combining marks** (harakat and other signs;
  measured below). Cutroom counts them as characters, so a Quran caption is treated as almost **twice as long** as it
  reads. Count only base letters for Arabic-script text.
- Recommended numbers (details in section 5):

| Script | Comfort target (lengthen) | "Too fast" warning above | Change |
|---|---|---|---|
| Latin (English) | 17 cps | 20 cps | Warning was 17; raise to 20 (Netflix English) |
| Devanagari (Hindi) | 17 cps | 22 cps | Target 14 -> 17 (Netflix Hindi max is 22) |
| Arabic script (Urdu, Arabic, Quran) | 13 cps, counting **base letters only** | 20 cps | Do not count harakat |

- Keep: shortest 833 ms, longest 7 s, 2 frames apart, 2 lines, 42 characters a line for 16:9. For 9:16 Shorts use
  a shorter line (about 32 characters; derived, not published).

## 1. Netflix (the most detailed public rules)

All Netflix pages are on partnerhelp.netflixstudios.com (backlothelp.netflix.com redirects there).

General requirements (https://partnerhelp.netflixstudios.com/hc/en-us/articles/215758617):

- "Minimum duration: 5/6 (five-sixths) of a second per subtitle event (e.g. 20 frames for 24fps)"
- "Maximum duration: 7 seconds per subtitle event"

Subtitle timing guidelines (https://partnerhelp.netflixstudios.com/hc/en-us/articles/360051554394, the page
"Timed Text Style Guide: Subtitle Timing Guidelines"):

- "Subtitles should not be any shorter in duration than 20 frames (or 4/5 sec)." (This page says 20 frames;
  at 24 fps that is 5/6 s, which agrees with the general page.)
- "Subtitles must have a minimum of 2 frames between them."
- In-time "on the first frame of audio or as close to it as possible"; "the out-time should ideally be at least half
  a second past the timecode at which the audio ends."

How speed is counted (https://partnerhelp.netflixstudios.com/hc/en-us/articles/115001352212, the page
"How is reading speed measured? Do punctuation and spaces count?"):

- "Spaces and punctuation are counted by the software towards both the character count and the reading speed limit."

Per language (adult / children; subtitles, not SDH):

| Guide | Adult cps | Children cps | Characters a line | Lines | Article number |
|---|---|---|---|---|---|
| English (USA) | "Up to 20 characters per second" | "Up to 17" | 42 | 2 | 217350977 |
| Arabic | "Up to 20 characters per second" | "Up to 17" | 42 | 2 | 215517947 |
| Hindi | "Up to 22 characters per second" | "Up to 18" | 42 | 2 | 115003196707 |
| Portuguese (Brazil), for comparison | "Up to 17 characters per second" | "Up to 13" | 42 | 2 | 215600497 |
| Subtitle Templates (English templates) | "Up to 17 characters per second" | "Up to 15" | 42 | - | 219375728 |

Each page is https://partnerhelp.netflixstudios.com/hc/en-us/articles/ followed by the article number. SDH
(captions for deaf viewers) is faster: Arabic 23 / 20, Hindi 25 / 20, Portuguese (Brazil) 20 / 17. The Arabic guide
says nothing about how diacritics are counted; the Hindi guide says nothing about vowel signs (matras).

Search found **no Netflix Urdu guide** (searched 14 Nov 2026). Search summaries say several European guides (Danish,
Dutch, Hungarian, Slovak) use 17 / 13 like Portuguese (Brazil); I did not open those pages.

## 2. BBC and EBU

- BBC Subtitle Guidelines (https://www.bbc.co.uk/accessibility/forproducts/guides/subtitles/): the page **could not
  be read** from here (the fetch tool refused the site). Secondary summary
  (https://clevercast.com/bbc-subtitling-guidelines, which links to the BBC page): "The recommended subtitle
  speed is 160-180 words-per-minute (WPM) or 0.33 to 0.375 second per word." "Maximum line length should be 68%
  of the width of a 16:9 video and 90% of the width of a 4:3 video." "A maximum subtitle length of two lines is
  recommended." Treat these as unverified against the BBC text.
- 160-180 words a minute in English is about 14-17 cps (English averages about 5-6 characters per word with the space;
  my own conversion, not a BBC number).
- EBU: I found **no EBU document that sets a cps number**. EBU-TT and EBU STL are file formats, not style rules.

## 3. Studies

- Kruger, Wisniewska and Liao (2022), "Why subtitle speed matters: Evidence from word skipping and rereading",
  Applied Psycholinguistics 43(1), 211-236 (article page on cambridge.org, id A7DB0CBF5910353143738CF9C1721317;
  DOI 10.1017/S0142716421000503, taken from the PDF's file name):
  12, 20 and 28 cps; "comprehension declined as speed increased"; "faster subtitles resulted in more incomplete
  reading of subtitles". A summary of the same group's eye-tracking work (https://ausit.org/?p=6646) reports about
  20 % of words unread at 20 cps and 25 % at 28 cps, and suggests "subtitle speed below 20 cps is preferable for
  documentary videos".
- Szarkowska and Gerber-Morón (2018), "Viewers can keep up with fast subtitles: Evidence from eye movements",
  PLOS ONE 13(6): e0199331 (https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0199331): "74 English,
  Polish and Spanish viewers", 12, 16 and 20 cps; "most viewers could read the subtitles as well as follow the
  images"; for a language they could not understand, they "preferred slower subtitles".
- Trauzettel-Klosinski and Dietz (2012), IReST, Invest Ophthalmol Vis Sci 53(9):5452-61 (PubMed 22661485, abstract
  read through https://eutils.ncbi.nlm.nih.gov): reading **aloud** in 17 languages (Arabic is one of them),
  "184 ± 29 words/min" and "863 ± 234 characters/min" on average, that is about 14 characters a second. I could not
  read the per-language table, so I have **no verified Arabic figure**.
- Arabic script: a review on education-progress.org (https://www.education-progress.org/focus/24-readingspeed) says
  "A notable outlier in silent reading speed is Arabic", and cites Midhwah and Alhawary (2020): fully vowelled text
  is generally read more slowly than unvowelled text.
- Urdu / Nastaliq: I found **no study of subtitle reading speed** and no Nastaliq-versus-Naskh speed study for Urdu.
  A study of 100 fifth-graders in Pakistan uses 110-129 correct words a minute (read aloud) as the "instructional"
  level (https://tehqeeqat.org/downloadpdf/2361, from a search result; not opened).

## 4. A measurement: how much of Quran text is marks

Script run on `resources/quran/quran-uthmani.xml` (the Tanzil Uthmani text Cutroom ships), 14 Nov 2026:

- 634,255 non-space characters; **299,904 are combining marks** (Unicode category M: harakat, sukun, shadda, small
  high letters, Quranic signs); 334,351 are letters and other signs.
- So counting every character makes Quran text **1.90 times longer** than counting base letters.

Cutroom's `reading_ms` uses `len()` of the text, so a Quran caption at "13 cps" really asks for about 6.8 base
letters a second. Recitation is slow, so the 0.6 s linger cap hides most of this today, but any check that says
"too fast" will flag Quran captions wrongly. Urdu text rarely carries marks, so it is barely affected. Devanagari
vowel signs are also category M, but Netflix's Hindi limit (22) already assumes they are counted, so keep counting
them for Hindi.

## 5. Recommendation, with reasons

1. **Count base letters for Arabic script.** In `reading_ms`, for text whose script is "arabic", skip characters
   whose Unicode category starts with "M". Spaces and punctuation still count (Netflix counts them).
   Reason: section 4.
2. **English (Latin): keep the comfort target 17 cps; set the "too fast" warning at 20 cps.** 17 is Netflix's
   English children's limit and its subtitle-template limit, and the top of BBC's range, so it suits viewers who
   read English as a second language (most of the owner's viewers). 20 is Netflix's English adult maximum and the
   point where studies show words being skipped.
3. **Hindi (Devanagari): raise the comfort target from 14 to 17 cps; warn above 22 cps.** Netflix allows 22 for
   adult Hindi, more than its 17 for languages such as Portuguese (Brazil); a likely reason (my inference) is that
   vowel signs are separate characters, so a Hindi word has more characters than its sound suggests. 14 is slower
   than Netflix's limit for Hindi **children** (18), so it holds captions longer than needed.
4. **Urdu and Arabic (Arabic script): keep 13 cps for comfort (base letters only); warn above 20 cps.** Netflix
   Arabic allows 20, but there is no Urdu guide and no Urdu study; Nastaliq at caption size is harder to read than
   Naskh, and reading Arabic script is slower in general (section 3). 13 is also Netflix's children's number for
   Portuguese (Brazil), a safe floor for a mixed audience.
5. **Durations: keep** shortest 833 ms (Netflix 5/6 s), longest 7 s (Netflix), 2 frames apart (Netflix), and the
   0.6 s linger (Netflix: out-time "at least half a second past" the audio, ideally).
6. **Lines: keep** 2 lines and 42 characters a line for 16:9 (Netflix English, Arabic and Hindi all use 42).
   For **9:16 Shorts**, use one or two lines of **at most about 32 characters**. This is derived, not published:
   the BBC's 68 % of a 16:9 frame holds 42 characters, and 90 % of a 1080-pixel-wide vertical frame at the same font
   size holds about 31-32. Shorts usually use a larger font, so fewer characters a line fit; Cutroom's layout should
   still measure the real text width.
7. **For Quran verse captions** timing follows the recitation, not the reading speed: a verse caption stays for the
   whole recited verse (the owner's rule protects recitation). Use the cps only for the warning.

## What I could not verify

- The BBC guideline text itself (page not readable here); its numbers above come from a summary site.
- Any EBU reading-speed number (none found).
- Any Urdu-specific or Nastaliq subtitle reading study (none found).
- The IReST per-language table (Arabic reading speed): only the abstract was readable.
