"""The edit design: the planning model writes the plan of the whole edit in words FIRST, and Cutroom follows it (the
owner, 17 Nov 2026: "instead of Vidu understanding my editing instruction, it passes it to Claude CLI, and Claude
explains what a full edit looks like, which animations are needed and which tools to use, and then it does it").

ask(provider, instruction, brief, seen=..., tools=...)  -> Design | None
    One request: the owner's words as he wrote them, what is said (the brief's moments and lines), what a model on
    this PC saw in the frames, the styles, the crafts and the kinds of ready animation Cutroom has. The answer
    (DESIGN_SCHEMA): a plain explanation of the edit, its style, how many graphics, the crafts (captions, colour,
    voice cleaning, transitions) and up to MAX_ANIMATIONS animations, each with the spoken words it goes with and the
    kind of moment it shows.
apply(instruction, design)  -> the instruction the brain plans with: the design's style and crafts as the owner's
    asks (the rules' reading stays only where the design said nothing; a style he taught is kept).
plan_text(design)  -> the text the brain's own choices follow ("THE EDIT PLAN ...").
tool_steps(design) -> the design's own tool steps (up to MAX_TOOLS commands by name, from tools_text's list: every
    tool a model may use except those that cut or reorder the main timeline - the brain's structure owns those);
    the runtime checks each on a copy and repair() asks the model once to correct the ones that failed.

Nothing here changes the project; content rules (recitation, Quran text, no music on an Islamic video) are kept
by the compiler and the checks whatever the design says.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

MAX_ANIMATIONS = 20  # One picture for every idea (the rule book, 18 Nov 2026).
MAX_TOOLS = 8
# Tools the design may not name: the brain's structure cuts and orders the timeline (its ranges and the graphics'
# times are computed for it), and the project's own settings are the owner's.
BLOCKED_PREFIXES = ("timeline.", "sequence.", "project.", "clip.remove", "clip.split", "clip.trim", "clip.move",
                    "clip.ripple", "clip.reorder", "media.remove", "track.remove", "marker.", "export.", "publish.")
# The brain's own moves, then every kind of moment the ready animations show (preset_registry.KINDS).
OWN_KINDS = ("emphasis_word", "icon", "lower_third")


def _preset_kinds() -> dict:
    import preset_registry
    return {key: value for key, value in preset_registry.KINDS.items() if key != "owner_quote"}


ANIMATION_KINDS = OWN_KINDS + tuple(_preset_kinds())
# The pieces the design may place: the ones made by hand for the owner's IMG_7188 "edited like b1v03" (16 Nov 2026)
# and kept as ready UI moments (preset_registry "moment.*"); the word captions are the captions' own job. The
# generic pieces (word pops, echo text, light sweeps, icons) are left out: the owner called them useless.
CAPTION_PIECES = ("moment.word_captions",)


def pieces() -> dict:
    """{piece id: what it shows} of the pieces the design may place: the b1v03 moment pieces AND Cutroom's own
    animated templates with content (edit_compile.design_piece: not a generic pop, echo or icon, never a hadith or
    prayer-times card). The owner, 20 Nov 2026 (decision 81): Claude must know every animation Cutroom has - the
    design was offered the 12 b1v03 pieces only."""
    import preset_registry
    from edit_compile import design_piece, word_echo
    # Only a piece that stands alone: an underline draws under words on screen and has no words of its own. A piece
    # that only repeats the spoken words is left out: the captions show them (2 Dec 2026, "a third caption on top").
    return {record.id: record.shows for record in preset_registry.records()
            if design_piece(record.id) and record.id not in CAPTION_PIECES and record.standalone
            and not word_echo(record.id)}
SYSTEM = ("You are a senior video editor and motion designer. You plan a complete, professional edit of one video "
          "for an automatic editor that will carry out your plan with its tools. Be concrete, follow what is really "
          "said and shown, never invent facts, names or text that is not in the video. Answer with one JSON object "
          "that follows the schema.")


# The owner's edit of 1 Dec 2026: the design told him "You need to record it and add it to the Media Bin" and
# "There is no nasheed in the Media Bin yet" - while Cutroom put its own nasheed bed under the voice. He gives a
# video and wants it finished; he never wants a list of things to do. The explain names only what the edit does.
NO_EXCUSES = ("Describe only what this edit DOES. Never ask the owner to record, add, upload or choose anything, "
              "and never say what you cannot do: Cutroom brings its own music and nasheed beds, sound effects, "
              "B-roll and animations, so when the Media Bin has none of his own, Cutroom's are used.")


@dataclass
class Design:
    explain: str
    style: str
    graphics: str
    energy: str = ""
    mood: str = ""
    captions: bool = True
    colour: bool = True
    voice_clean: bool = True
    transitions: bool = False
    animations: list = field(default_factory=list)   # [{"at", "words", "kind", "why"}]
    title: str = ""                                  # The opening title (at most 6 words), "" for none
    tools: list = field(default_factory=list)        # [{"cmd", "args", "why"}]: tool steps by name
    motion_look: str = ""                            # The animations' colour set (motion_look.LOOKS), "" = style's
    broll: list = field(default_factory=list)        # [{"at", "words", "query", "why"}]: stock B-roll moments
    caption_style: str = ""                          # A style of caption_styles.STYLES by id ("": Cutroom's)
    sacred: list = field(default_factory=list)       # [{"at", "kind": verse / hadith / dua, "words"}] said
    behind: dict = field(default_factory=dict)  # The speaker's person mask record (the runtime's):
    # Remotion pieces then sit behind his head (b1v03).
    story: dict = field(default_factory=dict)        # {"style", "beats": [{"start", "end", "words", "what"}]} or {}
    # The editor's own punch-ins (the owner, 4 Dec 2026: "you decide what the edit needs, Vidu operates"): [{"at",
    # "words", "why"}]; none named = Cutroom's own (the key moments), [] after the design said "none" stays none.
    zooms: list | None = None
    # The colour grade the editor chose for THIS footage (auto_colour.GRADES), "" = Cutroom's (by the mood). Proof
    # run 6: the design wanted "warm, skin natural, a little contrast" and the mood "serious" gave a moody grade.
    grade: str = ""

    def to_dict(self) -> dict:
        return {"explain": self.explain, "style": self.style, "graphics": self.graphics, "energy": self.energy,
                "mood": self.mood, "captions": self.captions, "colour": self.colour, "voice_clean": self.voice_clean,
                "transitions": self.transitions, "animations": list(self.animations), "title": self.title,
                "tools": list(self.tools), "motion_look": self.motion_look, "broll": list(self.broll),
                "caption_style": self.caption_style, "sacred": list(self.sacred), "story": dict(self.story),
                "zooms": None if self.zooms is None else list(self.zooms), "grade": self.grade}


REFERENCES = Path(__file__).resolve().parent / "knowledge" / "references"
GUIDE = Path(__file__).resolve().parent / "knowledge" / "pro_editor_guide.md"


def guide_text() -> str:
    """The professional editor's guide (knowledge/pro_editor_guide.md): how, when and where each tool is used, for
    the design and the review (the owner, 4 Dec 2026: "act like a professional editor; Vidu is your agent"). ""
    when the file is missing."""
    try:
        return GUIDE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def reference_for(words: str) -> dict | None:
    """The reference edit the owner's words name (knowledge/references/<id>.json: its "names" as whole words, case
    left out), None when they name none. A damaged file is skipped."""
    import json
    import re
    plain = str(words or "").casefold()
    for path in sorted(REFERENCES.glob("*.json")):
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(card, dict):
            continue
        for name in card.get("names") or []:
            if re.search(r"(?<![\w])" + re.escape(str(name).casefold()) + r"(?![\w])", plain):
                return card
    return None


def reference_text(card: dict | None) -> str:
    """The reference edit for the design request: what was measured, and the owner's approved edit line by line."""
    if not card:
        return ""
    approved = card.get("approved") or {}
    lines = [f"THE REFERENCE EDIT THE OWNER NAMED ({card.get('id')}): {card.get('title', '')}",
             *[f"- {item}" for item in card.get("measured") or []]]
    if approved:
        lines += [approved.get("about", ""), "Line -> piece (what it shows):"]
        lines += [f'- "{said}" -> {piece} ({shows})' for said, piece, shows in approved.get("pieces") or []]
        if approved.get("key_words"):
            lines.append("Key words in the cream serif: " + ", ".join(approved["key_words"]))
        if approved.get("pace"):
            lines.append("Pace: " + approved["pace"])
    lines.append("Follow this reference as closely as the video allows: the same density, the same kind of piece "
                 "for the same kind of line, the same look.")
    return "\n".join(line for line in lines if line)


