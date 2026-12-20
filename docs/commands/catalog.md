# Cutroom command catalog (version 08d2e9038b9eeedd)

Every change to a project is one of these commands. Plans list them as {"cmd": id, "args": {...}, "reason": "...", "confidence": 0-1}.

## audio.add_bus - Add audio bus

A new submix bus (unity gain, centre pan).

Use when: Several tracks need one shared fader (dialogue, music, effects).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |

result: nothing; reversible; goals: audio

## audio.background_nasheed - Background nasheed for a long talk

Lay a nasheed from the Media Bin on the "Background Nasheed" track from the start of the talk to its end: very low under speech (under_speech_db, -20 dB by default), PAUSED during every protected range (Quran recitation): it stops at its last phrase end before the recitation and resumes after it from where it stopped. It is cut only at its phrase ends (phrase_ends_ms: times in the nasheed, measured on this PC) and looped only at its end; without phrase ends it only plays whole. Earlier clips on that track are replaced, and after every later edit of the talk it is laid again by itself in the same undo step. One undo. Returns {"track_id", "clips", "paused", "level_db", "notes"}.

Use when: A long Bayan (10 minutes or more) should have a quiet nasheed under it that never plays over recitation.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| phrase_ends_ms | list | no | default None |
| under_speech_db | float | no | range -40..0; default -20.0 |

result: background nasheed; reversible; goals: audio, clean talk

## audio.bus_state - Bus fader

A bus's gain, pan or mute.

Use when: A whole group of tracks needs a level change.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |
| gain_db | float | no | range -60..24; default None |
| pan | float | no | range -1..1; default None |
| muted | bool | no | default None |

result: nothing; reversible; goals: audio

## audio.clear_volume_keys - Clear volume keys

Remove all volume keyframes of a clip.

Use when: A clip's level automation should be reset.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |

result: nothing; reversible; goals: audio

## audio.clip - Clip sound

Gain and fades of a clip's own sound.

Use when: A clip is too loud or quiet, or its sound starts or ends abruptly.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| gain_db | float | no | range -60..24; default None |
| fade_in_ms | int | no | range 0..86400000; default None |
| fade_out_ms | int | no | range 0..86400000; default None |

result: nothing; reversible; goals: audio, clean talk

## audio.cut_fades - Fades at audio cuts

Give every audio cut of the sequence a short fade on both sides (at least fade_ms), so no cut clicks; longer fades stay. One step for the whole sequence.

Use when: A talk was cut (pauses, fillers) and its cuts should sound smooth (the starter rule: short fades at every audio cut).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| fade_ms | int | no | range 1..2000; default 10 |

result: cuts faded; reversible; goals: audio, clean talk, cutting

## audio.dereverb - Reduce echo (de-reverb)

Switch a clip's sound to its de-reverbed sound file (WPE, rendered by Reduce echo): an audio clip plays the new file from 0; a video clip's own sound goes off and a new audio clip plays the file under it. Timing never changes; the original media stays. A clip holding protected recitation needs recitation_choice (the owner's explicit choice) and is refused from plans, rules and agents: only the owner's own click (R36).

Use when: A Bayan recorded in an echoing hall was de-reverbed and its new sound should replace the clip's sound.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_source | any | yes |  |
| recitation_choice | bool | no | default False |

result: clip id; reversible

## audio.enhance_speech - Enhance speech (AI)

Switch a clip's sound to its enhanced sound file (rendered on this PC by Enhance speech with DPDFNet or GTCRN, a strength mixing the cleaned voice with the original): an audio clip plays the new file from 0; a video clip's own sound goes off and a new audio clip plays the file under it. Timing never changes; the original media stays; one undo. A clip holding protected recitation needs recitation_choice (the owner's explicit choice).

Use when: A talk or Bayan has fan, traffic, crowd noise or hiss and its enhanced sound should replace the clip's sound.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_source | any | yes |  |
| recitation_choice | bool | no | default False |

result: clip id; reversible

## audio.fit_nasheed - Fit nasheed to speech and recitation

Set the volume keys of nasheed (or music) clips for the talk around them, in one undo step: about under_speech_db while someone speaks (presets -6, -12, -18 dB), silent (-60 dB) under every protected range (Quran recitation, quotations) as it lies on the timeline, and the clip's own level where nobody speaks. The clips' earlier volume keys are replaced. Returns {clip id: number of volume keys}.

Use when: A nasheed plays under a talk: it must sit under the voice and fall silent under every recitation.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | list | yes |  |
| under_speech_db | float | no | range -40..0; default -12.0 |

result: volume keys per clip; reversible; goals: audio, clean talk

## audio.generate_voice - Generate voice-over

Narration read from the script by a Gemini voice (text to speech), as a WAV in the project's voice folder with its provenance (model, voice, date, "synthetic voice") inside the file, placed on a free "Voice-over" audio track at start_ms. Refused: a script with Quran verses (a whole verse or a long part of one - Quran recitation is never made by a machine voice), a script that asks for someone's voice, a voice that is not one of Gemini's own. engine "auto" is the voice the window set for a Paid or Mixed video (its cost estimated and held to the video's budget; a Local video sends nothing); "fake" is a test tone. The same request again uses the saved file (no second cost). One undo. Returns {source_id, clip_id, track_id, path, seconds, usd, cached}.

Use when: A documentary or a Short needs a narration line or a scratch voice before the owner records his own.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| script | str | yes |  |
| language | str | no | one of ur, en, ar; default ur |
| voice | str | no | one of Charon, Kore, Orus, Puck, Zephyr, Fenrir, Leda, Aoede, Callirrhoe, Autonoe, Enceladus, Iapetus, Umbriel, Algieba, Despina, Erinome, Algenib, Rasalgethi, Laomedeia, Achernar, Alnilam, Schedar, Gacrux, Pulcherrima, Achird, Zubenelgenubi, Vindemiatrix, Sadachbia, Sadaltager, Sulafat; default Charon |
| style | str | no | one of , calm, warm, clear, energetic; default  |
| start_ms | int | no | range 0..86400000; default 0 |
| engine | str | no | one of auto, fake; default auto |

result: voice clip; reversible

## audio.link - Join audio and video

Re-join a separated sound clip to its picture while in sync.

Use when: Separated picture and sound should move together again.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| video_clip_id | str | yes |  |
| audio_clip_id | str | yes |  |

result: nothing; reversible; goals: audio

## audio.master_gain - Master volume

The sequence's master volume in dB, applied to the whole mix after the buses, in preview and export alike. Values beyond -60 to +12 dB are clamped. Returns the volume set.

Use when: The whole mix is too loud or too quiet (the timeline's Master row).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| gain_db | float | yes | From -60 to +12 dB; values beyond are clamped. |

result: master volume (dB); reversible; goals: audio

## audio.match_loudness - Auto-match loudness

Set each clip's gain so its sound reaches target_lufs. measured maps each clip id to the clip's integrated loudness in LUFS at 0 dB clip gain (the window measures it in the background; the command never measures); the gain becomes target - measured, clamped to -60..+24 dB. A clip missing from measured is refused. Returns {clip id: gain in dB}.

Use when: Voices from different recordings should sound equally loud (-16 LUFS for talks, -14 LUFS for Shorts).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | list | yes |  |
| target_lufs | float | yes | range -36..-6 |
| measured | dict | yes |  |

result: clip gains (dB); reversible; goals: audio, clean talk, shorts

## audio.normalize_loudness - Normalize loudness

Shift every sound track's gain by (target - measured) LUFS in one step.

Use when: The measured loudness is not the platform target (-14 LUFS for YouTube, TikTok, Instagram).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| measured_lufs | float | yes | range -70..0 |
| target_lufs | float | yes | range -40..-5 |

result: nothing; reversible; goals: audio, clean talk

## audio.place_recorded_voice - Place recorded voice-over

Put a voice-over take the owner recorded (Edit > Record Voice-over..., a WAV in the project's voice folder) in the Media Bin as speech and on a free "Voice-over" audio track at start_ms (a new track when none is free). A take that would play over a protected range (recitation) is refused unless over_recitation is true, which only the owner chooses after a warning. One undo. Returns {source_id, clip_id, track_id, path, seconds, over_recitation}.

Use when: The owner recorded his own narration or a scratch voice and it should go at the playhead.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| path | str | yes |  |
| start_ms | int | no | range 0..86400000; default 0 |
| over_recitation | bool | no | default False |

result: voice clip; reversible

## audio.processing - Audio cleanup

Noise reduction, rumble filter, gate, EQ, compressor and limiter for one clip.

Use when: A voice is noisy, boomy, uneven or too dynamic.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| values | dict | yes |  |

result: nothing; reversible; goals: audio, clean talk

## audio.remove_bus - Remove audio bus

Remove a bus; its tracks go to the master again.

Use when: A bus is not needed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |

result: nothing; reversible; goals: audio

## audio.remove_music - Remove background music (AI)

Switch a clip's sound to its voice-only sound file (rendered on this PC by Remove Background Music with the UVR-MDX-NET-Voc_FT model: the voice kept, the music under it removed, protected recitation kept exactly as recorded): an audio clip plays the new file from 0; a video clip's own sound goes off and a new audio clip plays the file under it. Timing never changes; the original media stays; one undo. A clip that is protected recitation from start to end is refused.

Use when: An old talk or Bayan has background music under the speech and its voice-only sound should replace the clip's sound.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_source | any | yes |  |

result: clip id; reversible

## audio.room_tone - Fill cuts with room tone

Fill the sound cuts at these timeline times with room tone: both sides fade into a short room-tone clip on the Room tone track (the talk's own cleanup and level). A time with no sound cut is skipped.

Use when: Cuts or sped-up pauses drop to dead silence or click, and the recording's room tone was learnt.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| new_source | any | yes |  |
| joins_ms | list | yes |  |
| fade_ms | int | no | range 5..1000; default 40 |

result: joins filled; reversible

## audio.unlink - Separate audio from video

Move a video clip's own sound to its own Audio-track clip, in sync.

Use when: Sound and picture must be trimmed separately (J and L cuts) or the sound replaced.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |

result: sound clip id; reversible; goals: audio, cutting

## audio.volume_key - Volume key

Add or replace a volume keyframe at a clip-local time.

Use when: The level must change inside one clip (music dips).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| local_ms | int | yes |  |
| gain_db | float | yes | range -60..24 |

result: nothing; reversible; goals: audio

## brand.apply - Apply Brand Kit

Record the Brand Kit (and its version) on the project and give every caption, lower third and title the kit's fonts and colours - text graphics and starter / motion titles alike.

Use when: A video should follow the channel's look; a new kit version was accepted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| kit | dict | yes |  |

result: captions restyled; reversible; goals: graphics, captions, shorts, documentary

## brand.insert_intro - Insert Brand Kit intro

Put the kit's intro (16:9 or 9:16, by the sequence's shape) at the start, or at at_ms (after a Short's hook); everything after it moves later.

Use when: A finished edit needs the channel's intro.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| kit | dict | yes |  |
| aspect | str | no | default  |
| at_ms | int | no | range 0..86400000; default 0 |

result: clip id; reversible; goals: structure, shorts

## brand.insert_outro - Insert Brand Kit outro

Put the kit's outro (16:9 or 9:16) after the end of the sequence.

Use when: A finished edit needs the channel's outro.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| kit | dict | yes |  |
| aspect | str | no | default  |

result: clip id; reversible; goals: structure, shorts

## brand.watermark - Add Brand Kit watermark

Show the kit's logo over the whole sequence in its corner, size and opacity, on a new top track.

Use when: A video should carry the channel's watermark (exports can add it too).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| kit | dict | yes |  |

result: clip id; reversible; goals: graphics, shorts

## broll.apply - Place B-roll

Place the B-roll proposals the owner ticked (records from broll.propose; a library picture is added to the Media Bin first) on a "B-roll" video track right above the talk clip's track, each for its 2-4 s from its anchor word with its sound off, and record each insert in the project (anchor word, source, licence, score, approved by the owner). Refused when an insert would cover a protected part or another B-roll clip. One undo. Returns the new clip ids.

Use when: The owner reviewed the B-roll proposals and ticked the ones to place.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| proposals | list | yes |  |

result: clip ids; reversible

## broll.propose - Propose B-roll

B-roll proposals for a talk clip: for each anchor word of its transcript (words longer than 3 letters, not in the stop list, the first time each is said) and each topic given, the best picture from the Media Bin or the asset library that passes a cautious bar (fewer rather than wrong), 2-4 s from the word, never over a protected part (recitation), at least 6 s apart. Returns {"proposals": [{anchor, at_ms, duration_ms, source_id or asset_id, name, in_ms, score, method, why, licence, credit}], "method", "note", "anchors"}. Changes nothing: the owner ticks proposals and broll.apply places them.

Use when: A talk needs pictures of what is being said, for the owner to review.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| topics | list | no | default None |
| limit | int | no | range 1..12; default 12 |

result: proposals; not reversible; goals: documentary, clean talk

## callout.insert - Insert callout

A callout at the point (x, y) in the sequence's pixels: a circle or box of size around it, or an arrow to it, with a label beside it, fading in; a template instance on a new track (or track_id) at start_ms for duration_ms; look "clean_cards" gives it the Clean Cards motion look.

Use when: Attention should go to one place on the picture (a face, a button, a detail) with a few words.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| label | str | yes |  |
| x | float | yes | range 0..7680 |
| y | float | yes | range 0..7680 |
| size | float | no | range 16..7680; default 160 |
| shape | str | no | one of circle, box, arrow; default circle |
| duration_ms | int | no | range 500..60000; default 4000 |
| start_ms | int | no | range 0..86400000; default None |
| track_id | str | no | default None |
| replace_clip_id | str | no | default None |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |

result: clip id; reversible; goals: graphics, documentary

## caption.retime_words - Re-time caption words

Exact times for a caption's words, so the spoken-word highlight follows them: clip_id is the clip of the recording the caption is over, caption_id the caption (a text clip on a Captions track). Without words, the caption's words are aligned to the recording's transcript words (whisper's own times; words whisper missed share the gaps). words: one [start_ms, end_ms] per word in the recording's media time, as the Captions panel's Re-time Words measures them from the sound. One undo. Returns the word times set, in the caption's graphic time (ms from its In).

Use when: A caption's text was corrected or imported and its words should light up exactly when they are spoken.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| caption_id | str | yes |  |
| words | list | no | default None |

result: word times (graphic ms); reversible; goals: captions

## captions.add - Add caption

Add a caption at at_ms on the first caption track (a Video track named "Captions..."). Without one, a Captions track is made and the caption gets the default caption look; otherwise it takes the look of its neighbour. It ends where the next caption starts and is refused when less than a frame is left. Returns the clip id.

Use when: A line of speech has no caption (the Captions panel's + adds one at the playhead).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| at_ms | int | yes | range 0..86400000 |
| text | str | no | default  |
| duration_ms | int | no | range 1..86400000; default 2000 |

result: clip id; reversible; goals: captions, shorts

## captions.apply_style - Caption style

Give the captions (clip_ids, or every caption, or only track_id's) a style from the caption style library: word_pop, karaoke, active_box, bold_caps, clean_nastaliq, urdu_english, calm_bayan, neon_glow, serif_accent, boxed_line, gradient_word, typewriter, word_chips, gold_caps, clean_white (captions.styles describes them). A style with word cards splits each caption into cards of 1-6 words at the moments the words are spoken; one key word about every 4 seconds is marked when the style has key words (never over recitation, names of Allah or stop words); the way in and out (pop, fade, rise, typewriter) is set. Urdu captions get Noto Nastaliq Urdu, English ones the style's font; a caption moved on its own keeps its height. options change the style's main settings: font, urdu_font, size (0.02-0.12 of the frame's height), color, stroke (0-0.2 of the letter size), stroke_color, shadow (true/false), box (none, lines, words, full), box_color, position (chest, lower, middle, upper), words (0-6; 0 keeps the lines), enter, exit, highlight (true/false), highlight_color, all_caps, accent, key_words (true/false). One undo. Returns the number of captions after styling.

Use when: The captions should look professional or match the owner's words: bold capitals, karaoke (the spoken word lit), a calm bayan, clean Urdu Nastaliq, Urdu over English, neon, a serif key word, boxed lines.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| style | str | yes | one of word_pop, karaoke, active_box, bold_caps, clean_nastaliq, urdu_english, calm_bayan, neon_glow, serif_accent, boxed_line, gradient_word, typewriter, word_chips, gold_caps, clean_white |
| clip_ids | list | no | default None |
| track_id | str | no | default  |
| options | dict | no | default None |

result: captions styled; reversible; goals: captions, shorts

## captions.emphasise - Emphasise key words

Mark the 1-2 key words of each caption (clip_ids, or every caption on the Captions tracks) for the word-by-word caption style: numbers, names, the Islamic terms and the talk's topic words, never stop words, names of Allah, honorifics, Arabic quotations, Quran verses or captions over recitation. color: the #RRGGBB colour they are drawn in ("": the default accent); count 0 takes the marks away. font "serif": the key word in a second font, an elegant italic serif (Urdu and Arabic words keep their own font); "": the caption's font, bold. size: the key word 1 to 3 times the caption's size. One undo. Returns the number of captions with marked words.

Use when: Shorts captions should stress their key words (the Submagic / Descript look); font serif for a calm, elegant key word (soft words: peace, family, mercy) instead of a loud colour.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | list | no | default None |
| count | int | no | range 0..3; default 2 |
| color | str | no | default  |
| font | str | no | one of , serif; default  |
| size | float | no | range 1..3; default 1.0 |

result: captions marked; reversible; goals: captions, shorts

## captions.insert_template - Captions from template

Insert caption clips for cues using a saved caption template. A cue is [start_ms, end_ms, text], optionally with its words' times [[start, end, word], ...] fourth and its own place {"y": pixels from the top} fifth (a line moved off the speaker's face).

Use when: Transcript cues should become styled captions.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| payload | any | yes |  |
| cues | any | yes |  |

result: nothing; reversible; goals: captions

## captions.merge - Merge with next caption

Join a caption to the next one on its track: the texts are joined with a space and the end becomes the next caption's end; every word keeps its spoken time. Refused for the last caption on its track. Returns the joined caption's clip id.

Use when: Two short captions read better as one.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |

result: clip id; reversible; goals: captions, shorts

## captions.replace_text - Find and replace in captions

Replace text in every caption on the caption tracks in one step; letters match without regard to capitals unless match_case, and whole_words skips matches inside longer words. Urdu and Arabic words match across their spelling variants (Arabic or Urdu yeh, kaf and heh, with or without harakat) unless match_case. Word timings follow their words. Returns the number of captions changed; refused when no caption contains the text.

Use when: A name or word is wrong in many captions (a transcription mistake, a spelling to fix everywhere).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| find | str | yes |  |
| replace | str | yes |  |
| match_case | bool | no | default False |
| whole_words | bool | no | default False |

result: captions changed; reversible; goals: captions

## captions.restyle - Restyle captions

Copy one caption's look to every caption on its track.

Use when: All captions should look like the one just styled.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| from_clip_id | str | yes |  |

result: captions changed; reversible; goals: captions

## captions.set_times - Caption In / Out

Set one caption's In and Out on the timeline together; its look follows, and its word timings stay where the words are spoken. Refused when it would overlap a neighbour or last less than a frame.

Use when: A caption shows too early, too late, too long or too short.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| end_ms | int | yes | range 0..86400000 |

result: nothing; reversible; goals: captions, shorts

## captions.split - Split caption

Split a caption's text at a character offset (the text cursor) into two captions. The first keeps the start; the second starts at at_ms, or by default where its first word is spoken (word timings) or at the share of the characters, on a frame. Word timings follow their words. Returns the new caption's clip id.

Use when: A caption is too long to read at once and should become two.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| at_char | int | yes | range 1..10000 |
| at_ms | int | no | range 0..86400000; default None |

result: new clip id; reversible; goals: captions, shorts

## captions.styles - Caption styles

The caption styles of the library: [{id, name, summary}], to choose one for captions.apply_style.

Use when: Something needs to know which caption styles there are.

result: caption styles; not reversible; goals: captions

## captions.translate - Translate captions

Translate the captions (clip_ids, or every caption) into a NEW caption track named after the language ("Captions (English)" or "Captions (Urdu)"). Each new caption keeps its caption's In and Out and shows at most two lines of 42 characters. Quran verse captions are never machine-translated: they get the Kanzul Iman line, or stay in Arabic with a note; captions over a protected part (recitation) and Arabic quotations stay as they are; honorifics stay beside their names; the Islamic-terms glossary gives the preferred spellings (salah, zakat, Insha'Allah). translations: {caption clip id: text} already translated (no engine is asked); otherwise engine "auto" uses this video's AI mode (Paid / Mixed: one request held to the video's budget; Local: the local model when installed) and "fake" is a test word list. One undo. Returns {track, track_id, captions, translated, kept, notes}.

Use when: Urdu captions should also be read in English (or English in Urdu): a second caption track or an SRT for YouTube.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| language | str | no | one of en, ur; default en |
| clip_ids | list | no | default None |
| translations | dict | no | default None |
| engine | str | no | one of auto, fake; default auto |
| position | str | no | one of above, below, same; default above |
| source_language | str | no | one of , en, ur, ar; default  |

result: track and counts; reversible

## chapters.make - Make chapters

Write the sequence's chapters as blue markers in one step: topic changes of its transcript (no model), each recognised Quran recitation its own chapter named by sura and verse numbers, never inside a protected part; YouTube's rules (the first at 0:00, at least three, each 10 s or longer). The chapter markers made before are replaced (replace false keeps them); other markers stay. max_chapters 0 = about one per 6 minutes (3 to 15). Refused when the transcript does not give three chapters. When the owner's own markers already make the chapters (chapter markers, or named markers that look like sections) nothing is written and 0 is returned, unless from_transcript is true.

Use when: A long talk or Bayan needs chapters for its description (Publishing reads the markers).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| replace | bool | no | default True |
| max_chapters | int | no | range 0..100; default 0 |
| from_transcript | bool | no | default False |

result: chapter markers; reversible; goals: organize, clean talk

## chapters.text - Chapters and quotes

The sequence's chapters as the description gets them (its chapter markers, else its named markers that look like sections, else its transcript's topics), their description lines ("0:00 Title") and a few short whole sentences worth sharing (never a cut sentence, a verse or a protected part). Returns {"chapters": [{start_ms, title, kind, why}], "text", "quotes": [{start_ms, end_ms, text, why}], "source", "markers": [{position_ms, name, used, why}], "note"}. Changes nothing.

