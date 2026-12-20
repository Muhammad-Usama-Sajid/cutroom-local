# Kanz ul Iman in English - is there a digital text Cutroom may use in captions?

Research date: 14 November 2026. Web research only; no code was changed. This is not legal advice.
Every source below was read on 14 November 2026. The Urdu text is covered in docs/research/KANZUL_IMAN.md (12 Nov).

## Short answer

- There are **at least four English renderings** of Kanz ul Iman. Only one is available as a complete, verse-keyed
  digital file: the translation by **Aqib Farid Qadri** ("The Treasure of Faith", finished in 2000).
- That file is on **Tanzil.net with the id `en.ahmedraza`** (6,236 verses, measured). Tanzil names the translator as
  "Ahmed Raza Khan", but its news page thanks "Aqib Farid (ahlesunnat.biz)" for it, and the wording matches the
  translator's own website. The Al Quran Cloud API lists the same edition id (`en.ahmedraza`).
- **The rights are stricter than for the Urdu text.** The Urdu words are over 100 years old. The English translation
  is a new work from 2000. The translator's site says: "All rights are reserved by US & International Copyrights –
  Aqib Farid alQadri" and "Commercial use is NOT ALLOWED." Tanzil adds its own "non-commercial purposes only".
- A **monetised** YouTube channel is very likely "commercial use". So: **do not put the English Kanz ul Iman in the
  captions of monetised videos without written permission** from the translator.
- Quran.com / Quran Foundation API: **no** Kanz ul Iman in any language (126 translations listed; none by Ahmed Raza
  Khan or by any of his English translators).
- **Recommended path:** ask the translator for written permission (draft in section 5). Until he says yes, English
  caption tracks show **the verse reference only** (for example "Al-Baqarah 2:255"). Cutroom may still download
  `en.ahmedraza` on the owner's PC as a reading aid while editing, marked "needs permission for monetised videos".

## 1. The English renderings that exist

1. **Aqib Farid Qadri** ("Mohammed Aqib Qadri" in the preface). "The Treasure of Faith"; the preface is dated
   "July 2000"; the work was completed in May 2000.
   - Digital, verse-keyed: **yes**. Web pages per sura, a PDF and an HTML zip on ahlesunnat.biz; a text file on Tanzil.
   - Sources: http://www.ahlesunnat.biz/main/preface.htm and https://ahlesunnat.biz/kanz/holyquran/
2. **Professor Shah Faridul Haque**. "The Holy Qur'án (The treasure of faith)"; Wikipedia cites 1988,
   Dar ul 'Ulum Amjadia, Karachi.
   - Wikipedia says the Online Quran Project (al-quran.info) "includes the Qur'an translation by Kanzul Iman
     (Farid ul Haque)". I could **not** confirm this: the al-quran.info home page lists no such translation, and its
     copyright page returned "404 Not Found".
   - Source: https://en.wikipedia.org/wiki/Kanzul_Iman
3. **Professor Hanif Akhtar Fatmi**. Wikipedia: "Other translation was completed by Professor Hanif Akhtar Fatmi."
   No digital text found.
4. **Maktaba-tul-Madina (Dawat-e-Islami)**, translator "Translation Department"; the Alahazrat Network credits
   Mufti Abdul Nabi Hamidi (South Africa). "An English Translation of Kanz ul Iman The Treasure of Faith", PDF,
   1,304 pages, posted 25 March 2019.
   - Digital, verse-keyed: **no**. A PDF of printed pages only; no text file and no API.
   - Sources: https://www.dawateislami.net/bookslibrary/en/english-translation-kanz-ul-iman and
     https://www.alahazratnetwork.org/?p=30934

Wikipedia also says: "Aqib Farid Qadri recently published a third translation." The iPhone app "Kanzul Imaan"
(developer Shakil Mohammed, "© TheSunniWay") says "English Translation of Kanzul Imaan (by Mawlana Aqib Fareed
Qadri)" and links to the ahlesunnat.biz preface (https://apps.apple.com/us/app/kanzul-imaan/id1485347192).

## 2. Tanzil `en.ahmedraza` is Aqib Farid Qadri's text

The evidence:

