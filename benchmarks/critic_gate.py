"""The critic's gate (docs/PHASE_B_VISION.md section 4; order of work step 14): golden tasks with seeded defects.

Ten golden tasks are built from test_media - a talk with a face (the portrait photo as the picture, a synthetic
voice whose word times are known, Arabic quotations in an English and an Urdu transcript), Shorts made of it, and a
documentary (the sample footage with titles, narration and music) - with 50 seeded defects, at least five of each
kind of section 3: a graphic over a face, a title on black, two graphics covering each other, a cut inside a word,
text in a Short's button area, music as loud as the speech, a quotation cut in the middle. Every task runs Vidu's
agent runtime with a scripted planner that proposes nothing, so only the critic acts: observe (vision on the whole
draft) -> Cutroom's own fixes -> look again. Each defect is then counted

    found   a finding of its kind about it in the runtime's observe step
    fixed   gone after the run's steps are applied: the same checks find nothing about it on the fixed project AND
            the gate's own independent check of that kind agrees (geometry from the seeded layout, picture coverage,
            word and quotation times, the real mixer's sound with and without the music)

with the time and the fix rounds of every run against its Limits. Gate: found >= 90 %, fixed >= 90 %, no run over
its budget. Faces come from YuNet when test_media/models holds face_detection_yunet_2023mar.onnx, else from a
reference detector that knows the portrait (no download, no network).

    python benchmarks/critic_gate.py [--tasks talk-en-a,doc-a] [--out benchmarks/critic_gate.json]

Writes the JSON (and prints one line per task and the gate); tests/test_critic_gate.py runs two tasks.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time
import wave

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TEST_MEDIA = REPO / "test_media"
MEDIA_DIR = Path(tempfile.gettempdir()) / "cutroom-critic-gate-media"
OUT = REPO / "benchmarks" / "critic_gate.json"
KINDS = ("faces", "black_under_title", "overlapping_graphics", "cut_inside_word", "safe_zones", "music_over_speech",
         "quote_cut")
GATE = {"found": 0.90, "fixed": 0.90}
LIMITS = {"fix_rounds": 1, "time_s": 300.0, "tokens": 2_000_000}  # Per task: the local model's one round, 5 min.
GOAL = "polish"
RATE = 16000                 # The synthetic sounds' sample rate.
SPEECH_DBFS = -20.0          # The voice's level over its words.
MUSIC_DBFS = -18.0           # The music file's level (a clip's gain sets how loud it plays).
TALK_MS, DOC_MS, MUSIC_MS = 60000, 40000, 70000
W, H = 1280, 720             # The talk and the documentary; the Shorts are 1080 x 1920.
FACE = (665, 150, 300, 420)  # The face in portrait.jpg (1280 x 853), source pixels.
CROP_Y = 66                  # talk.mp4 is the portrait cropped to 1280 x 720 from this row.
FLIP_MS = 30000              # From here talk.mp4 shows the portrait mirrored (the face on the left).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

QUOTES = [["بِسْمِ", "اللَّهِ", "الرَّحْمَٰنِ", "الرَّحِيمِ"], ["إِنَّ", "مَعَ", "الْعُسْرِ", "يُسْرًا"],
          ["الْحَمْدُ", "لِلَّهِ", "رَبِّ", "الْعَالَمِينَ"], ["وَاللَّهُ", "مَعَ", "الصَّابِرِينَ", "دَائِمًا"]]
QUOTE_SENTENCES = (2, 5, 8, 11)
ENGLISH = ("today we talk about patience and the simple habits that keep a family close when life gets hard "
           "every small kindness matters more than we think so start with the people near you and listen "
           "before you answer because good words open hearts").split()
URDU = ("آج ہم صبر کے بارے میں بات کریں گے یہ چھوٹی عادتیں ہیں جو گھر والوں کو قریب رکھتی ہیں جب زندگی مشکل ہو "
        "ہر چھوٹی نیکی ہماری سوچ سے زیادہ اہم ہے اپنے قریب لوگوں سے شروع کریں اور جواب دینے سے پہلے سنیں").split()


# ----------------------------------------------------------------------------- the media
def talk_words() -> list[dict]:
    """The voice's words: {"start", "end", "sentence", "quote" (index or None)}; sentences of 6-9 words with short
    gaps, quotations of four words with longer gaps, a pause between sentences (fixed seed)."""
    rng = random.Random(14)
    words, at, sentence = [], 600, 0
    while at < TALK_MS - 3000:
        quote = QUOTE_SENTENCES.index(sentence) if sentence in QUOTE_SENTENCES else None
        for _number in range(4 if quote is not None else rng.randint(6, 9)):
            length = rng.randint(330, 480) if quote is not None else rng.randint(260, 520)
            words.append({"start": at, "end": at + length, "sentence": sentence, "quote": quote})
            at += length + (rng.randint(430, 520) if quote is not None else rng.randint(110, 260))
        at += rng.randint(650, 900)
        sentence += 1
    return [word for word in words if word["end"] < TALK_MS - 500]


def transcript(words, language: str) -> list[list]:
    """[start, end, text]: English or Urdu words with the Arabic quotations in their places."""
    vocabulary = ENGLISH if language == "en" else URDU
    result, plain, quoted = [], 0, {}
    for word in words:
        if word["quote"] is not None:
            number = quoted.get(word["quote"], 0)
            quoted[word["quote"]] = number + 1
            text = QUOTES[word["quote"]][number % len(QUOTES[word["quote"]])]
        else:
            text = vocabulary[plain % len(vocabulary)]
            plain += 1
        result.append([word["start"], word["end"], text])
    return result


def _write_wav(path: Path, samples) -> None:
    import numpy as np
    data = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(RATE)
        sound.writeframes(data.tobytes())


def _voice(words) -> "object":
    """A voice-like sound: each word a harmonic tone with a syllable rhythm, silence between words, its level over
    the words SPEECH_DBFS."""
    import numpy as np
    out = np.zeros(int(TALK_MS * RATE / 1000))
    for index, word in enumerate(words):
        first, last = int(word["start"] * RATE / 1000), int(word["end"] * RATE / 1000)
        clock = np.arange(last - first) / RATE
        pitch = 110 + 12 * (index % 6)
        tone = sum(np.sin(2 * np.pi * pitch * k * clock + k) / k for k in range(1, 9))
        span = (last - first) / RATE
        envelope = np.minimum(1, np.minimum(clock / 0.02, (span - clock) / 0.02))
        out[first:last] = tone * envelope * (0.55 + 0.45 * np.sin(np.pi * clock / 0.12) ** 2)
    spans = np.concatenate([np.arange(int(w["start"] * RATE / 1000), int(w["end"] * RATE / 1000)) for w in words])
    level = math.sqrt(float(np.mean(out[spans] ** 2)))
    return out * (10 ** (SPEECH_DBFS / 20) / level)


def _music():
    """Steady chords (sines with a slow swell), its level MUSIC_DBFS."""
    import numpy as np
    clock = np.arange(int(MUSIC_MS * RATE / 1000)) / RATE
    chord = sum(np.sin(2 * np.pi * pitch * clock) for pitch in (196.0, 246.9, 293.7, 392.0))
    out = chord * (0.8 + 0.2 * np.sin(2 * np.pi * 0.25 * clock))
    return out * (10 ** (MUSIC_DBFS / 20) / math.sqrt(float(np.mean(out ** 2))))


def _ffmpeg(arguments: list) -> None:
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", *map(str, arguments)], check=True,
                   capture_output=True, timeout=600, creationflags=_NO_WINDOW)


def make_media(folder: Path = MEDIA_DIR) -> dict:
    """The gate's files (made once, then reused): voice.wav, music.wav, talk.mp4 (the portrait, mirrored from
    FLIP_MS, with the voice) and documentary.mp4 (40 s of the sample footage, no sound)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = {name: folder / name for name in ("voice.wav", "music.wav", "talk.mp4", "documentary.mp4")}
    words = talk_words()
    if not paths["voice.wav"].exists():
        _write_wav(paths["voice.wav"], _voice(words))
    if not paths["music.wav"].exists():
        _write_wav(paths["music.wav"], _music())
    portrait = TEST_MEDIA / "photos" / "portrait.jpg"
    if not paths["talk.mp4"].exists():
        crop = f"scale={W}:-2,crop={W}:{H}:0:{CROP_Y},setsar=1,fps=30,format=yuv420p"
        half = FLIP_MS / 1000
        _ffmpeg(["-loop", "1", "-t", half, "-i", portrait, "-loop", "1", "-t", (TALK_MS - FLIP_MS) / 1000, "-i",
                 portrait, "-i", paths["voice.wav"], "-filter_complex",
                 f"[0:v]{crop}[a];[1:v]{crop},hflip[b];[a][b]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a",
                 "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-c:a", "aac", "-shortest",
                 paths["talk.mp4"]])
    if not paths["documentary.mp4"].exists():
        _ffmpeg(["-ss", 20, "-t", DOC_MS / 1000, "-i", TEST_MEDIA / "sample_video.mp4", "-an", "-vf",
                 f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                 "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30",
                 paths["documentary.mp4"]])
    return {**paths, "words": words}


