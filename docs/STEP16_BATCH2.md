# Step 16, batch 2: captions, transcript, text, type tool, meters, sound, track headers

The contract for UI_GAP_LIST.md section F items 9 to 15 (gap rows 14, 15, 16, 17, 18, 19 and 11), written before
the code. Each row's full text is in UI_GAP_LIST.md section B. Section C lists what is already equal or better, and
that is not rebuilt. Batch 1 (docs/STEP16_DAILY_TOOLS.md) supplies the shared widgets: timecode.TimecodeEdit,
hot_number.HotNumber and AngleDial, and the Properties panel's pattern. A panel never changes the project itself.
It emits `commandRequested(command_id, args)` or `commandsRequested(label, [(command_id, args), ...])`, and the
window runs them through the command layer as one undo step (`MainWindow._run_panel_command` and
`_run_panel_commands`). Every new command has a test example, passes the validator and undoes exactly.

## 1. New commands (project.py, command_catalog.py)

| Command | What it does |
| --- | --- |
| `captions.add(at_ms, text="", duration_ms=2000)` | A caption at `at_ms` on the first caption track (a Video track named "Captions..."). When there is none, the track is made with the default caption look (`motion_templates.default_caption`). The caption is shortened to the next caption's start and refused when no room is left. Returns the clip id. |
| `captions.split(clip_id, at_char, at_ms=None)` | Splits the caption's text at a character offset. The first part keeps the start. The second starts at `at_ms`, or by default at the share of the characters, on a frame. Word timings follow their words. Returns the new clip id. |
| `captions.merge(clip_id)` | Joins the caption to the next one on its track. The texts are joined with a space and the end becomes the next caption's end. |
| `captions.replace_text(find, replace, match_case=False, whole_words=False)` | Changes every caption's text on caption tracks in one undo step. Returns the number of captions changed. Urdu and Hindi text are compared as written, with no case folding. |
| `captions.set_times(clip_id, start_ms, end_ms)` | Sets one caption's In and Out together. It is refused with a sentence when it would overlap a neighbour or last less than a frame. |
| `source.sound_type(source_ids, kind)` | Records the kind of sound for each media file: "dialogue", "music", "effects", "ambience" or "" (none). It is stored as `Source.sound_type`, which needs schema 14 and a migration that defaults to "". |
| `audio.master_gain(gain_db)` | The sequence's master volume, from -60 to +12 dB. It is stored as `Project.master_gain_db` (schema 14), applied after the buses in preview and export alike (media_engine's mix). The default is 0. |
| `audio.match_loudness(clip_ids, target_lufs, measured)` | `measured` maps each clip id to its measured integrated LUFS. The command sets each clip's gain so it reaches the target, clamped to -60..+24 dB. The window measures in the background with `media_engine.analyze_loudness` on the clip's range, and the command never measures. |

