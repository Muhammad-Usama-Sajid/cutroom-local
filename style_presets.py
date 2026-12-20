"""Shorts looks as Style DNA presets (plan version 2, Phase C, "Shorts looks as Style DNA presets").

One-word looks - clean, editorial, cinematic, energetic, calm, documentary - each a set of Style DNA targets
(style_dna.FIELDS: cut rhythm, pauses, fillers, caption style, zoom / punch-in, B-roll, music level, transitions,
the hook) and a colour look in plain words for Auto Edit. The looks are DATA (LOOKS below): "Apply Look" in the
Style DNA panel fills the editor's controls, and only "Save as Style" keeps them, as a NEW style - a look never
changes a saved style by itself (owner's decision P10). The caption look (caption_preset) is the owner's and is
never touched by a look.

Music: a look's music level stays within the Islamic rules (R15, Q14, X13): nasheeds instead of ordinary music,
never louder than about -12 dB under speech (MUSIC_RULE_DB; style_dna.music_db maps the level), muted under Quran
recitation - the rules engine and the protected ranges keep that, not a setting here.

"Edit mine like this reel" (learn_reel): ONE reference video, measured on this PC by the existing learning
(style_profiles.profile_from_video), becomes a NEW style: its measured pace, the chosen look's other settings over
it, the hook on; Auto Edit follows it from then on. An existing style's name is refused (P10).
"""

from __future__ import annotations

from copy import deepcopy

import style_dna

MUSIC_RULE_DB = -12.0  # R15: nasheeds at most about -12 dB under speech.

# name: words (what the look is for), colour (the colour look in words), dna (the Style DNA settings it sets).
LOOKS = {
    "clean": {
        "words": "Plain and tidy: steady cuts, no zooms, short captions, music well under the voice.",
        "colour": "neutral and true to life, a touch brighter, no tint",
        "dna": {"pace": 50, "pauses_ms": 600, "fillers": "remove", "words_per_line": 3, "caption_position": "lower",
                "zoom_percent": 0, "zooms_per_minute": 0, "zoom_on": "emphasis", "broll_share": 0,
                "music_level": 20, "ducking": True, "transitions": "cut", "hook": True},
    },
    "editorial": {
        "words": "Magazine-like: longer shots, soft transitions, some B-roll, longer caption lines.",
        "colour": "muted colours, slightly desaturated, soft contrast",
        "dna": {"pace": 40, "pauses_ms": 700, "fillers": "review", "words_per_line": 6, "caption_position": "lower",
                "zoom_percent": 0, "zooms_per_minute": 0, "zoom_on": "sentence", "broll_share": 20,
                "music_level": 30, "ducking": True, "transitions": "soft", "hook": True},
    },
    "cinematic": {
        "words": "Film-like: slow shots, gentle zooms on sentences, B-roll, soft transitions, music under it.",
        "colour": "teal shadows, warm skin, lifted blacks, soft contrast",
        "dna": {"pace": 30, "pauses_ms": 900, "fillers": "review", "words_per_line": 4, "caption_position": "lower",
                "zoom_percent": 6, "zooms_per_minute": 1, "zoom_on": "sentence", "broll_share": 30,
                "music_level": 45, "ducking": True, "transitions": "soft", "hook": True},
    },
    "energetic": {
        "words": "Fast: quick cuts, punch-ins on emphasis, two-word captions in the middle, punchy moves.",
        "colour": "strong colours and contrast, bright",
        "dna": {"pace": 75, "pauses_ms": 400, "fillers": "remove", "words_per_line": 2, "caption_position": "middle",
                "zoom_percent": 15, "zooms_per_minute": 8, "zoom_on": "emphasis", "broll_share": 10,
                "music_level": 60, "ducking": True, "transitions": "punchy", "hook": True},
    },
    "calm": {
        "words": "Quiet: long shots, pauses kept, no zooms, soft transitions, music barely there.",
        "colour": "soft and warm, low contrast, no strong colours",
        "dna": {"pace": 25, "pauses_ms": 1200, "fillers": "keep", "words_per_line": 5, "caption_position": "lower",
                "zoom_percent": 0, "zooms_per_minute": 0, "zoom_on": "sentence", "broll_share": 0,
                "music_level": 15, "ducking": True, "transitions": "soft", "hook": True},
    },
    "documentary": {
        "words": "Observing: medium shots, much B-roll, small zooms on sentences, straight cuts.",
        "colour": "natural and true to life, slightly cooler shadows",
        "dna": {"pace": 35, "pauses_ms": 800, "fillers": "review", "words_per_line": 6, "caption_position": "lower",
                "zoom_percent": 5, "zooms_per_minute": 2, "zoom_on": "sentence", "broll_share": 40,
                "music_level": 35, "ducking": True, "transitions": "cut", "hook": True},
    },
}


