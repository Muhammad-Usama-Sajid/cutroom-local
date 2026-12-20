# Training batch 1: how professional motion-edited Shorts are made

The owner's request 110 (15 November 2026): "I put many motion-edited Shorts in this folder for your training ...
look at the ORIGINAL EDITED video and train yourself how these are edited professionally."

This page is what we learned, in our own words. We kept only measurements and descriptions - never the videos,
their designs, logos, wording or brand. The same facts in machine form: `knowledge/training/batch1_techniques.json`
(every technique, its numbers, the Cutroom command or the gap, a build spec for what is missing) and
`knowledge/training/batch1_videos.json` (one line per video). A proposed edit style made from it:
`playbooks/proposed/talking_head_motion_short.json`.

## What we looked at

- 64 files (Instagram Reels, 720 x 1280, 6-77 s). 9 were exact copies, so **55 different videos, 24 minutes**.
  About 10 of them show the same talk again in another frame (marked "same talk" in `batch1_videos.json`).
- Most files are "show-off" pages, not the edit alone. We measured ONLY the edited picture inside them:

| Layout | Videos | What the page looks like |
|---|---|---|
| a | 25 | The raw clip small on the left, the edit large on the right, on a coloured page (often price tags above). |
| b | 12 | One edited video in a phone frame, or a collage of 2-4 edited frames, with a caption above. |
| c | 4 | The edit with the editing timeline strip below it (or its script beside it). |
| plain | 14 | The edited video itself, full frame. |

- Topics: talking heads about business, editing, sales, money, AI tools, health, plus a few promos with no speaker
  (a shop, a holiday home, a fashion walk). Most speakers sit at a microphone.

### How it was measured

1. For each video the edited panel was found as the largest stable rectangle with motion, then checked by eye on
   8 frames and snapped to its strongest edges (box in `batch1_videos.json`).
2. Inside the panel: every frame-to-frame change (hard cuts and smaller changes), sound levels and sharp sound
   starts (to see if sounds sit on the cuts), and contact sheets: one picture a second plus one right after
   every change.
3. Each video's sheets were read by eye and every edit event was written down with its time, place, size, how it
   enters and leaves, and one technique name from a fixed list (the per-video files are kept in the session's
   scratchpad, `training\batch1\b1vNN.json`).
4. The counts below come from those 55 files. "Videos" = in how many of the 55 a technique appears.

## The rules a professional follows (what the numbers say)

1. **Pace.** Something on screen changes about **every 1.1 s** (half of the videos between 0.8 and 1.5 s; the
   slowest 5 s). A hard cut comes about every 1.9 s; the other changes are graphics, punch-ins and key words.
   Nothing stays the same for more than about 1.5 s.
2. **Hook.** The first frame already moves (median first change 0.1 s). By 0.5-1.3 s a 2-5 word headline or a big
   key word is on screen (24 videos open with a headline; 37 with captions from the first word). A second change
   (a card, a stage, a cut) comes before 2 s.
3. **One idea, one picture.** Each spoken idea gets one visual: a key word, a card, an icon, a stage or B-roll.
   It arrives on the spoken word and leaves when the idea ends (most graphics stay 0.8-2.5 s).
4. **How many at once.** Captions plus ONE main graphic. The most at once: 3 in 27 videos, 2 in 14, 4 in 10.
   Busy moments are short (under 1 s).
5. **Stages.** About a fifth of the time (median 22 %) the speaker is replaced by a designed stage (a gradient
   with words, a card, a number) while the voice goes on - each 1.5-3 s, then straight back to the face.
6. **Text and the speaker share the frame.** Captions sit at chest height, not at the bottom. Headlines go in the
   upper third or BEHIND the head (13 videos cut the person out in front of the letters). Cards sit over the chest
   or on the free side. Eyes and mouth are never covered. When text needs room, the speaker moves (to a circle,
   to the bottom half, to a side card).
7. **Colour.** One accent colour for the whole video, plus white text and one dark or light neutral. The accent
   marks key words, pills, icons and lines. Warm orange / amber was the most common (about 13), then blue (10),
   gold (8), lime (4), pink / violet (5).
8. **Captions.** In 49 of 55. 1-4 words a card, small white sans, words appear one by one. One key word per
   caption is 2-3x bigger in the accent colour (42 videos) or in a second font, an italic serif (9 videos).
9. **Cuts.** Pauses and weak words are cut out (jump cuts, 26 videos) and the jump is hidden by a punch-in
   (1.15-1.4x, 23 videos), a flash or a graphic. Punch-ins alternate in / out so the frame never creeps.
10. **Transitions** are short: a white flash or light leak of 100-200 ms (21 videos), a panel wipe of 250-400 ms
    (11), a zoom blur (10). No long dissolves.
11. **Ending.** Only 13 of 55 show a call to action (a comment-keyword box, follow). Most stop on a line so the
    video loops into its start.
12. **Sound.** 52 of 55 have a music bed and 40 put a whoosh or hit on the changes. **This channel does not copy
    that:** no music (a nasheed - voice only - only when the owner wants one, `audio.background_nasheed`), and no
    sound accents on an Islamic video (edit_compile's hard check; questions 175 and 180 for other videos).

### Changed for the owner's channel

- No music, no sound hits on Islamic videos; nothing over recitation, a verse, a hadith or a dua (protected ranges).
- No money rain, no emoji faces (the content filter blocks them), no glitch hits, no "price" pages. Modest pictures
  only. Quran text never animated word by word, never behind a person, never in a pill.
- Text behind the person: the batch uses it up to 6 times a video; question 189's default allows it once (the
  title). The proposed playbook keeps that default.
- Pace: the batch changes the picture every 1.1 s. For a Bayan that is too fast; the proposed playbook asks for a
  change about every 1.5 s (the slower quarter of the batch) and keeps cuts on speech at least 1.9 s apart
  (question 188).

## All techniques, most used first

"Cutroom today": **has** = a command or preset makes it now; **partial** = it can be built by hand from commands but
there is no ready preset or move; **MISSING** = Cutroom cannot make it; **avoid** = not for this channel.
"First 2 s" = how many times it was seen in a video's first two seconds.

