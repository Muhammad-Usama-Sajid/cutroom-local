# Documentary storytelling

## When to use
A documentary, explainer or story video: a narration (voice-over) over footage or photos, often with interview
clips. The goal is Documentary, or Polish on such a video. Not for a talk filmed in one shot (use the talk goals).

## Instructions
1. Read the transcript first and find the story's beats: the hook (the most striking moment or question, in the
   first 10-20 seconds), the context (who, where, when), the turning point(s) (where something changes: a
   decision, an order, a discovery, a loss) and the resolution (what it means now, often a witness speaking).
2. Chapters: one marker.add per beat, at the cut where the beat starts, the first at 0. Name it by the beat and a
   few words of the story: "Hook: the cold came early", "Turning point: the order", "Resolution: they
   remember". YouTube needs at least three chapters, each at least 10 seconds long; three to six is right.
3. Titles at act changes: where the story enters a new act (a turning point, the resolution), a short title of
   2-5 words with graphic.add on a free video track (v2 or above), starting at the first frame of the new act and
   lasting 2.5-4 s. Use the narration's own words; never invent facts, dates or numbers.
4. Lower thirds for people: the first time a person appears or speaks on camera, a lower third with their name and
   role on two lines ("Name\nRole"), graphic.add with name "Lower third" (or template.insert with a lower third
   template when the library has one), 4-5 s, in the lower left, beside the face, not on it. Once per person.
5. B-roll on narration: narration plays over footage that shows what it says; an interview plays on its own
   picture. When the narration runs over the same shot or a gap for more than about 8 s, put a fitting shot or
   photo from the timeline's media over it (clip.add on a video track above).
6. Music under narration: the music track sits low as a bed (track.state, gain_db -12 to -18 dB); in Polish also
   fade the music clip in over 1-2 s and out over 2-3 s (audio.clip fade_in_ms, fade_out_ms). Cutroom ducks it
   under speech by itself.
7. Transitions: hard cuts inside an act; at most one dip_to_black (transition.add, 500-800 ms) where an act ends
   and the next begins, between the two shots there.

## Do
- Let the hook play before the first title or chapter text appears over it.
- Keep the chapter names short (under 40 characters) and in the video's language.
- Give every title and lower third the same position and size, so the video looks designed.
- Leave a breath (0.5-1 s) of picture after an emotional line before the next narration starts.

## Don't
- No chapter marker every few seconds, and none shorter than 10 s.
- No slide, push or wipe transitions in a serious story; no speed ramps.
- No title over a face or over black (Cutroom moves them, but plan them right).
- Don't raise the music over the narration, and don't start a new song inside an act.
