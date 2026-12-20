# Revision 5 acceptance: Core Editor and Module 2 Basic


## Unattended run 2026-11-04 — Windows checks (PENDING, ~30 min)

Automated: 211 tests passed / 332 s offscreen; muted native smokes passed
(`screenshots/smoke/native-range-20261104.*`, `native-motion-20261104.*`).
Human review still required:

1. Theme readable at your scaling; Settings > Preferences > Test hardware now
   reports a verified encoder (Intel Quick Sync expected on this laptop).
2. Continuous playhead drag: frames keep appearing (badge "Updating…"); the
   final frame matches the stop position.
3. During Prepare Preview / Export: seeks and effect edits update the monitor.
4. Play Timeline with sound: sync and audio by ear; GPU shown in status bar.
5. Export software (default) vs "use GPU for Export": judge quality.
6. Effect-type / Keyframes dropdowns never close by themselves (ESCALATE 2).
7. Wheel over a panel dropdown scrolls the panel, never changes the value.
8. Transitions: select a clip at a cut, Ctrl+D, try Cross Dissolve, Dip to
   Black, Slide, Push, Wipe (1 s). Check the paused preview mid-transition,
   playback and an exported MP4 look the same; one Ctrl+Z removes it; a cut
   without source handles explains how much media is missing.
9. Extensions: install `extensions_examples/marker-tools`, run its commands,
   undo once; disable and remove it in Manage Extensions.
10. Color: add "LUT (.cube)" to a clip, Browse to a real .cube; paused frame,
    playback and export look the same. Open Picture and Motion > Scopes and
    toggle Safe Guides on the monitor header.
11. Speed: select a clip, Editing Tools > Clip Speed (Ctrl+R) 200 % and 50 %;
    watch picture and LISTEN to pitch; export and compare.
12. History: make several edits, open the History tab, click earlier steps and
    later steps; then make a new edit from an earlier step.
13. Track mix: Solo, Gain and Pan on the timeline toolbar; listen in playback
    and export. Waveforms appear on clips with audio after a moment.
14. File > Collect Project into a new folder; copy it to another PC; open and
    export there.
15. File > Archive Project (.zip); copy the .zip to another PC; File > Restore
    Project Archive into a new folder; the project opens with no missing media;
    play and export there.
16. Set Timeline In / Out, Export > Range "Timeline In to Out": the MP4 holds
    exactly that part, with sound in sync at the start and end.
17. Export with Video codec H.265: compare quality and size with H.264 at the same
    preset; the file plays in your usual player (Windows may need the HEVC extension).
18. Sequence > Normalize Loudness -14 LUFS on a dialogue + music timeline; then
    Analyze Audio Levels reads about -14 LUFS and the balance sounds unchanged.
19. Mark Timeline In/Out across a cut on a multitrack edit; Lift (;) leaves a gap,
    Undo, Extract (') closes it; play across the joins (picture and sound).
20. Chroma Key on a real green-screen clip over a background: adjust similarity,
    softness and spill; compare paused frame, playback and export edges.
21. Color Wheels and Luma Key on real footage: grade a shot (lift/gamma/gain),
    key a light-leak on black; compare paused, playback and export.
22. Unlink (Ctrl+L) a dialogue clip; make a J cut (sound starts early) and an L
    cut (sound carries over); play across both; Link (Ctrl+Shift+L) when aligned.
23. Sequence > Export EDL; import it into DaVinci Resolve or Premiere with the same
    media and confirm cuts, sources and speed match.
24. Volume keys: on a music clip add keys 0 dB / 0 dB / -20 dB around a line of
    dialogue (Editing > Add Volume Key at Playhead); listen to the ramp; split the
    clip and confirm the ramp is unchanged.
Added in session 2 (5 November 2026), items 25-58, about 90 minutes:

25. Stylize effects (added 2026-11-05): on real footage add Sharpen, Vignette, Film
    Grain and Glow; on a title or a scaled-down clip add Drop Shadow. Each starts at a
    visible strength; check paused frame, playback and export look the same, and the
    grain moves during playback but is the same on a paused frame you revisit.
26. ASS subtitles: Sequence > Export Captions as ASS; open the video + .ass in VLC or
    MPC-HC (Urdu and English lines readable, timing right). Import a styled .ass from
    another tool with Create Editable Captions; text and timing arrive, style tags do not.
27. Sequence > Export Audio Stems on an edit with dialogue, music (ducked) and effects
    tracks; drop the WAVs into Audacity at 0:00; they line up, the music dips under the
    dialogue, and playing all together sounds like the exported MP4.
28. Title styling: in Editable Text / Shape set an outline, a "Gradient to color" (try
    angle 0 and 90) on a title and on a rectangle, then add Drop Shadow to the title;
    check Urdu and English text, paused frame vs export.
29. Fill In Template: Insert Starter Motion Title > Lower Third; the Fill In Template
    window asks for the text, colours and duration (try 5 s); fade in/out stay short
    while the title holds longer. Save a title with a logo image as a template, insert
    it and replace the logo. Cancel inserts nothing; one Ctrl+Z removes an insert.
30. Adjustment layer: Picture and Motion > Add Adjustment Layer at a playhead over a
    multitrack section; add Curves / Vignette / Film Grain to it; only that section and
    only the layers below change (a title above stays clean); add a Mask to limit it;
    trim it; compare paused frame, playback and export.
31. Track matte text reveal: footage on V2, a big bold title on V3 directly above; select
    the footage, Picture and Motion > Track Matte > Alpha: the footage shows only inside
    the letters (the title itself is hidden). Try Luma with a gradient shape, the inverted
    modes, and a pen path on V3; animate the title's Transform; play and export.
32. Transitions: at a real cut use Ctrl+D with Alignment "Starts at the cut" and "Ends at
    the cut" (Cross Dissolve and Dip to Black); the blend happens after / before the cut;
    a clip without spare media before its In point still accepts "Starts at the cut".
33. Camera Shake on a talking-head clip (default 8 px, speed 6): it shakes smoothly with no
    black edges; set Edges = transparent and Tilt 3 to see the difference; pause on a
    frame twice and it looks the same; Mask expansion: grow and shrink a feathered mask.
34. Organizing: select several media, Label > Green; the bin rows and their timeline clips
    turn green, searching "green" finds them. Editing Tools > Rename Clip on one clip; the
    media and other clips keep their names; save, reopen, both stay.
35. Match Colour: select a shot from camera B, Picture and Motion > Match Colour to
    Reference Clip, pick a camera-A shot; B should look closer to A (judge skin and
    sky); the Color Wheels effect it adds is first in the stack; bypass/undo it.
36. Sequence > Export OpenTimelineIO; in DaVinci Resolve File > Import > Timeline the .otio
    with the same media: cuts, a 200 % clip, gaps and markers line up; titles appear as gaps.
    Also check the drawn volume-key ramp on a clip with keys (item 24).
37. Speed Ramp: Editing Tools > Speed Ramp (stepped) 100 % -> 300 %, 6 steps on a moving
    shot with sound; it speeds up in steps, the voice keeps its pitch; one Ctrl+Z undoes it.
38. Sync by Sound: put camera A on V1 and a phone/recorder clip of the same moment on A2
    anywhere; select the A2 clip, Editing Tools > Sync Clip to Reference by Sound, choose
    the camera clip; play: lips and voice line up (one frame or better); Ctrl+Z restores.
39. Sequence > Export XML for Premiere / Resolve; import it in Premiere Pro (File > Import)
    with the same media: cuts, the 200 % clip, picture sound and markers line up.
40. Export a timeline holding only a lower third with Video codec "ProRes 4444 with
    transparency": the file is .mov; dropped over footage in Premiere/Resolve (or back into
    Cutroom on V2) only the title shows, with soft edges.
41. File > Export Frame as PNG (transparent) on a title-only moment: open the PNG in Paint 3D
    / Photoshop / a thumbnail tool: the background is transparent; the normal PNG is opaque.
42. Captions: create editable captions from an SRT, restyle one (yellow, outline, dark box),
    Presets > Restyle All Captions from Selected: all captions match, texts unchanged.
    Nudge a clip with Alt+Left / Alt+Right one frame at a time.
43. Find Pauses: select a talking-head clip (with music below), Editing Tools > Find Pauses
    in Selected Clip; untick one or two, Remove ticked pauses; listen across each cut:
    no clipped words, music still in sync; one Ctrl+Z restores everything.
44. Cut by Transcript: attach an SRT (Media Bin > Transcript...) to an interview, select its
    clip, Editing Tools > Cut by Transcript; tick two lines; they disappear from the edit.
45. Censor a face: Add Adjustment Layer over the shot, add Pixelate (block 24) and a Mask
    around the face (animate the mask if the face moves). Try Lens Distortion (barrel, zoom).
46. Level meter: play the timeline (after Prepare Preview) and a source clip; the L/R meter
    beside Volume moves with the sound, stays low in pauses, turns yellow/red on loud peaks.
47. Asset Library: import a PNG logo, Crop / Resize Copy... to a square crop and to 512 px;
    the original stays; the copies keep the licence and can be inserted.
48. Asset Library: Import Icon (SVG) from a free icon site, Recolour Icon... in your brand
    colour at 512 px, then Apply / Insert the PNG and place it on a title.
49. File > Export PNG Sequence (transparent) on a title: a new folder of numbered PNGs with
    transparent background. Export with codec ProRes 422 HQ: the .mov opens in Resolve.
50. Media bins: select several clips, Bin… "Interviews/Day 1", others "Interviews/Day 2" and
    "B-roll"; the bin list shows Interviews with indented Day 1 / Day 2; each filter works.
51. Auto White Balance (grey world) on a yellowish indoor shot: the cast goes, brightness stays;
    bypass the added Color Wheels to compare.