| # | Technique | Videos | Per min | First 2 s | Cutroom today |
|---|---|---|---|---|---|
| 1 | Running word captions (`word_captions`) | 46 | 1.96 | 37 | has: `captions.add` |
| 2 | Key word in the accent colour (`keyword_colour`) | 42 | 5.6 | 13 | has: `captions.emphasise` |
| 3 | Words built one by one (`kinetic_words`) | 37 | 3.01 | 4 | has: `kinetic.insert` |
| 4 | Designed stage (no footage) (`background_stage`) | 35 | 2.92 | 10 | has: `edit_compile card_scene` |
| 5 | Pill label (`label_tag`) | 28 | 2.3 | 7 | partial: `title.insert_motion` |
| 6 | Jump cut (`jump_cut`) | 26 | 1.84 | 2 | has: `timeline.remove_pauses` |
| 7 | Hook headline in the first second (`headline_hook`) | 24 | 1.17 | 24 | has: `title.insert_motion` |
| 8 | Punch-in / punch-out (`punch_in`) | 23 | 1.55 | 5 | has: `edit_compile punch_in` |
| 9 | Floating info card (app-style panel) (`ui_card`) | 22 | 2.17 | 8 | MISSING |
| 10 | Photo card (`image_card`) | 22 | 2.01 | 9 | partial: `broll.apply` |
| 11 | Flash / light-leak cut (`flash_transition`) | 21 | 1.71 | 2 | has: `transition.add dip_to_white` |
| 12 | Grade change for emphasis (`grade_shift`) | 21 | 1.17 | 7 | has: `effect.add color / stylize` |
| 13 | Icon badge (`icon_badge`) | 20 | 1.29 | 2 | has: `graphic.insert_motion_overlay icon_glow` |
| 14 | 3D object sticker (`object_3d`) | 19 | 1.42 | 4 | MISSING |
| 15 | Selection box / focus corners (`callout_box`) | 18 | 1.09 | 6 | has: `callout.insert` |
| 16 | Full-frame B-roll (`broll_full`) | 17 | 2.97 | 7 | has: `broll.propose` |
| 17 | Light rays, cone or sweep (`light_effect`) | 15 | 0.84 | 2 | has: `graphic.insert_motion_overlay light_sweep` |
| 18 | Flying objects (`particles_objects`) | 15 | 0.75 | 3 | has: `graphic.add particles` |
| 19 | Drawn underline or marker (`underline_draw`) | 15 | 0.63 | 6 | partial: `effect.draw_on` |
| 20 | Grid / guide-line stage (`grid_background`) | 14 | 0.79 | 5 | MISSING |
| 21 | Checklist card (`checklist_card`) | 14 | 0.75 | 0 | MISSING |
| 22 | Chat / comment bubble (`chat_bubble`) | 14 | 0.75 | 3 | MISSING |
| 23 | Big word behind the speaker (`headline_behind_person`) | 13 | 1.67 | 7 | has: `title.behind_subject` |
| 24 | Rolling number (`counter_roll`) | 13 | 1.17 | 3 | has: `counter.insert` |
| 25 | Ending call to action (`cta_end`) | 13 | 0.54 | 0 | partial: `brand.insert_outro` |
| 26 | Screen in a phone frame (`phone_mockup`) | 12 | 0.5 | 2 | partial: `motion.assets_search accent` |
| 27 | Words alone on a stage (`headline_full_screen`) | 11 | 0.84 | 0 | has: `title.insert_motion` |
| 28 | Panel wipe (`wipe_reveal`) | 11 | 0.58 | 2 | has: `transition.add wipe_* / slide_* / push_*` |
| 29 | Arrow or tapping cursor (`arrow_pointer`) | 11 | 0.54 | 4 | has: `callout.insert arrow` |
| 30 | Chart card (`chart_card`) | 10 | 0.46 | 0 | has: `chart.insert` |
| 31 | Blur-to-sharp open (`focus_pull_open`) | 10 | 0.46 | 4 | partial: `effect.apply_preset blur + keyframes` |
| 32 | Zoom-blur in / out (`zoom_whip`) | 10 | 0.42 | 1 | has: `transition.add zoom_in` |
| 33 | Key word in a second font (`keyword_serif_mix`) | 9 | 1.42 | 2 | MISSING |
| 34 | Step number (`numbered_step`) | 9 | 0.79 | 2 | partial: `counter.insert` |
| 35 | Face in a circle (`face_circle`) | 9 | 0.46 | 1 | partial: `effect.add mask` |
| 36 | Dim the speaker behind a graphic (`vignette_dim`) | 9 | 0.38 | 2 | has: `effect.add vignette / spotlight` |
| 37 | Number slam with a ring (`number_slam`) | 8 | 0.38 | 0 | partial: `counter.insert` |
| 38 | Progress line / timer ring (`progress_timeline`) | 7 | 0.5 | 0 | MISSING |
| 39 | Shape morph (`morph_dissolve`) | 7 | 0.42 | 0 | MISSING |
| 40 | Row of icons (`icon_row`) | 6 | 0.38 | 2 | partial: `graphic.insert_motion_overlay icon_glow` |
| 41 | Video card inset (`pip_inset`) | 6 | 0.29 | 4 | has: `clip.transform` |
| 42 | New background behind the speaker (`background_swap`) | 5 | 0.33 | 0 | partial: `clip.isolate_subject` |
| 43 | Make room for text (`reframe_layout`) | 5 | 0.21 | 0 | partial: `clip.transform` |
| 44 | Sideways swipe (`whip_blur_transition`) | 5 | 0.21 | 0 | has: `transition.add blur_sideways / push_left` |
| 45 | B-roll in a card (`broll_inset`) | 4 | 0.67 | 2 | has: `broll.apply` |
| 46 | Band framing (`letterbox_band`) | 4 | 0.5 | 2 | partial: `effect.add crop` |
| 47 | Split screen (`split_screen`) | 4 | 0.33 | 1 | partial: `clip.transform` |
| 48 | Word wall / growing list (`word_wall`) | 4 | 0.17 | 1 | MISSING |
| 49 | Echo stack of one phrase (`echo_stack_text`) | 4 | 0.17 | 0 | MISSING |
| 50 | Cut-out sticker (`cutout_sticker`) | 4 | 0.17 | 0 | MISSING |
| 51 | Glitch hit (`glitch_transition`) | 3 | 0.17 | 0 | partial: `transition.add slices / pixelate` |
| 52 | Icons orbiting the face (`orbit_icons`) | 3 | 0.13 | 1 | MISSING |
| 53 | Emoji faces (`emoji_sticker`) | 3 | 0.13 | 2 | avoid |
| 54 | Slow push (`slow_push`) | 3 | 0.13 | 1 | has: `edit_compile slow_push` |
| 55 | Card over a blurred copy (`blurred_backdrop_card`) | 3 | 0.13 | 1 | partial: `clip.transform` |
| 56 | Black beat (`black_beat`) | 3 | 0.13 | 0 | has: `clip.split / gap` |
| 57 | Title box that stays (`persistent_title_bar`) | 2 | 0.08 | 2 | has: `graphic.add` |
| 58 | Crossed-out word or number (`strike_through`) | 1 | 0.04 | 0 | partial: `effect.draw_on` |

Sound (not in the table): music bed 52 videos (avoid - see above); sound hits on the changes 40 videos
(partial - library sounds exist, the rules above decide).

## The catalogue

### 1. Running word captions (`word_captions`)

- **What:** The talk shown as 1-4 word captions that change with the speech.
- **How a pro builds it:** Small white bold sans, 4-6 % of the frame height, at chest height (about 55-65 % down),
  never at the very bottom. Words appear one by one (fade or pop, 80-150 ms) and the card is replaced, not scrolled. A
  soft shadow instead of a box on busy footage.
- **When / why:** All through every talking video. Most people watch muted; captions hold the eye on the speaker.
- **How often:** 46 of 55 videos, 47 times (1.96 a minute), on screen about 21.3 s.
- **Cutroom:** has - `captions.add`, `captions.insert_template`, `captions.restyle`.

### 2. Key word in the accent colour (`keyword_colour`)

- **What:** One word of a caption 2-3x bigger, bold caps, in the video's single accent colour, often glowing.
- **How a pro builds it:** The lead-in words stay small white; the key word sits on its own line under them, 2-3x the
  caption size, accent colour with a soft outer glow (radius 10-20 px). Pops in on the spoken word (scale 0.8 to 1.0
  in about 150 ms, a small overshoot) and leaves with the caption.
- **When / why:** Numbers, names, the claim word, the contrast word (but, never, free). About every 4-6 s. It gives
  the eye one word to remember from each sentence.
- **How often:** 42 of 55 videos, 134 times (5.6 a minute), on screen about 0.82 s.
- **Cutroom:** has - `captions.emphasise`.

### 3. Words built one by one (`kinetic_words`)

