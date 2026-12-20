"""Fixture projects and argument resolution for command test examples.

Used by the generated round-trip tests, the random stress tests and (later) the Self-Test button. The "basic"
fixture is a small 1920x1080 project made only through editor commands, with synthetic media records (no files are
read): a 60 s talk video, a music file and a photo; two talk clips on V1 (the second animated: Transform scale keyed
at 0 and 2 s), a music clip on A1, a title on V2, a Basic Color effect on the first clip and a marker at 5 s.
The others build on it or beside it: "vidu", "templates" and "skills" add their own temporary data (rules and
memory, a template library, a skill store), "skill_capture" adds a command journal of a "clean a talk" edit to
"skills", "podcast" is a three-camera, two-microphone conversation with speaker labels, and "quran" adds a verse
caption with a placeholder Kanzul Iman caption (skill example plans name a fixture; command_fixtures.FIXTURES lists
them all).
"""

from __future__ import annotations

import atexit
import base64
from copy import deepcopy
from pathlib import Path
import re
import shutil
import tempfile

FIXTURE_DIR = "C:/cutroom-fixture"


def _source(source_id, name, media_type, duration_ms, video, audio, width=0, height=0, fps=0.0):
    from project import Source
    return Source(source_id, f"{FIXTURE_DIR}/{name}", name, media_type, duration_ms, video, audio, width, height, fps)


