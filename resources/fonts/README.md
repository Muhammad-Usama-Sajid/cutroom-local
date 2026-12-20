# Fonts that ship with Cutroom Local

The owner's decisions 43 and 51 (14 November 2026). Every family here is under the SIL Open Font License 1.1; its
OFL.txt sits next to its font files and must ship with them. The files are unchanged copies from the google/fonts
repository at commit 29b4ec6df2522a8aee279414b78a07910b065874 (downloaded 14 November 2026):
`https://raw.githubusercontent.com/google/fonts/29b4ec6df2522a8aee279414b78a07910b065874/ofl/<family>/<file>`.
Cutroom adds them to Qt's font list at start (fonts.py); nothing is installed in Windows.

| Family | Use in Cutroom | Upstream (the project the file was built from) |
| --- | --- | --- |
| Noto Nastaliq Urdu | the default Urdu font | github.com/notofonts/nastaliq, release NotoNastaliqUrdu-v3.009 |
| Gulzar | a second Nastaliq | github.com/simoncozens/Gulzar, commit 42b27958 |
| Noto Naskh Arabic | Arabic | github.com/notofonts/arabic, release NotoNaskhArabic-v2.021 |
| Amiri | Arabic (classic Naskh) | github.com/aliftype/amiri, release 1.002 |
| Noto Sans | English | github.com/notofonts/latin-greek-cyrillic, release NotoSans-v2.015 |
| Amiri Quran | Quran verse captions (the verse text stays the verified Uthmani text) | github.com/aliftype/amiri, release 1.003 |
| Anton | the "Clean Cards" motion look's headline (motion_look.py; OWNER_REQUESTS 102) | github.com/googlefonts/AntonFont, version 2.116 |
| Mr Dafoe | the "Clean Cards" look's handwritten accent word (Latin only) | Sudtipos (Alejandro Paul), version 1.000 |
| Krona One | the "Clean Cards" look's wide section words | Sorkin Type, version 1.003 |
| Instrument Serif (italic only) | the elegant italic serif for ONE key word of a caption (captions.emphasise font; Latin only) | github.com/Instrument/instrument-serif, commit 65c0ef22 |
| Montserrat (variable weight) | the heavy, clean English caption font of the trending Shorts look (caption_styles.CAPTION_FONT) | github.com/JulietaUla/Montserrat, version 9.000 |

Anton, Mr Dafoe and Krona One were added on 15 November 2026 from the same google/fonts commit. Mr Dafoe and
Krona carry a Reserved Font Name: the files ship unchanged, so the names may stay.

Instrument Serif (its italic file only) was added on 16 November 2026 from the same google/fonts commit, for the
key word in a second font that 9 of the 55 training-batch Shorts use (docs/research/training-batch1).

Montserrat (its variable-weight file, all weights 100-900) was added on 2 December 2026 from the same google/fonts
commit: the owner's 4/10 for proof run 2 named "the captions' appearance"; the training Shorts use a heavy clean sans.

Not shipped: KFGQPC Uthmanic Script HAFS. Its licence text says the font "may not be reproduced, modified without
the express written approval of King Fahd Glorious Quran Printing Complex", so it may not be bundled.

## Files

Each path is under resources/fonts; the version is the font's own (its name table).

