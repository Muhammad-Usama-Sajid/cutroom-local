"""The registered project commands: metadata for every editing method of the Editor (owner's command layer).

Each entry gives the command id, title, plain description, "use when" line, goal tags, flags, parameter ranges and a
TEST EXAMPLE (Build Addendum r3: every command carries one) that runs on the small fixture project below. The
parameters themselves come from the method's signature. install_commands() registers and wraps them all
(command_layer.install); it is idempotent and runs when this module is imported by the app.

Example format: {"fixture": "basic", "args": {...}, "expect": "change" | "same", "setup": [[command_id, {args}], ...]}.
"@name" in an argument is a fixture reference (an id, or an object such as a new Source); "$n" is the result of
setup step n.
"""

from __future__ import annotations

from copy import deepcopy

from colour_management import COLOR_INPUTS
import command_layer
from command_layer import CommandSpec, params_of
from transitions import KINDS as TRANSITION_KINDS

# Goal tags (Auto Edit offers a model only the commands tagged for the chosen goal).
CUT, CAPTIONS, SHORTS, AUDIO, GRAPHICS, COLOR, MOTION, ORGANIZE, STRUCTURE, MULTICAM, TALK, DOCUMENTARY = (
    "cutting", "captions", "shorts", "audio", "graphics", "color", "motion", "organize", "structure", "multicam",
    "clean talk", "documentary")


def _e(method, command_id, title, description, use_when, goals=(), *, destructive=False, reversible=True,
       result="", ranges=None, args=None, expect="change", setup=None, fixture="basic"):
    return {"method": method, "id": command_id, "title": title, "description": description, "use_when": use_when,
            "goals": tuple(goals), "destructive": destructive, "reversible": reversible, "result": result,
            "ranges": ranges or {}, "example": {"fixture": fixture, "args": args or {}, "expect": expect,
                                                **({"setup": setup} if setup else {})}}


MS = {"minimum": 0, "maximum": 86_400_000}
# A sequence's rate: a whole number or a phone's exact ratio ("60000/1001"); the Editor checks it (frame_rate). Read as
# "int" before, it refused the ratio: proof run 2 (2 Dec 2026), IMG_0012 at 59.94 fps got no plan at all.
FPS = {"kind": "any", "description": "frames a second: a whole number (30) or an exact ratio (\"30000/1001\")"}
MARKER_COLORS = ("purple", "red", "orange", "yellow", "green", "cyan", "blue", "pink")  # == project.MARKER_COLORS
LOOK_CHOICES = ("", "clean_cards", "glass_blue", "warm_orange", "mono_gold",
                "fresh_green")  # == ("", *motion_look.LOOKS): no look, or a motion look by key
