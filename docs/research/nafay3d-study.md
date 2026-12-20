# Study: the Nafay 3D skills and Style Library (21 Nov 2026)

Source: nafay3d.com (a YouTuber's free skills for Claude Code). The owner asked: study it, take EVERY good idea
(decision 84). Everything here is written in our own words. No code or prompt text is copied into Cutroom. The
owner's local copy of the library (62 styles: 5 prompts each, the reference file, a preview video, the style card)
is in D:\projects\Cutroom-Research\nafay3d-2026-11-21 (outside git). Cutroom reads it at run time for his own
videos, as the site allows ("free to use for your own videos").

## 1. What the site gives

- **AI Video Editor skill**: for talking-head videos. Whisper words, cuts silences and mistakes, then Claude WRITES
  the graphics as code for this one video, in one of 7 styles, with sound effects. The result is checked on a contact
  sheet of stills before the final render. 16:9 only; English and Hindi.
- **Faceless Shorts skill**: makes a Short from a topic. Script, a local AI voice (Kokoro), word timings, then shots
  drawn in code (some in 3D), sound and music. Six styles.
- **Stream Clips skill**: finds big streams for a topic, listens (Whisper tiny, the loudness of every second, chat
  speed), the CLI model picks the strongest moments, then makes vertical clips (face on top, game below; or follow
  the face; or blurred fill), word captions, a title bar, -14 LUFS, a posting note with hashtags.
- **Style Library**: 62 styles. Each style = a style card (look, how it explains, fonts, sizes for phones, sound) +
  a complete working animation file (the "reference"). A prompt = intro + your content + optional voiceover timing
  + storyboard-first or build-directly + what to build + the style's rules + the sound rules + the whole reference
  file. 55 styles are 9:16. 14 are drawn over your own footage (Punch Captions, Karaoke Subs, Callout Kit, Lower
  Thirds, Podcast Clip, Doc Cinema...). 14 are 3D (Three.js).
- **Clone a style**: screenshots in, Claude writes a style card, shows a test frame and a short sample, fixes the 3
  biggest differences, waits for OK, builds, then writes a reusable prompt for the new style.

## 2. Why it looks better than Cutroom today

1. **The graphic is written for the video.** Claude writes the drawing code for this video's words, on top of a
   rich, hand-made style engine (450-700 lines of helpers: text that slams in, highlighter swipes, hand-drawn
   circles and arrows, counters, mockups, chalk...) and a full worked example. Cutroom gives Claude small fixed
   pieces (pill_label, step_counter) and asks only for their words. That is why proof run 2 showed small pills.
2. **One style for the whole video.** Every beat shares one palette, one type system, one motion language.
3. **Whole-screen beats.** Many styles take the full screen for a beat while the voice goes on (the speaker in a
   picture-in-picture or cut away), then cut back. Cutroom puts small things over the speaker and fights the face.
4. **Rules for phones in numbers.** Each style says its minimum sizes (e.g. statement text 80 px or more at 720 wide),
   its pace (something new every 0.5-1.5 s inside a beat), its emphasis rules (one accent word per line).
5. **Sound from the same timeline.** Every visual event has its sound at the same time, made in code; a mix rule for
   speech (quiet, never more than 2 sounds at once, no beat under speech).
6. **Every frame follows from time alone** (seeded randomness) - so frames can be drawn out of order, in parallel,
   and the stills match the render exactly.
7. **Look before the render.** Stills of every beat on one sheet; Claude fixes clipped text, small type, the face,
   wrong words, then renders.
8. **Taste rules.** A graphic only where it explains (a list, a number, a comparison, a process, a key term, a
   before/after); 2-6 words on screen; personal and emotional lines stay on the plain speaker; facts checked.

## 3. Every good idea and what Cutroom does with it

| # | Idea | Cutroom today | Work |
|---|---|---|---|
| 1 | Claude writes the video's animation as code in a chosen style | HyperFrames maker writes small pieces | **Story engine** (wave 1) |
| 2 | A style library with cards, rules, worked examples | Caption styles, looks, presets | Read the owner's library folder; our own styles later |
| 3 | One style per video, chosen from the words and the brief | Looks per piece | Design step picks one style |
| 4 | Full-screen beats with the speaker in PiP / push in-out | Small overlays | Story beats over the footage |
| 5 | Sound score from the same timeline, speech-safe mix | SFX library, few uses | Score rendered with the story, on its own track |
| 6 | Pure function of t, seeded randomness, parallel frames | HyperFrames checks Math.random | Same check for stories; parallel render |
| 7 | Stills sheet before the render, Claude fixes | Self-check / review loop | Stills of each beat, up to 2 fix rounds |
| 8 | Taste rules (where a graphic belongs, 2-6 words, sizes) | Partly in the design prompt | In the story request |
| 9 | Voiceover timing: every word lands on its spoken word | Word times exist | The edited timeline's word times go to Claude |
| 10 | Storyboard first (optional) | - | Option in the brief (default off: edits apply directly) |
| 11 | Clone a style from screenshots, saved as a new style | - | Wave 2 |
| 12 | Caption styles from the library (Punch, Karaoke...) as stories | 15 caption styles | Wave 1 through the story engine |
| 13 | Ask-first defaults (pace natural 0.3 s / tight 0.15 s, light / medium graphics) | Brief from his words | Brief words map to these |
| 14 | Retakes: keep the LAST full take | Retakes from sound | Check and test (wave 2) |
| 15 | Stream / long video highlights: loudness spikes + model picks moments | Shorts from long video | Wave 3 |
| 16 | Vertical layouts: face on top + content below, follow face, blurred fill | Reframe, blur fill | Wave 3: the stacked layout |
| 17 | Posting note: title, caption, hashtags, why it works | Publishing extension | Wave 3 |
| 18 | Faceless Short from a topic: script, local voice, word timing, drawn shots | - | Wave 3 (new module) |
| 19 | Offline: fonts and Three.js served locally | Fonts in resources | Fonts (OFL) and Three.js (MIT) cached locally |

## 4. Cutroom's rules that stay on top

Urdu in Noto Nastaliq Urdu, right to left; English in the style's fonts. Nothing on his face (the face map per time
goes to Claude). Islamic video: no music bed or beat in the score, no graphic, sound or cut inside recitation, no
invented verse or name. Content check on anything fetched. Every change is an Editor command with undo; the story is
one layer group the owner can delete. "What Vidu used" names the style and every beat.

## 5. Waves

- **Wave 1**: style_library (read the owner's folder, cards, the prompt for a video), story engine (our own Node
  renderer on the HyperFrames install's puppeteer-core and the local Chromium: footage frames in, frames and the
  score out, stills and a contact sheet), story maker (Claude writes the story, checks, stills, fix rounds, render,
  placed on the timeline with undo), the design step picks the style and the beats, offline fonts.
- **Wave 2**: clone from screenshots, Style Library panel with the previews, storyboard option, retakes keep-last.
- **Wave 3**: highlights from long videos with the stacked layout and a posting note; the faceless Short maker.