def allowed_tools() -> list[str]:
    """The tools the design may name: every command a model may use now (brain_knowledge: registered, not the
    owner's own), less BLOCKED_PREFIXES and the commands that only answer a question (their catalog example changes
    nothing: a search, a list) - as a plan step one always "changed nothing" and failed (20 Nov 2026:
    motion.assets_search in the owner's IMG_7233 edit; broll.propose, whose moments now come as the design's
    "broll")."""
    import brain_knowledge
    import command_layer
    return sorted(card.id for card in brain_knowledge.cards().values()
                  if not card.owner_only and card.live and not card.id.startswith(BLOCKED_PREFIXES)
                  and not _asks_only(command_layer.REGISTRY.get(card.id)))


def _asks_only(spec) -> bool:
    """Whether a command only answers a question (its catalog example expects the project unchanged)."""
    example = getattr(spec, "example", None) or {}
    return isinstance(example, dict) and example.get("expect") == "same"


def tools_text(kind: str = "", notes_chars: int = 320) -> str:
    """Every tool the design may name: its exact form (auto_plan.command_list: each argument's type and allowed
    values - the names alone made a strong model send a list where a number belongs) and the editor's notes from
    its card (when not, where, limits; brain_knowledge)."""
    import json
    import auto_plan
    import brain_knowledge
    import command_layer
    cards = brain_knowledge.cards()
    lines = []
    for command_id in allowed_tools():
        form = auto_plan.command_list([command_layer.get(command_id)]).strip()
        notes = cards[command_id].notes
        said = [f"{label}: {notes[key]}" for key, label in (("not_when", "Not when"), ("where", "Where"),
                                                          ("limits", "Limits")) if notes.get(key)]
        if kind and (notes.get("by_kind") or {}).get(kind):
            said.insert(0, f"For this video: {notes['by_kind'][kind]}")
        extra = " ".join(said)
        example = (cards[command_id].example or {}).get("args")
        shown = json.dumps(example, ensure_ascii=False) if isinstance(example, dict) else ""
        lines.append(form + (f" [{extra[:notes_chars]}]" if extra else "")
                     + (f" Example args: {shown[:240]}" if shown else ""))
    return ("ALL TOOLS YOU MAY NAME in \"tools\" (each with its arguments' exact form, the editor's notes and an "
            "example; an @name in an example stands for an id of THIS timeline):\n"
            + "\n".join(lines))


def _tool_items(tools) -> dict:
    return {"type": "array", "maxItems": MAX_TOOLS, "items": {
        "type": "object", "additionalProperties": False, "required": ["cmd", "args_json", "why"],
        "properties": {"cmd": {"type": "string", "enum": list(tools)},
                       "args_json": {"type": "string", "maxLength": 4000},
                       "why": {"type": "string", "maxLength": 200}}}}


def _looks() -> dict:
    import motion_look
    return {key: f"{look.name}: {look.words}" for key, look in motion_look.LOOKS.items()}