ENTRIES = [
    # ----- sequence and project
    _e("add_sequence", "sequence.add", "Add sequence", "Create a new empty sequence (its own size, rate and tracks) "
       "sharing the Media Bin, and make it active unless switch is false.",
       "A second version of the edit is needed, such as a vertical Short beside the landscape video.",
       (SHORTS, STRUCTURE), ranges={"fps": FPS}, args={"name": "Vertical", "width": 1080, "height": 1920, "fps": 30}),
    _e("delete_sequence", "sequence.delete", "Delete sequence", "Remove a sequence; the project always keeps one.",
       "A draft sequence is no longer wanted.", (STRUCTURE,), destructive=True,
       setup=[["sequence.add", {"name": "Draft", "switch": False}]], args={"name": "Draft"}),
    _e("rename_sequence", "sequence.rename", "Rename sequence", "Give a sequence a new name.",
       "A sequence name should describe its use (\"Short 1\", \"Full talk\").", (ORGANIZE,),
       args={"old": "@sequence", "new": "Main edit"}),
    _e("switch_sequence", "sequence.switch", "Switch sequence", "Make another sequence the active timeline.",
       "Work continues in another sequence of the project.", (STRUCTURE,),
       setup=[["sequence.add", {"name": "Other", "switch": False}]], args={"name": "Other"}),
    _e("duplicate_sequence", "sequence.duplicate", "Duplicate sequence",
       "Copy the active sequence under a new name and make the copy active. Clips keep their ids; titles and "
       "captions get their own copies, so the original stays as it is.",
       "Changes should go into a new version of the edit (Auto Edit makes a Daily Short in one).",
       (STRUCTURE, CUT, SHORTS), result="sequence name", args={"name": "Auto Edit draft"}),
    # Plan v2 Phase C "Interchange import": reads a file the owner chose (owner-only: auto_plan.NOT_FOR_MODELS).
    _e("import_timeline", "sequence.import_timeline", "Import timeline",
       "Read a timeline from another editor (OpenTimelineIO, Final Cut Pro 7 XML, FCPXML, CMX 3600 EDL, auto-editor "
       "JSON; AAF with the optional pyaaf2) into a NEW sequence named after the file, at its frame rate and size. "
       "Missing media comes in as missing items to relink; what was left out is reported.",
       "An edit made in Premiere, Resolve, Final Cut, Avid or auto-editor should continue in Cutroom.",
       (STRUCTURE,), result="sequence name", args={"path": "@otio_timeline_file"}),
    # The owner's way back from an AI edit (Auto Edit > Restore AI Checkpoint...): no goal tags, never a plan's step.
    _e("restore_checkpoint", "project.restore_checkpoint", "Restore AI checkpoint",
       "Bring the whole project back to a checkpoint Auto Edit saved before one of its edits: every sequence and "
       "the Media Bin as they were then, in one undo step.",
       "An AI edit should be taken back after other edits, or after a restart, when Undo no longer reaches it.",
       destructive=True, args={"project": "@checkpoint_project"}),
    _e("set_sequence_settings", "sequence.settings", "Sequence settings",
       "Change the sequence's frame size, frame rate and name.",
       "The output format changes, for example 1920x1080 to 1080x1920 for Shorts.", (SHORTS, STRUCTURE),
       ranges={"width": {"minimum": 16, "maximum": 7680}, "height": {"minimum": 16, "maximum": 7680}, "fps": FPS},
       args={"width": 1280, "height": 720, "fps": 30}),
    _e("set_timeline_range", "sequence.set_range", "Set timeline In / Out",
       "Mark a range of the timeline (In and Out) for range playback, export or lift / extract.",
       "Only part of the timeline should be played, exported, lifted or extracted.", (CUT,),
       ranges={"start_ms": MS, "end_ms": MS}, args={"start_ms": 1000, "end_ms": 4000}),
    _e("set_motion_blur", "sequence.motion_blur", "Sequence motion blur",
       "Motion blur for animated layers: samples per frame and shutter angle.",
       "Fast animated titles or moves look stroboscopic.", (MOTION,), args={"samples": 4, "angle": 180}),
    _e("normalize_loudness", "audio.normalize_loudness", "Normalize loudness",
       "Shift every sound track's gain by (target - measured) LUFS in one step.",
       "The measured loudness is not the platform target (-14 LUFS for YouTube, TikTok, Instagram).", (AUDIO, TALK),
       ranges={"measured_lufs": {"minimum": -70, "maximum": 0}, "target_lufs": {"minimum": -40, "maximum": -5}},
       args={"measured_lufs": -20.0, "target_lufs": -14.0}),
    # ----- media
    _e("add_source", "media.add", "Add media", "Add a probed media file (video, sound, picture) to the Media Bin.",
       "New footage, music or pictures are needed in the project.", (ORGANIZE,), result="source id",
       args={"source": "@new_source_video"}),
    _e("rename_source", "media.rename", "Rename media", "Rename a Media Bin item in this project (the file keeps its name).",
       "A media name should say what it shows.", (ORGANIZE,), args={"source_id": "@talk", "name": "Interview A"}),
    _e("set_source_label", "media.label", "Colour label", "Give media a colour label (also colours its clips); \"\" clears.",
       "Media should be grouped visually (interviews, B-roll, music).", (ORGANIZE,),
       args={"source_ids": ["@talk"], "label": "green"}),
    _e("move_to_bin", "media.move_to_bin", "Move to bin", "Put media in a Media Bin folder such as Interviews/Day 1.",
       "The Media Bin needs folders.", (ORGANIZE,), result="bin path",
       args={"source_ids": ["@music"], "path": "Music"}),
    _e("relink_source", "media.relink", "Relink media", "Point a media item at a moved or renamed file, keeping clip timing.",
       "A file was moved or renamed and shows as missing.", (ORGANIZE,),
       args={"source_id": "@talk", "new_source": "@talk_moved"}),
    _e("set_source_range", "media.set_range", "Source In / Out", "Set the In and Out of a media item for insert / overwrite.",
       "Only part of a source should be placed on the timeline.", (CUT,), ranges={"in_ms": MS, "out_ms": MS},
       args={"source_id": "@talk", "in_ms": 2000, "out_ms": 8000}),
    _e("set_source_protected_ranges", "media.protect_ranges", "Protected ranges",
       "Store source ranges Auto Edit must never cut (recitation, quotations, key statements).",
       "Some moments of a recording must survive any automatic edit.", (TALK, CUT),
       args={"source_id": "@talk", "ranges": [[1000, 3000]]}),
    _e("set_source_transcript", "media.attach_transcript", "Attach transcript",
       "Attach source-time transcript cues (and word timings) to a media item for search, cuts and captions.",
       "A transcript (SRT / VTT / Whisper) belongs to this media.", (CAPTIONS, TALK),
       args={"source_id": "@talk", "cues": [[0, 1500, "Hello and welcome"], [1500, 3000, "to the talk"]]}),
    _e("replace_font", "text.replace_font", "Replace font", "Swap a (missing) font family on every text layer.",
       "A font is missing on this PC or the look should change everywhere.", (GRAPHICS,), result="layers changed",
       args={"old_family": "Segoe UI", "new_family": "Arial"}),
    # ----- tracks
    _e("add_track", "track.add", "Add track", "Add a video or audio track.", "More layers or sound tracks are needed.",
       (STRUCTURE,), result="track id", ranges={"kind": {"choices": ("Video", "Audio")}}, args={"kind": "Audio"}),
    _e("remove_track", "track.remove", "Delete track", "Delete an empty track.", "An unused track clutters the timeline.",
       (STRUCTURE,), destructive=True, setup=[["track.add", {"kind": "Video"}]], args={"track_id": "$0"}),
    _e("rename_track", "track.rename", "Rename track", "Give a track a new name (1-40 characters).",
       "Tracks should say what they hold (Captions, Music).", (ORGANIZE,), args={"track_id": "@a2", "name": "Music"}),
    _e("move_track_order", "track.move", "Move track", "Move a track up or down in the layer order.",
       "A layer must sit above or below another.", (STRUCTURE,), ranges={"direction": {"choices": (-1, 1)}},
       args={"track_id": "@v1", "direction": 1}),
    _e("set_track_state", "track.state", "Track state",
       "Lock, mute, hide, solo, gain, pan or ducking of a track.",
       "A track must be protected from edits, silenced, hidden, balanced or ducked under speech.", (AUDIO, STRUCTURE),
       ranges={"gain_db": {"minimum": -60, "maximum": 24}, "pan": {"minimum": -1, "maximum": 1}},
       args={"track_id": "@a2", "gain_db": -6.0}),
    _e("set_track_bus", "track.bus", "Route track to bus", "Send a track's sound through an audio bus (\"\" = master).",
       "Several tracks (dialogue, music) should share one fader.", (AUDIO,),
       setup=[["audio.add_bus", {"name": "Dialogue"}]], args={"track_id": "@a1", "bus": "Dialogue"}),
    _e("set_track_matte", "track.matte", "Track matte", "Use the video track above as this track's matte (alpha or luma).",
       "A picture should show only through text or a shape above it.", (GRAPHICS,),
       ranges={"mode": {"choices": ("", "alpha", "alpha_inverted", "luma", "luma_inverted")}},
       args={"track_id": "@v1", "mode": "alpha"}),
    # ----- placing clips
    _e("add_clip", "clip.add", "Add clip", "Place a media item on a track (at the end of the track or at start_ms).",
       "Media should go onto the timeline.", (CUT, STRUCTURE), result="clip id", ranges={"start_ms": MS},
       args={"source_id": "@photo", "track_id": "@v2", "start_ms": 12000, "duration_ms": 3000}),
    _e("add_sources_at", "clip.add_many", "Add several clips", "Place several media items one after another from start_ms.",
       "Several files are dropped on the timeline at once.", (CUT, STRUCTURE), result="clip ids",
       args={"source_ids": ["@photo", "@photo"], "track_id": "@v2", "start_ms": 30000}),
    _e("insert_edit", "clip.insert", "Insert at playhead", "Insert the source's In / Out at a position, moving later clips right.",
       "New material goes between existing clips without covering them.", (CUT,), result="clip id",
       args={"source_id": "@photo", "track_id": "@v1", "position_ms": 10000}),
    _e("overwrite_edit", "clip.overwrite", "Overwrite at playhead", "Place the source's In / Out at a position over what is there.",
       "New material should replace part of the timeline.", (CUT,), destructive=True, result="clip id",
       args={"source_id": "@photo", "track_id": "@v1", "position_ms": 2000}),
    _e("paste_clips", "clip.paste", "Paste clips", "Paste copied clips (with effects) so the first starts at a position.",
       "Clips should be repeated or moved with their effects.", (CUT,), result="clip ids",
       args={"records": "@records", "position_ms": 40000}),
    _e("freeze_frame", "clip.freeze_frame", "Freeze frame", "Insert a still hold of one frame (the still joins the bin).",
       "A moment should pause on screen (emphasis, a title over a still).", (CUT, SHORTS), result="clip id",
       args={"clip_id": "@v1a", "position_ms": 2000, "image_source": "@still", "hold_ms": 1500}),
    _e("add_adjustment_layer", "graphic.adjustment_layer", "Adjustment layer",
       "A new top video track holding an adjustment clip: its effects change everything beneath.",
       "One look (colour, blur) should apply to several clips at once.", (COLOR,), result="clip id",
       ranges={"start_ms": MS}, args={"start_ms": 0, "duration_ms": 5000}),
    # ----- moving and trimming
    _e("move_clip", "clip.move", "Move clip", "Move a clip to a new start (and optionally another track).",
       "A clip is in the wrong place.", (CUT,), ranges={"start_ms": MS}, args={"clip_id": "@title", "start_ms": 6000}),
    _e("move_clips", "clip.move_many", "Move several clips", "Move several clips together (one undo).",
       "A group of clips must shift together.", (CUT,), args={"moves": [["@title", 7000, "@v2"]]}),
    _e("nudge_clip", "clip.nudge", "Nudge clip", "Move a clip by whole frames.", "Sync needs a frame-exact adjustment.",
       (CUT,), result="frames moved", args={"clip_id": "@title", "frames": 3}),
    _e("nudge_clips", "clip.nudge_many", "Nudge clips", "Move several clips by whole frames.", "Several clips are a few frames off.",
       (CUT,), args={"clip_ids": ["@title"], "frames": 2}),
    _e("reorder_clip", "clip.reorder", "Move clip earlier / later", "Swap a clip with its neighbour on the track.",
       "The order of two shots should change.", (CUT, STRUCTURE), ranges={"direction": {"choices": (-1, 1)}},
       args={"clip_id": "@v1a", "direction": 1}),
    _e("split_clip", "clip.split", "Split clip", "Cut a clip in two at a timeline position.",
       "A clip must be divided to remove or move a part.", (CUT, TALK), result="new clip id",
       ranges={"position_ms": MS}, args={"clip_id": "@v1a", "position_ms": 4000}),
    _e("trim_clip", "clip.trim", "Trim clip", "Set a clip's In and Out in source time (keep_end keeps its end in place).",
       "A clip starts or ends at the wrong moment.", (CUT, TALK), ranges={"in_ms": MS, "out_ms": MS},
       args={"clip_id": "@v1a", "in_ms": 1000, "out_ms": 9000}),
    _e("ripple_trim", "clip.ripple_trim", "Ripple trim", "Trim a clip and close the gap by moving later clips.",
       "Trimming should not leave a gap.", (CUT, TALK), ranges={"new_in": MS, "new_out": MS},
       args={"clip_id": "@v1a", "new_in": 0, "new_out": 8000}),
    _e("roll_edit", "clip.roll", "Roll edit", "Move the cut between a clip and the next one, keeping the total length.",
       "A cut point between two shots should move.", (CUT,), ranges={"boundary_ms": MS},
       args={"clip_id": "@v1a", "boundary_ms": 9000}),
    _e("slip_clip", "clip.slip", "Slip clip", "Show an earlier or later part of the source without moving the clip.",
       "The right content is a little earlier or later in the source.", (CUT,), args={"clip_id": "@v1b", "delta_ms": 1000}),
    _e("slide_clip", "clip.slide", "Slide clip", "Move a clip between its neighbours, which adjust their lengths.",
       "A shot should move without leaving gaps.", (CUT,),
       setup=[["clip.add", {"source_id": "@talk", "track_id": "@v1", "start_ms": 20000, "in_ms": 30000,
                            "duration_ms": 5000}]],
       args={"clip_id": "@v1b", "delta_ms": 500}),
    _e("remove_clip", "clip.remove", "Delete clip", "Delete a clip (ripple closes the gap).",
       "A clip is not wanted.", (CUT, TALK), destructive=True, args={"clip_id": "@title", "ripple": False}),
    _e("remove_clips", "clip.remove_many", "Delete clips", "Delete several clips (no ripple).", "Several clips are not wanted.",
       (CUT,), destructive=True, args={"clip_ids": ["@title"]}),
    _e("lift_range", "timeline.lift", "Lift range", "Remove everything between In and Out on unlocked tracks, leaving a gap.",
       "A section should go but timing after it must stay.", (CUT,), destructive=True, result="clips affected",
       ranges={"start_ms": MS, "end_ms": MS}, args={"start_ms": 2000, "end_ms": 3000}),
    _e("extract_range", "timeline.extract", "Extract range", "Remove a range from every track and close the gap (ripple).",
       "A section (a pause, a mistake) should go and the rest move up.", (CUT, TALK), destructive=True,
       ranges={"start_ms": MS, "end_ms": MS}, args={"start_ms": 2000, "end_ms": 3000}),
    _e("extract_ranges", "timeline.extract_many", "Extract ranges",
       "Remove several ranges from every unlocked track and close the gaps, in one step.",
       "Many pauses or fillers should be cut at once (clean talk).", (CUT, TALK), destructive=True,
       result="ranges removed", args={"ranges": [[1000, 1500], [6000, 6400]]}),
    # Time stretch (time_stretch.py, plan v2 Phase C): the pauses played faster instead of cut; the rate conform.
    _e("speed_up_ranges", "timeline.speed_up_many", "Speed up ranges (quiet parts)",
       "Play several timeline ranges (the pauses of a talk, from Find Pauses) faster instead of cutting them: on "
       "every unlocked track a video or audio clip is split at the range edges and the part inside gets the "
       "speed (sound keeps its pitch), a title keeps one clip and loses the saved time, and what follows moves "
       "up. The speech around the ranges is untouched. Speed 1.25-4.",
       "A tutorial, screen recording or cooking step whose quiet parts should go by quickly but not disappear.",
       (CUT, TALK), result="ms saved", ranges={"speed": {"minimum": 1.25, "maximum": 4.0}},
       args={"ranges": [[1000, 1500], [6000, 6400]], "speed": 4.0}),
    _e("conform_clip_rate", "clip.conform_rate", "Conform clip to the sequence rate",
       "Play a video clip whose file has another frame rate one source frame per sequence frame, as a constant "
       "speed with the sound stretched to match (23.976 fps into 24 = 1.001x, 25 into 24 = 1.0417x, 60 into 30 = "
       "0.5x); the source span stays the same. Refused when the rates already agree.",
       "A 23.976 or 25 fps file sits in a 24 or 30 fps sequence and should not judder or drift.",
       (CUT, MOTION), result="the speed set",
       setup=[["sequence.settings", {"width": 1920, "height": 1080, "fps": 25}]], args={"clip_id": "@v1b"}),
    # Keys for cutting talks (step 16, row 10): Q / W, Delete on a gap, Close All Gaps, Cut All Tracks.
    _e("ripple_trim_to_playhead", "timeline.ripple_trim_to_playhead", "Ripple trim to playhead (Q / W)",
       "Side \"start\" (Q) removes from the cut before the playhead to the playhead, side \"end\" (W) from the "
       "playhead to the next cut. The cuts are the clip edges on the targeted tracks (track_ids; every unlocked "
       "track when left out). The part goes from every track and the rest moves left, so picture and sound stay "
       "in sync. Returns the ms removed.",
       "A talk is cut at the playhead: what comes before it (Q) or after it (W), up to the cut, should go without "
       "leaving a gap.", (CUT, TALK), destructive=True, result="ms removed",
       ranges={"side": {"choices": ("start", "end")}, "at_ms": MS}, args={"side": "start", "at_ms": 13000}),
    _e("remove_gap", "timeline.remove_gap", "Close gap",
       "Remove the empty space at at_ms on one track; the later clips on that track move left, with their linked "
       "picture or sound when its track has the same gap. Refused when linked clips would go out of sync.",
       "One track has an unwanted empty space between two clips.", (CUT,), result="ms removed",
       ranges={"at_ms": MS},
       setup=[["clip.add", {"source_id": "@photo", "track_id": "@v2", "start_ms": 8000, "duration_ms": 3000}]],
       args={"at_ms": 6000, "track_id": "@v2"}),
    _e("close_gaps", "timeline.close_gaps", "Close all gaps",
       "Remove every stretch where all the targeted tracks are empty (track_ids; every unlocked track when left "
       "out), the one at the start included, in one step; what follows moves left and other tracks lose the same "
       "stretch. Nothing changes when there is no gap.",
       "Cuts or deletions left empty stretches (black, silence) in the sequence.", (CUT, TALK), destructive=True,
       result="ms removed",
       setup=[["clip.add", {"source_id": "@photo", "track_id": "@v2", "start_ms": 25000, "duration_ms": 3000}]]),
    _e("cut_all", "timeline.cut_all", "Cut all tracks",
       "Split every clip under the playhead on the unlocked, visible tracks; locked and hidden tracks and protected "
       "parts of the media are left alone. Returns the new pieces after the cut.",
       "Everything at one moment (picture, sound, music, titles) should be cut at once.", (CUT, TALK),
       result="clip ids", ranges={"at_ms": MS}, args={"at_ms": 3000}),
    _e("rename_clip", "clip.rename", "Rename clip", "Name a clip on the timeline (\"\" = the media name).",
       "A clip's role should be readable on the timeline.", (ORGANIZE,), args={"clip_id": "@v1a", "name": "Opening"}),
    _e("set_clips_enabled", "clip.enable", "Enable / disable clips", "Disabled clips stay on the timeline but are not rendered.",
       "A clip should be hidden temporarily without deleting it.", (CUT,), args={"clip_ids": ["@title"], "enabled": False}),
    _e("set_clip_speed", "clip.speed", "Clip speed", "Constant speed 25-400 %, keeping the same source span.",
       "A moment should be slower (emphasis) or faster (boring part).", (CUT, SHORTS, MOTION),
       ranges={"speed": {"minimum": 0.25, "maximum": 4.0}, "interpolation": {"choices": ("sample", "blend", "flow")}},
       args={"clip_id": "@v1b", "speed": 2.0}),
    _e("speed_ramp", "clip.speed_ramp", "Stepped speed ramp", "Split a clip into steps whose speeds go from start to end speed.",
       "Speed should change gradually inside one shot.", (MOTION, SHORTS), result="clip ids",
       ranges={"start_speed": {"minimum": 0.25, "maximum": 4.0}, "end_speed": {"minimum": 0.25, "maximum": 4.0},
               "steps": {"minimum": 2, "maximum": 24}},
       args={"clip_id": "@v1b", "start_speed": 1.0, "end_speed": 0.5, "steps": 3}),
    _e("replace_clip_media", "clip.replace_media", "Replace clip media",
       "Point one clip at new media that holds exactly its range (stabilized, reversed).",
       "Rendered new media (stabilize, reverse) should replace a clip's media.", (CUT,), result="source id",
       args={"clip_id": "@v1a", "new_source": "@rendered_10s"}),
    _e("retime_clip_media", "clip.retime_media", "Re-timed media", "Point a clip at re-timed media (a smooth speed ramp).",
       "A smooth speed ramp was rendered and replaces the clip.", (MOTION,), result="source id",
       args={"clip_id": "@v1b", "new_source": "@rendered_12s", "duration_ms": 12000}),
    _e("set_clip_blend_mode", "clip.blend_mode", "Blend mode", "How a layer mixes with the layers beneath.",
       "A light leak, texture or overlay should blend (screen, multiply...).", (GRAPHICS, COLOR),
       ranges={"mode": {"choices": ("normal", "multiply", "screen", "overlay", "addition", "lighten", "darken",
                                    "difference")}}, args={"clip_id": "@title", "mode": "screen"}),
    _e("set_clip_framing", "clip.framing", "Fit / fill", "Fit or fill the frame with a clip, or reset its framing.",
       "A picture does not fill the frame or is cropped badly.", (SHORTS, MOTION),
       ranges={"mode": {"choices": ("fit", "fill", "reset")}}, args={"clip_id": "@v1a", "mode": "fill"}),
    _e("set_transform_values", "clip.transform", "Move / scale / rotate", "Set position, scale, rotation or opacity of a clip.",
       "A clip should be placed, zoomed (punch-in) or rotated.", (MOTION, SHORTS),
       args={"clip_id": "@v1a", "values": {"scale": 1.2}}),
    _e("reframe_clip", "clip.reframe", "Reframe", "Fill the canvas and follow a subject with the clip's Transform.",
       "A landscape shot must fit a vertical frame, following the speaker.", (SHORTS,), result="effect id",
       ranges={"lower_values": {"description": "Two speakers: the clip keeps the top half (values) and a silent "
                                               "copy on a new video track shows the bottom half with these keys."}},
       args={"clip_id": "@v1a", "values": {"scale": [[0, 1.8]], "x": [[0, 0.1], [5000, -0.1]]}}),
    _e("isolate_subject", "clip.isolate_subject", "Isolate subject", "Attach a person mask and the Subject Isolation effect.",
       "The background behind a speaker should be blurred, dimmed or removed.", (SHORTS, COLOR), result="effect id",
       args={"clip_id": "@v1a", "record": "@mask_record"}),
    _e("remove_subject_isolation", "clip.remove_subject_isolation", "Remove subject isolation",
       "Remove a clip's person mask and its Subject Isolation effect.", "Background isolation is no longer wanted.",
       (SHORTS,), setup=[["clip.isolate_subject", {"clip_id": "@v1a", "record": "@mask_record"}]],
       args={"clip_id": "@v1a"}),
    # Text Behind the Subject (text_behind.py, plan v2 Phase C): the title sits between the picture and the person.
    _e("put_title_behind_subject", "title.behind_subject", "Put title behind the speaker",
       "Copy the speaker's video clip onto a new video track right above the title, trimmed to the title's time, "
       "silent, with its person mask and the background removed, so the title sits behind the person. The "
       "speaker's clip needs a person mask (Isolate Subject) unless a mask record is given.",
       "A title or big words should appear behind the speaker, as in Shorts and reels.", (GRAPHICS, SHORTS),
       result="clip id of the cut-out", ranges={"feather": {"minimum": 0, "maximum": 40}},
       args={"title_clip_id": "@title", "speaker_clip_id": "@v1a", "record": "@mask_record"}),
    # Decision 67 (title_behind_words.py): big words AND the speaker's cut-out above them in one step.
    _e("insert_title_behind_speaker", "title.behind_speaker", "Big words behind the speaker",
       "Put 1-4 big words (the look's headline font, high in the frame) behind the speaker in ONE step: the words "
       "on a new video track, the speaker's cut-out (person mask) above them. The speaker's clip needs a person mask "
       "(Isolate Subject) unless a mask record is given.",
       "A key moment - the hook headline, a number, one key word - should sit behind the speaker (at most 3 a "
       "minute, at least 8 s apart, never over recitation).", (GRAPHICS, SHORTS), result="the two clip ids",
       ranges={"duration_ms": {"minimum": 500, "maximum": 20000}, "size": {"minimum": 0, "maximum": 0.6}},
       args={"text": "SABR", "start_ms": 1000, "duration_ms": 2000, "speaker_clip_id": "@v1a",
             "record": "@mask_record"}),
    # Object Mask (object_mask.py, plan v2 Phase C): click any object; it is masked and followed through the clip.
    _e("mask_object", "mask.object", "Mask an object",
       "Mask the object at a point (x, y as fractions of the clip's picture, 0..1) or in a box [x, y, w, h] at a "
       "sequence time inside the clip, follow it through the whole clip (no model: GrabCut on key frames every "
       "every_n frames, tracking between; for subject, a click on a person uses the person model's mask of that "
       "person when it is installed), and attach the mask with an effect that uses it: blur_object (blur "
       "inside: a face, a number plate), recolour_object (hue / saturation inside) or subject (blur, dim or remove "
       "what is around it). record: a mask already made; without it the clip is followed now. One undo. Returns "
       "the effect id.",
       "A face, a number plate or a logo should be blurred, an object recoloured, or a title put behind a product.",
       (GRAPHICS, COLOR, SHORTS), result="effect id",
       ranges={"x": {"minimum": 0, "maximum": 1}, "y": {"minimum": 0, "maximum": 1},
               "effect": {"choices": ("blur_object", "recolour_object", "subject")},
               "every_n": {"choices": (1, 2, 3, 5, 10, 15)}, "time_ms": MS},
       args={"clip_id": "@v1a", "time_ms": 1000, "x": 0.5, "y": 0.4, "record": "@object_mask_record"}),
    # ----- sound
    _e("set_clip_audio", "audio.clip", "Clip sound", "Gain and fades of a clip's own sound.",
       "A clip is too loud or quiet, or its sound starts or ends abruptly.", (AUDIO, TALK),
       ranges={"gain_db": {"minimum": -60, "maximum": 24}, "fade_in_ms": MS, "fade_out_ms": MS},
       args={"clip_id": "@v1a", "gain_db": -3.0, "fade_in_ms": 200}),
    _e("fade_audio_cuts", "audio.cut_fades", "Fades at audio cuts",
       "Give every audio cut of the sequence a short fade on both sides (at least fade_ms), so no cut clicks; longer "
       "fades stay. One step for the whole sequence.",
       "A talk was cut (pauses, fillers) and its cuts should sound smooth (the starter rule: short fades at every "
       "audio cut).", (AUDIO, TALK, CUT), result="cuts faded", ranges={"fade_ms": {"minimum": 1, "maximum": 2000}},
       args={"fade_ms": 10}),
    # De-reverb and room tone (dereverb.py, pause_cleanup.py; Phase E wave 3 batch Q). Each takes a sound file Cutroom
    # rendered first (dereverb_clip_media, learn_room_tone), so no goal tags: the owner's panel and dialogs run them.
    _e("dereverb_clip_sound", "audio.dereverb", "Reduce echo (de-reverb)",
       "Switch a clip's sound to its de-reverbed sound file (WPE, rendered by Reduce echo): an audio clip plays the "
       "new file from 0; a video clip's own sound goes off and a new audio clip plays the file under it. Timing never "
       "changes; the original media stays. A clip holding protected recitation needs recitation_choice (the owner's "
       "explicit choice) and is refused from plans, rules and agents: only the owner's own click (R36).",
       "A Bayan recorded in an echoing hall was de-reverbed and its new sound should replace the clip's sound.",
       result="clip id", args={"clip_id": "@v1a", "new_source": "@dereverbed_10s"}),
    _e("remove_pauses", "timeline.remove_pauses", "Remove pauses (room tone)",
       "Remove several pauses from every unlocked track and close the gaps (as Extract ranges, one step); with a "
       "room tone file, each join fades into a short room-tone clip on the Room tone track, so the background never "
       "drops to digital silence.",
       "The ticked pauses of a talk should go and the cuts should keep the room's own quiet sound.",
       destructive=True, result="ms removed", ranges={"fade_ms": {"minimum": 5, "maximum": 1000}},
       args={"ranges": [[1000, 1500], [6000, 6400]], "room_tone": "@room_tone_10s"}),
    _e("fill_room_tone", "audio.room_tone", "Fill cuts with room tone",
       "Fill the sound cuts at these timeline times with room tone: both sides fade into a short room-tone clip on "
       "the Room tone track (the talk's own cleanup and level). A time with no sound cut is skipped.",
       "Cuts or sped-up pauses drop to dead silence or click, and the recording's room tone was learnt.",
       result="joins filled", ranges={"fade_ms": {"minimum": 5, "maximum": 1000}},
       args={"new_source": "@room_tone_10s", "joins_ms": [10000]}),
    _e("set_clip_audio_processing", "audio.processing", "Audio cleanup",
       "Noise reduction, rumble filter, gate, EQ, compressor and limiter for one clip.",
       "A voice is noisy, boomy, uneven or too dynamic.", (AUDIO, TALK),
       args={"clip_id": "@v1a", "values": {"highpass_hz": 80}}),
    _e("set_volume_key", "audio.volume_key", "Volume key", "Add or replace a volume keyframe at a clip-local time.",
       "The level must change inside one clip (music dips).", (AUDIO,),
       ranges={"gain_db": {"minimum": -60, "maximum": 24}}, args={"clip_id": "@a1clip", "local_ms": 2000, "gain_db": -12.0}),
    _e("clear_volume_keys", "audio.clear_volume_keys", "Clear volume keys", "Remove all volume keyframes of a clip.",
       "A clip's level automation should be reset.", (AUDIO,),
       setup=[["audio.volume_key", {"clip_id": "@a1clip", "local_ms": 1000, "gain_db": -6.0}]], args={"clip_id": "@a1clip"}),
    _e("unlink_audio", "audio.unlink", "Separate audio from video",
       "Move a video clip's own sound to its own Audio-track clip, in sync.",
       "Sound and picture must be trimmed separately (J and L cuts) or the sound replaced.", (AUDIO, CUT),
       result="sound clip id", args={"clip_id": "@v1a"}),
    # Enhance speech (speech_enhance.py, plan v2 Phase C C14): owner-only (auto_plan.NOT_FOR_MODELS) - its
    # recitation_choice is the owner's own choice. No goal tags. The example switches to a rendered file (no model).
    _e("enhance_clip_sound", "audio.enhance_speech", "Enhance speech (AI)",
       "Switch a clip's sound to its enhanced sound file (rendered on this PC by Enhance speech with DPDFNet or "
       "GTCRN, a strength mixing the cleaned voice with the original): an audio clip plays the new file from 0; a "
       "video clip's own sound goes off and a new audio clip plays the file under it. Timing never changes; the "
       "original media stays; one undo. A clip holding protected recitation needs recitation_choice (the owner's "
       "explicit choice).",
       "A talk or Bayan has fan, traffic, crowd noise or hiss and its enhanced sound should replace the clip's sound.",
       result="clip id", args={"clip_id": "@v1a", "new_source": "@enhanced_10s"}),
    # Remove Background Music (vocal_separator.py, the owner's decision 60): no goal tags - the sound file is rendered
    # by the separator first (protected recitation kept as recorded). The example switches to a rendered file.
    _e("remove_clip_music", "audio.remove_music", "Remove background music (AI)",
       "Switch a clip's sound to its voice-only sound file (rendered on this PC by Remove Background Music with the "
       "UVR-MDX-NET-Voc_FT model: the voice kept, the music under it removed, protected recitation kept exactly as "
       "recorded): an audio clip plays the new file from 0; a video clip's own sound goes off and a new audio clip "
       "plays the file under it. Timing never changes; the original media stays; one undo. A clip that is "
       "protected recitation from start to end is refused.",
       "An old talk or Bayan has background music under the speech and its voice-only sound should replace the "
       "clip's sound.",
       result="clip id", args={"clip_id": "@v1a", "new_source": "@voice_only_10s"}),
    _e("link_audio", "audio.link", "Join audio and video", "Re-join a separated sound clip to its picture while in sync.",
       "Separated picture and sound should move together again.", (AUDIO,), setup=[["audio.unlink", {"clip_id": "@v1a"}]],
       args={"video_clip_id": "@v1a", "audio_clip_id": "$0"}),
    _e("add_audio_bus", "audio.add_bus", "Add audio bus", "A new submix bus (unity gain, centre pan).",
       "Several tracks need one shared fader (dialogue, music, effects).", (AUDIO,), args={"name": "Music bus"}),
    _e("remove_audio_bus", "audio.remove_bus", "Remove audio bus", "Remove a bus; its tracks go to the master again.",
       "A bus is not needed.", (AUDIO,), setup=[["audio.add_bus", {"name": "Temp"}]], args={"name": "Temp"}),
    _e("set_bus_state", "audio.bus_state", "Bus fader", "A bus's gain, pan or mute.", "A whole group of tracks needs a level change.",
       (AUDIO,), ranges={"gain_db": {"minimum": -60, "maximum": 24}, "pan": {"minimum": -1, "maximum": 1}},
       setup=[["audio.add_bus", {"name": "FX"}]], args={"name": "FX", "gain_db": -4.0}),
    # The Sound panel and the timeline's Master row (step 16, batch 2; docs/STEP16_BATCH2.md section 1).
    _e("set_source_sound_type", "source.sound_type", "Kind of sound",
       "Record the kind of sound of media files: \"dialogue\", \"music\", \"effects\", \"ambience\", or \"\" for "
       "none. It stays with the media, so every clip of the file shows it and the Sound panel opens its tools. "
       "Refused for a generated graphic or media without sound.",
       "Clips should be marked as speech, music, sound effects or ambience (the Sound panel's buttons).",
       (AUDIO, TALK, ORGANIZE), ranges={"kind": {"choices": ("", "dialogue", "music", "effects", "ambience")}},
       args={"source_ids": ["@talk"], "kind": "dialogue"}),
    # Colour management (colour_management.py, plan v2 C20): the Media Bin's Colour button.
    _e("set_source_color_input", "source.color_input", "Colour space of media",
       "Set the input colour space of video or picture media: \"\" = found in the file's tags (the default); a "
       "camera log (\"slog3\", \"slog3_sgamut3\", \"vlog\", \"logc3\", \"logc4\", \"applelog\", \"dlog\", \"clog3\"); "
       "\"rec2020\" (wide colour SDR); HDR \"pq\" / \"hlg\" (natural look) or \"pq_aces\" / \"hlg_aces\" (ACES 2.0 "
       "film look); \"rec709\" or \"srgb\" (shown as they are). Every clip of the media is changed to Rec.709 the "
       "same way in the Monitor and the export. Refused for an unknown value or media without a picture.",
       "Footage looks flat and grey because it was filmed in a camera log (S-Log3, V-Log, Apple Log, D-Log), or an "
       "HDR or wide-colour file needs another look.",
       (COLOR,), ranges={"color_input": {"choices": COLOR_INPUTS}},
       args={"source_ids": ["@talk"], "color_input": "slog3"}),
    _e("set_master_gain", "audio.master_gain", "Master volume",
       "The sequence's master volume in dB, applied to the whole mix after the buses, in preview and export alike. "
       "Values beyond -60 to +12 dB are clamped. Returns the volume set.",
       "The whole mix is too loud or too quiet (the timeline's Master row).", (AUDIO,), result="master volume (dB)",
       ranges={"gain_db": {"description": "From -60 to +12 dB; values beyond are clamped."}}, args={"gain_db": -6.0}),
    _e("match_loudness", "audio.match_loudness", "Auto-match loudness",
       "Set each clip's gain so its sound reaches target_lufs. measured maps each clip id to the clip's integrated "
       "loudness in LUFS at 0 dB clip gain (the window measures it in the background; the command never "
       "measures); the gain becomes target - measured, clamped to -60..+24 dB. A clip missing from measured is "
       "refused. Returns {clip id: gain in dB}.",
       "Voices from different recordings should sound equally loud (-16 LUFS for talks, -14 LUFS for Shorts).",
       (AUDIO, TALK, SHORTS), result="clip gains (dB)", ranges={"target_lufs": {"minimum": -36, "maximum": -6}},
       args={"clip_ids": ["@v1a", "@a1clip"], "target_lufs": -16.0, "measured": {"@v1a": -23.5, "@a1clip": -12.25}}),
    # Islamic audio (decisions R15, Q14, X13, 27; nasheeds.py).
    _e("fit_nasheed", "audio.fit_nasheed", "Fit nasheed to speech and recitation",
       "Set the volume keys of nasheed (or music) clips for the talk around them, in one undo step: about "
       "under_speech_db while someone speaks (presets -6, -12, -18 dB), silent (-60 dB) under every protected range "
       "(Quran recitation, quotations) as it lies on the timeline, and the clip's own level where nobody speaks. "
       "The clips' earlier volume keys are replaced. Returns {clip id: number of volume keys}.",
       "A nasheed plays under a talk: it must sit under the voice and fall silent under every recitation.",
       (AUDIO, TALK), result="volume keys per clip",
       ranges={"under_speech_db": {"minimum": -40, "maximum": 0}},
       setup=[["media.protect_ranges", {"source_id": "@talk", "ranges": [[2000, 4000]]}]],
       args={"clip_ids": ["@a1clip"], "under_speech_db": -12.0}),
    # The long talk's background nasheed (decision 51, question 58, R39; nasheeds.lay_background_nasheed).
    _e("lay_background_nasheed", "audio.background_nasheed", "Background nasheed for a long talk",
       "Lay a nasheed from the Media Bin on the \"Background Nasheed\" track from the start of the talk to its end: "
       "very low under speech (under_speech_db, -20 dB by default), PAUSED during every protected range (Quran "
       "recitation): it stops at its last phrase end before the recitation and resumes after it from where it "
       "stopped. It is cut only at its phrase ends (phrase_ends_ms: times in the nasheed, measured on this PC) and "
       "looped only at its end; without phrase ends it only plays whole. Earlier clips on that track are replaced, "
       "and after every later edit of the talk it is laid again by itself in the same undo step. One undo. Returns "
       "{\"track_id\", \"clips\", \"paused\", \"level_db\", \"notes\"}.",
       "A long Bayan (10 minutes or more) should have a quiet nasheed under it that never plays over recitation.",
       (AUDIO, TALK), result="background nasheed", ranges={"under_speech_db": {"minimum": -40, "maximum": 0}},
       setup=[["media.protect_ranges", {"source_id": "@talk", "ranges": [[2000, 4000]]}]],
       args={"source_id": "@music", "phrase_ends_ms": [1500, 6000, 9000, 14000], "under_speech_db": -20.0}),
    _e("set_islamic_video", "project.islamic_video", "Islamic video",
       "The project's \"Islamic video\" setting: \"on\", \"off\" or \"\" (automatic: on when the Media Bin holds a "
       "protected range, or for a Bayan / Quran goal or skill). While it is on, ordinary music is not offered "
       "automatically and placing it gives a warning; nothing is blocked.",
       "The owner says whether this video is an Islamic one (a Bayan, a recitation, a naat).",
       ranges={"mode": {"choices": ("", "on", "off")}}, args={"mode": "on"}),
    # Exact Quran verse captions (plan v2 Phase C; X3, X4; quran_captions.py). Numbers only: the verse text always
    # comes from the verified Tanzil file, never from the caller. No goal tags: Auto Edit's planner never offers it,
    # and from a plan or an agent every match only becomes a marker for the owner to check.
    _e("add_quran_captions", "quran.captions", "Quran verse captions",
       "For Quran verses recited in a clip's media - given as numbers only (sura, first and last verse, the media "
       "time; optionally each verse's time and the first / last word of a verse recited in part): a certain match "
       "becomes captions with the verified Arabic text and its reference (\"Al-Baqarah 2:255\"), plus the Kanzul "
       "Iman Urdu line when it is on this PC; an uncertain one becomes an orange marker \"Possible: ... - check\"; "
       "every range joins the media's protected ranges. Only the owner's own action shows a verse as certain. "
       "Optional per match: word_times (one [start_ms, end_ms] per recited word, numbers only: each verse caption "
       "then follows the reciter word by word) and second (agrees / differs / missing / alone: what the recitation "
       "model heard, written in the marker). From a plan or an agent second is not taken: when the recitation "
       "model is on this PC it is asked itself and its answer goes in the marker; the match stays a marker. One "
       "undo. Returns the number of caption clips added.",
       "Recited verses in a Bayan or a recitation need their exact text, reference and protection.",
       result="caption clips added",
       args={"clip_id": "@v1a", "matches": [{"sura": 1, "first": 1, "last": 7, "start_ms": 1000, "end_ms": 9000,
                                             "certain": True}]}),
    # "Only the recited part" (the owner's decision R22; quran_captions.keep_quran_words). Word NUMBERS only, never
    # text. No goal tags: it is the owner's own choice (auto_plan.NOT_FOR_MODELS).
    _e("keep_quran_words", "quran.keep_words", "Only the recited part",
       "On a Kanzul Iman caption of the Quran Translation track: keep only some words of its verified line, given "
       "as their numbers in the line (whitespace words from 0, within the caption's own words); [] shows the whole "
       "line again. Words can only be removed - never typed, changed or reordered; the caption keeps its reference. "
       "One undo. Returns the words now shown.",
       "A verse was recited only in part and the owner wants its Urdu line to show only the recited part.",
       result="words shown", fixture="quran", args={"clip_id": "@kanzul_caption", "words": [0, 1, 2]}),
    # Script and multi-take assembly (plan v2 Phase C; script_assembly.py). It only ADDS clips: nothing on the
    # timeline is cut or moved and a take with part of a protected range is refused, so a model may be offered it.
    _e("assemble_from_script", "script.assemble", "Assemble from script",
       "Place takes - [source_id, in_ms, out_ms] or [source_id, in_ms, out_ms, label] of media in the Media Bin, "
       "the chosen take of each script line - one after another on the timeline with gap_ms between them, each a "
       "clip of its original recording (nothing is copied or rendered): video on the first unlocked Video track "
       "(or track_id), sound-only media on the first unlocked Audio track; from start_ms, or after the last clip of "
       "those tracks. Nothing already on the timeline is cut or moved: a start that would cover a clip is refused, "
       "and so is a take that shows only part of a protected range. One undo. Returns the clip ids.",
       "The chosen take of each line of a script should become the edit (Auto Edit > Assemble from Script...), or "
       "chosen parts of recordings should follow one another without touching what is on the timeline.",
       (TALK, STRUCTURE), result="clip ids", ranges={"start_ms": MS, "gap_ms": {"minimum": 0, "maximum": 10000}},
       args={"takes": [["@talk", 1000, 4000, "1. Welcome"], ["@talk", 30000, 33000]], "gap_ms": 250}),
    # The forced aligner (plan v2 Phase C; forced_aligner.py): exact word times for a caption's words.
    _e("retime_caption_words", "caption.retime_words", "Re-time caption words",
       "Exact times for a caption's words, so the spoken-word highlight follows them: clip_id is the clip of the "
       "recording the caption is over, caption_id the caption (a text clip on a Captions track). Without words, "
       "the caption's words are aligned to the recording's transcript words (whisper's own times; words whisper "
       "missed share the gaps). words: one [start_ms, end_ms] per word in the recording's media time, as the "
       "Captions panel's Re-time Words measures them from the sound. One undo. Returns the word times set, in the "
       "caption's graphic time (ms from its In).",
       "A caption's text was corrected or imported and its words should light up exactly when they are spoken.",
       (CAPTIONS,), result="word times (graphic ms)",
       setup=[["media.attach_transcript", {"source_id": "@talk", "cues": [[1000, 4000, "Welcome to the show"]],
                                           "words": [[1000, 1400, "Welcome"], [1500, 1650, "to"], [1700, 1850, "the"],
                                                     [1900, 2500, "show"]]}],
              ["captions.add", {"at_ms": 1000, "text": "Welcome to the show", "duration_ms": 3000}]],
       args={"clip_id": "@v1a", "caption_id": "$1"}),
    # Caption translation (Phase E wave 2 batch I; caption_translate.py). No goal tags: Auto Edit's planner never
    # offers it (it may send the captions to a paid AI); an agent may run it with its own translations.
    _e("translate_captions", "captions.translate", "Translate captions",
       "Translate the captions (clip_ids, or every caption) into a NEW caption track named after the language "
       "(\"Captions (English)\" or \"Captions (Urdu)\"). Each new caption keeps its caption's In and Out and shows "
       "at most two lines of 42 characters. Quran verse captions are never machine-translated: they get the Kanzul "
       "Iman line, or stay in Arabic with a note; captions over a protected part (recitation) and Arabic quotations "
       "stay as they are; honorifics stay beside their names; the Islamic-terms glossary gives the preferred "
       "spellings (salah, zakat, Insha'Allah). translations: {caption clip id: text} already translated (no engine "
       "is asked); otherwise engine \"auto\" uses this video's AI mode (Paid / Mixed: one request held to the "
       "video's budget; Local: the local model when installed) and \"fake\" is a test word list. One undo. Returns "
       "{track, track_id, captions, translated, kept, notes}.",
       "Urdu captions should also be read in English (or English in Urdu): a second caption track or an SRT for "
       "YouTube.", result="track and counts",
       ranges={"language": {"choices": ("en", "ur")}, "engine": {"choices": ("auto", "fake")},
               "position": {"choices": ("above", "below", "same")},
               "source_language": {"choices": ("", "en", "ur", "ar")}},
       setup=[["captions.insert_template", {"payload": "@caption_template",
                                            "cues": [[20000, 21500, "صبر بہت اہم ہے"],
                                                     [22000, 24000, "آج نماز پڑھو ان شاء اللہ"]]}]],
       args={"language": "en", "engine": "fake"}),
    # Key-word emphasis (Phase E wave 2 batch I; caption_emphasis.py): fixed rules on this PC, so models may use it.
    _e("emphasise_captions", "captions.emphasise", "Emphasise key words",
       "Mark the 1-2 key words of each caption (clip_ids, or every caption on the Captions tracks) for the "
       "word-by-word caption style: numbers, names, the Islamic terms and the talk's topic words, never stop "
       "words, names of Allah, honorifics, Arabic quotations, Quran verses or captions over recitation. color: "
       "the #RRGGBB colour they are drawn in (\"\": the default accent); count 0 takes the marks away. font "
       "\"serif\": the key word in a second font, an elegant italic serif (Urdu and Arabic words keep their own "
       "font); \"\": the caption's font, bold. size: the key word 1 to 3 times the caption's size. One undo. "
       "Returns the number of captions with marked words.",
       "Shorts captions should stress their key words (the Submagic / Descript look); font serif for a calm, "
       "elegant key word (soft words: peace, family, mercy) instead of a loud colour.", (CAPTIONS, SHORTS),
       result="captions marked", ranges={"count": {"minimum": 0, "maximum": 3}, "font": {"choices": ("", "serif")},
                                         "size": {"minimum": 1, "maximum": 3}},
       setup=[["captions.insert_template", {"payload": "@caption_template",
                                            "cues": [[20000, 21500, "Pray five times every day"],
                                                     [22000, 24000, "Zakat purifies wealth, so give zakat"]]}]],
       args={}),
    # The caption style library (caption_styles.py, 18 Nov 2026): fixed data on this PC, so models may use it.
    _e("apply_caption_style", "captions.apply_style", "Caption style",
       "Give the captions (clip_ids, or every caption, or only track_id's) a style from the caption style library: "
       "word_pop, karaoke, active_box, bold_caps, clean_nastaliq, urdu_english, calm_bayan, neon_glow, "
       "serif_accent, boxed_line, gradient_word, typewriter, word_chips, gold_caps, clean_white (captions.styles "
       "describes them). A style with word cards splits each caption into cards of 1-6 words at the moments the words are "
       "spoken; one key word about every 4 seconds is marked when the style has key words (never over "
       "recitation, names of Allah or stop words); the way in and out (pop, fade, rise, typewriter) is set. Urdu "
       "captions get Noto Nastaliq Urdu, English ones the style's font; a caption moved on its own keeps its "
       "height. options change the style's main settings: font, urdu_font, size (0.02-0.12 of the frame's "
       "height), color, stroke (0-0.2 of the letter size), stroke_color, shadow (true/false), box (none, lines, "
       "words, full), box_color, position (chest, lower, middle, upper), words (0-6; 0 keeps the lines), enter, "
       "exit, highlight (true/false), highlight_color, all_caps, accent, key_words (true/false). One undo. "
       "Returns the number of captions after styling.",
       "The captions should look professional or match the owner's words: bold capitals, karaoke (the spoken "
       "word lit), a calm bayan, clean Urdu Nastaliq, Urdu over English, neon, a serif key word, boxed lines.",
       (CAPTIONS, SHORTS), result="captions styled",
       ranges={"style": {"choices": ("word_pop", "karaoke", "active_box", "bold_caps", "clean_nastaliq",
                                     "urdu_english", "calm_bayan", "neon_glow", "serif_accent", "boxed_line",
                                     "gradient_word", "typewriter", "word_chips", "gold_caps", "clean_white")}},
       setup=[["captions.insert_template", {"payload": "@caption_template",
                                            "cues": [[20000, 22500, "Pray five times every single day"],
                                                     [23000, 25000, "صبر بہت اہم ہے"]]}]],
       args={"style": "word_pop", "options": {"position": "chest"}}),
    _e("caption_styles", "captions.styles", "Caption styles",
       "The caption styles of the library: [{id, name, summary}], to choose one for captions.apply_style.",
       "Something needs to know which caption styles there are.", (CAPTIONS,), reversible=False,
       result="caption styles", expect="same"),
    # ----- effects and keyframes
    _e("add_effect", "effect.add", "Add effect", "Add an effect (colour, blur, transform, keys, masks...) to a clip.",
       "A clip needs a look or a correction.", (COLOR, MOTION, GRAPHICS), result="effect id",
       args={"clip_id": "@v1b", "kind": "color"}),
    _e("remove_effect", "effect.remove", "Remove effect", "Remove an effect from a clip.", "An effect is not wanted.",
       (COLOR,), destructive=True, args={"clip_id": "@v1a", "effect_id": "@color"}),
    _e("update_effect", "effect.update", "Change effect", "Set an effect's parameters.",
       "An effect's values should change (exposure, saturation, blur radius...).", (COLOR, MOTION),
       args={"clip_id": "@v1a", "effect_id": "@color", "params": {"exposure": 0.3}}),
    _e("set_effect_values", "effect.set_values", "Set effect values (auto-key)",
       "Commit values like an inspector gesture, adding keys where the value is animated.",
       "Values change at the playhead on an animated effect.", (MOTION,),
       args={"clip_id": "@v1a", "effect_id": "@color", "values": {"saturation": 1.2}}),
    _e("set_effect_enabled", "effect.enable", "Enable / disable effect", "Switch one effect off or on without deleting it.",
       "Compare a clip with and without an effect.", (COLOR,),
       args={"clip_id": "@v1a", "effect_id": "@color", "enabled": False}),
    _e("move_effect", "effect.move", "Move effect", "Move an effect up or down in the clip's effect order.",
       "Effects apply in the wrong order.", (COLOR,), ranges={"direction": {"choices": (-1, 1)}},
       setup=[["effect.add", {"clip_id": "@v1a", "kind": "blur"}]],
       args={"clip_id": "@v1a", "effect_id": "@color", "direction": 1}),
    _e("paste_effects", "effect.paste", "Paste effects", "Add copies of copied effects to a clip.",
       "Several clips should share one look.", (COLOR,), args={"clip_id": "@v1b", "effects": "@effects"}),
    _e("apply_effect_preset", "effect.apply_preset", "Apply effect preset", "Add an effect with saved values and animation.",
       "A saved look or move should be reused.", (COLOR, MOTION), result="effect id",
       args={"clip_id": "@v1b", "kind": "color", "params": {"exposure": 0.2}, "keyframes": {}}),
    _e("apply_color_match", "effect.color_match", "Match colour", "Insert a matched Color Wheels effect first in a clip.",
       "Two cameras look different and should match.", (COLOR,), result="effect id",
       args={"clip_id": "@v1b", "params": {"lift_r": 0.0, "gain_r": 1.05}}),
    _e("set_keyframe", "keyframe.set", "Set keyframe", "Add or replace a keyframe of an animatable parameter.",
       "A value should change over time (zoom, fade, position).", (MOTION, SHORTS),
       args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "scale", "time_ms": 1000, "value": 1.3}),
    _e("remove_keyframe", "keyframe.remove", "Remove keyframe", "Remove one keyframe.", "One key of an animation is wrong.",
       (MOTION,), args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "scale", "time_ms": 2000}),
    _e("move_keyframe", "keyframe.move", "Move keyframe", "Move one keyframe in time.", "An animation key is early or late.",
       (MOTION,), args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "scale", "old_time_ms": 2000,
                        "new_time_ms": 2500}),
    _e("replace_keyframes", "keyframe.replace", "Replace keyframes", "Whole keyframe lists for parameters (tracking data).",
       "Motion tracking or a generator produced keys for a parameter.", (MOTION,),
       args={"clip_id": "@v1b", "effect_id": "@transform", "keyframes": {"x": [[0, 0.0], [1000, 0.1]]}}),
    _e("clear_property_animation", "keyframe.clear_animation", "Stop animating", "Remove a parameter's animation, keeping its value at a time.",
       "A parameter should be constant again.", (MOTION,),
       args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "scale", "time_ms": 1000}),
    # Plan v2 B6 (section 6.5 rows 3-4, 6): motion presets, springs, staggers and Draw On (motion_templates.py).
    _e("apply_motion_preset", "keyframe.motion_preset", "Animate with a motion preset",
       "Move a parameter from one value to another with a named easing: Enter (lands with a small overshoot), "
       "Exit (pulls back, then leaves), Move (glides), Back-out (overshoots and settles); the plain and overshoot "
       "curve presets too. The preset's own length is used unless duration_ms is given.",
       "A title or layer should appear, leave or move naturally without hand-made keys.", (MOTION, GRAPHICS, SHORTS),
       ranges={"preset": {"choices": ("Enter", "Exit", "Move", "Back-out", "Back Out", "Back In", "Back In / Out",
                                      "Linear", "Ease", "Ease In", "Ease Out", "Ease In / Out")},
               "duration_ms": {"minimum": 1, "maximum": 600000}},
       args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "opacity", "preset": "Enter",
             "from_value": 0.0, "to_value": 1.0, "start_ms": 0}),
    _e("apply_spring", "keyframe.spring", "Animate with a spring",
       "A parameter springs from one value to another like a damped spring (one key per frame until it settles): "
       "stiffness pulls to the target, damping takes the bounce away, mass slows it.",
       "A pop, a bounce or a natural landing is wanted (a logo that pops in, a counter that snaps to its value).",
       (MOTION, GRAPHICS), result="number of keys",
       ranges={"stiffness": {"minimum": 1, "maximum": 10000}, "damping": {"minimum": 0, "maximum": 1000},
               "mass": {"minimum": 0.01, "maximum": 100}, "duration_ms": {"minimum": 1, "maximum": 600000}},
       args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "scale", "from_value": 0.6, "to_value": 1.0,
             "start_ms": 0}),
    _e("stagger_animation", "keyframe.stagger", "Stagger layers",
       "Make several layers' animations start one after another: every keyframe of each clip moves later by its "
       "offset, step_ms apart, in the chosen order (forward, reverse, centre, edges, random).",
       "Words, bullet points or shapes should enter one after another.", (MOTION, GRAPHICS), result="offsets",
       ranges={"step_ms": {"minimum": 0, "maximum": 600000},
               "order": {"choices": ("forward", "reverse", "centre", "edges", "random")}},
       setup=[["effect.add", {"clip_id": "@v1a", "kind": "transform"}],
              ["keyframe.set", {"clip_id": "@v1a", "effect_id": "$0", "parameter": "opacity", "time_ms": 0, "value": 0.0}]],
       args={"clip_ids": ["@v1b", "@v1a"], "step_ms": 150}),
    _e("add_draw_on", "effect.draw_on", "Draw on (reveal over time)",
       "Add a Draw On effect that reveals the clip over time: the front crosses the graphic's box (the whole frame "
       "for a video) in the direction given, eased with a motion preset. Lines, arrows, shapes and titles draw "
       "themselves in.",
       "A line, arrow, route, shape or title should draw itself in.", (MOTION, GRAPHICS), result="effect id",
       ranges={"duration_ms": {"minimum": 1, "maximum": 600000},
               "direction": {"choices": ("left_to_right", "right_to_left", "top_to_bottom", "bottom_to_top",
                                         "clockwise", "counterclockwise", "from_centre")},
               "softness": {"minimum": 0, "maximum": 200}},
       args={"clip_id": "@title", "duration_ms": 800}),
    # Plan v2 B6 (section 6.5 row 12): motion personalities and cue on word (motion_templates.py).
    _e("apply_motion_personality", "keyframe.motion_personality", "Apply a motion personality",
       "Give titles and graphics one way of moving: Calm (slow, soft), Energetic (fast with a small overshoot), "
       "Documentary (plain, unhurried), Playful (bouncy), Premium (quick start, long glide) or Corporate (even). "
       "Moves in a clip's first half get the entrance curve, moves in its second half the exit curve, their timing "
       "follows the personality's tempo, and several clips enter one after another. A clip with no animation gets "
       "a fade in and out (unless add_missing is false). Returns the personality, clips and keys changed.",
       "A video's titles and graphics should move in one consistent style (the channel's or the video's mood).",
       (MOTION, GRAPHICS, SHORTS), result="personality, clips and keys",
       ranges={"personality": {"choices": ("Calm", "Energetic", "Documentary", "Playful", "Premium", "Corporate")}},
       args={"clip_ids": ["@title"], "personality": "Calm"}),
    _e("cue_on_word", "clip.cue_on_word", "Cue on word",
       "Move a title's or callout's In to the moment a word (or a few words in a row) is spoken, from the "
       "transcript's word times (whisper's, or the forced aligner's after Re-time Words): its occurrence-th time "
       "at or after after_ms, plus offset_ms (negative: a little before). The clip keeps its length and track. "
       "Returns the new start.",
       "A title, callout or lower third should appear exactly when the speaker names its subject.",
       (MOTION, GRAPHICS, CAPTIONS, SHORTS), result="start ms",
       ranges={"occurrence": {"minimum": 1, "maximum": 10000},
               "offset_ms": {"minimum": -10000, "maximum": 10000}, "after_ms": MS},
       setup=[["media.attach_transcript", {"source_id": "@talk", "cues": [[6000, 9000, "Today we read Surah Yasin"]],
                                           "words": [[6000, 6400, "Today"], [6400, 6600, "we"], [6600, 7000, "read"],
                                                     [7000, 7500, "Surah"], [7500, 8200, "Yasin"]]}]],
       args={"clip_id": "@title", "word": "Yasin"}),
    # Plan v2 Phase C "Data-only effect packages and baked expressions" (effect_packages.py, expressions.py).
    _e("install_effect_package", "effect.install_package", "Install effect package",
       "Install a .cutroomfx effect package (data only: composite effects and transitions made of Cutroom's own "
       "effects, with named controls) into the package library. The file is checked; a bad one is refused.",
       "The owner chose a package file to add to the Effects browser's Packages.", reversible=False,
       result="package id", expect="same", fixture="packages", args={"path": "@fx_package_file"}),
    _e("apply_effect_package", "effect.apply_package", "Apply effect package",
       "Put an installed package effect (\"<package id>/<effect id>\") on a clip as ordinary effects in one step, "
       "with its named control values; a transition goes at the clip's start (edge \"in\") or end (\"out\").",
       "A saved composite look, move or transition from a package should be used.", (COLOR, MOTION),
       result="group id", ranges={"edge": {"choices": ("in", "out")}}, fixture="packages",
       args={"clip_id": "@v1b", "package_effect": "@fx_package", "controls": {"Strength": 70}}),
    _e("set_package_controls", "effect.set_package_controls", "Change package controls",
       "Change the named controls (for example Strength) of a package effect on a clip: its effects are built "
       "again with the new values, in place.", "A package effect is too strong, too weak or should look different.",
       (COLOR, MOTION), fixture="packages",
       setup=[["effect.apply_package", {"clip_id": "@v1b", "package_effect": "@fx_package"}]],
       args={"clip_id": "@v1b", "group_id": "$0", "controls": {"Strength": 20}}),
    _e("link_parameter", "effect.link_parameter", "Link a value",
       "Make an animatable value follow another effect's value (same or another clip) or a clip's sound level "
       "(source \"audio\", 0 to 1): scale times the value plus offset, delay_frames later. It is baked into "
       "keyframes on the frame grid and the link is kept, so it can be baked again.",
       "A title's opacity should follow the music, or one layer should move with another.", (MOTION, GRAPHICS),
       result="number of keys", ranges={"source": {"choices": ("effect", "audio")},
                                        "delay_frames": {"minimum": -100000, "maximum": 100000}},
       args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "opacity", "source_clip_id": "@v1b",
             "source_effect_id": "@transform", "source_parameter": "scale", "scale": 0.5, "offset": 0.0}),
    _e("bake_expression", "effect.bake_expression", "Bake an expression",
       "Write a value as a small formula of t (seconds), f (frame), v (the linked value) and named controls, with "
       "+ - * / %, min, max, clamp, sin, cos, abs and floor. It is baked into keyframes on the frame grid and kept "
       "with the effect. An empty expression bakes the stored one again; remove forgets it and keeps the keys.",
       "A value should wobble, pulse or follow a rule that is easier to write than to key by hand.",
       (MOTION, GRAPHICS), result="number of keys",
       args={"clip_id": "@v1b", "effect_id": "@transform", "parameter": "rotation", "expression": "10 * sin(t * 3)"}),
    _e("rebake_expressions", "effect.rebake", "Re-bake links and expressions",
       "Bake every stored link and expression again, on one clip or (clip_id empty) on every clip, after a linked "
       "value, the sound or a clip's length changed.", "A linked value changed and the follower should catch up.",
       (MOTION,), result="number of values", expect="same",
       setup=[["effect.bake_expression", {"clip_id": "@v1b", "effect_id": "@transform", "parameter": "rotation",
                                          "expression": "5 * cos(t)"}]],
       args={"clip_id": "@v1b"}),
    # ----- graphics, captions, titles
    _e("add_graphic", "graphic.add", "Add title / shape", "Add a text, shape, path, noise or particles graphic on a track.",
       "A title, caption, lower third, shape or background is needed.", (GRAPHICS, CAPTIONS, SHORTS), result="clip id",
       args={"graphic": "@graphic", "track_id": "@v2", "start_ms": 20000, "duration_ms": 3000, "name": "Lower third"}),
    _e("update_graphic", "graphic.update", "Change title / shape", "Change a graphic's text, look or geometry.",
       "A title's words, font, colour or position should change.", (GRAPHICS, CAPTIONS),
       args={"clip_id": "@title", "graphic": "@graphic"}),
    _e("restyle_captions", "captions.restyle", "Restyle captions", "Copy one caption's look to every caption on its track.",
       "All captions should look like the one just styled.", (CAPTIONS,), result="captions changed",
       setup=[["captions.insert_template", {"payload": "@caption_template",
                                            "cues": [[20000, 21500, "First caption"], [22000, 23000, "Second one"]]}],
              ["graphic.update", {"clip_id": "$0[0]", "graphic": "@graphic"}]],
       args={"from_clip_id": "$0[0]"}),
    _e("insert_caption_template", "captions.insert_template", "Captions from template",
       "Insert caption clips for cues using a saved caption template. A cue is [start_ms, end_ms, text], optionally "
       "with its words' times [[start, end, word], ...] fourth and its own place {\"y\": pixels from the top} fifth "
       "(a line moved off the speaker's face).", "Transcript cues should become styled captions.",
       (CAPTIONS,), args={"payload": "@caption_template", "cues": [[20000, 21500, "First caption"],
                                                                  [22000, 23500, "A higher line", [], {"y": 120}]]}),
    # The Captions panel's commands (step 16, batch 2; docs/STEP16_BATCH2.md section 1). A caption is a text clip on
    # a Video track named "Captions..."; its word timings always stay with their words.
    _e("add_caption", "captions.add", "Add caption",
       "Add a caption at at_ms on the first caption track (a Video track named \"Captions...\"). Without one, a "
       "Captions track is made and the caption gets the default caption look; otherwise it takes the look of its "
       "neighbour. It ends where the next caption starts and is refused when less than a frame is left. Returns "
       "the clip id.",
       "A line of speech has no caption (the Captions panel's + adds one at the playhead).", (CAPTIONS, SHORTS),
       result="clip id", ranges={"at_ms": MS, "duration_ms": {"minimum": 1, "maximum": 86_400_000}},
       args={"at_ms": 6000, "text": "Welcome to the talk", "duration_ms": 2000}),
    _e("split_caption", "captions.split", "Split caption",
       "Split a caption's text at a character offset (the text cursor) into two captions. The first keeps the "
       "start; the second starts at at_ms, or by default where its first word is spoken (word timings) or at the "
       "share of the characters, on a frame. Word timings follow their words. Returns the new caption's clip id.",
       "A caption is too long to read at once and should become two.", (CAPTIONS, SHORTS), result="new clip id",
       ranges={"at_char": {"minimum": 1, "maximum": 10_000}, "at_ms": MS},
       setup=[["captions.add", {"at_ms": 6000, "text": "Welcome to the talk", "duration_ms": 3000}]],
       args={"clip_id": "$0", "at_char": 10}),
    _e("merge_caption", "captions.merge", "Merge with next caption",
       "Join a caption to the next one on its track: the texts are joined with a space and the end becomes the "
       "next caption's end; every word keeps its spoken time. Refused for the last caption on its track. Returns "
       "the joined caption's clip id.",
       "Two short captions read better as one.", (CAPTIONS, SHORTS), result="clip id",
       setup=[["captions.insert_template", {"payload": "@caption_template",
                                            "cues": [[6000, 7500, "First caption"], [8000, 9000, "Second one"]]}]],
       args={"clip_id": "$0[0]"}),
    _e("replace_caption_text", "captions.replace_text", "Find and replace in captions",
       "Replace text in every caption on the caption tracks in one step; letters match without regard to "
       "capitals unless match_case, and whole_words skips matches inside longer words. Urdu and Arabic words "
       "match across their spelling variants (Arabic or Urdu yeh, kaf and heh, with or without harakat) unless "
       "match_case. Word timings follow their words. Returns the number of captions changed; "
       "refused when no caption contains the text.",
       "A name or word is wrong in many captions (a transcription mistake, a spelling to fix everywhere).",
       (CAPTIONS,), result="captions changed",
       setup=[["captions.insert_template", {"payload": "@caption_template",
                                            "cues": [[6000, 7500, "Hello world"], [8000, 9000, "hello again"]]}]],
       args={"find": "hello", "replace": "Salaam"}),
    _e("set_caption_times", "captions.set_times", "Caption In / Out",
       "Set one caption's In and Out on the timeline together; its look follows, and its word timings stay where "
       "the words are spoken. Refused when it would overlap a neighbour or last less than a frame.",
       "A caption shows too early, too late, too long or too short.", (CAPTIONS, SHORTS),
       ranges={"start_ms": MS, "end_ms": MS},
       setup=[["captions.add", {"at_ms": 6000, "text": "Welcome to the talk", "duration_ms": 2000}]],
       args={"clip_id": "$0", "start_ms": 5500, "end_ms": 8500}),
    _e("insert_motion_title", "title.insert_motion", "Insert motion title", "Insert a saved motion title template at a time.",
       "An animated title from the library is needed.", (GRAPHICS,), args={"payload": "@motion_title", "start_ms": 20000}),
    # ----- Templates, format version 2 (order of work step 11; template_format.py): the library is
    # Editor.template_store. The "templates" fixture gives each example its own temporary library holding the two
    # example templates ("@template" is the lower third). Saving and deleting change the library, not the project.
    _e("insert_template", "template.insert", "Insert template",
       "Insert a library template as an instance clip on a new track (or track_id) at start_ms: its defaults, then "
       "the project's Brand Kit roles, then values ({key: value}; a repeater takes a list of item objects).",
       "A lower third, numbered steps, a title card or another library template is needed; the library list in the "
       "prompt gives each template's id and value keys.", (GRAPHICS, CAPTIONS, SHORTS, DOCUMENTARY), result="clip id",
       ranges={"start_ms": MS, "aspect": {"choices": ("", "16:9", "9:16", "1:1", "4:5")}}, fixture="templates",
       args={"template_id": "@template", "values": {"name": "Amina Khan", "role": "Editor"}, "start_ms": 20000}),
    _e("set_template_values", "template.values", "Change template values",
       "Re-make a template instance from its library template with new values; keys left out keep the instance's "
       "values. Hand edits inside the instance are replaced.",
       "A template instance's text, colour, picture, number, font, duration or list of items should change.",
       (GRAPHICS, CAPTIONS, SHORTS, DOCUMENTARY), fixture="templates",
       setup=[["template.insert", {"template_id": "@template", "start_ms": 20000}]],
       args={"clip_id": "$0", "values": {"name": "Another name", "length": 4000}}),
    _e("save_template", "template.save", "Save template",
       "Validate a template (every problem reported at once) and save it into the library with its pictures "
       "(assets {file name: path}); its id is assigned when missing and its preview rendered.",
       "A new or corrected template (Template Studio, a pasted answer, Save Selection as Template) should enter the "
       "library.", reversible=False, result="template id", expect="same", fixture="templates",
       args={"template": "@new_template"}),
    _e("delete_template", "template.delete", "Delete template",
       "Take a template out of the library; instances already placed stay editable compositions.",
       "A template is no longer wanted.", reversible=False, result="template id", expect="same", fixture="templates",
       args={"template_id": "@template"}),
    _e("list_templates", "template.list", "List templates", "The ids of the templates in the library.",
       "Something needs to know which templates this PC has.", reversible=False, result="template ids",
       expect="same", fixture="templates"),
    # ----- the generators (plan v2 Phase C; chart_generator.py, counter_generator.py, kinetic_type.py): data-only
    # template instances the engine draws. Their templates go into the library (Editor.template_store) when first
    # used, so the "templates" fixture gives each example its own temporary library.
    _e("insert_chart", "chart.insert", "Insert chart",
       "A bar, line or pie chart of labels and values (up to 12 items) as a template instance on a new track (or "
       "track_id) at start_ms for duration_ms: the bars grow, the line draws on, the slices sweep; a title and a "
       "unit shown with every value; Western, Urdu or Eastern Arabic digits; the Brand Kit's colours and font, or a "
       "motion look (look \"clean_cards\": its colours and fonts; a Brand Kit's own choices kept). Its title, "
       "unit, labels and value texts are the instance's values (template.values changes them).",
       "Numbers in the talk should be shown as a chart (sales, views, counts, shares).",
       (GRAPHICS, DOCUMENTARY), result="clip id", fixture="templates",
       ranges={"kind": {"choices": ("bar", "line", "pie")}, "start_ms": MS,
               "duration_ms": {"minimum": 500, "maximum": 60000},
               "digits": {"choices": ("western", "eastern", "urdu")}, "look": {"choices": LOOK_CHOICES}},
       args={"kind": "bar", "labels": ["Jan", "Feb", "Mar"], "values": [12, 18, 9], "title": "Views", "unit": "k",
             "start_ms": 20000}),
    _e("insert_counter", "counter.insert", "Insert counter",
       "An animated number counting from start to end over three quarters of duration_ms (then it holds), with "
       "thousands separators, a prefix (\"$\"), a suffix (\"%\", \" km\"), decimals, Western / Eastern Arabic / "
       "Urdu digits and an easing (ease_out, linear, ease_in_out), as a template instance on a new track (or "
       "track_id) at start_ms; look \"clean_cards\" gives it the Clean Cards motion look.",
       "A number should count up or down on screen (subscribers, a price, a year).", (GRAPHICS, DOCUMENTARY),
       result="clip id", fixture="templates",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 1000, "maximum": 60000},
               "decimals": {"minimum": 0, "maximum": 4},
               "digits": {"choices": ("western", "eastern", "urdu")},
               "easing": {"choices": ("linear", "ease_out", "ease_in_out")}, "look": {"choices": LOOK_CHOICES}},
       args={"start": 0, "end": 12500, "prefix": "$", "duration_ms": 3000, "start_ms": 20000}),
    _e("insert_callout", "callout.insert", "Insert callout",
       "A callout at the point (x, y) in the sequence's pixels: a circle or box of size around it, or an arrow to "
       "it, with a label beside it, fading in; a template instance on a new track (or track_id) at start_ms for "
       "duration_ms; look \"clean_cards\" gives it the Clean Cards motion look.",
       "Attention should go to one place on the picture (a face, a button, a detail) with a few words.",
       (GRAPHICS, DOCUMENTARY), result="clip id", fixture="templates",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 60000}, "x": {"minimum": 0, "maximum": 7680},
               "y": {"minimum": 0, "maximum": 7680}, "size": {"minimum": 16, "maximum": 7680},
               "shape": {"choices": ("circle", "box", "arrow")}, "look": {"choices": LOOK_CHOICES}},
       args={"label": "Look here", "x": 1400, "y": 300, "size": 200, "shape": "arrow", "start_ms": 20000}),
    _e("insert_kinetic_type", "kinetic.insert", "Insert kinetic type",
       "The words of a text (at most 36) appearing one by one (by \"word\") or line by line (\"line\") with the "
       "personality pop, slide, typewriter or drop, timed to word_times ([[start_ms, end_ms], ...] from the clip's "
       "start, one per word - a caption's word times) when given, else evenly over duration_ms; a template instance "
       "on a new track (or track_id) at start_ms; look \"clean_cards\": the Clean Cards motion look's headline "
       "font (Urdu in its Nastaliq) and colours. Every word's text is one of the instance's values.",
       "A title or a spoken line should come in word by word, as in Shorts and reels.", (GRAPHICS, SHORTS, CAPTIONS),
       result="clip id", fixture="templates",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 1000, "maximum": 60000},
               "personality": {"choices": ("pop", "slide", "typewriter", "drop")}, "by": {"choices": ("word", "line")},
               "look": {"choices": LOOK_CHOICES}},
       args={"text": "Every word comes in one by one", "personality": "pop", "duration_ms": 4000, "start_ms": 20000}),
    # Plan v2 Phase C "Animated documentary maps" (maps.py): a template instance like the generators above.
    _e("insert_map", "map.insert", "Insert map",
       "An animated documentary map as a template instance on a new track (or track_id) at start_ms for "
       "duration_ms: the region (a preset arabia, hejaz, middle_east, south_asia, muslim_world, world, a box "
       "[west, south, east, north] in degrees, or the countries in frame_countries), highlight countries (names or "
       "{\"country\", \"color\"}), pins (place names such as \"Makkah\" or {\"lat\", \"lon\", \"label\"}; labels "
       "in language ur, ar or en, shaped right to left), routes (lists of stops) that draw themselves over route_ms "
       "along the great circle or straight, each pin popping in when its route reaches it, and the camera moving "
       "in (camera_to \"route\", a box or countries) with the easing preset. Pins are named points only: no "
       "pictures, never people; holy places only as named pins.",
       "A journey or a historical place in a Bayan or documentary should be shown on a map (the Hijrah from "
       "Makkah to Madinah, a scholar's travels, where a city lies).", (GRAPHICS, DOCUMENTARY), result="clip id",
       fixture="templates",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 600000},
               "route_ms": {"minimum": 500, "maximum": 20000}, "camera_ms": {"minimum": 300, "maximum": 20000},
               "route_kind": {"choices": ("great_circle", "straight")}, "language": {"choices": ("ur", "ar", "en")},
               "style": {"choices": ("dark", "light")},
               "easing": {"choices": ("Move", "Ease In / Out", "Ease Out", "Ease", "Linear", "Enter")}},
       args={"region": "arabia", "highlight": ["Saudi Arabia"], "pins": ["Makkah", "Madinah"],
             "routes": [["Makkah", "Madinah"]], "camera_to": "route", "start_ms": 20000}),
    # ----- Brand Kit (owner's addendum r3 section 6): the kit is passed as plain data (BrandKitStore.resolved)
    _e("apply_brand_kit", "brand.apply", "Apply Brand Kit",
       "Record the Brand Kit (and its version) on the project and give every caption, lower third and title the "
       "kit's fonts and colours - text graphics and starter / motion titles alike.",
       "A video should follow the channel's look; a new kit version was accepted.",
       (GRAPHICS, CAPTIONS, SHORTS, DOCUMENTARY), result="captions restyled", args={"kit": "@brand_kit"},
       setup=[("track.add", {"kind": "Video"}), ("track.rename", {"track_id": "$0", "name": "Captions"}),
              ("graphic.add", {"graphic": "@graphic", "track_id": "$0", "start_ms": 0, "duration_ms": 2000,
                               "name": "Caption"})]),
    _e("insert_brand_intro", "brand.insert_intro", "Insert Brand Kit intro",
       "Put the kit's intro (16:9 or 9:16, by the sequence's shape) at the start, or at at_ms (after a Short's "
       "hook); everything after it moves later.",
       "A finished edit needs the channel's intro.", (STRUCTURE, SHORTS), result="clip id", ranges={"at_ms": MS},
       args={"kit": "@brand_kit"}),
    _e("insert_brand_outro", "brand.insert_outro", "Insert Brand Kit outro",
       "Put the kit's outro (16:9 or 9:16) after the end of the sequence.", "A finished edit needs the channel's outro.",
       (STRUCTURE, SHORTS), result="clip id", args={"kit": "@brand_kit"}),
    _e("add_brand_watermark", "brand.watermark", "Add Brand Kit watermark",
       "Show the kit's logo over the whole sequence in its corner, size and opacity, on a new top track.",
       "A video should carry the channel's watermark (exports can add it too).", (GRAPHICS, SHORTS),
       result="clip id", args={"kit": "@brand_kit"}),
    # ----- transitions and markers
    _e("add_transition", "transition.add", "Add transition", "A cross dissolve, dip, slide, push, wipe, circle, "
       "clock, zoom or one of the other transitions (about 40, transitions.KINDS) at a cut.",
       "A cut is too abrupt.", (CUT, MOTION),
       ranges={"kind": {"choices": tuple(TRANSITION_KINDS)},
               "alignment": {"choices": ("start", "center", "end")}, "duration_ms": {"minimum": 40, "maximum": 10000}},
       args={"outgoing_id": "@v1a", "incoming_id": "@v1b", "kind": "cross_dissolve", "duration_ms": 500}),
    _e("transitions_at_cuts", "transition.at_cuts", "Transitions at cuts",
       "A short transition (kinds in turn: cross_dissolve, dip_to_white ... transitions.KINDS; duration_ms, centred) at "
       "each of times_ms where two picture clips of a video file touch on one video track - the jump cuts an edit's "
       "own cuts made, whose clip ids a plan cannot know before the cuts run. A cut too near a protected range "
       "(recitation), with too little media on either side, or with no two clips there is left a hard cut. One undo. "
       "Returns how many transitions were added; refused when none could be.",
       "A talk was cut (pauses, fillers) and the owner wants soft fades or mixes at those cuts.", (CUT, MOTION, TALK),
       result="transitions added", ranges={"duration_ms": {"minimum": 40, "maximum": 2000}},
       args={"times_ms": [10000], "kinds": ["cross_dissolve"], "duration_ms": 200}),
    _e("apply_transition_template", "transition.apply_template", "Apply transition template",
       "Apply a saved transition template to a clip.", "A saved transition should be reused.", (MOTION,),
       args={"clip_id": "@v1b", "payload": "@transition_template"}),
    _e("add_marker", "marker.add", "Add marker", "Add a named marker at a timeline position; it may have a colour, "
       "a length (0 = a point, more = a range from the position) and a comment.",
       "A moment should be remembered (a chapter, a note).", (ORGANIZE, DOCUMENTARY), result="marker id",
       ranges={"position_ms": MS, "color": {"choices": MARKER_COLORS}, "duration_ms": MS},
       args={"position_ms": 7000, "name": "Chapter 2"}),
    _e("update_marker", "marker.update", "Edit marker",
       "Change a marker's name, colour, length (0 = a point, more = a range) and comment in one step; a value "
       "left out stays as it is.",
       "A marker should say more, stand out in another colour, or cover a stretch of time.", (ORGANIZE, DOCUMENTARY),
       ranges={"color": {"choices": MARKER_COLORS}, "duration_ms": MS},
       args={"marker_id": "@marker", "name": "Chapter 1: the hook", "color": "green", "duration_ms": 3000,
             "comment": "Use this part in the Short."}),
    _e("remove_marker", "marker.remove", "Remove marker", "Delete a marker.", "A marker is no longer needed.", (ORGANIZE,),
       args={"marker_id": "@marker"}),
    _e("add_markers_from_cues", "marker.add_from_cues", "Markers from cues", "Turn caption cues into timeline markers.",
       "Cue times (chapters, quotes) should be marked on the timeline.", (ORGANIZE, DOCUMENTARY), result="markers added",
       args={"cues": [[1000, 2000, "Intro"], [9000, 10000, "Point one"]]}),
    # Phase E wave 1, batch D (chapters.py): chapters and quotes for long talks.
    _e("make_chapters", "chapters.make", "Make chapters",
       "Write the sequence's chapters as blue markers in one step: topic changes of its transcript (no model), each "
       "recognised Quran recitation its own chapter named by sura and verse numbers, never inside a protected part; "
       "YouTube's rules (the first at 0:00, at least three, each 10 s or longer). The chapter markers made before "
       "are replaced (replace false keeps them); other markers stay. max_chapters 0 = about one per 6 minutes "
       "(3 to 15). Refused when the transcript does not give three chapters. When the owner's own markers already "
       "make the chapters (chapter markers, or named markers that look like sections) nothing is written and 0 is "
       "returned, unless from_transcript is true.",
       "A long talk or Bayan needs chapters for its description (Publishing reads the markers).",
       (ORGANIZE, TALK), result="chapter markers", ranges={"max_chapters": {"minimum": 0, "maximum": 100}},
       setup=[["media.attach_transcript", {"source_id": "@talk", "cues": [
           [at * 5000, at * 5000 + 4500, text] for at, text in enumerate(
               ["Prayer teaches mosque and wudu."] * 4 + ["Charity teaches orphans and zakat."] * 4
               + ["Patience teaches hardship and reward."] * 4)]}],
              ["clip.add", {"source_id": "@talk", "track_id": "@v1", "start_ms": 20000, "in_ms": 0,
                            "duration_ms": 60000}]],
       args={}),
    _e("chapters_text", "chapters.text", "Chapters and quotes",
       "The sequence's chapters as the description gets them (its chapter markers, else its named markers that look "
       "like sections, else its transcript's topics), their description lines (\"0:00 Title\") and a few "
       "short whole sentences worth sharing (never a cut sentence, a verse or a protected part). Returns "
       "{\"chapters\": [{start_ms, title, kind, why}], \"text\", \"quotes\": [{start_ms, end_ms, text, why}], "
       "\"source\", \"markers\": [{position_ms, name, used, why}], \"note\"}. Changes nothing.",
       "A description's chapter lines or quotes for a post are needed.", (ORGANIZE, TALK), reversible=False,
       result="chapters, text and quotes", expect="same",
       ranges={"max_chapters": {"minimum": 0, "maximum": 100}, "quote_count": {"minimum": 0, "maximum": 20}},
       args={"quote_count": 3}),
    # ----- layers, groups, multicam
    _e("create_layer_group", "layer.group", "Group layers", "Group picture layers under one parent for shared motion.",
       "Several layers (a title and its box) should move together.", (GRAPHICS, MOTION), result="group id",
       args={"name": "Lower third group", "clip_ids": ["@title"]}),
    _e("ungroup_layer", "layer.ungroup", "Ungroup", "Dissolve a layer group, keeping each layer's animation.",
       "A group should become separate layers again.", (GRAPHICS,),
       setup=[["layer.group", {"name": "G", "clip_ids": ["@title"]}]], args={"group_id": "$0"}),
    _e("set_layer_parent", "layer.parent", "Set parent", "Attach a layer to a parent layer (it follows the parent's motion).",
       "A layer should follow another's movement.", (MOTION,),
       setup=[["layer.group", {"name": "G", "clip_ids": ["@title"]}]], args={"clip_id": "@title", "parent_id": ""}),
    _e("nest_layers", "layer.nest", "Nest layers", "Turn layers into one composition clip.",
       "A complex arrangement should act as one clip.", (STRUCTURE, GRAPHICS), result="clip id",
       args={"name": "Nested title", "clip_ids": ["@title"]}),
    _e("update_composition", "composition.update", "Update composition", "Replace a composition's inner project.",
       "A nested composition was edited and should be saved back.", (STRUCTURE,),
       setup=[["layer.nest", {"name": "Comp", "clip_ids": ["@title"]}]], args={"source_id": "@composition_of:$0",
                                                                               "child": "@composition_child:$0"}),
    _e("cut_to_angle", "multicam.cut_to_angle", "Cut to angle", "From a time on, show only the angle on one track.",
       "A multicam edit should switch to another camera.", (MULTICAM,), result="clip ids",
       setup=[["track.add", {"kind": "Video"}],
              ["clip.add", {"source_id": "@talk", "track_id": "$0", "start_ms": 0, "in_ms": 0, "duration_ms": 10000}]],
       args={"track_id": "$0", "at_ms": 2000}),
    # ----- Speaker detection (plan v2 Phase C; speakers.py): who speaks when, stored on the media (Source.speakers).
    _e("detect_speakers", "speakers.detect", "Detect speakers",
       "Find who speaks when in the clip's recording (\"Speaker 1\", \"Speaker 2\" ...) and store the turns on the "
       "media, so every clip of it shows them: the transcript makes a paragraph per turn and the other speakers.* "
       "commands can use them. count: the number of speakers (automatic when not given). turns: turns already found, "
       "[start_ms, end_ms, speaker, confidence] in media time with speakers from 0; without them the recording is "
       "listened to now. Names given before are kept. One undo. Returns the number of speakers.",
       "A podcast, an interview or a discussion has two or more voices and its parts should be told apart.",
       (TALK, CUT, MULTICAM), result="number of speakers",
       ranges={"count": {"minimum": 1, "maximum": 6}},
       args={"clip_id": "@v1a", "turns": [[0, 3000, 0, 0.9], [3000, 6000, 1, 0.8], [6000, 10000, 0, 0.9],
                                          [20000, 25000, 1, 0.8]]}),
    _e("rename_speaker", "speakers.rename", "Rename speaker",
       "Give a detected speaker of the clip's recording a name (speaker counts from 1): the transcript's paragraphs "
       "and the speaker captions use it. One undo.",
       "The owner knows who \"Speaker 2\" is (the guest's name) and wants it shown.", (TALK, CAPTIONS),
       ranges={"speaker": {"minimum": 1, "maximum": 6}},
       setup=[["speakers.detect", {"clip_id": "@v1a", "turns": [[0, 3000, 0, 0.9], [3000, 6000, 1, 0.8]]}]],
       args={"clip_id": "@v1a", "speaker": 2, "name": "Guest"}),
    _e("select_speaker", "speakers.select", "Select a speaker's turns",
       "Every stretch of the sequence where one speaker talks (speaker counts from 1), wherever the clips of the "
       "clip's recording play their turns, as [[start_ms, end_ms], ...] joined where they touch - ready for the "
       "range commands such as timeline.extract_many. Changes nothing.",
       "One speaker's parts are needed for another command (cut them, caption them, mark them).", (TALK, CUT),
       reversible=False, result="ranges (sequence ms)", expect="same",
       ranges={"speaker": {"minimum": 1, "maximum": 6}},
       setup=[["speakers.detect", {"clip_id": "@v1a", "turns": [[0, 3000, 0, 0.9], [3000, 6000, 1, 0.8]]}]],
       args={"clip_id": "@v1a", "speaker": 2}),
    _e("remove_speaker", "speakers.remove", "Remove a speaker's turns",
       "Cut out every turn of one speaker (speaker counts from 1) wherever the clip's recording plays it, and close "
       "the gaps on every unlocked track, cuts on frames. A turn over a protected part is refused. One undo. "
       "Returns the ms removed.",
       "The interviewer's questions, or one voice of a discussion, should go and the rest should play straight on.",
       (TALK, CUT), destructive=True, result="ms removed", ranges={"speaker": {"minimum": 1, "maximum": 6}},
       setup=[["speakers.detect", {"clip_id": "@v1a", "turns": [[0, 3000, 0, 0.9], [3000, 6000, 1, 0.8],
                                                                [6000, 10000, 0, 0.9]]}]],
       args={"clip_id": "@v1a", "speaker": 2}),
    _e("label_speaker_captions", "speakers.label_captions", "Show speakers on captions",
       "Show who speaks on the captions, from the detected speaker turns under each caption: style \"names\" puts "
       "\"Name: \" before the words, \"colors\" gives each speaker's captions their own text colour (colors: one "
       "\"#rrggbb\" per speaker, in speaker order; defaults otherwise), \"plain\" takes the names away. Every caption "
       "track, or only track_id. Word timings stay with their words. One undo. Returns how many captions changed.",
       "Viewers should see who says what in a podcast or interview.", (CAPTIONS, TALK), result="captions changed",
       ranges={"style": {"choices": ["names", "colors", "plain"]}},
       setup=[["speakers.detect", {"clip_id": "@v1a", "turns": [[0, 3000, 0, 0.9], [3000, 6000, 1, 0.8]]}],
              ["captions.add", {"at_ms": 500, "text": "Welcome to the show", "duration_ms": 2000}],
              ["captions.add", {"at_ms": 3500, "text": "Thank you", "duration_ms": 2000}]],
       args={"style": "names"}),
    _e("follow_speakers", "multicam.follow_speakers", "Follow speakers",
       "Multicam that follows the conversation: at each speaker's turn (from the clip's recording) cut to that "
       "speaker's camera angle through multicam.cut_to_angle. angles maps a speaker number (from 1, as text) to the "
       "video track of their angle; where two speakers overlap, or a speaker has no angle, the wide_track_id angle "
       "when given. No shot is shorter than min_shot_ms (a sooner cut waits, or is left out when the turn is over "
       "by then). Cuts fall on frames. One undo. Returns the cut times.",
       "A podcast or interview filmed with a camera per person should show whoever is speaking.", (MULTICAM, TALK),
       result="cut times (sequence ms)", ranges={"min_shot_ms": {"minimum": 0, "maximum": 60000}},
       fixture="podcast",
       setup=[["speakers.detect", {"clip_id": "@host_audio", "turns": [
           [0, 7500, 0, 0.9], [8000, 20000, 1, 0.9], [20500, 26000, 0, 0.9], [26500, 40500, 1, 0.9],
           [41000, 42500, 0, 0.8], [43000, 51500, 1, 0.9], [52000, 58000, 0, 0.9]]}]],
       args={"clip_id": "@host_audio", "angles": {"1": "@host_track", "2": "@guest_track"},
             "wide_track_id": "@wide_track", "min_shot_ms": 2000}),
    # ----- Semantic media index and B-roll proposals (plan v2 Phase C, step 18; semantic_index.py, broll.py).
    _e("search_semantic", "media.search_semantic", "Find shots",
       "Find shots in the Media Bin (and the asset library, once the window has opened Find Shots) by what they "
       "show: the picture model's scores on the shots already indexed, in any language it knows; without the model "
       "by names, folders, tags and spoken words, at a lower score and with a note. Returns {\"hits\": ranked shots "
       "(name, source_id or asset_id, start_ms / end_ms / key_ms in the media, score, method, why, licence), "
       "\"method\", \"note\"}. Changes nothing.",
       "A shot that shows something (a mosque, a river, hands writing) is needed from the footage.",
       (ORGANIZE, DOCUMENTARY), reversible=False, result="ranked shots", expect="same",
       ranges={"top": {"minimum": 1, "maximum": 100}}, args={"text": "photo", "top": 5}),
    _e("propose_broll", "broll.propose", "Propose B-roll",
       "B-roll proposals for a talk clip: for each anchor word of its transcript (words longer than 3 letters, not "
       "in the stop list, the first time each is said) and each topic given, the best picture from the Media Bin or "
       "the asset library that passes a cautious bar (fewer rather than wrong), 2-4 s from the word, never over a "
       "protected part (recitation), at least 6 s apart. Returns {\"proposals\": [{anchor, at_ms, duration_ms, "
       "source_id or asset_id, name, in_ms, score, method, why, licence, credit}], \"method\", \"note\", "
       "\"anchors\"}. Changes nothing: the owner ticks proposals and broll.apply places them.",
       "A talk needs pictures of what is being said, for the owner to review.", (DOCUMENTARY, TALK),
       reversible=False, result="proposals", expect="same", ranges={"limit": {"minimum": 1, "maximum": 12}},
       setup=[["media.attach_transcript", {"source_id": "@talk", "cues": [[2000, 4000, "Here is my photo of the "
                                                                                  "mosque"]],
                                          "words": [[2000, 2300, "Here"], [2300, 2500, "is"], [2500, 2800, "my"],
                                                    [2800, 3300, "photo"], [3300, 3500, "of"], [3500, 3700, "the"],
                                                    [3700, 4000, "mosque"]]}]],
       args={"clip_id": "@v1a"}),
    # Owner-only (auto_plan.NOT_FOR_MODELS): each insert is recorded as approved by the owner.
    _e("apply_broll", "broll.apply", "Place B-roll",
       "Place the B-roll proposals the owner ticked (records from broll.propose; a library picture is added to the "
       "Media Bin first) on a \"B-roll\" video track right above the talk clip's track, each for its 2-4 s from its "
       "anchor word with its sound off, and record each insert in the project (anchor word, source, licence, score, "
       "approved by the owner). Refused when an insert would cover a protected part or another B-roll clip. One "
       "undo. Returns the new clip ids.",
       "The owner reviewed the B-roll proposals and ticked the ones to place.", result="clip ids",
       args={"clip_id": "@v1a", "proposals": [{"anchor": "photo", "at_ms": 2800, "duration_ms": 3000,
                                               "source_id": "@photo", "in_ms": 0, "score": 0.6, "method": "words",
                                               "origin": "bin", "licence": "", "credit": ""}]}),
    # ----- Vidu (order step 10, Phase A; vidu_commands.py): rules and memory. They change Vidu's data, not the
    # project ("same"); their undo is the rule and memory history. The "vidu" fixture gives each example its own
    # temporary data, so the Self-Test never touches the owner's rules.
    _e("rule_create", "rule.create", "Create rule", "Create one of the owner's rules for Vidu (active at once).",
       "The owner states a rule Vidu should follow (a preference, a limit, a procedure or a threshold).",
       reversible=False, result="rule id", expect="same", fixture="vidu",
       args={"name": "Short pauses", "description": "Remove pauses from half a second.", "kind": "preference",
             "action": {"setting": "cutting.pause_min_ms", "value": 500}}),
    _e("rule_update", "rule.update", "Change rule", "Change a rule (starter rules too); the old version stays in its "
       "history for rollback.", "A rule's value, wording or scope should change.", reversible=False,
       result="new version", expect="same", fixture="vidu",
       args={"rule_id": "starter.captions.reading_speed",
             "changes": {"action": {"check": "caption_reading_speed", "max_cps": 15.0}}}),
    _e("rule_disable", "rule.disable", "Switch rule off", "Switch a rule off (or on again with disabled false).",
       "A rule should stop applying for now without being deleted.", reversible=False, result="status",
       expect="same", fixture="vidu", args={"rule_id": "starter.religious.no_music"}),
    _e("rule_delete", "rule.delete", "Delete rule", "Delete a rule; it can be restored from the Rules tab.",
       "A rule is no longer wanted at all.", reversible=False, result="rule id", expect="same", fixture="vidu",
       setup=[["rule.create", {"name": "Temporary", "description": "d", "kind": "preference",
                               "action": {"setting": "captions.style", "value": "bold"}}]], args={"rule_id": "$0"}),
    _e("rule_suggest", "rule.suggest", "Vidu's suggestions", "The suggestions waiting for the owner's decision, worked "
       "out from repeated corrections and recurring problems.", "Vidu should look for new suggestions now.",
       reversible=False, result="suggestion ids", expect="same", fixture="vidu"),
    _e("rule_approve", "rule.approve", "Approve suggestion", "Approve a waiting suggestion (optionally edited): it "
       "becomes a rule or a memory.", "The owner agrees with something Vidu noticed.", reversible=False,
       result="rule or memory id", expect="same", fixture="vidu",
       args={"suggestion_id": "avoid:clean_talk:transition.add"}),
    _e("memory_remember", "memory.remember", "Remember this", "Remember something the owner says: a name's spelling, a "
       "person and title, a term, a dislike.", "The owner tells Vidu something to remember for later edits.",
       reversible=False, result="memory id", expect="same", fixture="vidu",
       args={"text": "Never zoom on Arabic quotations.", "kind": "dislike"}),
    _e("memory_forget", "memory.forget", "Forget memory", "Forget a memory; its effect is gone from the next run (the "
       "history keeps it for rollback).", "A memory is wrong or no longer wanted.", reversible=False,
       result="memory id", expect="same", fixture="vidu",
       setup=[["memory.remember", {"text": "A note.", "kind": "note"}]], args={"memory_id": "$0"}),
    # ----- Skills (order step 15, Phase C; skills.py): the owner's on / off choice per installed skill. They change
    # the skill store, not the project ("same"). The "skills" fixture gives each example a temporary store with two
    # small skills ("@skill" on, "@skill_off" off), so the Self-Test never touches the owner's skills.
    _e("skill_list", "skill.list", "List skills", "The installed skills (id, name, goals, on / off), only those for "
       "an Auto Edit goal when one is given.", "Something needs to know which skills this PC has and which are on.",
       reversible=False, result="skills", expect="same", fixture="skills", args={"goal": "clean_talk"}),
    _e("skill_enable", "skill.enable", "Switch skill on", "Switch an installed skill on: Auto Edit's planner reads it "
       "for its goals.", "The owner wants a skill's guidance in the next plans.", reversible=False, result="skill id",
       expect="same", fixture="skills", args={"skill_id": "@skill_off"}),
    _e("skill_disable", "skill.disable", "Switch skill off", "Switch an installed skill off: the planner no longer "
       "reads it; it stays installed.", "A skill's guidance is not wanted for now.", reversible=False,
       result="skill id", expect="same", fixture="skills", args={"skill_id": "@skill"}),
    # Remove Object / Clean Plate (clean_plate.py, plan v2 Phase C): render-and-replace, like Stabilize and Reverse.
    _e("remove_object", "clip.remove_object", "Remove the masked object",
       "Remove the object a video clip's object mask covers (mask.object first): each frame is filled from the same "
       "place in other frames where the object is not (a clean plate; a moving camera is lined up first), and where "
       "no frame shows the background it is smoothed in (OpenCV inpaint). A picture clip takes box [x, y, w, h] "
       "(fractions) instead. A new file is rendered next to the source media and the clip switches to it; its mask "
       "and the effects that used it are switched off; the original stays in the Media Bin. new_source: media "
       "already rendered. No model, nothing downloaded. One undo. Returns the new source id.",
       "A logo, a sign, a passer-by or a microphone should disappear from a shot or a picture.",
       (GRAPHICS,), result="source id", ranges={"camera": {"choices": ("auto", "static", "moving")}},
       setup=[["mask.object", {"clip_id": "@v1a", "record": "@object_mask_record"}]],
       args={"clip_id": "@v1a", "new_source": "@rendered_10s"}),
    # Phase E wave 2 batch N (skill_capture.py): owner-only (auto_plan.NOT_FOR_MODELS); it returns a draft, saves
    # nothing. The "skill_capture" fixture adds a small journal of a "clean a talk" edit to the skills fixture.
    _e("skill_capture", "skill.capture", "Draft a skill from my edit", "A draft skill made from the open project's "
       "recent edit (the command journal): the steps in plain words with typical values, the commands to prefer and "
       "to avoid (the ones undone), the goals and the owner's recitation rules. Nothing is saved.",
       "The owner wants to repeat an edit he liked on later videos (Learn > Save My Last Edit as a Skill...).",
       reversible=False, result="draft skill", expect="same", fixture="skill_capture",
       ranges={"minutes": {"minimum": 0, "maximum": 1440}}, args={"minutes": 0}),
    # Phase E wave 3 batch R (generation_gate.py, generate.py): owner-only (auto_plan.NOT_FOR_MODELS) - it spends
    # money. No goal tags. The "generate" fixture uses generate.FakeService: no network, no money.
    _e("generate_media", "media.generate", "Generate B-roll picture",
       "A B-roll picture (or a short video draft) made by Gemini with the owner's key, after the generation gate "
       "(never prophets, Companions, angels, the Divine, the Hereafter, real holy places, text, music, recitation "
       "changes, lip sync or avatars; people and animals blocked by default) and an estimate held to the video's "
       "budget; only for a Paid or Mixed video. quality \"draft\" is the cheap one (a 1K picture, 360p video); "
       "draft_id makes that draft final and switches its clips. The result is checked for letters and faces, "
       "saved in the asset library with the licence \"Generated\" and its provenance (model, prompt, date), and "
       "placed at at_ms on a free video track, sound off, never over recitation. library_id places one already "
       "made. One undo. Returns {source_id, clip_id, switched, library_id, kind, quality, model, usd, notes}.",
       "A Bayan or documentary needs a calm sky, sea, desert, pattern or texture shot that the owner's library "
       "and free stock do not have (Picture and Motion > Generate B-roll Picture...).",
       result="generated media",
       ranges={"kind": {"choices": ("image", "video")}, "quality": {"choices": ("draft", "final")},
               "aspect": {"choices": ("16:9", "9:16", "1:1")}, "seconds": {"minimum": 3, "maximum": 8},
               "at_ms": {"minimum": -1, "maximum": 86_400_000}},
       fixture="generate", args={"prompt": "a calm desert at dawn, soft golden light", "at_ms": 30000}),
    # Phase E wave 3 batch M (voice_generate.py): owner-only (auto_plan.NOT_FOR_MODELS) - it spends money. No goal
    # tags. The example uses the "fake" test voice: no network, no money.
    _e("generate_voice", "audio.generate_voice", "Generate voice-over",
       "Narration read from the script by a Gemini voice (text to speech), as a WAV in the project's voice folder "
       "with its provenance (model, voice, date, \"synthetic voice\") inside the file, placed on a free "
       "\"Voice-over\" audio track at start_ms. Refused: a script with Quran verses (a whole verse or a long part "
       "of one - Quran recitation is never made by a machine voice), a script that asks for someone's voice, a "
       "voice that is not one of Gemini's own. engine \"auto\" is the voice the window set for a Paid or Mixed "
       "video (its cost estimated and held to the video's budget; a Local video sends nothing); \"fake\" is a "
       "test tone. The same request again uses the saved file (no second cost). One undo. Returns {source_id, "
       "clip_id, track_id, path, seconds, usd, cached}.",
       "A documentary or a Short needs a narration line or a scratch voice before the owner records his own.",
       result="voice clip",
       ranges={"language": {"choices": ("ur", "en", "ar")},
               "voice": {"choices": ("Charon", "Kore", "Orus", "Puck", "Zephyr", "Fenrir", "Leda", "Aoede",
                                     "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
                                     "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
                                     "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
                                     "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat")},
               "style": {"choices": ("", "calm", "warm", "clear", "energetic")}, "start_ms": MS,
               "engine": {"choices": ("auto", "fake")}},
       args={"script": "Patience is half of faith. Today we learn how to keep it.", "language": "en",
             "voice": "Charon", "start_ms": 2000, "engine": "fake"}),
    # R44 (voice_record.py): the owner's own recorded voice. Owner-only (auto_plan.NOT_FOR_MODELS): only he records
    # a take and only he may place it over recitation. The example's take is a short WAV made by the fixtures.
    _e("place_recorded_voice", "audio.place_recorded_voice", "Place recorded voice-over",
       "Put a voice-over take the owner recorded (Edit > Record Voice-over..., a WAV in the project's voice folder) "
       "in the Media Bin as speech and on a free \"Voice-over\" audio track at start_ms (a new track when none is "
       "free). A take that would play over a protected range (recitation) is refused unless over_recitation is "
       "true, which only the owner chooses after a warning. One undo. Returns {source_id, clip_id, track_id, path, "
       "seconds, over_recitation}.",
       "The owner recorded his own narration or a scratch voice and it should go at the playhead.",
       result="voice clip", ranges={"start_ms": MS},
       args={"path": "@voice_take_file", "start_ms": 2000}),
    # X5 / R20 (engines.py): Remotion or HyperFrames, installed by the owner, called as an outside program. Owner-only
    # (auto_plan.NOT_FOR_MODELS): a render runs Node and a browser for up to minutes, and Remotion's free licence is
    # the owner's own. No goal tags. The "engines" fixture uses engines.FakeRunner: no Node.
    _e("render_engine_layer", "engine.render_layer", "Render motion graphics layer",
       "Render a motion graphics composition of an engine the owner installed (engine \"remotion\" or "
       "\"hyperframes\"; composition by its id, or \"project/id\") with its settings in props (words, #rrggbb "
       "colours, true / false) at the sequence's size and frame rate, to a transparent ProRes 4444 video, and "
       "place it at start_ms on a new \"Motion graphics\" video track on top, sound off. Urdu words get Noto "
       "Nastaliq Urdu unless font names another Cutroom font. The same request again reuses the file. "
       "behind_speaker: the speaker's cut-out (person mask: record, else the speaker clip's own) goes right above "
       "it, so the piece sits behind the head; no speaker or no mask leaves the piece in front. grow (1-2): the "
       "placed clip is made this much larger around the piece's own place (props x, y), so small words read. "
       "One undo. "
       "Returns {source_id, clip_id, track_id, path, seconds, engine, composition, cached, render_seconds, font, "
       "notes, cutout_clip_id when it is behind the speaker}.",
       "A Bayan or a Short needs a professional animated lower third, title or name card made with Remotion or "
       "HyperFrames.",
       result="motion graphics clip",
       ranges={"engine": {"choices": ("remotion", "hyperframes")}, "start_ms": MS,
               "grow": {"minimum": 1, "maximum": 2},
               "font": {"choices": ("", "Noto Nastaliq Urdu", "Gulzar", "Noto Naskh Arabic", "Amiri", "Noto Sans",
                                    "Amiri Quran")}},
       fixture="engines", args={"engine": "remotion", "composition": "LowerThird",
                                "props": {"title": "ساتھ ناشتہ", "subtitle": "Breakfast together"},
                                "start_ms": 2000}),
    # Decision 84 (story_maker.py): Claude writes the video's whole animation in one Style Library style; Vidu places
    # the render with this. Only Vidu's design flow calls it (auto_plan.NOT_FOR_MODELS): its clips come from a render.
    _e("apply_story", "story.apply", "Place story animation",
       "Place a rendered story animation (story_maker.make_story) on the timeline: each clip (start_ms, end_ms, "
       "path, has_alpha, words) at its time on a new \"Story\" video track above the pictures and below the "
       "captions - or over them with over_captions (full-screen beats that show the words themselves) - (an opaque "
       "clip covers the speaker, a transparent one lies over him), each dissolving in and out over 0.2 s, and the "
       "sound score (score, "
       "score_ms long) on a new \"Story sound\" track at score_db, ducked under his voice; with islamic true the "
       "score leaves out every protected part (recitation). Every clip is named \"Story: <style> - <words>\". "
       "Refused when a clip would cover a protected part. One undo. Returns {track_id, clip_ids, source_ids, "
       "sound_track_id, score_clip_ids}.",
       "Vidu's design chose a story style and the story was rendered for this edit.",
       (GRAPHICS, MOTION, SHORTS), result="story clip ids",
       ranges={"score_ms": MS, "score_db": {"minimum": -60, "maximum": 0}},
       args={"style": "Warm Canvas", "clips": [
           {"start_ms": 2000, "end_ms": 5000, "path": "C:/cutroom-fixture/story/beat-1.mp4", "has_alpha": False,
            "words": "three steps"},
           {"start_ms": 12000, "end_ms": 15000, "path": "C:/cutroom-fixture/story/beat-2.mov", "has_alpha": True,
            "words": "the first step"}],
             "score": "C:/cutroom-fixture/story/score.wav", "score_ms": 20000}),
    # OWNER_REQUESTS 102-103 (motion_overlay.py; docs/OVERLAY.md 6): a ready motion overlay drawn by the fast ThorVG
    # engine over the footage. The "motion_assets" fixture's library has the two built-in test assets (no network).
    _e("insert_motion_overlay", "graphic.insert_motion_overlay", "Add motion overlay",
       "Place a ready motion overlay over the footage at start_ms for duration_ms, on a \"Motion overlay\" video "
       "track on top (or track_id): preset icon_glow (an icon from motion.assets_search by asset_id pops in, a soft "
       "glow pulses round it), light_sweep (a soft band of light sweeps across once; asset_id: a light picture "
       "instead), asset (a Lottie animation, icon or picture of the library by asset_id) or text_pop (a few words "
       "pop in with a glow). The training batch's ready presets (motion_presets.py): pill_label (text: 1-4 words in "
       "a rounded pill; items: a stack of 2-4 pills that build in 0.4-0.9 s apart; mode dark or accent; asset_id: "
       "an optional line icon), info_card (a floating app-style card: title and 1-5 rows in items; mode rows, or "
       "checklist: each row's box fills and a tick pops 0.6-1.2 s apart), photo_card (image: a PNG / JPEG file or a "
       "picture or video of the Media Bin by its source id, image_ms: the still's time in a video; a card with a "
       "soft shadow, a small tilt and a pop-in; mode full fills the frame; text: a key word), message_bubble (text "
       "types in after three dots; title: the name; mode question from the left, answer from the right, or "
       "comment_box: the ending 'comment KEYWORD' box with a send arrow), grid_stage (a full-screen stage in the "
       "look's colours with a faint grid, mode dots: dots; text: the headline, title: a small line above), "
       "device_frame (a plain phone frame holding image; text: a line under it) and drawn_underline (a hand-drawn "
       "line drawn on under a word at x / y; mode marker: a highlighter stroke; text: the word, not drawn - Urdu "
       "draws right to left). Sizes (size; 0 = the preset's own): pill height 0.075, card width 0.8, photo width "
       "0.62, bubble text 0.045, comment box height 0.1, headline 0.11, phone width 0.52, line width 0.32. An "
       "Arabic quotation (a verse, a hadith) is never put in a pill, card or bubble. Colours, fonts and timing come "
       "from the motion look (look; \"\" = Clean Cards); color "
       "#RRGGBB changes the main colour. x / y: the middle as shares of the frame (-1: the preset's place); size: a "
       "share of the shorter side (0: the preset's). Never over a protected part (recitation, quotations). One "
       "undo. Returns {clip_id, track_id, source_id, preset, look, layers, asset, seconds}. "
       "The UI animations (OWNER_REQUESTS 114): object_sticker (asset_id: an 'object' picture of the library such "
       "as fluent-3d:hot-beverage on a round shape, mode square; items: 1-3 labels that pop in beside it; size: the "
       "shape 0.5), progress_line (a bar that fills to value 0-1 with its label in title or text and the percent "
       "counting up; mode thin: a thin line across the frame filling over the whole time), timer_ring (a ring that "
       "fills over the time or to value; text in the middle, mode countdown: the seconds count down; title under "
       "it), step_counter (steps 1 - 2 - 3 on a line that light up in turn; items: 2-6 step names; mode current: "
       "value is the step that lights now), number_ring (text: a number such as 300 or 70% slams in inside a ring "
       "that draws on to value; mode count: it counts up from 0; title: a line above), icon_row (asset_ids: 3-6 "
       "icons pop in one by one on tiles, earlier ones dim; items: labels; mode grid), orbit_icons (asset_ids: 0-6 "
       "icons, none = coloured dots, turning round a circle at x / y with width size - the same as layout.speaker "
       "speaker_circle by default; text above, title below; mode ring: also the circle's ring), echo_stack (text: "
       "one short phrase in a fading stack; mode blur), text_sequence (items: 2-4 phrases one after another; mode "
       "stack), word_wall (items: 2-12 words appear as they are said; mode list, numbered or pills), cross_out "
       "(a cross over the word at x / y, mode strike or check; text: the word; asset_id: a flat cross icon instead), "
       "name_tag_sticker (text: the name, title: the line under it; mode dark; also kept as the 'Name tag sticker' "
       "library template) and falling_assets (mode paper, petals or light: a looping asset video over the "
       "footage; asset_id: another 'particles' video; blur 0-1).",
       "A spoken key word should get a glowing icon, a moment needs a light sweep or a ready animated asset, or a "
       "few words should pop on screen - heavy motion graphics over the real footage, fast to export. Also: a list "
       "the speaker counts (pill_label items), a fact or steps (info_card, checklist), the thing named (photo_card), "
       "a question someone asked or the ending call to action (message_bubble, comment_box), a chapter turn "
       "(grid_stage), a page or post (device_frame), the one word a sentence is about (drawn_underline). And the "
       "UI animations: the thing named as a 3D object (object_sticker), how far or how long (progress_line, "
       "timer_ring), numbered steps (step_counter), a big figure (number_ring), a row of things (icon_row), many "
       "tools or ideas round the speaker (orbit_icons), one phrase to stress (echo_stack), a feeling that changes "
       "(text_sequence), a long list (word_wall), an old figure or a wrong idea (cross_out), a person's name "
       "(name_tag_sticker), a soft calm moment (falling_assets).",
       (GRAPHICS, MOTION, SHORTS), result="motion overlay clip", fixture="motion_assets",
       ranges={"preset": {"choices": ("icon_glow", "light_sweep", "asset", "text_pop", "pill_label", "info_card",
                                      "photo_card", "message_bubble", "grid_stage", "device_frame",
                                      "drawn_underline", "object_sticker", "progress_line", "timer_ring",
                                      "step_counter", "number_ring", "icon_row", "orbit_icons", "echo_stack",
                                      "text_sequence", "word_wall", "cross_out", "name_tag_sticker",
                                      "falling_assets")}, "start_ms": MS,
               "duration_ms": {"minimum": 200, "maximum": 60000}, "x": {"minimum": -1, "maximum": 1},
               "y": {"minimum": -1, "maximum": 1}, "size": {"minimum": 0, "maximum": 2},
               "look": {"choices": LOOK_CHOICES}, "image_ms": MS,
               "mode": {"choices": ("", "dark", "accent", "rows", "checklist", "card", "full", "question", "answer",
                                    "comment_box", "grid", "dots", "phone", "line", "marker", "circle", "square",
                                    "bar", "thin", "fill", "countdown", "turn", "current", "slam", "count", "row",
                                    "orbit", "ring", "fade", "blur", "swap", "stack", "list", "numbered", "pills",
                                    "cross", "strike", "check", "note", "paper", "petals", "light")},
               "value": {"minimum": -1, "maximum": 6}, "blur": {"minimum": 0, "maximum": 1}},
       args={"preset": "icon_glow", "asset_id": "cutroom:test-star", "start_ms": 12000, "duration_ms": 2500}),
    # The reusable UI moments (reference_match.py, 16 Nov 2026: the owner's video edited like training video b1v03).
    _e("insert_ui_moment", "graphic.insert_ui_moment", "Add UI moment",
       "Place a named, reusable UI moment over the footage at start_ms for duration_ms as a motion overlay clip on a "
       "free \"Motion overlay\" track (or track_id); params fill it in (texts, numbers, counts, colours, timing; "
       "Urdu works in every text). Moments: value_ring (a big number counting inside a ring that draws on; from, "
       "to, prefix, suffix, label, letters round the ring, pill, ring 0-1, warn_ms turns it red), media_card (a "
       "dark glass card of a video: kicker, titles that change, subtitle, stats - the first counts, the second "
       "stays), paper_fall (paper notes fly across; wipe: the last one fills the frame), link_rows (a person node, "
       "a dotted line, 1-5 rows {title, note, badge}), count_grid (a number counting up with a blue dot grid and "
       "axis labels), phone_stage (a full-screen stage with a generic profile page in a phone and words above it; "
       "lines {text, at_ms, serif, word_ms}), notice_stack (an inbox header and 1-5 message rows {name, text, "
       "tag}), day_grid (a calendar of days filling in the accent; title, days, columns, filled), card_row (a row "
       "of 2-6 video cards with captions under them and a counter), inverted_word (one word in dark capitals in a "
       "light box: BUT, LEKIN, STOP), select_line (a selection line drawn under a phrase) and word_captions "
       "(captions that build word by word with a key word in a cream italic serif; cards {start_ms, end_ms, words "
       "[[word, at_ms]], key, key_place}). Every moment also takes x, y (its middle, shares of the frame), size and "
       "accent. An Arabic quotation is never put in a moment. In an Islamic video it never covers a protected part "
       "(recitation, a verse, a hadith, a dua). One undo. Returns {clip_id, track_id, source_id, moment, layers, "
       "seconds}.",
       "A spoken claim should get its own picture like a pro Short: a number (value_ring, count_grid), wasted "
       "effort (media_card), people or steps (link_rows), messages or questions (notice_stack), a challenge or "
       "Ramadan's days (day_grid), a series (card_row), a page or brand (phone_stage), the turn word (inverted_word), "
       "a term (select_line), and the captions (word_captions).",
       (GRAPHICS, MOTION, SHORTS), result="motion overlay clip",
       ranges={"moment": {"choices": ("value_ring", "media_card", "paper_fall", "link_rows", "count_grid",
                                      "phone_stage", "notice_stack", "day_grid", "card_row", "inverted_word",
                                      "select_line", "word_captions")},
               "start_ms": MS, "duration_ms": {"minimum": 200, "maximum": 600000}},
       args={"moment": "value_ring", "start_ms": 2000, "duration_ms": 2500,
             "params": {"from": 0, "to": 5, "suffix": "/5", "label": "Prayers", "ring": 1.0}}),
    # Training batch 1 (OWNER_REQUESTS 110; motion_presets.py): the speaker makes room for words - the footage clip
    # gets a Transform with keyframes and a stage overlay goes on a "Speaker layout" track right above it.
    _e("speaker_layout", "layout.speaker", "Speaker layout",
       "Make room for words while the speaker keeps talking, from start_ms for duration_ms (inside the speaker's "
       "video clip clip_id): layout speaker_circle (the footage shrinks into a circle with a ring in the accent "
       "colour, a stage in the look's colours around it), speaker_bottom (the footage moves down, a panel fills "
       "the top) or speaker_side (the footage moves into a card on one side). It moves there in 400 ms and back at "
       "the end. text: the headline on the free side, title: a small line above it, items: up to 5 pills under it. "
       "face_x / face_y: where the face is in the frame (shares; from the video map) so it stays in view. Colours "
       "and fonts from the motion look (look); color #RRGGBB changes the accent. Never over a protected part "
       "(recitation, quotations). One undo. Returns {clip_id, track_id, source_id, effect_id, layout, look, layers, "
       "move, seconds}.",
       "A list or an explanation needs most of the frame but the speaker should stay in view (the face in a "
       "circle, the speaker at the bottom or on one side) - 1.5-3 s, a few times in a Short.",
       (GRAPHICS, MOTION, SHORTS), result="speaker layout clip",
       ranges={"layout": {"choices": ("speaker_circle", "speaker_bottom", "speaker_side")}, "start_ms": MS,
               "duration_ms": {"minimum": 1000, "maximum": 60000}, "face_x": {"minimum": 0, "maximum": 1},
               "face_y": {"minimum": 0, "maximum": 1}, "look": {"choices": LOOK_CHOICES}},
       args={"clip_id": "@v1a", "layout": "speaker_circle", "start_ms": 2000, "duration_ms": 3000,
             "text": "Patience is light", "items": ["Sabr", "Shukr"]}),
    # Request 114 (footage_layouts.py): the training batch's footage layouts, each ONE undo, never over recitation.
    _e("cutout_sticker", "layout.cutout_sticker", "Cut-out sticker",
       "A still of the speaker (at at_ms; the start when -1) cut out by the person mask, with a white stroke and a "
       "soft shadow, pops in as a tilted sticker at x / y (shares of the frame), size of the frame's height high, "
       "from start_ms for duration_ms, over the footage (stage none) or a stage in the look's colours. name: a name "
       "tag under it (name_title its small line; name_tag_preset the overlay preset, name_tag_sticker when "
       "Cutroom has it). image: a PNG cut-out to use instead of the still. black_and_white: a grey sticker. The "
       "clip needs a person mask (Isolate Subject) or the person model. Returns {clip_id, track_id, source_id, "
       "sticker, look}.",
       "The speaker or a guest is introduced, or a moment should feel playful and designed (1-2 s, once in a "
       "Short).", (GRAPHICS, SHORTS), result="sticker clip",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 60000}, "x": {"minimum": 0, "maximum": 1},
               "y": {"minimum": 0, "maximum": 1}, "size": {"minimum": 0.1, "maximum": 1},
               "tilt": {"minimum": -20, "maximum": 20}, "stroke": {"minimum": 0, "maximum": 0.08},
               "stage": {"choices": ("none", "stage")}, "look": {"choices": LOOK_CHOICES}},
       args={"clip_id": "@v1a", "start_ms": 2000, "duration_ms": 1800, "image": "@cutout_png", "name": "Ahmed",
             "name_title": "Teacher"}, fixture="motion_assets"),
    _e("new_background", "layout.new_background", "New background behind the speaker",
       "From start_ms for duration_ms the speaker stands in front of a new background: a picture or a clip of the "
       "Media Bin (background; backgrounds: up to 6 that take turns) or a stage in the look's colours (stage "
       "stage or grid), while the speaker's cut-out (person mask, soft edge, soft shadow) stays on top. The clip "
       "needs a person mask (Isolate Subject) unless record is given. Returns {cutout_clip_id, "
       "background_clip_ids, track_id}.",
       "Places, examples or a list should show behind the speaker without leaving the talk (0.5-1.5 s each "
       "picture).", (GRAPHICS, SHORTS), result="the cut-out and background clips",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 60000},
               "stage": {"choices": ("stage", "grid")}, "feather": {"minimum": 0, "maximum": 40},
               "look": {"choices": LOOK_CHOICES}},
       args={"clip_id": "@v1a", "start_ms": 1000, "duration_ms": 3000, "background": "@photo",
             "record": "@mask_record"}),
    _e("make_room", "layout.make_room", "Make room for text",
       "The speaker glides to one side (side down, left, right or up) by amount of the frame in 400 ms, stays while "
       "words go in the free part, and glides back at the end; panel stage slides a panel in the look's colours "
       "with an accent edge into the free part (none: it stays empty). With a person mask (the clip's or record) "
       "and masked the head stays in front of the panel. Returns {effect_id, panel_clip_id, cutout_clip_id, side, "
       "move}.",
       "Text, a list or a card needs room and the speaker should stay in view (1.5-3 s).",
       (GRAPHICS, MOTION, SHORTS), result="the move",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 60000},
               "side": {"choices": ("down", "left", "right", "up")}, "amount": {"minimum": 0.1, "maximum": 0.6},
               "panel": {"choices": ("stage", "none")}, "look": {"choices": LOOK_CHOICES}},
       args={"clip_id": "@v1a", "start_ms": 2000, "duration_ms": 2500, "side": "down"}),
    _e("split_layout", "layout.split", "Split screen",
       "From start_ms for duration_ms the frame is split (direction top_bottom or side_by_side) into 2 parts (3 "
       "with other_2): the speaker in the first part (speaker_first; else the last) with the face (face_x / "
       "face_y) in its middle, other (and other_2) - a picture or a clip of the Media Bin, from other_in_ms - in "
       "the others, sliding in and out in 400 ms; line: a thin line between the parts; pop_out: the speaker's "
       "cut-out on top so the head overlaps the line (needs a person mask). Returns {effect_id, other_clip_ids, "
       "line_clip_id, cutout_clip_id, direction, parts, speaker_move}.",
       "An example, a comparison or a before / after should show beside the speaker (2-3 s, held while cards "
       "change).", (GRAPHICS, SHORTS), result="the split",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 60000},
               "direction": {"choices": ("top_bottom", "side_by_side")}, "other_in_ms": MS,
               "face_x": {"minimum": 0, "maximum": 1}, "face_y": {"minimum": 0, "maximum": 1},
               "look": {"choices": LOOK_CHOICES}},
       args={"clip_id": "@v1a", "start_ms": 1000, "duration_ms": 3000, "other": "@photo",
             "direction": "side_by_side"}),
    _e("focus_box", "layout.focus_box", "Card over a blurred copy",
       "From start_ms for duration_ms the shot glides into a rounded card (size of the frame's width, at x / y) "
       "over a blurred (blur px), darker (dim) copy of itself, with a soft shadow and a thin light edge; text: a "
       "line under the card. In a tall frame the card is a little taller than wide and the picture fills it with "
       "the face (face_x) in the middle. It glides back to the full frame at the end. Returns {card_clip_id, "
       "blurred_clip_id, edge_clip_id, track_id}.",
       "Words should appear under the speaker with clean space, without a new picture (about 2 s).",
       (GRAPHICS, MOTION, SHORTS), result="the card",
       ranges={"start_ms": MS, "duration_ms": {"minimum": 500, "maximum": 60000},
               "size": {"minimum": 0.4, "maximum": 0.95}, "x": {"minimum": 0, "maximum": 1},
               "y": {"minimum": 0, "maximum": 1}, "blur": {"minimum": 0, "maximum": 30},
               "dim": {"minimum": 0, "maximum": 0.8}, "face_x": {"minimum": 0, "maximum": 1},
               "look": {"choices": LOOK_CHOICES}},
       args={"clip_id": "@v1a", "start_ms": 2000, "duration_ms": 2500, "text": "Removed the long pauses"}),
    _e("band_layout", "layout.band", "Band framing",
       "A wide picture as a band across the frame, from start_ms (-1: the clip's start) for duration_ms (0: to "
       "the clip's end): size x the picture's fitted size, its middle at band_y; around it background blur (its "
       "own copy, enlarged, blurred and darker) or stage (the look's colours with an accent edge); title above "
       "the band, text under it. Returns {band_clip_id, blurred_clip_id, words_clip_id, band}.",
       "A landscape talk becomes a Short without cropping the speaker, or B-roll and quotes need room for words.",
       (SHORTS, GRAPHICS), result="the band",
       ranges={"start_ms": {"minimum": -1, "maximum": 86_400_000}, "duration_ms": MS,
               "background": {"choices": ("blur", "stage")}, "band_y": {"minimum": 0.2, "maximum": 0.8},
               "size": {"minimum": 0.6, "maximum": 1.4}, "look": {"choices": LOOK_CHOICES}},
       setup=[["sequence.settings", {"width": 1080, "height": 1920, "fps": 30}]],
       args={"clip_id": "@v1a", "background": "blur", "title": "Patience", "text": "The key to every door"}),
    _e("stacked_layout", "layout.stacked", "Stacked layout (face on top, content below)",
       "A tall Short from ONE wide recording with a person: the face part of the clip on top (top of the frame's "
       "height, 0.4) and the content part of the SAME clip below (the screen, the slides, the rest of the frame), "
       "both filling their part with nothing stretched, from start_ms (-1: the clip's start) for duration_ms (0: "
       "to the clip's end). face: the face box [x, y, w, h] as shares of the picture; or faces: face samples "
       "[at_ms, x, y, w, h] over time (at_ms on the timeline; from the face map or the reframe's face track) - the "
       "top part follows the face. face_room: how many face heights the top part shows (2.5: head and "
       "shoulders). content: a box [x, y, w, h] (shares of the picture) or auto (the largest side away from the "
       "face and the room the top part shows round it). fit: cover (the content fills its part; the sides of a wide box are cut) or whole (all of the box "
       "shows, its blurred, darker copy fills the rest - for slides and screens that must be read whole). line: a "
       "thin line between the parts (color #RRGGBB, white). Needs a tall frame. On the whole clip the clip itself "
       "becomes the top part (its Transform and Crop are replaced); on a part of it a silent copy does. Never over "
       "a protected part (recitation). One undo. Returns {face_clip_id, content_clip_id, backing_clip_id, "
       "line_clip_id, top, split_y, content, fit, face_keys, face_move, content_move}.",
       "A landscape recording with a webcam corner, a podcast or a talk with slides becomes a vertical Short and "
       "both the face and the screen or slides should stay readable.",
       (SHORTS,), result="the face and content parts",
       ranges={"start_ms": {"minimum": -1, "maximum": 86_400_000}, "duration_ms": MS,
               "top": {"minimum": 0.25, "maximum": 0.6}, "face_room": {"minimum": 1.5, "maximum": 6},
               "fit": {"choices": ("cover", "whole")},
               "content": {"kind": "object",
                           "description": "auto, or a box [x, y, w, h] as shares of the picture"}},
       setup=[["sequence.settings", {"width": 1080, "height": 1920, "fps": 30}]],
       args={"clip_id": "@v1a", "face": [0.72, 0.6, 0.12, 0.22], "content": "auto"}),
    # OWNER_REQUESTS 102 (motion_assets.py): the motion asset library - ready-made icons, lower thirds, callouts,
    # arrows, transitions, infographics, light leaks, particles, scenes, caption styles, sound effects and fonts
    # from free sources with their licences. The "motion_assets" fixture has its own cache and no network.
    _e("motion_assets_search", "motion.assets_search", "Find motion assets",
       "Search Cutroom's library of ready-made motion assets (about 17 000, all free to use on a monetised channel) "
       "by words and category: icon, lower_third, callout, arrow, transition, infographic, accent, light_leak, "
       "particles, scene, caption_style, sfx (soft whooshes, pops, clicks, paper and card sounds) or font. Words "
       "the owner says (family, time, prayer, light, Urdu words too) find their symbols. Brand buttons (YouTube, "
       "Instagram) only with include_brand; tonal sounds only with include_borderline; online true adds Pexels / "
       "Pixabay clips with the owner's own key. Returns {\"hits\": [{id, name, category, source, licence, credit, "
       "format, tags, duration_ms, aspect, colour_slots, text_slots, flags, description, installed}], \"total\", "
       "\"categories\", \"note\"}. Changes nothing.",
       "A plan needs an icon for a spoken key word, a lower third, a callout, a transition, a light leak or a soft "
       "sound effect: pick a ready-made asset instead of designing one.", (GRAPHICS, MOTION), reversible=False,
       result="motion assets", expect="same", fixture="motion_assets",
       ranges={"category": {"choices": ("", "icon", "lower_third", "callout", "arrow", "transition", "infographic",
                                        "accent", "light_leak", "particles", "scene", "caption_style", "sfx",
                                        "font")},
               "aspect": {"choices": ("", "16:9", "9:16", "1:1", "4:5", "wide", "tall", "any")},
               "limit": {"minimum": 1, "maximum": 100}},
       args={"query": "heart", "category": "icon", "limit": 5}),
    _e("motion_asset_fetch", "motion.asset_fetch", "Get a motion asset",
       "Bring one motion asset (an id from motion.assets_search) into Cutroom's cache: downloaded the first time from "
       "its pinned source and checked against its SHA-256, offline after that. Returns {id, path, sha256, size, "
       "cached, name, category, format, licence, credit, source}. The project does not change; place the file "
       "with the usual commands.",
       "A chosen motion asset is needed as a file before it is placed on the timeline.", (GRAPHICS, MOTION),
       reversible=False, result="cached file", expect="same", fixture="motion_assets",
       args={"asset_id": "cutroom:test-star"}),
    # Owner-only (auto_plan.NOT_FOR_MODELS): it reads a file the owner chose and records the licence he names.
    _e("motion_asset_import", "motion.asset_import", "Import a motion asset I downloaded",
       "Add a file the owner downloaded by hand (Lordicon, LottieFiles, Sonniss, Mixkit Free, Zapsplat, Pixabay "
       "sounds, YouTube Audio Library or another site) to the motion asset library: copied into the cache with "
       "where it is from, its licence and its credit word for word (Publishing adds the credit to the description). "
       "Refused: BBC sound effects, Mixkit Restricted clips, a non-commercial licence, files the content filter "
       "keeps out. Returns the new asset like motion.asset_fetch.",
       "The owner downloaded an animated icon, a sound or a clip himself and wants to use it like the library's.",
       reversible=False, result="cached file", expect="same", fixture="motion_assets",
       ranges={"source": {"choices": ("lordicon", "lottiefiles", "sonniss", "mixkit", "zapsplat", "pixabay-sfx",
                                      "youtube-audio-library", "other")},
               "category": {"choices": ("", "icon", "lower_third", "callout", "arrow", "transition", "infographic",
                                        "accent", "light_leak", "particles", "scene", "caption_style", "sfx",
                                        "font")}},
       args={"path": "@motion_import_file", "source": "lordicon", "name": "Hand-made star",
             "url": "https://lordicon.com/icons/system/regular/star"}),
    # Teach a Style (style_teacher.py, OWNER_REQUESTS 101-103): the owner's own words become his named style. The
    # "style_teacher" fixture has its own temporary styles folder (never the owner's data).
    _e("style_teach", "style.teach", "Break down a style description",
       "Read the owner's description of a style (English, Roman Urdu or Urdu; reference_style: a Learn style whose "
       "measurements fill the pace and transitions the words do not give) into its parts - pace, hook, captions, "
       "text and motion graphics, the graphics look (colours, fonts), the footage colour, zooms, transitions, "
       "sound, B-roll, structure, things to avoid - each with its value, how sure Cutroom is and the commands that "
       "make it. Rules read the plain parts; only the rest goes to the local model, as a closed question. Wishes no "
       "command can make are listed as not possible yet. Returns the breakdown and a plain summary; the project "
       "does not change.",
       "The owner explains in his own words how a style should look and wants to see what Cutroom understood.",
       (), reversible=False, result="style breakdown", expect="same",
       fixture="style_teacher",
       args={"description": "clean cards on dark teal, bold condensed type with a red script accent, a change "
                            "every second, text behind the person"}),
    # Owner-only (auto_plan.NOT_FOR_MODELS): it writes the owner's style library.
    _e("style_save", "style.save", "Save a taught style",
       "Save a breakdown from style.teach, with corrections ({part: {setting: value}}, e.g. {\"pace\": "
       "{\"change_ms\": 2000}}), as the owner's named style: a NEW version in the styles folder holding the "
       "breakdown, a playbook the edit brain uses, the motion look (colours, fonts) and the Style DNA numbers; it "
       "also becomes a version of the Learn style of that name, with his words as its notes. Earlier versions stay. "
       "Returns {name, version, playbook, path}; the project does not change.",
       "The owner checked the breakdown of his description and wants to keep it as his own style.",
       (), reversible=False, result="saved style", expect="same",
       fixture="style_teacher",
       args={"name": "My Clean Cards", "breakdown": "@taught_breakdown",
             "corrections": {"pace": {"change_ms": 2000}}}),
]


