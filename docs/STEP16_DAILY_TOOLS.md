# Step 16, batch 1: the daily tools (UI_GAP_LIST.md section F, rows 5, 6, 9, 3, 7 and 10)

The contract for the first batch of the daily-use gaps, written before the code. The rows' full text is in
UI_GAP_LIST.md section B; section C lists what is already equal or better and is not rebuilt. Every change still goes
through the command layer (one undo per gesture); every new command has a test example.

## Row 5: timecode everywhere (timecode.py, new)

```
frame_of(ms, fps) -> int                         # the frame showing at ms (exact Fraction arithmetic; 29.97 / 23.976 too)
ms_of(frame, fps) -> int                         # the frame's start, whole ms (round half up), so ms_of(frame_of(t)) <= t
format_tc(ms, fps, *, show="timecode") -> str    # "HH:MM:SS:FF" (non-drop, frames of the sequence rate); show="seconds"
                                                 # -> "12.345 s"; negative -> "-00:00:01:05"
parse_tc(text, fps, *, now_ms=0) -> int          # "01:02:03:04", "2:03:04", "3:04", "125f" (frames), "12.5s", "12.5",
                                                 # "+10f" / "-1s" / "+2" (relative to now_ms); ValueError with a sentence
TimecodeEdit(QLineEdit)                          # shows format_tc; type and Enter -> valueChanged(int ms); Up / Down one
                                                 # frame (Shift: one second); set_fps(fps), set_ms(ms), ms(), set_range(lo, hi)
```

Preferences gain "Time display": Timecode (default) or Seconds; every TimecodeEdit follows it.

## Row 6: drag-to-change numbers and reset (hot_number.py, new)

```
HotNumber(QWidget)   # a number shown as text: drag left / right changes it (Shift x10, Ctrl x0.1, the step per pixel
                     # set by set_step), click to type, Up / Down keys step, the reset button (an arrow) returns to the
                     # default; signals valueChanged(float) while dragging and committed(float) once per gesture
                     # (mouse release, Enter, focus out, reset): the window runs ONE command per committed value
  set_range(lo, hi), set_decimals(n), set_suffix(text), set_default(value), set_value(value), value(),
  set_mixed(True)    # several clips with different values: shows "-" until changed
AngleDial(QWidget)   # a dial for rotation in degrees with the same signals
```

## Row 9: the Properties panel (properties_panel.py, new)

`PropertiesPanel(QWidget)`: one simple panel for the selected clip(s), built from TimecodeEdit and HotNumber.

- `set_context(project, clip_ids, playhead_ms, fps)`; nothing selected: "Select a clip on the timeline."; several:
  only the fields they share, mixed values shown as "-".
- Sections (each collapsible, the open state kept): **Clip** (name, track, Start, In, Out, Duration as timecode;
  Speed %), **Picture** (Opacity, Scale, Position X / Y, Rotation - the clip's Transform effect values, created on the
  first change), **Sound** (Gain dB, Fade in, Fade out, Pan), **Text** (a text graphic: the text, font size, colour,
  alignment).
- Every committed change emits `commandRequested(command_id: str, args: dict)` with an existing command (clip.move,
  clip.trim, clip.speed, clip.transform, audio.clip, graphic.update, clip.rename...); the window runs it through the
  command layer (one undo). The panel never changes the project itself.

## Row 3: panels open by themselves (window integration)

Selecting a clip shows the Properties panel (and its Text section for a title); double-clicking a caption shows the
captions; picking the Razor or Type tool shows its hint. A preference "Open panels automatically" (default on).

## Row 7: the Program monitor's button row (window integration)

Add Marker (M), Mark In (I), Mark Out (O), Go to In (Shift+I), Go to Out (Shift+O), step back / forward a frame
(Left / Right), Play / Stop (Space), Loop In-Out (toggle), Lift (;), Extract ('), Export Frame (Ctrl+Shift+E): one
row of small buttons under the monitor with tooltips naming the key; the existing actions are reused.

## Row 10: keys for cutting talks (project.py commands, command_catalog.py examples)

| Command | What it does | Key |
| --- | --- | --- |
| `timeline.ripple_trim_to_playhead(side, track_ids=None, at_ms=None)` | side "start": every clip under the playhead on the targeted unlocked tracks loses the part before the playhead and everything after moves left (Q); side "end": the part after the playhead (W). Linked picture and sound trim together. | Q / W |
| `timeline.remove_gap(at_ms, track_id)` | the empty space on that track at that time goes, later clips move left - refused with a sentence when it would put linked clips out of sync (their other tracks have no gap there) | Delete on a gap |
| `timeline.close_gaps(track_ids=None)` | every range where all unlocked tracks are empty is removed (a timeline-wide gap), in one step | Sequence > Close All Gaps |
| `timeline.cut_all(at_ms=None)` | every clip under the playhead on unlocked, unhidden tracks is split there | Ctrl+Shift+K |

Each with a test example on the basic fixture, the validator's check and an exact undo.