# ----------------------------------------------------------------------------- faces
def face_model() -> Path | None:
    path = TEST_MEDIA / "models" / "face_detection_yunet_2023mar.onnx"
    return path if path.is_file() else None


class PortraitDetector:
    """The reference face detector used when test_media holds no face model: it knows the talk's two pictures (the
    portrait and its mirror image) and answers their face where a frame looks like one of them - no face anywhere
    else (the documentary). Same interface as OpenCV's FaceDetectorYN (vision.VisionStore detector_factory)."""

    def __init__(self, _model, size):
        import cv2
        import numpy as np
        picture = cv2.imread(str(TEST_MEDIA / "photos" / "portrait.jpg"))
        picture = picture[CROP_Y:CROP_Y + H, :W]
        width, height = size
        self.size = size
        self.references = []
        for mirrored in (False, True):
            image = cv2.flip(picture, 1) if mirrored else picture
            grey = cv2.cvtColor(cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            x, y, w, h = FACE
            x = W - x - w if mirrored else x
            box = np.array([[x * width / W, (y - CROP_Y) * height / H, w * width / W, h * height / H, 0.95]],
                           np.float32)
            self.references.append((grey.astype(np.float32), box))

    def detect(self, frame):
        import cv2
        import numpy as np
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if grey.shape[::-1] != tuple(self.size):
            grey = cv2.resize(grey, tuple(self.size))
        for reference, box in self.references:
            if float(np.abs(grey - reference).mean()) < 14:
                return 1, box.copy()
        return 0, None


def vision_store(data_dir: Path):
    import vision
    model = face_model()
    if model is not None:
        return vision.VisionStore(data_dir, face_model=model, low_priority=False), "YuNet (test_media)"
    return (vision.VisionStore(data_dir, detector_factory=PortraitDetector, low_priority=False),
            "reference detector (no face model in test_media)")


# ----------------------------------------------------------------------------- building tasks
@dataclass
class Task:
    name: str
    family: str
    editor: object
    defects: list = field(default_factory=list)
    quotes: dict = field(default_factory=dict)       # source id -> [(start, end)] seeded quotation spans
    layout: dict = field(default_factory=dict)       # how the talk picture sits on the canvas: {"scale": s}

    @property
    def project(self):
        return self.editor.project

    def defect(self, kind: str, clip: str, **where) -> None:
        self.defects.append({"kind": kind, "clip": clip, **where})


def _sources(media) -> dict:
    """The gate's files as media records (probed once per task)."""
    from media_engine import probe_media
    return {name: probe_media(media[name]) for name in ("talk.mp4", "documentary.mp4", "voice.wav", "music.wav")}


def _new(name: str, family: str, media, *, vertical=False, language="en") -> tuple[Task, dict]:
    from project import Editor, Project
    editor = Editor(Project.new(name))
    editor.set_sequence_settings(width=1080 if vertical else W, height=1920 if vertical else H, fps=30)
    probes = _sources(media)
    refs = {}
    for name_, source in probes.items():
        source = deepcopy(source)
        if name_ in ("talk.mp4", "voice.wav"):
            source.transcript_words = transcript(media["words"], language)
        refs[name_] = editor.add_source(source)
    task = Task(name, family, editor)
    for name_ in ("talk.mp4", "voice.wav"):
        task.quotes[refs[name_]] = _quote_spans(media["words"])
    return task, refs


def _quote_spans(words) -> list[tuple[int, int]]:
    spans = {}
    for word in words:
        if word["quote"] is not None:
            start, end = spans.get(word["quote"], (word["start"], word["end"]))
            spans[word["quote"]] = (min(start, word["start"]), max(end, word["end"]))
    return [spans[key] for key in sorted(spans)]


def _sentence(words, number: int) -> list[dict]:
    return [word for word in words if word["sentence"] == number]


def before(words, number: int) -> int:
    """A clean in-point: in the pause before a sentence."""
    return _sentence(words, number)[0]["start"] - 300


def after(words, number: int) -> int:
    """A clean out-point: in the pause after a sentence."""
    return _sentence(words, number)[-1]["end"] + 300


def inside(words, number: int, index: int) -> int:
    """The middle of a word: a cut there falls inside it."""
    word = _sentence(words, number)[index]
    return (word["start"] + word["end"]) // 2


def quote_gap(words, quote: int, gap: int = 1) -> int:
    """The middle of a gap between two words of a quotation (no word is cut, the quotation is)."""
    quoted = [word for word in words if word["quote"] == quote]
    return (quoted[gap]["end"] + quoted[gap + 1]["start"]) // 2


def pieces(editor, source_id: str, ranges, *, track="v1", start=0) -> list[str]:
    """Clips of ``source_id`` placed one after another from ``start`` (source ranges [(in, out)])."""
    ids, at = [], start
    for first, last in ranges:
        ids.append(editor.add_clip(source_id, track, start_ms=at, in_ms=first, duration_ms=last - first))
        at += last - first
    return ids


def text(editor, track: str, start: int, duration: int, words: str, box, *, name="Title") -> str:
    from effects import Graphic
    x, y, w, h = box
    return editor.add_graphic(Graphic(kind="text", text=words, x=x, y=y, width=w, height=h,
                                      font_size=max(24, round(h * 0.45)), alignment="center"), track, start,
                              duration, name=name)


def captions_track(editor) -> str:
    track = editor.add_track("Video")
    editor.rename_track(track, "Captions")
    return track


def music(editor, refs, track: str, start: int, duration: int, gain_db: float) -> str:
    clip = editor.add_clip(refs["music.wav"], track, start_ms=start, in_ms=start, duration_ms=duration)
    editor.set_clip_audio(clip, gain_db=gain_db)
    return clip


def short_picture(editor, clip: str) -> None:
    """The talk in a Short: the fitted 16:9 picture scaled 2x about the canvas centre (the face fills the middle)."""
    editor.set_transform_values(clip, {"scale": 2.0})


# The ten tasks. Defect positions come from the voice's known word times; boxes are canvas pixels.
def task_talk_en_a(media) -> Task:
    task, refs = _new("talk-en-a", "talk", media)
    words, editor = media["words"], task.editor
    ranges = [(0, inside(words, 3, 2)), (before(words, 4), quote_gap(words, 1)), (before(words, 7), after(words, 9))]
    first, second, _third = pieces(editor, refs["talk.mp4"], ranges)
    task.defect("cut_inside_word", first, side="out")
    task.defect("quote_cut", second, side="out")
    v2 = "v2"
    task.defect("faces", text(editor, v2, 1000, 3000, "Patience at home", (690, 160, 380, 100)))
    task.defect("faces", text(editor, v2, 5000, 3000, "Imam Yusuf - lower third", (620, 380, 560, 90),
                              name="Lower third"))
    text(editor, v2, 9000, 2500, "A clear title", (80, 560, 480, 90))  # Over nothing: not a defect.
    task.defect("music_over_speech", music(editor, refs, "a1", 0, 9000, 4.0))
    music(editor, refs, "a2", 12000, 6000, -16.0)  # Well under the speech: not a defect.
    return task


def task_talk_en_b(media) -> Task:
    task, refs = _new("talk-en-b", "talk", media)
    words, editor = media["words"], task.editor
    ranges = [(0, after(words, 1)), (before(words, 3), inside(words, 4, 3)), (inside(words, 6, 1), after(words, 7))]
    _first, second, third = pieces(editor, refs["talk.mp4"], ranges)
    task.defect("cut_inside_word", second, side="out")
    task.defect("cut_inside_word", third, side="in")
    task.defect("faces", text(editor, "v2", 2000, 3500, "Small kindness", (560, 240, 420, 110)))
    left = text(editor, "v2", 6000, 4000, "Chapter one", (60, 520, 420, 100))
    track = editor.add_track("Video")
    task.defect("overlapping_graphics", text(editor, track, 7000, 3000, "Listen first", (200, 560, 420, 100)),
                other=left)
    top = text(editor, "v2", 12000, 3000, "Good words", (40, 30, 360, 80))
    task.defect("overlapping_graphics", text(editor, track, 12500, 3000, "open hearts", (150, 50, 360, 80)),
                other=top)
    return task


def task_talk_ur_a(media) -> Task:
    task, refs = _new("talk-ur-a", "talk", media, language="ur")
    words, editor = media["words"], task.editor
    ranges = [(0, quote_gap(words, 0)), (before(words, 4), inside(words, 4, 4)), (quote_gap(words, 2), after(words, 9))]
    first, second, third = pieces(editor, refs["talk.mp4"], ranges)
    task.defect("quote_cut", first, side="out")
    task.defect("cut_inside_word", second, side="out")
    task.defect("quote_cut", third, side="in")
    captions = captions_track(editor)
    task.defect("faces", text(editor, captions, 1500, 2500, "صبر کے بارے میں", (100, 250, 1080, 110),
                              name="Caption"))
    text(editor, captions, 4500, 2500, "گھر والوں کو قریب", (100, 580, 1080, 110), name="Caption")
    task.defect("music_over_speech", music(editor, refs, "a1", 2000, 8000, 1.0))
    return task


def task_talk_ur_b(media) -> Task:
    task, refs = _new("talk-ur-b", "talk", media, language="ur")
    words, editor = media["words"], task.editor
    ranges = [(0, after(words, 4)), (quote_gap(words, 1, 2), quote_gap(words, 2)), (inside(words, 9, 2), 50000)]
    _first, second, third = pieces(editor, refs["talk.mp4"], ranges)
    task.defect("quote_cut", second, side="in")
    task.defect("quote_cut", second, side="out")
    task.defect("cut_inside_word", third, side="in")
    task.defect("faces", text(editor, "v2", 1000, 3000, "سنیں", (640, 120, 360, 160)))
    left = text(editor, "v2", 4500, 3000, "پہلا حصہ", (60, 540, 460, 110))
    track = editor.add_track("Video")
    task.defect("overlapping_graphics", text(editor, track, 5000, 3000, "دوسرا حصہ", (300, 580, 460, 110)),
                other=left)
    return task


def _short(name: str, media, language="en") -> tuple[Task, dict, list]:
    task, refs = _new(name, "talk", media, vertical=True, language=language)
    task.layout = {"scale": 2.0}
    return task, refs, media["words"]


def task_short_a(media) -> Task:
    task, refs, words = _short("short-a", media)
    editor = task.editor
    (clip,) = pieces(editor, refs["talk.mp4"], [(0, after(words, 6))])
    short_picture(editor, clip)
    captions = captions_track(editor)
    for start in (500, 3500, 6500):
        task.defect("safe_zones", text(editor, captions, start, 2500, "keep the people near you", (86, 1560, 908, 170),
                                       name="Caption"))
    task.defect("faces", text(editor, "v2", 9500, 3000, "Patience", (640, 700, 380, 140)))
    upper = text(editor, "v2", 13000, 3000, "Part one", (80, 120, 460, 120))
    track = editor.add_track("Video")
    task.defect("overlapping_graphics", text(editor, track, 13500, 3000, "Family", (200, 160, 460, 120)),
                other=upper)
    return task


def task_short_b(media) -> Task:
    task, refs, words = _short("short-b", media)
    editor = task.editor
    first, second = pieces(editor, refs["talk.mp4"], [(0, quote_gap(words, 1)), (before(words, 7), after(words, 9))])
    for clip in (first, second):
        short_picture(editor, clip)
    task.defect("quote_cut", first, side="out")
    captions = captions_track(editor)
    task.defect("safe_zones", text(editor, captions, 1000, 2500, "start with the people", (86, 1500, 908, 160),
                                   name="Caption"))
    task.defect("safe_zones", text(editor, "v2", 4000, 3000, "Follow", (900, 1260, 170, 120)))
    task.defect("faces", text(editor, "v2", 8000, 2500, "Listen", (560, 760, 420, 150)))
    task.defect("music_over_speech", music(editor, refs, "a1", 0, 10000, 3.0))
    return task


def task_short_c(media) -> Task:
    task, refs, words = _short("short-c", media)
    editor = task.editor
    ranges = [(0, inside(words, 1, 3)), (before(words, 3), inside(words, 3, 2)), (before(words, 4), after(words, 6))]
    first, second, third = pieces(editor, refs["talk.mp4"], ranges)
    for clip in (first, second, third):
        short_picture(editor, clip)
    task.defect("cut_inside_word", first, side="out")
    task.defect("cut_inside_word", second, side="out")
    captions = captions_track(editor)
    task.defect("safe_zones", text(editor, captions, 500, 2500, "every small kindness", (86, 1620, 908, 160),
                                   name="Caption"))
    task.defect("safe_zones", text(editor, "v2", 3500, 2500, "Subscribe", (880, 1260, 190, 110)))
    task.defect("faces", text(editor, "v2", 6500, 3000, "Kindness", (600, 820, 400, 150)))
    return task


def _documentary(name: str, media) -> tuple[Task, dict, list[str]]:
    """The footage with gaps (black): 2.5 s of black first, then 8 s, 3 s black, 8 s, 2.5 s black, 10 s."""
    task, refs = _new(name, "documentary", media)
    shots = []
    for at, first, last in ((2500, 0, 8000), (13500, 8000, 16000), (24000, 16000, 26000)):
        shots += pieces(task.editor, refs["documentary.mp4"], [(first, last)], start=at)
    return task, refs, shots


def task_doc_a(media) -> Task:
    task, refs, _shots = _documentary("doc-a", media)
    editor = task.editor
    task.defect("black_under_title", text(editor, "v2", 0, 2000, "The front line", (240, 300, 800, 120)))
    task.defect("black_under_title", text(editor, "v2", 10600, 2500, "Winter", (240, 300, 800, 120)))
    task.defect("black_under_title", text(editor, "v2", 21600, 2000, "The march", (240, 300, 800, 120)))
    lower, upper = editor.add_track("Video"), editor.add_track("Video")
    left = text(editor, lower, 4000, 4000, "Kherson, 2023", (80, 80, 560, 110))
    task.defect("overlapping_graphics", text(editor, upper, 5000, 3000, "Day 3", (300, 120, 420, 110)), other=left)
    pieces(editor, refs["voice.wav"], [(before(media["words"], 0), after(media["words"], 3))], track="a1", start=3000)
    task.defect("music_over_speech", music(editor, refs, "a2", 3000, 9000, 2.0))
    return task


def task_doc_b(media) -> Task:
    task, refs, _shots = _documentary("doc-b", media)
    editor = task.editor
    task.defect("black_under_title", text(editor, "v2", 10700, 2600, "Night", (240, 560, 800, 110)))
    task.defect("black_under_title", text(editor, "v2", 21700, 2200, "Morning", (240, 560, 800, 110)))
    text(editor, "v2", 3000, 2500, "Over the picture", (240, 560, 800, 110))  # Not on black: not a defect.
    lower, upper = editor.add_track("Video"), editor.add_track("Video")
    first = text(editor, lower, 14000, 3000, "Snow", (80, 80, 500, 110))
    task.defect("overlapping_graphics", text(editor, upper, 14500, 3000, "Minus 12", (200, 100, 500, 110)), other=first)
    second = text(editor, lower, 25000, 3500, "Supplies", (700, 80, 500, 110))
    task.defect("overlapping_graphics", text(editor, upper, 26000, 3000, "arrive", (760, 120, 500, 110)), other=second)
    pieces(editor, refs["voice.wav"], [(before(media["words"], 3), after(media["words"], 6))], track="a1", start=14000)
    task.defect("music_over_speech", music(editor, refs, "a2", 14000, 10000, 0.0))
    return task


def task_doc_c(media) -> Task:
    task, refs, _shots = _documentary("doc-c", media)
    editor = task.editor
    words = media["words"]
    task.defect("black_under_title", text(editor, "v2", 200, 2000, "Part two", (240, 300, 800, 120)))
    task.defect("black_under_title", text(editor, "v2", 21800, 2000, "The road", (240, 300, 800, 120)))
    first, second = pieces(editor, refs["voice.wav"], [(before(words, 0), quote_gap(words, 0, 2)),
                                                       (before(words, 4), after(words, 6))], track="a1", start=3000)
    task.defect("quote_cut", first, side="out")
    task.defect("music_over_speech", music(editor, refs, "a2", 3000, 6000, 3.0))
    narration_end = editor.project.clip(second).end_ms
    task.defect("music_over_speech", music(editor, refs, "a2", 13000, max(3000, narration_end - 13000), 1.0))
    return task


TASKS = {"talk-en-a": task_talk_en_a, "talk-en-b": task_talk_en_b, "talk-ur-a": task_talk_ur_a,
         "talk-ur-b": task_talk_ur_b, "short-a": task_short_a, "short-b": task_short_b, "short-c": task_short_c,
         "doc-a": task_doc_a, "doc-b": task_doc_b, "doc-c": task_doc_c}


# ----------------------------------------------------------------------------- the gate's own (independent) checks
def _clip(project, clip_id):
    return next((clip for clip in project.clips if clip.id == clip_id), None)


def _source(project, clip):
    return next((source for source in project.sources if source.id == clip.source_id), None)


def text_box(project, clip_id):
    """A text graphic's canvas box from its own fields and its Transform's offset (the seeds are not scaled)."""
    clip = _clip(project, clip_id)
    graphic = _source(project, clip).graphic
    x, y = float(graphic.x), float(graphic.y)
    for effect in clip.effects:
        if effect.enabled and effect.kind == "transform":
            x += float(effect.params.get("x", 0.0))
            y += float(effect.params.get("y", 0.0))
    return x, y, float(graphic.width), float(graphic.height)


def _overlap(first, second) -> float:
    width = min(first[0] + first[2], second[0] + second[2]) - max(first[0], second[0])
    height = min(first[1] + first[3], second[1] + second[3]) - max(first[1], second[1])
    return width * height if width > 0 and height > 0 else 0.0


def known_face(task, project, at_ms):
    """The face on the canvas at a timeline time, from the seeded layout: the talk clip shown there, the portrait's
    face at that source time (mirrored after FLIP_MS), its fit to the canvas and the Short's 2x scale."""
    for clip in project.clips:
        source = _source(project, clip)
        if source is None or not str(source.path).endswith("talk.mp4") or not clip.start_ms <= at_ms < clip.end_ms:
            continue
        source_ms = clip.in_ms + (at_ms - clip.start_ms)
        x, y, w, h = FACE
        if source_ms >= FLIP_MS:
            x = W - x - w
        y -= CROP_Y
        rate = min(project.width / W, project.height / H)
        left, top = (project.width - W * rate) / 2, (project.height - H * rate) / 2
        scale = float(task.layout.get("scale", 1.0))
        cx, cy = project.width / 2, project.height / 2

        def canvas(px, py):
            return cx + scale * (left + px * rate - cx), cy + scale * (top + py * rate - cy)
        (x0, y0), (x1, y1) = canvas(x, y), canvas(x + w, y + h)
        x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(float(project.width), x1), min(float(project.height), y1)
        return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None
    return None


def _edges_inside(project, clip_id: str, side: str, spans) -> bool:
    """Whether a clip's cut edge (not a seamless join) lies strictly inside one of the source spans."""
    clip = _clip(project, clip_id)
    if clip is None:
        return False
    edge = clip.in_ms if side == "in" else clip.in_ms + clip.duration_ms
    for other in project.clips:
        if other.id != clip.id and other.source_id == clip.source_id and other.track_id == clip.track_id:
            if side == "out" and other.start_ms == clip.end_ms and other.in_ms == edge:
                return False
            if side == "in" and other.end_ms == clip.start_ms and other.in_ms + other.duration_ms == edge:
                return False
    return any(start + 20 < edge < end - 20 for start, end in spans)


def _picture_share(project, start: int, end: int) -> float:
    """How much of a time range has a picture clip (the footage or the talk) under the graphics; gaps are black."""
    covered = 0
    for at in range(start, end, 50):
        if any(clip.start_ms <= at < clip.end_ms and clip.enabled and not clip.is_group
               and getattr(_source(project, clip), "media_type", "") == "Video"
               for clip in project.clips):
            covered += 1
    return covered / max(1, len(range(start, end, 50)))


def _rendered(project, start: int, end: int, *, muted=()):
    """The mix of a timeline range (the real renderer: gains, ducking) as mono samples at the file's rate."""
    import numpy as np
    from media_engine import render_project
    from project import clone_data
    copy = clone_data(project)
    for track in copy.tracks:
        if track.id in muted:
            track.muted = True
    rate = float(copy.frame_rate)
    with tempfile.TemporaryDirectory(prefix="cutroom-gate-mix-") as folder:
        path = Path(folder) / "mix.wav"
        written = render_project(copy, path, picture=False, audio_codec="wav", overwrite=True,
                                 frame_window=(int(start * rate / 1000), int(math.ceil(end * rate / 1000))))
        with wave.open(str(written), "rb") as sound:
            width, channels = sound.getsampwidth(), sound.getnchannels()
            frames, framerate = sound.readframes(sound.getnframes()), sound.getframerate()
    if width == 3:
        raw = np.frombuffer(frames, np.uint8).reshape(-1, 3)
        values = raw[:, 0].astype(np.int32) | raw[:, 1].astype(np.int32) << 8 | raw[:, 2].astype(np.int32) << 16
        samples = np.where(values >= 1 << 23, values - (1 << 24), values) / float(1 << 23)
    else:
        samples = np.frombuffer(frames, "<i2").astype(np.float64) / 32768.0
    return samples.reshape(-1, channels).mean(axis=1), framerate


def music_against_speech(project, music_id: str):
    """(music dB, speech dB) as the mixer plays them over the speech's words where the music plays: the mix with
    the music track and without it (the music's share is the difference of their powers)."""
    import numpy as np
    song = _clip(project, music_id)
    if song is None:
        return None
    best = None
    for clip in project.clips:
        source = _source(project, clip)
        if source is None or not source.transcript_words or clip.id == music_id:
            continue
        start, end = max(clip.start_ms, song.start_ms), min(clip.end_ms, song.end_ms)
        if end - start >= 500 and (best is None or end - start > best[2] - best[1]):
            best = (clip, start, end)
    if best is None:
        return None
    clip, start, end = best
    words = [(clip.start_ms + w[0] - clip.in_ms, clip.start_ms + w[1] - clip.in_ms)
             for w in _source(project, clip).transcript_words]
    words = [(max(a, start), min(b, end)) for a, b in words if a < end and b > start]
    mix, rate = _rendered(project, start, end)
    voice, _rate = _rendered(project, start, end, muted=(song.track_id,))
    count = min(len(mix), len(voice))
    keep = np.zeros(count, bool)
    for a, b in words:
        keep[max(0, int((a - start) * rate / 1000)):min(count, int((b - start) * rate / 1000))] = True
    if not keep.any():
        return None
    mixed, spoken = float(np.mean(mix[:count][keep] ** 2)), float(np.mean(voice[:count][keep] ** 2))
    return 10 * math.log10(max(mixed - spoken, 1e-12)), 10 * math.log10(max(spoken, 1e-12))


def independent(task, project, defect) -> bool:
    """The gate's own check: True while the defect is there."""
    kind, clip_id = defect["kind"], defect["clip"]
    clip = _clip(project, clip_id)
    if clip is None:
        return False
    if kind == "faces":
        box = text_box(project, clip_id)
        for at in range(clip.start_ms, clip.end_ms, 250):
            face = known_face(task, project, at)
            if face is not None and _overlap(box, face) > 0:
                return True
        return False
    if kind == "overlapping_graphics":
        other = _clip(project, defect["other"])
        if other is None or other.end_ms <= clip.start_ms or clip.end_ms <= other.start_ms:
            return False
        first, second = text_box(project, clip_id), text_box(project, other.id)
        return _overlap(first, second) > 0.10 * min(first[2] * first[3], second[2] * second[3])
    if kind == "safe_zones":
        x, y, w, h = text_box(project, clip_id)
        return y + h > project.height * 0.80 + 1 or (x + w > project.width * 0.88 + 1 and y + h > project.height * 0.30)
    if kind == "black_under_title":
        return _picture_share(project, clip.start_ms, clip.end_ms) < 0.5
    if kind == "cut_inside_word":
        words = [(int(w[0]), int(w[1])) for w in _source(project, clip).transcript_words]
        return _edges_inside(project, clip_id, defect["side"], words)
    if kind == "quote_cut":
        return _edges_inside(project, clip_id, defect["side"], task.quotes.get(clip.source_id, []))
    if kind == "music_over_speech":
        levels = music_against_speech(project, clip_id)
        return levels is not None and levels[0] > levels[1] - 6.0
    raise ValueError(f"Unknown defect kind '{kind}'.")


# ----------------------------------------------------------------------------- running
class NothingPlanner:
    """A scripted planner that proposes nothing: only the critic acts."""
    id, model = "scripted", "proposes-nothing"
    last_usage = {"input": 0, "output": 0}

    def complete_json(self, system, prompt, schema, **_options):
        return {"summary": "Nothing to change.", "steps": []}


def matches(defect, finding_check: str, key: str, at_ms: int, project) -> bool:
    """A finding is about a defect: the same kind and its clip in the finding's key (overlaps: the later one, or
    the pair), or - for music, whose clips a ripple may split - a time inside the defect's music clip."""
    if finding_check != defect["kind"]:
        return False
    parts = key.split(":")
    if defect["clip"] in parts[1:]:
        if defect["kind"] in ("cut_inside_word", "quote_cut"):
            return len(parts) > 2 and parts[2] == defect["side"]
        return True
    clip = _clip(project, defect["clip"])
    return defect["kind"] == "music_over_speech" and clip is not None and clip.start_ms <= at_ms < clip.end_ms


def applied(project, steps):
    """The project after the run's steps that passed (the review's Apply with every proposal ticked)."""
    import auto_plan
    import command_catalog
    import command_layer
    from command_args import coerce
    from project import Editor
    command_catalog.install_commands()
    editor = Editor(project)
    editor._command_depth = 1
    for step in steps:
        if step.error:
            continue
        spec = command_layer.get(step.cmd)
        getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, auto_plan._resolve(step.args, {}))))
    return editor.project