# The animation library (OWNER_REQUESTS 117; anim_library.py): its presets and modes join
# graphic.insert_motion_overlay's choices here, and motion.anim_presets lists them with their knowledge cards.
def _add_animation_library() -> None:
    import anim_library
    entry = next(item for item in ENTRIES if item["id"] == "graphic.insert_motion_overlay")
    ranges = entry["ranges"]
    ranges["preset"]["choices"] = tuple(dict.fromkeys((*ranges["preset"]["choices"], *anim_library.PRESETS)))
    modes = [mode for preset in anim_library.MODES.values() for mode in preset]
    ranges["mode"]["choices"] = tuple(dict.fromkeys((*ranges["mode"]["choices"], *modes)))
    entry["description"] += (
        " The animation library (glass cards, charts, pointers; motion.anim_presets gives each one's words, value "
        "and when to use it): " + ", ".join(anim_library.PRESETS) + ".")
    ENTRIES.append(_e(
        "anim_presets", "motion.anim_presets", "Find ready animations",
        "List the animation library's ready presets for graphic.insert_motion_overlay (quote_card, stat_card, "
        "compare_bars, bar_chart, line_chart, rating_stars, price_tag, specs_card, callout_pointer, spotlight, "
        "location_pin, quiz_card, pros_cons, news_banner, podcast_speaker, follow_card, serif_keyword, lower_third; "
        "in an Islamic video also hadith_card, prayer_times, geometric_frame) with their knowledge cards: when, "
        "when not, why, where, how (size, place, timing), notes by kind of video, what goes with it and the limits. "
        "words: what the moment needs (price, rating, growth, name, quiz); the best matches first (limit). kind: "
        "the kind of video, to show its own note. Returns {\"presets\": [{preset, what, modes, when, not_when, why, "
        "where, how, by_kind, pairs_with, limits}], \"total\", \"note\"}. Changes nothing.",
        "A plan needs a ready animation for a number, a chart, a price, a quote, a name, a place, a quiz or an "
        "ending, and should pick the right preset and its words instead of designing one.", (GRAPHICS, MOTION),
        reversible=False, result="ready animations", expect="same",
        ranges={"kind": {"choices": ("", "bayan_long", "bayan_short", "family_moment", "motion_explainer",
                                     "recitation", "other")}, "limit": {"minimum": 1, "maximum": 30}},
        args={"words": "price discount", "limit": 3}))