def basic():
    """(editor, refs): the basic fixture and its named ids."""
    from effects import Graphic
    from project import Editor, Project
    editor = Editor(Project.new("Fixture"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = editor.add_source(_source("src-talk", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0))
    music = editor.add_source(_source("src-music", "music.mp3", "Audio", 60000, False, True))
    photo = editor.add_source(_source("src-photo", "photo.png", "Image", 5000, True, False, 1280, 720))
    v1a = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
    v1b = editor.add_clip(talk, "v1", start_ms=10000, in_ms=20000, duration_ms=10000)
    a1clip = editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=20000)
    title = editor.add_graphic(Graphic(kind="text", text="Title"), "v2", 0, 5000, name="Title")
    color = editor.add_effect(v1a, "color")
    editor.update_effect(v1a, color, {"exposure": 0.1})
    transform = editor.add_effect(v1b, "transform")
    editor.set_keyframe(v1b, transform, "scale", 0, 1.0)
    editor.set_keyframe(v1b, transform, "scale", 2000, 1.2)
    marker = editor.add_marker(5000, "Chapter 1")
    fresh = Editor(editor.project)  # A clean history: the example starts from here.
    refs = {"talk": talk, "music": music, "photo": photo, "v1a": v1a, "v1b": v1b, "a1clip": a1clip, "title": title,
            "color": color, "transform": transform, "marker": marker, "v1": "v1", "v2": "v2", "a1": "a1", "a2": "a2",
            "sequence": _active_sequence(fresh.project)}
    return fresh, refs


def _active_sequence(project) -> str:
    names = getattr(project, "sequence_names", None)
    if callable(names):
        names = names()
    if names:
        return list(names)[0]
    return getattr(project, "active_sequence", "") or project.name


def vidu():
    """(editor, refs): the basic fixture with its OWN temporary Vidu data (rules, memory, corrections that make one
    suggestion), so rule and memory examples never touch the owner's data (vidu_commands.fixture_data)."""
    from vidu_commands import fixture_data
    editor, refs = basic()
    editor.vidu = fixture_data()
    return editor, refs


_TEMPLATE_DIRS: list[Path] = []
# A 1x1 PNG: the fixture's stand-in preview, so saving the examples needs no renderer (no FFmpeg, no Qt app).
_TINY_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def _cleanup_template_dirs() -> None:
    for folder in _TEMPLATE_DIRS:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(_cleanup_template_dirs)


def fixture_template_store():
    """A temporary template library (template_format.TemplateStore) holding the two example templates."""
    from template_format import EXAMPLES, TemplateStore
    folder = Path(tempfile.mkdtemp(prefix="cutroom-templates-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    preview = folder / "preview.png"
    preview.write_bytes(_TINY_PNG)
    store = TemplateStore(folder / "templates")
    for example in EXAMPLES:
        store.save(deepcopy(example), preview=preview)
    return store


def templates():
    """(editor, refs): the basic fixture with its OWN temporary template library holding the two example templates
    (template_format.EXAMPLES: "@template" the lower third, "@steps_template" the numbered steps), so the template
    examples never touch the owner's library."""
    from template_format import EXAMPLES
    editor, refs = basic()
    editor.template_store = fixture_template_store()
    refs["template"], refs["steps_template"] = EXAMPLES[0]["id"], EXAMPLES[1]["id"]
    return editor, refs


FIXTURE_SKILLS = (
    ({"id": "fixture-tight-cuts", "name": "Tight cuts (fixture)", "description": "Cut every pause longer than a "
      "second in one step.", "goals": ["clean_talk"], "languages": [], "version": "1.0", "cutroom_versions": ">=0.1",
      "requires": ["timeline.extract_many"], "use_when": "A test example needs a skill that is on.",
      "author": "Cutroom tests"},
     "## When to use\nA talk with long pauses.\n\n## Instructions\nRemove the pauses with one timeline.extract_many "
     "step.\n\n## Do\n- Keep 150 ms of room around speech.\n\n## Don't\n- Don't cut inside a word.", True),
    ({"id": "fixture-gentle-pace", "name": "Gentle pace (fixture)", "description": "Leave the speaker's pauses "
      "alone; fade at cuts.", "goals": ["clean_talk", "polish"], "languages": ["en"], "version": "1.0",
      "cutroom_versions": ">=0.1", "requires": [], "use_when": "A test example needs a skill that is off.",
      "author": "Cutroom tests"},
     "## When to use\nA calm talk.\n\n## Instructions\nCut only false starts.\n\n## Do\n- Fade the sound at every "
     "cut.\n\n## Don't\n- Don't remove a pause after a question.", False),
)


def fixture_skill_store():
    """A temporary skill store (skills.SkillStore) with the two fixture skills installed: "fixture-tight-cuts" on and
    "fixture-gentle-pace" off."""
    from skills import SkillStore, write_skill
    folder = Path(tempfile.mkdtemp(prefix="cutroom-skills-fixture-"))
    _TEMPLATE_DIRS.append(folder)  # Removed at exit with the template fixtures.
    store = SkillStore(folder / "data")
    for manifest, text, on in FIXTURE_SKILLS:
        store.install(write_skill(folder / "source" / manifest["id"], manifest, text), enable=on)
    return store


def skills():
    """(editor, refs): the basic fixture with its OWN temporary skill store ("@skill" is on, "@skill_off" is off), so
    the skill.* examples never touch the owner's skills."""
    editor, refs = basic()
    editor.skill_store = fixture_skill_store()
    refs["skill"], refs["skill_off"] = FIXTURE_SKILLS[0][0]["id"], FIXTURE_SKILLS[1][0]["id"]
    return editor, refs


PODCAST_CUES = {
    "host": [[0, 7500, "Host: Welcome back. Today my guest has come all the way from Lahore."],
             [20500, 26000, "Host: What changed when you started filming every day?"],
             [41000, 42500, "Host: Really?"],
             [52000, 58000, "Host: Thank you for coming. That is all for today."]],
    "guest": [[8000, 20000, "Guest: Thank you. I started in a small room with one camera and a borrowed microphone."],
              [26500, 40500, "Guest: Everything. I learned to plan the story first and to cut every pause that did "
                             "not help it."],
              [43000, 51500, "Guest: Yes. People stay when the story keeps moving."]],
}


def podcast():
    """(editor, refs): a 60 s two-person podcast filmed with three synced cameras and two microphones, made only
    through editor commands with synthetic media records: the host's camera on V1 ("@host_track"), the guest's on V2
    ("@guest_track"), a wide shot on a third video track ("@wide_track"; it is on top, so it shows until the first
    angle cut), the host's microphone on A1 and the guest's on A2 ("@host_audio", "@guest_audio" are their clips),
    and transcripts with speaker labels ("Host: ...", "Guest: ...") on the microphones."""
    from project import Editor, Project
    editor = Editor(Project.new("Podcast fixture"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    sources = {name: editor.add_source(_source(f"src-{name}", f"{name}.mp4", "Video", 60000, True, False, 1920,
                                               1080, 30.0)) for name in ("cam-host", "cam-guest", "cam-wide")}
    sources.update({name: editor.add_source(_source(f"src-{name}", f"{name}.wav", "Audio", 60000, False, True))
                    for name in ("mic-host", "mic-guest")})
    wide_track = editor.add_track("Video")
    clips = {"host_clip": editor.add_clip(sources["cam-host"], "v1", start_ms=0, in_ms=0, duration_ms=60000),
             "guest_clip": editor.add_clip(sources["cam-guest"], "v2", start_ms=0, in_ms=0, duration_ms=60000),
             "wide_clip": editor.add_clip(sources["cam-wide"], wide_track, start_ms=0, in_ms=0, duration_ms=60000),
             "host_audio": editor.add_clip(sources["mic-host"], "a1", start_ms=0, in_ms=0, duration_ms=60000),
             "guest_audio": editor.add_clip(sources["mic-guest"], "a2", start_ms=0, in_ms=0, duration_ms=60000)}
    editor.set_source_transcript(sources["mic-host"], PODCAST_CUES["host"])
    editor.set_source_transcript(sources["mic-guest"], PODCAST_CUES["guest"])
    fresh = Editor(editor.project)  # A clean history: the example starts from here.
    refs = {**clips, "host_track": "v1", "guest_track": "v2", "wide_track": wide_track, "v1": "v1", "v2": "v2",
            "a1": "a1", "a2": "a2", "host_mic": sources["mic-host"], "guest_mic": sources["mic-guest"],
            "sequence": _active_sequence(fresh.project)}
    return fresh, refs


def fixture_package_file() -> str:
    """Cutroom's starter effect package (effect_packages.EXAMPLE_PACKAGE: a blur and a transform whose opacity pulses,
    with a named control "Strength") written as a .cutroomfx file in a temporary folder (removed at exit)."""
    import json
    from effect_packages import EXAMPLE_PACKAGE
    folder = Path(tempfile.mkdtemp(prefix="cutroom-package-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    path = folder / "starter.cutroomfx"
    path.write_text(json.dumps(EXAMPLE_PACKAGE), encoding="utf-8")
    return str(path)


def packages():
    """(editor, refs): the basic fixture with its OWN temporary effect package library holding Cutroom's starter
    package ("@fx_package" is its effect, as every new library has it), so the examples never touch the owner's
    library."""
    from effect_packages import EXAMPLE_PACKAGE, PackageStore
    editor, refs = basic()
    folder = Path(tempfile.mkdtemp(prefix="cutroom-packages-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    editor.effect_package_store = PackageStore(folder / "packages")  # Holds the built-in starter package.
    refs["fx_package"] = f"{EXAMPLE_PACKAGE['id']}/{EXAMPLE_PACKAGE['effects'][0]['id']}"
    return editor, refs


def clean_talk_edit(refs) -> list:
    """A "clean a talk" edit as the command journal holds it (skill_capture.write_journal's commands): three pauses
    removed in one step, a filler cut, a speed change undone, then the music lowered and faded out."""
    return [("timeline.extract_many", {"ranges": [[2000, 2900], [5000, 6200], [8000, 8800]]}),
            ("timeline.extract", {"start_ms": 12000, "end_ms": 12400}),
            ("clip.speed", {"clip_id": refs["v1b"], "speed": 1.2}),
            ("history.undo", {}),
            ("audio.clip", {"clip_id": refs["a1clip"], "gain_db": -12.0, "fade_out_ms": 1000})]


def skill_capture():
    """(editor, refs): the skills fixture with a command journal of a "clean a talk" edit (clean_talk_edit) for its
    project in the temporary store's data folder, so skill.capture has an edit to draft from."""
    from skill_capture import journal_path, write_journal
    editor, refs = skills()
    write_journal(journal_path(editor.skill_store.data_dir, editor.project.id), editor.project,
                  clean_talk_edit(refs))
    return editor, refs


def generate():
    """(editor, refs): the basic fixture with its OWN Generator (generate.py) on a temporary data folder: a Gemini
    key held in memory (never the owner's), the video set to Paid with a $1.00 budget, and generate.FakeService in
    place of Gemini - so media.generate's example sends nothing and costs nothing."""
    from generate import fixture_generator
    editor, refs = basic()
    folder = Path(tempfile.mkdtemp(prefix="cutroom-generate-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    editor.generator = fixture_generator(folder, editor.project.id)
    return editor, refs


class FixtureKanzulIman:
    """Stands in for the owner's Kanzul Iman file (quran_text.KanzulIman) in command examples: a PLACEHOLDER line per
    verse ("test line ... first second ..." in Urdu words) - never a translation of the verse."""

    def line(self, sura: int, verse: int) -> str:
        return f"آزمائشی سطر {sura}:{verse} پہلا دوسرا تیسرا چوتھا"


def quran():
    """(editor, refs): the basic fixture with Al-Fatiha 1:1 as a verse caption on @v1a and its Kanzul Iman caption
    from FixtureKanzulIman (refs["kanzul_caption"]), so quran.keep_words has a line to keep words of."""
    import quran_captions
    from project import Editor
    quran_captions.attach(Editor)
    editor, refs = basic()
    editor.quran_translation = FixtureKanzulIman()
    editor.add_quran_captions(refs["v1a"], [{"sura": 1, "first": 1, "last": 1, "start_ms": 1000, "end_ms": 4000,
                                             "certain": True}])
    refs["kanzul_caption"] = next(clip.id for clip in editor.project.clips if clip.quran_line)
    return Editor(editor.project), refs  # The captions are the starting point, not part of the history.


_ENGINE_FOLDER: list[str] = []


def engines():
    """(editor, refs): the basic fixture with engines.FakeRunner as its motion graphics engine (no Node, no
    browser): its "renders" are small stand-in files in one temporary folder per run (removed at exit), named by
    the request, so two runs of engine.render_layer's example place the same file."""
    import engines as engine_module
    if not (_ENGINE_FOLDER and Path(_ENGINE_FOLDER[0]).is_dir()):
        _ENGINE_FOLDER[:] = [tempfile.mkdtemp(prefix="cutroom-engines-fixture-")]
        _TEMPLATE_DIRS.append(Path(_ENGINE_FOLDER[0]))
    editor, refs = basic()
    editor.engine_runner = engine_module.fixture_runner(_ENGINE_FOLDER[0])
    return editor, refs


def motion_assets():
    """(editor, refs): the basic fixture with its OWN motion asset library (motion_assets.fixture_library): the
    shipped catalog plus two tiny CC0 test assets, an empty cache in a new temporary folder (removed at exit) and
    no network - so the motion.* examples never download and never touch the owner's cache."""
    import motion_assets as library
    from project import Editor
    library.attach(Editor)
    folder = Path(tempfile.mkdtemp(prefix="cutroom-motion-assets-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    editor, refs = basic()
    editor.motion_asset_library = library.fixture_library(folder)
    return editor, refs


def motion_import_file() -> str:
    """A small SVG star the motion.asset_import example imports (written once per run, removed at exit)."""
    import motion_assets as library
    folder = Path(tempfile.mkdtemp(prefix="cutroom-motion-import-"))
    _TEMPLATE_DIRS.append(folder)
    path = folder / "hand-made-star.svg"
    path.write_bytes(library.TEST_FILES["cutroom:test-star"])
    return str(path)


def style_teacher():
    """(editor, refs): the basic fixture with its OWN styles folder (a new temporary folder, removed at exit; its
    Learn store beside it) and no model, so style.teach reads by rules and style.save never touches the owner's
    data. refs["taught_breakdown"] is the breakdown of the reference description style.save's example saves."""
    import style_teacher as teacher
    from project import Editor
    teacher.attach(Editor)
    folder = Path(tempfile.mkdtemp(prefix="cutroom-style-teacher-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    editor, refs = basic()
    editor.style_teacher_folder = folder / "styles"
    refs["taught_breakdown"] = teacher.teach("clean cards on dark teal, bold condensed type with a red script "
                                             "accent, a change every second, text behind the person").to_dict()
    return editor, refs


FIXTURES = {"basic": basic, "vidu": vidu, "templates": templates, "skills": skills, "podcast": podcast,
            "packages": packages, "skill_capture": skill_capture, "generate": generate, "quran": quran,
            "engines": engines, "motion_assets": motion_assets, "style_teacher": style_teacher}


def brand_kit_fixture() -> dict:
    """A resolved Brand Kit (brand_kit.py) with placeholder media under FIXTURE_DIR/brand: a 512x256 logo, 3 s
    intros and 4 s outros in both shapes, Arial captions in off-white with a yellow word highlight."""
    import brand_kit

    def record(name, media_type, duration_ms, width, height):
        video = media_type == "Video"
        return {"file": f"{FIXTURE_DIR}/brand/{name}", "name": name, "media_type": media_type,
                "duration_ms": duration_ms, "width": width, "height": height, "fps": 30.0 if video else 0.0,
                "has_video": True, "has_audio": video}
    kit = brand_kit.new_kit("Fixture Channel")
    kit.update(id="b4a9d0c1e2f3", updated="2026-01-01 00:00:00")
    kit["colors"].update(text="#fafafa", caption_highlight="#ffd400")
    kit["fonts"]["caption"].update(family="Arial", licence="Windows system font")
    kit["logos"]["primary"] = record("logo.png", "Image", 5000, 512, 256)
    kit["intro"] = {"16:9": record("intro.mp4", "Video", 3000, 1920, 1080),
                    "9:16": record("intro-vertical.mp4", "Video", 3000, 1080, 1920)}
    kit["outro"] = {"16:9": record("outro.mp4", "Video", 4000, 1920, 1080),
                    "9:16": record("outro-vertical.mp4", "Video", 4000, 1080, 1920)}
    return brand_kit.validate(kit)


_OTIO_FILE: list[str] = []


def _otio_timeline_file() -> str:
    """A small OTIO timeline (sequence.import_timeline's example): 4 s of the fixture's talk.mp4 with its sound and
    a marker. Written once per run into a temporary folder, so two runs of the example read the same path."""
    if _OTIO_FILE:
        return _OTIO_FILE[0]
    import json

    def time(value):
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": 30.0, "value": value}

    def span(start, duration):
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(start), "duration": time(duration)}

    def clip():
        return {"OTIO_SCHEMA": "Clip.1", "name": "talk.mp4", "source_range": span(30, 120), "effects": [],
                "markers": [], "enabled": True, "media_reference": {
                    "OTIO_SCHEMA": "ExternalReference.1", "target_url": "file:///C:/cutroom-fixture/talk.mp4",
                    "available_range": span(0, 1800)}}
    timeline = {"OTIO_SCHEMA": "Timeline.1", "name": "Interview cut", "global_start_time": time(0), "tracks": {
        "OTIO_SCHEMA": "Stack.1", "name": "tracks", "markers": [
            {"OTIO_SCHEMA": "Marker.2", "name": "Start", "color": "GREEN", "marked_range": span(0, 0)}],
        "children": [{"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "children": [clip()]},
                     {"OTIO_SCHEMA": "Track.1", "name": "A1", "kind": "Audio", "children": [clip()]}]}}
    folder = Path(tempfile.mkdtemp(prefix="cutroom-otio-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    path = folder / "Interview cut.otio"
    path.write_text(json.dumps(timeline), encoding="utf-8")
    _OTIO_FILE.append(str(path))
    return str(path)


_VOICE_TAKE: list[str] = []


def voice_take_file() -> str:
    """A recorded voice-over take as Record Voice-over writes it (voice_record.TakeWriter: 16-bit mono WAV at 48 kHz),
    1.5 s of a quiet 220 Hz tone, for audio.place_recorded_voice's example (tests have no microphone). Written once
    per run into a temporary folder (removed at exit), so two runs of the example place the same file."""
    if _VOICE_TAKE and Path(_VOICE_TAKE[0]).is_file():
        return _VOICE_TAKE[0]
    _VOICE_TAKE.clear()
    from array import array
    import math
    import sys
    from voice_record import TakeWriter
    folder = Path(tempfile.mkdtemp(prefix="cutroom-voice-take-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    samples = array("h", (int(2000 * math.sin(2 * math.pi * 220 * index / 48000)) for index in range(72000)))
    if sys.byteorder != "little":
        samples.byteswap()
    writer = TakeWriter(folder / "Voice-over take 2026-11-14 10-00-00.wav", 48000, 1)
    writer.write(samples.tobytes())
    _VOICE_TAKE.append(str(writer.finish()))
    return _VOICE_TAKE[0]


_CUTOUT_PNG: list[str] = []


def cutout_png() -> str:
    """A small person-like cut-out (a head and shoulders on a transparent background) for layout.cutout_sticker's
    example; written once per run into a temporary folder removed at exit."""
    if _CUTOUT_PNG and Path(_CUTOUT_PNG[0]).is_file():
        return _CUTOUT_PNG[0]
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    folder = Path(tempfile.mkdtemp(prefix="cutroom-cutout-fixture-"))
    _TEMPLATE_DIRS.append(folder)
    image = QImage(240, 300, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    # A stand-in photo of a person (skin-brown head, blue shirt), not interface paint: plain RGB, no theme tokens.
    painter.setBrush(QColor(122, 90, 72))
    painter.drawEllipse(80, 30, 80, 100)
    painter.setBrush(QColor(44, 74, 110))
    painter.drawRoundedRect(30, 140, 180, 160, 60, 60)
    painter.end()
    path = folder / "speaker-cutout.png"
    image.save(str(path))
    _CUTOUT_PNG[:] = [str(path)]
    return str(path)


def _factory(name: str, editor, refs, results):
    from effects import Graphic
    from project import new_id
    import motion_templates
    project = editor.project
    if name == "new_source_video":
        return _source(new_id(), "broll.mp4", "Video", 8000, True, True, 1920, 1080, 30.0)
    if name == "fx_package_file":
        return fixture_package_file()
    if name == "otio_timeline_file":
        return _otio_timeline_file()
    if name == "motion_import_file":
        return motion_import_file()
    if name == "voice_take_file":
        return voice_take_file()
    if name == "talk_moved":
        moved = deepcopy(project.source(refs["talk"]))
        moved.path = f"{FIXTURE_DIR}/moved/talk.mp4"
        return moved
    if name == "still":
        return _source(new_id(), "still.png", "Image", 1000, True, False, 1920, 1080)
    if name in ("rendered_10s", "rendered_12s"):
        duration = 10000 if name == "rendered_10s" else 12000
        return _source(new_id(), f"{name}.mp4", "Video", duration, True, True, 1920, 1080, 30.0)
    if name in ("dereverbed_10s", "room_tone_10s"):  # Rendered sound files (Reduce echo, learnt room tone).
        return _source(new_id(), f"{name}.wav", "Audio", 10000, False, True)
    if name == "graphic":
        return Graphic(kind="text", text="New words", x=100, y=860, width=1200, height=120, font_size=48)
    if name == "checkpoint_project":  # The project as a checkpoint kept it: before its title and its marker.
        from project import clone_data
        earlier = clone_data(project)
        earlier.markers = []
        earlier.clips = [clip for clip in earlier.clips if clip.id != refs["title"]]
        return earlier
    if name == "effects":
        return editor.copy_effects(refs["v1a"])
    if name == "records":
        return editor.copy_clips([refs["v1a"]])
    if name == "cutout_png":  # Request 114: a person cut-out (a PNG with a transparent background) for a sticker.
        return cutout_png()
    if name == "mask_record":
        return {"key": "0" * 24, "in_ms": 0, "duration_ms": 10000, "rate": "30", "width": 256, "height": 144}
    if name == "object_mask_record":  # An object mask of the talk clip @v1a (object_mask.track_object's record).
        return {"key": "0b" * 12, "in_ms": 0, "duration_ms": 10000, "rate": "30", "width": 640, "height": 360}
    if name == "enhanced_10s":  # A sound file Enhance speech rendered (speech_enhance.py; no model needed here).
        return _source(new_id(), "enhanced_10s.wav", "Audio", 10000, False, True)
    if name == "voice_only_10s":  # A sound file Remove Background Music rendered (vocal_separator.py; no model).
        return _source(new_id(), "voice_only_10s.wav", "Audio", 10000, False, True)
    if name == "caption_template":
        return motion_templates.default_caption(project)
    if name == "motion_title":
        return motion_templates.starter_title(project, "Lower Third")
    if name == "transition_template":
        return {"style": "fade_in", "duration_ms": 500, "curve": [0.25, 0.1, 0.25, 1.0], "audio": False}
    if name == "brand_kit":
        return brand_kit_fixture()
    if name == "new_template":  # The lower third example as a new template (no id: the library assigns one).
        from template_format import example_template
        return {**example_template("Lower third"), "id": "", "name": "Lower third (copy)"}
    if name.startswith("composition_of:"):
        return project.clip(resolve(name.split(":", 1)[1], editor, refs, results)).source_id
    if name.startswith("composition_child:"):
        from project import Project
        clip = project.clip(resolve(name.split(":", 1)[1], editor, refs, results))
        child = Project.from_dict(deepcopy(project.source(clip.source_id).graphic.composition))
        child.name = "Edited composition"
        return child
    raise KeyError(f"Unknown fixture reference @{name}")


def resolve(value, editor, refs, results=()):
    """Replace "@name" (fixture id or object) and "$n" (result of setup step n) inside an example's arguments, in
    the keys of a mapping as in its values."""
    if isinstance(value, str):
        step = re.fullmatch(r"\$(\d+)(?:\[(\d+)\])?", value)
        if step:  # "$n" = result of setup step n; "$n[i]" = item i of a list result.
            result = results[int(step.group(1))]
            return result[int(step.group(2))] if step.group(2) is not None else result
        if value.startswith("@"):
            name = value[1:]
            return refs[name] if name in refs else _factory(name, editor, refs, results)
        return value
    if isinstance(value, list):
        return [resolve(item, editor, refs, results) for item in value]
    if isinstance(value, tuple):
        return tuple(resolve(item, editor, refs, results) for item in value)
    if isinstance(value, dict):  # Keys too: {"@v1a": -23.0} maps a clip's id to a value (audio.match_loudness).
        return {resolve(key, editor, refs, results) if isinstance(key, str) else key:
                resolve(item, editor, refs, results) for key, item in value.items()}
    return value


def prepare(spec):
    """(editor, resolved args) for a command's example, with its setup steps already run (outside the history)."""
    import command_layer
    from project import Editor
    example = spec.example
    editor, refs = FIXTURES[example.get("fixture", "basic")]()
    results = []
    for command_id, arguments in example.get("setup", []):
        setup_spec = command_layer.get(command_id)
        results.append(getattr(editor, setup_spec.method)(**resolve(arguments, editor, refs, results)))
    if results:
        data = getattr(editor, "vidu", None)
        store = editor.__dict__.get("template_store")
        skill_store = editor.__dict__.get("skill_store")
        editor = Editor(editor.project)  # The setup is part of the starting point, not of the history.
        if data is not None:
            editor.vidu = data  # The fixture's own Vidu data stays with it (never the owner's).
        if store is not None:
            editor.template_store = store  # The fixture's own template library likewise.
        if skill_store is not None:
            editor.skill_store = skill_store  # And its own skill store.
    return editor, resolve(example.get("args", {}), editor, refs, results)


_ID = re.compile(r"\b[0-9a-f]{8,32}\b")


def normalized(lines) -> list[str]:
    """Change descriptions with generated ids blanked (two runs make different ids, the same changes)."""
    return [_ID.sub("<id>", line) for line in lines]


__all__ = ["basic", "brand_kit_fixture", "clean_talk_edit", "FIXTURES", "fixture_skill_store",
           "fixture_template_store", "FixtureKanzulIman", "podcast", "quran", "resolve", "prepare", "normalized",
           "skill_capture", "skills", "templates"]
