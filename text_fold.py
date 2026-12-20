"""Urdu / Arabic spelling variants as one form, for COMPARING and FINDING words (never for showing them).

Urdu and Arabic words are written with letters that look the same but are different characters (Arabic yeh and kaf
against the Urdu ones, three forms of heh), with or without harakat, tatweel and invisible joiners. Whisper mixes
them freely, so repeats, fillers and Find missed words that are the same to a reader (11 November 2026 research,
R2 item 14). Alef with madda stays its own letter (a different sound in Urdu).

fold_script(text)      the text with every variant as its one form and the marks removed (lengths change)
variant_pattern(find)  a regular expression that finds ``find`` in UNFOLDED text whatever variant or marks the text
                       uses, so the match's offsets are offsets in the original text
"""

from __future__ import annotations

import re

GROUPS = (                                  # the first character is the form the others fold to
    "یيى",                   # yeh: Urdu, Arabic, alef maksura
    "کك",                         # kaf: Urdu, Arabic
    "ہهھە",             # heh: Urdu, Arabic, do-chashmi, ae
    "ۃة",                         # teh marbuta: Urdu, Arabic
    "اأإٱ",             # alef: plain, hamza above, hamza below, wasla
)
MARKS = "".join(chr(code) for code in (*range(0x064B, 0x0660), 0x0670, *range(0x06D6, 0x06EE), 0x0640,
                                       0x200C, 0x200D, 0x200E, 0x200F, 0x061C))  # harakat, Quranic marks, tatweel,
#                                                                                   joiners and direction marks
_FOLD: dict = {variant: group[0] for group in GROUPS for variant in group[1:]}
_FOLD.update({mark: None for mark in MARKS})
_FOLD.update({chr(0x0660 + digit): str(digit) for digit in range(10)})   # Arabic-Indic digits
_FOLD.update({chr(0x06F0 + digit): str(digit) for digit in range(10)})   # Urdu / Persian digits
_TABLE = str.maketrans(_FOLD)
_GROUP_OF = {character: group for group in GROUPS for character in group}
_MARKS_CLASS = "[" + "".join(re.escape(mark) for mark in MARKS) + "]*"


def fold_script(text: str) -> str:
    """Urdu / Arabic spelling variants as one form, marks removed: for comparing words, never for showing them."""
    return text.translate(_TABLE)


def variant_pattern(find: str) -> str:
    """A regular expression (as text) matching ``find`` in unfolded text: each letter with variants matches any of
    them, a digit matches its Arabic and Urdu forms, and harakat / tatweel / joiners may sit between the letters.
    "" for a ``find`` that is only marks."""
    pieces = []
    for character in fold_script(find):
        if character in _GROUP_OF:
            pieces.append("[" + "".join(re.escape(item) for item in _GROUP_OF[character]) + "]")
        elif character.isascii() and character.isdigit():
            digit = int(character)
            pieces.append(f"[{character}{chr(0x0660 + digit)}{chr(0x06F0 + digit)}]")
        else:
            pieces.append(re.escape(character))
    return _MARKS_CLASS.join(pieces) + (_MARKS_CLASS if pieces else "")  # The last letter's own marks too.
