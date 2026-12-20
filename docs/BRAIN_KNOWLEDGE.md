# The edit brain's knowledge (brain_knowledge.py, knowledge/)

Owner's requests 102-103 (15 November 2026): the brain must know the whole app - every tool, what it does, when,
where and why to use it - and understand the owner's words (Short, Reel, motion graphics, "isko reel bana do").

## How it works (the professional method)

Tool-using agents are not trained on an app. They get **tool documentation**, **only the tools that fit the task**,
**closed choices**, and **examples from the user's own corrections** (research r6, 15 Nov). So:

| Part | File | What it holds |
|---|---|---|
| Cards | generated + `knowledge/cards/<family>.json` | One card per registered command. Facts come from the command catalog (never typed twice); editor notes add when / not when / where / why / by kind of video / goes with / limits / cost / needs. |
| Glossary | `knowledge/glossary.json` | 55 editing words (Short, Reel, hook, lower third, B-roll, J / L cut, safe area ...): what each means, good practice, trigger words in English, Roman Urdu and Urdu, the tools that do it. Plus 10 style words (simple, calm, heavy, warm ...). |
| Platforms | `knowledge/platforms.json` | YouTube Shorts, Instagram Reels, TikTok, WhatsApp Status, long YouTube: shape, longest, usual length, safe area, facts, sources and the date read. |
| Models | `knowledge/models.json` | Which model does which job. The Local / Paid / Mixed side of each routed task is computed from `ai_budget.routed_side`. |

## Keeping it complete

`tests/test_brain_knowledge.py` fails when a registered command has no card, when a card names a command that does
not exist, when a glossary word names a missing tool, a platform has no dated source, or a routed AI task has no
row. **A new command needs one line in a family file** (`"area.verb": {}`); an important one gets notes.
`brain_knowledge.problems()` says in plain words what is missing.

Extensions: the first-party extensions' commands (asset.*, publish.*) are read from their source (no window
needed), and any extension started in the window is in the live registry.

## Calls for planners (BRAIN)

```python
import brain_knowledge
seen = brain_knowledge.understand(instruction_text, video_map=vmap)      # rules only; add provider= for unread words
block = brain_knowledge.cards_prompt(seen["intents"], seen["kind"], budget_chars=1800,
                                     platform=seen["platform"], avoid=seen["avoid"])
words = brain_knowledge.concepts_prompt(seen["intents"], budget_chars=600)
```

- `understand()` returns intents (glossary ids in the order said), avoid ("no music", "zoom mat karo"), platform,
  aspect, length_s / target_s, kind (edit_brief.KINDS), style words and settings, the Auto Edit goal, families,
  card ids, the words read and unread, what the model filled, notes and a one-line summary.
- `relevant_cards()` gives the few cards that matter, each short, inside the budget. Owner-only commands
  (`auto_plan.NOT_FOR_MODELS`, cards with need "owner") and commands not registered in this session are never
  offered to a model. A card's limits (Islamic rules) are never cut from its text.

## Help > What Cutroom Can Do

`write_capabilities_page(data_dir / "HELP")` writes `what-cutroom-can-do.html` and the window opens it in the
browser: the AI jobs table, the platforms, the editing words, every tool by group with its notes, and every menu
command. It is made from the live catalog, so it is current after every update.

## Example readings

| Words | Intents | Platform / kind | Goal |
|---|---|---|---|
| isko reel bana do | reel | instagram_reels, 9:16, 15-90 s | daily_short |
| motion graphics ke sath | motion_graphics | - | polish |
| simple captions | captions (style: graphics none) | - | captions |
| bayan ka short | bayan, short_video | youtube_shorts, bayan_short, 30-60 s | daily_short |
| music nahi, sirf nasheed lagao aur pauses hata do | nasheed, clean_talk; avoid music | - | clean_talk |