Use when: A description's chapter lines or quotes for a post are needed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| max_chapters | int | no | range 0..100; default 0 |
| quote_count | int | no | range 0..20; default 5 |

result: chapters, text and quotes; not reversible; goals: organize, clean talk

## chart.insert - Insert chart

A bar, line or pie chart of labels and values (up to 12 items) as a template instance on a new track (or track_id) at start_ms for duration_ms: the bars grow, the line draws on, the slices sweep; a title and a unit shown with every value; Western, Urdu or Eastern Arabic digits; the Brand Kit's colours and font, or a motion look (look "clean_cards": its colours and fonts; a Brand Kit's own choices kept). Its title, unit, labels and value texts are the instance's values (template.values changes them).

Use when: Numbers in the talk should be shown as a chart (sales, views, counts, shares).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| kind | str | yes | one of bar, line, pie |
| labels | list | yes |  |
| values | list | yes |  |
| title | str | no | default  |
| unit | str | no | default  |
| duration_ms | int | no | range 500..60000; default 5000 |
| digits | str | no | one of western, eastern, urdu; default western |
| start_ms | int | no | range 0..86400000; default None |
| track_id | str | no | default None |
| replace_clip_id | str | no | default None |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |

result: clip id; reversible; goals: graphics, documentary

## clip.add - Add clip

Place a media item on a track (at the end of the track or at start_ms).

Use when: Media should go onto the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| track_id | str | yes |  |
| start_ms | int | no | range 0..86400000; default None |
| in_ms | int | no | default None |
| duration_ms | int | no | default None |

result: clip id; reversible; goals: cutting, structure

## clip.add_many - Add several clips

Place several media items one after another from start_ms.

Use when: Several files are dropped on the timeline at once.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_ids | list | yes |  |
| track_id | str | yes |  |
| start_ms | int | yes |  |

result: clip ids; reversible; goals: cutting, structure

## clip.blend_mode - Blend mode

How a layer mixes with the layers beneath.

Use when: A light leak, texture or overlay should blend (screen, multiply...).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| mode | str | yes | one of normal, multiply, screen, overlay, addition, lighten, darken, difference |

result: nothing; reversible; goals: graphics, color

## clip.conform_rate - Conform clip to the sequence rate

Play a video clip whose file has another frame rate one source frame per sequence frame, as a constant speed with the sound stretched to match (23.976 fps into 24 = 1.001x, 25 into 24 = 1.0417x, 60 into 30 = 0.5x); the source span stays the same. Refused when the rates already agree.

Use when: A 23.976 or 25 fps file sits in a 24 or 30 fps sequence and should not judder or drift.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |

result: the speed set; reversible; goals: cutting, motion

## clip.cue_on_word - Cue on word

Move a title's or callout's In to the moment a word (or a few words in a row) is spoken, from the transcript's word times (whisper's, or the forced aligner's after Re-time Words): its occurrence-th time at or after after_ms, plus offset_ms (negative: a little before). The clip keeps its length and track. Returns the new start.

Use when: A title, callout or lower third should appear exactly when the speaker names its subject.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| word | str | yes |  |
| occurrence | int | no | range 1..10000; default 1 |
| offset_ms | int | no | range -10000..10000; default 0 |
| after_ms | int | no | range 0..86400000; default 0 |

result: start ms; reversible; goals: motion, graphics, captions, shorts

## clip.enable - Enable / disable clips

Disabled clips stay on the timeline but are not rendered.

Use when: A clip should be hidden temporarily without deleting it.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | any | yes |  |
| enabled | bool | yes |  |

result: nothing; reversible; goals: cutting

## clip.framing - Fit / fill

Fit or fill the frame with a clip, or reset its framing.

Use when: A picture does not fill the frame or is cropped badly.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| mode | str | yes | one of fit, fill, reset |

result: nothing; reversible; goals: shorts, motion

## clip.freeze_frame - Freeze frame

Insert a still hold of one frame (the still joins the bin).

Use when: A moment should pause on screen (emphasis, a title over a still).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| position_ms | int | yes |  |
| image_source | object | yes |  |
| hold_ms | int | no | default 2000 |

result: clip id; reversible; goals: cutting, shorts

## clip.insert - Insert at playhead

Insert the source's In / Out at a position, moving later clips right.

Use when: New material goes between existing clips without covering them.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| track_id | str | yes |  |
| position_ms | int | yes |  |

result: clip id; reversible; goals: cutting

## clip.isolate_subject - Isolate subject

Attach a person mask and the Subject Isolation effect.

Use when: The background behind a speaker should be blurred, dimmed or removed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| record | dict | yes |  |
| params | dict | no | default None |

result: effect id; reversible; goals: shorts, color

## clip.move - Move clip

Move a clip to a new start (and optionally another track).

Use when: A clip is in the wrong place.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| track_id | str | no | default None |
| snap_ms | int | no | default 0 |

result: nothing; reversible; goals: cutting

## clip.move_many - Move several clips

Move several clips together (one undo).

Use when: A group of clips must shift together.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| moves | any | yes |  |

result: nothing; reversible; goals: cutting

## clip.nudge - Nudge clip

Move a clip by whole frames.

Use when: Sync needs a frame-exact adjustment.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| frames | int | yes |  |

result: frames moved; reversible; goals: cutting

## clip.nudge_many - Nudge clips

Move several clips by whole frames.

Use when: Several clips are a few frames off.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | any | yes |  |
| frames | int | yes |  |

result: nothing; reversible; goals: cutting

## clip.overwrite - Overwrite at playhead

Place the source's In / Out at a position over what is there.

Use when: New material should replace part of the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| track_id | str | yes |  |
| position_ms | int | yes |  |

result: clip id; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting

## clip.paste - Paste clips

Paste copied clips (with effects) so the first starts at a position.

Use when: Clips should be repeated or moved with their effects.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| records | any | yes |  |
| position_ms | int | yes |  |
| track_id | str | no | default None |

result: clip ids; reversible; goals: cutting

## clip.reframe - Reframe

Fill the canvas and follow a subject with the clip's Transform.

Use when: A landscape shot must fit a vertical frame, following the speaker.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| values | dict | yes |  |
| remove_effect_id | str | no | default None |
| lower_values | dict | no | Two speakers: the clip keeps the top half (values) and a silent copy on a new video track shows the bottom half with these keys.; default None |

result: effect id; reversible; goals: shorts

## clip.remove - Delete clip

Delete a clip (ripple closes the gap).

Use when: A clip is not wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| ripple | bool | no | default False |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting, clean talk

## clip.remove_many - Delete clips

Delete several clips (no ripple).

Use when: Several clips are not wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | any | yes |  |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting

## clip.remove_object - Remove the masked object

Remove the object a video clip's object mask covers (mask.object first): each frame is filled from the same place in other frames where the object is not (a clean plate; a moving camera is lined up first), and where no frame shows the background it is smoothed in (OpenCV inpaint). A picture clip takes box [x, y, w, h] (fractions) instead. A new file is rendered next to the source media and the clip switches to it; its mask and the effects that used it are switched off; the original stays in the Media Bin. new_source: media already rendered. No model, nothing downloaded. One undo. Returns the new source id.

Use when: A logo, a sign, a passer-by or a microphone should disappear from a shot or a picture.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_source | object | no | default None |
| box | list | no | default None |
| camera | str | no | one of auto, static, moving; default auto |

result: source id; reversible; goals: graphics

## clip.remove_subject_isolation - Remove subject isolation

Remove a clip's person mask and its Subject Isolation effect.

Use when: Background isolation is no longer wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |

result: nothing; reversible; goals: shorts

## clip.rename - Rename clip

Name a clip on the timeline ("" = the media name).

Use when: A clip's role should be readable on the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| name | str | yes |  |

result: nothing; reversible; goals: organize

## clip.reorder - Move clip earlier / later

Swap a clip with its neighbour on the track.

Use when: The order of two shots should change.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| direction | int | yes | one of -1, 1 |

result: nothing; reversible; goals: cutting, structure

## clip.replace_media - Replace clip media

Point one clip at new media that holds exactly its range (stabilized, reversed).

Use when: Rendered new media (stabilize, reverse) should replace a clip's media.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_source | object | yes |  |

result: source id; reversible; goals: cutting

## clip.retime_media - Re-timed media

Point a clip at re-timed media (a smooth speed ramp).

Use when: A smooth speed ramp was rendered and replaces the clip.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_source | object | yes |  |
| duration_ms | int | yes |  |

result: source id; reversible; goals: motion

## clip.ripple_trim - Ripple trim

Trim a clip and close the gap by moving later clips.

Use when: Trimming should not leave a gap.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| new_in | int | yes | range 0..86400000 |
| new_out | int | yes | range 0..86400000 |

result: nothing; reversible; goals: cutting, clean talk

## clip.roll - Roll edit

Move the cut between a clip and the next one, keeping the total length.

Use when: A cut point between two shots should move.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| boundary_ms | int | yes | range 0..86400000 |

result: nothing; reversible; goals: cutting

## clip.slide - Slide clip

Move a clip between its neighbours, which adjust their lengths.

Use when: A shot should move without leaving gaps.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| delta_ms | int | yes |  |

result: nothing; reversible; goals: cutting

## clip.slip - Slip clip

Show an earlier or later part of the source without moving the clip.

Use when: The right content is a little earlier or later in the source.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| delta_ms | int | yes |  |

result: nothing; reversible; goals: cutting

## clip.speed - Clip speed

Constant speed 25-400 %, keeping the same source span.

Use when: A moment should be slower (emphasis) or faster (boring part).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| speed | float | yes | range 0.25..4.0 |
| interpolation | str | no | one of sample, blend, flow; default None |

result: nothing; reversible; goals: cutting, shorts, motion

## clip.speed_ramp - Stepped speed ramp

Split a clip into steps whose speeds go from start to end speed.

Use when: Speed should change gradually inside one shot.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_speed | float | yes | range 0.25..4.0 |
| end_speed | float | yes | range 0.25..4.0 |
| steps | int | no | range 2..24; default 6 |

result: clip ids; reversible; goals: motion, shorts

## clip.split - Split clip

Cut a clip in two at a timeline position.

Use when: A clip must be divided to remove or move a part.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| position_ms | int | yes | range 0..86400000 |

result: new clip id; reversible; goals: cutting, clean talk

## clip.transform - Move / scale / rotate

Set position, scale, rotation or opacity of a clip.

Use when: A clip should be placed, zoomed (punch-in) or rotated.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| values | dict | yes |  |
| effect_id | str | no | default None |
| keyframe_times | dict | no | default None |
| interpolation | str | no | default linear |

result: nothing; reversible; goals: motion, shorts

## clip.trim - Trim clip

Set a clip's In and Out in source time (keep_end keeps its end in place).

Use when: A clip starts or ends at the wrong moment.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| in_ms | int | yes | range 0..86400000 |
| out_ms | int | yes | range 0..86400000 |
| keep_end | bool | no | default False |

result: nothing; reversible; goals: cutting, clean talk

## composition.update - Update composition

Replace a composition's inner project.

Use when: A nested composition was edited and should be saved back.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | any | yes |  |
| child | any | yes |  |

result: nothing; reversible; goals: structure

## counter.insert - Insert counter

An animated number counting from start to end over three quarters of duration_ms (then it holds), with thousands separators, a prefix ("$"), a suffix ("%", " km"), decimals, Western / Eastern Arabic / Urdu digits and an easing (ease_out, linear, ease_in_out), as a template instance on a new track (or track_id) at start_ms; look "clean_cards" gives it the Clean Cards motion look.

Use when: A number should count up or down on screen (subscribers, a price, a year).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| start | float | yes |  |
| end | float | yes |  |
| prefix | str | no | default  |
| suffix | str | no | default  |
| decimals | int | no | range 0..4; default 0 |
| digits | str | no | one of western, eastern, urdu; default western |
| easing | str | no | one of linear, ease_out, ease_in_out; default ease_out |
| duration_ms | int | no | range 1000..60000; default 3000 |
| start_ms | int | no | range 0..86400000; default None |
| track_id | str | no | default None |
| replace_clip_id | str | no | default None |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |

result: clip id; reversible; goals: graphics, documentary

## effect.add - Add effect

Add an effect (colour, blur, transform, keys, masks...) to a clip.

Use when: A clip needs a look or a correction.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| kind | str | yes |  |

result: effect id; reversible; goals: color, motion, graphics

## effect.apply_package - Apply effect package

Put an installed package effect ("<package id>/<effect id>") on a clip as ordinary effects in one step, with its named control values; a transition goes at the clip's start (edge "in") or end ("out").

Use when: A saved composite look, move or transition from a package should be used.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| package_effect | str | yes |  |
| controls | dict | no | default None |
| edge | str | no | one of in, out; default in |

result: group id; reversible; goals: color, motion

## effect.apply_preset - Apply effect preset

Add an effect with saved values and animation.

Use when: A saved look or move should be reused.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| kind | str | yes |  |
| params | dict | yes |  |
| keyframes | dict | yes |  |

result: effect id; reversible; goals: color, motion

## effect.bake_expression - Bake an expression

Write a value as a small formula of t (seconds), f (frame), v (the linked value) and named controls, with + - * / %, min, max, clamp, sin, cos, abs and floor. It is baked into keyframes on the frame grid and kept with the effect. An empty expression bakes the stored one again; remove forgets it and keeps the keys.

Use when: A value should wobble, pulse or follow a rule that is easier to write than to key by hand.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| expression | str | no | default  |
| remove | bool | no | default False |

result: number of keys; reversible; goals: motion, graphics

## effect.color_match - Match colour

Insert a matched Color Wheels effect first in a clip.

Use when: Two cameras look different and should match.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| params | dict | yes |  |

result: effect id; reversible; goals: color

## effect.draw_on - Draw on (reveal over time)

Add a Draw On effect that reveals the clip over time: the front crosses the graphic's box (the whole frame for a video) in the direction given, eased with a motion preset. Lines, arrows, shapes and titles draw themselves in.

Use when: A line, arrow, route, shape or title should draw itself in.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| duration_ms | int | yes | range 1..600000 |
| direction | str | no | one of left_to_right, right_to_left, top_to_bottom, bottom_to_top, clockwise, counterclockwise, from_centre; default left_to_right |
| preset | str | no | default Move |
| start_ms | object | no | default None |
| softness | float | no | range 0..200; default 4.0 |

result: effect id; reversible; goals: motion, graphics

## effect.enable - Enable / disable effect

Switch one effect off or on without deleting it.

Use when: Compare a clip with and without an effect.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| enabled | bool | yes |  |

result: nothing; reversible; goals: color

## effect.install_package - Install effect package