def story_schema(styles) -> dict:
    """The design's "story": one style of the owner's Style Library by id ("" for none) and its beats."""
    return {"type": "object", "additionalProperties": False, "required": ["style", "beats"],
            "properties": {"style": {"type": "string", "enum": ["", *styles]},
                           "beats": {"type": "array", "maxItems": MAX_BEATS, "items": {
                               "type": "object", "additionalProperties": False,
                               "required": ["start", "end", "words", "what"],
                               "properties": {"start": {"type": "string"}, "end": {"type": "string"},
                                              "words": {"type": "string", "maxLength": 200},
                                              "what": {"type": "string", "maxLength": 300}}}}}}


def schema(tools=(), makes: bool = False, stories=()) -> dict:
    """``makes``: the model may describe a NEW animation (an item's "make", its piece then "") and choose its
    "engine" (MAKE_ENGINES) - Claude (CLI) only, which then builds it (hyperframes_maker or animation_maker).
    ``stories``: the Style Library's style ids - the design then names its "story" (story_schema)."""
    from edit_brief import ENERGIES, GRAPHICS, MOODS, STYLE_IDS
    text = {"type": "string"}
    named = {"tools": _tool_items(tools)} if tools else {}
    if stories:
        named["story"] = story_schema(stories)
    new = {"make": {"type": "string", "maxLength": 300},
           "engine": {"type": "string", "enum": ["", *MAKE_ENGINES]}} if makes else {}
    return {"type": "object", "additionalProperties": False,
            "required": ["explain", "style", "graphics", "energy", "mood", "captions", "colour", "voice_clean",
                         "transitions", "animations", "title", "motion_look", *named],
            "properties": {
                "explain": {"type": "string", "maxLength": 1200},
                "style": {"type": "string", "enum": list(STYLE_IDS)},
                "graphics": {"type": "string", "enum": list(GRAPHICS)},
                "energy": {"type": "string", "enum": ["", *ENERGIES]},
                "mood": {"type": "string", "enum": ["", *MOODS]},
                "title": {"type": "string", "maxLength": 60},
                "motion_look": {"type": "string", "enum": ["", *_looks()]},
                "grade": {"type": "string", "enum": ["", *_grades()]},
                "captions": {"type": "boolean"}, "colour": {"type": "boolean"},
                "voice_clean": {"type": "boolean"}, "transitions": {"type": "boolean"},
                "animations": {"type": "array", "maxItems": MAX_ANIMATIONS, "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["at", "words", "piece", "kind", "why", *new],
                    "properties": {"at": text, "words": {"type": "string", "maxLength": 160},
                                   "piece": {"type": "string", "enum": [*pieces(), *([""] if makes else [])]},
                                   **new,
                                   "kind": {"type": "string", "enum": list(ANIMATION_KINDS)},
                                   "why": {"type": "string", "maxLength": 200}}}},
                "caption_style": {"type": "string", "enum": ["", *_caption_styles()]},
                "sacred": {"type": "array", "maxItems": 30, "items": {
                    "type": "object", "additionalProperties": False, "required": ["at", "kind", "words"],
                    "properties": {"at": text, "kind": {"type": "string", "enum": list(SACRED_KINDS)},
                                   "words": {"type": "string", "maxLength": 200}}}},
                "zooms": {"type": "array", "maxItems": MAX_ZOOMS, "items": {
                    "type": "object", "additionalProperties": False, "required": ["at", "words", "why"],
                    "properties": {"at": text, "words": {"type": "string", "maxLength": 160},
                                   "why": {"type": "string", "maxLength": 200}}}},
                "broll": {"type": "array", "maxItems": MAX_BROLL, "items": {
                    "type": "object", "additionalProperties": False, "required": ["at", "words", "query", "why"],
                    "properties": {"at": text, "words": {"type": "string", "maxLength": 160},
                                   "query": {"type": "string", "maxLength": 60},
                                   "why": {"type": "string", "maxLength": 200}}}},
                **named}}


MAKE_TEXT = ("- a NEW animation: when no piece above pictures a line that needs a picture (a coin stack, a chart, "
             "a progress bar, a checklist ...), leave its piece \"\" and describe the new one in \"make\" in one or "
             "two plain sentences: what it shows and how it moves, with the exact words it shows, and choose its "
             "\"engine\": \"hyperframes\" (an HTML page: words and typography, lists and checklists, steps, simple "
             "drawn shapes and icons, data cards, bars and counters - quick to write and render, use it for most "
             "new pieces) or \"remotion\" (complex motion: many drawn objects moving together, stacks that build, "
             "growing charts, the b1v03 helpers - slower to write and render). Cutroom has it built in the same "
             "glass look. At most {limit} new ones; \"make\" and \"engine\" are \"\" for every other animation; "
             "never one for a verse, a hadith or a dua.")
# The engines a new animation can be made with (agent_runtime._make_animations: hyperframes_maker / animation_maker).
MAKE_ENGINES = ("hyperframes", "remotion")
SHEET_TEXT = ("The attached pictures are contact sheets of the WHOLE video ({count}): small frames in time order, "
              "left to right and top to bottom, one every few seconds and one in every shot, each labelled with its "
              "number and its time (m:ss.s). Look at all of them before you plan: the light, his clothes, the room, "
              "where his face and hands are, what is shown and where the shots change - then choose the colours, "
              "the places and the moments.")