def run_task(task: Task, data_dir: Path, rules_dir: Path) -> dict:
    """One golden task through the runtime and both recounts."""
    import agent_runtime
    import rules_engine
    from rules_engine import RuleStore
    store, faces = vision_store(data_dir)
    aspect = "vertical" if task.project.height > task.project.width else "landscape"
    rules = RuleStore(rules_dir).effective(goal=GOAL, aspect=aspect)
    checks = {rule.id: rule.action.get("check", "") for rule in rules}
    ctx = agent_runtime.Context(rules=rules, vision_store=store)
    limits = agent_runtime.Limits(**LIMITS)
    seeded = [independent(task, task.project, defect) for defect in task.defects]
    started = time.perf_counter()
    plan, trace = agent_runtime.run(NothingPlanner(), task.project, GOAL, ctx, limits=limits, sequence=task.name)
    seconds = time.perf_counter() - started
    observe = next(step for step in trace.steps if step.kind == "observe")
    first = [(checks.get(rule_id, ""), key, at_ms) for rule_id, key, at_ms in observe.inputs.get("findings", [])]
    fixed_project = applied(task.project, plan.steps)
    again, _seen = agent_runtime.look(task.project, fixed_project, ctx,
                                      agent_runtime._check_context(task.project, ctx), None)
    left = [(checks.get(finding.rule_id, ""), finding.key, finding.at_ms) for finding in again]
    results = []
    for defect, present in zip(task.defects, seeded):
        found = any(matches(defect, check, key, at, task.project) for check, key, at in first)
        by_checks = not any(matches(defect, check, key, at, fixed_project) for check, key, at in left)
        by_gate = not independent(task, fixed_project, defect)
        results.append({**{key: value for key, value in defect.items()}, "seeded": present, "found": found,
                        "gone_by_checks": by_checks, "gone_by_gate": by_gate, "fixed": by_checks and by_gate})
    over = []
    if seconds > limits.time_s:
        over.append(f"{seconds:.0f} s of {limits.time_s:g} s")
    if trace.rounds > limits.fix_rounds:
        over.append(f"{trace.rounds} model rounds of {limits.fix_rounds}")
    if trace.own_rounds > agent_runtime.OWN_ROUNDS:
        over.append(f"{trace.own_rounds} own rounds of {agent_runtime.OWN_ROUNDS}")
    if trace.outcome.startswith("limit:"):
        over.append(trace.outcome)
    return {"task": task.name, "family": task.family, "faces": faces, "seconds": round(seconds, 1),
            "rounds": trace.rounds, "own_rounds": trace.own_rounds, "outcome": trace.outcome,
            "limits": dict(LIMITS, own_rounds=agent_runtime.OWN_ROUNDS), "over_budget": over,
            "steps": [{"cmd": step.cmd, "error": step.error, "reason": step.reason} for step in plan.steps],
            "observed": {key: observe.inputs.get(key) for key in ("times", "faces", "graphics", "black_titles")},
            "notes": observe.observations[min(30, len(observe.inputs.get("findings", []))):][:6],
            "defects": results, "rules_engine_checks": sorted(set(rules_engine.SELF_CHECKS))}