Install a .cutroomfx effect package (data only: composite effects and transitions made of Cutroom's own effects, with named controls) into the package library. The file is checked; a bad one is refused.

Use when: The owner chose a package file to add to the Effects browser's Packages.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| path | str | yes |  |

result: package id; not reversible

## effect.link_parameter - Link a value

Make an animatable value follow another effect's value (same or another clip) or a clip's sound level (source "audio", 0 to 1): scale times the value plus offset, delay_frames later. It is baked into keyframes on the frame grid and the link is kept, so it can be baked again.

Use when: A title's opacity should follow the music, or one layer should move with another.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| source_clip_id | str | yes |  |
| source | str | no | one of effect, audio; default effect |
| source_effect_id | str | no | default  |
| source_parameter | str | no | default  |
| scale | float | no | default 1.0 |
| offset | float | no | default 0.0 |
| delay_frames | int | no | range -100000..100000; default 0 |
| expression | str | no | default v |

result: number of keys; reversible; goals: motion, graphics

## effect.move - Move effect

Move an effect up or down in the clip's effect order.

Use when: Effects apply in the wrong order.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| direction | int | yes | one of -1, 1 |

result: nothing; reversible; goals: color

## effect.paste - Paste effects

Add copies of copied effects to a clip.

Use when: Several clips should share one look.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effects | list | yes |  |

result: nothing; reversible; goals: color

## effect.rebake - Re-bake links and expressions

Bake every stored link and expression again, on one clip or (clip_id empty) on every clip, after a linked value, the sound or a clip's length changed.

Use when: A linked value changed and the follower should catch up.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | no | default  |

result: number of values; reversible; goals: motion

## effect.remove - Remove effect

Remove an effect from a clip.

Use when: An effect is not wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: color

## effect.set_package_controls - Change package controls

Change the named controls (for example Strength) of a package effect on a clip: its effects are built again with the new values, in place.

Use when: A package effect is too strong, too weak or should look different.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| group_id | str | yes |  |
| controls | dict | yes |  |

result: nothing; reversible; goals: color, motion

## effect.set_values - Set effect values (auto-key)

Commit values like an inspector gesture, adding keys where the value is animated.

Use when: Values change at the playhead on an animated effect.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| values | dict | yes |  |
| keyframe_times | dict | no | default None |
| interpolation | str | no | default linear |

result: nothing; reversible; goals: motion

## effect.update - Change effect

Set an effect's parameters.

Use when: An effect's values should change (exposure, saturation, blur radius...).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| params | dict | yes |  |

result: nothing; reversible; goals: color, motion

## engine.render_layer - Render motion graphics layer

Render a motion graphics composition of an engine the owner installed (engine "remotion" or "hyperframes"; composition by its id, or "project/id") with its settings in props (words, #rrggbb colours, true / false) at the sequence's size and frame rate, to a transparent ProRes 4444 video, and place it at start_ms on a new "Motion graphics" video track on top, sound off. Urdu words get Noto Nastaliq Urdu unless font names another Cutroom font. The same request again reuses the file. behind_speaker: the speaker's cut-out (person mask: record, else the speaker clip's own) goes right above it, so the piece sits behind the head; no speaker or no mask leaves the piece in front. grow (1-2): the placed clip is made this much larger around the piece's own place (props x, y), so small words read. One undo. Returns {source_id, clip_id, track_id, path, seconds, engine, composition, cached, render_seconds, font, notes, cutout_clip_id when it is behind the speaker}.

Use when: A Bayan or a Short needs a professional animated lower third, title or name card made with Remotion or HyperFrames.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| engine | str | no | one of remotion, hyperframes; default remotion |
| composition | str | no | default  |
| props | dict | no | default None |
| start_ms | int | no | range 0..86400000; default 0 |
| font | str | no | one of , Noto Nastaliq Urdu, Gulzar, Noto Naskh Arabic, Amiri, Noto Sans, Amiri Quran; default  |
| behind_speaker | bool | no | default False |
| record | dict | no | default None |
| grow | float | no | range 1..2; default 1.0 |

result: motion graphics clip; reversible

## graphic.add - Add title / shape

Add a text, shape, path, noise or particles graphic on a track.

Use when: A title, caption, lower third, shape or background is needed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| graphic | object | yes |  |
| track_id | str | yes |  |
| start_ms | int | no | default None |
| duration_ms | int | no | default 5000 |
| name | str | no | default Title |

result: clip id; reversible; goals: graphics, captions, shorts

## graphic.adjustment_layer - Adjustment layer

A new top video track holding an adjustment clip: its effects change everything beneath.

Use when: One look (colour, blur) should apply to several clips at once.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| start_ms | int | yes | range 0..86400000 |
| duration_ms | int | no | default 5000 |

result: clip id; reversible; goals: color

## graphic.insert_motion_overlay - Add motion overlay

Place a ready motion overlay over the footage at start_ms for duration_ms, on a "Motion overlay" video track on top (or track_id): preset icon_glow (an icon from motion.assets_search by asset_id pops in, a soft glow pulses round it), light_sweep (a soft band of light sweeps across once; asset_id: a light picture instead), asset (a Lottie animation, icon or picture of the library by asset_id) or text_pop (a few words pop in with a glow). The training batch's ready presets (motion_presets.py): pill_label (text: 1-4 words in a rounded pill; items: a stack of 2-4 pills that build in 0.4-0.9 s apart; mode dark or accent; asset_id: an optional line icon), info_card (a floating app-style card: title and 1-5 rows in items; mode rows, or checklist: each row's box fills and a tick pops 0.6-1.2 s apart), photo_card (image: a PNG / JPEG file or a picture or video of the Media Bin by its source id, image_ms: the still's time in a video; a card with a soft shadow, a small tilt and a pop-in; mode full fills the frame; text: a key word), message_bubble (text types in after three dots; title: the name; mode question from the left, answer from the right, or comment_box: the ending 'comment KEYWORD' box with a send arrow), grid_stage (a full-screen stage in the look's colours with a faint grid, mode dots: dots; text: the headline, title: a small line above), device_frame (a plain phone frame holding image; text: a line under it) and drawn_underline (a hand-drawn line drawn on under a word at x / y; mode marker: a highlighter stroke; text: the word, not drawn - Urdu draws right to left). Sizes (size; 0 = the preset's own): pill height 0.075, card width 0.8, photo width 0.62, bubble text 0.045, comment box height 0.1, headline 0.11, phone width 0.52, line width 0.32. An Arabic quotation (a verse, a hadith) is never put in a pill, card or bubble. Colours, fonts and timing come from the motion look (look; "" = Clean Cards); color #RRGGBB changes the main colour. x / y: the middle as shares of the frame (-1: the preset's place); size: a share of the shorter side (0: the preset's). Never over a protected part (recitation, quotations). One undo. Returns {clip_id, track_id, source_id, preset, look, layers, asset, seconds}. The UI animations (OWNER_REQUESTS 114): object_sticker (asset_id: an 'object' picture of the library such as fluent-3d:hot-beverage on a round shape, mode square; items: 1-3 labels that pop in beside it; size: the shape 0.5), progress_line (a bar that fills to value 0-1 with its label in title or text and the percent counting up; mode thin: a thin line across the frame filling over the whole time), timer_ring (a ring that fills over the time or to value; text in the middle, mode countdown: the seconds count down; title under it), step_counter (steps 1 - 2 - 3 on a line that light up in turn; items: 2-6 step names; mode current: value is the step that lights now), number_ring (text: a number such as 300 or 70% slams in inside a ring that draws on to value; mode count: it counts up from 0; title: a line above), icon_row (asset_ids: 3-6 icons pop in one by one on tiles, earlier ones dim; items: labels; mode grid), orbit_icons (asset_ids: 0-6 icons, none = coloured dots, turning round a circle at x / y with width size - the same as layout.speaker speaker_circle by default; text above, title below; mode ring: also the circle's ring), echo_stack (text: one short phrase in a fading stack; mode blur), text_sequence (items: 2-4 phrases one after another; mode stack), word_wall (items: 2-12 words appear as they are said; mode list, numbered or pills), cross_out (a cross over the word at x / y, mode strike or check; text: the word; asset_id: a flat cross icon instead), name_tag_sticker (text: the name, title: the line under it; mode dark; also kept as the 'Name tag sticker' library template) and falling_assets (mode paper, petals or light: a looping asset video over the footage; asset_id: another 'particles' video; blur 0-1). The animation library (glass cards, charts, pointers; motion.anim_presets gives each one's words, value and when to use it): serif_keyword, lower_third, quote_card, stat_card, compare_bars, bar_chart, line_chart, rating_stars, price_tag, specs_card, callout_pointer, spotlight, location_pin, quiz_card, pros_cons, news_banner, podcast_speaker, follow_card, hadith_card, prayer_times, geometric_frame.

Use when: A spoken key word should get a glowing icon, a moment needs a light sweep or a ready animated asset, or a few words should pop on screen - heavy motion graphics over the real footage, fast to export. Also: a list the speaker counts (pill_label items), a fact or steps (info_card, checklist), the thing named (photo_card), a question someone asked or the ending call to action (message_bubble, comment_box), a chapter turn (grid_stage), a page or post (device_frame), the one word a sentence is about (drawn_underline). And the UI animations: the thing named as a 3D object (object_sticker), how far or how long (progress_line, timer_ring), numbered steps (step_counter), a big figure (number_ring), a row of things (icon_row), many tools or ideas round the speaker (orbit_icons), one phrase to stress (echo_stack), a feeling that changes (text_sequence), a long list (word_wall), an old figure or a wrong idea (cross_out), a person's name (name_tag_sticker), a soft calm moment (falling_assets).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| preset | str | no | one of icon_glow, light_sweep, asset, text_pop, pill_label, info_card, photo_card, message_bubble, grid_stage, device_frame, drawn_underline, object_sticker, progress_line, timer_ring, step_counter, number_ring, icon_row, orbit_icons, echo_stack, text_sequence, word_wall, cross_out, name_tag_sticker, falling_assets, serif_keyword, lower_third, quote_card, stat_card, compare_bars, bar_chart, line_chart, rating_stars, price_tag, specs_card, callout_pointer, spotlight, location_pin, quiz_card, pros_cons, news_banner, podcast_speaker, follow_card, hadith_card, prayer_times, geometric_frame; default icon_glow |
| start_ms | int | no | range 0..86400000; default 0 |
| duration_ms | int | no | range 200..60000; default 2500 |
| asset_id | str | no | default  |
| text | str | no | default  |
| x | float | no | range -1..1; default -1.0 |
| y | float | no | range -1..1; default -1.0 |
| size | float | no | range 0..2; default 0.0 |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |
| track_id | str | no | default  |
| items | list | no | default None |
| title | str | no | default  |
| image | str | no | default  |
| image_ms | int | no | range 0..86400000; default 0 |
| mode | str | no | one of , dark, accent, rows, checklist, card, full, question, answer, comment_box, grid, dots, phone, line, marker, circle, square, bar, thin, fill, countdown, turn, current, slam, count, row, orbit, ring, fade, blur, swap, stack, list, numbered, pills, cross, strike, check, note, paper, petals, light, focus, rise, glass, spark, label, pin, options, true_false, columns, banner, live, wave, hadith, dua, frame; default  |
| asset_ids | list | no | default None |
| value | float | no | range -1..6; default -1.0 |
| blur | float | no | range 0..1; default 0.0 |

result: motion overlay clip; reversible; goals: graphics, motion, shorts

## graphic.insert_ui_moment - Add UI moment

Place a named, reusable UI moment over the footage at start_ms for duration_ms as a motion overlay clip on a free "Motion overlay" track (or track_id); params fill it in (texts, numbers, counts, colours, timing; Urdu works in every text). Moments: value_ring (a big number counting inside a ring that draws on; from, to, prefix, suffix, label, letters round the ring, pill, ring 0-1, warn_ms turns it red), media_card (a dark glass card of a video: kicker, titles that change, subtitle, stats - the first counts, the second stays), paper_fall (paper notes fly across; wipe: the last one fills the frame), link_rows (a person node, a dotted line, 1-5 rows {title, note, badge}), count_grid (a number counting up with a blue dot grid and axis labels), phone_stage (a full-screen stage with a generic profile page in a phone and words above it; lines {text, at_ms, serif, word_ms}), notice_stack (an inbox header and 1-5 message rows {name, text, tag}), day_grid (a calendar of days filling in the accent; title, days, columns, filled), card_row (a row of 2-6 video cards with captions under them and a counter), inverted_word (one word in dark capitals in a light box: BUT, LEKIN, STOP), select_line (a selection line drawn under a phrase) and word_captions (captions that build word by word with a key word in a cream italic serif; cards {start_ms, end_ms, words [[word, at_ms]], key, key_place}). Every moment also takes x, y (its middle, shares of the frame), size and accent. An Arabic quotation is never put in a moment. In an Islamic video it never covers a protected part (recitation, a verse, a hadith, a dua). One undo. Returns {clip_id, track_id, source_id, moment, layers, seconds}.

Use when: A spoken claim should get its own picture like a pro Short: a number (value_ring, count_grid), wasted effort (media_card), people or steps (link_rows), messages or questions (notice_stack), a challenge or Ramadan's days (day_grid), a series (card_row), a page or brand (phone_stage), the turn word (inverted_word), a term (select_line), and the captions (word_captions).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| moment | str | yes | one of value_ring, media_card, paper_fall, link_rows, count_grid, phone_stage, notice_stack, day_grid, card_row, inverted_word, select_line, word_captions |
| start_ms | int | no | range 0..86400000; default 0 |
| duration_ms | int | no | range 200..600000; default 2500 |
| params | dict | no | default None |
| track_id | str | no | default  |

result: motion overlay clip; reversible; goals: graphics, motion, shorts

## graphic.update - Change title / shape

Change a graphic's text, look or geometry.

Use when: A title's words, font, colour or position should change.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| graphic | object | yes |  |
| name | str | no | default None |

result: nothing; reversible; goals: graphics, captions

## keyframe.clear_animation - Stop animating

Remove a parameter's animation, keeping its value at a time.

Use when: A parameter should be constant again.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| time_ms | int | yes |  |

result: nothing; reversible; goals: motion

## keyframe.motion_personality - Apply a motion personality

Give titles and graphics one way of moving: Calm (slow, soft), Energetic (fast with a small overshoot), Documentary (plain, unhurried), Playful (bouncy), Premium (quick start, long glide) or Corporate (even). Moves in a clip's first half get the entrance curve, moves in its second half the exit curve, their timing follows the personality's tempo, and several clips enter one after another. A clip with no animation gets a fade in and out (unless add_missing is false). Returns the personality, clips and keys changed.

Use when: A video's titles and graphics should move in one consistent style (the channel's or the video's mood).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | list | yes |  |
| personality | str | yes | one of Calm, Energetic, Documentary, Playful, Premium, Corporate |
| add_missing | bool | no | default True |

result: personality, clips and keys; reversible; goals: motion, graphics, shorts

## keyframe.motion_preset - Animate with a motion preset

Move a parameter from one value to another with a named easing: Enter (lands with a small overshoot), Exit (pulls back, then leaves), Move (glides), Back-out (overshoots and settles); the plain and overshoot curve presets too. The preset's own length is used unless duration_ms is given.

Use when: A title or layer should appear, leave or move naturally without hand-made keys.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| preset | str | yes | one of Enter, Exit, Move, Back-out, Back Out, Back In, Back In / Out, Linear, Ease, Ease In, Ease Out, Ease In / Out |
| from_value | float | yes |  |
| to_value | float | yes |  |
| start_ms | int | yes |  |
| duration_ms | object | no | range 1..600000; default None |

result: nothing; reversible; goals: motion, graphics, shorts

## keyframe.move - Move keyframe

Move one keyframe in time.

Use when: An animation key is early or late.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| old_time_ms | int | yes |  |
| new_time_ms | int | yes |  |

result: nothing; reversible; goals: motion

## keyframe.remove - Remove keyframe

Remove one keyframe.

Use when: One key of an animation is wrong.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| time_ms | int | yes |  |

result: nothing; reversible; goals: motion

## keyframe.replace - Replace keyframes

Whole keyframe lists for parameters (tracking data).

Use when: Motion tracking or a generator produced keys for a parameter.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| keyframes | dict | yes |  |
| interpolation | str | no | default linear |

result: nothing; reversible; goals: motion

## keyframe.set - Set keyframe

Add or replace a keyframe of an animatable parameter.

Use when: A value should change over time (zoom, fade, position).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| time_ms | int | yes |  |
| value | float | yes |  |
| interpolation | str | no | default linear |
| curve | list | no | default None |

result: nothing; reversible; goals: motion, shorts

## keyframe.spring - Animate with a spring

A parameter springs from one value to another like a damped spring (one key per frame until it settles): stiffness pulls to the target, damping takes the bounce away, mass slows it.

Use when: A pop, a bounce or a natural landing is wanted (a logo that pops in, a counter that snaps to its value).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| effect_id | str | yes |  |
| parameter | str | yes |  |
| from_value | float | yes |  |
| to_value | float | yes |  |
| start_ms | int | yes |  |
| stiffness | float | no | range 1..10000; default 170.0 |
| damping | float | no | range 0..1000; default 26.0 |
| mass | float | no | range 0.01..100; default 1.0 |
| velocity | float | no | default 0.0 |
| duration_ms | object | no | range 1..600000; default None |

result: number of keys; reversible; goals: motion, graphics

## keyframe.stagger - Stagger layers

Make several layers' animations start one after another: every keyframe of each clip moves later by its offset, step_ms apart, in the chosen order (forward, reverse, centre, edges, random).

Use when: Words, bullet points or shapes should enter one after another.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_ids | list | yes |  |
| step_ms | int | yes | range 0..600000 |
| order | str | no | one of forward, reverse, centre, edges, random; default forward |
| seed | int | no | default 1 |

result: offsets; reversible; goals: motion, graphics

## kinetic.insert - Insert kinetic type

The words of a text (at most 36) appearing one by one (by "word") or line by line ("line") with the personality pop, slide, typewriter or drop, timed to word_times ([[start_ms, end_ms], ...] from the clip's start, one per word - a caption's word times) when given, else evenly over duration_ms; a template instance on a new track (or track_id) at start_ms; look "clean_cards": the Clean Cards motion look's headline font (Urdu in its Nastaliq) and colours. Every word's text is one of the instance's values.

Use when: A title or a spoken line should come in word by word, as in Shorts and reels.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| text | str | yes |  |
| personality | str | no | one of pop, slide, typewriter, drop; default pop |
| by | str | no | one of word, line; default word |
| duration_ms | int | no | range 1000..60000; default 4000 |
| word_times | list | no | default None |
| start_ms | int | no | range 0..86400000; default None |
| track_id | str | no | default None |
| replace_clip_id | str | no | default None |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |

result: clip id; reversible; goals: graphics, shorts, captions

## layer.group - Group layers

Group picture layers under one parent for shared motion.

Use when: Several layers (a title and its box) should move together.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | any | yes |  |
| clip_ids | any | yes |  |

result: group id; reversible; goals: graphics, motion

## layer.nest - Nest layers

Turn layers into one composition clip.

Use when: A complex arrangement should act as one clip.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | any | yes |  |
| clip_ids | any | yes |  |

result: clip id; reversible; goals: structure, graphics

## layer.parent - Set parent

Attach a layer to a parent layer (it follows the parent's motion).

Use when: A layer should follow another's movement.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | any | yes |  |
| parent_id | any | no | default  |
| keep_world | any | no | default False |

result: nothing; reversible; goals: motion

## layer.ungroup - Ungroup

Dissolve a layer group, keeping each layer's animation.

Use when: A group should become separate layers again.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| group_id | any | yes |  |

result: nothing; reversible; goals: graphics

## layout.band - Band framing

A wide picture as a band across the frame, from start_ms (-1: the clip's start) for duration_ms (0: to the clip's end): size x the picture's fitted size, its middle at band_y; around it background blur (its own copy, enlarged, blurred and darker) or stage (the look's colours with an accent edge); title above the band, text under it. Returns {band_clip_id, blurred_clip_id, words_clip_id, band}.

Use when: A landscape talk becomes a Short without cropping the speaker, or B-roll and quotes need room for words.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | no | range -1..86400000; default -1 |
| duration_ms | int | no | range 0..86400000; default 0 |
| background | str | no | one of blur, stage; default blur |
| band_y | float | no | range 0.2..0.8; default 0.5 |
| size | float | no | range 0.6..1.4; default 1.0 |
| title | str | no | default  |
| text | str | no | default  |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: the band; reversible; goals: shorts, graphics

## layout.cutout_sticker - Cut-out sticker

A still of the speaker (at at_ms; the start when -1) cut out by the person mask, with a white stroke and a soft shadow, pops in as a tilted sticker at x / y (shares of the frame), size of the frame's height high, from start_ms for duration_ms, over the footage (stage none) or a stage in the look's colours. name: a name tag under it (name_title its small line; name_tag_preset the overlay preset, name_tag_sticker when Cutroom has it). image: a PNG cut-out to use instead of the still. black_and_white: a grey sticker. The clip needs a person mask (Isolate Subject) or the person model. Returns {clip_id, track_id, source_id, sticker, look}.

Use when: The speaker or a guest is introduced, or a moment should feel playful and designed (1-2 s, once in a Short).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| duration_ms | int | no | range 500..60000; default 1800 |
| at_ms | int | no | default -1 |
| x | float | no | range 0..1; default 0.5 |
| y | float | no | range 0..1; default 0.45 |
| size | float | no | range 0.1..1; default 0.62 |
| tilt | float | no | range -20..20; default -4.0 |
| stage | str | no | one of none, stage; default none |
| stroke | float | no | range 0..0.08; default 0.03 |
| black_and_white | bool | no | default False |
| name | str | no | default  |
| name_title | str | no | default  |
| name_tag_preset | str | no | default  |
| image | str | no | default  |
| record | dict | no | default None |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: sticker clip; reversible; goals: graphics, shorts

## layout.focus_box - Card over a blurred copy

From start_ms for duration_ms the shot glides into a rounded card (size of the frame's width, at x / y) over a blurred (blur px), darker (dim) copy of itself, with a soft shadow and a thin light edge; text: a line under the card. In a tall frame the card is a little taller than wide and the picture fills it with the face (face_x) in the middle. It glides back to the full frame at the end. Returns {card_clip_id, blurred_clip_id, edge_clip_id, track_id}.

Use when: Words should appear under the speaker with clean space, without a new picture (about 2 s).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| duration_ms | int | no | range 500..60000; default 2500 |
| size | float | no | range 0.4..0.95; default 0.8 |
| x | float | no | range 0..1; default 0.5 |
| y | float | no | range 0..1; default 0.4 |
| blur | float | no | range 0..30; default 26.0 |
| dim | float | no | range 0..0.8; default 0.35 |
| text | str | no | default  |
| face_x | float | no | range 0..1; default 0.5 |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: the card; reversible; goals: graphics, motion, shorts

## layout.make_room - Make room for text

The speaker glides to one side (side down, left, right or up) by amount of the frame in 400 ms, stays while words go in the free part, and glides back at the end; panel stage slides a panel in the look's colours with an accent edge into the free part (none: it stays empty). With a person mask (the clip's or record) and masked the head stays in front of the panel. Returns {effect_id, panel_clip_id, cutout_clip_id, side, move}.

Use when: Text, a list or a card needs room and the speaker should stay in view (1.5-3 s).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| duration_ms | int | no | range 500..60000; default 2500 |
| side | str | no | one of down, left, right, up; default down |
| amount | float | no | range 0.1..0.6; default 0.35 |
| panel | str | no | one of stage, none; default stage |
| record | dict | no | default None |
| masked | bool | no | default True |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: the move; reversible; goals: graphics, motion, shorts

## layout.new_background - New background behind the speaker

From start_ms for duration_ms the speaker stands in front of a new background: a picture or a clip of the Media Bin (background; backgrounds: up to 6 that take turns) or a stage in the look's colours (stage stage or grid), while the speaker's cut-out (person mask, soft edge, soft shadow) stays on top. The clip needs a person mask (Isolate Subject) unless record is given. Returns {cutout_clip_id, background_clip_ids, track_id}.

Use when: Places, examples or a list should show behind the speaker without leaving the talk (0.5-1.5 s each picture).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| duration_ms | int | no | range 500..60000; default 3000 |
| background | str | no | default  |
| backgrounds | list | no | default None |
| stage | str | no | one of stage, grid; default stage |
| record | dict | no | default None |
| feather | float | no | range 0..40; default 2.0 |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: the cut-out and background clips; reversible; goals: graphics, shorts

## layout.speaker - Speaker layout

Make room for words while the speaker keeps talking, from start_ms for duration_ms (inside the speaker's video clip clip_id): layout speaker_circle (the footage shrinks into a circle with a ring in the accent colour, a stage in the look's colours around it), speaker_bottom (the footage moves down, a panel fills the top) or speaker_side (the footage moves into a card on one side). It moves there in 400 ms and back at the end. text: the headline on the free side, title: a small line above it, items: up to 5 pills under it. face_x / face_y: where the face is in the frame (shares; from the video map) so it stays in view. Colours and fonts from the motion look (look); color #RRGGBB changes the accent. Never over a protected part (recitation, quotations). One undo. Returns {clip_id, track_id, source_id, effect_id, layout, look, layers, move, seconds}.

Use when: A list or an explanation needs most of the frame but the speaker should stay in view (the face in a circle, the speaker at the bottom or on one side) - 1.5-3 s, a few times in a Short.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| layout | str | no | one of speaker_circle, speaker_bottom, speaker_side; default speaker_circle |
| start_ms | int | no | range 0..86400000; default 0 |
| duration_ms | int | no | range 1000..60000; default 3000 |
| text | str | no | default  |
| title | str | no | default  |
| items | list | no | default None |
| face_x | float | no | range 0..1; default 0.5 |
| face_y | float | no | range 0..1; default 0.36 |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: speaker layout clip; reversible; goals: graphics, motion, shorts

## layout.split - Split screen

From start_ms for duration_ms the frame is split (direction top_bottom or side_by_side) into 2 parts (3 with other_2): the speaker in the first part (speaker_first; else the last) with the face (face_x / face_y) in its middle, other (and other_2) - a picture or a clip of the Media Bin, from other_in_ms - in the others, sliding in and out in 400 ms; line: a thin line between the parts; pop_out: the speaker's cut-out on top so the head overlaps the line (needs a person mask). Returns {effect_id, other_clip_ids, line_clip_id, cutout_clip_id, direction, parts, speaker_move}.

Use when: An example, a comparison or a before / after should show beside the speaker (2-3 s, held while cards change).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | yes | range 0..86400000 |
| duration_ms | int | no | range 500..60000; default 3000 |
| other | str | no | default  |
| other_2 | str | no | default  |
| direction | str | no | one of top_bottom, side_by_side; default top_bottom |
| speaker_first | bool | no | default True |
| other_in_ms | int | no | range 0..86400000; default 0 |
| face_x | float | no | range 0..1; default 0.5 |
| face_y | float | no | range 0..1; default 0.36 |
| line | bool | no | default True |
| pop_out | bool | no | default False |
| record | dict | no | default None |
| look | str | no | one of , clean_cards, glass_blue, warm_orange, mono_gold, fresh_green; default  |
| color | str | no | default  |

result: the split; reversible; goals: graphics, shorts

## layout.stacked - Stacked layout (face on top, content below)

A tall Short from ONE wide recording with a person: the face part of the clip on top (top of the frame's height, 0.4) and the content part of the SAME clip below (the screen, the slides, the rest of the frame), both filling their part with nothing stretched, from start_ms (-1: the clip's start) for duration_ms (0: to the clip's end). face: the face box [x, y, w, h] as shares of the picture; or faces: face samples [at_ms, x, y, w, h] over time (at_ms on the timeline; from the face map or the reframe's face track) - the top part follows the face. face_room: how many face heights the top part shows (2.5: head and shoulders). content: a box [x, y, w, h] (shares of the picture) or auto (the largest side away from the face and the room the top part shows round it). fit: cover (the content fills its part; the sides of a wide box are cut) or whole (all of the box shows, its blurred, darker copy fills the rest - for slides and screens that must be read whole). line: a thin line between the parts (color #RRGGBB, white). Needs a tall frame. On the whole clip the clip itself becomes the top part (its Transform and Crop are replaced); on a part of it a silent copy does. Never over a protected part (recitation). One undo. Returns {face_clip_id, content_clip_id, backing_clip_id, line_clip_id, top, split_y, content, fit, face_keys, face_move, content_move}.

Use when: A landscape recording with a webcam corner, a podcast or a talk with slides becomes a vertical Short and both the face and the screen or slides should stay readable.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| start_ms | int | no | range -1..86400000; default -1 |
| duration_ms | int | no | range 0..86400000; default 0 |
| top | float | no | range 0.25..0.6; default 0.4 |
| face | list | no | default None |
| faces | list | no | default None |
| content | object | no | auto, or a box [x, y, w, h] as shares of the picture; default auto |
| face_room | float | no | range 1.5..6; default 2.5 |
| fit | str | no | one of cover, whole; default cover |
| line | bool | no | default True |
| color | str | no | default  |

result: the face and content parts; reversible; goals: shorts

## map.insert - Insert map

An animated documentary map as a template instance on a new track (or track_id) at start_ms for duration_ms: the region (a preset arabia, hejaz, middle_east, south_asia, muslim_world, world, a box [west, south, east, north] in degrees, or the countries in frame_countries), highlight countries (names or {"country", "color"}), pins (place names such as "Makkah" or {"lat", "lon", "label"}; labels in language ur, ar or en, shaped right to left), routes (lists of stops) that draw themselves over route_ms along the great circle or straight, each pin popping in when its route reaches it, and the camera moving in (camera_to "route", a box or countries) with the easing preset. Pins are named points only: no pictures, never people; holy places only as named pins.

Use when: A journey or a historical place in a Bayan or documentary should be shown on a map (the Hijrah from Makkah to Madinah, a scholar's travels, where a city lies).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| region | object | no | default None |
| frame_countries | list | no | default None |
| highlight | list | no | default None |
| pins | list | no | default None |
| routes | list | no | default None |
| camera_to | object | no | default  |
| route_kind | str | no | one of great_circle, straight; default great_circle |
| easing | str | no | one of Move, Ease In / Out, Ease Out, Ease, Linear, Enter; default Move |
| language | str | no | one of ur, ar, en; default en |
| title | str | no | default  |
| duration_ms | int | no | range 500..600000; default 8000 |
| route_ms | int | no | range 500..20000; default 3000 |
| camera_ms | int | no | range 300..20000; default 2500 |
| style | str | no | one of dark, light; default dark |
| start_ms | int | no | range 0..86400000; default None |
| track_id | str | no | default None |
| replace_clip_id | str | no | default None |

result: clip id; reversible; goals: graphics, documentary

## marker.add - Add marker

Add a named marker at a timeline position; it may have a colour, a length (0 = a point, more = a range from the position) and a comment.

Use when: A moment should be remembered (a chapter, a note).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| position_ms | int | yes | range 0..86400000 |
| name | str | yes |  |
| color | str | no | one of purple, red, orange, yellow, green, cyan, blue, pink; default purple |
| duration_ms | int | no | range 0..86400000; default 0 |
| comment | str | no | default  |

result: marker id; reversible; goals: organize, documentary

## marker.add_from_cues - Markers from cues

Turn caption cues into timeline markers.

Use when: Cue times (chapters, quotes) should be marked on the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| cues | list | yes |  |

result: markers added; reversible; goals: organize, documentary

## marker.remove - Remove marker

Delete a marker.

Use when: A marker is no longer needed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| marker_id | str | yes |  |

result: nothing; reversible; goals: organize

## marker.update - Edit marker

Change a marker's name, colour, length (0 = a point, more = a range) and comment in one step; a value left out stays as it is.

Use when: A marker should say more, stand out in another colour, or cover a stretch of time.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| marker_id | str | yes |  |
| name | str | no | default None |
| color | str | no | one of purple, red, orange, yellow, green, cyan, blue, pink; default None |
| duration_ms | int | no | range 0..86400000; default None |
| comment | str | no | default None |

result: nothing; reversible; goals: organize, documentary

## mask.object - Mask an object

Mask the object at a point (x, y as fractions of the clip's picture, 0..1) or in a box [x, y, w, h] at a sequence time inside the clip, follow it through the whole clip (no model: GrabCut on key frames every every_n frames, tracking between; for subject, a click on a person uses the person model's mask of that person when it is installed), and attach the mask with an effect that uses it: blur_object (blur inside: a face, a number plate), recolour_object (hue / saturation inside) or subject (blur, dim or remove what is around it). record: a mask already made; without it the clip is followed now. One undo. Returns the effect id.

Use when: A face, a number plate or a logo should be blurred, an object recoloured, or a title put behind a product.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| time_ms | int | no | range 0..86400000; default None |
| x | float | no | range 0..1; default None |
| y | float | no | range 0..1; default None |
| box | list | no | default None |
| record | dict | no | default None |
| effect | str | no | one of blur_object, recolour_object, subject; default blur_object |
| every_n | int | no | one of 1, 2, 3, 5, 10, 15; default 5 |

result: effect id; reversible; goals: graphics, color, shorts

## media.add - Add media

Add a probed media file (video, sound, picture) to the Media Bin.

Use when: New footage, music or pictures are needed in the project.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source | object | yes |  |

result: source id; reversible; goals: organize

## media.attach_transcript - Attach transcript

Attach source-time transcript cues (and word timings) to a media item for search, cuts and captions.

Use when: A transcript (SRT / VTT / Whisper) belongs to this media.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| cues | any | yes |  |
| words | any | no | default None |

result: nothing; reversible; goals: captions, clean talk

## media.generate - Generate B-roll picture

A B-roll picture (or a short video draft) made by Gemini with the owner's key, after the generation gate (never prophets, Companions, angels, the Divine, the Hereafter, real holy places, text, music, recitation changes, lip sync or avatars; people and animals blocked by default) and an estimate held to the video's budget; only for a Paid or Mixed video. quality "draft" is the cheap one (a 1K picture, 360p video); draft_id makes that draft final and switches its clips. The result is checked for letters and faces, saved in the asset library with the licence "Generated" and its provenance (model, prompt, date), and placed at at_ms on a free video track, sound off, never over recitation. library_id places one already made. One undo. Returns {source_id, clip_id, switched, library_id, kind, quality, model, usd, notes}.

Use when: A Bayan or documentary needs a calm sky, sea, desert, pattern or texture shot that the owner's library and free stock do not have (Picture and Motion > Generate B-roll Picture...).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| prompt | str | no | default  |
| kind | str | no | one of image, video; default image |
| quality | str | no | one of draft, final; default draft |
| aspect | str | no | one of 16:9, 9:16, 1:1; default 16:9 |
| seconds | int | no | range 3..8; default 5 |
| at_ms | int | no | range -1..86400000; default -1 |
| place | bool | no | default True |
| draft_id | str | no | default  |
| library_id | str | no | default  |

result: generated media; reversible

## media.label - Colour label

Give media a colour label (also colours its clips); "" clears.

Use when: Media should be grouped visually (interviews, B-roll, music).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_ids | any | yes |  |
| label | str | yes |  |

result: nothing; reversible; goals: organize

## media.move_to_bin - Move to bin

Put media in a Media Bin folder such as Interviews/Day 1.

Use when: The Media Bin needs folders.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_ids | any | yes |  |
| path | str | yes |  |

result: bin path; reversible; goals: organize

## media.protect_ranges - Protected ranges

Store source ranges Auto Edit must never cut (recitation, quotations, key statements).

Use when: Some moments of a recording must survive any automatic edit.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| ranges | any | yes |  |

result: nothing; reversible; goals: clean talk, cutting

## media.relink - Relink media

Point a media item at a moved or renamed file, keeping clip timing.

Use when: A file was moved or renamed and shows as missing.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| new_source | object | yes |  |

result: nothing; reversible; goals: organize

## media.rename - Rename media

Rename a Media Bin item in this project (the file keeps its name).

Use when: A media name should say what it shows.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| name | str | yes |  |

result: nothing; reversible; goals: organize

## media.search_semantic - Find shots

Find shots in the Media Bin (and the asset library, once the window has opened Find Shots) by what they show: the picture model's scores on the shots already indexed, in any language it knows; without the model by names, folders, tags and spoken words, at a lower score and with a note. Returns {"hits": ranked shots (name, source_id or asset_id, start_ms / end_ms / key_ms in the media, score, method, why, licence), "method", "note"}. Changes nothing.

Use when: A shot that shows something (a mosque, a river, hands writing) is needed from the footage.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| text | str | yes |  |
| top | int | no | range 1..100; default 10 |

result: ranked shots; not reversible; goals: organize, documentary

## media.set_range - Source In / Out

Set the In and Out of a media item for insert / overwrite.

Use when: Only part of a source should be placed on the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_id | str | yes |  |
| in_ms | int | yes | range 0..86400000 |
| out_ms | int | yes | range 0..86400000 |

result: nothing; reversible; goals: cutting

## memory.forget - Forget memory

Forget a memory; its effect is gone from the next run (the history keeps it for rollback).

Use when: A memory is wrong or no longer wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| memory_id | str | yes |  |

result: memory id; not reversible

## memory.remember - Remember this

Remember something the owner says: a name's spelling, a person and title, a term, a dislike.

Use when: The owner tells Vidu something to remember for later edits.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| text | str | yes |  |
| kind | str | no | default note |
| data | dict | no | default None |
| tags | list | no | default None |
| project_only | bool | no | default False |

result: memory id; not reversible

## motion.anim_presets - Find ready animations

List the animation library's ready presets for graphic.insert_motion_overlay (quote_card, stat_card, compare_bars, bar_chart, line_chart, rating_stars, price_tag, specs_card, callout_pointer, spotlight, location_pin, quiz_card, pros_cons, news_banner, podcast_speaker, follow_card, serif_keyword, lower_third; in an Islamic video also hadith_card, prayer_times, geometric_frame) with their knowledge cards: when, when not, why, where, how (size, place, timing), notes by kind of video, what goes with it and the limits. words: what the moment needs (price, rating, growth, name, quiz); the best matches first (limit). kind: the kind of video, to show its own note. Returns {"presets": [{preset, what, modes, when, not_when, why, where, how, by_kind, pairs_with, limits}], "total", "note"}. Changes nothing.

Use when: A plan needs a ready animation for a number, a chart, a price, a quote, a name, a place, a quiz or an ending, and should pick the right preset and its words instead of designing one.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| words | str | no | default  |
| kind | str | no | one of , bayan_long, bayan_short, family_moment, motion_explainer, recitation, other; default  |
| limit | int | no | range 1..30; default 8 |

result: ready animations; not reversible; goals: graphics, motion

## motion.asset_fetch - Get a motion asset

Bring one motion asset (an id from motion.assets_search) into Cutroom's cache: downloaded the first time from its pinned source and checked against its SHA-256, offline after that. Returns {id, path, sha256, size, cached, name, category, format, licence, credit, source}. The project does not change; place the file with the usual commands.

Use when: A chosen motion asset is needed as a file before it is placed on the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| asset_id | str | yes |  |

result: cached file; not reversible; goals: graphics, motion

## motion.asset_import - Import a motion asset I downloaded

Add a file the owner downloaded by hand (Lordicon, LottieFiles, Sonniss, Mixkit Free, Zapsplat, Pixabay sounds, YouTube Audio Library or another site) to the motion asset library: copied into the cache with where it is from, its licence and its credit word for word (Publishing adds the credit to the description). Refused: BBC sound effects, Mixkit Restricted clips, a non-commercial licence, files the content filter keeps out. Returns the new asset like motion.asset_fetch.

Use when: The owner downloaded an animated icon, a sound or a clip himself and wants to use it like the library's.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| path | str | yes |  |
| source | str | yes | one of lordicon, lottiefiles, sonniss, mixkit, zapsplat, pixabay-sfx, youtube-audio-library, other |
| licence | str | no | default  |
| credit | str | no | default  |
| url | str | no | default  |
| name | str | no | default  |
| category | str | no | one of , icon, lower_third, callout, arrow, transition, infographic, accent, light_leak, particles, scene, caption_style, sfx, font; default  |

result: cached file; not reversible

## motion.assets_search - Find motion assets

Search Cutroom's library of ready-made motion assets (about 17 000, all free to use on a monetised channel) by words and category: icon, lower_third, callout, arrow, transition, infographic, accent, light_leak, particles, scene, caption_style, sfx (soft whooshes, pops, clicks, paper and card sounds) or font. Words the owner says (family, time, prayer, light, Urdu words too) find their symbols. Brand buttons (YouTube, Instagram) only with include_brand; tonal sounds only with include_borderline; online true adds Pexels / Pixabay clips with the owner's own key. Returns {"hits": [{id, name, category, source, licence, credit, format, tags, duration_ms, aspect, colour_slots, text_slots, flags, description, installed}], "total", "categories", "note"}. Changes nothing.

Use when: A plan needs an icon for a spoken key word, a lower third, a callout, a transition, a light leak or a soft sound effect: pick a ready-made asset instead of designing one.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| query | str | no | default  |
| category | str | no | one of , icon, lower_third, callout, arrow, transition, infographic, accent, light_leak, particles, scene, caption_style, sfx, font; default  |
| source | str | no | default  |
| aspect | str | no | one of , 16:9, 9:16, 1:1, 4:5, wide, tall, any; default  |
| limit | int | no | range 1..100; default 12 |
| include_brand | bool | no | default False |
| online | bool | no | default False |
| include_borderline | bool | no | default False |

result: motion assets; not reversible; goals: graphics, motion

## multicam.cut_to_angle - Cut to angle

From a time on, show only the angle on one track.

Use when: A multicam edit should switch to another camera.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | str | yes |  |
| at_ms | int | yes |  |
| picture_only | bool | no | default False |

result: clip ids; reversible; goals: multicam

## multicam.follow_speakers - Follow speakers

Multicam that follows the conversation: at each speaker's turn (from the clip's recording) cut to that speaker's camera angle through multicam.cut_to_angle. angles maps a speaker number (from 1, as text) to the video track of their angle; where two speakers overlap, or a speaker has no angle, the wide_track_id angle when given. No shot is shorter than min_shot_ms (a sooner cut waits, or is left out when the turn is over by then). Cuts fall on frames. One undo. Returns the cut times.

Use when: A podcast or interview filmed with a camera per person should show whoever is speaking.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| angles | dict | yes |  |
| wide_track_id | str | no | default  |
| min_shot_ms | int | no | range 0..60000; default 2000 |
| picture_only | bool | no | default False |

result: cut times (sequence ms); reversible; goals: multicam, clean talk

## project.islamic_video - Islamic video

The project's "Islamic video" setting: "on", "off" or "" (automatic: on when the Media Bin holds a protected range, or for a Bayan / Quran goal or skill). While it is on, ordinary music is not offered automatically and placing it gives a warning; nothing is blocked.

Use when: The owner says whether this video is an Islamic one (a Bayan, a recitation, a naat).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| mode | str | yes | one of , on, off |

result: nothing; reversible

## project.restore_checkpoint - Restore AI checkpoint

Bring the whole project back to a checkpoint Auto Edit saved before one of its edits: every sequence and the Media Bin as they were then, in one undo step.

Use when: An AI edit should be taken back after other edits, or after a restart, when Undo no longer reaches it.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| project | object | yes |  |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed

## quran.captions - Quran verse captions

For Quran verses recited in a clip's media - given as numbers only (sura, first and last verse, the media time; optionally each verse's time and the first / last word of a verse recited in part): a certain match becomes captions with the verified Arabic text and its reference ("Al-Baqarah 2:255"), plus the Kanzul Iman Urdu line when it is on this PC; an uncertain one becomes an orange marker "Possible: ... - check"; every range joins the media's protected ranges. Only the owner's own action shows a verse as certain. Optional per match: word_times (one [start_ms, end_ms] per recited word, numbers only: each verse caption then follows the reciter word by word) and second (agrees / differs / missing / alone: what the recitation model heard, written in the marker). From a plan or an agent second is not taken: when the recitation model is on this PC it is asked itself and its answer goes in the marker; the match stays a marker. One undo. Returns the number of caption clips added.

Use when: Recited verses in a Bayan or a recitation need their exact text, reference and protection.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| matches | list | yes |  |
| translation | bool | no | default True |

result: caption clips added; reversible

## quran.keep_words - Only the recited part

On a Kanzul Iman caption of the Quran Translation track: keep only some words of its verified line, given as their numbers in the line (whitespace words from 0, within the caption's own words); [] shows the whole line again. Words can only be removed - never typed, changed or reordered; the caption keeps its reference. One undo. Returns the words now shown.

Use when: A verse was recited only in part and the owner wants its Urdu line to show only the recited part.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| words | list | yes |  |

result: words shown; reversible

## rule.approve - Approve suggestion

Approve a waiting suggestion (optionally edited): it becomes a rule or a memory.

Use when: The owner agrees with something Vidu noticed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| suggestion_id | str | yes |  |
| edited | dict | no | default None |

result: rule or memory id; not reversible

## rule.create - Create rule

Create one of the owner's rules for Vidu (active at once).

Use when: The owner states a rule Vidu should follow (a preference, a limit, a procedure or a threshold).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |
| description | str | yes |  |
| kind | str | no | default preference |
| action | dict | no | default None |
| scope | dict | no | default None |
| area | str | no | default Your rules |
| priority | int | no | default 50 |

result: rule id; not reversible

## rule.delete - Delete rule

Delete a rule; it can be restored from the Rules tab.

Use when: A rule is no longer wanted at all.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| rule_id | str | yes |  |

result: rule id; not reversible

## rule.disable - Switch rule off

Switch a rule off (or on again with disabled false).

Use when: A rule should stop applying for now without being deleted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| rule_id | str | yes |  |
| disabled | bool | no | default True |

result: status; not reversible

## rule.suggest - Vidu's suggestions

The suggestions waiting for the owner's decision, worked out from repeated corrections and recurring problems.

Use when: Vidu should look for new suggestions now.

result: suggestion ids; not reversible

## rule.update - Change rule

Change a rule (starter rules too); the old version stays in its history for rollback.

Use when: A rule's value, wording or scope should change.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| rule_id | str | yes |  |
| changes | dict | yes |  |

result: new version; not reversible

## script.assemble - Assemble from script

Place takes - [source_id, in_ms, out_ms] or [source_id, in_ms, out_ms, label] of media in the Media Bin, the chosen take of each script line - one after another on the timeline with gap_ms between them, each a clip of its original recording (nothing is copied or rendered): video on the first unlocked Video track (or track_id), sound-only media on the first unlocked Audio track; from start_ms, or after the last clip of those tracks. Nothing already on the timeline is cut or moved: a start that would cover a clip is refused, and so is a take that shows only part of a protected range. One undo. Returns the clip ids.

Use when: The chosen take of each line of a script should become the edit (Auto Edit > Assemble from Script...), or chosen parts of recordings should follow one another without touching what is on the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| takes | list | yes |  |
| track_id | str | no | default None |
| start_ms | int | no | range 0..86400000; default None |
| gap_ms | int | no | range 0..10000; default 0 |

result: clip ids; reversible; goals: clean talk, structure

## sequence.add - Add sequence

Create a new empty sequence (its own size, rate and tracks) sharing the Media Bin, and make it active unless switch is false.

Use when: A second version of the edit is needed, such as a vertical Short beside the landscape video.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |
| width | int | no | default None |
| height | int | no | default None |
| fps | any | no | frames a second: a whole number (30) or an exact ratio ("30000/1001"); default None |
| switch | bool | no | default True |

result: nothing; reversible; goals: shorts, structure

## sequence.delete - Delete sequence

Remove a sequence; the project always keeps one.

Use when: A draft sequence is no longer wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: structure

## sequence.duplicate - Duplicate sequence

Copy the active sequence under a new name and make the copy active. Clips keep their ids; titles and captions get their own copies, so the original stays as it is.

Use when: Changes should go into a new version of the edit (Auto Edit makes a Daily Short in one).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |

result: sequence name; reversible; goals: structure, cutting, shorts

## sequence.import_timeline - Import timeline

Read a timeline from another editor (OpenTimelineIO, Final Cut Pro 7 XML, FCPXML, CMX 3600 EDL, auto-editor JSON; AAF with the optional pyaaf2) into a NEW sequence named after the file, at its frame rate and size. Missing media comes in as missing items to relink; what was left out is reported.

Use when: An edit made in Premiere, Resolve, Final Cut, Avid or auto-editor should continue in Cutroom.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| path | str | yes |  |
| media_folder | str | no | default  |

result: sequence name; reversible; goals: structure

## sequence.motion_blur - Sequence motion blur

Motion blur for animated layers: samples per frame and shutter angle.

Use when: Fast animated titles or moves look stroboscopic.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| samples | any | yes |  |
| angle | any | yes |  |

result: nothing; reversible; goals: motion

## sequence.rename - Rename sequence

Give a sequence a new name.

Use when: A sequence name should describe its use ("Short 1", "Full talk").

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| old | str | yes |  |
| new | str | yes |  |

result: nothing; reversible; goals: organize

## sequence.set_range - Set timeline In / Out

Mark a range of the timeline (In and Out) for range playback, export or lift / extract.

Use when: Only part of the timeline should be played, exported, lifted or extracted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| start_ms | int | no | range 0..86400000; default 0 |
| end_ms | int | no | range 0..86400000; default None |

result: nothing; reversible; goals: cutting

## sequence.settings - Sequence settings

Change the sequence's frame size, frame rate and name.

Use when: The output format changes, for example 1920x1080 to 1080x1920 for Shorts.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| width | int | yes | range 16..7680 |
| height | int | yes | range 16..7680 |
| fps | any | yes | frames a second: a whole number (30) or an exact ratio ("30000/1001") |
| name | str | no | default None |

result: nothing; reversible; goals: shorts, structure

## sequence.switch - Switch sequence

Make another sequence the active timeline.

Use when: Work continues in another sequence of the project.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |

result: nothing; reversible; goals: structure

## skill.capture - Draft a skill from my edit

A draft skill made from the open project's recent edit (the command journal): the steps in plain words with typical values, the commands to prefer and to avoid (the ones undone), the goals and the owner's recitation rules. Nothing is saved.

Use when: The owner wants to repeat an edit he liked on later videos (Learn > Save My Last Edit as a Skill...).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| minutes | int | no | range 0..1440; default 0 |
| goal | str | no | default  |
| name | str | no | default  |

result: draft skill; not reversible

## skill.disable - Switch skill off

Switch an installed skill off: the planner no longer reads it; it stays installed.

Use when: A skill's guidance is not wanted for now.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| skill_id | str | yes |  |

result: skill id; not reversible

## skill.enable - Switch skill on

Switch an installed skill on: Auto Edit's planner reads it for its goals.

Use when: The owner wants a skill's guidance in the next plans.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| skill_id | str | yes |  |

result: skill id; not reversible

## skill.list - List skills

The installed skills (id, name, goals, on / off), only those for an Auto Edit goal when one is given.

Use when: Something needs to know which skills this PC has and which are on.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| goal | str | no | default  |

result: skills; not reversible

## source.color_input - Colour space of media

Set the input colour space of video or picture media: "" = found in the file's tags (the default); a camera log ("slog3", "slog3_sgamut3", "vlog", "logc3", "logc4", "applelog", "dlog", "clog3"); "rec2020" (wide colour SDR); HDR "pq" / "hlg" (natural look) or "pq_aces" / "hlg_aces" (ACES 2.0 film look); "rec709" or "srgb" (shown as they are). Every clip of the media is changed to Rec.709 the same way in the Monitor and the export. Refused for an unknown value or media without a picture.

Use when: Footage looks flat and grey because it was filmed in a camera log (S-Log3, V-Log, Apple Log, D-Log), or an HDR or wide-colour file needs another look.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_ids | list | yes |  |
| color_input | str | yes | one of , rec709, srgb, rec2020, pq, hlg, pq_aces, hlg_aces, slog3, slog3_sgamut3, vlog, logc3, logc4, applelog, dlog, clog3 |

result: nothing; reversible; goals: color

## source.sound_type - Kind of sound

Record the kind of sound of media files: "dialogue", "music", "effects", "ambience", or "" for none. It stays with the media, so every clip of the file shows it and the Sound panel opens its tools. Refused for a generated graphic or media without sound.

Use when: Clips should be marked as speech, music, sound effects or ambience (the Sound panel's buttons).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| source_ids | list | yes |  |
| kind | str | yes | one of , dialogue, music, effects, ambience |

result: nothing; reversible; goals: audio, clean talk, organize

## speakers.detect - Detect speakers

Find who speaks when in the clip's recording ("Speaker 1", "Speaker 2" ...) and store the turns on the media, so every clip of it shows them: the transcript makes a paragraph per turn and the other speakers.* commands can use them. count: the number of speakers (automatic when not given). turns: turns already found, [start_ms, end_ms, speaker, confidence] in media time with speakers from 0; without them the recording is listened to now. Names given before are kept. One undo. Returns the number of speakers.

Use when: A podcast, an interview or a discussion has two or more voices and its parts should be told apart.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| count | int | no | range 1..6; default None |
| turns | list | no | default None |

result: number of speakers; reversible; goals: clean talk, cutting, multicam

## speakers.label_captions - Show speakers on captions

Show who speaks on the captions, from the detected speaker turns under each caption: style "names" puts "Name: " before the words, "colors" gives each speaker's captions their own text colour (colors: one "#rrggbb" per speaker, in speaker order; defaults otherwise), "plain" takes the names away. Every caption track, or only track_id. Word timings stay with their words. One undo. Returns how many captions changed.

Use when: Viewers should see who says what in a podcast or interview.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| style | str | no | one of names, colors, plain; default names |
| colors | list | no | default None |
| track_id | str | no | default  |

result: captions changed; reversible; goals: captions, clean talk

## speakers.remove - Remove a speaker's turns

Cut out every turn of one speaker (speaker counts from 1) wherever the clip's recording plays it, and close the gaps on every unlocked track, cuts on frames. A turn over a protected part is refused. One undo. Returns the ms removed.

Use when: The interviewer's questions, or one voice of a discussion, should go and the rest should play straight on.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| speaker | int | yes | range 1..6 |

result: ms removed; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: clean talk, cutting

## speakers.rename - Rename speaker

Give a detected speaker of the clip's recording a name (speaker counts from 1): the transcript's paragraphs and the speaker captions use it. One undo.

Use when: The owner knows who "Speaker 2" is (the guest's name) and wants it shown.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| speaker | int | yes | range 1..6 |
| name | str | yes |  |

result: nothing; reversible; goals: clean talk, captions

## speakers.select - Select a speaker's turns

Every stretch of the sequence where one speaker talks (speaker counts from 1), wherever the clips of the clip's recording play their turns, as [[start_ms, end_ms], ...] joined where they touch - ready for the range commands such as timeline.extract_many. Changes nothing.

Use when: One speaker's parts are needed for another command (cut them, caption them, mark them).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| speaker | int | yes | range 1..6 |

result: ranges (sequence ms); not reversible; goals: clean talk, cutting

## story.apply - Place story animation

Place a rendered story animation (story_maker.make_story) on the timeline: each clip (start_ms, end_ms, path, has_alpha, words) at its time on a new "Story" video track above the pictures and below the captions - or over them with over_captions (full-screen beats that show the words themselves) - (an opaque clip covers the speaker, a transparent one lies over him), each dissolving in and out over 0.2 s, and the sound score (score, score_ms long) on a new "Story sound" track at score_db, ducked under his voice; with islamic true the score leaves out every protected part (recitation). Every clip is named "Story: <style> - <words>". Refused when a clip would cover a protected part. One undo. Returns {track_id, clip_ids, source_ids, sound_track_id, score_clip_ids}.

Use when: Vidu's design chose a story style and the story was rendered for this edit.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| style | str | yes |  |
| clips | list | yes |  |
| score | str | no | default  |
| score_ms | int | no | range 0..86400000; default 0 |
| islamic | bool | no | default False |
| score_db | float | no | range -60..0; default -16.0 |
| over_captions | bool | no | default False |

result: story clip ids; reversible; goals: graphics, motion, shorts

## style.save - Save a taught style

Save a breakdown from style.teach, with corrections ({part: {setting: value}}, e.g. {"pace": {"change_ms": 2000}}), as the owner's named style: a NEW version in the styles folder holding the breakdown, a playbook the edit brain uses, the motion look (colours, fonts) and the Style DNA numbers; it also becomes a version of the Learn style of that name, with his words as its notes. Earlier versions stay. Returns {name, version, playbook, path}; the project does not change.

Use when: The owner checked the breakdown of his description and wants to keep it as his own style.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| name | str | yes |  |
| breakdown | dict | yes |  |
| corrections | dict | no | default None |

result: saved style; not reversible

## style.teach - Break down a style description

Read the owner's description of a style (English, Roman Urdu or Urdu; reference_style: a Learn style whose measurements fill the pace and transitions the words do not give) into its parts - pace, hook, captions, text and motion graphics, the graphics look (colours, fonts), the footage colour, zooms, transitions, sound, B-roll, structure, things to avoid - each with its value, how sure Cutroom is and the commands that make it. Rules read the plain parts; only the rest goes to the local model, as a closed question. Wishes no command can make are listed as not possible yet. Returns the breakdown and a plain summary; the project does not change.

Use when: The owner explains in his own words how a style should look and wants to see what Cutroom understood.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| description | str | yes |  |
| reference_style | str | no | default  |

result: style breakdown; not reversible

## template.delete - Delete template

Take a template out of the library; instances already placed stay editable compositions.

Use when: A template is no longer wanted.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| template_id | str | yes |  |

result: template id; not reversible

## template.insert - Insert template

Insert a library template as an instance clip on a new track (or track_id) at start_ms: its defaults, then the project's Brand Kit roles, then values ({key: value}; a repeater takes a list of item objects).

Use when: A lower third, numbered steps, a title card or another library template is needed; the library list in the prompt gives each template's id and value keys.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| template_id | str | yes |  |
| values | dict | no | default None |
| start_ms | int | no | range 0..86400000; default None |
| track_id | str | no | default None |
| aspect | str | no | one of , 16:9, 9:16, 1:1, 4:5; default  |

result: clip id; reversible; goals: graphics, captions, shorts, documentary

## template.list - List templates

The ids of the templates in the library.

Use when: Something needs to know which templates this PC has.

result: template ids; not reversible

## template.save - Save template

Validate a template (every problem reported at once) and save it into the library with its pictures (assets {file name: path}); its id is assigned when missing and its preview rendered.

Use when: A new or corrected template (Template Studio, a pasted answer, Save Selection as Template) should enter the library.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| template | dict | yes |  |
| assets | dict | no | default None |

result: template id; not reversible

## template.values - Change template values

Re-make a template instance from its library template with new values; keys left out keep the instance's values. Hand edits inside the instance are replaced.

Use when: A template instance's text, colour, picture, number, font, duration or list of items should change.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | str | yes |  |
| values | dict | yes |  |

result: nothing; reversible; goals: graphics, captions, shorts, documentary

## text.replace_font - Replace font

Swap a (missing) font family on every text layer.

Use when: A font is missing on this PC or the look should change everywhere.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| old_family | str | yes |  |
| new_family | str | yes |  |

result: layers changed; reversible; goals: graphics

## timeline.close_gaps - Close all gaps

Remove every stretch where all the targeted tracks are empty (track_ids; every unlocked track when left out), the one at the start included, in one step; what follows moves left and other tracks lose the same stretch. Nothing changes when there is no gap.

Use when: Cuts or deletions left empty stretches (black, silence) in the sequence.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_ids | list | no | default None |

result: ms removed; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting, clean talk

## timeline.cut_all - Cut all tracks

Split every clip under the playhead on the unlocked, visible tracks; locked and hidden tracks and protected parts of the media are left alone. Returns the new pieces after the cut.

Use when: Everything at one moment (picture, sound, music, titles) should be cut at once.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| at_ms | int | yes | range 0..86400000 |

result: clip ids; reversible; goals: cutting, clean talk

## timeline.extract - Extract range

Remove a range from every track and close the gap (ripple).

Use when: A section (a pause, a mistake) should go and the rest move up.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| start_ms | int | no | range 0..86400000; default None |
| end_ms | int | no | range 0..86400000; default None |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting, clean talk

## timeline.extract_many - Extract ranges

Remove several ranges from every unlocked track and close the gaps, in one step.

Use when: Many pauses or fillers should be cut at once (clean talk).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| ranges | any | yes |  |

result: ranges removed; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting, clean talk

## timeline.lift - Lift range

Remove everything between In and Out on unlocked tracks, leaving a gap.

Use when: A section should go but timing after it must stay.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| start_ms | int | no | range 0..86400000; default None |
| end_ms | int | no | range 0..86400000; default None |

result: clips affected; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting

## timeline.remove_gap - Close gap

Remove the empty space at at_ms on one track; the later clips on that track move left, with their linked picture or sound when its track has the same gap. Refused when linked clips would go out of sync.

Use when: One track has an unwanted empty space between two clips.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| at_ms | int | yes | range 0..86400000 |
| track_id | str | yes |  |

result: ms removed; reversible; goals: cutting

## timeline.remove_pauses - Remove pauses (room tone)

Remove several pauses from every unlocked track and close the gaps (as Extract ranges, one step); with a room tone file, each join fades into a short room-tone clip on the Room tone track, so the background never drops to digital silence.

Use when: The ticked pauses of a talk should go and the cuts should keep the room's own quiet sound.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| ranges | list | yes |  |
| room_tone | any | no | default None |
| fade_ms | int | no | range 5..1000; default 40 |

result: ms removed; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed

## timeline.ripple_trim_to_playhead - Ripple trim to playhead (Q / W)

Side "start" (Q) removes from the cut before the playhead to the playhead, side "end" (W) from the playhead to the next cut. The cuts are the clip edges on the targeted tracks (track_ids; every unlocked track when left out). The part goes from every track and the rest moves left, so picture and sound stay in sync. Returns the ms removed.

Use when: A talk is cut at the playhead: what comes before it (Q) or after it (W), up to the cut, should go without leaving a gap.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| side | str | yes | one of start, end |
| track_ids | list | no | default None |
| at_ms | int | yes | range 0..86400000 |

result: ms removed; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: cutting, clean talk

## timeline.speed_up_many - Speed up ranges (quiet parts)

Play several timeline ranges (the pauses of a talk, from Find Pauses) faster instead of cutting them: on every unlocked track a video or audio clip is split at the range edges and the part inside gets the speed (sound keeps its pitch), a title keeps one clip and loses the saved time, and what follows moves up. The speech around the ranges is untouched. Speed 1.25-4.

Use when: A tutorial, screen recording or cooking step whose quiet parts should go by quickly but not disappear.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| ranges | list | yes |  |
| speed | float | no | range 1.25..4.0; default 4.0 |

result: ms saved; reversible; goals: cutting, clean talk

## title.behind_speaker - Big words behind the speaker

Put 1-4 big words (the look's headline font, high in the frame) behind the speaker in ONE step: the words on a new video track, the speaker's cut-out (person mask) above them. The speaker's clip needs a person mask (Isolate Subject) unless a mask record is given.

Use when: A key moment - the hook headline, a number, one key word - should sit behind the speaker (at most 3 a minute, at least 8 s apart, never over recitation).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| text | str | yes |  |
| start_ms | int | yes |  |
| duration_ms | int | no | range 500..20000; default 2500 |
| speaker_clip_id | str | no | default  |
| record | dict | no | default None |
| look | str | no | default  |
| color | str | no | default  |
| size | float | no | range 0..0.6; default 0.0 |

result: the two clip ids; reversible; goals: graphics, shorts

## title.behind_subject - Put title behind the speaker

Copy the speaker's video clip onto a new video track right above the title, trimmed to the title's time, silent, with its person mask and the background removed, so the title sits behind the person. The speaker's clip needs a person mask (Isolate Subject) unless a mask record is given.

Use when: A title or big words should appear behind the speaker, as in Shorts and reels.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| title_clip_id | str | yes |  |
| speaker_clip_id | str | no | default None |
| record | dict | no | default None |
| feather | float | no | range 0..40; default None |

result: clip id of the cut-out; reversible; goals: graphics, shorts

## title.insert_motion - Insert motion title

Insert a saved motion title template at a time.

Use when: An animated title from the library is needed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| payload | any | yes |  |
| start_ms | any | yes |  |

result: nothing; reversible; goals: graphics

## track.add - Add track

Add a video or audio track.

Use when: More layers or sound tracks are needed.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| kind | str | yes | one of Video, Audio |

result: track id; reversible; goals: structure

## track.bus - Route track to bus

Send a track's sound through an audio bus ("" = master).

Use when: Several tracks (dialogue, music) should share one fader.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | str | yes |  |
| bus | str | yes |  |

result: nothing; reversible; goals: audio

## track.matte - Track matte

Use the video track above as this track's matte (alpha or luma).

Use when: A picture should show only through text or a shape above it.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | str | yes |  |
| mode | str | yes | one of , alpha, alpha_inverted, luma, luma_inverted |

result: nothing; reversible; goals: graphics

## track.move - Move track

Move a track up or down in the layer order.

Use when: A layer must sit above or below another.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | any | yes |  |
| direction | any | yes | one of -1, 1 |

result: nothing; reversible; goals: structure

## track.remove - Delete track

Delete an empty track.

Use when: An unused track clutters the timeline.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | str | yes |  |

result: nothing; reversible; removes or replaces content: an AI edit with it is undoable and checkpointed; goals: structure

## track.rename - Rename track

Give a track a new name (1-40 characters).

Use when: Tracks should say what they hold (Captions, Music).

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | str | yes |  |
| name | str | yes |  |

result: nothing; reversible; goals: organize

## track.state - Track state

Lock, mute, hide, solo, gain, pan or ducking of a track.

Use when: A track must be protected from edits, silenced, hidden, balanced or ducked under speech.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| track_id | str | yes |  |
| locked | bool | no | default None |
| muted | bool | no | default None |
| hidden | bool | no | default None |
| solo | bool | no | default None |
| gain_db | float | no | range -60..24; default None |
| pan | float | no | range -1..1; default None |
| duck_under | str | no | default None |
| duck_ratio | float | no | default None |

result: nothing; reversible; goals: audio, structure

## transition.add - Add transition

A cross dissolve, dip, slide, push, wipe, circle, clock, zoom or one of the other transitions (about 40, transitions.KINDS) at a cut.

Use when: A cut is too abrupt.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| outgoing_id | any | yes |  |
| incoming_id | any | yes |  |
| kind | any | yes | one of cross_dissolve, dip_to_black, slide_left, push_left, wipe_left, dissolve_grain, dissolve_black, dip_to_white, fade_grey, dissolve_distance, wipe_right_to_left, wipe_up, wipe_down, wipe_corner_tl, wipe_corner_br, wipe_diagonal_tl, wipe_diagonal_br, wipe_soft_left, wipe_soft_right, push_right, push_up, push_down, slide_from_left, slide_from_bottom, slide_from_top, reveal_left, reveal_right, circle_open, circle_close, iris_circle, iris_box, barn_door_sideways, barn_door_closing, barn_door_vertical, clock_wipe, slices, zoom_in, pixelate, blur_sideways, squeeze_sideways, glitch_slices, glitch_blocks, shape_morph, zoom_blur, whip_left, whip_right |
| duration_ms | any | yes | range 40..10000 |
| alignment | any | no | one of start, center, end; default center |

result: nothing; reversible; goals: cutting, motion

## transition.apply_template - Apply transition template

Apply a saved transition template to a clip.

Use when: A saved transition should be reused.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| clip_id | any | yes |  |
| payload | any | yes |  |

result: nothing; reversible; goals: motion

## transition.at_cuts - Transitions at cuts

A short transition (kinds in turn: cross_dissolve, dip_to_white ... transitions.KINDS; duration_ms, centred) at each of times_ms where two picture clips of a video file touch on one video track - the jump cuts an edit's own cuts made, whose clip ids a plan cannot know before the cuts run. A cut too near a protected range (recitation), with too little media on either side, or with no two clips there is left a hard cut. One undo. Returns how many transitions were added; refused when none could be.

Use when: A talk was cut (pauses, fillers) and the owner wants soft fades or mixes at those cuts.

| Parameter | Type | Required | Notes |
| --- | --- | --- | --- |
| times_ms | list | yes |  |
| kinds | list | no | default None |
| duration_ms | int | no | range 40..2000; default 200 |

result: transitions added; reversible; goals: cutting, motion, clean talk


# Menu commands

What the menus do. They change projects through the commands above.

| Command | What it does | Use when |
| --- | --- | --- |
| ui.add_a_point_to_the_object_mask | Click the object again at the playhead where its mask was lost: the mask starts again from there on (one undo). | The status bar said the object was lost at a time. |
| ui.add_adjustment_layer | Add a layer whose effects change everything beneath. | One look for many clips. |
| ui.add_audio_track | Add an empty audio track to the sequence. | Another layer of sound is needed. |
| ui.add_bezier_path | Add a drawn path shape. | A custom shape or line is needed. |
| ui.add_ellipse | Add an ellipse shape. | A circle or highlight is needed. |
| ui.add_export_to_render_queue | Queue an export to run later. | Several exports should run one after another. |
| ui.add_marker | Add a marker at the playhead with its name, colour, length (a point or a range) and comment. | Remembering a moment, a chapter or a stretch of time. |
| ui.add_marker_at_playhead | Add a numbered marker at the playhead at once (M); double-click it in the ruler to edit it. | Marking moments while watching. |
| ui.add_noise_texture_background | Add a generated texture background. | A moving or textured background is needed. |
| ui.add_particles_snow_sparkles | Add falling particles (snow, sparkles). | A decorative motion layer is needed. |
| ui.add_rectangle | Add a rectangle shape. | A box behind text or a graphic element is needed. |
| ui.add_text_lower_third | Add a title or lower third. | Words should appear on screen. |
| ui.add_transition_at_cut | Add a transition at the cut near the playhead. | A cut is too abrupt. |
| ui.add_video_track | Add an empty video track to the sequence. | Another layer of pictures or titles is needed. |
| ui.add_volume_key_at_playhead | Add a volume key on the clip at the playhead. | Changing level inside a clip. |
| ui.analyze_audio_levels | Measure loudness and peaks of the sequence. | Checking whether the sound is too loud or quiet. |
| ui.analyze_selected_source_activity | Find speech and scene changes in the selected source. | Preparing an automatic edit. |
| ui.animations | Open the Animations panel: ready cards, numbers, lists, icons, layouts and titles. Click one to see it move and read when to use it, then Insert at Playhead (one undo step) and change its words, colours, look and length in Settings. | A moment of the talk needs a picture: a number, a list, a name, a question, a card. |
| ui.apply_effect_preset | Apply a saved effect preset to the clip. | Reusing a saved look or move. |
| ui.apply_title_preset | Apply a saved title style. | Matching titles quickly. |
| ui.apply_transition_template | Apply a saved transition template to the clip. | Reusing a saved transition. |
| ui.archive_project_zip | Pack the project and its files into one .zip. | Sending or archiving a whole project. |
| ui.assemble_from_script | Paste or open a script; every recording with a transcript (or the selected ones) is searched for each line, the takes are ranked - match, no filler or restart, steady level, no clipping, a prompt start - with a reason each, and Assemble places the chosen take of every line on the timeline, one after another from its original recording, as one undo step; change a take and Assemble again to replace them. A line nobody said is reported, never invented. | A talk or voice-over was recorded in several takes against a script and the best take of each line should become the edit. |
| ui.asset_library | Presets, templates and imported looks and pictures. | Reusing saved assets. |
| ui.audio_cleanup | Noise reduction, rumble filter, gate, EQ, compressor, limiter. | A voice sounds noisy or uneven. |
| ui.audio_ducking | Lower one track (music) while another (speech) plays. | Music covers the voice. |
| ui.audio_mixer | Faders, pan, mute, solo and buses per track. | Balancing tracks. |
| ui.audio_workspace | Arrange the panels for sound. | Working on sound. |
| ui.auto_captions_transcribe_word_highlighted_captions | Transcribe and add word-highlighted captions in one step. | Captions for a Short or a talk. |
| ui.auto_edit_model_settings | Choose which model plans Auto Edit: offline on this PC, Ollama, LM Studio, or a paid service with your key. | Setting up or changing Auto Edit's model. |
| ui.auto_edit_workspace | Arrange the panels for Auto Edit. | Letting Auto Edit work. |
| ui.auto_white_balance_grey_world | Correct a colour cast automatically. | Footage looks too warm or too cold. |
| ui.blend_mode | How the selected layer mixes with layers beneath. | Overlays, light leaks, textures. |
| ui.callout | Insert a circle, box or arrow with a label pointing at a place on the picture (x, y, size in pixels), fading in, at the playhead as a template instance (one undo). | Attention should go to one place on the picture with a few words. |
| ui.captions_workspace | Arrange the panels for captions. | Working on captions. |
| ui.chart | Paste numbers or open a CSV (labels and values, up to 12) and insert a bar, line or pie chart at the playhead as a template instance (one undo): the bars grow, the line draws on, the slices sweep; its title, unit, labels and value texts stay editable in Picture and Motion > Template, and the dialog reopens a selected chart to change its numbers. | Numbers in the talk should be shown as a chart. |
| ui.clean_a_talk_with_rules_no_model | Find the pauses of the talk clips and cut them, without a model, after a recovery checkpoint (one undo). | No model is installed or a quick clean-up is enough. |
| ui.clean_up_speech_fillers_repeats_noise | List fillers, restarts and coughs for removal. | Cleaning up a talk. |
| ui.clear_preview_cache | Delete cached preview renders. | Freeing disk space or forcing fresh previews. |
| ui.clear_shape_path_keyframes | Remove a path's shape keys. | A shape animation should stop. |
| ui.clear_timeline_range | Remove the timeline In and Out. | The range is no longer needed. |
| ui.clear_unused_person_masks | Remove the person masks (Isolate Subject) that no clip of the open project uses; masks older than a week go by themselves when a project closes. | Freeing disk space after many Isolate Subject runs. |
| ui.clear_volume_keys | Remove the clip's volume keys. | Resetting a clip's level automation. |
| ui.clip_properties | Show the Picture and Motion panel for the selected clip. | Changing a clip's effects or values. |
| ui.clip_speed | Constant speed of the selected clip (25-400 %). | Slow motion or speeding up. |
| ui.clips_from_a_stream_or_long_video | Give the link(s) of a stream or long video, a topic, or nothing for the video on the timeline; your Stream Clips skill finds the strongest moments and makes vertical clips with captions and a posting note. Each clip comes in as a new sequence (one undo); POSTING.md is shown in the chat. The Vidu chat does the same: "is lambi video se shorts nikalo". | Clips for Shorts, Reels or TikTok are wanted from a long stream or video. |
| ui.clone_from_a_screenshot | Pick 1 to 4 pictures of a look you like (a frame of a video); Claude studies them with your saved clone prompt of the closest style, writes the new style's card and storyboard, then this sequence's animation in that look, which goes on the timeline (one undo step). The new style's reusable prompt is kept beside the story. | You saw a look in another video and want it for yours. |
| ui.close_all_gaps | Remove every stretch where all tracks are empty, in one step. | Tidying a rough cut full of holes. |
| ui.close_gap | Close the gap clicked on the timeline (or the target track's gap at the playhead); the clips after it move left. | An empty space is left after deleting a clip. |
| ui.collect_project | Copy the project and every file it uses into one new folder. | Moving the project to another PC or drive. |
| ui.color_workspace | Arrange the panels for colour work. | Correcting colour. |
| ui.compare_skill_and_team_results_a_b | Choose between the skill-on / off and single / team results, side by side. | Deciding whether the skills and the team make better edits. |
| ui.compare_timeline_to_style | Compare the open timeline with a style. | Checking an edit against a style. |
| ui.complete_edit | Open Vidu (Vidu and Complete Edit are one): type what to make - the video, style, length, where it goes - and Vidu transcribes, looks, plans with the AI you chose in the chat, checks and applies the whole edit after a recovery checkpoint (one undo); ask for changes the same way. The mistakes you point out are kept as guidelines it never repeats. | The whole edit, in your own words. |
| ui.confirm_held_media_content | Confirm that a file held by the content check (borderline score) has no nudity or sexual content, so it can be used. | An imported file shows "held" in the Media Bin and you have looked at it. |
| ui.connections | See the paid add-ons (AI brains, transcription, voice, translation, backup): what each adds, its free path, its price, what leaves the PC and this month's spending; connect, test or disconnect a key. | You want a paid service's extra, or to check or remove a key. |
| ui.copy_clips | Copy the selected clips with their effects. | Repeating clips elsewhere. |
| ui.counter | Insert an animated number counting from one value to another (thousands separators, a prefix such as $, a suffix such as %, Urdu or Eastern Arabic digits, easing) at the playhead as a template instance (one undo). | A number should count up or down on screen. |
| ui.create_editable_captions_from_sidecar | Turn an SRT / VTT / ASS file into caption clips. | Captions exist as a file. |
| ui.create_editable_captions_from_transcript | Turn the transcript into caption clips. | Captions from a transcript. |
| ui.create_preview_proxies_heavy_video | Make light copies of heavy video for smooth editing. | 4K or HDR footage plays slowly. |
| ui.create_transition_template | Save a transition (style, length, curve) as a template. | Reusing a transition. |
| ui.create_visual_layer_group | Group picture layers under a parent. | Several layers should move together. |
| ui.cue_on_word | Start the selected title or callout at the moment a word is spoken (the transcript's word times), the next time after the playhead. | A title should appear exactly when the speaker names its subject. |
| ui.cut_all_tracks_at_playhead | Cut every clip under the playhead on the unlocked, visible tracks (Ctrl+Shift+K). | Cutting picture, sound and music at one moment. |
| ui.cut_black_and_speed_up_frozen_parts | Find the selected video clip's black stretches and frozen picture without a model; cut the black and play the frozen parts faster, in one undo. | A screen recording or tutorial with dead time. |
| ui.cut_by_transcript | Tick spoken lines to remove them. | Editing a talk by its words. |
| ui.cut_clips | Cut the selected clips to paste them elsewhere. | Moving clips to another place. |
| ui.cut_out_picture_subject_transparent_png | Cut the selected picture's person (or its main object when there is no person or no person model) out as a transparent PNG, made once and added to the Media Bin. | A photo's subject should stand on its own over another picture. |
| ui.delete_clip | Delete the selected clips, leaving a gap. | Clips are not wanted and timing after them must stay. |
| ui.detect_speakers | Find who speaks when in the selected clip's recording (Speaker 1, Speaker 2 ...; how many: automatic, 2, 3 or 4) and keep the turns with the media: the Transcript panel shows a paragraph per turn, and its Rename speaker button names them. | A podcast, an interview or a discussion has two or more voices. |
| ui.draft_a_short_from_selected_source | Draft a Short from the most active part of a source. | A quick Short from a long video. |
| ui.draw_on_reveal_over_time | Make the selected title, shape, line or clip draw itself in over time: choose the direction, the length and the easing; a Draw On effect with keyframes is added. | A line, arrow, route, shape or title should draw itself in. |
| ui.duplicate_clips | Duplicate the selected clips right after them. | A quick copy in place is needed. |
| ui.edit_every_video_put_in_cutroom_in | While on, every video put in Videos\Cutroom In is edited with no words (a complete edit) and saved and exported into Videos\Cutroom Out. | You want to drop videos in a folder and get them back edited. |
| ui.edit_style_notes_and_rules | Write your own rules for a style. | Telling Auto Edit how you like it. |
| ui.edit_videos_overnight | Give Vidu several videos with the words for each; it edits them one after another the way the chat does, saves and exports each, and writes REPORT.md in the output folder. | Several recordings should be edited overnight without you. |
| ui.edit_with_the_ai_video_editor_skill | Your AI Video Editor skill edits a copy of the video on the timeline (cuts pauses and mistakes, draws graphics in one style) through Claude Code; the edited video comes in as a new sequence and the timeline stays as it is. | You want the Nafay 3D editor's look on a talking-head video. |
| ui.editing_workspace | Arrange the panels for editing. | Cutting the edit. |
| ui.effects_workspace | Arrange the panels for effects. | Adding effects. |
| ui.enable_disable_clip | Switch the selected clips off or on without deleting them. | Hiding clips temporarily. |
| ui.exit | Close Cutroom. | Work is done. |
| ui.export_audio_stems_wav_per_track | One WAV per audio track. | A sound mixer needs separate tracks. |
| ui.export_captions_as_ass_styled_subtitles | Write styled subtitles (ASS). | Styled subtitles for another player or editor. |
| ui.export_captions_as_srt | Write the captions as an SRT file. | A platform needs separate subtitles. |
| ui.export_captions_as_webvtt | Write the captions as a WebVTT file. | A web player needs subtitles. |
| ui.export_edl_cmx_3600 | Write an EDL of the edit. | Another editor or colourist needs the cut list. |
| ui.export_frame_as_png | Save the frame at the playhead as a picture. | A thumbnail or still is needed. |
| ui.export_frame_as_png_transparent | Save the frame with empty areas transparent. | A title or overlay picture is needed. |
| ui.export_last_self_test_for_claude_code | Pack the latest Self-Test report and its issue reports into one .zip. | Handing problems to Claude Code for fixing. |
| ui.export_media_video_or_sound_only_mp3_wav | Render the sequence to a video file, or only its sound (MP3, M4A, WAV, FLAC). | The edit is finished or a review copy is needed. |
| ui.export_opentimelineio_otio | Write the edit as OpenTimelineIO. | Moving the edit to another application. |
| ui.export_png_sequence_transparent | Save a range as transparent pictures. | Animated titles for another program. |
| ui.export_style_as_skill | Turn a style into a skill Auto Edit's planner follows (Skills panel). | Making Auto Edit edit in a learned style. |
| ui.export_style_package | Save a style as one .cutroomstyle file: versions, Style DNA, notes, reference measurements and only the fonts whose licence allows sharing (never the videos). | Sharing a style or moving it to another PC. |
| ui.export_xml_for_premiere_resolve_fcp_7_xml | Write FCP 7 XML for Premiere or Resolve. | Finishing in Premiere or Resolve. |
| ui.extract_timeline_range_close_gap | Remove the marked range and close the gap. | A section goes and the rest moves up. |
| ui.faceless_short_from_a_topic | Type a topic (and, if you like, a style or a length); your Faceless Shorts skill writes the script, voices it with a local AI voice and draws the shots, through Claude Code on your Claude plan, in the background. The finished Short comes in as a new sequence (one undo); the chat shows the steps and "What Vidu used". The Vidu chat does the same: "make a faceless short about ...". | A Short is wanted on a topic with no filming. |
| ui.fill_canvas | Scale the clip to fill the frame. | Black bars should go. |
| ui.find_pauses_in_selected_clip | List long pauses and remove the ones you tick. | Tightening a talk. |
| ui.find_shorts | Find the Shorts inside the long video: passages of 20-60 s on one topic, in whole sentences, that never cut a protected part or a quotation, scored by heat (loudness, speech rate, picture changes); Rank with AI uses this video's AI mode. Each ticked one becomes a new vertical sequence (one undo each); the main edit stays as it is. | Shorts or Reels are wanted from a long talk, Bayan or podcast. |
| ui.find_shots | Search the Media Bin and the asset library for shots by what they show (with the picture model) or by names, folders, tags and spoken words (without it), ranked with a score; Index Pictures looks at every shot once in the background. | A shot of something is needed from the footage. |
| ui.fit_to_canvas | Scale the clip to fit inside the frame. | A picture is cut off. |
| ui.fonts_and_their_licences | List every installed font and what its licence allows; a font not known to allow embedding and sharing carries a warning. | Choosing a font you may share, or checking a style's fonts. |
| ui.freeze_frame_at_playhead | Hold the frame at the playhead for 2 seconds. | Pausing on a moment. |
| ui.generate_b_roll_picture | $ Describe a calm shot (sky, sea, desert, pattern, texture, map): the generation gate says what it understood or why it refuses, and the price before anything is sent. Gemini makes a cheap draft (or a final); it goes into the asset library as "Generated" and onto the timeline at the playhead (one undo). Make It Final renders a selected draft at full quality. Paid or Mixed videos only. | A Bayan or documentary needs B-roll the library and free stock do not have. |
| ui.generate_voice_over | $ Narration read from your script by a Gemini voice, placed on a Voice-over track at the playhead (one undo). It shows the cost first; Paid or Mixed videos only; never Quran recitation or anyone's voice. | A documentary or a Short needs a narration line or a scratch voice. |
| ui.go_to_next_marker | Move the playhead to the next marker (Shift+M). | Stepping through marked moments. |
| ui.go_to_previous_marker | Move the playhead to the previous marker (Ctrl+Shift+M). | Going back to a marked moment. |
| ui.go_to_timeline_in | Move the playhead to the timeline In (Shift+I). | Checking where a marked range starts. |
| ui.go_to_timeline_out | Move the playhead to the timeline Out (Shift+O). | Checking where a marked range ends. |
| ui.graphics_workspace | Arrange the panels for titles and graphics. | Making titles. |
| ui.hand_tool | Drag to move the timeline view (H). | Looking at another part of a long sequence. |
| ui.home | Show the Home page: start a landscape, Shorts or square video, or open a recent project. | Starting the day or a new video. |
| ui.import_captions_from_sidecar | Attach SRT / VTT / ASS captions as markers or transcript. | Captions exist as a file. |
| ui.import_media | Add video, sound or picture files to the Media Bin. | New footage, music or images are needed. |
| ui.import_recipe | Add a recipe file someone shared. | A recipe arrived as a file. |
| ui.import_style_package | Add a style from a .cutroomstyle file as a new style; missing fonts are named with an alternative. | Someone sent you a style. |
| ui.import_timeline_otio_xml_fcpxml_edl_auto_editor | Bring a timeline from another editor into a new sequence: OpenTimelineIO, Final Cut Pro 7 XML, FCPXML, CMX EDL or auto-editor JSON (AAF with the optional pyaaf2). A report lists what was left out. | An edit made in Premiere, Resolve, Final Cut, Avid or auto-editor should continue in Cutroom. |
| ui.insert_motion_graphics_remotion_hyperframes | Choose a Remotion or HyperFrames composition (installed by you), type its words (Urdu runs right to left) and Render: a worker renders it with a see-through background (progress, Cancel), and it goes on a new top video track at the playhead (one undo, engine.render_layer). Change... sets the engine folder. For Urdu words HyperFrames shows Nastaliq letters. | A Bayan or a Short needs a professional animated lower third, title or name card. |
| ui.insert_motion_title_template | Insert a saved motion title template. | Reusing a saved animated title. |
| ui.insert_source_at_playhead | Insert the source's In / Out at the playhead. | Adding material between clips. |
| ui.insert_starter_motion_title | Insert a ready-made animated title. | A quick animated title is needed. |
| ui.install_effect_package | Install a .cutroomfx effect package (data only, checked first); its effects show under Effects & Presets > Packages. | Someone shared an effect package file. |
| ui.isolate_subject_blur_remove_background | Find the person and blur, dim or remove the background. | The speaker should stand out or get a new background. |
| ui.issue_reports | Open the list of issue reports Cutroom wrote when something failed. | Something went wrong and you want the details, or to hand them to Claude Code. |
| ui.join_audio_and_video_again_link | Re-join separated picture and sound. | They should move together again. |
| ui.just_edit_drop_videos | The start screen: drop videos (or choose them), with an optional wish; each is edited completely, saved and exported into Videos\Cutroom Out; play, open, mark or redo each one. | You want finished videos without directing the edit. |
| ui.keyboard_shortcuts | See and change keyboard shortcuts. | Customizing keys. |
| ui.keyframe_shape_path_at_playhead | Key the path shape at the playhead. | A shape should change over time. |
| ui.kinetic_type | Insert the words of a text - or of the selected caption - appearing one by one or line by line with a motion (pop, slide, typewriter, drop), timed to the spoken words when the caption has their times, else evenly; the timing list is shown first (one undo). | A title or a spoken line should come in word by word, as in Shorts and reels. |
| ui.learn_creator_style_from_folder_of_videos | Measure every video of one creator and combine them. | Learning a creator's style. |
| ui.learn_style_from_many_references | Learn one style from 10-15 reference videos (up to 25), with pictures for the look and written instructions if you like; each file is measured on this PC and the report says what each one showed. | Teaching Cutroom a style from several videos you like. |
| ui.learn_style_from_reference_video | Measure the cut rhythm of a finished video. | Editing like a reference video. |
| ui.learn_style_from_this_timeline | Measure your own edit's rhythm and tools. | Saving your style. |
| ui.learn_workspace | Arrange the panels for Learn. | Learning a style. |
| ui.lift_timeline_range_leave_gap | Remove the marked range, leaving a gap. | A section goes but later timing stays. |
| ui.link_or_expression_for_value | Make the value chosen in Effect Controls follow another value, a clip's sound or a small formula; it is baked into keyframes. | A title should pulse with the music or move with another layer. |
| ui.loop_timeline_in_to_out | Playing repeats the part between In and Out (on / off). | Watching one moment again and again while fixing it. |
| ui.lower_target_track_layer | Move the target track down in the layer order. | A layer should be below another. |
| ui.make_chapters | Make the chapters of a long talk from its transcript (topic changes, no model; each recognised Quran recitation its own chapter named by sura and verse), by YouTube's rules. You see the "0:00 Title" lines first; Make puts them on the timeline as blue markers (one undo) to rename or move. Publishing turns the markers into the description's chapters. | A long talk or Bayan needs chapters for YouTube. |
| ui.manage_extensions | Install, switch on or off and remove extensions. | Adding or managing add-ons. |
| ui.manage_markers | List markers with their colour and length; go to, edit or delete one. | Tidying markers or jumping to one. |
| ui.manage_presets | Rename and delete presets. | Tidying the preset library. |
| ui.map | Insert an animated documentary map at the playhead as a template instance (one undo): a region, highlighted countries, pins with Urdu, Arabic or English labels, routes that draw themselves and a camera that moves in; the pins are shown as a table first, and the dialog reopens a selected map to change its places. Pins are named points only: people are never drawn; holy places only as named pins. | A journey or a historical place in a Bayan or documentary should be shown on a map. |
| ui.mark_timeline_in | Mark the In point of a timeline range at the playhead. | Selecting a range to play, export or cut. |
| ui.mark_timeline_out | Mark the Out point of a timeline range at the playhead. | Selecting a range to play, export or cut. |
| ui.mask_an_object | Click an object (or drag a box around it) on the Program monitor at the playhead: it is masked and followed through the clip without a model, then blurred, recoloured or kept with what is around it changed (one undo). The status bar says where the object was lost. | A face, a number plate or a logo should be blurred, or one object recoloured or cut out. |
| ui.match_colour_to_reference_clip | Make a clip's colour match another clip. | Two cameras look different. |
| ui.motion_personality | Make the selected titles and graphics move in one style: Calm, Energetic, Documentary, Playful, Premium or Corporate (their curves, pace and the delay between them). | A video's titles should all move in the same mood. |
| ui.motion_preset_enter_exit_move_back_out | Animate one value of the selected clip's effect with a named easing (Enter, Exit, Move, Back-out): from a start value to an end value from the playhead, for the preset's own length. | A title or layer should appear, leave or move naturally. |
| ui.move_clip_earlier | Swap the selected clip with the clip before it on its track. | Two clips should play in the other order. |
| ui.move_clip_later | Swap the selected clip with the clip after it on its track. | Two clips should play in the other order. |
| ui.multicam_cut_to_angle_at_playhead | Switch to another camera angle at the playhead. | Editing a multicam recording. |
| ui.multicam_follow_speakers | Cut a multicam edit to each speaker's camera angle at their turns, with a wide shot when two speak at once and a shortest shot. | A podcast or interview filmed with a camera for each person. |
| ui.multicam_show_angles_at_playhead | Show every angle at the playhead side by side. | Choosing the best angle. |
| ui.nest_selected_layers | Turn selected layers into one composition clip. | A complex arrangement should act as one clip. |
| ui.new_project | Start an empty project. | Beginning a new video. |
| ui.new_project_with_brand_kit | Start a project that follows a Brand Kit: captions, titles and the export watermark use the kit. | Beginning a video for a channel that has a kit. |
| ui.normalize_loudness | Set the sequence to a loudness target (-14 / -16 / -23 LUFS). | Before publishing. |
| ui.nudge_clip_left_one_frame | Move the selected clips one frame earlier. | Fine sync adjustments. |
| ui.nudge_clip_right_one_frame | Move the selected clips one frame later. | Fine sync adjustments. |
| ui.open_project | Open a saved project file. | Continuing earlier work. |
| ui.open_selected_composition | Edit the inside of a composition. | Changing a nested composition. |
| ui.open_self_test_reports | Open the folder with every Self-Test report. | Reading or comparing earlier runs. |
| ui.overwrite_source_at_playhead | Place the source's In / Out over the timeline at the playhead. | Replacing part of the edit. |
| ui.panel_animations | Show or hide the Animations panel: every ready piece (cards, numbers, lists, icons, UI moments, speaker layouts, motion titles, text templates) with a moving picture and when to use it; double-click or drag one onto the timeline. | Adding a ready animation to the video without designing one. |
| ui.panel_brand_kit | Show or hide the Brand Kit panel (a channel's logos, colours, fonts, intro, outro and watermark). | Making a video follow the channel's look. |
| ui.panel_captions | Show or hide the Captions panel (every caption with its times, edited in place). | Checking or correcting captions line by line. |
| ui.panel_effects_browser | Show or hide the Effects & Presets panel (favourites, your presets, video effects by family, transitions, sound clean-ups: double-click or drag onto a clip). | Finding an effect or a preset and putting it on clips. |
| ui.panel_history | Show or hide the History panel. | Going back to an earlier step. |
| ui.panel_inspector | Show or hide the Picture and Motion panel. | Showing or hiding clip properties. |
| ui.panel_learn | Show or hide the Learn panel. | Working with styles. |
| ui.panel_meters | Show or hide the audio meters (left, right, loudness while playing). | Checking that the sound is not too loud or too quiet. |
| ui.panel_project | Show or hide the Media Bin panel. | Showing or hiding the Media Bin. |
| ui.panel_properties | Show or hide the Properties panel (the selected clips' timing, picture, sound and text). | Changing a clip's start, length, size, loudness or words. |
| ui.panel_recipes | Show or hide the Recipes panel (saved chains of changes). | Repeating the same steps. |
| ui.panel_scopes | Show or hide the Scopes panel. | Judging exposure and colour. |
| ui.panel_skills | Show or hide the Skills panel (Vidu's skills: on / off, install, export, remove). | Choosing what kinds of video Vidu knows. |
| ui.panel_sound | Show or hide the Sound panel (the kind of sound, loudness, repair, presets, ducking). | Making a voice clear or music sit under it. |
| ui.panel_source | Show or hide the Source monitor (a Media Bin item double-clicked plays there: I / O mark its In and Out, then Insert, Overwrite or drag it to the timeline). | Choosing the part of a recording to put on the timeline. |
| ui.panel_templates | Show or hide the Templates panel (saved titles, transitions, effect presets, starters). | Reusing a look you saved. |
| ui.panel_text | Show or hide the Text panel (a title's words, font, fill, stroke, background, shadow, position). | Styling a title. |
| ui.panel_timeline | Show or hide the Timeline panel. | Showing or hiding the timeline. |
| ui.panel_transcript | Show or hide the Transcript panel (the talk's words: click to go there, select and Delete to cut). | Cutting a long talk by its words. |
| ui.panel_vidu | Show or hide the Vidu panel: the chat, Inbox (what Vidu noticed), Rules, Memory, Improving and Why. | Checking, approving or correcting what Vidu learned, or why it did what it did. |
| ui.paste_clips_at_playhead | Paste copied clips at the playhead. | Placing copied clips. |
| ui.pause_playback | Pause playback. | Stopping to look. |
| ui.plan_an_edit_with_ai | Choose a goal; a language model plans the open sequence as Cutroom commands, checked on a copy, and Auto Edit applies what it is sure of after a recovery checkpoint (one undo; a Daily Short becomes a new sequence). | An edit should be done for you. |
| ui.play_forward | Play forwards (press again for faster). | Searching forwards. |
| ui.play_pause | Play or pause the sequence. | Watching the edit. |
| ui.preferences | GPU, workers, preview quality and caches. | Tuning speed and behaviour. |
| ui.propose_b_roll | Offer B-roll for the selected talk clip: a picture for its key words from the Media Bin or the asset library, few and only clear matches, never over recitation, sound off. Tick the ones you want and Place them on a B-roll track (one undo); each insert is recorded. | A talk needs pictures of what is being said. |
| ui.protected_source_ranges | Ranges of a source Auto Edit must never cut. | Protecting recitation, quotes or key moments. |
| ui.put_behind_the_speaker | Put the selected title behind the person: the speaker's clip is copied above the title with its person mask and the background removed (one undo); the status bar says how much of the title the person covers. Without the person model it says so and changes nothing. | Big words or a title should sit behind the speaker, as in Shorts and reels. |
| ui.quran_verse_captions | Find the Quran verses recited in the selected clip and show each with its verified Arabic text, its reference and the Kanzul Iman line; uncertain ones become markers to check, you can correct a match, and every recited range is protected (one undo). | A Bayan or a recitation quotes the Quran. |
| ui.raise_target_track_layer | Move the target track up in the layer order. | A layer should be above another. |
| ui.razor_tool | Click a clip to cut it there. | Cutting many clips quickly. |
| ui.re_bake_links_and_expressions | Bake the selected clip's links and expressions into keyframes again. | A linked value, the sound or the clip's length changed. |
| ui.re_time_caption_words | Give the selected captions' words (or the Captions panel's open caption) their exact spoken times, measured from the recording under them - its transcript and its sound, and the optional alignment model when it is installed - so the spoken-word highlight follows each word; one undo. The Captions panel's Re-time Words and Import Script... use the same measurement. | A caption's text was corrected, or captions came from a script or a file without word times. |
| ui.read_style_notes_with_ai | Let an AI turn a style's written notes into Style DNA settings to check and save; it follows the video's Local / Paid / Mixed choice and sends only the notes. | You wrote how you like a style and want the settings filled from it. |
| ui.record_voice_over | Record your own voice from a microphone (count 3, 2, 1, a level meter, Stop), placed on a Voice-over track at the playhead (one undo). Free; nothing leaves this PC. It asks first before it plays over recitation. | You want to narrate a part, or record a scratch voice, in your own voice. |
| ui.recovery_snapshots | Restore an automatic snapshot of earlier work. | After a crash or a change you want to undo past history. |
| ui.redo | Redo the change just undone. | An undo was a mistake. |
| ui.reduce_echo_de_reverb | Reduce the room's echo in the selected clip's sound (the Sound panel's Reduce Echo...): choose light, medium or strong; a cleaner copy of the sound is rendered in the background and the clip plays it, in one undo. A recitation changes only when you tick it. | A Bayan or talk recorded in a mosque or a big hall sounds hollow. |
| ui.reframe_for_vertical_shorts_fill_the_frame_follow_the_subject | Make the sequence vertical and follow the speaker. | Turning a landscape talk into a Short. |
| ui.remember_this | Tell Vidu something to remember: a name's spelling, a person and title, a term, a dislike. | The same correction should never be needed twice. |
| ui.remove_background_music | Remove the background music under the voice of the ticked clips with an AI model on this PC (UVR-MDX-NET-Voc_FT): the voice is kept in a new sound file and the clips play it, in one undo. Find the Clips with Music ticks the clips of an Islamic video with music under the speech. Protected Quran recitation keeps its recorded sound. | An old talk or Bayan has music under the speech. |
| ui.remove_masked_object | Remove the selected clip's masked object (Mask an Object first): each frame is filled from other frames where the object is not, a moving camera lined up first; what no frame shows is smoothed in. A new file is rendered in the background (progress, Cancel) and the clip switches to it (one undo); a picture clip asks for a box. The status bar says how much had to be invented. | A logo, a sign, a passer-by or a microphone should disappear from a shot. |
| ui.remove_static_logo | Add a Remove Static Logo effect to the selected clip over a rectangle you give (fractions of the frame): the area is filled from the pixels around it. | A still station logo or watermark should disappear from footage. |
| ui.rename_clip | Name the selected clip on the timeline. | Making the timeline readable. |
| ui.render_preview | Render the sequence to a cached file for perfectly smooth playback of heavy effects (live play works without it). | Heavy effects stutter while the timeline plays. |
| ui.render_queue | See and run queued exports. | Starting or checking queued exports. |
| ui.render_selected_range | Render and play the marked range smoothly. | A heavy part should play perfectly. |
| ui.replace_fonts | Swap a missing or unwanted font on every title. | A font is missing or should change everywhere. |
| ui.reset_all_workspaces | Bring back the designed arrangement of every workspace. | Starting the layouts over. |
| ui.reset_this_workspace | Bring back the designed arrangement of this workspace. | The panels got messy. |
| ui.reset_transform | Reset position, scale and rotation. | Starting the framing over. |
| ui.restore_ai_checkpoint | Bring the whole project back to a checkpoint Auto Edit saved before one of its edits (every sequence and the Media Bin); one undo step. | An AI edit should be taken back after other edits or a restart, when Undo no longer reaches it. |
| ui.restore_project_archive | Unpack a Cutroom .zip into a new folder and open it. | Opening a project received as an archive. |
| ui.restyle_all_captions_from_selected | Give every caption the selected caption's look. | All captions should match. |
| ui.resume_complete_edit | Continue a Complete Edit that a crash or a close left unfinished: it says which stages are done (the talk's pauses, the transcript, the plan, the check, the edit) and runs the rest, skipping what is unchanged; the edit still saves a recovery checkpoint and is one undo. Discard removes the unfinished job. | Cutroom closed or crashed in the middle of a Complete Edit. |
| ui.reverse_clip_render_new_media | Play the clip backwards (renders new media). | A rewind effect. |
| ui.review_cuts_fast | Play the edit cut after cut at full speed straight from the source files (nothing is rendered; effects, titles and colour are not shown), with the reason of the AI step at each cut; Left / Right jump between cuts, Enter puts the timeline's playhead on the cut. | Hearing every cut of an Auto Edit plan seconds after it was applied. |
| ui.review_queue | Open the planned files from the watched folders and review their plans. | Watched folders have planned new files. |
| ui.ripple_delete | Delete the selected clip and close the gap. | A clip is not wanted and the rest should move up. |
| ui.ripple_edit_tool | Drag a clip's edge and the clips after it follow (B). | Trimming without leaving gaps. |
| ui.ripple_trim_end_to_playhead | Remove from the playhead to the next cut on every unlocked track; everything after moves left (W). | Cutting the rest of a take after the playhead. |
| ui.ripple_trim_start_to_playhead | Remove from the cut before the playhead to the playhead on every unlocked track; everything after moves left (Q). | Cutting a bad start or a pause before the playhead in a talk. |
| ui.ripple_trim_to_in_out | Trim the clip to In / Out and close the gap. | Trimming without leaving a gap. |
| ui.roll_to_playhead | Move the cut between two clips to the playhead. | A cut point should move. |
| ui.rolling_edit_tool | Drag the cut between two clips to move it; the total length stays the same (N). | Moving a cut a little earlier or later. |
| ui.run_recipe | Run a saved recipe on this project as one undo step (nothing changes if a step is refused). | Repeating saved steps. |
| ui.run_recipe_on_files | Run a recipe on several media files, each in its own new project. | The same steps are needed for a batch of recordings. |
| ui.run_self_test | Test every feature automatically on sample media in the background and open one report of bugs, errors and slowness. | After an update, before a big project, or when something seems wrong. |
| ui.save_a_crash_report | Review and save a ZIP about a crash or error (no keys, recordings or media; nothing is sent), and optionally open a pre-filled GitHub issue. | Cutroom crashed or showed an error and you want it fixed. |
| ui.save_as_effect_package | Save the selected clip's effects as a .cutroomfx package; ticked values become named controls. | A look made of several effects should be reused or shared. |
| ui.save_latest_changes_as_recipe | Save your latest changes as a recipe that can be replayed as one undo step. | You will do the same steps again. |
| ui.save_my_last_edit_as_a_skill | Turn your own recent edit of this project into a skill you check before Save. | Teaching Auto Edit to edit the way you just did. |
| ui.save_project | Save the project to its file. | After changes worth keeping. |
| ui.save_project_as | Save the project under a new name or place. | Keeping a copy or a new version. |
| ui.save_selected_effect_as_preset | Save the selected effect (values and animation) as a preset. | Reusing a look or move. |
| ui.save_selected_graphic_as_title_preset | Save the selected title's look as a preset. | Reusing a title style. |
| ui.save_selection_as_library_template | Save the selected title or layer group as a library template with its parameters declared from its layers (text, colours, fonts, pictures, duration), for the Templates panel, Auto Edit and Template Studio. | A title you made should be reusable with other words and colours. |
| ui.save_selection_as_motion_title_template | Save the selected layers as a motion title template. | Reusing an animated title. |
| ui.save_text_as_caption_template | Save the selected caption's look as a caption template. | Reusing a caption style. |
| ui.scopes | Show the Scopes panel (histogram, waveform, vectorscope, parade). | Judging exposure and colour. |
| ui.search_commands | Find any command by typing its name. | You know what you want but not where it is. |
| ui.selection_tool | Select, move and trim clips. | Normal editing. |
| ui.separate_audio_from_video_unlink | Give the clip's sound its own clip on an audio track. | J / L cuts or replacing sound. |
| ui.sequence_motion_blur | Motion blur for animated layers. | Fast moves look stroboscopic. |
| ui.sequence_settings | Frame size, frame rate and name of the sequence. | The output format must change. |
| ui.set_up_local_ai | Check this PC and install a model that plans Auto Edit offline (llama.cpp and Qwen3), in one click. | Auto Edit should work without the internet or a paid key. |
| ui.set_visual_layer_parent | Attach a layer to a parent layer. | One layer should follow another. |
| ui.show_ai_changes_on_timeline | Show or hide Auto Edit's changes overlay on the timeline: what the latest AI edit added, removed or changed, each with the reason of its plan step, the checks' open notes pinned to their times, and a small list that seeks on click. It clears at your next edit or with Clear. | Reviewing an AI edit in minutes, right on the timeline. |
| ui.show_speakers_on_captions | Show who speaks on the captions: the speaker's name before the words, a colour for each speaker, or plain again. | Viewers should see who says what. |
| ui.shuttle_backward | Play backwards (press again for faster). | Searching backwards. |
| ui.slide_selected | Move a clip between its neighbours. | A shot should move without gaps. |
| ui.slip_selected | Show an earlier or later part of the source in the same place. | The right content is a bit off. |
| ui.smooth_speed_ramp_render_new_media | A smooth speed ramp rendered as new media. | A smooth speed change. |
| ui.snap_in_timeline | Snapping on or off (S): clips, the playhead and markers pull to each other when dragged close. | A clip must go to an exact place that snapping keeps pulling away from. |
| ui.speed_ramp_stepped | Speed changing in steps inside one clip. | A gradual speed change. |
| ui.speed_up_quiet_parts | Find the pauses of the selected talk clip and play the ones you tick faster (2-4x) instead of cutting them; the speech stays untouched and one undo restores them. | A tutorial or screen recording whose quiet parts should go by quickly, not vanish. |
| ui.split_at_playhead | Cut the selected clip at the playhead. | A clip must be divided. |
| ui.spring_motion | Animate one value of the selected clip's effect like a spring (stiffness, damping, mass): a pop or bounce that settles, one key per frame from the playhead. | A logo should pop in, a counter should snap to its value. |
| ui.stabilize_clip_render_new_media | Steady shaky footage (renders new media). | Handheld shots shake. |
| ui.stop_the_skill_run | Stop the skill that runs now (Claude Code and its tools end); nothing is added. Saying "stop" in the Vidu chat does the same. | A skill run is not wanted any more. |
| ui.style_library_nafay_3d | Open your Style Library: the 62 Nafay 3D styles as posters with a filter and a family list; click one to see it move. "Use for the Next Edit" makes the next Vidu edit's animation in that style; "Make a Story with This Style..." has Claude write this sequence's animation in it, in the background, and puts it on the timeline (one undo step). "Show the storyboard first" lists the beats before the build (nothing waits for you). | You want to see the styles, or choose the look of the next animation yourself. |
| ui.style_profiles_and_decision_log | Style versions and the decision log. | Rolling back a style or reading what was learned. |
| ui.sync_clip_to_reference_by_sound | Line up a clip with a reference by matching their sound. | Camera and recorder sound. |
| ui.sync_clip_to_reference_by_timecode | Line up a clip with a reference by timecode. | Cameras with matching timecode. |
| ui.system_capabilities | What this PC can do (encoders, GPU, models). | Checking hardware support. |
| ui.teach_a_style | Describe a style in your own words (English, Roman Urdu or Urdu); Cutroom shows each part it understood and the tool that does it, you correct any line and save it as your own style. | You can say how the edit should look, with or without a reference video. |
| ui.track_matte | Use the track above as a matte. | Picture inside text or a shape. |
| ui.track_select_tool | Click to select a clip and every clip after it on its track (A); Shift+click for every track. | Moving the rest of a sequence along. |
| ui.transcribe_media_offline_whisper | Turn speech into text on this PC, with word timings. | Captions, search or cuts need a transcript. |
| ui.type_timeline_in_and_out | Type the timeline's In and Out as timecode in a small window. | The range must start or end at an exact time. |
| ui.type_tool | Click the picture in the monitor and type a title there (T). | A quick title on the picture. |
| ui.undo | Undo the last change. | A change was a mistake. |
| ui.ungroup_keep_local_animation | Dissolve a group, keeping each layer's animation. | A group should become separate layers. |
| ui.watch_folders | Choose folders whose new files are planned automatically (an Auto Edit goal or a recipe) and wait for review. | Recordings arrive in a folder regularly. |
| ui.what_auto_edit_learned | See the suggestions Auto Edit made from your corrections and the preferences it follows; accept, dismiss, pause or delete them. | Auto Edit should learn your habits, with your approval. |
| ui.what_changed_and_why | List what the latest AI edit changed, with each proposal's reason and how sure Auto Edit was, in a window that blocks nothing. | Checking what Auto Edit just did and why. |
| ui.what_cutroom_can_do | Open a plain page of everything Cutroom can do: every tool by group with what it does, when and when not to use it, the editing words (Short, Reel, hook, lower third ...), the platforms' sizes and limits, and which AI does which job. Made from Cutroom's own command list, so it is current after every update. | You want to know which tools exist, what one is for, or what Cutroom's AI knows. |
| ui.workspace_media_bin_above_picture_and_motion | Show the Media Bin above Picture and Motion in Editing. | Seeing both at once instead of tabs. |
| ui.zoom_to_fit_sequence | Fit the whole sequence in the timeline view. | Seeing the whole edit. |
| ui.zoom_tool | Click to zoom in where you click; Alt+click zooms out (Z). | Looking closely at a few frames. |
