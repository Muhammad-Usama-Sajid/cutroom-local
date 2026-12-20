# The plan to the finished product

Written 1 December 2026 for the owner. It replaces the old order of work until he says otherwise.

## 1. The product in one line

**You drop a video in. A finished, fully edited video comes out. You say nothing.**

Everything else in Cutroom is there for one reason only: so you can open the project file when you want to
change something by hand.

## 2. What "finished" means

A video is finished when all of this is true. I check it with numbers, not by feeling.

| # | The result must have | How it is checked |
|---|---|---|
| 1 | No pauses, no "aaa", no coughs, no repeated takes | Measured from the sound and the words |
| 2 | A clear, loud voice (no noise, no echo) | -14 LUFS, noise level measured |
| 3 | Captions on every spoken second, right words, right language | Counted; Urdu and English read back by the AI |
| 4 | Nothing on your face. Captions clear of face and hands | The face map, every frame |
| 5 | Something new on screen every 2 to 4 seconds | Counted: zoom, text, animation, B-roll |
| 6 | High-end animations that match your words | Each one checked against the words at its time |
| 7 | B-roll that is real video and matches the words | The AI looks at each B-roll before it is used |
| 8 | Sound effects and a quiet bed (nasheed or music by the video's kind) | Measured under the voice |
| 9 | A gentle colour grade, skin stays natural | Measured |
| 10 | The export never fails | The proof set, every time |
| 11 | Fast | Target: a 1-minute video in 10 minutes or less |
| 12 | No excuses. "I cannot" never replaces work | The report shows only what was done |

**The final gate is you.** You give each proof video a mark out of 10. The product is finished when 8 of 10 videos
get 8 or more from you, with no words given.

One honest point: no tool gives a perfect edit 100 % of the time. So there is one small safety: a "Do it again"
button with an optional note. You do not need it for a normal video.

## 3. The four rules for this work

1. **One target.** No new feature that does not serve section 1. If I find another idea, it goes on a list and waits.
2. **The proof set decides.** Every change is run on the same set of your videos. Better numbers: it stays. Worse: it
   goes.
3. **I look at the frames myself** before you see a video. Large frames, beside your sample videos.
4. **Short reports.** You get ten lines and the videos. No long text.

## 4. Why the last edits were bad (so the plan fixes the real causes)

| Cause | Proof | Fixed in |
|---|---|---|
| The AI designs every video from zero, so the look changes every time and is often weak | Proof videos of 20-21 Nov | Stage 3 |
| Cutroom's own checks throw away good work (all captions for one line at the edge; animations in the review) | Today's edit: no captions at all | Stage 0 |
| iPhone frame rates (59.94, 29.97) crash the story and the animation makers | Today's edit | Stage 0 (fix written today) |
| On a video with no clear speech the tool invents words | Today: "the left side of the wall" | Stage 0 |
| B-roll is photos, often wrong | No free stock-video key in the app | Stage 3 |
| Too slow: nine AI requests and three review rounds for each video | 21 minutes for 29 seconds | Stage 4 |
| It needs your words to work well | The queue asks for words | Stage 2 |
| The screen shows everything at once | About 60 buttons on the main window | Stages 5 and 6 |

## 5. The stages

Times are my estimates in working days. I will correct them after Stage 1, when real numbers exist.

### Stage 0 - Stop the bleeding (1 to 2 days)

Fix what broke today. Each fix gets a test that fails on the old code.

- 0.1 The 59.94 / 29.97 frame-rate crash in the story maker and both animation makers. *(written today, tests next)*
- 0.2 Captions are never thrown away. A line too near the edge is moved, not refused. *(written today, tests next)*
- 0.3 No invented words. If the video has no clear speech, Cutroom says "no talk" inside and edits it as a
  no-talk video (pictures, music, titles from the pictures only).
- 0.4 No excuses. "Add a nasheed first" and "I cannot make a voice-over" become actions: Cutroom uses its own bed;
  it makes the voice-over with the voice tool when you ask for one.
- 0.5 Captions never on the face (the IMG_7188 fault): checked again on all proof videos.

**Gate:** today's classroom video and IMG_7188 run again. Captions are there. Nothing on a face. Story made.

### Stage 1 - The proof set and the scorecard (1 to 2 days)

Without this, "better" is only a feeling.

- 1.1 The proof set: IMG_7232, IMG_7233, IMG_7230, IMG_7188, today's classroom video, and 3 to 5 more that you
  choose (Urdu and English, 30 to 90 seconds). They stay in one folder outside the code.
- 1.2 One command runs the whole set with **no words** and makes one page: the videos, the time each took, and the
  scorecard (the 12 points of section 2 as numbers).
- 1.3 A sample sheet: frames of each result beside frames of your training samples (batch 1), so the gap is visible.
- 1.4 The first run is the **baseline**. Every later stage must beat it.

**Gate:** the baseline page exists. You give the first marks out of 10 (this is the only thing I need from you here).

### Stage 2 - "Just Edit": no words needed (2 to 3 days)

- 2.1 **Your standing order.** Your wishes are already known (clean voice, cut pauses and repeats, captions in the
  video's language, light background blur, colour grade, animations, B-roll, sound effects, bed, nothing on the
  face). They become the built-in default. Words are optional and only add to it.
- 2.2 **Cutroom decides the kind of video itself**: a talk to the camera, a video with no talk, a recitation, a long
  video (it makes Shorts from it). Each kind has its own recipe. The Islamic rules switch on by themselves, as now.
- 2.3 **Three ways in**, all doing the same thing:
  - drop videos on the start screen;
  - a folder: put a video in "Cutroom In", find the result in "Cutroom Out";
  - the overnight queue, now without the words box (words optional).
- 2.4 **What comes out**: the MP4, the project file beside it, and a 5-line note of what was done.
- 2.5 Failures repair themselves: an export that fails is tried again in a safer way; one failed animation never
  stops the edit.

**Gate:** the proof set runs from a folder drop, with no words, and every video comes out.

### Stage 3 - The look: from "sometimes OK" to "high-end every time" (6 to 9 days, the biggest stage)

The main change: **the AI stops designing each video from zero.** That gave a different, weak look each time and
cost 20 minutes. Instead:

- 3.1 **Style packs.** A pack is one complete, tested look: caption style, fonts, colours, the animation set,
  transitions, sound effects, grade. I build 3 packs first, each measured against your training samples, each
  reviewed by me on large frames before you see it:
  - *Bold* (fast, big words, strong colour - the trending Shorts look);
  - *Clean* (glass cards, thin lines, calm - business and teaching);
  - *Bayan* (calm, Nastaliq, verse cards, no music - Islamic talks).
  The good parts we already have go into the packs: the 15 caption styles, the best of the 45 ready pieces, the
  Nafay 3D styles that passed.
- 3.2 **The AI's job becomes small and clear**: read the words, pick the pack by the video's mood, and fill the
  slots. A slot is a moment that calls for a picture:

  | He says | The edit shows |
  |---|---|
  | The first sentence (the hook) | A big title and a punch-in |
  | A number or money | A counter that counts up |
  | A list ("three things...") | A list card that builds one line at a time |
  | A name, a place, a brand | A label or a logo card |
  | A strong word | The word pops, with a sound |
  | A thing he describes | B-roll video, with a slow zoom |
  | A quote, a verse, a hadith | A quote card (a verse only from the verified text) |
  | The last line | A closing card (follow, subscribe) |

- 3.3 **The beat map.** A fixed rule from your samples: the picture changes every 2 to 4 seconds (zoom, text,
  animation or B-roll), never two heavy things at once, never on the face. The compiler fills gaps by itself.
- 3.4 **Real B-roll.** Stock video (Pixabay, needs your free key; Pexels paused new keys on 2 Dec 2026). The AI looks at each candidate and refuses a
  wrong one. If nothing fits, an animation is used. Never a random photo.
- 3.5 **Captions that are right.** The AI proof-reads the Urdu and English words before captions are made (today
  this happens late, in the review). Word timing from the sound. Fixed place by the pack, off the face and hands.
- 3.6 **Sound design.** A small set of good effects (whoosh, pop, hit) tied to the animations. The bed chosen by
  mood. In an Islamic video: voice-only nasheed or nothing.
- 3.7 **Checks repair, never delete.** Every check that finds a fault must fix it (move, shrink, shorten). Removing
  is the last choice and is counted in the scorecard.

**Gate:** your marks. 8 or more on most of the proof set. If a pack gets less, I improve that pack, not the whole
system.

### Stage 4 - Speed (2 to 3 days)

Target: a 1-minute video in 10 minutes or less on this PC. Today: 21 minutes for 29 seconds.

- 4.1 One AI request for the design (not nine). The packs make this possible.
- 4.2 The final review runs once, and only when the scorecard shows a fault.
- 4.3 Pack animations are ready-made and only filled with words, so no page is written and rendered from zero.
- 4.4 Transcription, the person mask and the stock search run at the same time.
- 4.5 The graphics card does the export (NVENC is already in the code; I check that every path uses it).

**Gate:** the measured time for each proof video is in the scorecard. Quality must not drop.

### Stage 5 - The simple screen (2 to 3 days)

The start screen becomes the product. It has only:

- one big drop area ("Drop your videos here");
- the list of videos: waiting, working (a progress line and the time left), finished;
- on a finished video: Play, Open Folder, Do It Again (optional note), Open in the Editor;
- a thumbs up / down and a mark out of 10 (this teaches Cutroom your taste);
- one small Settings page: output folder, style pack (Automatic by default), language (Automatic).

Nothing else. No menus full of tools on this screen.

**Gate:** you edit a video without opening the editor at all.

### Stage 6 - The editor like Premiere Pro (4 to 6 days)

For when you want the project file. The layout you asked for many times:

```
+---------------------------+-----------------------------+
| Source / Effect Controls  | Program monitor             |
+---------------------------+----+------------------------+
| Project (media) / Effects | T  | Timeline               |
|                           | o  |                        |
|                           | o  |                        |
|                           | l  |                        |
+---------------------------+----+---------------+--------+
                                                 | Meters |
```

- 6.1 Four areas and one narrow tool strip, as in Premiere. Panels are tabs inside the areas.
- 6.2 The button rows go away. The three rows over the timeline, the row under it and the nine buttons under the
  monitor move into menus, right-click menus and shortcuts. The monitor keeps only the transport buttons.
- 6.3 Workspaces: Editing, Color, Audio, Graphics, Captions. The rest are removed or become panels.
- 6.4 One look everywhere: the same spacing, type sizes and colours from the theme. I use your Premiere and After
  Effects screenshots (screenshots/owner-references) as the reference and compare side by side.
- 6.5 **The preview.** First I measure what is bad: sharpness, lag, wrong look against the export. Then I fix the
  causes. The preview must show what the export will show.

**Gate:** a side-by-side picture of Cutroom and Premiere. You say "yes, this is it".

### Stage 7 - Clean-up (1 to 2 days)

You said: delete what is useless. I do it in two safe steps.

- 7.1 I give you a list: every module, with "needed for the target / not needed". Likely not needed now: Publishing,
  Template Studio, Asset Hub's panel, the skills A/B panel, voice commands, parts of Learn, old report files.
- 7.2 "Not needed" is first hidden (one switch), not deleted. After two weeks without missing it, it is deleted.
  Git keeps everything, so nothing is lost for ever.
- 7.3 The records are cut down too: one short status file, one method list, this plan.

### Stage 8 - Ship (1 to 2 days)

- The full test suite and the Self-Test pass.
- A new installer and the stable copy you run.
- A one-page "how to use" (it should be three lines).

## 6. The order and the time

| Stage | What | Days (estimate) |
|---|---|---|
| 0 | Fix today's faults | 1-2 |
| 1 | Proof set and scorecard | 1-2 |
| 2 | Just Edit, no words | 2-3 |
| 3 | The look (style packs) | 6-9 |
| 4 | Speed | 2-3 |
| 5 | The simple screen | 2-3 |
| 6 | The editor like Premiere | 4-6 |
| 7 | Clean-up | 1-2 |
| 8 | Ship | 1-2 |
| | **Together** | **about 20 to 32 working days** |

After Stage 2 you can already drop videos and get results. They get better through Stage 3. So you use the tool
early; you do not wait for the end.

If you want the screen first (Stages 5 and 6 before Stage 3), say so. My advice is this order: a beautiful screen
around a weak edit does not help you.

## 7. What I need from you

Only four things, and nothing waits on them.

1. **A free Pixabay key** (pixabay.com/api/docs, two minutes; Pexels gives no new keys since 2 Dec 2026).
   Until then: no stock video, photos or animations fill the place.
2. **3 to 5 more videos** for the proof set, if you want other kinds than the five I have.
3. **Marks out of 10** when I show a proof run. This is the most important thing.
4. Answers to the questions in section 8, only if my default is wrong.

## 8. Questions (the default is used until you answer)

| # | Question | Default |
|---|---|---|
| 204 | Which AI does the design? | Claude through your own plan, as now. The local model does the small jobs. Fewer requests than now. |
| 205 | The shape of the result? | A talk to the camera becomes a tall Short (1080 x 1920). A wide video with no talk stays wide. |
| 206 | A bed under the voice when you say nothing? | Islamic video: a voice-only nasheed, very quiet, never over recitation. Other videos: quiet music. |
| 207 | Order of stages: the look first, or the screen first? | The look first (the order above). |

## 9. What stops now

- New modules, new extensions, new panels.
- Nafay 3D waves, new Auto Edit goals, innovation features.
- Long records. From now: this plan, a short status, the method list.

They are not deleted. They wait until the target is reached.
