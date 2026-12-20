# Viral Shorts hooks

## When to use
A vertical Short, Reel or TikTok (1080x1920, under 60 seconds) cut from a longer talk, Bayan or podcast; the goal
is Daily Short. The passage is usually on the timeline already as a few clips (one per sentence or thought).

## Instructions
1. The hook: the first 3 seconds decide whether people stay. Find the most surprising, emotional or useful line
   in the transcript (a strong claim, a question, a number, a turn) and make it the first thing heard. A slow
   opening ("today we will talk about...", greetings, the speaker's name) is not a hook: remove that clip with
   clip.remove (ripple: true) or move the hook's clip to the start with clip.reorder (direction: -1, once per
   place it moves up). Plan these steps first: they keep the clip ids valid.
2. Punch-in zooms on emphasis: on the clip that carries the hook and on the clip with the key line, a jump zoom
   with clip.transform (values {"scale": the clip's normal scale x 1.15, "x" and "y" to keep the face centred
   above the captions}); a clip whose zoom is animated gets clip.framing (mode "reset") first. The other clips
   keep the normal framing (the face centred). Never two punch-ins in a row, at most one every 3-5 s.
3. Cut every pause: one timeline.extract_many that shortens every silence longer than about 0.4 s to 0.3 s
   (150 ms kept beside each word), inside sentences and between clips, and removes the silence before the first
   word and after the last. Ranges are timeline times after the steps before it, in order, not overlapping.
4. Word-pop captions: after the cuts, one captions.insert_template for the whole Short on the final timeline.
   Cues of 2-4 words (at most about 20 characters), each until the next one starts, at least 0.9 s:
   [start_ms, end_ms, "text", [[word start, word end, "word"], ...]] - the words' times make the pop exact.
   Payload {"graphic": {"kind": "text", "text": "Caption", "x": 90, "y": 1290, "width": 810, "height": 200,
   "font_size": 72, "bold": true, "alignment": "center", "stroke_width": 6, "stroke_color": "#000000",
   "highlight_color": "#ffd400", "highlight_animation": "pop"}, "effects": []} on a 1080x1920 frame: big and
   centred, below the speaker's face and above the platform's buttons (the bottom fifth).
5. Under 60 seconds: if the passage is longer, remove the weakest sentence (clip.remove, ripple) rather than
   speeding the speech up.
6. A loop-friendly ending: end on the last word of a strong line, with no goodbye, no "subscribe" and no fade to
   black, so the restart flows back into the hook. Cut the dead air after the last word (in the same
   timeline.extract_many, up to the end).

## Do
- Keep the speaker's face in the middle of the frame; captions sit below it.
- Use the speaker's own words for any on-screen text; short and readable at a glance.
- A Short from a Bayan keeps every verse and quotation whole and calm (no zoom, no pop on them).

## Don't
- No brand intro or title card before the hook (Cutroom moves an intro after it).
- No captions or graphics in the bottom fifth or on the right edge (the platform's buttons).
- No transitions between clips: hard cuts only. No speed ramps on speech.
- No zoom or punch-in on Quran recitation or Arabic quotations.
