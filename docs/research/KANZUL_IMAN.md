# Kanzul Iman - a verse-by-verse Urdu text that Cutroom Local may ship or fetch

Research date: 12 November 2026. Read-only web research. This is not legal advice.

How to read the quotes: text in "quotation marks" is copied from the page named beside it. Where a page was read through the fetch tool's page reader (not as raw text), the line says "(page reader)".

## Short answer

- The words of Kanzul Iman are very likely free of copyright: the translator died in 1921. The rights that remain belong to each **digital edition** and to each **website's terms**.
- Only one reputable source offers the full Urdu text as a file keyed by sura and verse: **Tanzil.net**, file id `ur.kanzuliman`. The Al Quran Cloud API serves the same text (I compared all 6,236 verses: no difference).
- Tanzil says its translation files are "for non-commercial purposes only". So Cutroom should **not put the file inside the GPL repository or installer**. It can **download it when the user asks**, or let the owner **import a copy**.
- Quran.com, the Quran Foundation API, QuranEnc, Tarteel QUL and the big GitHub dataset (fawazahmed0/quran-api) do **not** have Kanzul Iman in Urdu.
- Tanzil's Arabic text **can** be shipped with a GPL app, unchanged, with its notice and a link to tanzil.net.
- One copy of the Tanzil file is saved beside this report and measured: 6,236 verses, 114 suras, every sura has the right count.

## 1. Copyright of the translation text itself

| Fact | Source |
|---|---|
| Translator: Ahmed Raza Khan Barelvi, born 14 June 1856, died 28 October 1921 in Bareilly (page reader) | https://en.wikipedia.org/wiki/Ahmed_Raza_Khan_Barelvi |
| Kanzul Iman: the same article gives 1911 in its lead and "1910 Urdu paraphrase translation" in its body; the Kanzul Iman article is in the category "1911 books" (page reader) | https://en.wikipedia.org/wiki/Kanzul_Iman |
| Pakistan: "Copyright in a literary, dramatic, musical or artistic work published within the lifetime of the author subsists until 50 years from the beginning of the calendar year next following the year in which the author dies (p.m.a.; s. 18)." | https://en.wikipedia.org/wiki/Copyright_law_of_Pakistan (a summary of the Copyright Ordinance, 1962) |
| India: "lifetime of the author + sixty years ... from the beginning of the calendar year next following the year in which the author dies." | https://en.wikipedia.org/wiki/Copyright_law_of_India (a summary of the Copyright Act, 1957) |
| United States: works first published outside the U.S. "Before 1931" - "In the public domain (But see first special case below)". Chart dated 1 January 2026 (page reader) | https://guides.library.cornell.edu/copyright/publicdomain |

What this means, in plain words:

- Pakistan: 1921 + 50 years. The term ended at the end of 1971.
- India: 1921 + 60 years. The term ended at the end of 1981.
- United States: published before 1931, so in the public domain.
- So the **words of the translation** are very likely public domain in the countries that matter here. I am not a lawyer and this is not legal advice.

Rights that can still exist, and that this report keeps separate from the text:

1. **A website's terms of use.** A site can attach conditions to the file it gives you (Tanzil does: non-commercial only). That is a condition of that site's copy, not a copyright in the old text.
2. **A publisher's printed edition.** Pakistani law gives publishers a right "relating to the typographical arrangement of their editions (s. 28; term: 25 years)" (https://en.wikipedia.org/wiki/Copyright_law_of_Pakistan). This matters for scans and PDFs of a printed page, not for plain typed text.
3. **Things added later**: commentary printed with the translation, notes, a new typed edition with corrections, a database as a whole. These have their own authors and dates. They are outside this report.
4. **A different translation with a similar name.** "Kanzul Irfan" is a modern translation shown on the Dawat-e-Islami site. It is not Kanzul Iman. See trap 1 in section 5.

## 2. Every digital source I could verify

Meaning of the last column: **(a)** may be redistributed inside a GPL-3.0 repository and installer; **(b)** only download on request by the user's own app; **(c)** neither.