- **What:** A short line whose words appear one after another (fade, blur-in, pop or typewriter).
- **How a pro builds it:** 60-120 ms between words, each word blurs or fades in over 100-200 ms; the newest word can
  be brighter. Lines of 2-6 words, centred.
- **When / why:** Lead-in lines on stages and headlines. Movement on every word keeps attention without a cut.
- **How often:** 37 of 55 videos, 72 times (3.01 a minute), on screen about 1.36 s.
- **Cutroom:** has - `kinetic.insert`, `title.insert_motion (kinetic_words)`.

### 4. Designed stage (no footage) (`background_stage`)

- **What:** A full-screen gradient or textured colour stage carrying text, icons or cards; the voice goes on.
- **How a pro builds it:** 2 tones of the video's palette in a soft gradient (with grain, a grid or light streaks);
  1.5-3 s; about a fifth of the run time (median 22 %).
- **When / why:** Chapter turns, explanations, numbers. A full reset of the picture between talk shots.
- **How often:** 35 of 55 videos, 70 times (2.92 a minute), on screen about 2.3 s.
- **Cutroom:** has - `edit_compile card_scene`, `graphic.add rectangle (gradient)`.
- **Note:** Cards keep to about a quarter of the run time (brain card for engine.render_layer).

### 5. Pill label (`label_tag`)

- **What:** A small rounded box (pill) with 1-4 words: a name, a step, a price, a benefit. Often 2-4 stack as a list.
- **How a pro builds it:** Rounded rectangle (radius = half the height), 25-60 % of the width, accent or dark fill
  with white text; pops (scale 0.8 to 1, 150 ms, Back-out) or slides 20 px; stacked pills come 0.4-0.9 s apart, left
  aligned.
- **When / why:** Naming things, benefits, the list the speaker counts. Short facts read faster in a box.
- **How often:** 28 of 55 videos, 55 times (2.3 a minute), on screen about 1.4 s.
- **Cutroom:** partial - `title.insert_motion (lower_third)`, `graphic.add rectangle + text`. Gap: No pill / stack
  preset: a lower third is one box low on the frame.

### 6. Jump cut (`jump_cut`)

- **What:** A cut inside the talk that removes a pause or a weak bit; the same shot continues.
- **How a pro builds it:** On a word boundary, often hidden by a punch-in or a graphic.
- **When / why:** All the time. Pace: no breath longer than about 0.3 s.
- **How often:** 26 of 55 videos, 44 times (1.84 a minute), on screen about 0.87 s.
- **Cutroom:** has - `timeline.remove_pauses`, `timeline.extract_many`.

### 7. Hook headline in the first second (`headline_hook`)

- **What:** A big bold 2-5 word headline over or around the speaker in the first 0-1.5 s.
- **How a pro builds it:** Heavy condensed caps, 60-90 % of the frame width, upper third or over the chest, never on
  the eyes. Two-tone: one line in the accent colour, one in white. Types on or pops by 0.5-1.3 s, stays 1-2 s.
- **When / why:** Every hook (24 of 55 used one; all of them inside the first 2 s). It tells the viewer in one look
  what the video promises.
- **How often:** 24 of 55 videos, 28 times (1.17 a minute), on screen about 1.27 s.
- **Cutroom:** has - `title.insert_motion (title_band)`, `graphic.insert_motion_overlay text_pop`.

### 8. Punch-in / punch-out (`punch_in`)

- **What:** A sudden scale change at a cut: 1.15-1.4x in, or back out.
- **How a pro builds it:** Hard switch on the cut (no animation), centred on the face; alternate in / out so it never
  creeps.
- **When / why:** On a strong word or every second or third cut. A cut that feels like a new camera.
- **How often:** 23 of 55 videos, 37 times (1.55 a minute), on screen about 1.6 s.
- **Cutroom:** has - `edit_compile punch_in`, `clip.transform`.

### 9. Floating info card (app-style panel) (`ui_card`)

- **What:** A small glass or dark card like an app panel: a title, rows with icons, a toggle, a progress bar, a
  number.
- **How a pro builds it:** Rounded card (radius 3-4 % of the width), 35-85 % of the width, over the chest (never the
  face), dark glass (navy / charcoal at 80-90 % opacity, 1 px light border, soft shadow) or white. Fades up 10-20 px
  in 200-300 ms; its rows appear one by one (150-300 ms apart); a number in it rolls; leaves with a fade or the next
  cut. 1.5-3 s on screen.
- **When / why:** Explaining a tool, a fact with a number, settings, a result; 2-5 times in a video. It turns an
  abstract point into something the eye can read.
- **How often:** 22 of 55 videos, 52 times (2.17 a minute), on screen about 1.88 s.
- **Cutroom:** MISSING - `template.insert (by hand)`. Gap: No card template with rows / toggles / progress / number
  slots.

### 10. Photo card (`image_card`)

- **What:** A still picture in a rounded card with a shadow, over or beside the speaker, or full screen.
- **How a pro builds it:** Rounded 2-3 %, white or no border, soft shadow; rises 30-60 px blurred and settles sharp in
  250 ms, sometimes tilted 3-6 degrees; 1.5-2.5 s.
- **When / why:** Showing the thing named (a product, a place, a person). Proof and variety without leaving the talk.
- **How often:** 22 of 55 videos, 48 times (2.01 a minute), on screen about 1.95 s.
- **Cutroom:** partial - `broll.apply`, `graphic.add image`, `keyframe.motion_preset`. Gap: No photo-card preset
  (rounded frame + shadow + rise).

### 11. Flash / light-leak cut (`flash_transition`)

- **What:** A white flash (2-6 frames) or a warm light leak between two pictures.
- **How a pro builds it:** Dip to white 100-200 ms, or a light-leak picture screened over the cut.
- **When / why:** Into and out of stages. Hides the jump and adds a beat.
- **How often:** 21 of 55 videos, 41 times (1.71 a minute), on screen about 0.2 s.
- **Cutroom:** has - `transition.add dip_to_white`, `graphic.insert_motion_overlay light_sweep`.

### 12. Grade change for emphasis (`grade_shift`)

- **What:** A moment in black and white, a colour tint or one negative frame; or raw grey switching to colour.
- **How a pro builds it:** 0.5-2 s, hard switch.
- **When / why:** The wrong example (grey), a warning (red), a turn. Marks a contrast.
- **How often:** 21 of 55 videos, 28 times (1.17 a minute), on screen about 1.4 s.
- **Cutroom:** has - `effect.add color / stylize`.

### 13. Icon badge (`icon_badge`)

- **What:** One icon inside a shape (circle, rounded square, hexagon), often glowing, placed beside the speaker.
- **How a pro builds it:** 10-20 % of the width, pops with an overshoot (Back-out, 200 ms), a halo that breathes,
  1-1.5 s.
- **When / why:** A named thing (phone, house, clock, book). A picture word for the eye.
- **How often:** 20 of 55 videos, 31 times (1.29 a minute), on screen about 1.27 s.
- **Cutroom:** has - `graphic.insert_motion_overlay icon_glow`, `motion.assets_search`.

### 14. 3D object sticker (`object_3d`)

- **What:** A 3D-looking object (house, calendar, paper, lamp, gift) placed beside or behind the speaker.
- **How a pro builds it:** 15-60 % of the width, pops or flies in tilted with motion blur, floats slightly, leaves
  fast.
- **When / why:** A concrete noun in the talk. Rich, premium look.
- **How often:** 19 of 55 videos, 34 times (1.42 a minute), on screen about 1.4 s.
- **Cutroom:** MISSING - `media.generate (paid, online)`. Gap: The motion library has flat icons and Lottie only; no
  offline 3D-look object pictures.