MAX_BEATS = 12  # Story beats a design may name (decision 84).
STORY_TEXT = """THE STORY (decision 84; the main animation path): Claude writes this video's whole animation as one page in
ONE style of the owner's Style Library, timed to his edited words, with its own sound. Choose the style that fits his
words and this video (a style "drawn over footage" keeps him on screen the whole video; the others take the full
screen only in the beats) and name it in "story". The owner wants this for EVERY video that has graphics: it is far
better than the small ready pieces ("our is a flop piece and his is amazing"); "style" "" (no story) only when his
words say no graphics or no animation. "beats": where a picture explains what he says - a list, a number, a
comparison, a process, a key term, a before / after - each with "start" and "end" (m:ss.s on this video's time, at
whole words), the exact "words" he says there and "what" it shows (2 to 6 words on screen, spelled as he says them).
His personal and emotional lines stay on the plain speaker. A calm video may have few beats; a Short has at least
two. A style drawn over his footage needs no beats (it covers the whole video). None in a Quran verse, hadith or
dua. The "animations" above are then only for moments the story does not cover (they are left out under it).
STYLES (id for "story" | name | family | size | over his footage or full-screen graphics | look):"""
MAX_ZOOMS = 8  # Punch-ins the editor may name (each held about 3 s, 2 Dec 2026).
MAX_BROLL = 8  # Stock B-roll moments a design may name (the owner, 20 Nov 2026: free stock, found by Cutroom).
MAX_MADE = 4  # New animations Claude makes for one video (the owner, 18 Nov 2026: lift the 2-animation limit).


# How many graphics a design asks for (stage 3.3). Proof run 2 (2 Dec 2026): the prompt said "a calm, minimal edit
# may have very few", so Claude asked for about 5 animations in a 50 s talk; the owner (18 Nov): "an animation
# should come every 2nd-3rd second - basic editing principles", and (20 Nov) "a graphic only where the words call
# for it". Both hold: the numbers come from the video's length, and every graphic stays on words that call for it.
HEAVY_ANIMATION_S = (6, 4)   # "heavy": one animation every 6 to 4 seconds of talk ...
HEAVY_BROLL_S = (10, 6)      # ... and one B-roll every 10 to 6 seconds; "light": about half of each.


def _about(seconds: float, every: tuple, most: int, share: float = 1.0) -> tuple[int, int]:
    """(fewest, most) graphics for ``seconds`` of talk at one every ``every`` (slow, fast) seconds, times ``share``,
    at least 1, never over ``most``."""
    low = max(1, min(most, round(seconds / every[0] * share)))
    return low, max(low, min(most, round(seconds / every[1] * share)))


def number(item, name: str, default: float) -> float:
    """``item``'s ``name`` as a number; ``default`` when it has none (a brief or an instruction from an older or a
    partial caller)."""
    value = getattr(item, name, default)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else float(default)


def density_text(brief, instruction=None) -> str:
    """How many animations and B-roll moments the design asks for, as numbers for THIS video: about one animation
    per 4-6 s and one B-roll per 6-10 s for "heavy", about half for "light" (the length the owner asked for when it
    is shorter than the video)."""
    seconds = max(1.0, number(brief, "duration_ms", 0.0) / 1000)
    asked = number(instruction, "length_s", 0.0)
    if 0 < asked < seconds:
        seconds = asked
    heavy_a, heavy_b = _about(seconds, HEAVY_ANIMATION_S, MAX_ANIMATIONS), _about(seconds, HEAVY_BROLL_S, MAX_BROLL)
    light_a = _about(seconds, HEAVY_ANIMATION_S, MAX_ANIMATIONS, 0.5)
    light_b = _about(seconds, HEAVY_BROLL_S, MAX_BROLL, 0.5)

    def count(pair) -> str:
        return str(pair[0]) if pair[0] == pair[1] else f"{pair[0]}-{pair[1]}"
    return (f"How many: with graphics \"heavy\", about one animation every 4-6 s of talk and one B-roll every 6-10 s - "
            f"this video is {seconds:.0f} s: about {count(heavy_a)} animations and {count(heavy_b)} B-roll moments, "
            f"each on a line that really says it; with \"light\" about half (about {count(light_a)} animations and "
            f"{count(light_b)} B-roll moments); with \"none\" none.")


