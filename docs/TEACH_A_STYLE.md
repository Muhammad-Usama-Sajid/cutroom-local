# Teach a Style

Learn > Teach a Style... (the Learn panel, group "Learn a style"). The code is `style_teacher.py`; the dialog is
`learn_panel.TeachStyleDialog`; the commands are `style.teach` and `style.save`; the tests are
`tests/test_style_teacher.py`.

## What it does

You describe a style in your own words - English, Roman Urdu or Urdu. You can also choose a reference (a style
Learn measured from a reference video) and add a few frames from it. Cutroom breaks your words into the parts of a
style, shows them in a table and lets you correct any line. Then it saves the style under your name.

| Part | What it holds | Tools that make it (examples) |
|---|---|---|
| Pace | how often something changes on screen | Extract ranges, Remove pauses, Split clip |
| Hook | what the first seconds show | Source In / Out, Insert motion title, Insert kinetic type |
| Captions | none / sentences / phrases / word by word / animated; language; size; place; one accent word | Add caption, Restyle captions, Emphasise key words |
| Text and motion graphics | kinds (cards, icons, key words, text behind the person, charts, maps, arrows ...) and how many | Render motion graphics layer, Put title behind the speaker, Find motion assets |
| Graphics look | background, card and accent colours; headline and accent fonts | Insert motion title, Insert kinetic type (the motion look) |
| Colour of the footage | natural / warm / cool / strong / moody / black and white | Match colour, Apply effect preset |
| Zooms | punch-ins and slow push-ins | Animate with a motion preset, Move / scale / rotate |
| Transitions | cuts / soft fades / quick moves / card wipes / sliding cards | Add transition |
| Sound | voice only / nasheed / natural sound; soft sound accents | Background nasheed, Fit nasheed, Room tone |
| B-roll | share of the running time | Propose B-roll, Place B-roll |
| Structure | Shorts or YouTube, length, strongest moment first | Add sequence, Reframe |
| Things to avoid | no zooms, no B-roll, nothing over faces ... plus your fixed rules | Protected ranges, Create rule |

The table has four columns: **What I understood** (the part and your words), **Tool**, **Value**, **How sure**
("sure", "fairly sure", "a guess", "base style (you did not say)", "your correction"). Grey lines are parts you did
not speak about: they keep the value of the base style.

## How it decides (the professional method)

Professional tools (Captions.ai styles, Submagic templates, CapCut template packages) work with a **named preset**
that steers every choice of an edit. So a taught style is always complete:

1. **Rules first.** Your words are cut into short parts (at commas, "and", "with", "aur", "اور"). Cutroom's word
   rules read the plain parts: numbers ("har 2 second", "every second", "30 cuts a minute"), colours with their role
   ("on dark teal" = the background, "red accent", "cream cards"), fonts ("condensed", "script"), graphics, captions,
   sound, platform and length.
