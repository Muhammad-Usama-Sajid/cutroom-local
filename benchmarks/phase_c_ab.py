"""Phase C's A/B harness (docs/PHASE_C_SKILLS.md section 4; order of work step 15): the pairs the owner judges.

For each first-party skill (skills/<id>/) one golden task - a command fixture made real: the "basic" fixture as a
documentary, a Short, a Bayan and an Urdu talk to caption, and the "podcast" fixture, each with real picture and
sound made from test_media (the critic gate's portrait and footage, a voice whose word times are known, music) and
a transcript that matches the sound - is planned twice with the same model:

    skill pairs   the skill on (installed and enabled: progressive loading puts its text in the prompt) and off
    team pairs    the single planner and the team (agent_runtime.run_team), the skills on

The model is a scripted, deterministic stand-in by default: it answers the skill's approved example plan (the
example in skills/<id>/examples/, which is the skill-on plan of this very task) when the skill's full text is in the
request, and the task's plain plan (what the goal alone asks for; for the Bayan the rules-based pause cut) when it
is not, keeping only the commands the request's schema offers (a team role gets its share). So the A/B shows what a
skill changes in the prompt and how each plan fares in Cutroom's checks; which plan is better is the owner's call,
and the real models' A/B is run with --model (the model configured in Cutroom for plans; never by the tests).

Each pair gets a folder (benchmarks/phase_c_ab/<pair>/: the two plans as text, a still of each result and
pair.json) and a line in benchmarks/phase_c_ab.json: per side the proxy scores - the findings the critic still has
on the result, the steps, the time, the requests - and the skill's own checks (what its Do / Don't rules ask for,
measured on the result). The sides are shown as A and B in an order fixed per pair but not the same for all, so the
owner does not know which is which until choosing (ab_compare.py records the choice in <data>/ab_choices.json).

    python benchmarks/phase_c_ab.py [--skills bayan-etiquette,...] [--no-team] [--model] [--out ...] [--pairs ...]
    python benchmarks/phase_c_ab.py --write-examples     (regenerate the skills' example plans from the tasks)
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
for _path in (REPO, REPO / "benchmarks"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import critic_gate  # noqa: E402 - the gate's media helpers (portrait, footage, voice, music, faces)

SKILLS_DIR = REPO / "skills"
OUT = REPO / "benchmarks" / "phase_c_ab.json"
PAIRS_DIR = REPO / "benchmarks" / "phase_c_ab"
MEDIA_DIR = Path(tempfile.gettempdir()) / "cutroom-phase-c-media"
LIMITS = {"fix_rounds": 1, "time_s": 300.0, "tokens": 2_000_000}  # As the critic gate: the local model's round.
SOURCE_MS = 60000             # The fixtures' talk and podcast media are 60 s long.
GUEST_DB = -6.0               # The podcast guest's microphone is this much quieter than the host's.
STILL_HEIGHT = 360

# ----------------------------------------------------------------------------- the voice of the "basic" talk
# The basic fixture shows source 0-10 s (V1, clip "v1a") and 20-30 s ("v1b"). The voice speaks in sentences timed so
# both clip edges fall in pauses: (start ms, words, kind) - "quote" sentences have the slower rhythm of a recited
# verse (in the Urdu and Bayan transcripts they are Arabic).
SENTENCES = [(400, 5, "plain"), (3143, 4, "quote"), (7099, 5, "plain"), (10800, 6, "plain"), (14500, 7, "plain"),
             (20400, 5, "plain"), (23433, 4, "quote"), (27326, 5, "plain"), (30800, 7, "plain"),
             (35000, 6, "plain"), (39000, 4, "quote"), (42500, 7, "plain"), (47000, 6, "plain"),
             (51000, 8, "plain"), (55500, 5, "plain")]

TEXTS = {
    # The Urdu talk (the Bayan and the captions): verses where the voice recites.
    "ur": ["آج صبر کی بات کریں", "إِنَّ مَعَ الْعُسْرِ يُسْرًا", "مشکل کے ساتھ آسانی ہے",
           "زندگی میں ہر دن آسان نہیں", "مگر ہر مشکل کچھ سکھا جاتی ہے", "اللہ قرآن میں فرماتا ہے",
           "إِنَّ اللَّهَ مَعَ الصَّابِرِينَ", "اللہ صابروں کے ساتھ ہے", "اس لیے گھر میں نرمی سے بولیں",
           "بچوں کی بات غور سے سنیں", "الْحَمْدُ لِلَّهِ رَبِّ الْعَالَمِينَ", "شکر کرنے والا دل خالی نہیں رہتا",
           "چھوٹی نیکی بھی بڑی ہوتی ہے", "رسول اللہ ﷺ نے ہمیں نرمی سکھائی ہے", "آج سے یہ عادت اپنائیں"],
    # The English talk the Short is cut from.
    "en": ["let us talk about patience", "it is not easy", "but it really changes everything",
           "every family needs a little more", "patience than it thinks it has today",
           "one kind word changes everything",
           "I have seen it", "so start with your family", "listen first and then answer with care",
           "small habits make a home calm", "it takes some time", "good words open hearts that were closed",
           "try it at home this week", "and tell me what changed for you after", "thank you for listening today"],
    # The documentary's narration over the winter footage.
    "doc": ["that winter came too early", "the ground froze solid", "the trenches filled with snow",
            "nobody had expected it so soon", "supplies came late and in small loads", "then the order finally came",
            "hold the ridge tonight", "and somehow they held it", "for three nights nobody slept at all",
            "the radios went quiet after midnight", "and then came dawn", "the relief column arrived through the snow",
            "they were alive and finally home", "today the ridge is quiet under the snow",
            "but they still remember everything"],
}


def talk_words() -> list[dict]:
    """The talk's words: {"start", "end", "sentence", "quote"} on source time (fixed seed); a quote's words are
    slower with longer gaps. Every sentence ends at least 200 ms before the next one starts."""
    rng = random.Random(15)
    words = []
    for number, (start, count, kind) in enumerate(SENTENCES):
        at = start
        for _index in range(count):
            length = rng.randint(330, 460) if kind == "quote" else rng.randint(260, 430)
            words.append({"start": at, "end": at + length, "sentence": number, "quote": kind == "quote"})
            at += length + (rng.randint(430, 500) if kind == "quote" else rng.randint(110, 240))
        following = SENTENCES[number + 1][0] if number + 1 < len(SENTENCES) else SOURCE_MS
        if words[-1]["end"] > following - 200:
            raise ValueError(f"Sentence {number} runs into the next one.")
    return words


def transcript(language: str) -> tuple[list[list], list[list]]:
    """(cues, words) of the talk in a language: one cue per sentence [start, end, text] and every word
    [start, end, word], on source time."""
    words = talk_words()
    cues, timed = [], []
    for number, text in enumerate(TEXTS[language]):
        mine = [word for word in words if word["sentence"] == number]
        tokens = text.split()
        if len(tokens) != len(mine):
            raise ValueError(f"'{language}' sentence {number} has {len(tokens)} words for {len(mine)} spoken.")
        cues.append([mine[0]["start"], mine[-1]["end"], text])
        timed += [[word["start"], word["end"], token] for word, token in zip(mine, tokens)]
    return cues, timed


# ----------------------------------------------------------------------------- the podcast's two voices
def podcast_words() -> dict[str, list[dict]]:
    """{"host": words, "guest": words}: the podcast fixture's cues (command_fixtures.PODCAST_CUES) spoken - each
    cue's words spread over its time, longer words longer, a short gap between words and a longer one after a
    sentence. Every word: {"start", "end", "text", "cue"}."""
    from command_fixtures import PODCAST_CUES
    from subtitles import speaker_of
    result = {}
    for speaker, cues in PODCAST_CUES.items():
        words = []
        for number, (start, end, text) in enumerate(cues):
            tokens = speaker_of(text)[1].split()
            gaps = [450 if token[-1] in ".?!," else 140 for token in tokens[:-1]]
            room = (end - 300) - (start + 150) - sum(gaps)
            weights = [max(3, len(token.strip(".,?!"))) for token in tokens]
            at = start + 150
            for index, token in enumerate(tokens):
                length = max(180, int(room * weights[index] / sum(weights)))
                words.append({"start": at, "end": at + length, "text": token, "cue": number})
                at += length + (gaps[index] if index < len(gaps) else 0)
        result[speaker] = words
    return result


# ----------------------------------------------------------------------------- the media files
def make_media(folder: Path = MEDIA_DIR) -> dict:
    """The tasks' files, made once and then reused: the gate's music; talk.mp4 (the portrait with the talk's voice),
    narrated.mp4 (60 s of the sample footage with the same voice as narration) and the podcast's three cameras
    (the portrait, its mirror image, both side by side) and two microphones (the guest's GUEST_DB quieter)."""
    folder.mkdir(parents=True, exist_ok=True)
    gate = critic_gate.make_media(folder / "gate")
    names = ("voice.wav", "talk.mp4", "narrated.mp4", "cam-host.mp4", "cam-guest.mp4", "cam-wide.mp4",
             "mic-host.wav", "mic-guest.wav")
    paths = {name: folder / name for name in names}
    if not paths["voice.wav"].exists():
        critic_gate._write_wav(paths["voice.wav"], critic_gate._voice(talk_words()))
    voices = podcast_words()
    for speaker, name, gain in (("host", "mic-host.wav", 0.0), ("guest", "mic-guest.wav", GUEST_DB)):
        if not paths[name].exists():
            critic_gate._write_wav(paths[name], critic_gate._voice(voices[speaker]) * 10 ** (gain / 20))
    portrait = critic_gate.TEST_MEDIA / "photos" / "portrait.jpg"
    width, height = critic_gate.W, critic_gate.H
    crop = f"scale={width}:-2,crop={width}:{height}:0:{critic_gate.CROP_Y},setsar=1,fps=30,format=yuv420p"
    seconds = SOURCE_MS / 1000
    encode = ["-c:v", "libx264", "-preset", "ultrafast", "-g", "30"]
    if not paths["talk.mp4"].exists():
        critic_gate._ffmpeg(["-loop", "1", "-t", seconds, "-i", portrait, "-i", paths["voice.wav"], "-vf", crop,
                             "-map", "0:v", "-map", "1:a", *encode, "-c:a", "aac", "-shortest", paths["talk.mp4"]])
    if not paths["narrated.mp4"].exists():
        critic_gate._ffmpeg(["-ss", 20, "-t", seconds, "-i", critic_gate.TEST_MEDIA / "sample_video.mp4", "-i",
                             paths["voice.wav"], "-map", "0:v", "-map", "1:a", "-vf",
                             f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:"
                             "(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p", *encode, "-c:a", "aac",
                             "-shortest", paths["narrated.mp4"]])
    pictures = {"cam-host.mp4": crop, "cam-guest.mp4": f"{crop},hflip",
                "cam-wide.mp4": "scale=1280:-2,crop=640:720:320:66,split[a][b];[b]hflip[c];[a][c]hstack,"
                                "setsar=1,fps=30,format=yuv420p"}
    for name, chain in pictures.items():
        if not paths[name].exists():
            critic_gate._ffmpeg(["-loop", "1", "-t", seconds, "-i", portrait, "-filter_complex", f"[0:v]{chain}[v]",
                                 "-map", "[v]", *encode, "-an", paths[name]])
    return {**paths, "music.wav": gate["music.wav"], "photo": portrait}


# ----------------------------------------------------------------------------- the golden tasks
@dataclass
class Task:
    """A golden task: a command fixture (command_fixtures.FIXTURES) made real for one skill's goal."""
    name: str
    skill: str
    goal: str
    fixture: str
    about: str
    editor: object = None
    refs: dict = field(default_factory=dict)
    extra: str = ""               # Context the request carries for this task (the podcast's measured levels).
    still_ms: int = 0             # Where the still of each result is taken (timeline ms of the original).

    @property
    def project(self):
        return self.editor.project


TASKS = {
    "doc-winter": ("documentary-storytelling", "documentary", "basic", "The basic fixture as a short documentary: "
                   "winter footage with narration (0-10 s the hook, 10-20 s the turning point), a placeholder title, "
                   "music, a portrait photo in the bin."),
    "short-kindness": ("viral-shorts-hooks", "daily_short", "basic", "The basic fixture as a 1080x1920 Short: two "
                       "clips of an English talk to a camera, the strongest line at the start of the second, music, "
                       "a placeholder title."),
    "bayan-patience": ("bayan-etiquette", "clean_talk", "basic", "The basic fixture as an Urdu Bayan: two clips with "
                       "a Quran verse in each, background music, a placeholder title."),
    "captions-urdu": ("urdu-caption-style", "captions", "basic", "The basic fixture as an Urdu talk to caption: two "
                      "clips with a Quran verse in each; the transcript's segments mix Urdu and Arabic."),
    "podcast-two": ("podcast-multicam", "podcast", "podcast", "The podcast fixture: host and guest, three synced "
                    "cameras (host, guest, wide on top), a microphone each, the guest's 6 dB quieter."),
}
SKILL_TASKS = {skill: name for name, (skill, _goal, _fixture, _about) in TASKS.items()}


def _real(source, path):
    """The fixture's synthetic media record replaced by the probed file (same id and name: the clips stay)."""
    from media_engine import probe_media
    probed = probe_media(path)
    probed.id, probed.name = source.id, source.name
    return probed


def whisper_segments(words, *, most: int = 8, longest_ms: int = 6000, pause_ms: int = 1000) -> list[list]:
    """A speech recognizer's cues: words run together up to ``most`` words, ``longest_ms`` or a pause of
    ``pause_ms`` - so a cue can hold Urdu and Arabic words at once, even part of a verse (what an Urdu talk's
    transcript usually looks like)."""
    cues, current = [], []
    for word in words:
        if current and (len(current) >= most or word[1] - current[0][0] > longest_ms
                        or word[0] - current[-1][1] >= pause_ms):
            cues.append([current[0][0], current[-1][1], " ".join(item[2] for item in current)])
            current = []
        current.append(word)
    if current:
        cues.append([current[0][0], current[-1][1], " ".join(item[2] for item in current)])
    return cues


def build_task(name: str, media: dict | None = None) -> Task:
    """A golden task: its fixture, then (with ``media``, from make_media) the real files in place of the fixture's
    synthetic records, the transcript that matches their sound, and the task's own setting (the Short's vertical
    frame). Without ``media`` the project is the same apart from the files (dry runs need none)."""
    from command_fixtures import FIXTURES
    from project import Editor
    skill, goal, fixture, about = TASKS[name]
    editor, refs = FIXTURES[fixture]()
    project = deepcopy(editor.project)
    task = Task(name, skill, goal, fixture, about, refs=refs)
    sources = {source.id: source for source in project.sources}
    if fixture == "basic":
        language = {"doc-winter": "doc", "short-kindness": "en"}.get(name, "ur")
        cues, words = transcript(language)
        if media is not None:
            picture = media["narrated.mp4"] if name == "doc-winter" else media["talk.mp4"]
            sources[refs["talk"]] = _real(sources[refs["talk"]], picture)
            sources[refs["music"]] = _real(sources[refs["music"]], media["music.wav"])
            sources[refs["photo"]] = _real(sources[refs["photo"]], media["photo"])
        talk = sources[refs["talk"]]
        talk.transcript_words = [list(word) for word in words if word[1] <= talk.duration_ms]
        talk.transcript = [list(cue) for cue in cues if cue[1] <= talk.duration_ms]
        if name == "captions-urdu":
            talk.transcript = whisper_segments(talk.transcript_words)
        task.still_ms = {"doc-winter": 11500, "short-kindness": 1500, "bayan-patience": 5000,
                         "captions-urdu": 4500}[name]
    else:
        voices = podcast_words()
        if media is not None:
            for key in ("cam-host", "cam-guest", "cam-wide"):
                sources[f"src-{key}"] = _real(sources[f"src-{key}"], media[f"{key}.mp4"])
            for key in ("mic-host", "mic-guest"):
                real = _real(sources[f"src-{key}"], media[f"{key}.wav"])
                real.transcript = sources[f"src-{key}"].transcript
                sources[f"src-{key}"] = real
        for speaker in ("host", "guest"):
            mic = sources[refs[f"{speaker}_mic"]]
            mic.transcript_words = [[word["start"], word["end"], word["text"]] for word in voices[speaker]]
        task.extra = (f"Measured speech levels of the microphones: mic-host.wav {critic_gate.SPEECH_DBFS:.1f} dBFS, "
                      f"mic-guest.wav {critic_gate.SPEECH_DBFS + GUEST_DB:.1f} dBFS.")
        task.still_ms = 41500  # The host's short reply: the wide shot, or a close-up too short to be one.
    project.sources = [sources.get(source.id, source) for source in project.sources]
    task.editor = Editor(project)
    if name == "short-kindness":
        task.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        task.editor = Editor(task.editor.project)  # The vertical frame is the starting point, not a step.
    return task


# ----------------------------------------------------------------------------- the plans
def step(cmd: str, args: dict, reason: str, confidence: float = 0.85) -> dict:
    return {"cmd": cmd, "args": args, "reason": reason, "confidence": confidence}


def timeline_words(project, *, order=None) -> list[list]:
    """The words heard on the timeline, [start, end, word] in timeline ms, from every enabled clip of a source with
    word timings - in the clips' places, or in ``order`` (clip ids placed one after another from 0, the order a
    reorder step makes)."""
    sources = {source.id: source for source in project.sources}
    clips = [clip for clip in project.clips if getattr(sources.get(clip.source_id), "transcript_words", None)
             and clip.enabled and getattr(clip, "sound", True)]
    starts = {clip.id: clip.start_ms for clip in clips}
    if order is not None:
        starts, at = {}, 0
        for clip_id in order:
            clip = next(item for item in clips if item.id == clip_id)
            starts[clip_id], at = at, at + clip.duration_ms
    words = []
    for clip in clips:
        if clip.id not in starts:
            continue
        for start, end, text in sources[clip.source_id].transcript_words:
            if start >= clip.in_ms and end <= clip.in_ms + clip.duration_ms:
                words.append([starts[clip.id] + start - clip.in_ms, starts[clip.id] + end - clip.in_ms, text])
    return sorted(words)


def sentences(words, *, pause_ms: int = 600) -> list[list]:
    """The words grouped where the speaker pauses longer than ``pause_ms``: [start, end, text] each."""
    groups, current = [], []
    for word in words:
        if current and word[0] - current[-1][1] > pause_ms:
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    return [[group[0][0], group[-1][1], " ".join(item[2] for item in group)] for group in groups]


def pause_ranges(words, *, longer_than: int, keep: int, end_ms: int | None = None, start: bool = False,
                 skip=lambda before: False) -> list[list[int]]:
    """Timeline ranges that remove the silences between words longer than ``longer_than`` ms, leaving ``keep`` ms
    beside each word; ``start`` / ``end_ms`` also remove the silence before the first word / after the last;
    ``skip(word before)`` keeps a pause whole."""
    ranges = []
    if start and words and words[0][0] - keep >= 80:
        ranges.append([0, words[0][0] - keep])
    for before, after in zip(words, words[1:]):
        if after[0] - before[1] > longer_than and not skip(before) and after[0] - before[1] - 2 * keep >= 80:
            ranges.append([before[1] + keep, after[0] - keep])
    if end_ms is not None and words and end_ms - words[-1][1] - keep >= 80:
        ranges.append([words[-1][1] + keep, end_ms])
    return ranges


def sentence_ends(project) -> set:
    """The timeline times where a sentence ends: the end of every word that ends one of its source's transcript
    cues, on the timeline as timeline_words places it."""
    sources = {source.id: source for source in project.sources}
    ends = set()
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if not getattr(source, "transcript_words", None) or not clip.enabled:
            continue
        cue_ends = {int(cue[1]) for cue in source.transcript}
        ends |= {clip.start_ms + int(end) - clip.in_ms for start, end, _text in source.transcript_words
                 if int(end) in cue_ends and start >= clip.in_ms and end <= clip.in_ms + clip.duration_ms}
    return ends


def pop_cues(words, *, ends=(), cuts=(), frame_ms: float = 1000 / 30, most_words: int = 4, most_chars: int = 24,
             shortest: int = 900, cps: float = 16.5) -> list[list]:
    """Word-pop caption cues: each sentence (``ends``: the times its last word ends) in chunks of at most
    ``most_words`` words and ``most_chars`` characters, split where every chunk is long enough to read (at least
    ``shortest`` ms, at most ``cps`` characters a second; the fewest chunks, then the most time to spare). A cue
    lasts until the next one starts (the last a little after its word) - or two frames before a cut (``cuts``,
    timeline ms) that comes first, as the rule "Captions and shot changes" asks. Every cue carries its words' times
    for the highlight."""
    from itertools import combinations
    sentences_, current = [], []
    for word in words:
        current.append(word)
        if word[1] in ends:
            sentences_.append(current)
            current = []
    if current:
        sentences_.append(current)

    def end_of(chunk, following):
        end = following if following is not None else chunk[-1][1] + 150
        before_cut = [cut for cut in cuts if chunk[-1][1] <= cut <= end + 6 * frame_ms]
        return int(min(before_cut) - 2 * frame_ms - 4) if before_cut else end

    def spare(chunk, following):
        text = " ".join(item[2] for item in chunk)
        span = end_of(chunk, following) - chunk[0][0]
        if len(chunk) > most_words or len(text) > most_chars:
            return None
        return min(span - shortest, span - 1000 * len(text) / cps)

    cues = []
    for number, sentence in enumerate(sentences_):
        after = sentences_[number + 1][0][0] if number + 1 < len(sentences_) else None
        best = None
        for count in range(1, min(3, len(sentence)) + 1):
            for cut_at in combinations(range(1, len(sentence)), count - 1):
                bounds = (0, *cut_at, len(sentence))
                chunks = [sentence[a:b] for a, b in zip(bounds, bounds[1:])]
                margins = [spare(chunk, chunks[index + 1][0][0] if index + 1 < len(chunks) else after)
                           for index, chunk in enumerate(chunks)]
                if None not in margins and min(margins) >= 0 and (best is None or min(margins) > best[0]):
                    best = (min(margins), chunks)
            if best is not None:
                break
        chunks = best[1] if best is not None else [sentence]
        for index, chunk in enumerate(chunks):
            following = chunks[index + 1][0][0] if index + 1 < len(chunks) else after
            cues.append([chunk[0][0], end_of(chunk, following), " ".join(item[2] for item in chunk),
                         [[item[0], item[1], item[2]] for item in chunk]])
    return cues


SHORT_PAYLOAD = {"graphic": {"kind": "text", "text": "Caption", "x": 90, "y": 1290, "width": 810, "height": 200,
                             "font_size": 72, "bold": True, "alignment": "center", "stroke_width": 6,
                             "stroke_color": "#000000", "highlight_color": "#ffd400", "highlight_animation": "pop"},
                 "effects": []}
PLAIN_SHORT_PAYLOAD = {"graphic": {"kind": "text", "text": "Caption", "x": 90, "y": 1290, "width": 810,
                                   "height": 200, "font_size": 56, "alignment": "center", "stroke_width": 3,
                                   "stroke_color": "#000000"}, "effects": []}
URDU_PAYLOAD = {"graphic": {"kind": "text", "text": "Caption", "x": 96, "y": 822, "width": 1728, "height": 225,
                            "font_family": "Noto Nastaliq Urdu", "font_size": 63, "alignment": "center",
                            "stroke_width": 2, "stroke_color": "#000000"}, "effects": []}
TITLE = {"kind": "text", "x": 360, "y": 820, "width": 1200, "height": 130, "font_size": 72, "bold": True,
         "alignment": "center", "stroke_width": 3, "stroke_color": "#000000"}


def arabic(text: str) -> bool:
    """Whether a text holds Arabic words (letters or harakat Urdu does not write)."""
    import rules_engine
    return any(rules_engine._script(word) == "arabic" for word in text.split())


def _applied(task: Task, steps: list[dict]):
    """The task's project after plan steps (with "@name" references and the "@caption_template" placeholder), on a
    copy; a step that fails raises."""
    import agent_runtime
    import auto_plan
    import motion_templates
    planned = [auto_plan.Step(item["cmd"], _resolved(item["args"], task.refs)) for item in steps]
    result = agent_runtime._apply(task.project, planned,
                                  {"caption_template": motion_templates.default_caption(task.project)})
    failed = [f"{item.cmd}: {item.error}" for item in planned if item.error]
    if failed:
        raise ValueError(f"The plan for '{task.name}' does not run: {'; '.join(failed)}")
    return result


def _short_plans(task: Task) -> dict:
    project, refs = task.project, task.refs
    words = timeline_words(project, order=[refs["v1b"], refs["v1a"]])
    cuts = pause_ranges(words, longer_than=380, keep=150, start=True, end_ms=project.duration_ms)
    on = {"summary": "Hook first, a punch-in on it, every pause cut, word-pop captions, a loop-friendly end.",
          "steps": [
              step("clip.reorder", {"clip_id": "@v1b", "direction": -1},
                   "The strongest line opens the second clip: it becomes the hook.", 0.9),
              step("clip.remove", {"clip_id": "@title", "ripple": False},
                   "A placeholder title card would sit over the hook."),
              step("clip.framing", {"clip_id": "@v1b", "mode": "reset"}, "Clear the old slow zoom first."),
              step("clip.transform", {"clip_id": "@v1b", "values": {"scale": 2.3, "x": -340, "y": -60}},
                   "Punch-in on the hook, the face centred above the captions."),
              step("clip.transform", {"clip_id": "@v1a", "values": {"scale": 2.0, "x": -295}},
                   "Normal framing for the rest, the face centred."),
              step("timeline.extract_many", {"ranges": cuts},
                   "Every pause over 0.4 s cut to 0.3 s; nothing after the last word.", 0.8)]}
    import rules_engine
    cut = _applied(task, on["steps"])  # The captions follow the speech on the timeline as the steps leave it.
    cues = pop_cues(timeline_words(cut), ends=sentence_ends(cut), cuts=rules_engine._cuts(cut))
    on["steps"].append(step("captions.insert_template", {"payload": SHORT_PAYLOAD, "cues": cues},
                            "Word-pop captions, 2-4 words, below the face.", 0.8))
    off = {"summary": "Fill the vertical frame and caption the speech.",
           "steps": [step("clip.framing", {"clip_id": "@v1a", "mode": "fill"}, "Fill the vertical frame."),
                     step("clip.framing", {"clip_id": "@v1b", "mode": "fill"}, "Fill the vertical frame."),
                     step("captions.insert_template",
                          {"payload": PLAIN_SHORT_PAYLOAD, "cues": sentences(timeline_words(project))},
                          "Captions for the speech, above the platform's buttons.", 0.8)]}
    return {"on": on, "off": off}


def _bayan_plans(task: Task) -> dict:
    import auto_plan
    project, refs = task.project, task.refs
    words = timeline_words(project)
    verse_ends = {word[1] for word in words if arabic(word[2])}
    cuts = pause_ranges(words, longer_than=700, keep=200, skip=lambda before: before[1] in verse_ends)
    on = {"summary": "Keep the verses and the pause after each; shorten only the dead air; no music in a Bayan.",
          "steps": [step("clip.remove", {"clip_id": "@a1clip", "ripple": False},
                         "Background music would play under both Quran verses (removed before the cut splits it).",
                         0.8),
                    step("timeline.extract_many", {"ranges": cuts},
                         "Only the long pause at the join, shortened to 0.4 s; the pauses after verses kept.", 0.85)]}
    speech = [(start, end) for start, end, _text in project.source(refs["talk"]).transcript_words]
    ranges = {clip.id: auto_plan.pauses(speech, clip.in_ms, clip.in_ms + clip.duration_ms)
              for clip in project.clips if clip.source_id == refs["talk"]}
    rules = auto_plan.rules_plan(project, ranges, goal=task.goal)
    off = {"summary": "Remove the pauses of 0.7 s or more (the rules-based pause cut).",
           "steps": [step("timeline.extract_many", rules.steps[0].args,
                          "Pauses of 0.7 s or more, 150 ms kept beside speech.", 0.8)]}
    return {"on": on, "off": off}


def _caption_plans(task: Task) -> dict:
    project, refs = task.project, task.refs
    on = {"summary": "Urdu captions in Nastaliq, right to left, a phrase each; every verse a caption of its own.",
          "steps": [step("captions.insert_template",
                         {"payload": URDU_PAYLOAD, "cues": sentences(timeline_words(project))},
                         "Phrase-long Urdu captions; the Arabic verses stand alone.", 0.85)]}
    segments = []
    for clip in sorted(project.clips, key=lambda item: item.start_ms):
        if clip.source_id != refs["talk"]:
            continue
        for start, end, text in project.source(clip.source_id).transcript:
            if start >= clip.in_ms and end <= clip.in_ms + clip.duration_ms:
                segments.append([clip.start_ms + start - clip.in_ms, clip.start_ms + end - clip.in_ms, text])
    off = {"summary": "Captions from the transcript in the channel's caption style.",
           "steps": [step("captions.insert_template", {"payload": "@caption_template", "cues": segments},
                          "One caption per transcript segment.", 0.8)]}
    return {"on": on, "off": off}


def _documentary_plans(task: Task) -> dict:
    hook_end = sentences(timeline_words(task.project))[0][1]
    on = {"summary": "The hook, then the title; chapters at the beats; a title at the turning point; a low music bed.",
          "steps": [
              step("marker.add", {"position_ms": 0, "name": "Hook: winter came too early"}, "The hook's chapter."),
              step("marker.add", {"position_ms": 10000, "name": "Turning point: the order"},
                   "The story turns where the order comes."),
              step("graphic.update", {"clip_id": "@title", "graphic": {**TITLE, "text": "Winter on the Ridge"}},
                   "The placeholder becomes the film's title."),
              step("clip.move", {"clip_id": "@title", "start_ms": hook_end + 200},
                   "The hook line plays first; the title follows it."),
              step("graphic.add", {"graphic": {**TITLE, "text": "The Order"}, "track_id": "@v2", "start_ms": 10400,
                                   "duration_ms": 3000, "name": "Title"}, "A title where the second act begins."),
              step("track.state", {"track_id": "@a1", "gain_db": -14.0},
                   "The music becomes a low bed under the narration."),
              step("transition.add", {"outgoing_id": "@v1a", "incoming_id": "@v1b", "kind": "dip_to_black",
                                      "duration_ms": 600}, "One dip to black between the two acts.", 0.75)]}
    off = {"summary": "Chapter markers and an opening title.",
           "steps": [step("marker.add", {"position_ms": 0, "name": "Intro"}, "First chapter."),
                     step("marker.add", {"position_ms": 10000, "name": "Part 2"}, "Second chapter."),
                     step("graphic.update", {"clip_id": "@title", "graphic": {**TITLE, "text": "Winter"}},
                          "Give the title its words.")]}
    return {"on": on, "off": off}


def _podcast_plans(_task: Task) -> dict:
    """From the speakers' word times: the skill's plan (the wide shot to open, the speaker's close-up a little
    before each turn, the wide shot over a reply too short for its own shot, the wide shot to close, the quieter
    microphone raised) and the plain one (the speaker's camera at each cue's start)."""
    from command_fixtures import PODCAST_CUES
    voices = podcast_words()
    track = {"host": "@host_track", "guest": "@guest_track"}
    turns = sorted((cue[0], speaker, number) for speaker, cues in PODCAST_CUES.items()
                   for number, cue in enumerate(cues))
    spoken = {(speaker, number): [word for word in voices[speaker] if word["cue"] == number]
              for _start, speaker, number in turns}
    on_steps = [step("multicam.cut_to_angle", {"track_id": "@wide_track", "at_ms": 0},
                     "Open on the wide shot for the host's welcome.", 0.9)]
    for index, (_start, speaker, number) in enumerate(turns[1:], start=1):
        words = spoken[(speaker, number)]
        before = spoken[turns[index - 1][1:]]
        if words[-1]["end"] - words[0]["start"] < 2000 and index + 1 < len(turns):
            on_steps.append(step("multicam.cut_to_angle",
                                 {"track_id": "@wide_track", "at_ms": before[-1]["end"] + 150},
                                 f"The {speaker}'s short reply stays on the wide shot (a close-up would be under "
                                 "2 s).", 0.8))
            continue
        on_steps.append(step("multicam.cut_to_angle", {"track_id": track[speaker], "at_ms": words[0]["start"] - 200},
                             f"The {speaker} starts speaking.", 0.9))
    last_word = max(word["end"] for words in voices.values() for word in words)
    on_steps.append(step("multicam.cut_to_angle", {"track_id": "@wide_track", "at_ms": last_word + 300},
                         "End on the wide shot after the last word.", 0.85))
    on_steps.append(step("audio.clip", {"clip_id": "@guest_audio", "gain_db": -GUEST_DB},
                         "The guest's microphone is 6 dB under the host's: matched.", 0.85))
    off_steps = [step("multicam.cut_to_angle", {"track_id": track[speaker], "at_ms": start}, f"The {speaker} speaks.",
                      0.8) for start, speaker, _number in turns]
    return {"on": {"summary": "Wide to open and close, the speaker's close-up before each turn, both voices level.",
                   "steps": on_steps},
            "off": {"summary": "Show whoever speaks.", "steps": off_steps}}


PLANS = {"short-kindness": _short_plans, "bayan-patience": _bayan_plans, "captions-urdu": _caption_plans,
         "doc-winter": _documentary_plans, "podcast-two": _podcast_plans}


def plans(task: Task) -> dict:
    """{"on": the skill's plan, "off": the plain plan} for a golden task, each {"summary", "steps"} with the
    fixture's "@name" references; the on plan is the skill's approved example."""
    return PLANS[task.name](task)


def example(task: Task) -> dict:
    """The skill's approved example plan for its golden task (skills/<id>/examples/<task>.json)."""
    plan = plans(task)["on"]
    return {"goal": task.goal, "task": task.name, "fixture": task.fixture, "summary": plan["summary"],
            "steps": plan["steps"], "notes": f"Approved on the golden task '{task.name}' of benchmarks/phase_c_ab.py: "
                                             f"{task.about}"}


def example_path(skill: str, task_name: str) -> Path:
    return SKILLS_DIR / skill / "examples" / f"{task_name}.json"


def example_json(task: Task) -> str:
    return json.dumps(example(task), indent=1, ensure_ascii=False) + "\n"


def write_examples() -> list[Path]:
    """Write every skill's example plan from its golden task (no media needed: the plans depend on the fixture's
    layout and the transcript's times only)."""
    written = []
    for name, (skill, _goal, _fixture, _about) in TASKS.items():
        path = example_path(skill, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(example_json(build_task(name)), encoding="utf-8", newline="\n")
        written.append(path)
    return written


# ----------------------------------------------------------------------------- the models
def _resolved(value, refs: dict):
    """A plan's "@name" fixture references turned into the task's ids; planner placeholders ("@caption_template")
    stay for the runtime to resolve."""
    if isinstance(value, str) and value.startswith("@") and value[1:] in refs:
        return refs[value[1:]]
    if isinstance(value, list):
        return [_resolved(item, refs) for item in value]
    if isinstance(value, dict):
        return {key: _resolved(item, refs) for key, item in value.items()}
    return value


def marker_of(skill) -> str:
    """A line of the skill's own text (the first of "When to use"): in a request only when its full text is."""
    text = skill.text if hasattr(skill, "text") else str(skill)
    lines = [line.strip() for line in text.split("## When to use", 1)[-1].splitlines() if line.strip()]
    return lines[0] if lines else text.strip()[:80]


class ScriptedPlanner:
    """The deterministic stand-in model. A request whose text holds the skill's full text (``marker``) gets the
    ``on`` plan (the skill's approved example), any other the ``off`` plan; only the steps whose commands the
    request's schema offers (a team member gets its share); a correction request drops the steps it reports as
    failed. The Director gets the members with steps in the plan, in the plan's order, and the skill."""
    id, model = "scripted", "phase-c-ab"
    reports_progress = False

    def __init__(self, on: dict, off: dict, marker: str, skill_id: str = ""):
        self.on, self.off, self.marker, self.skill_id = on, off, marker, skill_id
        self.requests: list[dict] = []
        self.last_usage = None

    def complete_json(self, system, prompt, schema, **_options):
        properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
        loaded = self.marker in prompt
        self.requests.append({"characters": len(system) + len(prompt), "skill_text": loaded,
                              "kind": "director" if "roles" in properties else "plan"})
        if "roles" in properties and "steps" not in properties:
            return self._director(properties)
        plan = self.on if loaded else self.off
        offered = set(properties.get("steps", {}).get("items", {}).get("properties", {}).get("cmd", {}).get("enum")
                      or [])
        steps = [item for item in plan["steps"] if not offered or item["cmd"] in offered]
        if "Your previous plan" in prompt:
            import re
            report = prompt.rsplit("Your previous plan", 1)[1]
            failed = {int(number) for number in re.findall(r"^- step (\d+) \(", report, re.MULTILINE)}
            steps = [item for number, item in enumerate(steps, start=1) if number not in failed]
        return {"summary": plan["summary"],
                "steps": [{"cmd": item["cmd"], "args_json": json.dumps(item["args"], ensure_ascii=False),
                           "reason": item.get("reason", ""), "confidence": item.get("confidence", 0.8)}
                          for item in steps]}

    def _director(self, properties: dict) -> dict:
        import agent_runtime
        offered = properties["roles"]["items"]["properties"]["role"].get("enum") or []
        chosen = []
        for item in self.on["steps"]:
            role = agent_runtime.role_of(item["cmd"])
            if role in offered and role not in chosen:
                chosen.append(role)
        skills = [self.skill_id] if self.skill_id in (properties.get("skills", {}).get("items", {}).get("enum")
                                                      or []) else []
        answer = {"summary": "The members the approved plan needs.",
                  "roles": [{"role": role, "brief": f"Plan the {role}'s part of the edit."} for role in chosen]}
        if "skills" in properties:
            answer["skills"] = skills
        return answer


class Counted:
    """A real provider with its requests counted (the --model runs)."""

    def __init__(self, provider):
        self._provider, self.requests = provider, []

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def complete_json(self, system, prompt, schema, **options):
        self.requests.append({"characters": len(system) + len(prompt), "kind": "plan"})
        return self._provider.complete_json(system, prompt, schema, **options)


# ----------------------------------------------------------------------------- the skills' own checks
def _captions(project):
    import rules_engine
    return sorted(rules_engine._text_clips(project, captions_only=True), key=lambda item: item[0].start_ms)


def _check(name: str, passed: bool, detail: str = "") -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


def _top_angle(project, at_ms: int) -> str:
    """The track whose picture shows at a time: the highest enabled video clip that is not a graphic."""
    order = {track.id: index for index, track in enumerate(project.tracks)}
    sources = {source.id: source for source in project.sources}
    shown = [clip for clip in project.clips if clip.enabled and not clip.is_group and clip.start_ms <= at_ms
             < clip.end_ms and getattr(sources.get(clip.source_id), "media_type", "") == "Video"]
    return max(shown, key=lambda clip: order.get(clip.track_id, -1)).track_id if shown else ""


def _gain(project, clip) -> float:
    track = next((item for item in project.tracks if item.id == clip.track_id), None)
    return float(clip.audio_gain_db or 0.0) + float(getattr(track, "gain_db", 0.0) or 0.0)


def skill_checks(task: Task, project) -> list[dict]:
    """What the skill's Do / Don't rules ask for, measured on a result (``project``) of the task."""
    refs = task.refs
    words = timeline_words(project)
    if task.name == "short-kindness":
        hook = TEXTS["en"][5].split()[0]
        gaps = [after[0] - before[1] for before, after in zip(words, words[1:])]
        longest = max(gaps + ([words[0][0]] if words else [0]))
        captions = _captions(project)
        scales = {round(float(next((effect.params.get("scale", 1.0) for effect in clip.effects
                                    if effect.kind == "transform" and effect.enabled), 1.0)), 2)
                  for clip in project.clips if clip.source_id == refs["talk"]}
        end_gap = project.duration_ms - (words[-1][1] if words else 0)
        opening = [clip for clip, _graphic, role in __import__("rules_engine")._text_clips(project)
                   if role != "caption" and clip.start_ms < 3000]
        return [_check("The hook is heard first", bool(words) and words[0][2] == hook,
                       f"first word: '{words[0][2] if words else ''}'"),
                _check("No title card over the hook", not opening, f"{len(opening)} title(s) in the first 3 s"),
                _check("Every pause cut (none over 0.45 s)", longest <= 450, f"longest silence {longest} ms"),
                _check("Word-pop captions", bool(captions) and all(graphic.highlight_animation == "pop"
                                                                  for _clip, graphic, _role in captions),
                       f"{len(captions)} caption(s)"),
                _check("A punch-in on emphasis", len(scales) > 1 and max(scales) >= 1.1 * min(scales),
                       f"scales {sorted(scales)}"),
                _check("A loop-friendly end (no dead air)", 0 <= end_gap <= 400, f"{end_gap} ms after the last word"),
                _check("Under 60 seconds", project.duration_ms <= 60000, f"{project.duration_ms / 1000:.1f} s")]
    if task.name == "bayan-patience":
        verse_ends = [index for index, word in enumerate(words[:-1])
                      if arabic(word[2]) and not arabic(words[index + 1][2])]
        pauses = [words[index + 1][0] - words[index][1] for index in verse_ends]
        spoken = sum(1 for word in words if arabic(word[2]))
        before = sum(1 for word in timeline_words(task.project) if arabic(word[2]))
        spans = [(word[0], word[1]) for word in words if arabic(word[2])]
        music = [clip for clip in project.clips if clip.source_id == refs["music"] and clip.enabled
                 and not next(track for track in project.tracks if track.id == clip.track_id).muted
                 and _gain(project, clip) > -40 and any(clip.start_ms < end and clip.end_ms > start
                                                        for start, end in spans)]
        speeds = {float(getattr(clip, "speed", 1.0) or 1.0) for clip in project.clips
                  if clip.source_id == refs["talk"]}
        return [_check("The pause after each verse kept (0.8 s or more)", bool(pauses) and min(pauses) >= 800,
                       f"pauses after verses: {pauses} ms"),
                _check("Every verse whole", spoken == before, f"{spoken} of {before} Arabic words"),
                _check("No music under a verse", not music, f"{len(music)} music clip(s) under verses"),
                _check("No speed change on speech", speeds <= {1.0}, f"speeds {sorted(speeds)}")]
    if task.name == "captions-urdu":
        captions = _captions(project)
        texts = [graphic.text for _clip, graphic, _role in captions]
        lines_ok = all(len(lines) <= 2 and all(len(line) <= 42 for line in lines)
                       for lines in ([line for line in text.split("\n") if line.strip()] for text in texts))
        mixed = [text for text in texts if arabic(text) and any(not arabic(word) for word in text.split())]
        return [_check("A Nastaliq font", bool(captions) and all(
                    "nastaliq" in graphic.font_family.casefold() or "nastaleeq" in graphic.font_family.casefold()
                    for _clip, graphic, _role in captions), f"{len(captions)} caption(s)"),
                _check("Centred or right-aligned, never left", bool(captions) and all(
                    graphic.alignment in ("center", "right") for _clip, graphic, _role in captions)),
                _check("At most 2 lines of 42 characters", bool(captions) and lines_ok),
                _check("Each verse in its own caption", bool(captions) and not mixed,
                       f"{len(mixed)} caption(s) mix Arabic and Urdu"),
                _check("Each caption shown 0.85 s or more", bool(captions) and all(
                    clip.duration_ms >= 833 for clip, _graphic, _role in captions))]
    if task.name == "doc-winter":
        hook_end = sentences(timeline_words(task.project))[0][1]
        import rules_engine
        texts = list(rules_engine._text_clips(project))
        early = [clip for clip, _graphic, _role in texts if clip.start_ms < hook_end]
        act_title = [clip for clip, _graphic, _role in texts if 10000 <= clip.start_ms <= 11000]
        markers = sorted(marker.position_ms for marker in project.markers)
        music = [clip for clip in project.clips if clip.source_id == refs["music"]]
        level = max((_gain(project, clip) for clip in music), default=0.0)
        return [_check("The hook plays before any title", not early, f"{len(early)} text(s) over the hook line"),
                _check("A title where the second act begins", bool(act_title)),
                _check("Chapters at both acts", any(abs(at) <= 300 for at in markers)
                       and any(abs(at - 10000) <= 300 for at in markers), f"markers at {markers} ms"),
                _check("Music as a low bed (-12 dB or lower)", bool(music) and level <= -12, f"{level:+.1f} dB")]
    if task.name == "podcast-two":
        voices = podcast_words()
        own = {"host": refs["host_track"], "guest": refs["guest_track"]}
        wide = refs["wide_track"]
        times = range(0, project.duration_ms, 100)
        shown = [_top_angle(project, at) for at in times]
        shots, last, length = [], None, 0
        for track in shown:
            if track == last:
                length += 100
            else:
                if last is not None:
                    shots.append(length)
                last, length = track, 100
        shots.append(length)
        stretch, longest = 0, 0
        for track in shown:
            stretch = 0 if track == wide else stretch + 100
            longest = max(longest, stretch)
        on_screen = total = 0
        for speaker, words in voices.items():
            for word in words:
                total += word["end"] - word["start"]
                if _top_angle(project, (word["start"] + word["end"]) // 2) in (own[speaker], wide):
                    on_screen += word["end"] - word["start"]
        gains = {speaker: max((_gain(project, clip) for clip in project.clips
                               if clip.source_id == refs[f"{speaker}_mic"]), default=0.0)
                 for speaker in ("host", "guest")}
        levels = {"host": critic_gate.SPEECH_DBFS + gains["host"],
                  "guest": critic_gate.SPEECH_DBFS + GUEST_DB + gains["guest"]}
        middle = shots[:-1]  # The last shot ends with the video.
        return [_check("Opens on the wide shot", shown[5] == wide if len(shown) > 5 else False),
                _check("A wide shot at least once a minute", longest < 60000, f"longest without it {longest} ms"),
                _check("No shot shorter than 2 s", all(length >= 1900 for length in middle),
                       f"shortest {min(middle, default=0)} ms"),
                _check("The speaker (or the wide shot) on screen", total and on_screen / total >= 0.9,
                       f"{on_screen / max(1, total):.0%} of the speech"),
                _check("Both voices at the same level (1.5 dB)", abs(levels["host"] - levels["guest"]) <= 1.5,
                       f"host {levels['host']:.1f} dBFS, guest {levels['guest']:.1f} dBFS")]
    raise ValueError(f"Unknown golden task '{task.name}'.")


# ----------------------------------------------------------------------------- one side of a pair
def plan_text(plan, *, title: str) -> str:
    """A plan as the owner reads it: its summary, every step (command, arguments, reason; Cutroom's own fixes and
    steps that failed their checks marked) and the notes."""
    lines = [title, "", plan.summary or "(no summary)", ""]
    for number, item in enumerate(plan.steps, start=1):
        mark = " [Cutroom's own fix]" if getattr(item, "own_fix", False) else ""
        mark += f" [FAILED: {item.error}]" if item.error else ""
        arguments = json.dumps(item.args, ensure_ascii=False)
        if len(arguments) > 400:
            arguments = arguments[:400] + " ...}"
        lines.append(f"{number}. {item.cmd}{mark}\n   {arguments}\n   {item.reason}")
    if plan.notes:
        lines += ["", "Notes:"] + [f"- {note}" for note in plan.notes]
    return "\n".join(lines) + "\n"


def _still(project, at_ms: int, path: Path) -> str:
    """A JPEG of the result at ``at_ms`` (STILL_HEIGHT pixels high); "" when it cannot be rendered."""
    from media_engine import render_frame
    try:
        png = render_frame(project, min(at_ms, max(0, project.duration_ms - 100)), path.with_suffix(".png"),
                           height=STILL_HEIGHT, overwrite=True)
        import cv2
        picture = cv2.imread(str(png))
        if picture is not None and cv2.imwrite(str(path), picture, [cv2.IMWRITE_JPEG_QUALITY, 85]):
            Path(png).unlink(missing_ok=True)
            return path.name
        return Path(png).name
    except Exception:  # noqa: BLE001 - a missing still is shown as missing, the pair still counts
        return ""


def run_side(task: Task, *, skill_on: bool, team: bool, provider, data_dir: Path, still: Path | None = None,
             progress=lambda _line: None) -> tuple[dict, str]:
    """One side of a pair: the skills installed in a data folder of its own (the task's skill on or off), the plan
    (agent_runtime.run, or run_team for the team), the result after its steps, the critic's look at it, the skill's
    checks and a still. Returns (the side's record, its plan as text)."""
    import agent_runtime
    import motion_templates
    import skills
    from rules_engine import RuleStore
    store = skills.SkillStore(data_dir / "data")
    store.first_party(SKILLS_DIR)
    if not skill_on:
        store.set_enabled(task.skill, False)
    project = task.project
    budget = skills.budget_for(provider)
    selection = skills.for_plan(task.goal, store, budget_chars=budget, project=project)
    known = {skill.id: skill for skill in store.enabled(task.goal)}
    listed = [{"id": ident, "name": known[ident].name, "description": known[ident].description,
               "loaded": ident in selection.loaded} for ident in selection.listed if ident in known]

    def load(chosen):
        picked = skills.for_plan(task.goal, store, budget_chars=budget, project=project, chosen=list(chosen))
        return picked.text, list(picked.avoid)
    vision, faces = critic_gate.vision_store(data_dir / "data")
    aspect = "vertical" if project.height > project.width else "landscape"
    rules = RuleStore(data_dir / "data" / "vidu").effective(goal=task.goal, aspect=aspect)
    ctx = agent_runtime.Context(rules=rules, vision_store=vision, extra=task.extra,
                                placeholders={"caption_template": motion_templates.default_caption(project)})
    for name, value in (("skills_text", selection.text), ("skills", listed), ("skills_avoid", list(selection.avoid)),
                        ("skills_for", load)):
        if hasattr(ctx, name):
            setattr(ctx, name, value)
    if not hasattr(ctx, "skills_text"):
        ctx.extra = "\n\n".join(part for part in (ctx.extra, selection.text) if part)
    limits = agent_runtime.Limits(**LIMITS)
    progress(f"{task.name}: {'team' if team else 'single planner'}, {task.skill} {'on' if skill_on else 'off'}...")
    started = time.perf_counter()
    if team:
        plan, trace = agent_runtime.run_team(provider, project, task.goal, ctx, limits=limits, sequence=task.name)
    else:
        plan, trace = agent_runtime.run(provider, project, task.goal, ctx, limits=limits, sequence=task.name)
    seconds = time.perf_counter() - started
    result = agent_runtime._apply(project, [item for item in plan.steps if not item.error], ctx.placeholders)
    left, _seen = agent_runtime.look(project, result, ctx, agent_runtime._check_context(project, ctx), None)
    checks = skill_checks(task, result)
    requests = list(getattr(provider, "requests", []))
    record = {
        "variant": "",  # Named by the pair ("skill on", "skill off", "single planner", "team").
        "skill_on": skill_on, "team": team, "summary": plan.summary,
        "steps": [{"cmd": item.cmd, "reason": item.reason, "error": item.error,
                   "own_fix": bool(getattr(item, "own_fix", False))} for item in plan.steps],
        "findings": [finding.text for finding in left],
        "checks": checks,
        "scores": {"findings_left": len(left), "steps": len(plan.valid_steps()),
                   "failed_steps": sum(1 for item in plan.steps if item.error),
                   "own_fixes": sum(1 for item in plan.steps if getattr(item, "own_fix", False)),
                   "seconds": round(seconds, 1), "requests": len(requests),
                   "prompt_characters": sum(item["characters"] for item in requests),
                   "skill_loaded": task.skill in selection.loaded, "skills_listed": list(selection.listed),
                   "checks_passed": sum(1 for item in checks if item["passed"]), "checks_total": len(checks),
                   "outcome": trace.outcome, "rounds": trace.rounds, "own_rounds": trace.own_rounds},
        "faces": faces, "still": "", "notes": list(plan.notes)}
    if still is not None:
        record["still"] = _still(result, task.still_ms, still)
    return record, plan_text(plan, title=f"{TASKS[task.name][1]} on '{task.name}'")


# ----------------------------------------------------------------------------- pairs
def _variants(kind: str) -> tuple[str, str]:
    return ("skill on", "skill off") if kind == "skill" else ("team", "single planner")


def blind_order(pair_id: str) -> tuple[str, str]:
    """Which variant is shown as A: fixed per pair (from its id), not the same for every pair."""
    first, second = _variants("skill" if pair_id.endswith("-skill") else "team")
    return (first, second) if hashlib.sha1(pair_id.encode()).digest()[0] % 2 == 0 else (second, first)


def proxy_choice(a: dict, b: dict) -> str:
    """The automatic proxy's pick between two sides: the skill's checks passed minus the critic's findings left
    (higher is better); "same" when equal. It shortens the owner's list; it is not the owner's choice."""
    score_a = a["scores"]["checks_passed"] - a["scores"]["findings_left"]
    score_b = b["scores"]["checks_passed"] - b["scores"]["findings_left"]
    return "same" if score_a == score_b else ("A" if score_a > score_b else "B")


def make_model(task: Task, store_skill, *, real=None):
    """The model of a pair: the real provider (counted) or the scripted stand-in with this task's plans."""
    if real is not None:
        return Counted(real)
    plain = plans(task)
    approved = next((item for item in store_skill.examples if item.get("file") == f"{task.name}.json"), None)
    on = {"summary": approved["summary"], "steps": approved["steps"]} if approved else plain["on"]
    resolve = lambda plan: {"summary": plan["summary"], "steps": _resolved(plan["steps"], task.refs)}  # noqa: E731
    return ScriptedPlanner(resolve(on), resolve(plain["off"]), marker_of(store_skill), store_skill.id)


def run_pair(task_name: str, kind: str, media: dict, folder: Path, *, real=None, run: str = "",
             progress=print) -> dict:
    """One pair (``kind`` "skill": the skill on / off; "team": the single planner / the team, skills on) on a
    fresh build of the task; writes the pair's folder and returns its record. ``run`` stamps the pair (a choice
    the owner made on an earlier run's pair is not counted for this one)."""
    import skills
    pair_id = f"{task_name}-{kind}"
    target = folder / pair_id
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    order = blind_order(pair_id)
    sides, texts = {}, {}
    with tempfile.TemporaryDirectory(prefix="cutroom-phase-c-ab-") as scratch:
        for letter, variant in zip("AB", order):
            task = build_task(task_name, media)
            skill = skills.read_skill(SKILLS_DIR / task.skill)
            model = make_model(task, skill, real=real)
            record, text = run_side(task, skill_on=variant != "skill off", team=variant == "team", provider=model,
                                    data_dir=Path(scratch) / letter, still=target / f"{letter}.jpg",
                                    progress=progress)
            record["variant"] = variant
            sides[letter], texts[letter] = record, text
            (target / f"{letter}.txt").write_text(text, encoding="utf-8", newline="\n")
    skill, goal, _fixture, about = TASKS[task_name]
    pair = {"id": pair_id, "run": run or time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "skill": skill,
            "skill_name": skills.read_skill(SKILLS_DIR / skill).name, "task": task_name, "goal": goal, "about": about,
            "question": ("Which edit is better?" if kind == "skill" else "Which edit is better (the same skills)?"),
            "order": {"A": order[0], "B": order[1]}, "sides": sides,
            "proxy": proxy_choice(sides["A"], sides["B"]),
            "favoured": "skill on" if kind == "skill" else "team"}
    pair["favoured_side"] = "A" if order[0] == pair["favoured"] else "B"
    (target / "pair.json").write_text(json.dumps(pair, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                                      newline="\n")
    return pair


def team_available() -> bool:
    import agent_runtime
    return callable(getattr(agent_runtime, "run_team", None))


def run_ab(skill_ids=None, *, team: bool = True, real=None, media_dir: Path = MEDIA_DIR,
           pairs_dir: Path = PAIRS_DIR, progress=print) -> dict:
    """Every pair of the chosen skills (all five by default): skill on / off, and single / team when ``team``.
    Returns {"date", "model", "summary", "pairs", "notes"} (pair records without their plan texts)."""
    chosen = list(skill_ids or SKILL_TASKS)
    unknown = [ident for ident in chosen if ident not in SKILL_TASKS]
    if unknown:
        raise ValueError(f"Unknown skill(s): {', '.join(unknown)}. Known: {', '.join(SKILL_TASKS)}.")
    media = make_media(media_dir)
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        if os.name == "nt" and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            # Qt's offscreen platform has no fonts of its own: the stills' text would be empty boxes.
            os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"))
        _application = QApplication([])  # Titles and captions render through Qt (the stills).
    notes, pairs = [], []
    started, stamp = time.perf_counter(), time.strftime("%Y-%m-%d %H:%M:%S")
    kinds = ["skill"] + (["team"] if team else [])
    if team and not team_available():
        kinds, notes = ["skill"], ["The team pairs were skipped: agent_runtime has no run_team."]
    pairs_dir.mkdir(parents=True, exist_ok=True)
    for ident in chosen:
        for kind in kinds:
            pair = run_pair(SKILL_TASKS[ident], kind, media, pairs_dir, real=real, run=stamp, progress=progress)
            pairs.append(pair)
            a, b = pair["sides"]["A"], pair["sides"]["B"]
            progress(f"{pair['id']}: A={pair['order']['A']} ({a['scores']['checks_passed']}/"
                     f"{a['scores']['checks_total']} checks, {a['scores']['findings_left']} left, "
                     f"{a['scores']['seconds']} s), B={pair['order']['B']} ({b['scores']['checks_passed']}/"
                     f"{b['scores']['checks_total']}, {b['scores']['findings_left']} left, {b['scores']['seconds']} s)"
                     f", proxy: {pair['proxy']}")
    favoured = sum(1 for pair in pairs if pair["proxy"] == pair["favoured_side"])
    summary = {"pairs": len(pairs), "skill_pairs": sum(1 for pair in pairs if pair["kind"] == "skill"),
               "team_pairs": sum(1 for pair in pairs if pair["kind"] == "team"),
               "proxy_prefers_favoured": favoured,
               "proxy_same": sum(1 for pair in pairs if pair["proxy"] == "same"),
               "seconds": round(time.perf_counter() - started, 1),
               "gate": "built, waiting for the owner's A/B: the gate is met when the owner has chosen and prefers "
                       "skill on / team on most pairs (ab_compare.py)."}
    model = {"id": getattr(real, "id", "scripted") if real is not None else "scripted",
             "model": getattr(real, "model", "") if real is not None else ScriptedPlanner.model}
    return {"date": stamp, "model": model, "summary": summary, "notes": notes,
            "pairs_folder": str(pairs_dir), "pairs": pairs}


def configured_provider(data_dir: Path):
    """The model Cutroom plans with (AISettings' "plan" choice in the owner's data folder) - only for --model."""
    from ai_providers import PROVIDERS, AISettings, ProviderError
    settings = AISettings(data_dir)
    choice = settings.choice("plan")
    if PROVIDERS[choice["provider"]].leaves_pc and not settings.consented(choice["provider"]):
        raise ProviderError(f"{PROVIDERS[choice['provider']].title} has not been given consent in Cutroom yet: "
                            "run one Auto Edit plan with it first.")
    return settings.provider("plan")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--skills", default="", help="Comma-separated skill ids (default: all five).")
    parser.add_argument("--no-team", action="store_true", help="Leave out the single planner / team pairs.")
    parser.add_argument("--model", action="store_true",
                        help="Plan with the model configured in Cutroom instead of the scripted stand-in.")
    parser.add_argument("--data-dir", default=str(Path(os.environ.get("LOCALAPPDATA", Path.home()))
                                                  / "Cutroom Local"),
                        help="Cutroom's data folder, read for --model's settings only.")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--pairs", default=str(PAIRS_DIR))
    parser.add_argument("--media", default=str(MEDIA_DIR))
    parser.add_argument("--write-examples", action="store_true", help="Regenerate the skills' example plans.")
    options = parser.parse_args(argv)
    if options.write_examples:
        for path in write_examples():
            print(f"Wrote {path}")
        return 0
    real = configured_provider(Path(options.data_dir)) if options.model else None
    chosen = [item.strip() for item in options.skills.split(",") if item.strip()] or None
    result = run_ab(chosen, team=not options.no_team, real=real, media_dir=Path(options.media),
                    pairs_dir=Path(options.pairs))
    Path(options.out).write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
                                 newline="\n")
    summary = result["summary"]
    print(f"{summary['pairs']} pairs ({summary['skill_pairs']} skill, {summary['team_pairs']} team) in "
          f"{summary['seconds']} s; the proxy favours skill on / team in {summary['proxy_prefers_favoured']}, "
          f"same in {summary['proxy_same']}. {summary['gate']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