| Source | Has Kanzul Iman in Urdu? | Complete and verse-keyed? | Script and format | Result |
|---|---|---|---|---|
| Tanzil.net | Yes, id `ur.kanzuliman` | Yes, 6,236 (measured) | Urdu in Arabic script, Unicode UTF-8; Text, Text with aya numbers, XML, SQL | **(b)** - non-commercial terms |
| Al Quran Cloud API | Yes, edition `ur.kanzuliman` | Yes, 6,236 (measured, identical to Tanzil) | Same text, JSON | **(b)** - no clear redistribution licence |
| Quran.com / Quran Foundation API | **No** | - | - | **(c)** and not needed |
| QuranEnc | **No** (Urdu is Junagarhi only) | - | - | not a source |
| Tarteel QUL | **No** | - | - | not a source |
| Dawat-e-Islami website | Yes, to read online | Yes on screen, but numbered differently in sura 1 | Unicode Urdu in web pages; no file, no API | **(c)** without written permission |
| alahazrat.net | Yes, to read online | On screen only | Web reader; no file | **(c)** |
| GitHub: fawazahmed0/quran-api | **No** | - | - | not a source |
| GitHub / CTAN: quran-ur | Yes (copied from Tanzil) | Yes, but as LaTeX macro files | Unicode inside `.def` files | **(c)** - licence claim not reliable for the text |
| Small GitHub repositories named "Kanzul Iman" | Some | Unknown | Unknown | **(c)** - no licence file |
| Wikisource (Urdu and English) | **No** | - | - | not a source |

### 2.1 Tanzil.net - the main source