Commands that already exist are reused, not rebuilt: `timeline.extract_many` (the Transcript panel's delete),
`graphic.update` (caption and title text and look), `captions.restyle`, `audio.clip`, `audio.processing` (the
cleanup chain), `track.state`, `graphic.add` (the Type tool) and `clip.move` / `clip.trim`.

## 2. The Captions panel (captions_panel.py; row 14)

`CaptionsPanel(QWidget)` with the signals `commandRequested`, `commandsRequested`, `seekRequested(int ms)`,
`playRangeRequested(int start_ms, int end_ms)` and `exportRequested(str fmt)` ("srt", "vtt", "ass" or "burn").

- `set_context(project, playhead_ms, fps)`: one row per caption on caption tracks, in time order. Each row has its
  number, the In and Out as TimecodeEdit, and the text edited in place. Urdu and Arabic text run right to left, so
  the row's direction follows the text.
- `update_playhead(ms)` highlights the caption under the playhead and scrolls to it.
- Clicking a row seeks to its In. The row's play button plays that line. The "+" button adds a caption at the
  playhead (`captions.add`).
- Split at the text cursor (`captions.split`), Merge with next (`captions.merge`), and Find and replace
  (`captions.replace_text`).
- A style choice: the project's caption looks and the Brand Kit's, applied with `captions.restyle` from a caption
  that has that look. There is no new style system here, because row 46 comes later.
- A menu holds Export SRT, VTT and ASS and Burn in (`exportRequested`; the window uses its existing export paths).
- When there are no captions, the panel says so in a sentence and offers Auto Captions... and Captions from
  Transcript, which are the existing window actions.
- The window adds it as the dock "captions" (title "Captions"), in front in the Captions workspace. Double-clicking
  a caption clip on the timeline brings it to the front and selects that row (row 3).

## 3. The Transcript panel (transcript_panel.py; row 15)

`TranscriptPanel(QWidget)` with the signals `commandRequested`, `seekRequested(int)`,
`makeCaptionsRequested(list ranges)` and `transcribeRequested(str source_id)`.

- `set_context(project, playhead_ms, fps)`: the sequence's words in paragraphs. The words come from each clip's
  `source.transcript_words` (or from `transcript` cues when there are no word timings), mapped into sequence time
  through the clip's In, start and speed. Words outside a clip's range are left out, and a disabled clip's words
  are left out. A new paragraph starts at a pause of 1.5 s or more, or at a speaker change (`subtitles.speaker_of`).
- While playing, `update_playhead(ms)` lights the spoken word. Clicking a word seeks to it.
- Select words and press Delete or "Remove": `timeline.extract_many` with the selected words' sequence ranges,
  merged when they touch, on frame boundaries. A protected range is refused with the editor's own sentence.
- Pauses longer than 0.7 s show as a chip "[· · ·]" that can be selected like a word. "Remove pauses longer than
  [0.7] s" removes them all in one step. Fillers (`speech_cleanup.filler_words`) are underlined.
- A search field that finds and selects matches. "Make captions" turns the selection, or everything, into captions
  through the existing captions-from-transcript path, with `makeCaptionsRequested` and the ranges.
- A clip with no transcript shows a line "talk.mp4 has no transcript" with a Transcribe button
  (`transcribeRequested`; the window runs the existing offline transcription).
- The window adds it as the dock "transcript" (title "Transcript"), tabbed in the Captions workspace and beside
  Properties in Editing.

## 4. The Text panel and the Type tool (text_panel.py, canvas_tools.py; rows 16 and 17)

`TextPanel(QWidget)` for the selected text graphic, with `commandRequested`, `commandsRequested` and
`previewRequested`. It is built from HotNumber, like the Properties panel.

- Layers: when the title is a composition (a title in several parts), a list of its text and shape layers, each
  with an eye. One layer at a time is edited.
- Text: font (`QFontComboBox`), style (bold, italic, underline), size, alignment buttons and letter spacing.
- Appearance, one row per kind, each with a tick, a colour swatch and a value. Fill is `color` and `fill_enabled`.
  Stroke is `stroke_color` and `stroke_width`. Background is `background`. Shadow is the clip's Drop Shadow
  effect, made on the first tick. Gradient is `gradient_color` and `gradient_angle` through AngleDial. Several
  strokes are row 44 (the renderer) and are not part of this batch.
- Align and Transform: X, Y, W and H, plus the six align buttons (left, centre and right of the frame, top, middle
  and bottom), using the existing graphic fields.
- Every change goes through `graphic.update` (one undo per gesture). The text box sends its change when you leave
  it or press Ctrl+Enter.
- The Type tool: press T, or click the T button in the timeline's tool row, then click the Program monitor. A
  text box appears there and you type on the picture (`canvas_tools`). The clip goes on the first free Video track
  above the target, at the playhead, with the default length (Preferences "Default title length", 5 s) and the
  last text look used. Esc or a click outside ends typing, and the Text panel comes to the front (row 3). The
  timeline's tools become Select (V), Razor (C) and Type (T).
- The window adds it as the dock "text" (title "Text"), in front in the Graphics workspace and tabbed in Editing.
  Selecting a title opens it (row 3) in place of the Properties panel's Text part.

## 5. Audio meters (audio_meter.py, live_playback.py; row 18)

- `LivePlayback` emits `levels(float left_db, float right_db)` about 20 times a second from the PCM it writes to
  the audio sink. It is measured on the played samples, so mute, solo, the mix and the master are included. This
  costs no extra decoding.
- `MetersPanel(QWidget)`: a tall stereo meter from 0 to -60 dB with ticks every 6 dB, a peak hold of 1.5 s, and
  red clip lights at or above -0.1 dBFS that reset on click. A short-term loudness readout (3 s, LUFS, an
  approximation from the PCM with the K-weighting filter) has a target line at -14 / -16 LUFS. When it is not
  playing it shows "-inf" and rests.
- The monitor's small LevelMeter also follows live playback.
- The window adds it as the dock "meters" (title "Meters"), narrow, beside the timeline in Editing and in Audio.

## 6. The Sound panel, part 1 (sound_panel.py; row 19)

`SoundPanel(QWidget)` for the selected clips, with `commandRequested`, `commandsRequested`,
`measureRequested(list clip_ids, float target_lufs)` and `previewRequested`.

- Kind buttons: Dialogue, Music, Effects and Ambience (`source.sound_type`, remembered per media). The sections
  follow the kind, and a clip without a kind shows the four buttons with a line explaining them.
- Dialogue: Loudness, with "Auto-match" to -16 LUFS (talks) or -14 LUFS (Shorts). The window measures in the
  background and runs `audio.match_loudness`. Repair has ticks, each with one HotNumber: Reduce noise, Reduce
  rumble, and De-ess (the existing cleanup chain's parameters through `audio.processing`). Clarity has Dynamics
  (compressor) and EQ (the mid boost). Presets are "Clean voice", "Phone recording" and "Noisy room", each one
  undo.
- Music: Level (clip gain) and "Duck under dialogue", which uses the existing ducking (`track.state` duck_under /
  duck_ratio on the music track).
- Effects and Ambience: Level only, for now.
- A badge on timeline clips with a kind: a small D / M / E / A letter (timeline_widget draws it from
  `Source.sound_type`).
- The window adds it as the dock "sound" (title "Sound"), in front in the Audio workspace. Selecting a sound-only
  clip opens it (row 3).

## 7. Track headers (timeline_widget.py; row 11)

- Each track header has a target tab (V1 / A1, lit when it is the target; a click targets it, which replaces the
  toolbar combo's job), an eye (picture tracks) or M / S (sound tracks), and a lock. Double-click the name to
  rename it (`track.rename`).
- Drag a row's lower edge to resize that row from 40 to 160 px. Alt plus the mouse wheel resizes every row.
  Small, Medium and Large are in the header's right-click menu. Heights are kept per sequence in the view
  settings, not in the project.
- A Master row at the bottom with the master volume (`audio.master_gain`, section 1).
- The toolbar's Lock / Mute / Solo / Hide Picture ticks and Gain / Pan boxes go. They stay hidden, as in batch 1,
  for scripts and tests.
- The timeline's tool row gains Type (T) for section 4.

## Ownership and order

- Wave 1, in parallel: the commands (section 1), the Captions panel (2), the Text panel and the Type tool (4), and
  the track headers (7).
- Wave 2: the Transcript panel (3), then the meters and the Sound panel (5 and 6). Each builds on wave 1's
  commands and on the window integration.
- The coordinator wires every panel into main_window.py, the workspaces (with STATE_VERSION 6) and the menus and
  ui_command_catalog, and writes one window test per wave.