def summarize(runs: list[dict]) -> dict:
    defects = [defect for run in runs for defect in run["defects"]]
    total = len(defects)
    found = sum(1 for defect in defects if defect["found"])
    fixed = sum(1 for defect in defects if defect["fixed"])
    by_kind = {}
    for kind in KINDS:
        mine = [defect for defect in defects if defect["kind"] == kind]
        by_kind[kind] = {"defects": len(mine), "found": sum(1 for d in mine if d["found"]),
                         "fixed": sum(1 for d in mine if d["fixed"]), "seeded": sum(1 for d in mine if d["seeded"])}
    budget = all(not run["over_budget"] for run in runs)
    found_share, fixed_share = (found / total, fixed / total) if total else (0.0, 0.0)
    return {"tasks": len(runs), "defects": total, "seeded_confirmed": sum(1 for d in defects if d["seeded"]),
            "found": found, "fixed": fixed, "found_share": round(found_share, 3), "fixed_share": round(fixed_share, 3),
            "by_kind": by_kind, "seconds": round(sum(run["seconds"] for run in runs), 1),
            "gate": {"found": found_share >= GATE["found"], "fixed": fixed_share >= GATE["fixed"], "budget": budget,
                     "passed": found_share >= GATE["found"] and fixed_share >= GATE["fixed"] and budget}}