- Translations page: https://tanzil.net/trans/
- The row for this translation (read from the page's HTML): language "Urdu", name "احمد رضا خان", translator "Ahmed Raza Khan", download link `/trans/ur.kanzuliman`, changelog https://tanzil.net/trans/log/ur.kanzuliman
- There are eight Urdu translations on Tanzil: `ur.maududi`, `ur.kanzuliman`, `ur.ahmedali`, `ur.jalandhry`, `ur.qadri`, `ur.jawadi`, `ur.junagarhi`, `ur.najafi`.
- Formats offered (from the page): "Text", "Text (with aya numbers)", "XML", "SQL (MySql dump)". "All translations below are provided in UTF-8 encoding."
- Download addresses (the page's own script builds them): `https://tanzil.net/trans/?transID=ur.kanzuliman&type=txt-2` (text with aya numbers). The other types are `txt`, `xml` and `sql` in place of `txt-2`. I tested only `txt-2`.
- Last change by Tanzil: "Last Update: March 17, 2011" (changelog page and the file's footer).

Tanzil's terms for translations, word for word (https://tanzil.net/trans/, heading "Terms of Use"):

> "The translations provided at this page are for non-commercial purposes only. If used otherwise, you need to obtain necessary permission from the translator or the publisher."
>
> "If you are using more than three of the following translations in a website or application, we require you to put a link back to this page to make sure that subsequent users have access to the latest updates."
>
> "Redistributing the following list in another website is not allowed, unless direct permission is granted by the Tanzil Project."

Tanzil's disclaimer on the same page:

> "We have tried to provide a set of mostly acceptable quran translations here, but we cannot guarantee their authenticity and/or accuracy. Please use them at your own discretion."

Tanzil's FAQ (https://tanzil.net/docs/faq):

> "Can I download Quran translations from Tanzil? Yes. All Quran translations available in tanzil are provided for download in various formats at our Translations Repository."
>
> "I want to develop a Quranic website/application. Can I use your resources? Sure. We have provided all resources used in Tanzil in our resources page. They are available for non-commercial purposes."

Where Tanzil got its translations: a list of sites at https://tanzil.net/docs/Translations_Resources ("Quran translations available on Tanzil are originally collected from various resources"). The list includes "ahlesunnat.biz". The page does not say which site each translation came from.

What the terms allow:

- **(a) Ship inside the GPL repository or installer: no.** The file comes with "non-commercial purposes only". The GPL lets anyone sell or re-bundle Cutroom. A file that forbids commercial use cannot travel safely inside it. Tanzil could give written permission; see section 7.
- **(b) Download by the user's own app when he asks: yes, for non-commercial purposes.** Tanzil invites downloads and says app developers may use its resources "for non-commercial purposes". Its `robots.txt` allows everything except `/res/` (https://tanzil.net/robots.txt).
- **Unclear point the owner must decide:** the owner's videos may be monetised. Tanzil's sentence says that for other than non-commercial use "you need to obtain necessary permission from the translator or the publisher". The translator died in 1921 and the text is very likely public domain, so there may be nobody whose permission is needed for the words. But Tanzil's sentence is still a condition on **its file**. This is not settled by anything I could read.

### 2.2 Al Quran Cloud (Islamic Network) - same text through an API

- Edition list: https://api.alquran.cloud/v1/edition/language/ur shows `{"identifier": "ur.kanzuliman", "name": "احمد رضا خان", "englishName": "Ahmed Raza Khan", "format": "text", "type": "translation"}`.
- Whole text in one call: https://api.alquran.cloud/v1/quran/ur.kanzuliman (JSON, about 1.4 million characters). One verse: https://api.alquran.cloud/v1/ayah/1:1/ur.kanzuliman
- I compared all 6,236 verses with the Tanzil file in memory: **0 verses differ**. Nothing from this API was saved.
- Terms (https://alquran.cloud/terms-and-conditions, "Last updated: 14 June 2026"):

> "The Quran text and audio provided has been originally retrieved from GlobalQuran.com."
>
> "The API is free and key-less. To keep it that way for everyone, there is a soft rate limit applied on a per second bases per IP address."
>
> "Translations are contributed by their rights-holders or sourced from public-domain editions. Each is delivered with its edition identifier intact. If you republish a translation, please attribute the translator by name."

- Result: **(b)**. It is made for apps to call, without a key. It gives no clear licence to redistribute the translation file, and the text is the Tanzil text, so treat it like Tanzil's. Its website `robots.txt` (https://alquran.cloud/robots.txt) disallows `/api/` on the website host; the API host `api.alquran.cloud` has no robots file (HTTP 404).

### 2.3 Quran.com and the Quran Foundation API - no Kanzul Iman

- Public list: https://api.quran.com/api/v4/resources/translations returned 126 translations. Eight are Urdu: id 234 "Fatah Muhammad Jalandhari", 54 "Maulana Muhammad Junagarhi", 156 "Fe Zilal al-Qur'an", 151 "Shaykh al-Hind Mahmud al-Hasan(with Tafsir E Usmani)", 158 "Bayan-ul-Quran", 97 "Tafheem e Qur'an - Syed Abu Ali Maududi", 831 "Abul Ala Maududi(Roman Urdu)", 819 "Maulana Wahiduddin Khan". **None is by Ahmed Raza Khan.** I also searched all 126 entries for "raza", "rida", "kanz" and "barelv": no match.
- So there is no translation resource id for Kanzul Iman.
- The terms would not allow shipping anyway (https://api-docs.quran.foundation/legal/developer-terms/, "Last updated: 2026-10-11"):

> "QF Content is not sold, sublicensed, or redistributed, except as expressly permitted below."
>
> "Cache or store QF Content longer than 1 week unless it is obtained and maintained through the Content Sync APIs ..." (this is in the list of things a developer "must NOT" do)
>
> "The Content Sync storage exception does not itself authorize distributing a prepackaged database or build-time bundle of QF Content."

- One sentence there is useful to know for video captions in general: "Social-media videos are not redistribution. Incorporating QF Content into a social-media video is an end-user use, not redistribution, provided that the Developer credits Quran Foundation in a reasonably accessible place, such as in the video itself or its caption, description, or credits."
- The newer content API needs a developer account and OAuth credentials. I did not create one.

### 2.4 QuranEnc and Tarteel QUL - no Kanzul Iman

- QuranEnc: https://quranenc.com/api/v1/translations/list lists 76 translations. The only Urdu one is `urdu_junagarhi`, "Urdu Translation - Muhammad Junagarhi".
- Tarteel "Quranic Universal Library": https://qul.tarteel.ai/resources/translation lists nine Urdu resources (Maududi, Wahiduddin Khan, Fi Zilal, Bayan-ul-Quran, Jalandhari, Junagarhi, Tafheem, Mahmud al-Hasan, word by word). No Kanzul Iman (page reader).

### 2.5 Dawat-e-Islami - the official publisher's online reader

- Reader: https://www.dawateislami.net/quran/ . Example page: https://www.dawateislami.net/quran/surah-al-fatihah/translation-2
- The Urdu text is real Unicode text in the page, not images.
- There is no file download and no API for the text. The site offers PDFs and its own apps.
- Footer on every page I read: "Copyright © 2026 by I.T Department of Dawat-e-Islami."
- I found no terms-of-use page and no permission statement. Links for terms, privacy or licence do not appear in the pages I read.
- Its `robots.txt` (https://www.dawateislami.net/robots.txt) allows crawlers. That is permission to read pages, not a licence to copy the text into an app.
- Result: **(c)** unless Dawat-e-Islami gives written permission. I read only the pages needed to compare sura 1 and sura 114. I did not copy the text.

### 2.6 alahazrat.net

- Reader: https://alahazrat.net/al-quran/kanzul-iman-noor-ul-irfan/ ("Al Quran Kanzul Iman Noor ul Irfan", browse by para or sura).
- The page loads a WordPress plug-in from a folder named `quran-tanzil-dot-net`, which suggests it shows Tanzil's data. I did not confirm this.
- Footer: "Copyright © 1999-2026 All Rights Reserved." No terms page, no download.
- Result: **(c)**.

### 2.7 GitHub and other datasets

| Repository | Licence file | Stars / last push | Kanzul Iman in Urdu? | Where its text came from |
|---|---|---|---|---|
| https://github.com/fawazahmed0/quran-api | `LICENSE` - The Unlicense | 1,214 / 20 Oct 2026 | **No.** 492 editions, 13 Urdu, none by Ahmed Raza Khan | Each edition names its source in `editions.json`; many say "http://tanzil.net" |
| https://github.com/Quran-Bundle/quran-ur (was `javadr/quran-ur`; CTAN package `quran-ur`, version 0.23, 31 March 2025; part of TeX Live and MiKTeX) | No licence file found by GitHub; README says "LaTeX Project Public License, version 1.3c or higher" | 1 / 2 Nov 2026 | Yes, option `kanzuliman` | Its manual says: "including all Urdu translations of the Holy Quran provided by tanzil.net" |
| https://github.com/risan/quran-json | CC-BY-SA-4.0 | 626 / 1 Oct 2026 | Not found by search; I did not open every file | - |
| https://github.com/umerqureshi409/AL-QURAN-KANZUL-IMAN and other small repositories found by searching GitHub for "kanzul iman" (11 results) and "kanzuliman" (7 results) | None | 0 to 2 stars | Some | Not stated |

- `quran-ur` is the only well-known redistribution I found. It is a LaTeX package: the text sits inside macro files such as `tex/qurantext-urii.translation.def`, not in a clean data file. Its LPPL notice is the packager's licence for his package. It does not show that Tanzil or anyone else allowed the translations to be relicensed. Do not rely on it. Also note the FSF says of LPPL 1.3a: "It is still incompatible with the GPL" (https://www.gnu.org/licenses/license-list.html#LPPL-1.3a).
- A repository with no licence file gives no permission at all. The small "Kanzul Iman" repositories are in that position.
- Wikisource: searching https://ur.wikisource.org and https://en.wikisource.org for the title gave 0 results.
- A web search for a Hugging Face or Kaggle dataset found nothing that is clearly Kanzul Iman in Urdu. That search was not complete.

## 3. The Arabic text from Tanzil - can a GPL app ship it?

The notice that Tanzil puts in every copy (https://tanzil.net/docs/text_license):

> "Tanzil Quran Text
> Copyright (C) 2007-2021 Tanzil Project
> License: Creative Commons Attribution 3.0
>
> This copy of the Quran text is carefully produced, highly verified and continuously monitored by a group of specialists in Tanzil Project.
>
> TERMS OF USE:
>
> - Permission is granted to copy and distribute verbatim copies of this text, but CHANGING IT IS NOT ALLOWED.
>
> - This Quran text can be used in any website or application, provided that its source (Tanzil Project) is clearly indicated, and a link is made to tanzil.net to enable users to keep track of changes.
>
> - This copyright notice shall be included in all verbatim copies of the text, and shall be reproduced appropriately in all files derived from or containing substantial portion of this text.
>
> Please check updates at: http://tanzil.net/updates/"

The download page says the same in short (https://tanzil.net/download/): "Permission is granted to copy and distribute verbatim copies of the Quran text provided here, but changing the text is not allowed. The text can be used in any website or application, provided that its source (Tanzil Project) is clearly indicated, and a link is made to tanzil.net to enable users to keep track of changes." It also says: "The latest release of the text (Version 1.1) is published in February 2021."

Text types offered there: "Simple", "Simple (Plain)", "Simple (Minimal)", "Simple (Clean)", "Uthmani", "Uthmani (Minimal)", each as Text, Text (with aya numbers), XML or SQL, with options for pause marks, sajdah signs and rub-el-hizb signs.

**Answer: yes, a GPL app can ship this file, unchanged, with the notice.**

- There is no "non-commercial" condition on the Arabic text. Copying and distributing verbatim copies is allowed, and use "in any website or application" is allowed.
- The GPL does not spread to a separate data file that is only shipped beside the program. GPL-3.0, section 5 (https://www.gnu.org/licenses/gpl-3.0.txt): "A compilation of a covered work with other separate and independent works, which are not by their nature extensions of the covered work, and which are not combined with it such as to form a larger program, in or on a volume of a storage or distribution medium, is called an "aggregate" if the compilation and its resulting copyright are not used to limit the access or legal rights of the compilation's users beyond what the individual works permit. Inclusion of a covered work in an aggregate does not cause this License to apply to the other parts of the aggregate."
- The FSF says the same in its FAQ (https://www.gnu.org/licenses/gpl-faq.html#MereAggregation): "The GPL permits you to create and distribute an aggregate, even when the licenses of the other software are nonfree or GPL-incompatible."

What Cutroom must do to stay inside Tanzil's terms:

1. Ship the file exactly as downloaded, byte for byte, with Tanzil's notice block inside it. Record its SHA-256 and test it in the build.
2. Never change the text in the file: no removing marks, no "normalising", no joining or splitting verses. If a plainer text is wanted, download that type from Tanzil ("Simple (Clean)" for example) instead of editing the Uthmani one.
3. Show the source clearly in the app (About and the Quran caption settings): "Quran text: Tanzil Project", with a link to https://tanzil.net.
4. Keep the file out of the GPL-licensed code. Say in the repository's licence notes that this one file is **not** under the GPL and carries Tanzil's own terms. Do not put a GPL header on it.
5. The notice names "Creative Commons Attribution 3.0" and also forbids changes. These two do not fully agree. Follow the stricter one: no changes.

One limit to know: a file that may not be changed is not "free" in the strict free-software sense. This does not stop Cutroom from shipping it. It only means the Arabic text is a separately licensed data file, not part of the GPL work.

## 4. The file downloaded for this report

Tanzil's terms clearly allow downloading a copy, so one file was downloaded.

| Item | Value |
|---|---|
| Exact URL | `https://tanzil.net/trans/?transID=ur.kanzuliman&type=txt-2` |
| Saved as | `C:\Users\User\AppData\Local\Temp\claude\63ecf7c064beb1c5\85a45686-b019-4bd9-89d5-77b7bab20b00\scratchpad\research\tanzil-ur.kanzuliman\ur.kanzuliman.txt` |
| Date | 12 November 2026 |
| Size | 1,235,214 bytes |
| SHA-256 | `b946a4072c9dd2ca2e302283b78b8c3e47a7ff98a90c8da6ff663a33703af801` |
| Encoding | UTF-8, no byte-order mark, LF line ends |
| Line format | Three fields on each line, separated by a vertical bar: sura number, verse number, text. Example below the table. |
| **Verse lines measured** | **6,236** |
| Suras | 114. Every sura has the standard verse count (7, 286, 200, 176 ... 6). Numbering is continuous. No empty verse. |
| Other lines | 2 blank lines, then an 11-line comment footer (6,249 lines in all) |
| Script | Urdu in Arabic script, Unicode. No Latin letters in any verse. Only 822 vowel or small marks in the whole file. |

The first line of the file, as an example of the format:

```
1|1|اللہ کے نام سے شروع جو بہت مہربان رحمت والا
```

Spot check:

- Sura 1, verse 1: `اللہ کے نام سے شروع جو بہت مہربان رحمت والا`
- Sura 114, verse 6 (the last verse): `جن اور آدمی`

The footer inside the file:

```
#  Quran Translation
#  Name: احمد رضا خان
#  Translator: Ahmed Raza Khan
#  Language: Urdu
#  ID: ur.kanzuliman
#  Last Update: March 17, 2011
#  Source: Tanzil.net
```

The file contains no licence line. The terms are only on the website.

Cross-checks made:

- Al Quran Cloud's `ur.kanzuliman`: all 6,236 verses are identical to this file.
- Dawat-e-Islami's "Kanz ul Iman" tab, sura 1 and sura 114 (13 verses), ignoring vowel marks and punctuation: 12 verses have the same words. One has a spelling difference: verse 1:4 is `روز جزا کا مالک` in Tanzil and `روزِ جزاء کا مالک` on the Dawat-e-Islami page. This is a small sample. It does not prove the other 6,223 verses.
- Tanzil's changelog shows typing errors were fixed in 2010 and 2011 ("Minor fixes", "Several fixes", "Major spacing and punctuation fixes") and nothing since 17 March 2011. Treat the file as a typed copy that may still hold typing errors, not as a checked print.

## 5. Three traps for Cutroom

1. **Kanzul Irfan is not Kanzul Iman.** On the Dawat-e-Islami reader the default Urdu tab is "Kanz ul Irfan" (address ending `translation-1`). "Kanz ul Iman" is the other tab (`translation-2`). Example: verse one reads `اللہ کے نام سے شروع جو نہایت مہربان ، رحمت والاہے۔` under Kanz ul Irfan and `اللہ کے نام سے شروع جو بہت مہربان رحمت والا۔` under Kanz ul Iman. Any import from that site must check the tab. The app should check the wording of the Basmala in an imported file and refuse the file if it is the Kanz ul Irfan wording.
2. **Sura 1 is numbered in two ways.** Tanzil counts the Basmala as verse 1:1 and has one long verse 1:7. The Dawat-e-Islami reader shows the Basmala as verse 0 and splits the last verse into 6 and 7. Both have seven verses, and the total is 6,236 in both. If the Arabic text and the Urdu text come from different places, sura 1 will not line up. Taking both from Tanzil avoids this: its Arabic and its translations use the same keys.
3. **The Arabic text may not be changed.** See section 3. Any clean-up step in the caption code must work on a display copy in memory and must never write a changed Quran file.

## 6. What I could not verify, and sites that refused

- `commons.wikimedia.org` and `copyright.gov.in` did not resolve on this network (the DNS server refused the names). I used en.wikipedia.org instead. I did not try to get round this.
- No site in this part refused automated reading. All pages above answered normally.
- https://github.com/hablullah/data-quran returned "404 Not Found", so it was not checked.
- The first publication year (1910 or 1911) differs inside Wikipedia. It does not change the result.
- I did not check Tanzil's Kanzul Iman text against a printed copy. Only 13 verses were compared with the Dawat-e-Islami page.
- I did not find where Tanzil got this translation, beyond its general list of sources.
- Dawat-e-Islami: no terms page was found; that is not proof that none exists.
- The Arabic text was not downloaded; the task did not ask for it.

## 7. Recommendation

1. **Best source:** Tanzil.net, file `ur.kanzuliman` (6,236 verses, same verse keys as Tanzil's Arabic text; SHA-256 above), with Tanzil's Uthmani Arabic text shipped unchanged beside the app with its notice.
2. **How Cutroom should use it:** do not ship the Urdu file; add "Download Kanzul Iman from Tanzil.net" (show the terms, verify 6,236 verses and the SHA-256, credit "Source: Tanzil.net" with a link) and "Import my own copy" (same checks); never fall back to another translation.
3. **The owner must decide or supply:** (i) whether to write to Tanzil for permission to bundle the file, (ii) whether Tanzil's 2011 typed text is good enough or he will supply a copy checked against his printed Kanzul Iman, (iii) whether he is content to use a "non-commercial" file in monetised videos on the strength of the 1921 date, or wants written permission first.