def names() -> list[str]:
    """The looks in their order."""
    return list(LOOKS)


def get(name: str) -> dict:
    """A copy of one look: {"name", "words", "colour", "dna"} (its DNA validated). ValueError for an unknown look."""
    key = (name or "").strip().lower() if isinstance(name, str) else ""
    if key not in LOOKS:
        raise ValueError(f"No look named '{name}'. The looks are: {', '.join(LOOKS)}.")
    look = deepcopy(LOOKS[key])
    look["name"] = key
    look["dna"] = style_dna.validate(look["dna"])
    return look


def apply(name: str, dna: dict | None = None) -> dict:
    """The Style DNA ``dna`` (the defaults when omitted) with the look's settings over it, validated. The caption
    look (caption_preset) and every setting the look does not name stay as they are. Nothing is saved here."""
    look = get(name)
    base = style_dna.validate(dna or {})
    base.update(LOOKS[look["name"]]["dna"])  # Only the settings the look names (never caption_preset).
    return style_dna.validate(base)


def describe(name: str) -> str:
    """The look in one plain sentence (the panel's message, the catalog)."""
    look = get(name)
    dna = look["dna"]
    seconds = style_dna.target_shot_ms(dna["pace"]) / 1000
    return (f"{look['name'].capitalize()}: {look['words']} Shots of about {seconds:.1f} s, music at "
            f"{style_dna.music_db(dna['music_level']):g} dB under speech; colour {look['colour']}.")


def notes_for(name: str) -> str:
    """The look's colour in words, as a note for a style saved with it (Auto Edit reads the notes). The note names
    no Style DNA setting - not even the look's name, since "calm" is a pace word - so it never decides one (P08)."""
    return f"Colour look: {get(name)['colour']}."


def music_rule_ok(dna: dict) -> bool:
    """True when the DNA's music level stays within the Islamic rule (at most MUSIC_RULE_DB under speech)."""
    return style_dna.music_db(style_dna.validate(dna)["music_level"]) <= MUSIC_RULE_DB


def learn_reel(store, name: str, profile: dict, look: str = "") -> int:
    """"Edit mine like this reel": ``profile`` (one reference video measured on this PC by
    style_profiles.profile_from_video) becomes a NEW style named ``name`` with its first version holding the reel's
    measurements and a Style DNA derived from them: the reel's measured pace, the ``look``'s other settings over it
    when a look is chosen, the hook on. The look's colour goes into the style's notes, and Auto Edit follows the
    style from now on. An existing style's name is refused: a reel never changes a saved style (P10). Returns the
    version number."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Name the style of the reel (1-80 characters).")
    name = name.strip()
    if name in store.names():
        raise ValueError(f"A style named '{name}' exists already; a reel never changes a saved style. Choose "
                         "another name.")
    if not isinstance(profile, dict) or not (profile.get("shots") or {}).get("count"):
        raise ValueError("The reel's cuts could not be measured, so no style was made.")
    dna = style_dna.derive(profile)
    if look:
        measured_pace = dna["pace"]
        dna = apply(look, dna)
        dna["pace"] = measured_pace
    dna["hook"] = True
    kept = dict(profile)
    kept["style_dna"] = style_dna.validate(dna)
    if look:
        kept["look_name"] = get(look)["name"]
    version = store.learn(name, kept, note="edit mine like this reel" + (f", {get(look)['name']} look" if look else ""))
    if look:
        store.set_notes(name, notes_for(look))
    store.set_auto_edit_style(name)
    return version


__all__ = ["LOOKS", "MUSIC_RULE_DB", "apply", "describe", "get", "learn_reel", "music_rule_ok", "names",
           "notes_for"]