def request(instruction, brief, *, seen=(), tools: str = "", styles: str = "", timeline: str = "",
            guidelines: str = "", makes: bool = False, rules: str = "", pictures: int = 0,
            sheets: bool = False, stories: str = "") -> str:
    """The one request: everything the editor knows about the video and what Cutroom can do. The tool manual comes
    first: it is the same text in every request of an edit (the design, the review rounds), so Anthropic's prompt
    cache can read it instead of the model reading it again (decision 83: tokens matter). ``sheets``: the pictures
    are contact sheets of the whole video (SHEET_TEXT), not single frames."""
    from edit_brief import STYLE_TITLES
    lines = [tools, ""] if tools else []
    lines += ([guidelines, "(These are the owner's standing guidelines: the mistakes he pointed out before. "
               "Follow every one; they win over everything below.)", ""] if guidelines else [])
    lines += [f"THE OWNER'S WORDS (as he wrote them; English, Urdu or Roman Urdu): \"{instruction.text}\"",
             "", "THE VIDEO (measured by Cutroom):", brief.text()[:7000]]
    if seen:
        lines += ["", "WHAT THE VIDEO SHOWS (a model on this PC looked at frames):", *seen]
    if pictures and sheets:  # The whole video before the design (decision 83, 20 Nov 2026).
        lines += ["", SHEET_TEXT.format(count=pictures)]
    elif pictures:  # The frames the owner allowed (the working-guide audit, 18 Nov 2026: the design saw none).
        lines += ["", f"The attached pictures are frames of this video ({pictures}, in time order): look at the "
                  "light, his clothes, the room and where his face is before you choose the colours and places."]
    lines += ["", "STYLES Cutroom can build (choose one): "
              + "; ".join(f"{key} = {title}" for key, title in STYLE_TITLES.items())]
    if styles:
        lines += [styles]
    lines += ["", "CRAFTS: captions from the transcript; colour (white balance first, then the style's light look); "
              "voice cleaning (the offline Talk chain); transitions only at real scene changes.",
              "", "ALL THE ANIMATION PIECES Cutroom has (the pieces of the owner's b1v03 reference edit - examples, "
              "not the default - and Cutroom's own animated templates; choose one by its id for each animation, "
              "the one that pictures that line best, and vary them):",
              *(f"{key} = {words}" for key, words in pieces().items()),
              "- sacred: EVERY Quran verse, hadith or dua that is said (\"at\" m:ss, \"kind\", the words as heard); "
              "[] when none. Cutroom then treats the video as an Islamic one (no music, nasheeds only, no sound "
              "effects) and never cuts, zooms or covers those words.",
              "", "CAPTION STYLES (choose one by id in caption_style, for this video and the owner's words; \"\" "
              "lets Cutroom choose):",
              *(f"{key} = {words}" for key, words in _caption_styles().items()),
              "", "KINDS OF MOMENT (say which kind the line is, for the piece's mode): "
              + ", ".join(_preset_kinds())]
    lines += ["", guide_text()]  # How, when and where a professional uses each tool (the owner, 4 Dec 2026).
    if rules:  # The rule book from his 55 professional training Shorts (style_rulebook.design_text).
        lines += ["", rules]
    reference = reference_text(reference_for(instruction.text))
    if reference:
        lines += ["", reference]
    if tools:
        lines += ["", "(The tools you may name are listed at the start of this request.)"]
    if timeline:
        lines += ["", "THE TIMELINE (ids for the tools' arguments):", timeline]
    if stories:  # The Style Library's menu (story_menu): the story is the main animation path.
        lines += ["", STORY_TEXT, stories]
    if talk_share(brief) < TALK_SHARE:
        lines += ["", NO_TALK_TEXT]
    lines += ["", "Plan the COMPLETE edit a professional would make of this video for these words:",
              "- explain: in plain, short English, what the finished edit will look like and why (the look, the "
              "pace, the captions, the colour and the sound, the animations and where). " + NO_EXCUSES,
              "- style, graphics (none / light / heavy), energy and mood.",
              "- captions, colour, voice_clean, transitions: true or false.",
              "- motion_look: the colour set of every animation, chosen so it sits well on THIS footage's colours "
              "(look at the frames: the light, the clothes, the background); \"\" keeps the style's own. "
              + "; ".join(f"{key} = {words}" for key, words in _looks().items()),
              "- grade: the colour grade a colourist would give THIS footage, true to the look you describe in "
              "explain (look at the frames: the skin, the light, the clothes); \"\" lets Cutroom pick it by the mood. "
              + "; ".join(f"{key} = {words}" for key, words in _grades().items()),
              "- title: the opening headline, 1 to 3 short words, at most 4 (it goes big behind the speaker's head, "
              "on one line), in the "
              "video's language, built from what is really "
              "said (the hook); a phrase that makes sense on its own, never a piece of a sentence; \"\" when the "
              "video should open on the speaker's words alone.",
              f"- animations: at most {MAX_ANIMATIONS}, each tied to words that are really said (copy the exact "
              "words from the "
              "video's lines in \"words\", with the time in \"at\" as m:ss); the piece (by id) that shows it best "
              "- a number in a ring or a dot grid, a tutorial or lesson as a media card, money as falling notes, "
              "clients as rows, messages as a notice stack, days as a day grid, a turn as the inverted word ...; the "
              "kind of moment; why it helps. These are the ONLY graphics besides the captions and the opening "
              "title. " + density_text(brief, instruction) + " A graphic goes only where the words call for it, "
              "each on the line it pictures: a line that has a number, money, a lesson or "
              "tutorial, clients or people, messages, days, a turn (but) or a profile / brand may get its piece. A piece "
              "that shows a fact (a number ring or dot grid, a day grid, the inverted word, a notice stack, client "
              "rows) is placed only where the line says that fact. None over a Quran verse, hadith or dua. If "
              "nothing is said, tie them to what is shown and leave \"words\" empty.",
              *([MAKE_TEXT.format(limit=MAX_MADE)] if makes else []),
              f"- zooms: up to {MAX_ZOOMS} punch-ins, as a professional editor places them: on the strongest "
              "word of a line (the hook, a number, a turn, the promise), never two within 4 seconds, never on a "
              "Quran verse, hadith or dua, never while a graphic or B-roll covers him; \"at\" (m:ss) and \"words\" "
              "exactly as said, why. Each goes in between two words (about 12 %) and holds about 3 seconds. [] "
              "for a calm video; these are the ONLY zooms.",
              f"- broll: up to {MAX_BROLL} moments where a short stock video (B-roll) of what is said shows it "
              "better than the face - as many as the numbers above, never in the first 2 seconds, never on a "
              "Quran verse, hadith or dua; \"at\" (m:ss) and \"words\" exactly as said; \"query\": 2 to 4 ENGLISH "
              "words for a stock video search of something that can be filmed (\"office workers typing\", \"stack "
              "of coins\", \"mosque at sunset\", \"robot arm factory\"), never a person's name or a brand. Cutroom "
              "finds and places it (Pexels, Pixabay, Openverse) with its credit.",
              "Never put text the video does not support.",
              "Never write a Quran verse, its translation or a hadith yourself, and never call a piece's words a "
              "verse or the Quran (\"آیت\", \"قرآن\", \"verse\"): Cutroom shows a verse only from the verified "
              "text, as its Quran captions; a piece may name the lesson (patience, صبر)."]
    if timeline:
        lines += ["", EDITOR_MENU,
                  f"- tools: the editor's techniques this video needs, as steps (at most {MAX_TOOLS}) with the tools "
                  "listed above, by name: for each moment that one serves better than a plain shot, choose it and "
                  "say why; choose none where the speaker alone is strongest. cmd, args_json (its arguments as one "
                  "JSON object, with the timeline's ids and ms) and why. The captions, the cuts, the colour, the "
                  "voice and the animations above are built for you: never repeat them here."]
    return "\n".join(lines)


