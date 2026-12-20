"""The menu commands (UI commands): what each does and when to use it (owner's command layer: every menu item, button
and shortcut is a registered, documented command).

A UI command is a menu action. It may open a dialog to collect values, and then changes the project through the
registered project commands (command_catalog.py), so the one path for every change holds. Keyed by the shortcut
manager's command id; panel toggles are "panel_<key>". The test example of every UI command is to trigger it with
any dialog answered by Cancel and check that nothing crashes (the Self-Test interface pass).
"""

from __future__ import annotations

UI_COMMANDS = {
    # File
    "new_project": ("Start an empty project.", "Beginning a new video."),
    "new_project_with_brand_kit": ("Start a project that follows a Brand Kit: captions, titles and the export "
                                   "watermark use the kit.", "Beginning a video for a channel that has a kit."),
    "open_project": ("Open a saved project file.", "Continuing earlier work."),
    "home": ("Show the Home page: start a landscape, Shorts or square video, or open a recent project.",
             "Starting the day or a new video."),
    "save_project": ("Save the project to its file.", "After changes worth keeping."),
    "save_project_as": ("Save the project under a new name or place.", "Keeping a copy or a new version."),
    "import_media": ("Add video, sound or picture files to the Media Bin.", "New footage, music or images are needed."),
    "import_timeline_otio_xml_fcpxml_edl_auto_editor": (
        "Bring a timeline from another editor into a new sequence: OpenTimelineIO, Final Cut Pro 7 XML, FCPXML, CMX "
        "EDL or auto-editor JSON (AAF with the optional pyaaf2). A report lists what was left out.",
        "An edit made in Premiere, Resolve, Final Cut, Avid or auto-editor should continue in Cutroom."),
    "confirm_held_media_content": ("Confirm that a file held by the content check (borderline score) has no nudity or "
                                   "sexual content, so it can be used.", "An imported file shows \"held\" in the "
                                   "Media Bin and you have looked at it."),
    "export_media_video_or_sound_only_mp3_wav": ("Render the sequence to a video file, or only its sound (MP3, M4A, WAV, FLAC).",
                                                 "The edit is finished or a review copy is needed."),
    "recovery_snapshots": ("Restore an automatic snapshot of earlier work.", "After a crash or a change you want to undo past history."),
    "collect_project": ("Copy the project and every file it uses into one new folder.", "Moving the project to another PC or drive."),
    "add_export_to_render_queue": ("Queue an export to run later.", "Several exports should run one after another."),
    "render_queue": ("See and run queued exports.", "Starting or checking queued exports."),
    "archive_project_zip": ("Pack the project and its files into one .zip.", "Sending or archiving a whole project."),
    "restore_project_archive": ("Unpack a Cutroom .zip into a new folder and open it.", "Opening a project received as an archive."),
    "export_frame_as_png": ("Save the frame at the playhead as a picture.", "A thumbnail or still is needed."),
    "export_frame_as_png_transparent": ("Save the frame with empty areas transparent.", "A title or overlay picture is needed."),
    "export_png_sequence_transparent": ("Save a range as transparent pictures.", "Animated titles for another program."),
    "exit": ("Close Cutroom.", "Work is done."),
    # Edit
    "undo": ("Undo the last change.", "A change was a mistake."),
    "redo": ("Redo the change just undone.", "An undo was a mistake."),
    "split_at_playhead": ("Cut the selected clip at the playhead.", "A clip must be divided."),
    "delete_clip": ("Delete the selected clips, leaving a gap.", "Clips are not wanted and timing after them must stay."),
    "ripple_delete": ("Delete the selected clip and close the gap.", "A clip is not wanted and the rest should move up."),
    "copy_clips": ("Copy the selected clips with their effects.", "Repeating clips elsewhere."),
    "cut_clips": ("Cut the selected clips to paste them elsewhere.", "Moving clips to another place."),
    "paste_clips_at_playhead": ("Paste copied clips at the playhead.", "Placing copied clips."),
    "duplicate_clips": ("Duplicate the selected clips right after them.", "A quick copy in place is needed."),
    "move_clip_earlier": ("Swap the selected clip with the clip before it on its track.",
                          "Two clips should play in the other order."),
    "move_clip_later": ("Swap the selected clip with the clip after it on its track.",
                        "Two clips should play in the other order."),
    "generate_voice_over": ("$ Narration read from your script by a Gemini voice, placed on a Voice-over track at "
                            "the playhead (one undo). It shows the cost first; Paid or Mixed videos only; never "
                            "Quran recitation or anyone's voice.",
                            "A documentary or a Short needs a narration line or a scratch voice."),
    "record_voice_over": ("Record your own voice from a microphone (count 3, 2, 1, a level meter, Stop), placed on a "
                          "Voice-over track at the playhead (one undo). Free; nothing leaves this PC. It asks first "
                          "before it plays over recitation.",
                          "You want to narrate a part, or record a scratch voice, in your own voice."),
    # Sequence
    "sequence_settings": ("Frame size, frame rate and name of the sequence.", "The output format must change."),
    "analyze_audio_levels": ("Measure loudness and peaks of the sequence.", "Checking whether the sound is too loud or quiet."),
    "normalize_loudness": ("Set the sequence to a loudness target (-14 / -16 / -23 LUFS).", "Before publishing."),
    "audio_ducking": ("Lower one track (music) while another (speech) plays.", "Music covers the voice."),
    "export_captions_as_srt": ("Write the captions as an SRT file.", "A platform needs separate subtitles."),
    "export_captions_as_webvtt": ("Write the captions as a WebVTT file.", "A web player needs subtitles."),
    "export_captions_as_ass_styled_subtitles": ("Write styled subtitles (ASS).", "Styled subtitles for another player or editor."),
    "export_edl_cmx_3600": ("Write an EDL of the edit.", "Another editor or colourist needs the cut list."),
    "export_opentimelineio_otio": ("Write the edit as OpenTimelineIO.", "Moving the edit to another application."),
    "export_xml_for_premiere_resolve_fcp_7_xml": ("Write FCP 7 XML for Premiere or Resolve.", "Finishing in Premiere or Resolve."),
    "export_audio_stems_wav_per_track": ("One WAV per audio track.", "A sound mixer needs separate tracks."),
    "audio_mixer": ("Faders, pan, mute, solo and buses per track.", "Balancing tracks."),
    "import_captions_from_sidecar": ("Attach SRT / VTT / ASS captions as markers or transcript.", "Captions exist as a file."),
    "transcribe_media_offline_whisper": ("Turn speech into text on this PC, with word timings.", "Captions, search or cuts need a transcript."),
    "clear_preview_cache": ("Delete cached preview renders.", "Freeing disk space or forcing fresh previews."),
    "save_selection_as_library_template": ("Save the selected title or layer group as a library template with its "
                                           "parameters declared from its layers (text, colours, fonts, pictures, "
                                           "duration), for the Templates panel, Auto Edit and Template Studio.",
                                           "A title you made should be reusable with other words and colours."),
    "clear_unused_person_masks": ("Remove the person masks (Isolate Subject) that no clip of the open project uses; "
                                  "masks older than a week go by themselves when a project closes.",
                                  "Freeing disk space after many Isolate Subject runs."),
    # Plan v2 B6 (section 6.5 rows 3-4, 6, 13): motion presets, springs, Draw On and static logo removal.
    "draw_on_reveal_over_time": ("Make the selected title, shape, line or clip draw itself in over time: choose the "
                                 "direction, the length and the easing; a Draw On effect with keyframes is added.",
                                 "A line, arrow, route, shape or title should draw itself in."),
    "motion_preset_enter_exit_move_back_out": ("Animate one value of the selected clip's effect with a named easing "
                                               "(Enter, Exit, Move, Back-out): from a start value to an end value "
                                               "from the playhead, for the preset's own length.",
                                               "A title or layer should appear, leave or move naturally."),
    "spring_motion": ("Animate one value of the selected clip's effect like a spring (stiffness, damping, mass): a pop "
                      "or bounce that settles, one key per frame from the playhead.",
                      "A logo should pop in, a counter should snap to its value."),
    "remove_static_logo": ("Add a Remove Static Logo effect to the selected clip over a rectangle you give (fractions "
                           "of the frame): the area is filled from the pixels around it.",
                           "A still station logo or watermark should disappear from footage."),
    # Plan v2 B6 (section 6.5 rows 11-12): motion personalities, cue on word and still cut-outs.
    "motion_personality": ("Make the selected titles and graphics move in one style: Calm, Energetic, Documentary, "
                           "Playful, Premium or Corporate (their curves, pace and the delay between them).",
                           "A video's titles should all move in the same mood."),
    "cue_on_word": ("Start the selected title or callout at the moment a word is spoken (the transcript's word "
                    "times), the next time after the playhead.",
                    "A title should appear exactly when the speaker names its subject."),
    "cut_out_picture_subject_transparent_png": ("Cut the selected picture's person (or its main object when there "
                                                "is no person or no person model) out as a transparent PNG, made "
                                                "once and added to the Media Bin.",
                                                "A photo's subject should stand on its own over another picture."),
    "create_preview_proxies_heavy_video": ("Make light copies of heavy video for smooth editing.", "4K or HDR footage plays slowly."),
    "zoom_to_fit_sequence": ("Fit the whole sequence in the timeline view.", "Seeing the whole edit."),
    "create_visual_layer_group": ("Group picture layers under a parent.", "Several layers should move together."),
    "set_visual_layer_parent": ("Attach a layer to a parent layer.", "One layer should follow another."),
    "ungroup_keep_local_animation": ("Dissolve a group, keeping each layer's animation.", "A group should become separate layers."),
    "raise_target_track_layer": ("Move the target track up in the layer order.", "A layer should be above another."),
    "lower_target_track_layer": ("Move the target track down in the layer order.", "A layer should be below another."),
    "mark_timeline_in": ("Mark the In point of a timeline range at the playhead.", "Selecting a range to play, export or cut."),
    "mark_timeline_out": ("Mark the Out point of a timeline range at the playhead.", "Selecting a range to play, export or cut."),
    "clear_timeline_range": ("Remove the timeline In and Out.", "The range is no longer needed."),
    "lift_timeline_range_leave_gap": ("Remove the marked range, leaving a gap.", "A section goes but later timing stays."),
    "extract_timeline_range_close_gap": ("Remove the marked range and close the gap.", "A section goes and the rest moves up."),
    "render_selected_range": ("Render and play the marked range smoothly.", "A heavy part should play perfectly."),
    "ripple_trim_start_to_playhead": ("Remove from the cut before the playhead to the playhead on every unlocked "
                                      "track; everything after moves left (Q).",
                                      "Cutting a bad start or a pause before the playhead in a talk."),
    "ripple_trim_end_to_playhead": ("Remove from the playhead to the next cut on every unlocked track; everything "
                                    "after moves left (W).", "Cutting the rest of a take after the playhead."),
    "cut_all_tracks_at_playhead": ("Cut every clip under the playhead on the unlocked, visible tracks (Ctrl+Shift+K).",
                                   "Cutting picture, sound and music at one moment."),
    "close_gap": ("Close the gap clicked on the timeline (or the target track's gap at the playhead); the clips "
                  "after it move left.", "An empty space is left after deleting a clip."),
    "close_all_gaps": ("Remove every stretch where all tracks are empty, in one step.",
                       "Tidying a rough cut full of holes."),
    "add_marker_at_playhead": ("Add a numbered marker at the playhead at once (M); double-click it in the ruler to "
                               "edit it.", "Marking moments while watching."),
    "go_to_next_marker": ("Move the playhead to the next marker (Shift+M).", "Stepping through marked moments."),
    "go_to_previous_marker": ("Move the playhead to the previous marker (Ctrl+Shift+M).",
                              "Going back to a marked moment."),
    "go_to_timeline_in": ("Move the playhead to the timeline In (Shift+I).", "Checking where a marked range starts."),
    "go_to_timeline_out": ("Move the playhead to the timeline Out (Shift+O).", "Checking where a marked range ends."),
    "loop_timeline_in_to_out": ("Playing repeats the part between In and Out (on / off).",
                                "Watching one moment again and again while fixing it."),
    # Premiere's layout (owner, 1 Dec 2026): what the timeline's and the monitor's old button rows did.
    "render_preview": ("Render the sequence to a cached file for perfectly smooth playback of heavy effects (live "
                       "play works without it).", "Heavy effects stutter while the timeline plays."),
    "type_timeline_in_and_out": ("Type the timeline's In and Out as timecode in a small window.",
                                 "The range must start or end at an exact time."),
    "snap_in_timeline": ("Snapping on or off (S): clips, the playhead and markers pull to each other when dragged "
                         "close.", "A clip must go to an exact place that snapping keeps pulling away from."),
    "add_video_track": ("Add an empty video track to the sequence.", "Another layer of pictures or titles is needed."),
    "add_audio_track": ("Add an empty audio track to the sequence.", "Another layer of sound is needed."),
    # Picture and Motion
    "clip_properties": ("Show the Picture and Motion panel for the selected clip.", "Changing a clip's effects or values."),
    "scopes": ("Show the Scopes panel (histogram, waveform, vectorscope, parade).", "Judging exposure and colour."),
    "asset_library": ("Presets, templates and imported looks and pictures.", "Reusing saved assets."),
    "replace_fonts": ("Swap a missing or unwanted font on every title.", "A font is missing or should change everywhere."),
    "blend_mode": ("How the selected layer mixes with layers beneath.", "Overlays, light leaks, textures."),
    "add_text_lower_third": ("Add a title or lower third.", "Words should appear on screen."),
    "add_rectangle": ("Add a rectangle shape.", "A box behind text or a graphic element is needed."),
    "add_bezier_path": ("Add a drawn path shape.", "A custom shape or line is needed."),
    "add_ellipse": ("Add an ellipse shape.", "A circle or highlight is needed."),
    "add_noise_texture_background": ("Add a generated texture background.", "A moving or textured background is needed."),
    "add_particles_snow_sparkles": ("Add falling particles (snow, sparkles).", "A decorative motion layer is needed."),
    "chart": ("Paste numbers or open a CSV (labels and values, up to 12) and insert a bar, line or pie chart at the "
              "playhead as a template instance (one undo): the bars grow, the line draws on, the slices sweep; its "
              "title, unit, labels and value texts stay editable in Picture and Motion > Template, and the dialog "
              "reopens a selected chart to change its numbers.",
              "Numbers in the talk should be shown as a chart."),
    "counter": ("Insert an animated number counting from one value to another (thousands separators, a prefix such "
                "as $, a suffix such as %, Urdu or Eastern Arabic digits, easing) at the playhead as a template "
                "instance (one undo).", "A number should count up or down on screen."),
    "callout": ("Insert a circle, box or arrow with a label pointing at a place on the picture (x, y, size in "
                "pixels), fading in, at the playhead as a template instance (one undo).",
                "Attention should go to one place on the picture with a few words."),
    "kinetic_type": ("Insert the words of a text - or of the selected caption - appearing one by one or line by "
                     "line with a motion (pop, slide, typewriter, drop), timed to the spoken words when the caption "
                     "has their times, else evenly; the timing list is shown first (one undo).",
                     "A title or a spoken line should come in word by word, as in Shorts and reels."),
    "map": ("Insert an animated documentary map at the playhead as a template instance (one undo): a region, "
            "highlighted countries, pins with Urdu, Arabic or English labels, routes that draw themselves and a "
            "camera that moves in; the pins are shown as a table first, and the dialog reopens a selected map to "
            "change its places. Pins are named points only: people are never drawn; holy places only as named pins.",
            "A journey or a historical place in a Bayan or documentary should be shown on a map."),
    # X5 / R20 (engines_dialog.py, engines.py): the owner's own install of Remotion or HyperFrames.
    "insert_motion_graphics_remotion_hyperframes": (
        "Choose a Remotion or HyperFrames composition (installed by you), type its words (Urdu runs right to left) "
        "and Render: a worker renders it with a see-through background (progress, Cancel), and it goes on a new top "
        "video track at the playhead (one undo, engine.render_layer). Change... sets the engine folder. For Urdu "
        "words HyperFrames shows Nastaliq letters.",
        "A Bayan or a Short needs a professional animated lower third, title or name card."),
    "isolate_subject_blur_remove_background": ("Find the person and blur, dim or remove the background.",
                                               "The speaker should stand out or get a new background."),
    "put_behind_the_speaker": ("Put the selected title behind the person: the speaker's clip is copied above the "
                               "title with its person mask and the background removed (one undo); the status bar "
                               "says how much of the title the person covers. Without the person model it says so "
                               "and changes nothing.",
                               "Big words or a title should sit behind the speaker, as in Shorts and reels."),
    "mask_an_object": ("Click an object (or drag a box around it) on the Program monitor at the playhead: it is "
                       "masked and followed through the clip without a model, then blurred, recoloured or kept with "
                       "what is around it changed (one undo). The status bar says where the object was lost.",
                       "A face, a number plate or a logo should be blurred, or one object recoloured or cut out."),
    "add_a_point_to_the_object_mask": ("Click the object again at the playhead where its mask was lost: the mask "
                                       "starts again from there on (one undo).",
                                       "The status bar said the object was lost at a time."),
    "remove_masked_object": ("Remove the selected clip's masked object (Mask an Object first): each frame is "
                             "filled from other frames where the object is not, a moving camera lined up first; "
                             "what no frame shows is smoothed in. A new file is rendered in the background "
                             "(progress, Cancel) and the clip switches to it (one undo); a picture clip asks for a "
                             "box. The status bar says how much had to be invented.",
                             "A logo, a sign, a passer-by or a microphone should disappear from a shot."),
    # Phase E wave 3 batch R (generate_dialog.py): paid, so its description starts with "$".
    "generate_b_roll_picture": ("$ Describe a calm shot (sky, sea, desert, pattern, texture, map): the generation "
                                "gate says what it understood or why it refuses, and the price before anything "
                                "is sent. Gemini makes a cheap draft (or a final); it goes into the asset library "
                                "as \"Generated\" and onto the timeline at the playhead (one undo). Make It Final "
                                "renders a selected draft at full quality. Paid or Mixed videos only.",
                                "A Bayan or documentary needs B-roll the library and free stock do not have."),
    "keyframe_shape_path_at_playhead": ("Key the path shape at the playhead.", "A shape should change over time."),
    "clear_shape_path_keyframes": ("Remove a path's shape keys.", "A shape animation should stop."),
    "add_adjustment_layer": ("Add a layer whose effects change everything beneath.", "One look for many clips."),
    "track_matte": ("Use the track above as a matte.", "Picture inside text or a shape."),
    "match_colour_to_reference_clip": ("Make a clip's colour match another clip.", "Two cameras look different."),
    "auto_white_balance_grey_world": ("Correct a colour cast automatically.", "Footage looks too warm or too cold."),
    "nest_selected_layers": ("Turn selected layers into one composition clip.", "A complex arrangement should act as one clip."),
    "open_selected_composition": ("Edit the inside of a composition.", "Changing a nested composition."),
    "sequence_motion_blur": ("Motion blur for animated layers.", "Fast moves look stroboscopic."),
    "fit_to_canvas": ("Scale the clip to fit inside the frame.", "A picture is cut off."),
    "fill_canvas": ("Scale the clip to fill the frame.", "Black bars should go."),
    "reset_transform": ("Reset position, scale and rotation.", "Starting the framing over."),
    "save_selected_graphic_as_title_preset": ("Save the selected title's look as a preset.", "Reusing a title style."),
    "save_selected_effect_as_preset": ("Save the selected effect (values and animation) as a preset.", "Reusing a look or move."),
    "install_effect_package": ("Install a .cutroomfx effect package (data only, checked first); its effects show "
                               "under Effects & Presets > Packages.", "Someone shared an effect package file."),
    "save_as_effect_package": ("Save the selected clip's effects as a .cutroomfx package; ticked values become "
                               "named controls.", "A look made of several effects should be reused or shared."),
    "link_or_expression_for_value": ("Make the value chosen in Effect Controls follow another value, a clip's sound "
                                     "or a small formula; it is baked into keyframes.",
                                     "A title should pulse with the music or move with another layer."),
    "re_bake_links_and_expressions": ("Bake the selected clip's links and expressions into keyframes again.",
                                      "A linked value, the sound or the clip's length changed."),
    "apply_title_preset": ("Apply a saved title style.", "Matching titles quickly."),
    "apply_effect_preset": ("Apply a saved effect preset to the clip.", "Reusing a saved look or move."),
    "manage_presets": ("Rename and delete presets.", "Tidying the preset library."),
    "insert_starter_motion_title": ("Insert a ready-made animated title.", "A quick animated title is needed."),
    "save_selection_as_motion_title_template": ("Save the selected layers as a motion title template.", "Reusing an animated title."),
    "insert_motion_title_template": ("Insert a saved motion title template.", "Reusing a saved animated title."),
    "create_transition_template": ("Save a transition (style, length, curve) as a template.", "Reusing a transition."),
    "apply_transition_template": ("Apply a saved transition template to the clip.", "Reusing a saved transition."),
    "save_text_as_caption_template": ("Save the selected caption's look as a caption template.", "Reusing a caption style."),
    "create_editable_captions_from_sidecar": ("Turn an SRT / VTT / ASS file into caption clips.", "Captions exist as a file."),
    "restyle_all_captions_from_selected": ("Give every caption the selected caption's look.", "All captions should match."),
    # Auto Edit (menu entries switched off until the AI worker replaces them)
    "protected_source_ranges": ("Ranges of a source Auto Edit must never cut.", "Protecting recitation, quotes or key moments."),
    "analyze_selected_source_activity": ("Find speech and scene changes in the selected source.", "Preparing an automatic edit."),
    "draft_a_short_from_selected_source": ("Draft a Short from the most active part of a source.", "A quick Short from a long video."),
    # Editing Tools
    "slip_selected": ("Show an earlier or later part of the source in the same place.", "The right content is a bit off."),
    "roll_to_playhead": ("Move the cut between two clips to the playhead.", "A cut point should move."),
    "slide_selected": ("Move a clip between its neighbours.", "A shot should move without gaps."),
    "ripple_trim_to_in_out": ("Trim the clip to In / Out and close the gap.", "Trimming without leaving a gap."),
    "add_marker": ("Add a marker at the playhead with its name, colour, length (a point or a range) and comment.",
                   "Remembering a moment, a chapter or a stretch of time."),
    "manage_markers": ("List markers with their colour and length; go to, edit or delete one.",
                       "Tidying markers or jumping to one."),
    "rename_clip": ("Name the selected clip on the timeline.", "Making the timeline readable."),
    "add_transition_at_cut": ("Add a transition at the cut near the playhead.", "A cut is too abrupt."),
    "clip_speed": ("Constant speed of the selected clip (25-400 %).", "Slow motion or speeding up."),
    "speed_ramp_stepped": ("Speed changing in steps inside one clip.", "A gradual speed change."),
    "smooth_speed_ramp_render_new_media": ("A smooth speed ramp rendered as new media.", "A smooth speed change."),
    "enable_disable_clip": ("Switch the selected clips off or on without deleting them.", "Hiding clips temporarily."),
    "multicam_cut_to_angle_at_playhead": ("Switch to another camera angle at the playhead.", "Editing a multicam recording."),
    "multicam_show_angles_at_playhead": ("Show every angle at the playhead side by side.", "Choosing the best angle."),
    "detect_speakers": ("Find who speaks when in the selected clip's recording (Speaker 1, Speaker 2 ...; how many: "
                        "automatic, 2, 3 or 4) and keep the turns with the media: the Transcript panel shows a "
                        "paragraph per turn, and its Rename speaker button names them.",
                        "A podcast, an interview or a discussion has two or more voices."),
    "show_speakers_on_captions": ("Show who speaks on the captions: the speaker's name before the words, a colour for "
                                  "each speaker, or plain again.", "Viewers should see who says what."),
    "multicam_follow_speakers": ("Cut a multicam edit to each speaker's camera angle at their turns, with a wide shot "
                                 "when two speak at once and a shortest shot.",
                                 "A podcast or interview filmed with a camera for each person."),
    "nudge_clip_left_one_frame": ("Move the selected clips one frame earlier.", "Fine sync adjustments."),
    "nudge_clip_right_one_frame": ("Move the selected clips one frame later.", "Fine sync adjustments."),
    "sync_clip_to_reference_by_sound": ("Line up a clip with a reference by matching their sound.", "Camera and recorder sound."),
    "sync_clip_to_reference_by_timecode": ("Line up a clip with a reference by timecode.", "Cameras with matching timecode."),
    "find_pauses_in_selected_clip": ("List long pauses and remove the ones you tick.", "Tightening a talk."),
    "cut_black_and_speed_up_frozen_parts": ("Find the selected video clip's black stretches and frozen picture "
                                            "without a model; cut the black and play the frozen parts faster, "
                                            "in one undo.", "A screen recording or tutorial with dead time."),
    "speed_up_quiet_parts": ("Find the pauses of the selected talk clip and play the ones you tick faster (2-4x) "
                             "instead of cutting them; the speech stays untouched and one undo restores them.",
                             "A tutorial or screen recording whose quiet parts should go by quickly, not vanish."),
    "clean_up_speech_fillers_repeats_noise": ("List fillers, restarts and coughs for removal.", "Cleaning up a talk."),
    "create_editable_captions_from_transcript": ("Turn the transcript into caption clips.", "Captions from a transcript."),
    "auto_captions_transcribe_word_highlighted_captions": ("Transcribe and add word-highlighted captions in one step.",
                                                           "Captions for a Short or a talk."),
    "quran_verse_captions": ("Find the Quran verses recited in the selected clip and show each with its verified "
                             "Arabic text, its reference and the Kanzul Iman line; uncertain ones become markers to "
                             "check, you can correct a match, and every recited range is protected (one undo).",
                             "A Bayan or a recitation quotes the Quran."),
    "re_time_caption_words": ("Give the selected captions' words (or the Captions panel's open caption) their exact "
                              "spoken times, measured from the recording under them - its transcript and its sound, "
                              "and the optional alignment model when it is installed - so the spoken-word highlight "
                              "follows each word; one undo. The Captions panel's Re-time Words and Import Script... "
                              "use the same measurement.",
                              "A caption's text was corrected, or captions came from a script or a file without "
                              "word times."),
    "reframe_for_vertical_shorts_fill_the_frame_follow_the_subject": ("Make the sequence vertical and follow the speaker.",
                                                                      "Turning a landscape talk into a Short."),
    "stabilize_clip_render_new_media": ("Steady shaky footage (renders new media).", "Handheld shots shake."),
    "reverse_clip_render_new_media": ("Play the clip backwards (renders new media).", "A rewind effect."),
    "cut_by_transcript": ("Tick spoken lines to remove them.", "Editing a talk by its words."),
    "insert_source_at_playhead": ("Insert the source's In / Out at the playhead.", "Adding material between clips."),
    "freeze_frame_at_playhead": ("Hold the frame at the playhead for 2 seconds.", "Pausing on a moment."),
    "separate_audio_from_video_unlink": ("Give the clip's sound its own clip on an audio track.", "J / L cuts or replacing sound."),
    "join_audio_and_video_again_link": ("Re-join separated picture and sound.", "They should move together again."),
    "add_volume_key_at_playhead": ("Add a volume key on the clip at the playhead.", "Changing level inside a clip."),
    "clear_volume_keys": ("Remove the clip's volume keys.", "Resetting a clip's level automation."),
    "overwrite_source_at_playhead": ("Place the source's In / Out over the timeline at the playhead.", "Replacing part of the edit."),
    "audio_cleanup": ("Noise reduction, rumble filter, gate, EQ, compressor, limiter.", "A voice sounds noisy or uneven."),
    "reduce_echo_de_reverb": ("Reduce the room's echo in the selected clip's sound (the Sound panel's Reduce Echo...): "
                              "choose light, medium or strong; a cleaner copy of the sound is rendered in the "
                              "background and the clip plays it, in one undo. A recitation changes only when you "
                              "tick it.", "A Bayan or talk recorded in a mosque or a big hall sounds hollow."),
    "remove_background_music": ("Remove the background music under the voice of the ticked clips with an AI model "
                                "on this PC (UVR-MDX-NET-Voc_FT): the voice is kept in a new sound file and the "
                                "clips play it, in one undo. Find the Clips with Music ticks the clips of an Islamic "
                                "video with music under the speech. Protected Quran recitation keeps its recorded "
                                "sound.", "An old talk or Bayan has music under the speech."),
    "play_pause": ("Play or pause the sequence.", "Watching the edit."),
    "selection_tool": ("Select, move and trim clips.", "Normal editing."),
    "razor_tool": ("Click a clip to cut it there.", "Cutting many clips quickly."),
    "type_tool": ("Click the picture in the monitor and type a title there (T).", "A quick title on the picture."),
    "track_select_tool": ("Click to select a clip and every clip after it on its track (A); Shift+click for every "
                          "track.", "Moving the rest of a sequence along."),
    "ripple_edit_tool": ("Drag a clip's edge and the clips after it follow (B).", "Trimming without leaving gaps."),
    "rolling_edit_tool": ("Drag the cut between two clips to move it; the total length stays the same (N).",
                          "Moving a cut a little earlier or later."),
    "hand_tool": ("Drag to move the timeline view (H).", "Looking at another part of a long sequence."),
    "zoom_tool": ("Click to zoom in where you click; Alt+click zooms out (Z).", "Looking closely at a few frames."),
    "shuttle_backward": ("Play backwards (press again for faster).", "Searching backwards."),
    "pause_playback": ("Pause playback.", "Stopping to look."),
    "play_forward": ("Play forwards (press again for faster).", "Searching forwards."),
    # Learn
    "learn_style_from_many_references": ("Learn one style from 10-15 reference videos (up to 25), with pictures for "
                                         "the look and written instructions if you like; each file is measured on "
                                         "this PC and the report says what each one showed.",
                                         "Teaching Cutroom a style from several videos you like."),
    "read_style_notes_with_ai": ("Let an AI turn a style's written notes into Style DNA settings to check and save; "
                                 "it follows the video's Local / Paid / Mixed choice and sends only the notes.",
                                 "You wrote how you like a style and want the settings filled from it."),
    "export_style_package": ("Save a style as one .cutroomstyle file: versions, Style DNA, notes, reference "
                             "measurements and only the fonts whose licence allows sharing (never the videos).",
                             "Sharing a style or moving it to another PC."),
    "import_style_package": ("Add a style from a .cutroomstyle file as a new style; missing fonts are named with an "
                             "alternative.", "Someone sent you a style."),
    "fonts_and_their_licences": ("List every installed font and what its licence allows; a font not known to allow "
                                 "embedding and sharing carries a warning.",
                                 "Choosing a font you may share, or checking a style's fonts."),
    "learn_style_from_reference_video": ("Measure the cut rhythm of a finished video.", "Editing like a reference video."),
    "learn_style_from_this_timeline": ("Measure your own edit's rhythm and tools.", "Saving your style."),
    "learn_creator_style_from_folder_of_videos": ("Measure every video of one creator and combine them.", "Learning a creator's style."),
    "teach_a_style": ("Describe a style in your own words (English, Roman Urdu or Urdu); Cutroom shows each part it "
                      "understood and the tool that does it, you correct any line and save it as your own style.",
                      "You can say how the edit should look, with or without a reference video."),
    "edit_style_notes_and_rules": ("Write your own rules for a style.", "Telling Auto Edit how you like it."),
    "compare_timeline_to_style": ("Compare the open timeline with a style.", "Checking an edit against a style."),
    "export_style_as_skill": ("Turn a style into a skill Auto Edit's planner follows (Skills panel).",
                              "Making Auto Edit edit in a learned style."),
    "save_my_last_edit_as_a_skill": ("Turn your own recent edit of this project into a skill you check before Save.",
                                     "Teaching Auto Edit to edit the way you just did."),
    "compare_skill_and_team_results_a_b": ("Choose between the skill-on / off and single / team results, side by side.",
                                           "Deciding whether the skills and the team make better edits."),
    "style_profiles_and_decision_log": ("Style versions and the decision log.", "Rolling back a style or reading what was learned."),
    # Window (workspaces and panels)
    "editing_workspace": ("Arrange the panels for editing.", "Cutting the edit."),
    "color_workspace": ("Arrange the panels for colour work.", "Correcting colour."),
    "effects_workspace": ("Arrange the panels for effects.", "Adding effects."),
    "audio_workspace": ("Arrange the panels for sound.", "Working on sound."),
    "graphics_workspace": ("Arrange the panels for titles and graphics.", "Making titles."),
    "captions_workspace": ("Arrange the panels for captions.", "Working on captions."),
    "auto_edit_workspace": ("Arrange the panels for Auto Edit.", "Letting Auto Edit work."),
    "learn_workspace": ("Arrange the panels for Learn.", "Learning a style."),
    "reset_this_workspace": ("Bring back the designed arrangement of this workspace.", "The panels got messy."),
    "reset_all_workspaces": ("Bring back the designed arrangement of every workspace.", "Starting the layouts over."),
    "panel_project": ("Show or hide the Media Bin panel.", "Showing or hiding the Media Bin."),
    "panel_inspector": ("Show or hide the Picture and Motion panel.", "Showing or hiding clip properties."),
    "panel_captions": ("Show or hide the Captions panel (every caption with its times, edited in place).",
                       "Checking or correcting captions line by line."),
    "panel_text": ("Show or hide the Text panel (a title's words, font, fill, stroke, background, shadow, position).",
                   "Styling a title."),
    "panel_transcript": ("Show or hide the Transcript panel (the talk's words: click to go there, select and Delete "
                         "to cut).", "Cutting a long talk by its words."),
    "panel_sound": ("Show or hide the Sound panel (the kind of sound, loudness, repair, presets, ducking).",
                    "Making a voice clear or music sit under it."),
    "panel_meters": ("Show or hide the audio meters (left, right, loudness while playing).",
                     "Checking that the sound is not too loud or too quiet."),
    "panel_properties": ("Show or hide the Properties panel (the selected clips' timing, picture, sound and text).",
                         "Changing a clip's start, length, size, loudness or words."),
    "panel_history": ("Show or hide the History panel.", "Going back to an earlier step."),
    "panel_templates": ("Show or hide the Templates panel (saved titles, transitions, effect presets, starters).",
                        "Reusing a look you saved."),
    "panel_recipes": ("Show or hide the Recipes panel (saved chains of changes).", "Repeating the same steps."),
    "panel_skills": ("Show or hide the Skills panel (Vidu's skills: on / off, install, export, remove).",
                     "Choosing what kinds of video Vidu knows."),
    "panel_vidu": ("Show or hide the Vidu panel: the chat, Inbox (what Vidu noticed), Rules, Memory, Improving and Why.",
                   "Checking, approving or correcting what Vidu learned, or why it did what it did."),
    "complete_edit": ("Open Vidu (Vidu and Complete Edit are one): type what to make - the video, style, length, "
                      "where it goes - and Vidu transcribes, looks, plans with the AI you chose in the chat, checks "
                      "and applies the whole edit after a recovery checkpoint (one undo); ask for changes the same "
                      "way. The mistakes you point out are kept as guidelines it never repeats.",
                      "The whole edit, in your own words."),
    "resume_complete_edit": ("Continue a Complete Edit that a crash or a close left unfinished: it says which stages "
                             "are done (the talk's pauses, the transcript, the plan, the check, the edit) and runs "
                             "the rest, skipping what is unchanged; the edit still saves a recovery checkpoint and "
                             "is one undo. Discard removes the unfinished job.",
                             "Cutroom closed or crashed in the middle of a Complete Edit."),
    "remember_this": ("Tell Vidu something to remember: a name's spelling, a person and title, a term, a dislike.",
                      "The same correction should never be needed twice."),
    "plan_an_edit_with_ai": ("Choose a goal; a language model plans the open sequence as Cutroom commands, checked on "
                             "a copy, and Auto Edit applies what it is sure of after a recovery checkpoint (one "
                             "undo; a Daily Short becomes a new sequence).", "An edit should be done for you."),
    "clean_a_talk_with_rules_no_model": ("Find the pauses of the talk clips and cut them, without a model, after a "
                                         "recovery checkpoint (one undo).", "No model is installed or a quick "
                                         "clean-up is enough."),
    "find_shorts": ("Find the Shorts inside the long video: passages of 20-60 s on one topic, in whole sentences, "
                    "that never cut a protected part or a quotation, scored by heat (loudness, speech rate, picture "
                    "changes); Rank with AI uses this video's AI mode. Each ticked one becomes a new vertical "
                    "sequence (one undo each); the main edit stays as it is.",
                    "Shorts or Reels are wanted from a long talk, Bayan or podcast."),
    "find_shots": ("Search the Media Bin and the asset library for shots by what they show (with the picture model) "
                   "or by names, folders, tags and spoken words (without it), ranked with a score; Index Pictures "
                   "looks at every shot once in the background.", "A shot of something is needed from the footage."),
    "propose_b_roll": ("Offer B-roll for the selected talk clip: a picture for its key words from the Media Bin or "
                       "the asset library, few and only clear matches, never over recitation, sound off. Tick the "
                       "ones you want and Place them on a B-roll track (one undo); each insert is recorded.",
                       "A talk needs pictures of what is being said."),
    # Phase E wave 1, batch D (chapters.py).
    "make_chapters": ("Make the chapters of a long talk from its transcript (topic changes, no model; each "
                      "recognised Quran recitation its own chapter named by sura and verse), by YouTube's rules. "
                      "You see the \"0:00 Title\" lines first; Make puts them on the timeline as blue markers (one "
                      "undo) to rename or move. Publishing turns the markers into the description's chapters.",
                      "A long talk or Bayan needs chapters for YouTube."),
    "assemble_from_script": ("Paste or open a script; every recording with a transcript (or the selected ones) is "
                             "searched for each line, the takes are ranked - match, no filler or restart, steady "
                             "level, no clipping, a prompt start - with a reason each, and Assemble places the "
                             "chosen take of every line on the timeline, one after another from its original "
                             "recording, as one undo step; change a take and Assemble again to replace them. A "
                             "line nobody said is reported, never invented.",
                             "A talk or voice-over was recorded in several takes against a script and the best take "
                             "of each line should become the edit."),
    "what_changed_and_why": ("List what the latest AI edit changed, with each proposal's reason and how sure Auto Edit "
                             "was, in a window that blocks nothing.", "Checking what Auto Edit just did and why."),
    # Plan v2 Phase C "Review player" (review_player.py).
    "review_cuts_fast": ("Play the edit cut after cut at full speed straight from the source files (nothing is "
                         "rendered; effects, titles and colour are not shown), with the reason of the AI step at "
                         "each cut; Left / Right jump between cuts, Enter puts the timeline's playhead on the cut.",
                         "Hearing every cut of an Auto Edit plan seconds after it was applied."),
    # Plan v2 B5 (section 6.4 row 3): the changes overlay.
    "show_ai_changes_on_timeline": ("Show or hide Auto Edit's changes overlay on the timeline: what the latest AI edit "
                                    "added, removed or changed, each with the reason of its plan step, the checks' "
                                    "open notes pinned to their times, and a small list that seeks on click. It "
                                    "clears at your next edit or with Clear.",
                                    "Reviewing an AI edit in minutes, right on the timeline."),
    "restore_ai_checkpoint": ("Bring the whole project back to a checkpoint Auto Edit saved before one of its edits "
                              "(every sequence and the Media Bin); one undo step.", "An AI edit should be taken back "
                              "after other edits or a restart, when Undo no longer reaches it."),
    "set_up_local_ai": ("Check this PC and install a model that plans Auto Edit offline (llama.cpp and Qwen3), in one "
                        "click.", "Auto Edit should work without the internet or a paid key."),
    "edit_videos_overnight": ("Give Vidu several videos with the words for each; it edits them one after another "
                              "the way the chat does, saves and exports each, and writes REPORT.md in the output "
                              "folder.", "Several recordings should be edited overnight without you."),
    "just_edit_drop_videos": ("The start screen: drop videos (or choose them), with an optional wish; each is edited "
                              "completely, saved and exported into Videos\\Cutroom Out; play, open, mark or redo "
                              "each one.", "You want finished videos without directing the edit."),
    "edit_every_video_put_in_cutroom_in": ("While on, every video put in Videos\\Cutroom In is edited with no words "
                                           "(a complete edit) and saved and exported into Videos\\Cutroom Out.",
                                           "You want to drop videos in a folder and get them back edited."),
    # Decision 84 (21 Nov 2026): his Nafay 3D skills, run as they are through Claude Code (skill_runner.py).
    "faceless_short_from_a_topic": ("Type a topic (and, if you like, a style or a length); your Faceless Shorts "
                                    "skill writes the script, voices it with a local AI voice and draws the shots, "
                                    "through Claude Code on your Claude plan, in the background. The finished Short "
                                    "comes in as a new sequence (one undo); the chat shows the steps and \"What "
                                    "Vidu used\". The Vidu chat does the same: \"make a faceless short about ...\".",
                                    "A Short is wanted on a topic with no filming."),
    "clips_from_a_stream_or_long_video": ("Give the link(s) of a stream or long video, a topic, or nothing for the "
                                          "video on the timeline; your Stream Clips skill finds the strongest "
                                          "moments and makes vertical clips with captions and a posting note. Each "
                                          "clip comes in as a new sequence (one undo); POSTING.md is shown in the "
                                          "chat. The Vidu chat does the same: \"is lambi video se shorts nikalo\".",
                                          "Clips for Shorts, Reels or TikTok are wanted from a long stream or video."),
    "edit_with_the_ai_video_editor_skill": ("Your AI Video Editor skill edits a copy of the video on the timeline "
                                            "(cuts pauses and mistakes, draws graphics in one style) through Claude "
                                            "Code; the edited video comes in as a new sequence and the timeline "
                                            "stays as it is.",
                                            "You want the Nafay 3D editor's look on a talking-head video."),
    "stop_the_skill_run": ("Stop the skill that runs now (Claude Code and its tools end); nothing is added. Saying "
                           "\"stop\" in the Vidu chat does the same.", "A skill run is not wanted any more."),
    # Wave 2 of decision 84 (style_library_panel.py): his Nafay 3D Style Library, read from his own folder.
    "style_library_nafay_3d": ("Open your Style Library: the 62 Nafay 3D styles as posters with a filter and a "
                               "family list; click one to see it move. \"Use for the Next Edit\" makes the next Vidu "
                               "edit's animation in that style; \"Make a Story with This Style...\" has Claude write "
                               "this sequence's animation in it, in the background, and puts it on the timeline (one "
                               "undo step). \"Show the storyboard first\" lists the beats before the build (nothing "
                               "waits for you).",
                               "You want to see the styles, or choose the look of the next animation yourself."),
    "clone_from_a_screenshot": ("Pick 1 to 4 pictures of a look you like (a frame of a video); Claude studies them "
                                "with your saved clone prompt of the closest style, writes the new style's card and "
                                "storyboard, then this sequence's animation in that look, which goes on the timeline "
                                "(one undo step). The new style's reusable prompt is kept beside the story.",
                                "You saw a look in another video and want it for yours."),
    "watch_folders": ("Choose folders whose new files are planned automatically (an Auto Edit goal or a recipe) and "
                      "wait for review.", "Recordings arrive in a folder regularly."),
    "review_queue": ("Open the planned files from the watched folders and review their plans.", "Watched folders "
                     "have planned new files."),
    "what_auto_edit_learned": ("See the suggestions Auto Edit made from your corrections and the preferences it "
                               "follows; accept, dismiss, pause or delete them.", "Auto Edit should learn your "
                               "habits, with your approval."),
    "run_recipe_on_files": ("Run a recipe on several media files, each in its own new project.", "The same steps "
                            "are needed for a batch of recordings."),
    "auto_edit_model_settings": ("Choose which model plans Auto Edit: offline on this PC, Ollama, LM Studio, "
                                 "or a paid service with your key.", "Setting up or changing Auto Edit's model."),
    "panel_brand_kit": ("Show or hide the Brand Kit panel (a channel's logos, colours, fonts, intro, outro and "
                        "watermark).", "Making a video follow the channel's look."),
    "panel_effects_browser": ("Show or hide the Effects & Presets panel (favourites, your presets, video effects by "
                              "family, transitions, sound clean-ups: double-click or drag onto a clip).",
                              "Finding an effect or a preset and putting it on clips."),
    "panel_animations": ("Show or hide the Animations panel: every ready piece (cards, numbers, lists, icons, UI "
                         "moments, speaker layouts, motion titles, text templates) with a moving picture and when to "
                         "use it; double-click or drag one onto the timeline.",
                         "Adding a ready animation to the video without designing one."),
    "animations": ("Open the Animations panel: ready cards, numbers, lists, icons, layouts and titles. Click one to "
                   "see it move and read when to use it, then Insert at Playhead (one undo step) and change its "
                   "words, colours, look and length in Settings.",
                   "A moment of the talk needs a picture: a number, a list, a name, a question, a card."),
    "panel_source": ("Show or hide the Source monitor (a Media Bin item double-clicked plays there: I / O mark its In "
                     "and Out, then Insert, Overwrite or drag it to the timeline).",
                     "Choosing the part of a recording to put on the timeline."),
    "save_latest_changes_as_recipe": ("Save your latest changes as a recipe that can be replayed as one undo step.",
                                      "You will do the same steps again."),
    "run_recipe": ("Run a saved recipe on this project as one undo step (nothing changes if a step is refused).",
                   "Repeating saved steps."),
    "import_recipe": ("Add a recipe file someone shared.", "A recipe arrived as a file."),
    "panel_timeline": ("Show or hide the Timeline panel.", "Showing or hiding the timeline."),
    "panel_scopes": ("Show or hide the Scopes panel.", "Judging exposure and colour."),
    "panel_learn": ("Show or hide the Learn panel.", "Working with styles."),
    # Extensions and Settings
    "manage_extensions": ("Install, switch on or off and remove extensions.", "Adding or managing add-ons."),
    "search_commands": ("Find any command by typing its name.", "You know what you want but not where it is."),
    "keyboard_shortcuts": ("See and change keyboard shortcuts.", "Customizing keys."),
    "preferences": ("GPU, workers, preview quality and caches.", "Tuning speed and behaviour."),
    "workspace_media_bin_above_picture_and_motion": ("Show the Media Bin above Picture and Motion in Editing.",
                                                     "Seeing both at once instead of tabs."),
    "system_capabilities": ("What this PC can do (encoders, GPU, models).", "Checking hardware support."),
    "connections": ("See the paid add-ons (AI brains, transcription, voice, translation, backup): what each adds, "
                    "its free path, its price, what leaves the PC and this month's spending; connect, test or "
                    "disconnect a key.", "You want a paid service's extra, or to check or remove a key."),
    # Help
    "run_self_test": ("Test every feature automatically on sample media in the background and open one report of bugs, "
                      "errors and slowness.", "After an update, before a big project, or when something seems wrong."),
    "open_self_test_reports": ("Open the folder with every Self-Test report.", "Reading or comparing earlier runs."),
    "export_last_self_test_for_claude_code": ("Pack the latest Self-Test report and its issue reports into one .zip.",
                                              "Handing problems to Claude Code for fixing."),
    "issue_reports": ("Open the list of issue reports Cutroom wrote when something failed.",
                      "Something went wrong and you want the details, or to hand them to Claude Code."),
    "save_a_crash_report": ("Review and save a ZIP about a crash or error (no keys, recordings or media; nothing "
                            "is sent), and optionally open a pre-filled GitHub issue.",
                            "Cutroom crashed or showed an error and you want it fixed."),
    "what_cutroom_can_do": ("Open a plain page of everything Cutroom can do: every tool by group with what it does, "
                            "when and when not to use it, the editing words (Short, Reel, hook, lower third ...), "
                            "the platforms' sizes and limits, and which AI does which job. Made from Cutroom's own "
                            "command list, so it is current after every update.",
                            "You want to know which tools exist, what one is for, or what Cutroom's AI knows."),
}

UI_EXAMPLE = {"kind": "ui", "expect": "no-crash", "dialogs": "cancel"}


def describe(command_id: str) -> dict:
    description, use_when = UI_COMMANDS[command_id]
    return {"id": f"ui.{command_id}", "description": description, "use_when": use_when, "example": dict(UI_EXAMPLE)}


__all__ = ["UI_COMMANDS", "UI_EXAMPLE", "describe"]