_add_animation_library()

# Signature defaults Auto Edit and the catalog show; reversible / destructive flags come from the entries above.
_INSTALLED = False


def specs() -> list[CommandSpec]:
    from project import Editor
    import quran_captions
    import script_assembly
    import skills
    import vidu_commands
    vidu_commands.attach(Editor)  # Vidu's rule and memory commands are Editor methods too.
    skills.attach(Editor)  # So are the skill.* commands, with Editor.skill_store.
    quran_captions.attach(Editor)  # And quran.captions, with Editor.quran_translation.
    import nasheeds
    nasheeds.attach(Editor)  # And audio.background_nasheed, with the keeper that holds it in step with the talk.
    import craft_steps
    craft_steps.attach(Editor)  # And transition.at_cuts (the jump cuts' short mixes).
    script_assembly.attach(Editor)  # And script.assemble.
    import text_behind
    text_behind.attach(Editor)  # And title.behind_subject (Text Behind the Subject).
    import title_behind_words
    title_behind_words.attach(Editor)  # And title.behind_speaker (decision 67: words and cut-out in one step).
    import motion_templates
    motion_templates.attach(Editor)  # And keyframe.motion_preset / spring / stagger, effect.draw_on (plan v2 B6).
    import forced_aligner
    forced_aligner.attach(Editor)  # And caption.retime_words (the forced aligner).
    import chart_generator
    import counter_generator
    import kinetic_type
    chart_generator.attach(Editor)  # And chart.insert, counter.insert, callout.insert, kinetic.insert (the
    counter_generator.attach(Editor)  # generators: template instances the engine draws).
    kinetic_type.attach(Editor)
    import maps
    maps.attach(Editor)  # And map.insert (animated documentary maps).
    import time_stretch
    time_stretch.attach(Editor)  # And timeline.speed_up_many, clip.conform_rate (time stretch).
    import speakers
    speakers.attach(Editor)  # And speakers.* and multicam.follow_speakers (speaker detection).
    import object_mask
    object_mask.attach(Editor)  # And mask.object (Object Mask).
    import clean_plate
    clean_plate.attach(Editor)  # And clip.remove_object (Remove Object / Clean Plate).
    import speech_enhance
    speech_enhance.attach(Editor)  # And audio.enhance_speech (Enhance speech, plan v2 Phase C C14).
    import vocal_separator
    vocal_separator.attach(Editor)  # And audio.remove_music (Remove Background Music, the owner's decision 60).
    import broll
    import semantic_index
    semantic_index.attach(Editor)  # And media.search_semantic (Find Shots).
    broll.attach(Editor)  # And broll.propose, broll.apply (B-roll proposals).
    import effect_packages
    effect_packages.attach(Editor)  # And effect.install_package / apply_package / link_parameter / bake_expression.
    import chapters
    chapters.attach(Editor)  # And chapters.make, chapters.text (chapters and quotes, Phase E batch D).
    import generate
    generate.attach(Editor)  # And media.generate (Generate B-roll Picture, Phase E wave 3 batch R).
    import caption_emphasis
    import caption_translate
    caption_translate.attach(Editor)  # And captions.translate (caption translation, Phase E wave 2 batch I).
    caption_emphasis.attach(Editor)  # And captions.emphasise (key-word emphasis).
    import caption_styles
    caption_styles.attach(Editor)  # And captions.apply_style, captions.styles (the caption style library).
    import voice_generate
    voice_generate.attach(Editor)  # And audio.generate_voice (Generate Voice-over, Phase E wave 3 batch M).
    import voice_record
    voice_record.attach(Editor)  # And audio.place_recorded_voice (Record Voice-over, the owner's answer R44).
    import dereverb
    import pause_cleanup
    dereverb.attach(Editor)  # And audio.dereverb (Reduce echo, Phase E wave 3 batch Q).
    pause_cleanup.attach(Editor)  # And timeline.remove_pauses, audio.room_tone (room tone).
    import engines
    engines.attach(Editor)  # And engine.render_layer (Remotion / HyperFrames motion graphics, X5).
    import motion_overlay
    motion_overlay.attach(Editor)  # And graphic.insert_motion_overlay (the fast ThorVG overlays, OVERLAY.md 6).
    import reference_match
    reference_match.attach(Editor)  # And graphic.insert_ui_moment (the reusable UI moments, 16 Nov 2026).
    import footage_layouts
    footage_layouts.attach(Editor)  # And the layout.* footage layouts of request 114.
    import motion_assets
    motion_assets.attach(Editor)  # And motion.assets_search / asset_fetch / asset_import (OWNER_REQUESTS 102).
    import anim_library
    anim_library.attach(Editor)  # And motion.anim_presets (the animation library's presets, OWNER_REQUESTS 117).
    import style_teacher
    style_teacher.attach(Editor)  # And style.teach / style.save (Teach a Style).
    result = []
    for entry in ENTRIES:
        function = getattr(Editor, entry["method"])
        original = getattr(function, "__wrapped_command__", function)
        result.append(CommandSpec(
            id=entry["id"], method=entry["method"], title=entry["title"], description=entry["description"],
            use_when=entry["use_when"], params=params_of(original, entry["ranges"]),
            result=entry["result"] or "nothing", reversible=entry["reversible"], destructive=entry["destructive"],
            goals=entry["goals"], example=deepcopy(entry["example"])))
    return result