2. **The model only for the rest.** Parts no rule read go to the local model (Ollama qwen3.5:4b or Cutroom's own) as
   one **closed question**: every answer must be one of the offered values (colours by name, never a free colour),
   with a short "why" first. The model never changes what the rules read and never names a tool. Without a model,
   the parts are listed as "not understood" and you can say them in other words.
3. **Tools from Cutroom, never invented.** Each part's tools come from Cutroom's own map and from helper KNOW's
   glossary (knowledge/glossary.json); only commands the catalog has are shown.
4. **Not possible yet.** A wish no tool can make (3D objects, a made-up person, lip sync, a copied voice, AI video,
   cuts on music beats) is listed and written to `<data>/styles/wishes.md` for the coordinator.
5. **Reference and frames.** A measured reference gives the pace and transitions your words did not give (your
   words win). Frames are measured on this PC (main colour, warmth). They go to a seeing model only when the video's
   AI mode sends the "vision" task to that model's side: Local - never off the PC; Mixed and Paid - to the paid
   model.
6. **The base style.** The parts you did not speak about come from a BRAIN playbook (Calm Bayan, Reminder Short,
   Warm Family, Motion-Graphics Edit, Quiet Reflection), chosen from your words.

Where professional practice differs from the plain words, the line's note says so (QUESTIONS/OPEN.md 188, 189):

* "A change every second": every change on screen counts; on speech the cuts stay at least about 1.9 s apart.
* Text behind the person (your decision 67): in a motion style up to 3 times a minute, only on key moments (the
  hook headline, a number, a key word), at least 8 s apart, never over recitation. A calm Bayan, reminder or
  family style keeps it once, on the title. The playbook says so in `text_behind`.
* One accent colour: a second accent colour is noted, not used.
* Sound accents: soft, about one in 15 s at most, never on a verse, hadith or dua.
* Music: never ordinary music (your rule); a nasheed or natural sound instead. Recitation is always protected.

## What is saved

`<data>/styles/` (a save is always a NEW version; the old versions stay):

* `index.json` - the styles, their versions and the active one;
* `<name>/v<n>.json` - the breakdown, the playbook, the look and the Style DNA numbers of version n;
* `playbooks/taught_<name>.json` - the active version's playbook in BRAIN's format (checked by
  `edit_compile.load_playbook`; `edit_compile.playbooks(<data>/styles/playbooks)` offers them all);
* `wishes.md` - what is not possible yet.

The style also becomes a version of the Learn style of the same name (`style_profiles`): its Style DNA, and your
words as its notes (they win over measurements). So the Learn panel lists it and Auto Edit can follow it.

The look is data: the motion look it starts from (Clean Cards) plus your colours and fonts;
`style_teacher.look_of(data, name)` makes a `motion_look.Look` from it (checked by `motion_look.check`).

## For the edit brain

* `TaughtStyles(<data>/styles).match(instruction)` - the taught style an instruction line names ("edit it in My
  Clean Cards style").
* `TaughtStyles(...).quick_choices()` - `[{"name", "playbook", "best_for"}]` for the quick choices.
* `TaughtStyles(...).playbook(name)` / `.look(name)` - the playbook and the look to use.

## Teach by reference videos

You can teach a style by showing Cutroom videos you like. Cutroom measures them on this PC (no AI, nothing is
sent anywhere) and makes a style the edit brain follows. The code is `style_references.py`; the tests are
`tests/test_reference_style.py`.

**How many videos.** 3 to 15 of the same kind (up to 25). One video works, but it is a guess ("a guess" or "fairly
sure" in the table). Three or more alike videos make the lines "sure".

**What kind.** Videos of ONE style: all motion-graphics Shorts, or all calm Bayans. Do not mix kinds in one style;
make one style for each kind. Finished edits are best (not the raw recording).

**Where to put them.** Anywhere on your PC. In Learn > Teach a Style..., press **Add Reference Videos...** and
choose them. Write your own words too if you want (they always win), then **Break It Down**. When the table shows
the parts, correct any line, give the style a name and press **Save Style**.

**A video that shows the raw clip and the edit side by side** (a showcase, a collage, a timeline strip below):
Cutroom can measure only the edited part. In Learn > Learn Style from Many References..., tick **These are Raw /
Edit showcase videos**: Cutroom finds the part of each video that moves most and measures only that. (The code
can also take a crop box for each video: `style_references.learn(..., crops={file: {"x", "y", "w", "h"}})`.)

**Learn Style from Many References** now does the same as Add Reference Videos: after learning, the report ends
with "The edit brain can now use this style: say 'edit like <name>'."

**What Cutroom measures in each video:**

| Part | What is measured |
|---|---|
| Pace | the typical shot length and its spread, cuts a minute, how many cuts fall while someone speaks, soft fades |
| Text graphics | how many a minute, how long each stays, the gaps between, top / middle / bottom and left / centre / right, the letter size, on a card or not |
| Colours | the stage (a flat background), the card colour, the words' colour, one accent colour |
| Captions | where they sit, how big, about how many words |
| Zooms | punch-ins a minute and how big; slow push-ins |
| The rest | a title in the first seconds, the length and shape, warm or cool footage, music under the voice |

**What you get.** The style is saved like a taught style: the playbook (`taught_<name>`: graphics a minute, how
long each stays, the gaps, where the text sits), its own colour look (a dark card becomes the band behind light
words) and a new version of the Learn style with the measurements. Then write "edit like <name>" (or "<name> jaisa
banao") in Complete Edit, or pick it in the quick choices.

**Limits.** Icons, pictures and stickers are not measured yet (only text and cards). Fonts cannot be measured: the
style keeps the base style's fonts (correct the Graphics look line). Word-by-word captions with gaps may be counted
as graphics (QUESTIONS/OPEN.md 194). Music in a reference becomes a nasheed (your rule, question 195).

## Example

"clean cards on dark teal, bold condensed type with a red script accent, a change every second, text behind the
person" (no model needed - the rules read every part):

| What I understood | Tool | Value | How sure |
|---|---|---|---|
| Pace: "every second" | Extract ranges, Remove pauses, Split clip, Motion preset | a change every 1 s (60 a minute); cuts on speech at least 1.9 s apart | sure |
| Text and motion graphics: "clean cards on dark teal; text behind the person" | Render motion graphics layer, Insert motion title, Put title behind the speaker | card scenes, text behind the person (heavy) | sure |
| Graphics look: "clean cards on dark teal; bold condensed type; a red script accent" | Insert motion title, Insert kinetic type, Change template values | background dark teal #0b4a5a, accent red #e3262b, bold condensed headline (Anton), handwritten script accent words (Mr Dafoe, English only), Clean Cards look | sure |
| Captions, hook, colour, zooms, transitions, sound, B-roll, structure | (their tools) | the Motion-Graphics Edit's values | base style |

Saved, it becomes the playbook `taught_my_clean_cards`: 60 visual changes a minute, 30 graphics a minute, card
scenes on, the Clean Cards look with the dark teal stage and the red accent, Style DNA pace 71 (a 1.9 s shot).
