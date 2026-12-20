# Podcast multicam

## When to use
A podcast or interview filmed with two or more synced cameras: the angles are stacked on video tracks (a wide shot
of everyone and a close-up of each speaker), each person has a microphone on an audio track, and the transcript
carries speaker labels ("Name: words"). The goal is Podcast.

## Instructions
1. Map the angles: from the track and media names, which video track holds the wide shot and which holds each
   speaker's close-up. The transcript's labels say who speaks when.
2. Open on the wide shot: multicam.cut_to_angle(track_id: the wide track, at_ms: 0), held for at least the first
   3 s (a welcome or an introduction can stay on it), then the close-up at the next speaker change or at a pause
   between sentences.
3. Switch on speaker changes: one multicam.cut_to_angle per change, to the new speaker's close-up track, about
   0.1-0.3 s before their first word (in the pause, never inside a word). Steps in time order.
4. A wide shot every 30-60 s: when one person speaks for long, or when 30-60 s have passed without one, cut to the
   wide shot for 3-6 s in a pause between their sentences, then back to the speaker. End on the wide shot after
   the last word.
5. No shot shorter than 2 s: a reply shorter than 2 s ("Really?", "haan", a laugh) gets no close-up of its own -
   stay on the current angle, or cut to the wide shot just before it when the wide shot is due.
6. Voices at the same level: when the request gives the microphones' levels, raise the quieter microphone's clip
   with audio.clip (gain_db = the difference, at most 9 dB) so both voices sound equally loud; give both the same
   processing if any (audio.processing).
7. Keep the sound continuous: angle switches change the picture only; the microphones' clips stay whole.

## Do
- Stay on a speaker for their whole thought; cut on the pause, not on the first syllable.
- Show the listener's reaction (their close-up or the wide shot) only in longer answers, briefly.
- Keep the cuts motivated: someone starts speaking, or the wide shot is due.

## Don't
- No dissolves or other transitions between angles: hard cuts only.
- No switch inside a word, and no shot shorter than 2 s.
- No zoom on a close-up to fake an angle when real angles exist.
- Don't cut the microphones' sound when switching pictures.
