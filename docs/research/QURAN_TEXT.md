# The Quran text Cutroom Local ships (Tanzil, Uthmani)

Downloaded on 13 November 2026 for the module "Exact Quran verse captions and protection" (plan v2 Phase C;
decisions X3, X4). The licence research is docs/research/KANZUL_IMAN.md, section 3. This is not legal advice.

## Terms, read again on the download day

- Download page https://tanzil.net/download/ (13 November 2026): "Permission is granted to copy and distribute
  verbatim copies of the Quran text provided here, but changing the text is not allowed. The text can be used in any
  website or application, provided that its source (Tanzil Project) is clearly indicated, and a link is made to
  tanzil.net to enable users to keep track of changes." The page also says: "The latest release of the text
  (Version 1.1) is published in February 2021."
- Licence page https://tanzil.net/docs/text_license: the same notice as in the file (below), "License: Creative
  Commons Attribution 3.0", "CHANGING IT IS NOT ALLOWED".
- Result: the text may ship with a GPL-3.0 app as a separate, unchanged data file with its notice and a link. There
  is no "non-commercial" condition on the Arabic text (unlike Tanzil's translations). It is not under the GPL.

## The file

| Item | Value |
|---|---|
| In the repository | `resources/quran/quran-uthmani.xml` (unchanged), `resources/quran/NOTICE.txt` (Tanzil's notice, the link, "not under the GPL"), `resources/quran/.gitattributes` (`* -text`: no line-end conversion, so the checksum holds in every clone) |
| Exact URL | `https://tanzil.net/pub/download/index.php?marks=true&sajdah=true&tatweel=true&quranType=uthmani&outType=xml&agree=true` (the download form's defaults with "Uthmani" and "XML": pause marks, sajdah signs and tatweel below superscript alefs included; rub-el-hizb signs not) |
| Date | 13 November 2026 |
| Size | 1,541,387 bytes |
| SHA-256 | `8c5aeae20363a98f6963720d29fce040ca8b56a8e75f8b564c257fce7f6d0417` (quran_text.TEXT_SHA256; tests/test_quran_text.py checks it) |
| Encoding | UTF-8, no byte-order mark, LF line ends |
| Structure | `<quran><sura index name><aya index text [bismillah]/>...`; the Basmala of suras 2-114 (not 9) is a separate `bismillah` attribute of verse 1, so every verse text is the verse alone |
| Measured | 114 suras, 6,236 verses, every sura with the standard count (7, 286, 200 ... 6); 81,812 space-separated tokens, single spaces only; 112 Basmala attributes |
| Notice inside | `Tanzil Quran Text (Uthmani, Version 1.1)`, `Copyright (C) 2007-2026 Tanzil Project`, `License: Creative Commons Attribution 3.0` (the full block is copied in NOTICE.txt) |

Why the XML and not "Text (with aya numbers)": the text format puts the Basmala at the start of verse 1 of each sura
(`2|1|بِسْمِ ٱللَّهِ ٱلرَّحْمَـٰنِ ٱلرَّحِيمِ الٓمٓ`), so a caption of 2:1 would show words that are not the verse. The
XML keeps them apart. Its SHA-256 for the text format of the same day, for the record:
`6933e133dd56db778c801bf738848454e43648105a151e8d84d86a7cae39ec5f` (not shipped).

## How Cutroom uses it

- quran_text.QuranText refuses the file when its SHA-256 differs, and checks 114 suras and every sura's count on
  each load. Verse texts are returned exactly as the file's attribute values (a test finds each one verbatim in the
  raw file).
- Matching (quran_match.py) folds a copy in memory (no marks, one alef / ya / ha / hamza form, no alef). The file is
  never written.
- Captions show the verified text: a whole verse, or the recited part of it as a run of whole tokens, or a long
  verse in pieces cut at spaces whose joining with single spaces gives the verse back.
- The credit "Quran text: Tanzil Project (https://tanzil.net)" is shown in the Quran Verse Captions dialog. Still to
  do: the same line in Help > About (not owned by this task).

## Kanzul Iman (Urdu) - not shipped

Tanzil's translation files are "for non-commercial purposes only" (KANZUL_IMAN.md, section 2.1), so the file
`ur.kanzuliman` is never in the repository or the installer. The dialog's "Get Kanzul Iman (Urdu)..." shows the
terms in plain words and downloads `https://tanzil.net/trans/?transID=ur.kanzuliman&type=txt-2` only after the
owner's yes; "Import a Copy..." takes his own file. Both check 6,236 verses and every sura's count, refuse the Kanz
ul Irfan wording of the Basmala, and store the SHA-256 in `<data>/quran/ur.kanzuliman.json`; a file that changed
later is refused. The copy measured on 12 November 2026 has SHA-256
`b946a4072c9dd2ca2e302283b78b8c3e47a7ff98a90c8da6ff663a33703af801` (the record says whether the owner's file is that
copy).