### 15. Selection box / focus corners (`callout_box`)

- **What:** A box, ring or four corner marks around the face or a detail, like a design-app selection.
- **How a pro builds it:** Thin white or accent lines with small corner handles, grows to size in 200 ms; the outside
  may darken.
- **When / why:** Pointing at a face, a word, a detail. Draws attention and looks 'edited'.
- **How often:** 18 of 55 videos, 26 times (1.09 a minute), on screen about 1.25 s.
- **Cutroom:** has - `callout.insert`. Gap: No four-corner bracket shape.

### 16. Full-frame B-roll (`broll_full`)

- **What:** A picture or clip of the thing named replaces the speaker for 1-2.5 s; the voice continues.
- **How a pro builds it:** Hard cut in and out, often with a slow push; key word over it.
- **When / why:** Concrete nouns. Shows instead of tells.
- **How often:** 17 of 55 videos, 71 times (2.97 a minute), on screen about 2.0 s.
- **Cutroom:** has - `broll.propose`, `broll.apply`.

### 17. Light rays, cone or sweep (`light_effect`)

- **What:** Light streaks, a spotlight cone or star-burst rays behind a word or the head.
- **How a pro builds it:** Additive / screen blend, 0.5-1 s, soft edges, the accent colour or white.
- **When / why:** Reveals and the key line. Adds energy and a premium look.
- **How often:** 15 of 55 videos, 20 times (0.84 a minute), on screen about 0.79 s.
- **Cutroom:** has - `graphic.insert_motion_overlay light_sweep`. Gap: No cone or ray burst shape.

### 18. Flying objects (`particles_objects`)

- **What:** Objects flying past the lens or raining down (money, paper, confetti).
- **How a pro builds it:** Motion blur, 0.5-1 s, across the frame.
- **When / why:** Money / success moments. Energy.
- **How often:** 15 of 55 videos, 18 times (0.75 a minute), on screen about 0.78 s.
- **Cutroom:** has - `graphic.add particles`, `polish_recipe sparkles`.
- **Note:** For this channel use soft sparkles or paper, never money rain.

### 19. Drawn underline or marker (`underline_draw`)

- **What:** A line, scribble or highlighter drawn under or behind a word.
- **How a pro builds it:** Draws on left to right in 200-400 ms (Move ease), accent colour, 4-8 px; a hand-drawn
  wobble is common.
- **When / why:** The one word the sentence is about. It points without a second graphic.
- **How often:** 15 of 55 videos, 15 times (0.63 a minute), on screen about 0.9 s.
- **Cutroom:** partial - `effect.draw_on`, `motion_look marker_box / hand_ellipse`. Gap: No caption-linked underline
  move: it has to be placed by hand.

### 20. Grid / guide-line stage (`grid_background`)

- **What:** A faint grid, dot pattern or design guide lines behind graphics or over the footage.
- **How a pro builds it:** 1 px lines at 10-20 % opacity, 6-10 cells across; guide lines draw on in 300 ms.
- **When / why:** Under cards and stages. A 'designed' feeling, a sense of space.
- **How often:** 14 of 55 videos, 19 times (0.79 a minute), on screen about 2.4 s.
- **Cutroom:** MISSING - `graphic.add path (by hand)`. Gap: No grid / dot stage preset.

### 21. Checklist card (`checklist_card`)

- **What:** A card whose rows appear one by one with a tick or a check box that fills.
- **How a pro builds it:** 2-5 rows, each row 0.6-1.2 s after the last; tick pops green / accent; 3 s typical.
- **When / why:** Benefits, rules, steps done. Ticks feel like progress and closure.
- **How often:** 14 of 55 videos, 18 times (0.75 a minute), on screen about 3.04 s.
- **Cutroom:** MISSING - `kinetic.insert (lines only)`. Gap: No tick / checkbox rows.

### 22. Chat / comment bubble (`chat_bubble`)

- **What:** A message bubble, notification or comment box (avatar, a short line, a send button).
- **How a pro builds it:** Grows from 0.6 to 1.0 in 200-300 ms from the side it belongs to; typing dots first; 1.5-2
  s.
- **When / why:** A question someone asked, a reply, a comment-to-get call to action. A conversation feels personal
  and real.
- **How often:** 14 of 55 videos, 18 times (0.75 a minute), on screen about 1.72 s.
- **Cutroom:** MISSING - none. Gap: No message-bubble preset.

### 23. Big word behind the speaker (`headline_behind_person`)

- **What:** A huge word placed behind the speaker's head: the person is cut out and stands in front of the letters.
- **How a pro builds it:** One word, 80-100 % of the width, tall condensed caps, upper third behind the head; a person
  mask from the footage sits on top. Enters with a type-on or slam (100-200 ms); 0.7-1.5 s each; pros repeat it 3-6
  times in one video for each key word.
- **When / why:** The hook word and the big claim words. Depth: it looks designed and keeps the face clear.
- **How often:** 13 of 55 videos, 40 times (1.67 a minute), on screen about 0.9 s.
- **Cutroom:** has - `title.behind_subject`, `clip.isolate_subject`.
- **Note:** Question 189 default allows it once, on the title; the batch uses it up to 6 times.

### 24. Rolling number (`counter_roll`)

- **What:** A number that counts up or down (views, money, days, a score).
- **How a pro builds it:** Digits roll over 0.6-1.5 s with ease-out, inside a card or alone; thousands separators.
- **When / why:** Any spoken number that grows. Change in a number feels like progress.
- **How often:** 13 of 55 videos, 28 times (1.17 a minute), on screen about 2.05 s.
- **Cutroom:** has - `counter.insert`.

### 25. Ending call to action (`cta_end`)

- **What:** A comment / follow / save line at the end (often a comment box with one keyword and a send button).
- **How a pro builds it:** Last 2-4 s, over the chest or on a stage.
- **When / why:** The end. Asks for the next step.
- **How often:** 13 of 55 videos, 13 times (0.54 a minute), on screen about 2.0 s.
- **Cutroom:** partial - `brand.insert_outro`, `edit_compile closing_line`. Gap: No comment-box style end card
  (overlaps chat_bubble).

### 26. Screen in a phone frame (`phone_mockup`)

- **What:** A phone or browser frame showing a screen (a page, a profile, a camera view).
- **How a pro builds it:** 50-85 % of the width, slides in with motion blur or pops, the page inside scrolls; 1.5-2.5
  s.
- **When / why:** Talking about an app, a page or a post. Context and proof.
- **How often:** 12 of 55 videos, 12 times (0.5 a minute), on screen about 1.87 s.
- **Cutroom:** partial - `motion.assets_search accent (app-ui / devices frames)`, `clip.transform`. Gap: No preset
  that puts the owner's own picture or clip inside a device frame.

### 27. Words alone on a stage (`headline_full_screen`)

- **What:** One big statement on a plain or gradient stage with no footage.
- **How a pro builds it:** 1-3 words, 40-70 % of the width, centre; small lead-in line above in a thin weight. 0.8-1.5
  s.
- **When / why:** Chapter turns and the main point. A clean pause that resets attention.
- **How often:** 11 of 55 videos, 20 times (0.84 a minute), on screen about 1.1 s.
- **Cutroom:** has - `title.insert_motion`, `edit_compile card_scene`.

### 28. Panel wipe (`wipe_reveal`)

- **What:** A plain panel, strip or shape slides across and reveals the next picture.
- **How a pro builds it:** 250-400 ms, ease in-out, the stage colour.
- **When / why:** Into stages. Clean scene change.
- **How often:** 11 of 55 videos, 14 times (0.58 a minute), on screen about 0.3 s.
- **Cutroom:** has - `transition.add wipe_* / slide_* / push_*`.