52. Multicam: two synced camera angles on V1/V2 plus a recorder on A1 (use Sync by Sound);
    at several playhead points Editing Tools > Multicam: Cut to Angle (Picture only); play:
    the picture switches, the recorder sound stays. Shift+E disables/enables a clip.
53. Multicam: Show Angles at Playhead (grid + Cut buttons); Sync Clip by Timecode on two
    cameras with timecode. Stabilize Clip on a shaky handheld shot (smoothing 20): steadier,
    slightly zoomed; Ctrl+Z switches back to the original.
54. Reverse Clip (render new media) on a short action shot: it plays backwards with reversed
    sound; split and trim it normally; Ctrl+Z switches back.
55. Video Denoise (amount 3-6) on a grainy low-light phone clip: smoother, faces still sharp;
    note how long a 1-minute export takes with it (it is slow).
56. Sequence > Audio Mixer: pull music down 6 dB, pan it a little, solo dialogue, mute
    effects; listen; each change undoes separately. Fill In Template: set In / out animation
    to 0.6 s on a Lower Third.
57. Animate a title's position and opacity: the monitor shows the motion path with key dots;
    Picture and Motion shows the value graph of the selected parameter (ease in/out curves).
58. Typewriter: Edit a two-line title, Typewriter reveal 12 chars/s; play: letters appear one by
    one (try an Urdu title: it types right to left); export matches. Search a VTT transcript
    with speaker:Name.

Added in session 3 (5 November 2026, from 04:27):

59. Mask combine modes: on one clip add two Rectangle / Ellipse Masks side by side. With both on
    "intersect" (the default, and how older projects open) nothing shows; set the second to
    "Combine with masks above: add": both areas show. Put a small mask on "subtract" over a larger
    one: a hole is cut. Try a feathered edge, an animated member, an adjustment layer limited to
    two areas, and export: the export matches the paused frame.
60. Preview proxies: put real 4K phone clips on the timeline (one portrait), Sequence > Create
    Preview Proxies; wait for "N made". Scrub and play: smoother than before, the badge says
    "proxied", the picture is the same frame and orientation (compare with Proxies unticked).
    Untick Proxies: the preview goes back to the originals. Export: full quality from the
    originals (the export never reads a proxy). Record scrub/play feel before and after.
61. Smooth Speed Ramp: select a real action shot (e.g. a jump or a car), Editing Tools > Smooth
    Speed Ramp, 100 % -> 30 %, Keep sound ticked. The clip gets longer and glides into slow motion
    without steps; voices keep their pitch and stay in sync with lips. Undo switches back. Try
    30 % -> 200 % too, and a clip followed closely by another (slow-down is refused if it would
    overlap). Export and compare.

Added in session 4 (5 November 2026, from about 06:00; you asked for Premiere-style
immediacy and switched the model to Fable 5.1):

62. Live playback: put two clips and a title on the timeline, add Basic Color (saturation 2)
    and a Crop to one clip. Press Play (the monitor button, Space, or Play Timeline) WITHOUT
    preparing anything: playback starts within about a second from the playhead; the title,
    colour and crop are visible and sound plays in sync. While playing, drag a slider in
    Picture and Motion: the picture takes the change and playback continues from where it
    was. Drag the playhead while playing: playback continues from the new place. Pause
    (Space): the exact paused frame appears at the position reached. On a heavy effect
    (Film Grain + Glow on a 4K clip) the badge reads "slower than real time (N fps) · sound
    off" and, on Auto quality, the preview drops to 360p and carries on with sound. Render
    Preview (optional) still makes the perfectly smooth cached file. Export is unchanged.
    Also: adding media or a title, clicking a clip or the timeline now shows the sequence
    in the monitor at once (no Play Timeline needed first).
63. On-monitor handles: select a clip; drag the picture to move it (a Transform effect
    appears), drag a corner to scale about the anchor, drag the handle above the top edge
    to rotate (Shift snaps to 15°). Select Crop in Picture and Motion: drag edges / corners
    to crop. Select a title: drag it, resize its box at the corners, double-click it to edit
    the text. Escape during a drag cancels. Each drag is exactly one Undo step; the picture
    updates while you drag.