def read(answer) -> Design | None:
    """The answer as a Design; None when it is not one (the rules' reading then stands)."""
    from edit_brief import ENERGIES, GRAPHICS, MOODS, STYLE_IDS
    if not isinstance(answer, dict) or answer.get("style") not in STYLE_IDS:
        return None
    animations = []
    for item in answer.get("animations") or []:
        if isinstance(item, dict) and item.get("kind") in ANIMATION_KINDS:
            found = {key: " ".join(str(item.get(key) or "").split())[:200] for key in ("at", "words", "kind", "why")}
            found["piece"] = item.get("piece") if item.get("piece") in pieces() else ""
            found["make"] = "" if found["piece"] else " ".join(str(item.get("make") or "").split())[:300]
            found["engine"] = item.get("engine") if found["make"] and item.get("engine") in MAKE_ENGINES else ""
            animations.append(found)
    return Design(explain=" ".join(str(answer.get("explain") or "").split())[:1200], style=answer["style"],
                  graphics=answer.get("graphics") if answer.get("graphics") in GRAPHICS else "",
                  energy=answer.get("energy") if answer.get("energy") in ENERGIES else "",
                  mood=answer.get("mood") if answer.get("mood") in MOODS else "",
                  captions=answer.get("captions") is not False, colour=answer.get("colour") is not False,
                  voice_clean=answer.get("voice_clean") is not False, transitions=answer.get("transitions") is True,
                  animations=animations[:MAX_ANIMATIONS],
                  title=" ".join(str(answer.get("title") or "").split()[:6])[:60],
                  tools=read_tools(answer.get("tools")), broll=read_broll(answer.get("broll")),
                  caption_style=answer.get("caption_style") if answer.get("caption_style") in _caption_styles()
                  else "", sacred=read_sacred(answer.get("sacred")),
                  motion_look=answer.get("motion_look") if answer.get("motion_look") in _looks() else "",
                  story=read_story(answer.get("story")), zooms=read_zooms(answer.get("zooms")),
                  grade=answer.get("grade") if answer.get("grade") in _grades() else "")


def _seconds(text) -> float | None:
    """m:ss.s (or seconds) as seconds; None when it is not a time."""
    import re
    found = re.fullmatch(r"\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*s?\s*", str(text or ""))
    if not found:
        return None
    return int(found.group(1) or 0) * 60 + float(found.group(2))


def read_story(value, styles=None) -> dict:
    """{"style", "beats": [{"start", "end" (seconds), "words", "what"}]} of the answer's story; {} for none or a
    style not in ``styles``. Beats without a time, or ending before they start, are left out."""
    if not isinstance(value, dict) or not str(value.get("style") or "").strip():
        return {}
    style = str(value["style"]).strip()
    if styles is not None and style not in styles:
        return {}
    beats = []
    for item in value.get("beats") or []:
        if not isinstance(item, dict):
            continue
        start, end = _seconds(item.get("start")), _seconds(item.get("end"))
        if start is None or end is None or end <= start:
            continue
        beats.append({"start": round(start, 2), "end": round(end, 2),
                      "words": " ".join(str(item.get("words") or "").split())[:200],
                      "what": " ".join(str(item.get("what") or "").split())[:300]})
    return {"style": style, "beats": sorted(beats, key=lambda beat: beat["start"])[:MAX_BEATS]}


CHOSEN_STYLE_TEXT = ("THE OWNER CHOSE THIS STYLE for this edit in the Style Library: name \"{key}\" in \"story\" "
                     "(it is the only style offered) and plan its beats.")


def story_menu(tall: bool | None = None) -> tuple[str, list[str]]:
    """(the Style Library's menu for the design request, its style ids); ("", []) without the library. ``tall``:
    only the tall (True) or wide (False) styles."""
    try:
        import style_library
        every = style_library.load_styles()  # His library folder and Cutroom's own styles
        # "Use for the next edit" in the Style Library panel: only his chosen style, whatever its shape.
        chosen = [card for card in every if style_library.next_style() and card.key == style_library.next_style()]
        styles = chosen or [card for card in every if tall is None or (int(card.height) > int(card.width)) == tall]
    except Exception:  # noqa: BLE001 - no library: the design has no story
        return "", []
    if not styles:
        return "", []
    menu = "\n".join(style_library.menu_lines(styles))
    if chosen:
        menu += "\n" + CHOSEN_STYLE_TEXT.format(key=chosen[0].key)
    return menu, [style.key for style in styles]  # The menu's first field


# The editor's menu (the owner, 20 Nov 2026, decision 83 e): in 28 Claude edits 22 used no tool at all - the request
# called tools "more steps ... when the crafts and animations do not", one line among 122 tools in a 35,000-token
# manual. This short menu of the techniques a professional editor reaches for, by purpose, comes before that manual
# so the design weighs them moment by moment; none is forced.
EDITOR_MENU = """THE EDITOR'S MENU (the techniques a professional editor weighs for each moment; the full manual of each tool is
above; choose only what serves the moment, and none where the speaker alone is strongest):
- Hook (first 3 s): a cold open is built for you; layout.split (two pictures side by side) or layout.focus_box (a card
  over a blurred copy) for a strong claim; clip.speed_ramp on a B-roll entrance. Not when the first words are a verse.
- Emphasis on a word: title.behind_speaker (big words behind the head), kinetic.insert (moving type), callout.insert
  (a pointer to a thing in the frame), clip.freeze_frame (a held frame for the punchline). At most one in 8 s.
- Explain a fact: chart.insert (numbers that change), counter.insert (a number that counts), map.insert (a place),
  graphic.insert_ui_moment (a phone / app screen), template.insert (a ready layout). Only where the line says it.
- Pace: clip.speed (a slow or fast stretch of B-roll, never of speech or recitation), clip.speed_ramp, transition.add
  between scenes (not at every jump cut), layout.band (a band layout for a list).
- Frame: clip.reframe / clip.framing (follow the speaker in a vertical crop), layout.speaker (where the speaker sits),
  layout.new_background (a new background behind a cut-out speaker), layout.cutout_sticker.
- Sound: audio.volume_key (duck under a moment), audio.fit_nasheed (a nasheed under the talk), audio.match_loudness.
  Effects, mixes at cuts and a bed come from the owner's words, not from here.
- Look: effect.color_match (match two shots), graphic.adjustment_layer (one grade over a stretch), effect.add (a film
  look, a vignette) - gently; the footage's own colour correction is built for you."""