<!-- files: tests/test_bundled_fonts.py reads these rows -->
| File | google/fonts | Version | Bytes | SHA-256 |
| --- | --- | --- | --- | --- |
| NotoNastaliqUrdu/NotoNastaliqUrdu[wght].ttf | ofl/notonastaliqurdu | 3.009 | 690304 | 98a4787f34eb6fde57fb9a1121a8f216301196ab0da98ea110cad581be8abbcd |
| NotoNastaliqUrdu/OFL.txt | ofl/notonastaliqurdu | - | 4384 | e90279e3fb2003c4d54f8685e25274bd7838b1b21c891520d71dbdb1d4a98907 |
| Gulzar/Gulzar-Regular.ttf | ofl/gulzar | 1.000 | 963496 | 246337973ac64e8b70fe611405dcf32a395a8885c4497dc45dbc4975d3ac0831 |
| Gulzar/OFL.txt | ofl/gulzar | - | 4386 | 42d665be2bd66ea6445e0a37cb6f80eb4ac10d56cd0503efa0c6d6d6ebe86de2 |
| NotoNaskhArabic/NotoNaskhArabic[wght].ttf | ofl/notonaskharabic | 2.021 | 307592 | 67b5a525a661b607971fbd3f96a81b89d3a768e74534fca84f18ac97e6fab72f |
| NotoNaskhArabic/OFL.txt | ofl/notonaskharabic | - | 4382 | a7a5a25eb188bf1cd96982030d53e23c33485c69b1044a562254226857ee13af |
| Amiri/Amiri-Regular.ttf | ofl/amiri | 1.002 | 431116 | ab391c4147d054c48976e98322ad0eefe1427aa0e0502a12a4c75d80a70cfcd7 |
| Amiri/Amiri-Bold.ttf | ofl/amiri | 1.002 | 413480 | cfccb794268e7d573d857e6d6a67f89cf8a053e8ffd85dfa0c8ec1bb36fc4827 |
| Amiri/Amiri-Italic.ttf | ofl/amiri | 1.002 | 428532 | 770e4da44d0459c0ddd6484483d475b95f2d088dd27ce472427624081eb68c70 |
| Amiri/Amiri-BoldItalic.ttf | ofl/amiri | 1.002 | 409692 | 241300e2dcb2c541ac3617872960d99683d261e4f526dc4691d0727e7bef130b |
| Amiri/OFL.txt | ofl/amiri | - | 4389 | 72de68e5954f4fdd24702292ef5a32f003ca960ec9330dc86e5eefb5dffb9b22 |
| NotoSans/NotoSans[wdth,wght].ttf | ofl/notosans | 2.015 | 2049096 | bfb7bb691513f12e734dc346c03a03f784912432d7e3fa8e56efcf906fe86b3d |
| NotoSans/NotoSans-Italic[wdth,wght].ttf | ofl/notosans | 2.015 | 2322640 | 58e6e0ebd1931b29a365aa2d3e2ee9a9e831a3af7cf3ad1462d4e72154f0b291 |
| NotoSans/OFL.txt | ofl/notosans | - | 4396 | cee9892f9f0cc8fe882c9e9537ee6a89621d86ee7ceaf70b02e2b2b1c25c061a |
| AmiriQuran/AmiriQuran-Regular.ttf | ofl/amiriquran | 1.003 | 136920 | e2a47644762d16bdfb6d33e0d8db8c6ff30beae84150ef5a705316bbd829455c |
| AmiriQuran/OFL.txt | ofl/amiriquran | - | 4392 | b32e3b24e2a943b8acbf6ab8d5499bfed737d5176091b7341a8c1e7fbcdeb0fa |
| Anton/Anton-Regular.ttf | ofl/anton | 2.116 | 170812 | a4ba3a92350ebb031da0cb47630ac49eb265082ca1bc0450442f4a83ab947cab |
| Anton/OFL.txt | ofl/anton | - | 4484 | ee67e6ee22790b7929f1a3769ca2801d565c64b5a9096942c1adf5596de9c9e4 |
| MrDafoe/MrDafoe-Regular.ttf | ofl/mrdafoe | 1.000 | 47976 | a42a3c66a709927f358243fdfcbc437bd8eb188e2ee6a680c52f5be12c670fd2 |
| MrDafoe/OFL.txt | ofl/mrdafoe | - | 4398 | 0da6a3e5b24a9fa04085c20a2a1d3101eeb1e0bff56a2291f407187e1b2adcf2 |
| KronaOne/KronaOne-Regular.ttf | ofl/kronaone | 1.003 | 35168 | 273463916f96a4707e697e3013d955cde8154b4e6d635a55132e7a12f276534c |
| KronaOne/OFL.txt | ofl/kronaone | - | 4412 | 6c181f5a0045e8f414e1c232c35972ab83ea084ac44825f517ba001628d97b21 |
| InstrumentSerif/InstrumentSerif-Italic.ttf | ofl/instrumentserif | 1.000 | 71592 | 08939b8bdf534afec24ae0ef5e03f948940cd9a8fe08e7fecbad040e62327385 |
| InstrumentSerif/OFL.txt | ofl/instrumentserif | - | 4405 | 129ed7618959716959f2941fdd5b49e0ad6e6c1d78726761786a00253d865521 |
| Montserrat/Montserrat[wght].ttf | ofl/montserrat | 9.000 | 744936 | 0f7b311b2f3279e4eef9b2f968bcdbab6e28f4daeb1f049f4f278a902bcd82f7 |
| Montserrat/OFL.txt | ofl/montserrat | - | 4400 | 8b7141c03fa4f8d44e6345d5d4931709290f0f67875e452e95ac1fd3a027802e |