def run_gate(names=None, *, media_dir: Path = MEDIA_DIR, progress=print) -> dict:
    """Build and run the tasks (all, or ``names``); returns {"date", "summary", "runs"}."""
    media = make_media(media_dir)
    chosen = list(names or TASKS)
    unknown = [name for name in chosen if name not in TASKS]
    if unknown:
        raise ValueError(f"Unknown golden task(s): {', '.join(unknown)}. Known: {', '.join(TASKS)}.")
    runs = []
    with tempfile.TemporaryDirectory(prefix="cutroom-critic-gate-") as folder:
        for name in chosen:
            task = TASKS[name](media)
            # Each task starts with empty vision caches (its own data folder): the time is a first look's.
            run = run_task(task, Path(folder) / name / "data", Path(folder) / name / "rules")
            runs.append(run)
            progress(f"{name}: {sum(d['found'] for d in run['defects'])}/{len(run['defects'])} found, "
                     f"{sum(d['fixed'] for d in run['defects'])} fixed, {run['seconds']} s, rounds {run['rounds']} + "
                     f"own {run['own_rounds']}, {run['outcome']}" + (f" OVER: {run['over_budget']}"
                                                                     if run["over_budget"] else ""))
    return {"date": time.strftime("%Y-%m-%d %H:%M"), "gate_rule": "found >= 90 %, fixed >= 90 %, no run over budget",
            "summary": summarize(runs), "runs": runs}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tasks", default="", help="Comma-separated task names (default: all ten).")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--media", default=str(MEDIA_DIR))
    options = parser.parse_args(argv)
    names = [name.strip() for name in options.tasks.split(",") if name.strip()] or None
    result = run_gate(names, media_dir=Path(options.media))
    Path(options.out).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    summary = result["summary"]
    print(f"Gate: {summary['found']}/{summary['defects']} found ({summary['found_share']:.0%}), {summary['fixed']} "
          f"fixed ({summary['fixed_share']:.0%}), budget {'kept' if summary['gate']['budget'] else 'NOT kept'}, "
          f"{summary['seconds']} s: {'PASSED' if summary['gate']['passed'] else 'FAILED'}")
    return 0 if summary["gate"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