### 29. Arrow or tapping cursor (`arrow_pointer`)

- **What:** An arrow or a hand cursor that points or taps on a button / pill.
- **How a pro builds it:** Small (5 % of the width), moves to the target in 300 ms and taps (scale 0.9 then 1).
- **When / why:** Click / choose moments. Shows an action.
- **How often:** 11 of 55 videos, 13 times (0.54 a minute), on screen about 0.8 s.
- **Cutroom:** has - `callout.insert arrow`, `motion.assets_search arrow`.

### 30. Chart card (`chart_card`)

- **What:** A line, bar or pie chart that draws on, often a curve bending upward.
- **How a pro builds it:** Line draws left to right in 600-1000 ms; a dot marks the end; card or bare lines.
- **When / why:** Growth, comparison, before / after. Shows a trend in one second.
- **How often:** 10 of 55 videos, 11 times (0.46 a minute), on screen about 2.6 s.
- **Cutroom:** has - `chart.insert`.

### 31. Blur-to-sharp open (`focus_pull_open`)

- **What:** The picture opens out of focus and snaps sharp in about 0.3 s.
- **How a pro builds it:** Blur 30 to 0 px, 250-400 ms.
- **When / why:** The first frame and returns from stages. A soft start that still moves at once.
- **How often:** 10 of 55 videos, 11 times (0.46 a minute), on screen about 0.33 s.
- **Cutroom:** partial - `effect.apply_preset blur + keyframes`. Gap: No one-step move.

### 32. Zoom-blur in / out (`zoom_whip`)

- **What:** A fast zoom with blur that lands on the next shot.
- **How a pro builds it:** 200-350 ms, radial blur.
- **When / why:** Back from a stage to the speaker. Energy.
- **How often:** 10 of 55 videos, 10 times (0.42 a minute), on screen about 0.3 s.
- **Cutroom:** has - `transition.add zoom_in`, `sequence.motion_blur`.

### 33. Key word in a second font (`keyword_serif_mix`)

- **What:** One caption word set in an italic serif or script font inside a plain sans caption.
- **How a pro builds it:** Same place and timing as the coloured key word, but the change is the font (italic serif,
  cream or white). Used in a whole video as its signature, 1 word per caption at most.
- **When / why:** Soft or emotional words (money, results, family, peace). Elegant contrast without a loud colour.
- **How often:** 9 of 55 videos, 34 times (1.42 a minute), on screen about 0.8 s.
- **Cutroom:** MISSING - `captions.emphasise`. Gap: captions.emphasise sets only bold and a colour; it needs an
  emphasis_font (and size) option.

### 34. Step number (`numbered_step`)

- **What:** A big step number (1, 2, 3) or a 'Step 2' badge, alone on a stage or as a small badge.
- **How a pro builds it:** On a stage: the digit 40-60 % of the height, chrome or accent, writes on or slams. As a
  badge: a small rounded square or diamond beside the speaker that changes 1 to 2 to 3.
- **When / why:** Talks that teach steps. It tells the viewer where they are.
- **How often:** 9 of 55 videos, 19 times (0.79 a minute), on screen about 2.1 s.
- **Cutroom:** partial - `counter.insert`, `graphic.insert_motion_overlay text_pop`. Gap: No step-badge preset that
  changes number on cue.

### 35. Face in a circle (`face_circle`)

- **What:** The speaker's video inside a circle (often with a ring), on a stage beside text.
- **How a pro builds it:** 30-40 % of the width, thin ring in the accent colour; the full shot shrinks into it in
  300-500 ms.
- **When / why:** When text needs most of the frame but the speaker should stay. Keeps the human in view.
- **How often:** 9 of 55 videos, 11 times (0.46 a minute), on screen about 2.27 s.
- **Cutroom:** partial - `effect.add mask (ellipse)`, `clip.transform`. Gap: No preset that turns the speaker into a
  ringed circle and back.

### 36. Dim the speaker behind a graphic (`vignette_dim`)

- **What:** The footage darkens or blurs while a graphic is on top.
- **How a pro builds it:** Brightness -30 to -60 %, 200 ms.
- **When / why:** Under cards and numbers. The graphic reads clearly.
- **How often:** 9 of 55 videos, 9 times (0.38 a minute), on screen about 1.1 s.
- **Cutroom:** has - `effect.add vignette / spotlight`, `clip.isolate_subject (background_dim)`.

### 37. Number slam with a ring (`number_slam`)

- **What:** A huge figure that hits the screen, often inside a progress ring or with a glow, sometimes counted by
  cuts.
- **How a pro builds it:** 50-95 % of the width, slams in 100-150 ms (scale 1.3 to 1.0), ring draws round it in 600
  ms.
- **When / why:** The key statistic. The biggest emphasis in the video.
- **How often:** 8 of 55 videos, 9 times (0.38 a minute), on screen about 1.6 s.
- **Cutroom:** partial - `counter.insert`, `graphic.insert_motion_overlay text_pop`. Gap: No ring / progress-arc
  around the number.

### 38. Progress line / timer ring (`progress_timeline`)

- **What:** A line with nodes, a bar or a ring that fills to show steps or time.
- **How a pro builds it:** Nodes light up one by one; a ring arc grows over 600-1000 ms.
- **When / why:** Chapters, steps, waiting. Orientation.
- **How often:** 7 of 55 videos, 12 times (0.5 a minute), on screen about 2.45 s.
- **Cutroom:** MISSING - none. Gap: No progress line / ring preset.

### 39. Shape morph (`morph_dissolve`)

- **What:** One element turns into the next (the shot shrinks into a card, a pill becomes a tile, a card grows into
  the next stage).
- **How a pro builds it:** 300-500 ms, the same object carried over.
- **When / why:** Between stages. Continuity: the eye follows one object.
- **How often:** 7 of 55 videos, 10 times (0.42 a minute), on screen about 0.4 s.
- **Cutroom:** MISSING - none. Gap: No morph between two graphics.

### 40. Row of icons (`icon_row`)

- **What:** 3-6 small icons (people, items) popping in one after another in a row or grid.
- **How a pro builds it:** Each 8-12 % of the width, 200-300 ms apart, same colour; some turn the accent colour.
- **When / why:** Counting people or items. Shows quantity.
- **How often:** 6 of 55 videos, 9 times (0.38 a minute), on screen about 1.8 s.
- **Cutroom:** partial - `graphic.insert_motion_overlay icon_glow`, `keyframe.stagger`. Gap: No row / grid preset.

### 41. Video card inset (`pip_inset`)

- **What:** A smaller playing video in a rounded card inside the frame.
- **How a pro builds it:** 25-70 % of the width, pops in.
- **When / why:** Examples, reactions. Shows the example while the speaker talks.
- **How often:** 6 of 55 videos, 7 times (0.29 a minute), on screen about 2.94 s.
- **Cutroom:** has - `clip.transform`, `effect.add mask`.

### 42. New background behind the speaker (`background_swap`)

- **What:** The speaker cut out and the room behind replaced by changing pictures.
- **How a pro builds it:** Person mask, a new picture under, 0.5-1.5 s each.
- **When / why:** Listing places / jobs. Variety.
- **How often:** 5 of 55 videos, 8 times (0.33 a minute), on screen about 2.0 s.
- **Cutroom:** partial - `clip.isolate_subject (background remove)`, `clip.add`.

### 43. Make room for text (`reframe_layout`)