def install_commands() -> None:
    """Register every project command and wrap the Editor methods (idempotent)."""
    global _INSTALLED
    if _INSTALLED:
        return
    from project import Editor
    command_layer.install(Editor, specs())
    _INSTALLED = True


def full_catalog() -> dict:
    """Project commands plus the menu (UI) commands, with one version hash over both."""
    import hashlib
    import json
    from ui_command_catalog import UI_COMMANDS, describe
    install_commands()
    data = command_layer.catalog()
    data["ui_commands"] = [describe(key) for key in sorted(UI_COMMANDS)]
    payload = json.dumps([data["commands"], data["ui_commands"]], sort_keys=True).encode("utf-8")
    data["version"] = hashlib.sha256(payload).hexdigest()[:16]
    return data


def catalog_markdown(data: dict | None = None) -> str:
    data = data or full_catalog()
    lines = [command_layer.catalog_markdown(data), "", "# Menu commands", "",
             "What the menus do. They change projects through the commands above.", "",
             "| Command | What it does | Use when |", "| --- | --- | --- |"]
    lines += [f"| {item['id']} | {item['description']} | {item['use_when']} |" for item in data["ui_commands"]]
    return "\n".join(lines) + "\n"


def write_catalog(folder) -> bool:
    """Write catalog.json and catalog.md into ``folder`` unless the same version is already there (start-up)."""
    import json
    from pathlib import Path
    folder = Path(folder)
    data = full_catalog()
    target = folder / "catalog.json"
    try:
        if json.loads(target.read_text(encoding="utf-8")).get("version") == data["version"]:
            return False
    except (OSError, ValueError):
        pass
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "catalog.md").write_text(catalog_markdown(data), encoding="utf-8")
    target.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return True


__all__ = ["ENTRIES", "specs", "install_commands", "full_catalog", "catalog_markdown", "write_catalog"]