1. Tanzil's translation list has `en.ahmedraza`, "Ahmed Raza Khan", English (https://tanzil.net/trans/).
2. Tanzil news, 22 July 2010: a new "English translation by Ahmed Raza Khan (from his Urdu translation)". The same
   entry thanks "Aqib Farid", linked to ahlesunnat.biz, for helping provide it (https://tanzil.net/docs/news).
3. Tanzil lists ahlesunnat.biz among the sites its translations came from
   (https://tanzil.net/docs/Translations_Resources).
4. The wording matches. Tanzil 1:1: "Allah - beginning with the name of - the Most Gracious, the Most Merciful."
   ahlesunnat.biz 1:1: "Allah – beginning with the name of – the Most Gracious, the Most Merciful."
   (https://ahlesunnat.biz/kanz/holyquran/surah-al-fatiha/). Verse 1:2 differs a little (Tanzil: "the Lord Of The
   Creation"; the site: "the Lord Of The Worlds (entire creation)"), so Tanzil holds an older revision.

The file itself (downloaded once to measure it; not kept in the repository):

- Address: https://tanzil.net/trans/?transID=en.ahmedraza&type=txt-2
- Verses: 6,236 lines in the form `sura|aya|text`.
- Footer: "Name: Ahmed Raza Khan", "Translator: Ahmed Raza Khan", "Language: English", "ID: en.ahmedraza",
  "Last Update: July 17, 2011", "Source: Tanzil.net".
- SHA-256 of the copy read today: `6295368b5ef5783985856d41672413eab963d1c5255abc20ab829236ea5bb65f`.
  Tanzil may change the file; pin a hash only after a fresh download.
- Changelog: https://tanzil.net/trans/log/en.ahmedraza ("Minor fixes", 1 Aug 2011; "Several fixes", 14 Sep 2010).
- Same edition id by API: https://api.alquran.cloud/v1/edition/language/en lists `en.ahmedraza`, "Ahmed Raza Khan".
  I did not compare all its verses with Tanzil's (this was done for the Urdu text only).

## 3. The terms

- **The translator's site** (the index page of the translation, https://ahlesunnat.biz/kanz/holyquran/):
  "All rights are reserved by US & International Copyrights – Aqib Farid alQadri." and
  "Commercial use is NOT ALLOWED."
- **Tanzil** (https://tanzil.net/trans/): "The translations provided at this page are for non-commercial purposes
  only. If used otherwise, you need to obtain necessary permission from the translator or the publisher."
- **Al Quran Cloud** (https://alquran.cloud/terms-and-conditions, read 12 Nov, see KANZUL_IMAN.md): "Translations
  are contributed by their rights-holders or sourced from public-domain editions." "If you republish a translation,
  please attribute the translator by name."
- **Dawat-e-Islami PDF page**: only "©Copyright 2026 by I.T. Department of Dawat-e-Islami." No terms for the download.

Why this is different from the Urdu Kanzul Iman:

- The Urdu translator died in 1921, so the Urdu words are very likely public domain (KANZUL_IMAN.md, section 1).
  Only Tanzil's site condition remains.
- The English translator made a **new work in 2000**. It has its own copyright, and the holder has said in writing
  that commercial use is not allowed.

Is a monetised YouTube video "commercial use"? None of these sources defines it. The Free Music Archive licence guide
(which explains the Creative Commons licences) says: "A commercial use is one primarily intended for commercial
advantage or monetary compensation." (https://freemusicarchive.org/License_Guide). A monetised channel earns money
from each video, so the safe reading is: **yes, it is commercial**. A channel with no ads and no paid features is
closer to non-commercial, but Cutroom cannot know that for sure; the owner decides per channel.

## 4. Could Cutroom download it on the owner's PC?

- **Technically yes**, exactly like the Urdu file: one download from the address in section 2; check the verse count
  (6,236) and the line format; keep it in the user data folder, never in the repository or the installer.
- **Use in monetised captions: no, not without permission.** Tanzil allows the download for non-commercial use; the
  problem is the use in a monetised video, which the rights holder forbids.
- What Cutroom can do meanwhile: show the English text in the editor as a reading aid for the owner, and warn at
  export / publish when English Kanz ul Iman lines are in a project for a monetised channel and no permission is
  recorded.

## 5. Who to ask

- **Aqib Farid Qadri** (the rights holder). The site https://ahlesunnat.biz has **no contact address or form** (its
  social links point to "#"); the preface page gives none either. He is the right person, but I found no channel.
- **TheSunniWay / Shakil Mohammed**, the developer of the app that uses this translation: http://thesunniway.com
  (from the App Store page). May be able to pass the request on.
- **Tanzil Project**: contact page https://tanzil.net/docs/contact (not opened today). Can say where its copy came
  from; cannot grant the translator's rights.
- **Dawat-e-Islami**, for their own English translation instead: support@dawateislami.net, +92 21-34921391-93,
  Global Madani Markaz, Faizan-e-Madina, Karachi. Their text is a PDF only; they would need to supply a verse-keyed
  file.

A short request the owner can send (he adds his name and channel):

> Assalamu alaikum. I make Islamic videos (Bayan and Quran recitation) on YouTube. The channel is monetised.
> I would like to show your English translation of Kanz ul Iman ("The Treasure of Faith") as captions under the
> verses in my videos, word for word, with your name and the verse number. May I do this? If yes, please tell me
> the credit line you want. JazakAllah khair.

Keep the answer (email or letter) in the project records; Cutroom stores "permission recorded: yes, date, from whom".

## 6. Recommendation

1. **Default now (the fallback):** English caption tracks show the **verse reference only**, for example
   "(Surah Al-Baqarah 2:255)". No English Quran translation text goes into monetised videos. This keeps the owner's
   rule "never machine-translate a verse" and needs no permission.
2. **Ask** Aqib Farid Qadri for permission (section 5). If he agrees, use the Tanzil `en.ahmedraza` file downloaded on
   the owner's PC, with the credit line he asks for. Check the verses used against his current website, because
   Tanzil's copy is the 2011 revision.
3. **If there is no answer:** ask Dawat-e-Islami for a verse-keyed file of their English translation, with permission.
4. **Do not** put another English translation in its place (for example Saheeh International through the Quran
   Foundation API) without the owner's clear approval: it is not Kanz ul Iman, and the owner chose Kanz ul Iman.

## What I could not verify

- Whether Faridul Haque's translation is really on al-quran.info, and under what terms (the pages could not be read).
- A working contact for Aqib Farid Qadri.
- Whether every verse of Al Quran Cloud's `en.ahmedraza` matches Tanzil's (only the edition entry was checked).
- Whether the translator treats a monetised YouTube channel as "commercial"; only he can say.