- **What:** The speaker moves to one side, the bottom half or a corner so text or a list gets the free space.
- **How a pro builds it:** Animated move 300-500 ms or a hard cut; the free side gets a plain panel.
- **When / why:** Lists and explanations. Text and face never fight.
- **How often:** 5 of 55 videos, 5 times (0.21 a minute), on screen about 1.7 s.
- **Cutroom:** partial - `clip.transform`, `clip.reframe`. Gap: No layout presets.

### 44. Sideways swipe (`whip_blur_transition`)

- **What:** Everything leaves sideways with motion blur.
- **How a pro builds it:** 150-250 ms.
- **When / why:** Clearing a stage. Fast reset.
- **How often:** 5 of 55 videos, 5 times (0.21 a minute), on screen about 0.2 s.
- **Cutroom:** has - `transition.add blur_sideways / push_left`.

### 45. B-roll in a card (`broll_inset`)

- **What:** A clip in a card under / beside the speaker.
- **How a pro builds it:** As pip_inset.
- **When / why:** Examples. Keeps the speaker in view.
- **How often:** 4 of 55 videos, 16 times (0.67 a minute), on screen about 2.03 s.
- **Cutroom:** has - `broll.apply`, `clip.transform`.

### 46. Band framing (`letterbox_band`)

- **What:** The picture in a wide band with plain bars above and below that hold text.
- **How a pro builds it:** Band 35-45 % of the height; bars in the stage colour.
- **When / why:** B-roll and quotes. Cinematic and room for words.
- **How often:** 4 of 55 videos, 12 times (0.5 a minute), on screen about 1.85 s.
- **Cutroom:** partial - `effect.add crop`, `graphic.add`.

### 47. Split screen (`split_screen`)

- **What:** The frame split in two or three parts: speaker and example, before and after.
- **How a pro builds it:** Halves with a thin line; or the speaker on top and a white half with a clip card under.
- **When / why:** Comparisons, reactions. Shows two things at once.
- **How often:** 4 of 55 videos, 8 times (0.33 a minute), on screen about 2.75 s.
- **Cutroom:** partial - `clip.transform`, `effect.add crop`. Gap: No split layout preset.

### 48. Word wall / growing list (`word_wall`)

- **What:** Many words or a numbered list fill the screen and grow as the speaker names them.
- **How a pro builds it:** Empty slots shown first (01-20), each item types into its slot on its word (one about every
  1 s); or pills stack under each other. Left aligned columns, 70-80 % of the width.
- **When / why:** Lists of 5-20 items. The viewer sees the size of the list and waits for the end.
- **How often:** 4 of 55 videos, 4 times (0.17 a minute), on screen about 2.68 s.
- **Cutroom:** MISSING - `kinetic.insert (by line, partly)`. Gap: No list-with-slots preset that fills on word times.

### 49. Echo stack of one phrase (`echo_stack_text`)

- **What:** One short phrase repeated in a vertical stack: the middle copy sharp, the outer copies blurred.
- **How a pro builds it:** 5-9 copies, 0.6 of the width, opacity and blur rising toward the edges; spreads out from
  the centre in about 300 ms, then smears off sideways.
- **When / why:** A phrase the speaker repeats or stresses. Stutter / emphasis effect.
- **How often:** 4 of 55 videos, 4 times (0.17 a minute), on screen about 1.19 s.
- **Cutroom:** MISSING - none. Gap: No preset.

### 50. Cut-out sticker (`cutout_sticker`)

- **What:** The speaker cut out, black and white, with a thick white outline, like a sticker; often a name tag.
- **How a pro builds it:** Person mask, desaturate, 8-14 px white outline, slight drop shadow; pops for 1-2 s.
- **When / why:** Introducing the speaker or a guest. A playful, branded look.
- **How often:** 4 of 55 videos, 4 times (0.17 a minute), on screen about 1.49 s.
- **Cutroom:** MISSING - `clip.isolate_subject`, `effect.add color`. Gap: No outline around the mask.

### 51. Glitch hit (`glitch_transition`)

- **What:** The frame breaks into slices and shifted blocks for 3-8 frames.
- **How a pro builds it:** RGB split, slices.
- **When / why:** Tech topics. Edgy energy.
- **How often:** 3 of 55 videos, 4 times (0.17 a minute), on screen about 0.4 s.
- **Cutroom:** partial - `transition.add slices / pixelate`.
- **Note:** Not fitting for Islamic talks.

### 52. Icons orbiting the face (`orbit_icons`)

- **What:** A face in a circle with rings around it; small icons or avatars pop onto the rings.
- **How a pro builds it:** Rings draw on from the centre, icons pop 300-400 ms apart, rotate slowly.
- **When / why:** Openings about people / tools around a person. Shows a network around one person.
- **How often:** 3 of 55 videos, 3 times (0.13 a minute), on screen about 1.7 s.
- **Cutroom:** MISSING - none. Gap: No preset.

### 53. Emoji faces (`emoji_sticker`)

- **What:** Cartoon / emoji faces floating around the frame.
- **How a pro builds it:** -
- **When / why:** - -
- **How often:** 3 of 55 videos, 3 times (0.13 a minute), on screen about 0.9 s.
- **Cutroom:** avoid - none.
- **Note:** Cutroom's content filter blocks emoji faces; use a neutral icon.

### 54. Slow push (`slow_push`)

- **What:** A slow zoom of 5-15 % over a few seconds.
- **How a pro builds it:** Linear or ease-in-out over 2-4 s.
- **When / why:** Calm parts. Life in a still shot.
- **How often:** 3 of 55 videos, 3 times (0.13 a minute), on screen about 1.3 s.
- **Cutroom:** has - `edit_compile slow_push`.

### 55. Card over a blurred copy (`blurred_backdrop_card`)

- **What:** The shot shrinks into a rounded card over a blurred, enlarged copy of itself.
- **How a pro builds it:** Card 55-90 % of the width; the copy behind blurred 20-40 px and darkened 20 %.
- **When / why:** Before text appears under the card. Clean space without a new picture.
- **How often:** 3 of 55 videos, 3 times (0.13 a minute), on screen about 2.0 s.
- **Cutroom:** partial - `clip.transform`, `effect.add blur`. Gap: No preset.

### 56. Black beat (`black_beat`)

- **What:** 0.3-0.7 s of black before the main point or at the end.
- **How a pro builds it:** Hard cut.
- **When / why:** Before the payoff. Silence for the eye.
- **How often:** 3 of 55 videos, 3 times (0.13 a minute), on screen about 0.53 s.
- **Cutroom:** has - `clip.split / gap`.

### 57. Title box that stays (`persistent_title_bar`)

- **What:** A topic title in a coloured box that stays on screen for most of the video (with a list under it).
- **How a pro builds it:** Top 10-15 % of the frame, accent fill, white caps; there from frame 1.
- **When / why:** List videos. New viewers who join late still know the topic.
- **How often:** 2 of 55 videos, 2 times (0.08 a minute), on screen about 17.3 s.
- **Cutroom:** has - `graphic.add`, `title.insert_motion`.

### 58. Crossed-out word or number (`strike_through`)

- **What:** A red X or line drawn over an old figure as the new one appears.
- **How a pro builds it:** Draws on in 150-250 ms over the word, then the new value pops beside it.
- **When / why:** Corrections, before / after numbers. Shows change in one look.
- **How often:** 1 of 55 videos, 1 times (0.04 a minute), on screen about 1.1 s.
- **Cutroom:** partial - `effect.draw_on`, `graphic.add path`.


## Missing techniques to build, most used first

