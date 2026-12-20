# Caption styles

The owner, 18 Nov 2026: "caption options are very few and very basic, they need improving, and sometimes they do
not work properly". This page says what Cutroom's captions can look like now and how the parts fit.

## The library (caption_styles.STYLES)

A style is data in one place. The Captions panel (Style...), the command layer and Auto Edit read it by its id.

| id | Name | In one line |
| --- | --- | --- |
| word_pop | Word Pop | 3 words a card, white bold, soft shadow, one key word big in amber with a glow; pops in |
| karaoke | Karaoke Highlight | 4 words, white bold with an outline; the spoken word turns yellow |
| active_box | Active Word Box | 3 words; the spoken word sits on a violet box that pops |
| bold_caps | Bold Caps | 2 words in heavy capitals (Anton), thick outline; the spoken word yellow |
| clean_nastaliq | Clean Nastaliq | Urdu in Noto Nastaliq, white with a soft wide shadow, 5 words; fades |
| urdu_english | Urdu over English | two caption tracks: the Urdu line big on top, the English line under it |
| calm_bayan | Calm Bayan | quiet cream lines, no colour or pop; slow fades |
| neon_glow | Neon Glow | 2 words in wide capitals with a cyan glow |
| serif_accent | Serif Key Word | small white words, one key word big in a cream italic serif; rises in |
| boxed_line | Boxed Line | one line on a rounded dark box |
| gradient_word | Gradient Key Word | one key word big with an amber to pink gradient |
| typewriter | Typewriter | the letters type in on a dark box |
| word_chips | Word Chips | every word on a white chip; the spoken word's chip turns amber |
| gold_caps | Gold Key Phrase | small white capitals; the key word huge in gold capitals that glow |
| clean_white | Clean White | 4 words, plain white with a light shadow |

Every style works for Urdu (right to left, Noto Nastaliq Urdu, 15-20 % bigger) and English. The owner can change
a style's main options without making a new one (caption_styles.OPTIONS): font, Urdu font, size, colour, outline,
shadow, box, place, words a card, way in and out, spoken word on / off and its colour, capitals, key words and
their colour.

## Commands

- `captions.apply_style {"style": id, "options": {...}, "clip_ids": [...], "track_id": ""}`: one undo. Splits each
  caption into word cards at the moments the words are spoken (word times follow their words), marks one key word
  about every 4 seconds (numbers first, never over recitation, never names of Allah or stop words), sets the way in
  and out, keeps a caption moved off a face where it is.
- `captions.styles`: the ids, names and one line each.

For Auto Edit: `caption_styles.style_for_words(words)` picks an id from the owner's words ("bold caps", "calm
bayan", "karaoke", "Urdu and English"); `caption_styles.payload(id, project)` is a captions.insert_template payload in
the style's look; a `captions.apply_style {"style": id}` step after the insert makes the cards, key words and
motion.

## What the renderer draws (graphics_renderer.py; Graphic fields in effects.py)

All drawn into the caption's own picture, so an export pays nothing per frame for them:
`box_style` ("lines" / "words": rounded boxes hugging the letters, `box_opacity`), a soft `shadow_*` (a light
colour with no move is a glow), `stroke_outside` (the outline around the letters, not over them), `all_caps`,
`emphasis_gradient`, `emphasis_glow`, a key word 1.5x or bigger on its own line, and `highlight_style` "box" (the
spoken word on a box in the highlight colour). Urdu words in a Latin font are drawn in Noto Nastaliq Urdu.

## Fixed on 18 Nov 2026

- Give Every Caption This Look (captions.restyle) turned Urdu captions into Segoe UI's Naskh letters; an Urdu
  caption now keeps its Nastaliq, and a caption moved off a face keeps its place.
- A long caption's last line was cut off by its box; a styled caption's box grows to hold every line.
- The spoken-word "pop", "grow" and "bounce" drew a bigger copy over the word without hiding it (two words seen at
  once). The "box" style hides it; the plain-text fix needs media_engine (see the helper's report of 18 Nov).
