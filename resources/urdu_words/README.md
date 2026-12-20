# Urdu word lists (urdu_words.py)

Cutroom checks that every Urdu word a model writes (titles, hooks, labels) is a real word. It refuses an unknown
word and never "corrects" it to a similar one. These two lists ship with Cutroom so the check works offline from
the first start. They are data files: Cutroom reads them as text and does not change them.

| File | What | Source | Licence | SHA-256 |
| --- | --- | --- | --- | --- |
| ur_PK.dic | Hunspell Urdu dictionary, 116 381 words (affix rules are not used; the list is flat) | Fedora package hunspell-ur 0.64-35.fc44 (https://kojipkgs.fedoraproject.org/packages/hunspell-ur/0.64/35.fc44/noarch/hunspell-ur-0.64-35.fc44.noarch.rpm, RPM SHA-256 fab0c3f6d4575d955ab4ca2ccf43744f7b508f816fa4a7ecaa466cf093ca7f7b), file /usr/share/hunspell/ur_PK.dic unchanged; it comes from the Urdu dictionary for Firefox / OpenOffice (CodePlex, 2009) | LGPL-2.1-or-later (LICENSE-LGPL-2.1.txt) | d5db8f4c8887471c5ff18b35cb4852c7271e56644ef5d0677e2bd97741d2d429 |
| wordfreq_ur.txt | wordfreq 3.1.1 "small_ur": 23 201 Urdu words with their frequency (centibels), most frequent first | Extracted from wordfreq-3.1.1-py3-none-any.whl on PyPI (SHA-256 4b1c6ecffc6198be3396d5cf871c4423ca71c907c231348d352dd54d62b97473, the hash PyPI publishes), file wordfreq/data/small_ur.msgpack.gz, written as text (word, tab, centibels) with two comment lines; no word changed | CC BY-SA 4.0 (LICENSE-CC-BY-SA-4.0.txt) | 693d311d0aedcf6c1201cd532b1e95667527e9676a778f2a65348d27d21af324 |

## Attribution

- **Hunspell Urdu dictionary** (ur_PK.dic): the Urdu spelling dictionary for Mozilla Firefox and OpenOffice,
  published on CodePlex in 2009 and packaged by Fedora as hunspell-ur. Licensed under the GNU Lesser General Public
  License, version 2.1 or (at your option) any later version. The full licence text is in LICENSE-LGPL-2.1.txt. You
  may replace this file with another version of the list: Cutroom reads any Hunspell .dic file in its place.
- **wordfreq** (wordfreq_ur.txt): Robyn Speer, "wordfreq", version 3.1.1 (2024), https://github.com/rspeer/wordfreq,
  DOI 10.5281/zenodo.7199437. Its word lists are built from Wikipedia, the OSCAR web corpus and Twitter and are
  licensed under the Creative Commons Attribution-ShareAlike 4.0 International licence
  (https://creativecommons.org/licenses/by-sa/4.0/; full text in LICENSE-CC-BY-SA-4.0.txt). Change made: the
  msgpack file was converted to plain text. This converted list is shared under the same licence.

LICENSE-LGPL-2.1.txt is the licence text as published by the Free Software Foundation (copied from the thorvg-python
package's licence file, which is the unchanged FSF text). LICENSE-CC-BY-SA-4.0.txt is the legal code from
creativecommons.org/licenses/by-sa/4.0/legalcode.txt (downloaded 15 November 2026).

Not used (licences that do not fit a GPL program): the CLE Urdu word lists (CC BY-NC-SA, non-commercial) and
urduhack/urdu-words (labelled MIT, but it thanks CLE for the list). See research note r9 section 5.