These are the techniques Cutroom cannot make today, or can make only by hand. Each spec is ours; colours, fonts and
timing should come from `motion_look`, places from the video map's free areas (never on the face), and every one
must refuse protected parts like the existing presets. Suggested home: new `graphic.insert_motion_overlay` presets
or `polish_recipe` / `title.insert_motion` layouts, plus a move in `edit_compile.MOVES` when the brain should choose
it.

1. **Pill label** (`label_tag`, partial) - 28 videos, 55 times. Preset 'pill_label' (motion_overlay or title layout):
   1-4 words in a rounded box (radius = half the height), fill = accent or dark glass, white text; enter pop 150 ms
   Back-out or slide 20 px; 'stack' mode adds each new pill under the last on its spoken word (400-900 ms apart), left
   aligned on the free side; leaves with a 150 ms fade.
2. **Floating info card (app-style panel)** (`ui_card`, missing) - 22 videos, 52 times. Preset 'info_card': a rounded
   glass card (dark 85 % or white) with a title line and 1-5 rows; each row = icon + text, or a toggle, a progress
   bar, or a number (counter); card rises 15 px and fades in 250 ms, rows follow 150-300 ms apart, a number rolls;
   1.5-3 s; placed over the chest, off the face (video_map free areas). Slots filled by the planner; colours from
   motion_look.
3. **Photo card** (`image_card`, partial) - 22 videos, 48 times. Preset 'photo_card': a library or owner picture in a
   rounded frame (2-3 % radius, optional white border, soft shadow); rises 40 px blurred and settles sharp in 250 ms,
   optional 3-6 degree tilt, a slow 3 % push while it holds; 1.5-2.5 s; full-screen variant with the key word over it.
4. **3D object sticker** (`object_3d`, missing) - 19 videos, 34 times. Asset work first: a small offline set of CC0
   3D-look object pictures (book, lamp, house, calendar, clock, gift, leaf, cup - nothing religious, no faces) in the
   motion library ('object' category); then the existing 'asset' preset places them with a pop / fly-in and a gentle
   float.
5. **Drawn underline or marker** (`underline_draw`, partial) - 15 videos, 15 times. Move 'underline_word': a drawn
   line / marker under a caption's key word on its word time (effect.draw_on, 200-400 ms).
6. **Grid / guide-line stage** (`grid_background`, missing) - 14 videos, 19 times. Stage option 'grid' / 'dots' for
   card scenes: 1 px lines at 10-20 % opacity, 6-10 cells across, drawn on in 300 ms; also as a faint overlay over
   footage for the opening second.
7. **Checklist card** (`checklist_card`, missing) - 14 videos, 18 times. Variant of 'info_card' (mode 'checklist'):
   2-5 rows; each row's box fills and a tick pops (accent colour, 200 ms) on its spoken word; rows 0.6-1.2 s apart;
   the card holds 1 s after the last tick.
8. **Chat / comment bubble** (`chat_bubble`, missing) - 14 videos, 18 times. Preset 'message_bubble': a bubble from
   the left (question) or right (answer) with an optional small avatar circle, typing dots 400 ms first, then the
   text; grows 0.6 to 1.0 in 250 ms; 'comment_box' variant for the ending: one quoted keyword and a send arrow. Never
   Quran text.
9. **Ending call to action** (`cta_end`, partial) - 13 videos, 13 times. Ending preset 'comment_box' (see chat_bubble)
   and a 'share with family' end line for this channel.
10. **Screen in a phone frame** (`phone_mockup`, partial) - 12 videos, 12 times. Preset 'device_frame': a plain phone
   frame (no brand shapes) drawn by Cutroom, holding a picture or a clip from the timeline; slides in 300 ms with
   motion blur; the inner picture can scroll up slowly; 1.5-2.5 s.
11. **Blur-to-sharp open** (`focus_pull_open`, partial) - 10 videos, 11 times. Move 'focus_open': blur 30 px to 0 over
   250-400 ms at the start of a clip (first frame, or the return from a stage); one command, keyframes made by
   Cutroom.
12. **Key word in a second font** (`keyword_serif_mix`, missing) - 9 videos, 34 times. Option on captions.emphasise:
   emphasis_font (a script or italic serif from fonts.py; Nastaliq stays Nastaliq) and emphasis_size; the key word on
   its own line under the lead-in.
13. **Step number** (`numbered_step`, partial) - 9 videos, 19 times. Preset 'step_badge': a small rounded square or
   diamond with a number that changes on cue (1, 2, 3) with a flip of 200 ms; a stage variant with a big digit drawn
   on.
14. **Face in a circle** (`face_circle`, partial) - 9 videos, 11 times. Layout move 'speaker_circle': the speaker clip
   shrinks over 300-500 ms into a circle (ellipse mask) 30-40 % of the width with a thin accent ring, moved to one
   side of a stage; text / list on the free side; reverses back to full frame. Built from mask + transform keyframes.
15. **Number slam with a ring** (`number_slam`, partial) - 8 videos, 9 times. Option on counter.insert: a progress
   ring / arc around the number and a slam entry (scale 1.3 to 1.0 in 120 ms).
16. **Progress line / timer ring** (`progress_timeline`, missing) - 7 videos, 12 times. Preset 'progress_line': 2-5
   nodes on a line; the line draws to the next node and the node lights up on each chapter; and a 'timer_ring' arc
   that fills over 600-1000 ms.
17. **Shape morph** (`morph_dissolve`, missing) - 7 videos, 10 times. Transition 'shrink_to_card': the outgoing shot
   scales into a rounded card (and optionally on into a circle) on the incoming stage in 300-500 ms; the reverse
   'card_to_full'.
18. **Row of icons** (`icon_row`, partial) - 6 videos, 9 times. Preset 'icon_row': 3-6 library icons in a row or grid
   popping 200-300 ms apart; some in the accent.
19. **New background behind the speaker** (`background_swap`, partial) - 5 videos, 8 times. One step on top of
   clip.isolate_subject (background remove): pictures placed under the speaker, one per spoken word, 0.5-1.5 s each.
20. **Make room for text** (`reframe_layout`, partial) - 5 videos, 5 times. Layout presets: 'speaker_bottom' (speaker
   in the lower 55 %, a plain panel on top), 'speaker_side' (speaker in a card on one side) - an animated move of
   300-500 ms or a hard cut.
21. **Band framing** (`letterbox_band`, partial) - 4 videos, 12 times. Layout preset 'band': the picture in a 35-45 %
   high band, stage-colour bars with text slots.
22. **Split screen** (`split_screen`, partial) - 4 videos, 8 times. Layout presets: 'split_top_bottom' and
   'split_left_right' (two clips, a thin line between), 'speaker_top_card_bottom' (speaker on top, a white half with a
   clip card).
23. **Word wall / growing list** (`word_wall`, missing) - 4 videos, 4 times. Preset 'slot_list': numbered empty slots
   (up to 20, two columns) shown first; each item types into its slot on its spoken word (word times from the
   transcript); a 'pill stack' variant.
24. **Echo stack of one phrase** (`echo_stack_text`, missing) - 4 videos, 4 times. Preset 'echo_stack': 5-9 copies of
   a short phrase, centre sharp, outer ones blurred and fainter, spreading out in 300 ms.
25. **Cut-out sticker** (`cutout_sticker`, missing) - 4 videos, 4 times. Effect option: a white outline (8-14 px) and
   a soft shadow around the person mask, optional black and white; with a small name pill. Uses the existing person
   mask.