SACRED_KINDS = ("verse", "hadith", "dua")


def read_sacred(items) -> list[dict]:
    """[{"at", "kind", "words"}] of the Quran verses, hadith and duas the answer says are spoken."""
    found = []
    for item in items or []:
        if isinstance(item, dict) and item.get("kind") in SACRED_KINDS and str(item.get("at") or "").strip():
            found.append({"at": " ".join(str(item["at"]).split())[:12], "kind": item["kind"],
                          "words": " ".join(str(item.get("words") or "").split())[:200]})
    return found[:30]


def _caption_styles() -> dict:
    """{id: "name - summary"} of the caption style library (caption_styles.STYLES); {} without it."""
    try:
        import caption_styles
    except ImportError:
        return {}
    return {key: f"{style['name']} - {style.get('summary', '')}".strip(" -")
            for key, style in caption_styles.STYLES.items()}


TALK_SHARE = 0.3  # Below this share of talk a video has no talk (edit_compile's rule).
NO_TALK_TEXT = ("THIS VIDEO HAS NO TALK (nobody speaks to the camera): the viewer must still understand it at once. "
                "- title: REQUIRED here - 1 to 4 words that name what is seen (\"Reading Time\", \"Our Classroom\"), "
                "never a person's name. - animations: 2 or 3 short labels, each 1 to 3 words in \"words\" naming "
                "what is seen at its \"at\" time (\"Boys' class\", \"Story time\"), placed on free space, never on "
                "a face. - captions false (no words are spoken). The music and the cut carry the pace.")


def talk_share(brief) -> float:
    """The share of the video with talk; 1.0 (a talk) when the brief has no number for it."""
    return number(brief, "talk_share", 1.0)


def opening_title(design, chosen, talk: bool) -> dict:
    """The opening title of a designed edit ({language: words}): the design's own title; on a talk with none, no
    title (it opens on his words alone, never a piece of a sentence); on a video with NO talk, the title Cutroom's
    choices wrote about what is seen (``chosen``) - proof run 4, IMG_0012 (a classroom with no talk): the design's
    empty title erased it and nothing told the viewer what the video is."""
    if design.title:
        import polish_recipe
        return {"ur" if polish_recipe._ARABIC_SCRIPT.search(design.title) else "en": design.title}
    return {} if talk else dict(chosen or {})


def _grades() -> dict:
    """{grade: what it looks like} of auto_colour.GRADES (the design's "grade")."""
    import auto_colour
    return {name: grade["title"] for name, grade in auto_colour.GRADES.items()}


def read_zooms(items) -> list[dict] | None:
    """[{"at", "words", "why"}] of the answer's punch-ins that have a time (at most MAX_ZOOMS); None when the answer
    names no "zooms" at all (Cutroom's own then)."""
    if not isinstance(items, list):
        return None
    found = []
    for item in items:
        if isinstance(item, dict):
            clean = {key: " ".join(str(item.get(key) or "").split())[:160] for key in ("at", "words", "why")}
            if clean["at"]:
                found.append(clean)
    return found[:MAX_ZOOMS]


def read_broll(items) -> list[dict]:
    """[{"at", "words", "query", "why"}] of the answer's B-roll moments that have a search (at most MAX_BROLL)."""
    found = []
    for item in items or []:
        if isinstance(item, dict):
            clean = {key: " ".join(str(item.get(key) or "").split())[:160] for key in ("at", "words", "query", "why")}
            clean["query"] = clean["query"][:60]
            if clean["query"] and clean["at"]:
                found.append(clean)
    return found[:MAX_BROLL]


def read_tools(items, allowed=None) -> list[dict]:
    """[{"cmd", "args", "why"}] of the answer's tool steps whose arguments are one JSON object (others are left
    out); only allowed tools (default: allowed_tools())."""
    import json
    allowed = set(allowed_tools() if allowed is None else allowed)
    found = []
    for item in items or []:
        if not isinstance(item, dict) or item.get("cmd") not in allowed:
            continue
        try:
            args = json.loads(item.get("args_json") or "{}")
        except ValueError:
            continue
        if isinstance(args, dict):
            found.append({"cmd": item["cmd"], "args": args, "why": " ".join(str(item.get("why") or "").split())})
    return found[:MAX_TOOLS]