64. Installer: run `.\.venv\Scripts\python.exe build_installer.py` (about 5 minutes); it ends with
    `dist\CutroomLocal-Setup-0.4.0.exe`. Install it on a Windows PC WITHOUT Python or FFmpeg,
    launch from the Start menu, import a clip, add a title, play live, export an MP4 (the
    bundled FFmpeg in the app's ffmpeg folder does the work), then uninstall from Settings >
    Apps. Note the installer size (155 MB) and the app folder (571 MB, mostly FFmpeg).
65. Timeline tools: click the L / H (picture) and L / M / S (sound) buttons in a track header:
    locked clips refuse edits, hidden picture disappears from the monitor, muted sound stops,
    solo isolates; the toolbar boxes follow. Click a track name: it becomes the Add-to-Timeline
    target. Right-click a clip: Split, Delete, Ripple Delete, Enable / Disable, Clip Speed,
    Freeze Frame, Mirror / Flip (try horizontal on a talking head), Nest Selected Layers, Edit
    in Picture and Motion. Right-click empty space: Add Marker, Zoom to Fit. Press \ on a long
    sequence: the whole sequence fits the window.
66. Several clips at once: Ctrl-click three clips (one on another track), Shift-click a fourth,
    drag a marquee over empty space across two tracks, Ctrl+A. Drag one selected clip: all move
    together with ghost outlines and snap; drop them onto another clip: the move is refused and
    nothing changes. Delete removes all (one Undo), Alt+Right nudges all one frame, Shift+E
    disables all; Escape clears the selection. A plain click on empty space still moves the
    playhead there.
67. Razor: press C (or the Razor button), click a clip twice at different places: two cuts at
    those frames, selection untouched; V returns to the selection tool. One Undo per cut.
68. Automatic proxies: with Settings > Preferences "Make preview proxies automatically" on
    (default), import a 4K phone clip; the status bar shows "Proxy: <name> N%" and then
    "Proxy ready"; scrubbing and live playback get smoother without touching Sequence > Create
    Preview Proxies. Export still reads the original (compare file names in the export log if
    unsure).
69. HDR phone footage (iPhone HDR / Samsung HDR10+, "smpte2084" or "HLG" in the bin warning):
    import works now (it used to be refused), the picture in the monitor has normal brightness
    and colour (not washed out or dark), live playback and export look the same, and a proxy is
    made automatically. Compare the exported MP4 with the phone's own playback: mid-tones match,
    very bright highlights are compressed rather than clipped.
70. Offline transcription: select a talking clip (Urdu or English) in the Media Bin, Sequence >
    Transcribe Media Offline (Whisper)... > Download Model "small" (466 MB, once) > Language Urdu
    (or Detect automatically) > Transcribe. The status bar shows progress; afterwards Media Bin >
    Transcript... finds spoken words, Editing Tools > Cut by Transcript lists the lines, and
    Create Editable Captions from the transcript works. Judge the Urdu accuracy; "base" is
    faster but rougher. Nothing leaves the PC.
71. Clean Up Speech: select a talking clip (with the small model downloaded), Editing Tools >
    Clean Up Speech... > Find. The list shows fillers (ticked), restarts (ticked) and noise bursts
    (unticked); double-click a row to jump there and listen. Untick what you want to keep, Remove
    ticked: the gaps close on every unlocked track; one Undo restores all. Then Create Editable
    Captions from Transcript on the same clip: caption clips appear on a caption track at the
    right times and are editable in Picture and Motion.
72. Several sequences: with a long talk on "Sequence 1", click "+ Sequence", choose Vertical
    1080 x 1920, name it "Shorts". The tab opens an empty vertical timeline; add a part of the
    same bin media, edit, export it (vertical MP4). Click the "Sequence 1" tab: the long edit is
    back at the playhead you left; export it (landscape). Double-click a tab to rename, right-
    click to delete (Undo restores). Save, close, reopen: both sequences are there.
73. Motion tracking: on a clip with a moving face, add Pixelate and a Rectangle Mask around the
    face at the playhead, select the Mask in Picture and Motion and click Track Motion Forward
    from Playhead. Play: the pixelation stays on the face; judge drift on real footage and
    re-track from the frame where it drifts. Attaching a title: on the same video clip add a
    Transform effect and track it with the same mask selected... the picture would move, so for
    a title use this instead: track the mask on the video clip, then in Picture and Motion copy
    the mask's x / y keyframe motion to the title's Transform (Copy / Paste effects) and judge
    whether the title rides along. Report what felt missing.
74. Generate Motion: on a title's Transform, Keyframes > property Position X > Generate
    Motion... > Wiggle (amount 30, speed 2): the title jitters smoothly; Undo. Position Y >
    Bounce (drop -300, 4 bounces): it drops in and settles like a ball; Rotation > Wiggle.
    Make two opacity keys and Repeat them 5 times with ping-pong: the blink loops. Export.
75. Workspace: Settings > "Workspace: Media Bin Above Picture and Motion". The bin moves above
    the inspector; drag the divider between them; edit a title while the bin stays visible;
    close and reopen the app: the layout comes back. Untick to return to tabs. Say which you
    prefer as the default.
76. Stylize and Corner Pin: on a shot add Stylize (invert, sepia, posterize 4 levels, edges,
    solarize; Amount 50 % mixes with the original); add Corner Pin and drag the four corner
    numbers (or animate them) to fit the picture onto a phone screen or a wall in another shot
    placed below it; export matches the monitor.
77. Animated motion plays live: keyframe a title's position, scale, rotation and
    opacity over a few seconds (Picture and Motion, or Generate Motion); press
    Play from before the keyframes: the motion plays at full speed with sound
    and the status never says "slower than real time"; pause anywhere: the
    paused frame matches what played (edges may be a touch softer live).
78. Masks, keys and shadows play live: on a title add a Rectangle / Ellipse Mask with
    feather and a Drop Shadow; on a shot add Vignette, Film Grain, Camera Shake and
    Lens Distortion; on a green-screen shot a Chroma Key; press Play: all of them play
    at full speed with sound; pause: the paused frame matches what played (mask and
    shake edges may be a pixel softer live).
79. Surface tracking (screen replacement): a shot with a phone / monitor screen on V1,
    the picture to insert on V2 above it; add Corner Pin to the insert and drag its four
    corners onto the screen on the monitor (handles appear while Corner Pin is selected);
    press "Track Surface Forward from Playhead": the corners get keyframes; Play: the
    insert stays on the screen through the camera move; export matches the monitor.
80. Slow motion with invented frames: select a clip with movement, Ctrl+R, speed 50 %,
    Slow motion = Optical flow; Render Preview (or export) and play: the motion is smooth
    (no repeated frames; a little wobble around fast edges is normal); the paused frame
    at any point matches the rendered one; live Play (Space) still shows repeated frames
    but at full speed; Frame blending gives a soft cross-fade instead.
81. White balance by eyedropper: on a shot with a colour cast (tungsten room, shade) add
    Effects > White Balance, press "Pick a Neutral Grey / White on the Monitor" and click a
    white wall or paper in the picture: the cast goes (that spot turns neutral), the three
    gains show in the panel and one Undo restores the old look; Esc cancels a pick.
82. Effects browser: in Picture and Motion the Add box lists effects by family (Picture,
    Colour, Keying and masks, Looks, Time); click in it, type "sep" and press Enter: Stylize
    is added; type "key": the list offers Chroma Key and Luma Key; type "zzz" + Enter: nothing
    is added and the panel says no effect matches.
83. Copy / paste clips: select a graded clip (effects, keyframes) and a title above it, Ctrl+C,
    move the playhead to free space, Ctrl+V: both appear at the playhead on their own tracks
    with the same look; Ctrl+Shift+D duplicates the selection right after itself; Ctrl+X
    cuts; pasting onto occupied space is refused with a message; one Undo per action.
84. Audio buses: Sequence > Audio Mixer > Add Bus "Music"; route A2 (music) to it with the
    strip's Bus chooser, pull the bus fader down to -12 dB: Play Timeline and the music is
    quieter while the dialogue on A1 is not; mute the bus: the music is gone; Remove Bus:
    A2 plays through the master again; the export matches; one Undo per change.
85. Spoken-word captions: on a caption (or any text) clip set Text / Shape > "Spoken word"
    colour (for example yellow): Play - each word lights up in turn while the clip plays
    (words share the clip evenly unless timings are stored); pause anywhere: the paused
    frame shows the same word lit; Render Preview and export match; clear the colour (×)
    and the caption is plain again.
86. Word-timed captions from speech: Sequence > Transcribe Media Offline with "Time each
    word" ticked (default) on a talking clip; Editing Tools > Create Editable Captions from
    Transcript; set the "Spoken word" colour on one caption and Restyle Captions: Play - the
    highlight follows the speaker word by word and lines break at sentence ends / pauses.
87. Auto Captions in one step: select a talking clip, Editing Tools > Auto Captions
    (Ctrl+Shift+C), choose the model / language and "Spoken word" Yellow, Make Captions:
    after the transcription a Captions track appears with the lines; Play - each word turns
    yellow as it is spoken; Undo twice removes the captions and the transcript; run it again
    on the same clip: no transcription, captions appear at once.
88. Reframe a talk for Shorts: on a 16:9 talking clip add a Rectangle Mask around the
    speaker's face, Editing Tools > Reframe for Vertical / Shorts (Ctrl+Alt+V), keep all
    boxes ticked, Reframe: the sequence becomes 1080 x 1920, the picture fills the frame and
    (after the tracking job) pans to keep the speaker centred as they move; the mask is gone;
    Undo twice restores the landscape sequence; export matches the monitor.
89. Reframe by face: in the Reframe dialog press "Download Face Model" once (230 KB, needs
    internet, nothing else leaves the PC); open Reframe again on a talking clip WITHOUT a
    mask: Subject = "The largest face" is preselected; Reframe: the speaker's face stays
    centred through the clip; a frame where the face is hidden keeps the last framing.
90. The whole Shorts path, in this order: import a 16:9 talk, add it to V1, Reframe for
    Vertical / Shorts (face or mask), THEN Auto Captions (Yellow) - captions are laid out for
    the vertical frame - Play, then Export with the Vertical 1080x1920 preset: the file is
    9:16 with sound, the speaker stays in view and the words light up.
91. Track menu: right-click a track name on the left of the timeline: Add Video Track Above
    puts a new track right above it; Rename changes the name shown in the header; Move Up /
    Down reorders; Delete removes an empty track and refuses one with clips (message); each
    step is one Undo. Right-click a clip: Auto Captions and Reframe are in that menu too.
92. Spotlight: Effects > Spotlight on a shot; drag the X / Y / W / H sliders so the bright
    ellipse sits on the speaker, Outside brightness 0.3, Feather 80: the surroundings darken
    softly; press the stopwatch on X and move the spot at a later time: Play shows it glide;
    live playback keeps full speed; the export matches.
93. Noise texture background: Presets > Add Noise Texture Background..., OK: a soft dark-blue
    texture fills the frame on the chosen track; in Text / Shape change Noise size, Noise
    detail and Noise seed and the two colours (Fill / Gradient to): the texture follows at
    once; put a title above it; the export matches.
94. Long captioned talk plays promptly: on a 10-minute talk run Auto Captions (100+
    captions); press Play: the picture starts within a few seconds (the first time) and at
    once on later presses; change a caption's text while playing: playback continues after a
    short hiccup, with the new text.
95. Export of a long captioned talk: export the 10-minute captioned talk twice; the first
    export shows a short "rendering graphics" pause before the progress bar moves, the second
    starts encoding at once; Sequence > Clear Preview Cache and the pause is back once.
96. Very long edits and clean cuts: on a 30-60 minute talk run Clean Up Speech and remove
    200+ fillers (or Auto Captions with 300+ captions): Play from the start and from the
    middle plays through with sound; export to MP4 completes with one progress bar and the
    file plays in Films & TV with the right length and sound in sync at the end; then, with
    headphones, step through three jump cuts of the exported file and of a short two-clip
    edit from a phone recording: no click, no gap and no clipped syllable at any cut.
97. Render Preview on a long talk: mark a 30 s In / Out range around minute 20 of a
    30-60 minute captioned talk and Render Preview (Ctrl+Shift+R): it finishes in well
    under a minute; lower the talk clip's gain by 6 dB and render again: the status says
    the picture pieces were reused and it finishes in seconds; add Basic Color exposure
    -0.3 and render again: only the touched pieces render, the sound is reused; the
    prepared range plays with the sound in sync.
98. Spoken-word animation: Auto Captions (Ctrl+Shift+C) with Yellow and Word animation "Pop"
    (the default): Play - each word grows and settles as it is spoken, at full speed; in
    Text / Shape switch Spoken word animation to Bounce (the word rises) and Grow (stays
    larger), then Colour only; the paused frame, live playback and the export agree.
99. Animated graphics: Picture and Motion > Add Noise Texture Background, then in Text / Shape
    set Noise drift 80 px/s and Noise boil 0.5: Play shows the texture scrolling and slowly
    changing (the first Play on it waits a moment while its frames are drawn, later plays
    start at once); pause anywhere: the paused frame matches what played; export and compare.
    Add Particles (snow / sparkles): white flakes fall across the frame; change Particles,
    Particle size, speed, gravity and spread live; Play and export.
100. Shape-path animation: Add Bezier Path, put the playhead at the clip start and choose
    Keyframe Shape Path at Playhead; move the playhead 2 s later, drag the path's nodes (More…)
    and keyframe again: Play shows the shape gliding from one form to the other; Clear Shape
    Path Keyframes stops it.
101. Isolate Subject (background blur / remove): select a talking-head clip (a person in front
    of a wall), Picture and Motion > Isolate Subject; the first time press Download Person
    Model (250 KB), open it again, choose "Blur the background", Find the Person: a progress
    bar runs (about 1 minute per minute of 30 fps video at Best); then Play: the person stays
    sharp, the wall is blurred, no glow around hair or shoulders; in the Subject Isolation
    effect change Background blur / dim / black & white live; add Reframe (Ctrl+Alt+V) or a
    Transform afterwards: the mask moves with the picture; split the clip: both parts keep it;
    switch Background to remove, put an image on a track below: it shows around the person;
    export and compare with what played; judge the edges on hair and hands.
102. 3D Transform: on a title or a photo add Effects > 3D Transform (rotate in depth); drag Turn
    (Y rotation) to 40: the card turns like a door, its far edge smaller; Tilt (X) lays it back;
    Depth pushes it away toward the centre of the frame; set Anchor X to 0 so it hinges on its
    left edge; keyframe Turn from 0 to 90 over two seconds (stopwatch) and Play: the card
    swings smoothly at full speed; pause anywhere and export: they match.
103. Dropdowns stay open: click any dropdown (Target track, Export > Format, Quality, an effect's
    Blend mode) slowly, holding the button a moment, also with the touchpad: the list opens BELOW
    the box and stays open until you pick an item or click elsewhere; press, drag onto an item and
    release still picks it.
104. Separate audio and video: right-click a video clip with sound > Separate Audio from Video
    (Unlink, Ctrl+L): its sound appears as its own clip on an Audio track, in sync; move or delete
    it, or trim it for a J / L cut. Right-click either clip > Join Audio and Video Again joins them
    while aligned. Export Media (Ctrl+E) > Format "Sound only: MP3 320 kb/s": the file has no
    picture, plays in Windows Media Player / on a phone and sounds like the timeline (also try WAV
    and an In / Out range).
105. Panels and workspaces (Premiere-style docking): the row of workspace words under the menus
    (Editing, Color, Effects, Audio, Graphics, Captions, Auto Edit, Learn; or Alt+Shift+1..8)
    re-arranges the panels around the monitor. Drag a panel by its title onto another panel's
    edge (dock), onto its title (tab) or away (float); close one with its X and bring it back from
    the Window menu. Switch workspaces and back: your changes stay; Window > Workspaces > Reset This
    Workspace restores it. Close and reopen Cutroom: the same workspace and arrangement return.
    Make the window narrow (or use a 1366-wide screen): rows of buttons wrap instead of the window
    growing past the screen. Color shows Scopes beside the monitor (4, 2 or 1 per row as you
    resize); Learn shows your styles with the shot-length chart, versions, notes and Compare My
    Timeline; Auto Edit shows the automatic tools grouped by job.
106. Commands and undo (editor): make about ten different edits (split, move, trim, a title, an
    effect, a marker, a speed change). Undo all of them one by one with Ctrl+Z, then redo them with
    Ctrl+Shift+Z: every step comes back exactly, and the History panel's entries show "Commands:
    clip.split" and so on when you hover them. Click "Start of history", then the last entry: the
    whole edit returns. Run an extension's edit (Extensions menu): it is one History entry and one
    Ctrl+Z. Afterwards open Cutroom's data folder > logs: today's commands-*.jsonl lists what you did,
    including the undos and redos.
107. Command line (editor): in a terminal in the Cutroom folder run
    `python cutroom_cli.py catalog --out catalog.md` (the command list), then make a plan file
    `[{"cmd": "marker.add", "args": {"position_ms": 2000, "name": "From the CLI"}}]` and run
    `python cutroom_cli.py run "<a project>.cutroom" plan.json`: it saves `<name>.edited.cutroom`
    next to the project (the original is untouched), and opening it shows the new marker. The
    printed report lists the change ("Added marker 'From the CLI'") and "ok": true.
108. Self-Test (editor): press the Self-Test button on the toolbar (or Help > Run Self-Test). The
    status bar shows its progress while you keep editing; press Play and it waits until you stop.
    After a minute or two the report opens in your browser: a verdict, the problems first, the
    visual sheet (before | after pictures and screenshots of every panel, menu and dialog) and every
    check with its time. Run it twice: the second report lists what changed since the first. Help >
    Export Last Self-Test for Claude Code makes one .zip next to the report. No window may appear on
    your screen during the test, and your open project is never touched.
109. Small screens (editor): on a laptop (1280 x 720 at 150 % scaling, or 1366 x 768) maximize
    Cutroom: the whole window fits, nothing is cut off at the bottom, and the timeline takes a bit
    under half of the height below the monitor. Make the window short: the Media Bin gets a
    scroll bar instead of pushing the window taller. Picture and Motion > Presets > Create
    Transition Template... opens its dialog (it used to fail; the first Self-Test found it).
110. Fast export (editor): add Basic Color with more saturation to a 1080p clip of about 20 seconds
    and export it (Ctrl+E) with the new "Reference quality" box left off: note the time (it should
    take well under a minute on this PC). Export again with Reference quality ticked: much slower
    (several minutes). Play both files side by side in your player: you should not see a
    difference. Choose a sound-only format: the Reference quality box greys out.
111. Content policy (editor): import a few of your usual recordings and pictures (Ctrl+I): they import
    as before (the check adds a second or two per video while "Reading media" runs). Nothing should
    show "(held: confirm before use)" in the Media Bin; if a normal file is held, select it, look at
    it, and use File > Confirm Held Media Content: it then works normally, and the case is logged
    so the check can be tuned. (Never test with explicit material; the automatic tests use
    simulated scores.)
112. Templates and Recipes (editor): choose the Graphics workspace: a Templates tab sits beside
    Picture and Motion. Select "Lower Third" under Starter titles and press Insert at Playhead: the
    title appears at the playhead (one Ctrl+Z removes it). Save a title as a template (Picture and
    Motion > Presets) and see it listed. Then make two or three edits (a marker, a rename), open the
    Auto Edit workspace's Recipes tab, press Save Latest Changes..., name it, select it and press
    Preview (a list of what it would change), then Run: the same changes again, as one History entry
    that one Ctrl+Z removes. Export... the recipe and Import... it again. The Skills and Memory tabs
    say what they will show later.
113. Brand Kit (editor): Window > Brand Kit (also a tab in the Graphics and Auto Edit workspaces).
    Press New..., name it after your channel, choose your colours, a logo (PNG) for Primary, a
    16:9 intro and outro, and for the caption font press Font File... and pick an Urdu or Arabic
    font file with its licence. Save Kit (version 2). File > New Project with Brand Kit...: import
    a talk video, add captions (Auto Captions or Transcribe): they use the kit's caption font and
    colours; Insert Starter Motion Title > Lower Third uses the kit's colours. In the Brand Kit
    panel press Insert Intro, Insert Outro and Add Watermark (each one Ctrl+Z). Export with "Add
    the Brand Kit watermark" ticked: the logo is in its corner in the file, the project unchanged.
    Save the project, change the kit's text colour and Save Kit: Cutroom asks whether to update
    the project (No keeps it unchanged; Yes restyles captions and titles as one undo step). Export
    the kit (.zip with a README naming the font licences) and Import it again. Auto Edit using the
    kit, and templates bound to kit colours, follow with plan steps 9 and 11.
114. Instant paused frames (editor): open a project with a long phone or OBS recording, click a point on the
    timeline, then press the Right arrow a few times and drag the playhead slowly back and forth: each new
    frame should appear clearly faster than before (stepping frame by frame about 2-3 times faster), and
    the frames look exactly as before. Export a few seconds and compare a paused frame with the same
    moment in the file: identical. Preferences > Rendering has "Decode and draw paused frames inside
    Cutroom" (on); turning it off brings back the old behaviour (for comparison or if anything looks wrong).
115. Auto Edit plans (editor): install a local model the easy way for now - Ollama (ollama.com) with
    "ollama pull qwen3:4b" - then Auto Edit > Auto Edit Model Settings..., choose Ollama, press Test and
    List Models, pick qwen3:4b and Save. Open a talk with a transcript (Transcribe Offline first), choose
    the Auto Edit workspace, pick "Clean a talk" in Plan with AI and press Make Plan...: after a while the
    review lists the proposals grouped by type, least certain first, each with its reason. Untick one,
    type a revision such as "keep the first 30 seconds as they are" and press Revise Plan. Apply: a new
    sequence "(name) - Clean a talk" holds the result, the original sequence is unchanged, and one Ctrl+Z
    removes it all. Also try Clean with Rules (no model needed) on the same talk.
116. Local AI (editor): Auto Edit > Set Up Local AI...: the dialog shows this PC (memory, threads, free disk,
    graphics) and recommends Qwen3 4B for 8 GB. Press Download and Install (about 2.5 GB; Stop and start again:
    it continues where it stopped). When it says Auto Edit now plans on this PC, run Make Plan on a talk:
    nothing is asked about sending data, and the plan arrives after a few minutes on a laptop.
117. Watch folders (editor): Auto Edit > Watch Folders... > Add Folder..., choose a folder and "Auto Edit:
    Clean a talk". Copy a new recording into it and wait a minute: the panel's Review Queue button shows (1).
    Review Queue > Open and Review: the recording's own project opens with its plan; apply it.
118. Recipes, learning, strip (editor): rename a clip, Save Latest Changes as Recipe (1 change), open another
    project and Run Recipe: it asks which clip. Recipes > Run Recipe on Files... on two recordings: two new
    projects. After an Auto Edit apply, the thin strip under the ruler shows where it changed things (hover for
    the reason). Untick the same kind of proposal three times: What Auto Edit Learned... suggests it; accept it
    and the next plan follows it; pause or delete it again.
119. Vidu's rules and the Why tab (editor, step 10): Window > Vidu (or the Auto Edit workspace), Rules tab: the
    starter rules grouped by area; double-click "Caption reading speed", set 15, OK; History... shows version 1 and
    2, Roll Back brings 17 back as version 3; Switch On / Off a rule; Delete one and Restore Deleted... brings it
    back. Plan an Edit with AI (any model): the Why tab lists the run - the plan, "Checked every step on a copy",
    what the checks found, Cutroom's own fixes (a fade at every audio cut), and the rules that shaped it. Play the
    timeline while Vidu plans: it waits and goes on when playback stops.
120. Vidu's memory and suggestions (editor, step 10): edit a caption's text to correct a name's spelling: the Auto
    Edit panel's "Vidu Panel (1)..." button and the Inbox show "Remember that ... is spelled ...?" with the project
    and time; Approve; Auto Captions or Transcribe on another clip write the name as taught; Memory tab: Forget it
    and the next transcript keeps the model's spelling. Untick the same kind of proposal in three plans across two
    projects: a "Vidu noticed" card with the evidence, the rule in plain words and its exact form, and a preview;
    Reject it: it does not come back. Nothing pops up while editing; new cards are announced once in the status bar
    after a review.
121. Complete Edit and the numbered steps (editor, request 73): Auto Edit panel > Complete Edit: Vidu analyzes, plans
    and applies into a NEW sequence (the original unchanged), then opens the review; untick one proposal and Keep:
    the sequence is re-applied without it; run it again and press "Undo the Complete Edit": the original sequence is
    back. Preferences > "Review First": the review comes before anything is applied. The steps 1 Analyze, 2 Plan,
    3 Check, 4 Review, 5 Apply do the same one at a time (5 Apply without a plan says so).
122. Template format v2 (editor): Window > Templates > Library templates: the two built-in examples (a lower third,
    numbered steps). Insert at Playhead: an instance appears; Picture and Motion shows its Template section (text,
    colours, pictures, a number, a font, the duration, the steps list with add / remove); change the title and a
    step's text: the picture follows, each change is one undo. With a Brand Kit on the project the colours and fonts
    come from the kit. Export... the template as a zip and Import... it on another PC (or after deleting it): it
    renders the same (fonts bundled). Delete the template: the instance stays editable as ordinary layers.
123. Extension API v2 (editor): Extensions > Manage Extensions > Install from Folder: extensions_examples/panel-demo
    - the install dialog lists its permissions in plain words; a "Panel Demo" panel appears (Window menu toggle);
    its button runs a command (one undo step) and a background job. Edit its extension.json cutroom_versions to
    ">=9.0": install is refused with the reason, and an installed copy is not activated at start-up with a message in
    Manage Extensions. Remove it: nothing left, projects untouched.
124. AI Template Studio (extension): install dist/CutroomTemplateStudio-<version>.zip (or run its installer, which
    finds Cutroom's extensions folder). Window > Template Studio: type "a lower third with a name and a role, blue
    accent", choose a model (the app's local model, Ollama, or Claude with your key), Generate: the validation log,
    the preview rendered by Cutroom, then "make the text larger" > Refine, Approve and Save: it is in the Templates
    panel. Copy Prompt, paste into a free chatbot, save its answer as a .json file, Upload Answer: the same loop.
    Select two layers on the timeline > Save Selection as Template: the parameters are declared from the layers.
    Disable or remove the extension: the saved templates still insert and edit. Help > Run Self-Test: the
    extensions part installs the bundled package, runs its install check and removes it.
125. Asset Hub (extension): install dist/CutroomAssetHub-<version>.zip (or run its installer); Window > Asset Hub.
    Keys... > paste a free Pexels key (the dialog links where to get one); search "mosque sunset" under Photos: the
    grid shows results with their licence badges and creators; Add to Timeline: the picture is in the Media Bin and
    at the playhead; Finish... > recolour off, crop 9:16, animate pop-in: a variant appears, animated by the bundled
    template. Icons (Iconify, no key): search "microphone", Add to Library, Finish... > recolour to the Brand Kit
    accent. Sounds (Freesound key): the HQ preview is what arrives. Copy Credits: the credit lines the licences
    require. Generate... without a Gemini key with image access: the dialog says a placeholder card will be made,
    and it is. Import From Browser Download... with a Flaticon file: the credit is recorded. A search result the
    content policy flags never appears. Extensions > Manage Extensions > Remove: the asset.* commands are gone, the
    library and its credits stay.
126. Publish (extension): install dist/CutroomPublishing-<version>.zip (or its installer); Window > Publish. With a
    short finished sequence with two markers: platform Folder, Insert chapters, Insert credits (with the Asset Hub),
    a thumbnail from the suggested frames, Check: the findings with their fixes (loudness, a misspelt caption you
    taught Vidu, text in a Short's button area); fix one, Check again; Export and Publish: the folder holds the video,
    metadata.json and description.txt. YouTube (after your app registration, item 63 a): Set up the app keys, Sign
    in (your browser opens Google's page), publish privately; the video appears in YouTube Studio as private with
    its chapters and thumbnail; Cancel during an upload, then Retry continues. TikTok likewise (private until the
    audit). Write with the model fills title / description / tags for editing. Remove the extension: nothing left.
127. Phase B, vision and the self-checking critic: import a talk with a face and add a caption over the face, a
    title over a black part, two titles on top of each other and, in a Short, a caption at the very bottom; run Auto
    Edit > Polish (or Complete Edit): the review lists Vidu's own fixes (the caption moved off the face, the title
    moved to the first picture, the titles apart, the caption out of the button area) with their reasons; the Why tab
    shows the frames it looked at. Play the timeline while the background analysis runs: it pauses. Model Settings:
    the Vision row says "no vision model" on this PC (the detectors do the work); with a paid key, the frames notice
    appears once before any frame is sent. Help > Run Self-Test: the vision part passes.
128. Phase C, skills and the team: Window > Skills lists the five Cutroom skills, each with its switch; open Bayan
    etiquette's SKILL.md; on a Bayan with a verse, Auto Edit > Clean a Talk with the skill on and off - with it on the
    pause after the verse stays and no music goes under it. Install a skill from a .zip (Export one, Remove it,
    Install the .zip back). Learn > Export Style as Skill...: the style appears as a skill. Learn > Compare Skill and
    Team Results (A/B)...: choose A, B or same for each of the ten pairs (Phase C's gate). With a paid key, tick
    Team in the Auto Edit panel and run Documentary: the Why tab shows the Director's choice and each role's steps.
129. Step 16, the daily tools (batch 1): the Properties panel sits right of the monitor in Editing; click a clip and
    drag Scale left and right (the monitor follows while dragging; one Ctrl+Z undoes the whole drag); type a Start
    such as 0:10:00 and press Enter; select two clips and set Gain once for both. Click the playhead box under the
    timeline, type 1:30 and Enter. Settings > Preferences > Time display: Seconds - every time field changes.
    Under the monitor: Marker, Mark In, Mark Out, Go to In / Out, Loop (Play repeats the range), Lift, Extract, Save
    Frame. On a talk: put the playhead in a pause and press Q, then W; click an empty space between two clips (it
    lights up) and press Delete; Sequence > Close All Gaps; Ctrl+Shift+K cuts every track at the playhead. In the
    Graphics workspace click Templates, then a clip: the Properties panel comes to the front.
130. Step 16, batch 2 part 1: the Captions workspace shows the Captions panel - on a talk with captions, click a line
    (the playhead goes there), press its play button (the line plays and stops), change a word, split a caption at
    the cursor, merge two, Find and replace a word in every caption, Export SRT. Press T, click the picture and type
    a title, Enter: it appears at the playhead, the Text panel in front - change its size, fill, stroke and shadow.
    On the timeline: click a header's V1 / A1 tab (the target), the lock, eye, M and S; double-click a track name to
    rename it; drag a row's lower edge to make it taller; Alt+wheel; the Master row's volume changes the export's
    level. Visit every workspace and come back to Editing: it shows only its own panels.
131. Step 16, batch 2 part 2: in Editing, open the Transcript tab beside Properties on a transcribed talk - the words
    show in paragraphs, the spoken word lights up while playing, click a word (the playhead goes there), select a few
    words and press Delete (they are cut out; one Ctrl+Z puts them back), "Remove pauses longer than" shortens the
    pause chips, Find selects, Make captions turns the selection into captions. The meters beside the timeline move
    while it plays and show the loudness. In the Audio workspace the Sound panel is in front: click a music clip,
    choose Music, drag Level (heard while playing), press Auto-match (it measures, then sets the level - one undo),
    try Repair and Ducking. Removing several ranges at once never cuts a protected recitation.
132. Protected Source Ranges (switched on 12 November 2026): select a Bayan clip, Auto Edit > Protected Source
    Ranges..., press Add Detected Recitation on a transcribed recitation, correct an edge, add a range by hand,
    remove one, OK (one undo). Then Find Pauses / Clean Up Speech / Delete in the Transcript over the recitation:
    nothing of it is cut. (This is the hands-on part of sign-off items 4 and 6 above.)
133. The small things of 12 November 2026: (a) on a talk longer than 15 minutes press Zoom to Fit, then Ctrl+wheel
    over the timeline: it zooms in step by step, the time under the mouse stays under the mouse, and the zoom slider
    follows. (b) Auto Edit > Model Settings > Test API Key: with your Claude key it says the key works and how many
    models it lists; without a key it says where a key comes from. (c) Learn panel > Style DNA on a learned style:
    From the Reference fills the targets, change one, Save as New Version, tick Use in Auto Edit and run Auto Edit:
    the plan follows it. (d) In the Captions panel, Find a word typed with Urdu letters in captions Whisper wrote
    with Arabic letters (and the other way round): it is found; with Match case only the exact spelling is.
    (e) Sequence > Transcribe Media Offline on a talk with a long silence or a naat: no invented lines in the
    silence (the voice-activity model is fetched with a speech model).

The master plan's completion test is: on Windows, create a sequence from two local
clips, trim and reorder them, close/reopen the project, and export an MP4 whose
cuts and audio match preview; verify recovery and retain Media Bin deduplication.
Automated evidence is listed separately from the still-required visible app test.

The supplied Revision 4 plan reports previous Windows success for duplicate
import, trim/audio export, save/reopen, two-clip export and crash recovery (T01).
Those are retained as plan-reported evidence; they were not repeated manually
in this session. The expanded Module 1 controls and Module 2 Basic workflow have
new automated evidence below, while their visible Windows acceptance stays open.

## Auto Edit enablement gates (Module 5 - the six sign-offs stay PENDING)

Owner's decision of 12 November 2026 (question 1, option A): the manual
protected-recitation editor (Auto Edit > Protected Source Ranges...) is
switched ON now and says in its dialog that these checks are pending. The two
other actions (Analyze Selected Source Activity, Draft a Short) stay disabled.
Review First is removed (AI edits apply directly with a checkpoint), so the old
items 4 and 6 were replaced by the owner's two new checks below. NONE of the
six is signed off until the owner checks it personally on Windows:

1. Protected source ranges survive analysis -> draft -> render: decoded output
   contains every protected frame (fractional 29.97/23.976 and phone VFR),
   checked frame-accurately on three real recordings.
2. Long-form sync: a 30-60 minute real dialogue recording keeps lip sync
   within one frame at start, middle and end after drafting and export.
3. Cancellation: cancel during probe, analysis and draft preparation on a long
   file; app stays responsive, no partial project or media is written.
4. Direct AI edit and its checkpoint (replaces "approval invalidation"): run an
   AI edit on the open timeline, then restore the checkpoint made before it;
   the timeline is exactly as before the AI edit. [ ] pending (automated half: tests/test_direct_apply,
   9d7fdbd)
5. Content review: on three of your own recordings, the Short / Bayan /
   Extraction proposals keep the important speech (your judgement), and the
   activity analyzer is labelled as loudness activity, not speech recognition.
6. Protected recitation survives a direct AI edit (replaces "Review First
   run"): mark or detect a recitation in Protected Source Ranges, run an AI
   edit on the open timeline, and play the recitation - nothing of it is cut.
   [ ] pending (automated half: tests/test_direct_apply, 9d7fdbd)
Items 1-3 and 5: [ ] pending. After all six: enable the two remaining actions
and re-run the full suite plus the native smokes.

## Automated checks

### Current heavy-render performance increment

- Prior staged timing/cache-safety changes are preserved; HEAD remains `33ad926`.
  No staging or commit action was attempted. One shared, capped filter-worker
  change retains corrected renderer-5 graph/time/alpha behavior and fallbacks.
- Four frozen sequential matched runs per setting: **16.779 ->9.803 s** median
  heavy 2 s preparation, **41.58%** less elapsed time. All graphs and decoded
  video/audio/timestamps match exactly; original source hash is unchanged. The
  old 31.093 s median was not reproduced; its variance is still unexplained.
  This does not meet real-time acceptance or prove all hardware/workloads faster.
- **22 focused tests passed /44.379 s**, including 54 bit-exact paused/playback
  references, new multiframe straight-RGBA/effect-order tests and actual fractional
  PNG/MP4 picture/audio/timestamp comparisons against one worker. Full regression:
  **183 passed /182.884 s**, offscreen, after frozen benchmarks; tolerances are
  unchanged and all prior tests remain.
- Fresh ten-minute synthetic source-relative maxima: **33.833/.458/33.667 ms**
  for 29.97 CFR/23.976 CFR/29.97 dropped-frame VFR, each within one frame +1 ms.
  This accounts for input offsets; it does not establish continuous dialogue sync.
- Fresh warm offscreen paint p95 **10.48 ms** /30; 34/35 reuse-heavy hits. Visible
  Windows/audio review, real camera/phone/dialogue and protected decoded coverage
  remain pending. Auto Edit stays disabled. Motion expansion and broad renderer
  changes are deferred. See performance plan and `benchmarks/regression-*.json`.

### Latest shared sampling/cache-safety increment

- **181 passed /325.173 s**, offscreen. All 54 unencoded full-graph/paused pairs
  match bit-for-bit with CFR/VFR, 30000/1001/24000/1001, animation and off-grid
  cuts. Rounded 17 ms cannot activate a clip before an actual 16 2/3 ms sample;
  10-bit input retains the reference fallback. Verified tick seeking equals
  original-In pixels, probes once/version and rejects replaced-file hints.
- Clear Preview Cache resets PNGs/playback/hints and persists new namespaces.
  Source pins survive restart and case aliases. Imported cache PNG/MP4 bytes,
  project data and unrelated files remain intact. Retired renders cannot
  republish after clearing, and pinned files are not reused as editable cache.
- Source-relative timing accounts for actual input PTS/audio onset, keeping the
  original VFR dropped-frame fixture and the same error bound. Six-second
  mapping error <0.5 ms; ten-minute synthetic checks stay within one frame +1 ms.
  This does not repair intrinsic input sync or establish real-dialogue acceptance.
- Renderer-5 final benchmark: 30 offscreen warm paints p95 **36.33 ms**, 34/35
  hits on an intentionally reuse-heavy trace; equivalent requests spawn no new
  FFmpeg process. Heavy two-second playback median **31.093 s** (three runs,
  22.342–41.243 s): performance acceptance remains open. Original fixture hash
  remained unchanged. Raw evidence: `benchmarks/m2-clock-final.json`.
- **Still pending:** visible Windows/audible/content review and exhaustive
  protected decoded coverage. Auto Edit remains disabled. Existing V2 Windows
  checklist below applies; also clear/restart with imported cache media and
  confirm edited/source files remain intact. No later module is declared complete.

### V2 M3 exact color path and preserved fallback

- **174 tests passed / 179.436 s**, offscreen. Independent-channel LUT raw
  RGBA is bit exact against the existing evaluator; alpha/edges/backgrounds and
  animated layered PNG/MP4 comparisons pass. General mixed-color matrix prototype
  was rejected at mean error 2.85075 >0.5; the failing case stays on/tested through
  expression fallback. No tolerance/quality reduction was used to adopt it.
- Matched saturation-1 case, 3 runs each: playback median 8.978 ->7.380 s for
  2 s; combined paused 342.75 ->321.47 ms. Original saturation-.8 heavy playback
  still ~14–16 s. Rejected synthetic 1080p/4K results are not shipped LUT evidence.
- Source integrity: imported cache PNGs survive eviction; owned legacy frame
  files obey count/byte budgets. Existing cancellation/output protection passes.

#### Short V2 Windows review — pending, not performed

1. Launch, open an existing saved project, and seek/undo/reopen at a fixed visual
   frame. Change invisible markers and audio gain: paused pixels should reuse
   while playhead/UI labels update. Re-prepare playback and LISTEN to the gain.
2. Change crop, mask, layer order/visibility, transform keys, text/font, preview
   size and Fast Preview; each real picture change must update. Rapid seeks/edits
   must never show an older request after the newest. Replace a disposable source
   copy externally and verify refresh, with original media intact.
3. Set 30000/1001 and 24000/1001; save/reopen/export Match Sequence. Check cuts,
   flash/clap/dialogue at start/middle/end on real phone VFR and long footage.
   Accurate decoded protected-range coverage/paused boundary agreement remain
   engineering gates as well as human content review; synthetic tests are limited.
4. Compare exposure/temperature/contrast with saturation 1, then saturation .8,
   mask and animated transform in paused preview and export. Both must retain
   intended appearance; the mixed case may prepare substantially slower.
5. Cancel import/probe, preparation and export while running; confirm responsive
   retry and preservation of sources/old outputs. Confirm normal Auto Edit actions
   stay disabled. Review/report visible and audible evidence separately.

### V2 M2 timing/safety foundation

- Full discovery: **172 passed / 168.333 s** (170 production/timing regressions
  and two isolated M3 prototype cases). Final focused 16 passed / 3.060 s.

- Schema 3 adds exact ratio FPS while reading schema 1/2 integer projects;
  Sequence/Export and timeline stepping retain exact rates. Original source,
  protection, edit and keyframe clocks stay milliseconds. See TIMING_CONTRACT.md.
- Actual CFR 30000/1001, CFR 24000/1001 and VFR-source exports: six-second
  start/middle/cut/end flash-and-tone errors at most 5.596 / 14.104 / 33.463 ms,
  respectively, within one project frame plus 1 ms measurement resolution.
- Real ffprobe cancellation and both-pipe saturation/timeout/reaping checks
  pass. Import/relink/draft now pass their cancellation token to the probe.
- The tight QTest wait-loop reproduces long test-worker delays; Python-yielding
  polling reduces the same worker to ~166–182 ms over three runs. Sanitized
  measurements are retained; this is not a Windows visible-app speed claim.
- Pending: long dialogue drift, exhaustive VFR/decoded protected interval and
  paused/playback boundary equivalence, physical Windows video/audio review.
  M2 as a whole is not complete and Auto Edit stays disabled.

### V2 M1 visual frame cache

- 166 regression tests passed in 165.700 s offscreen, including six new cache
  tests with exact cached-vs-uncached PNG comparisons, stale work rejection,
  boundary/VFR source/animation invalidation, source replacement, eviction and
  undo/redo/save/reopen. Audio gain reuses pixels while rendered playback
  amplitude changes and its audiovisual key invalidates.
- Isolated 360p trace: one FFmpeg process for 35 deliberately equivalent
  requests; 30 warm offscreen paint samples p95 7.56 ms. Heavy 2 s playback
  preparation remains ~15.11 s median / 3 runs. See performance plan/raw JSON.
- Pending Windows checks: visible cached seek/undo/reopen updates with correct
  playhead labels; audible gain changes after re-preparing playback; fonts/media
  replacement; real phone VFR and long dialogue sync. Auto Edit stays disabled.

### Revision 5 — measured static-effect performance checkpoint

- Full suite: **160 tests passed in 157.000 s**, offscreen. Three new tests
  cover the static-geometry optimization/fallback and rendered comparison to
  legacy color / constant-animation transforms, with mean RGB error <0.5/255.
- On the local real-footage benchmark (360p, three paused samples per case),
  combined paused-frame median fell from 751 to 435 ms. A single two-second
  playback render fell from 33.73 to 15.98 s. These are workload-specific
  measurements, not real-time or visible Windows acceptance claims.
- Both preview caches include a renderer-version fingerprint. Project effect
  data, original-media use, output settings and the shared graph are preserved.
- See `PERFORMANCE_IMPLEMENTATION_PLAN.md` for method, existing architecture,
  next measured bottlenecks and unimplemented proxy/persistent-decoder gates.

### Revision 5 — gated Auto Edit review checkpoint

- `tests/test_auto_edit_review.py` and extended `tests/test_planner.py` cover
  source-protection undo/redo, old schema-1/2 defaults, malformed approval
  rejection, editable source-time ranges, keep/reject, protected omissions,
  Keep Full Source, cancel/no-write behavior and approval persistence.
- A reviewed 1.5 s synthetic-video draft was saved/reopened, rendered to a
  paused PNG and exported to MP4; duration was checked with ffprobe.
- Full discovery: **157 tests passed in 170.465 s**, offscreen, including the
  previous effects, preview/export and recovery regressions. No dependencies
  were added. This does not replace visible or audible Windows acceptance.
- **Still gated, not complete:** the three Auto Edit actions remain disabled.
  Source protection and approved decisions are stored with the project; the
  approval is historical and does not lock later manual timeline edits.
  Fractional/VFR boundary accuracy, detailed A/V sync, content review and visible
  Windows use still require acceptance evidence. Current-schema loading of old
  projects is tested; older executables do not understand the new source field.

| Check | Result / evidence |
| --- | --- |
| Project/editor operations | PASS - 24 tests: split/source mapping, source trims, cross-track moves, adjacent reorder, ripple trims/splits, snapping, locks, undo/redo/dirty tracking, sequence settings, path/case duplicates, same names in separate folders. |
| Project saves and recovery | PASS within the project tests: versioned roundtrip, invalid schema rejection, relative/missing references, atomic failed-save preservation, source protection, rotating/corrupt recovery, relinking without timing changes. |
| Real offline rendering | PASS - 6 FFmpeg tests: two-clip cut and tone timing, nonzero source in-points, original A/V stream offsets, preview/full agreement, multitrack picture/still/audio, gaps, mute/hide, 44.1-to-48 kHz audio, rotation metadata, damaged/missing/HDR feedback. |
| Render safety | PASS within rendering tests: cancellation, no leaked progress reader, failure/racing output preservation, source hashes unchanged. |
| Timeline interaction | PASS - 7 Qt offscreen tests: selection/seek/frame step, move/trim signals, locks/placeholders, snapping enabled/disabled. |
| Core UI integration | PASS - 9 Qt offscreen tests with real generated media: asynchronous import, original duplicate behavior, read-only columns/tooltips, picker cancel, edit controls, save/new/open, recovery copy, relinking, damaged-file retry, final-probe cancellation, worker release, overwrite refusal, retry protection. |
| Preview/export snapshot | PASS within UI tests: actual cached preview and MP4 export; export retains its original 2.0-second timeline snapshot while the editable timeline is changed to 1.6 seconds; audio and full 320x180 test resolution remain present. |
| Application entrypoint | PASS - actual main.py launches the English application, creates the window, enters the Qt event loop, and closes cleanly offscreen. |
| M1 additions / M2 data | PASS - 14 `test_effects_project.py` cases: schema1-to2 migration, validated effects/graphics/keys, source ranges/names, markers, slip/roll/slide/ripple trim, exact animation continuity through cuts, signed key clocks, independent graphic rename/content undo. |
| M2 real pixels | PASS - 7 `test_effects_render.py` cases: crop/transform/anchors/alpha, masks/feather/invert, color/blur/fade, effect ordering/bypass, hold/eased/moving/offset animation, editable graphics, full/lower-resolution placement and the B-roll+mask+color+animated-title workflow. |
| New visible controls (offscreen) | PASS - 7 `test_effects_ui.py` cases: source rename/search/range/dedup, stack parameters/order/copy/paste/bypass, keyframe editing including trimmed negative local times/interpolation, graphic edit/name/reopen, schema1 load, fast-preview routing and real menu shortcut/text-field isolation. |
| Commands / layout | PASS - 6 `test_commands.py` cases: conflicts including prefixes, scopes, text/spin typing protection, action enablement, preset/restart/reset and invalid workspace recovery. |
| Runtime capabilities | PASS - 4 `test_capabilities.py` cases: missing tools/errors/cancel, advertised hardware kept disabled, and a real tiny software libx264 operation check. No GPU acceleration benchmark claimed. |

The final combined run passed **84 checks in 126.341 seconds** across nine test
files, including all 46 previous Core regression checks. The command is:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

## Module 2 integration (this session)

| Check | Result / evidence |
| --- | --- |
| Paused live frames | PASS - `test_live_frame_ui.py` (4): a stale timeline after edits/seek shows a single-frame render of the same graph through `LivePreview`; paused edits never call `render_project`; the updated frame is presented with a latency readout. Engine reference `test_live_frame_engine.py`: paused frame ≈ 0.20–0.22 s vs 0.71 s / 2.33 s playback renders (2 s and 8–10 s clips). |
| Batch timeline drops | PASS within the same file: bin-to-timeline multi-source drop places all clips sequentially as ONE undo step; audio-on-video-track and locked-track drops are rejected with no change. Exporter-file drops are validated in `test_drag_drop.py` (7 widget cases). |
| Export settings dialog | PASS - updated `test_core_ui.py` cases: the dialog confirms an existing target before export (decline writes nothing), `export_mp4`+retry keep the original snapshot when the timeline changes afterwards; `test_effects_ui.py` export keeps full effects and sequence dims with `High` preset; `test_export_settings.py` covers validation and a real vertical CRF 18-vs-28 comparison. |
| Canvas metadata and framing | PASS - `test_canvas_ui.py` (2): Source/Canvas/Clip Scale/Fit/Viewer Zoom values are disjoint; 1920x1080 in 1080x1920 gives auto-fit 0.56 / fill 1.78; bounds polygon matches engine geometry; Fit/Fill/Reset each one undo; persistence across reopen; viewer zoom never changes project data. |
| Workspace defaults | PASS - `test_workspace_ui.py`: proportional 57/43 and 30/70 first-show splits on a 1280x720 window; a second show does not reset user changes. |
| Full suite | PASS - **108 tests in 135.194 s** (`discover -s tests`, offscreen). |

Visible Windows verification of all new behavior remains open (see below).

## Required Windows app checks

The prior T01 subset is reported as successful in the supplied plan. The rest
of this checklist remains **NOT YET VERIFIED manually**, and none was rerun in
this session. Use disposable copies for moves/deletes or force-close checks.

1. **Launch and display:** run `.\.venv\Scripts\python.exe main.py`. Confirm
   readable English labels, dark layout, resizing, tooltips, and display scaling.
2. **Bin regression:** import real video/audio/images in a multi-file selection;
   repeat the import and confirm one entry per resolved Windows path. Import
   same-named files from two folders and distinguish them by tooltips. Cancel
   the picker; check rows remain unchanged. Include Unicode and spaces in paths.
3. **Source monitor:** play a real 30-60 second clip with audible sound, pause,
   seek repeatedly, frame-step, change volume, and preview an image/audio-only
   source. Check for codec failures and usable seeking.
4. **Master-plan two-clip workflow:** append two local clips to V1; trim both
   source ranges, use Move Earlier/Later to reorder, split a clip, drag/trim edges,
   move between compatible tracks, test snapping and undo/redo. Save, close, and
   reopen. Confirm exact names, tracks, cuts, ranges, and order.
5. **Multitrack and ripple:** add separate audio and a V2 shot; prepare preview.
   Check V2 priority, alpha revealed by crop/masks/graphics, sound mixing,
   black/silent gaps, mute/hide, track
   locks, and synchronized ripple deletion. Invalid overlaps/locked edits must
   explain the problem without changing the project.
6. **Quality and offline export:** with Wi-Fi off, switch Auto/360p/540p/720p/Full
   on the same edit. Auto's active level is shown; manual selection stays fixed.
   Export an MP4, open it in a separate Windows player, and compare each cut,
   picture placement, duration, and audible sound against the timeline preview.
   Confirm the exported resolution follows Sequence Settings at every quality.
7. **Recovery after force-close:** save a project, edit it, wait for an autosave
   (default60s or select15s), then force-close the app. Relaunch; restore the
   offered snapshot as a copy. Verify edits return and the original manual save
   is intact. Also restore an older snapshot from File > Recovery Snapshots.
8. **Relink:** save and close; move a disposable source copy, then reopen. Confirm
   bin/timeline placeholders retain timing. Relink to the moved copy and verify
   playback/export and exact clip timing. Too-short/wrong-type replacements
   should be rejected without losing the existing edit.
9. **Failure handling:** cancel an export and retry; try an unwritable output or
   replace a disposable existing MP4. Confirm clear feedback, responsive UI, no
   damaged completed output, and no modified sources. Refuse an overwrite of a
   final filename that already exists even if it was entered without a suffix.
10. **Media integrity and performance:** check phone variable-frame-rate footage,
    mixed frame rates and audio sample rates, portrait/rotation metadata, and
    Rec.709 color. HDR PQ/HLG must show the unsupported/conversion warning. Test
    repeated seeks and sound sync near the end of a longer recording on the i7;
    record prepare/render time and memory. Auto fall-back and sustained playback
    have not been established by short synthetic fixtures.

## Module 2 Basic Windows workflow (pending, not yet performed)

11. **Drag-and-drop:** drag real files from Windows Explorer into the Media Bin,
    then drag selected bin rows onto a track. Multi-select drops must land
    sequentially as one undo step; Esc must cancel a timeline drag; dropping on
    an occupied/range or locked/incompatible track must explain and change
    nothing.
12. **Live paused updates:** with playback not prepared, seek and change Gaussian
    Blur radius on a 1–2 s clip and an 8–10 s clip. The paused frame must update
    without playing; record the status-bar latency for each clip; Play Timeline
    still rebuilds playback separately.
13. **Canvas and framing:** open a 1920x1080 clip in a 1080x1920 sequence; check
    the metadata strip shows distinct Source/Canvas/Clip Scale/Fit/Viewer Zoom
    values, the dashed bounds overlay matches the draw, Fit/Fill/Reset Transform
    behave as named, and zooming 200 % leaves framing and export unchanged.
14. **Export settings:** Export with a custom vertical output (High and Small
    presets), confirm the filename/destination/Save dialog/pass and measured
    quality difference; cancel mid-render, retry, and confirm a declined
    overwrite writes nothing.

## Known implementation choices

- Timeline previews are prepared cached MP4s using the export renderer. This
  favors preview/export agreement but may take time after an edit; an MLT
  interactive backend was not evaluated in this milestone. Neither its Python
  module nor `melt` executable is installed in the current environment.
- After edits when playback is not prepared (or became stale), the monitor now
  shows a per-frame render of the same graph (LivePreview) instead of a stale
  frame; `prepare_timeline` still builds the full cached MP4 for playback.
- Media without effects retains the prior opaque fitted frame; crop, transforms,
  masks and generated graphics can reveal lower layers. This is basic alpha
  composition, not the planned blend/matte/nested-composition toolset.
- This iteration implements Module 2 Basic's first workflow; advanced speed,
  transitions, color/scopes, parenting/nesting, tracking/VFX and 3D remain future
  work in the [capability register](CAPABILITY_REGISTER.csv).
- The current source is Downloads' `Cutroom-Local-Full-Video-Editor-Master-Plan
  (1).md`, Revision 4. M1 extensions can be delivered alongside M2-M8 as that plan
  states. The file is not copied into the workspace root.

## New Module 1 / Module 2 Windows workflow

1. Open a copy of a previously saved Core project. Rename/search an imported
   source, set a source In/Out range, add it, and repeat the original import.
   Confirm its path/duplicate identity and existing clip ranges stay intact.
2. Exercise slip, roll and slide on contiguous clips with spare source handles;
   ripple-trim with separate sound and locked tracks. Check expected ranges,
   undo/redo and matching exported cuts. Add/remove named markers and use J/K/L
   while the timeline has focus. Backward monitor shuttle is silent.
3. Change a shortcut, try a conflicting binding, save/load a preset and restart.
   Verify restored geometry/splitters and bindings. Type Delete/Ctrl+B/J/K/L in
   a text field; the timeline must not change.
4. On a short multi-shot sequence, add B-roll to V2, an ellipse/rectangle mask
   and a Basic Color effect. Check crop, position, scale, rotation, anchors,
   opacity, feather/invert, blur and fades against the intended visible result.
5. Add a free higher Video track, then Add Text / Lower Third. Use mixed Urdu,
   Arabic and English with a known installed font. Check shaping, diacritics,
   wrapping and alignment at real preview sizes. Add a rectangle/ellipse and
   verify transparent regions reveal footage beneath.
6. Add Transform X or opacity keys at two clip-relative times with hold, linear
   and ease-in/out. Select and update an existing key; its mode/time must stay
   correct. Trim/split, edit a key listed before the new clip start, undo/redo,
   save and reopen. Rename/edit the graphic after reopen.
7. Reorder and bypass effects, copy/paste a stack to another clip and verify
   independent IDs/values. Toggle Fast Preview to compare bypassed and processed
   looks. Export while Fast Preview is on; export must still use the full saved
   enabled effect stack and full sequence dimensions.
8. Compare exported frames/audio with the processed timeline preview at 360p,
   540p and Full. Logical positions, masks, animation timing and color intent
   should stay consistent. Disabled effects should stay disabled in both.
9. Run System Capabilities. Software operation must be distinguished from
   advertised GPU codecs; untested hardware must remain disabled. Test a short
   1080p software export on the baseline PC, then real phone VFR and a longer
   effects project. Record render time, seek lag, memory/cache use and A/V sync.
   These workloads and acceleration remain unmeasured.
134. AI edits apply directly (12 November 2026): open a talk, Auto Edit > Complete Edit... > Clean a talk: the
    changes appear on THIS sequence with a sentence in the status bar, no review window; Ctrl+Z takes them all
    back. Make another edit by hand, then Auto Edit > Restore AI Checkpoint...: the project returns to the moment
    before the AI edit (and Ctrl+Z undoes the restore). Auto Edit > What Changed and Why... lists the reasons.
    Complete Edit > Daily Short: a NEW vertical sequence appears; the long one is unchanged. Then: the Templates
    grid (search, a category, double-click a starter), the wrench beside Snapping (switch off thumbnails), a
    clip's fx badge (Picture and Motion opens), Transcribe Offline's Quality: Draft / Accurate.
135. The everyday tools of 12 November 2026: File > Home... (New Landscape / Shorts / Square; recent projects)
    and File > Open Recent; markers - press M, double-click the flag in the ruler, give it a colour, a length
    and a comment; Shift+M / Ctrl+Shift+M jump; the tools beside Select / Razor / Type: A (Track Select), B
    (Ripple Edit: drag an edge), N (Rolling Edit: drag a cut), H (Hand), Z (Zoom, Alt+click out); the Media Bin's
    columns button, a click on a column title to sort, the header with the picture and facts, and the picture
    grid with its size slider.
136. 12 November evening: start a new project and drag a phone video (vertical) onto the empty timeline - the
    timeline becomes 1080 x 1920 by itself, nothing asks first; Ctrl+Z puts it back. Window > Effects & Presets:
    search "blur", double-click Gaussian Blur with two clips selected (both get it, one undo), drag Warm look
    onto a clip, star a favourite.
137. 12 November night: double-click a Media Bin item - it plays in the Source monitor; press I and O, then
    Insert. Picture and Motion: every effect as a section; animate Scale and see its lane, ◀ ◆ ▶, right-click a
    key > Easy Ease. Export Media: the name is "Project - date.mp4" in the project's folder; export twice and
    choose Keep both. Auto Edit on a new video: choose Local / Paid / Mixed and a budget. Help > Save a Crash
    Report...: read the list of files, save the ZIP.
138. 12 November, late night: Render Queue - add two exports, pause, move one up, close Cutroom and open it again:
    the queue is still there. Transcribe a talk with a long silence: the "Lines Left Out" window lists what was
    left out; restore one. Sound panel on a music clip: Nasheed Folder..., Islamic video on, Fit Nasheed (quiet
    under speech, silent under recitation). Complete Edit: choose Direct Final Export - the edit and an export.
    Import an MP3 with cover art and an .ogv file.
139. 13 November, night: Learn > Learn Style from Many References... with 3 videos and a picture (a note about
    10-15), Save as Style..., Export Style Package... and Import it again (a font warning when one is missing).
    Publish panel: Instagram shows "Waiting for your Meta accounts"; Get it ready, Approve - a folder with the
    9:16 video, caption.txt and how-to-post.txt. Auto Edit > Model Settings: Cutroom local model shows the
    installed model; Test Connection says it starts by itself. Sound panel: De-ess and Even Out Speakers on two
    clips (one undo); Editing Tools > Sync by Sound on two recordings of one talk.
140. 13 November, later: Auto Edit > Find Shorts... on a talk (tick two, Make Shorts: two vertical sequences).
    Editing Tools > Quran Verse Captions... on a Bayan clip: certain verses as captions, uncertain ones as
    orange markers, the recitation protected. Export a video with a cut through a word: the audit warning shows
    the finding with "Fix:" and a <name>.audit folder of frame pairs. Picture and Motion > Put Behind the
    Speaker on a title over an isolated speaker. Style DNA panel: Look > cinematic, Save as Style. Auto Edit >
    Model Settings > Test API Key with a key. Set Up Local AI shows this PC's memory and graphics card and warns
    for a model that will not fit. A failed plan offers Try Again.
141. 13 November, early morning: Editing Tools > Speed Up Quiet Parts... on a talk clip (tick pauses: they play
    faster, the speech is untouched, one Ctrl+Z restores). A clip at 50 % speed with "blend" and with "flow"
    plays smoothly and exports the same. Import a Lottie .json or .lottie file: it plays over the video with
    transparency; a file with text layers says what is not drawn. Picture and Motion > Chart... / Counter... /
    Callout... / Kinetic Type... each place one item (one undo). Auto Edit > Assemble from Script with a script
    and two takes per line. Close Cutroom during a Complete Edit, reopen: Resume Complete Edit skips the finished
    steps. Type "remove pauses" (and in Urdu) as a quick command; hold push-to-talk and say it. The captions
    panel's Re-time Words puts each word on its sound.

142. 14 November: start a long export, then end Cutroom in Task Manager (End task): ffmpeg.exe is gone from
    Task Manager a moment later too. Start Cutroom again: it offers the crash report once. In the review,
    journal-tail.txt lists your last commands with at most three words of any text, and no file paths. Help >
    Extensions: AI Template Studio 0.2.1 installs on Cutroom 0.7.

143. 14 November: import a phone HDR video: it looks as before (natural). In the Media Bin, select it and
    press Colour (the palette button): choose "ACES 2.0 film look" - darker mid-tones, softer highlights;
    Ctrl+Z goes back. If you have a camera log clip (S-Log3, V-Log, Apple Log, D-Log), choose its log: the flat
    grey picture gets normal colour, and the export looks the same as the Monitor.

144. 14 November (your answers, part 1): in Auto Edit > Voice-over, type Bismillah or "Alhamdulillahi rabbil
    alamin": it is made; type a longer verse: it is refused. Run Complete Edit on a talk: chapters appear (one
    Ctrl+Z removes the whole edit). Import a recording made in an echoing hall: Cutroom asks "Reduce Echo now?".
    Export a 720p phone video: it comes out 1080p. Sound > Voice denoise works without choosing a model file.
    Clean Up Speech: the "Filler heard" rows start ticked. Publishing > Folder: three thumbnails in the folder.

145. 14 November (fonts): an Urdu caption shows in Nastaliq (Noto Nastaliq Urdu) on any PC; a Quran verse caption
    uses Amiri Quran; a new map writes place names in English; the Fonts list shows Gulzar, Noto Naskh Arabic,
    Amiri and Noto Sans.

146. 14 November (Quran and nasheeds): Find Shorts on a Bayan with a recitation near a Short's edge: the Short grows to
    hold the whole recitation (or leaves it out, with a note). Quran Verse Captions > Only the recited part: untick
    words of the Kanzul Iman line; the caption shows only the kept words. An English caption track shows a verse as
    "(Surah ... 2:255)". Background nasheed on a long talk: very quiet under speech, it stops before a recitation
    and goes on after it. Generate B-roll Picture with "the Kaaba at night": refused.

147. 14 November (music and captions): import a song from the YouTube Audio Library: Cutroom asks where it is from;
    paste its credit; Publish puts the credit in the description. Editing Tools > Remove Background Music... on an
    old clip with music: listen - the voice stays, the music goes, a recitation part sounds as recorded. Urdu
    captions with harakat no longer split too early.