26. **Icons orbiting the face** (`orbit_icons`, missing) - 3 videos, 3 times. Preset 'orbit': a face circle with 2-3
   rings drawn from the centre and 3-6 icons popping onto the rings 300 ms apart, turning slowly.
27. **Card over a blurred copy** (`blurred_backdrop_card`, partial) - 3 videos, 3 times. Preset 'card_on_blur':
   duplicate the clip under itself, blur 30 px and darken 20 %, scale the top copy into a rounded card 55-90 % wide.
28. **Crossed-out word or number** (`strike_through`, partial) - 1 videos, 1 times. Move 'cross_out': a red line / X
   drawn over a caption word or number in 200 ms.

**Build first (top 8):** pill label, info card (with its checklist mode), photo card, message bubble / comment box,
grid stage, device frame, speaker circle (with the bottom / side layouts), and the key-word second font. The
3D-object stickers are used a lot (19 videos) but need an offline CC0 picture set first. The drawn underline
and the blur-to-sharp open are quick moves on effects Cutroom already has (`effect.draw_on`, blur keyframes).

## Every video

| Id | Layout | Length s | Change every s | Events | Main techniques |
|---|---|---|---|---|---|
| b1v01 | a | 16.7 | 1.4 | 20 | keyword_colour, background_stage, face_circle |
| b1v02 | a | 32.4 | 1.2 | 40 | background_stage, label_tag, keyword_colour |
| b1v03 | plain | 29.8 | 2.0 | 33 | keyword_serif_mix, counter_roll, ui_card |
| b1v04 | a | 23.0 | 1.1 | 27 | keyword_colour, background_stage, keyword_serif_mix |
| b1v05 | plain | 26.0 | 2.2 | 21 | broll_inset, split_screen, letterbox_band |
| b1v06 | plain | 30.8 | 2.8 | 23 | image_card, flash_transition, jump_cut |
| b1v07 | a | 14.9 | 0.7 | 26 | keyword_colour, background_stage, label_tag |
| b1v08 | a | 38.3 | 1.5 | 29 | flash_transition, broll_full, kinetic_words |
| b1v09 | c | 15.1 | 0.8 | 22 | jump_cut, label_tag, arrow_pointer |
| b1v10 | plain | 20.9 | 5.2 | 7 | jump_cut, persistent_title_bar, word_wall |
| b1v11 | a | 26.1 | 1.0 | 31 | background_stage, keyword_colour, broll_full |
| b1v12 | b | 44.9 | 2.0 | 16 | progress_timeline, ui_card, image_card |
| b1v13 | plain | 24.7 | 1.8 | 30 | keyword_colour, flash_transition, grade_shift |
| b1v14 | a | 35.4 | 1.0 | 43 | light_effect, headline_behind_person, counter_roll |
| b1v15 | plain | 15.7 | 1.6 | 17 | broll_inset, flash_transition, focus_pull_open |
| b1v16 | c | 15.0 | 1.4 | 15 | keyword_colour, kinetic_words, grade_shift |
| b1v17 | a | 73.6 | 1.8 | 49 | broll_full, keyword_colour, letterbox_band |
| b1v18 | a | 15.2 | 0.8 | 21 | headline_behind_person, light_effect, punch_in |
| b1v19 | a | 35.6 | 1.5 | 31 | object_3d, callout_box, keyword_colour |
| b1v20 | a | 19.7 | 0.9 | 27 | keyword_colour, grade_shift, ui_card |
| b1v21 | a | 22.1 | 1.3 | 23 | keyword_colour, kinetic_words, broll_full |
| b1v22 | plain | 12.1 | 1.2 | 22 | grid_background, label_tag, headline_hook |
| b1v23 | b | 11.9 | 1.0 | 16 | icon_badge, callout_box, grade_shift |
| b1v24 | b | 21.1 | 1.1 | 29 | keyword_colour, progress_timeline, ui_card |
| b1v25 | b | 19.6 | 0.8 | 32 | counter_roll, callout_box, keyword_colour |
| b1v26 | b | 31.3 | 0.7 | 28 | label_tag, counter_roll, callout_box |
| b1v27 | a | 40.1 | 1.3 | 42 | keyword_colour, flash_transition, image_card |
| b1v28 | b | 6.0 | 0.6 | 13 | punch_in, focus_pull_open, headline_hook |
| b1v29 | a | 13.1 | 0.6 | 22 | kinetic_words, headline_behind_person, label_tag |
| b1v30 | a | 10.0 | 0.7 | 18 | background_stage, icon_badge, grade_shift |
| b1v31 | plain | 43.5 | 1.1 | 39 | keyword_colour, ui_card, icon_badge |
| b1v32 | plain | 25.9 | 1.1 | 19 | broll_full, flash_transition, headline_hook |
| b1v33 | plain | 39.3 | 1.3 | 35 | keyword_colour, icon_row, icon_badge |
| b1v34 | b | 59.0 | 1.6 | 35 | image_card, headline_hook, keyword_colour |
| b1v35 | a | 35.6 | 1.0 | 43 | headline_behind_person, background_swap, keyword_colour |
| b1v36 | a | 13.9 | 0.5 | 27 | kinetic_words, object_3d, ui_card |
| b1v37 | a | 21.0 | 1.4 | 21 | kinetic_words, keyword_colour, background_stage |
| b1v38 | plain | 24.5 | 0.7 | 23 | broll_full, keyword_serif_mix, background_stage |
| b1v39 | a | 14.7 | 0.9 | 25 | keyword_serif_mix, object_3d, punch_in |
| b1v40 | a | 12.1 | 0.6 | 22 | grid_background, label_tag, headline_hook |
| b1v41 | plain | 23.6 | 1.8 | 22 | keyword_colour, ui_card, punch_in |
| b1v42 | a | 48.6 | 1.9 | 31 | checklist_card, jump_cut, broll_full |
| b1v43 | b | 29.8 | 1.5 | 33 | keyword_serif_mix, counter_roll, ui_card |
| b1v44 | b | 10.5 | 1.5 | 13 | keyword_colour, broll_full, jump_cut |
| b1v45 | a | 14.8 | 0.9 | 21 | headline_full_screen, background_stage, object_3d |
| b1v46 | c | 14.1 | 0.5 | 14 | broll_full, clone_echo, silhouette_flash |
| b1v47 | b | 18.0 | 0.9 | 31 | keyword_colour, ui_card, icon_row |
| b1v48 | plain | 56.8 | 3.8 | 16 | broll_full, cross_dissolve, headline_hook |
| b1v49 | c | 27.2 | 0.8 | 37 | headline_behind_person, background_stage, particles_objects |
| b1v50 | a | 76.7 | 0.5 | 36 | broll_full, image_card, headline_full_screen |
| b1v51 | plain | 15.8 | 0.7 | 28 | background_stage, chat_bubble, morph_dissolve |
| b1v52 | b | 13.1 | 0.5 | 27 | label_tag, image_card, headline_behind_person |
| b1v53 | a | 24.2 | 1.9 | 17 | kinetic_words, punch_in, slow_push |
| b1v54 | b | 14.5 | 0.8 | 21 | background_stage, kinetic_words, label_tag |
| b1v55 | a | 18.0 | 0.9 | 25 | label_tag, morph_dissolve, background_stage |

## Limits

- One picture a second (plus one after each change) was read; a graphic shorter than about 0.3 s between two
  pictures can be missed, and some times are about 0.1-0.3 s off.
- Sound hits are found from sharp sound starts near the cuts; in videos with a fast music beat that is only a hint
  (marked "unknown").
- The 55 videos come from a small group of creators (several share one template), so a few styles count more
  than once.