def ask(provider, instruction, brief, *, seen=(), tools: str = "", styles: str = "", timeline: str = "",
        guidelines: str = "", makes: bool = False, rules: str = "", images=(), sheets: bool = False,
        stories=("", ()), cancel_event=None, progress=None) -> Design | None:
    """The model's design of the edit; None without a model, without words, or when it fails. ``timeline`` (the
    project's tracks and clips with ids): the design may also name tool steps (``tools`` then lists every tool).
    ``sheets``: ``images`` are contact sheets of the whole video. The chosen model answers (never the lighter one)."""
    if provider is None or not getattr(instruction, "text", ""):
        return None
    import auto_plan
    from ai_providers import purpose
    named = allowed_tools() if timeline else ()
    menu, story_ids = stories if stories else ("", ())
    story_ids = list(story_ids) if menu else []
    try:
        with purpose("the edit design"):
            answer = auto_plan.ask(provider, SYSTEM, request(instruction, brief, seen=seen, tools=tools,
                                                             styles=styles, timeline=timeline, guidelines=guidelines,
                                                             makes=makes, rules=rules, pictures=len(images or ()),
                                                             sheets=sheets, stories=menu if story_ids else ""),
                                   schema(named, makes, story_ids), progress=progress, cancel_event=cancel_event,
                                   what="the edit design", images=list(images or ()) or None)
    except Exception:  # noqa: BLE001 - the rules' reading stands on its own
        if cancel_event is not None and cancel_event.is_set():
            raise
        return None
    design = read(answer)
    if design is not None and design.story and design.story["style"] not in story_ids:
        design.story = {}
    if design is not None and design.story:  # The Style Library panel's "Use for the next edit" is used up here.
        import style_library
        storyboard = style_library.next_storyboard()
        if style_library.used_next_style(design.story["style"]) and storyboard:
            design.story["storyboard"] = True
    return design


CRAFT_INTENTS = (("captions", "captions"), ("colour", "color_grade"), ("voice_clean", "audio_cleanup"),
                 ("transitions", "transitions"))


def apply(instruction, design: Design | None):
    """The instruction with the design's choices: its style (a style the owner taught stays), graphics, energy and
    mood; each craft it wants as one of the owner's asks, each it does not want avoided unless his own words ask
    for it. The instruction itself when there is no design."""
    if design is None:
        return instruction
    if not getattr(instruction, "taught", ""):
        instruction.style = design.style
    for name in ("graphics", "energy", "mood", "grade"):
        if getattr(design, name):
            setattr(instruction, name, getattr(design, name))
    asked = set(instruction.intents)
    for name, intent in CRAFT_INTENTS:
        if getattr(design, name):
            if intent not in instruction.intents:
                instruction.intents.append(intent)
            if intent in instruction.avoid:
                instruction.avoid.remove(intent)
        elif intent not in asked and intent not in instruction.avoid:
            instruction.avoid.append(intent)
    if "design" not in instruction.by_model:
        instruction.by_model.append("design")
    return instruction


def tool_steps(design: Design | None) -> list:
    """The design's tool steps as plan steps (auto_plan.Step), in its order."""
    if design is None:
        return []
    from auto_plan import Step
    return [Step(item["cmd"], dict(item["args"]), f"The plan: {item['why'] or item['cmd']}", 0.75)
            for item in design.tools]


REPAIR_SCHEMA_NOTE = "Give the corrected steps; leave a step out when it cannot be made right."


def repair(provider, failed, *, cancel_event=None, progress=None) -> list:
    """One correction round for the design's tool steps that failed on a copy: [(step, error)] -> the corrected
    steps (auto_plan.Step); [] when the model fails or leaves them out."""
    if provider is None or not failed:
        return []
    import json
    import auto_plan
    tools = allowed_tools()
    lines = ["These tool steps of your edit design failed when Cutroom ran them on a copy of the project:"]
    lines += [f"- {step.cmd} {json.dumps(step.args, ensure_ascii=False)[:600]}: {error[:300]}" for step, error in failed]
    every = tools_text().split("\n")
    forms = [line for line in every if any(line.startswith(f"- {step.cmd}(") for step, _error in failed)]
    lines += ["", "Their exact forms and working examples:", *forms, "", REPAIR_SCHEMA_NOTE]
    repair_schema = {"type": "object", "additionalProperties": False, "required": ["tools"],
                     "properties": {"tools": _tool_items(tools)}}
    from ai_providers import purpose
    try:
        with purpose("the corrected tool steps", light=True):  # A small question: the lighter model.
            answer = auto_plan.ask(provider, SYSTEM, "\n".join(lines), repair_schema, progress=progress,
                                   cancel_event=cancel_event, what="the corrected tool steps")
    except Exception:  # noqa: BLE001 - the failed steps are left out
        if cancel_event is not None and cancel_event.is_set():
            raise
        return []
    from auto_plan import Step
    return [Step(item["cmd"], dict(item["args"]), f"The plan (corrected): {item['why'] or item['cmd']}", 0.7)
            for item in read_tools((answer or {}).get("tools") if isinstance(answer, dict) else [], tools)]


def plan_text(design: Design | None) -> str:
    """The design for the brain's own choices: follow this plan."""
    if design is None:
        return ""
    lines = ["THE EDIT PLAN (the senior editor's design; follow it - put graphics where it says, of the kind it "
             f"says): {design.explain}"]
    for item in design.animations:
        words = f" on \"{item['words']}\"" if item["words"] else ""
        engine = {"hyperframes": " in HyperFrames", "remotion": " in Remotion"}.get(item.get("engine", ""), "")
        shown = item.get("piece") or (f"a new animation{engine} ({item['make']})" if item.get("make")
                                      else item["kind"])
        lines.append(f"- {item['at']}: {shown}{words} ({item['why']})")
    if design.story:
        beats = "; ".join(f"{beat['start']:g}-{beat['end']:g} s \"{beat['words']}\"" for beat in design.story["beats"])
        lines.append(f"- The story in the style {design.story['style']}: {beats or 'over the whole video'}")
    return "\n".join(lines)


__all__ = ["ANIMATION_KINDS", "BLOCKED_PREFIXES", "Design", "MAKE_ENGINES", "MAX_ANIMATIONS", "MAX_TOOLS",
           "allowed_tools", "apply", "read_story", "story_menu", "story_schema",
           "ask", "plan_text", "read", "read_tools", "repair", "request", "schema", "tool_steps", "tools_text"]
