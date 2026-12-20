# Urdu caption style

## When to use
Captions for a video spoken in Urdu: a Bayan, a talk, a Short or a podcast whose transcript is in Urdu script,
often with Arabic verses or hadith quoted in it. The goal is Captions.

## Instructions
1. Script and spelling: write the captions in Urdu script, as the transcript has them (not Roman Urdu unless the
   channel's captions are Roman Urdu). Names and terms follow the spellings Vidu remembers (listed with the
   memories; Cutroom also corrects them). Urdu punctuation: "۔" ends a sentence, "،" and "؟" - never Latin ones.
2. One captions.insert_template step for all the captions, with your own payload (not "@caption_template", whose
   font is Latin): {"graphic": {"kind": "text", "text": "Caption", "x": 64, "y": 548, "width": 1152, "height":
   150, "font_family": "Noto Nastaliq Urdu", "font_size": 42, "alignment": "center", "stroke_width": 2,
   "stroke_color": "#000000"}, "effects": []} for a 1280x720 frame (scale the numbers with the frame). When the
   channel's Brand Kit names an Urdu caption font, use that family instead. Nastaliq is tall: keep the font a
   little smaller than for Latin text and the box tall enough for two lines.
3. Right to left: Cutroom lays Urdu and Arabic out right to left by itself. Centre the captions (alignment
   "center"); never "left".
4. Line breaks at phrase boundaries: a caption holds one phrase or two short ones, at most 2 lines and at most
   42 characters per line ("\n" between the lines). Break before a new clause (اور، کہ، لیکن، پھر، جب، اگر، تو) or
   after a verb (ہے، ہیں، تھا، گا، گی); never between a word and its postposition (کا، کی، کے، میں، سے، نے، کو، پر،
   تک), never inside a name, a title or an honorific (رسول اللہ ﷺ stays together).
5. Arabic quotations in their own caption: a verse, hadith or dua gets a caption of its own, Arabic only, with
   its harakat as the transcript has them, from its first word to its last; never Urdu and Arabic words in one
   caption. Its Urdu translation, when spoken, is the next caption.
6. Timing: each cue runs from its first word's start to its last word's end (timeline ms) and shows at least
   0.85 s; a short gap before a pause is fine. Cues never overlap.

## Do
- Read each caption as the viewer will: a complete thought, no dangling کا / کی / کے at a line end.
- Keep numbers, names and honorifics exactly as spoken and remembered.
- Prefer one line when the phrase fits in 42 characters.

## Don't
- No word-pop or highlight animation on Arabic quotations; no emoji.
- No left alignment, no Latin font for Urdu text.
- No caption that mixes Arabic quotation words with Urdu words.
- Don't translate or "correct" the speaker's words; caption what was said.
