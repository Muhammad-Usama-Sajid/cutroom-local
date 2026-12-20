"""Golden projects made from the licensed golden media (decisions S01, Q13, X12 and 28 in docs/DECISIONS.md).

    python golden_projects.py real [--folder F] [--rebuild] [NAME ...]

Each project is built by code from the files in test_media/golden (git ignores that folder). Before a project is
built, every file it uses is checked against its SHA-256 in tests/golden_media.json. A missing or changed file means
that project is skipped, with the reason; nothing is made up in its place. The projects are short (5-7 s) and are
saved in the golden folder (outside the repository, next to the synthetic set): projects/real-<name>.cutroom plus
projects/real-<name>.golden.json, the record of the files it uses (path, SHA-256, licence, credit line). The
golden check (golden_projects.check) reads that record and checks the files again before each render, so a changed
file can never be compared with a render approved from the old one. The first render is approved only by the
explicit approve command (rule 28).

The owner's rules are checked when a project is built and again at every check:
  - no ordinary music in an Islamic project (the music/ folder is generic music: docs/GOLDEN_MEDIA.md rule 3);
  - Quran recitation only in an Islamic project, and every recitation file's whole length is a protected source
    range, so no automatic cut can take part of it (decisions R15, X3, 27);
  - no verse captions: the app has no verified verse text for these files yet (X3), so none are made.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
import sys
import time
from typing import Callable

REPO = Path(__file__).resolve().parent
MANIFEST = REPO / "tests" / "golden_media.json"
PREFIX = "real-"
RECORD_SUFFIX = ".golden.json"
MUSIC_RESTRICTION = "generic-music-not-for-islamic-videos"
RECITATION_RESTRICTION = "quran-recitation"
DIALOGUE_CATEGORIES = ("talking_head", "conversation", "urdu_hindi")


class SkipProject(Exception):
    """The project cannot be built honestly (a file is missing or changed, or a rule would be broken)."""


# ----------------------------------------------------------------------------- the manifest and the files
def load_manifest(path: Path = MANIFEST) -> dict[str, dict]:
    """The manifest's files by id."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in data["files"]}


class Hasher:
    """SHA-256 of files, each file read once per run (a check reads the same b-roll for several projects)."""

    def __init__(self):
        self._known: dict[tuple[str, int, int], str] = {}

    def __call__(self, path: Path) -> str:
        from checksums import file_sha256
        stat = path.stat()
        key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
        if key not in self._known:
            self._known[key] = file_sha256(path)
        return self._known[key]


def file_problem(path: Path, sha256: str, label: str, hasher: Hasher, size: int | None = None) -> str | None:
    """Why ``path`` is not the recorded file (missing, other size, other SHA-256), or None when it is."""
    if not path.is_file():
        return f"{label} is missing ({path})."
    if size is not None and path.stat().st_size != size:
        return (f"{label} has changed: it is {path.stat().st_size} bytes, the record says {size} ({path}). "
                "A changed file is never used in place of the recorded one.")
    if hasher(path) != sha256:
        return (f"{label} has changed: its SHA-256 differs from the record ({path}). A changed file is never "
                "used in place of the recorded one.")
    return None


def media_problems(ids, manifest: dict[str, dict], root: Path, hasher: Hasher, sidecars=()) -> list[str]:
    """Every reason the files ``ids`` (and the caption files of ``sidecars``) cannot be used."""
    problems = []
    for media_id in ids:
        entry = manifest.get(media_id)
        if entry is None:
            problems.append(f"{media_id} is not in the golden media manifest.")
            continue
        problem = file_problem(root / entry["path"], entry["sha256"], f"{media_id} ({Path(entry['path']).name})",
                               hasher, entry.get("bytes"))
        if problem:
            problems.append(problem)
        if media_id in sidecars:
            if not entry.get("sidecars"):
                problems.append(f"{media_id} has no caption file in the manifest.")
            for side in entry.get("sidecars", [])[:1]:
                problem = file_problem(root / side["path"], side["sha256"], f"The caption file of {media_id}",
                                       hasher, side.get("bytes"))
                if problem:
                    problems.append(problem)
    return problems


def rule_problems(islamic: bool, ids, manifest: dict[str, dict]) -> list[str]:
    """The owner's rules on what a project may use: no ordinary music in an Islamic project; recitation only in
    an Islamic project (where there is no music under it)."""
    problems = []
    for media_id in ids:
        entry = manifest.get(media_id) or {}
        restrictions = entry.get("restrictions", [])
        if islamic and (entry.get("category") == "music" or MUSIC_RESTRICTION in restrictions):
            problems.append(f"{media_id} is ordinary music: the owner's rule is no ordinary music in Islamic videos.")
        if not islamic and RECITATION_RESTRICTION in restrictions:
            problems.append(f"{media_id} is Quran recitation: it belongs only in an Islamic project, never with "
                            "ordinary music.")
    return problems


def project_rule_problems(project, record: dict, manifest: dict[str, dict] | None = None,
                          root: Path | None = None) -> list[str]:
    """The same rules checked on a built (or edited) project and its record: an Islamic project has no music
    (no file from music/, no sound marked as music), and every clip of a recitation file lies inside a protected
    source range of that file. A file added later is known from the manifest (``manifest`` with its ``root``)."""
    by_path = {_key(root / entry["path"]): entry for entry in (manifest or {}).values()} if root else {}
    by_path.update({_key(item["path"]): item for item in record.get("media", [])})
    problems = []
    for source in project.sources:
        if not source.path:
            continue
        item = by_path.get(_key(source.path), {})
        if record.get("islamic") and (item.get("category") == "music" or MUSIC_RESTRICTION in item.get(
                "restrictions", []) or getattr(source, "sound_type", "") == "music"):
            problems.append(f"{source.name} is music in an Islamic project: the owner's rule is no ordinary music "
                            "in Islamic videos.")
        if RECITATION_RESTRICTION in item.get("restrictions", []):
            if not record.get("islamic"):
                problems.append(f"{source.name} is Quran recitation in a project that is not marked Islamic.")
            for clip in project.clips:
                if clip.source_id != source.id or clip.is_group:
                    continue
                if not any(start <= clip.in_ms and clip.out_ms <= end for start, end in source.protected_ranges):
                    problems.append(f"The recitation clip of {source.name} at {clip.start_ms / 1000:g} s is not "
                                    "inside a protected range: an automatic cut could take part of it.")
    return problems


def _key(path) -> str:
    return str(Path(path).resolve(strict=False)).lower()


_CUE_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})")


def read_cues(text: str) -> list[tuple[int, int, str]]:
    """(start_ms, end_ms, text) from a published SRT or WebVTT file, as NASA writes them: cue settings after the
    times ("A:middle"), empty cues, HTML entities ("&gt;&gt;" before a new speaker) and no-break spaces. Empty
    cues are left out. (The app's own parser, subtitles.parse_sidecar, refuses such files.)"""
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        lines = block.strip("\n").split("\n")
        at = next((index for index, line in enumerate(lines) if "-->" in line), None)
        if at is None:
            continue
        times = _CUE_TIME.findall(lines[at])
        if len(times) < 2:
            continue
        start, end = (((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms) for h, m, s, ms in times[:2])
        words = " ".join(html.unescape(" ".join(lines[at + 1:])).replace(" ", " ").split())
        words = words.lstrip(">").strip()
        if words and end > start:
            cues.append((start, end, words))
    return cues


# ----------------------------------------------------------------------------- building
@dataclass(frozen=True)
class Spec:
    name: str
    title: str
    islamic: bool
    media: tuple[str, ...]
    width: int
    height: int
    fps: int | str
    fill: Callable
    sidecars: tuple[str, ...] = ()
    about: str = ""


class Builder:
    """What a project's fill function uses: the Editor, plus the verified files by manifest id."""

    def __init__(self, editor, spec: Spec, manifest: dict[str, dict], root: Path):
        self.editor, self.spec, self.manifest, self.root = editor, spec, manifest, root
        self._sources: dict[str, str] = {}

    def path(self, media_id: str) -> Path:
        return self.root / self.manifest[media_id]["path"]

    def source(self, media_id: str) -> str:
        """The project's source id for a manifest file (probed once). Its kind of sound comes from the manifest:
        music/ is music, speech folders are dialogue; every recitation file is protected over its whole length."""
        if media_id not in self._sources:
            from media_engine import probe_media
            if media_id not in self.spec.media:
                raise SkipProject(f"The project uses {media_id} but does not list it (it would not be checked).")
            entry = self.manifest[media_id]
            source = probe_media(self.path(media_id))
            source_id = self.editor.add_source(source)
            if source.has_audio:
                if entry.get("category") == "music":
                    self.editor.set_source_sound_type([source_id], "music")
                elif entry.get("category") in DIALOGUE_CATEGORIES or RECITATION_RESTRICTION in entry.get(
                        "restrictions", []):
                    self.editor.set_source_sound_type([source_id], "dialogue")
            if RECITATION_RESTRICTION in entry.get("restrictions", []):
                duration = self.editor.project.source(source_id).duration_ms
                self.editor.set_source_protected_ranges(source_id, [[0, duration]])
            self._sources[media_id] = source_id
        return self._sources[media_id]

    def clip(self, media_id: str, track: str, start_ms: int, in_ms: int, duration_ms: int) -> str:
        source_id = self.source(media_id)
        length = self.editor.project.source(source_id).duration_ms
        if in_ms + duration_ms > length:
            raise SkipProject(f"{media_id} is {length / 1000:g} s long; the project needs it up to "
                              f"{(in_ms + duration_ms) / 1000:g} s.")
        return self.editor.add_clip(source_id, track, start_ms=start_ms, in_ms=in_ms, duration_ms=duration_ms)

    def cues(self, media_id: str, in_ms: int, out_ms: int) -> list[tuple[int, int, str]]:
        """The caption file's cues inside [in_ms, out_ms) of the media, in clip time (0 = in_ms), cut to it."""
        side = self.manifest[media_id]["sidecars"][0]
        found = []
        for start, end, words in read_cues((self.root / side["path"]).read_text(encoding="utf-8-sig")):
            a, b = max(start, in_ms), min(end, out_ms)
            if words and b - a >= 200:
                found.append((a - in_ms, b - in_ms, words))
        return found

    def transcript(self, media_id: str) -> None:
        """Attach the published caption file as the media's transcript (source time)."""
        cues = self.cues(media_id, 0, self.editor.project.source(self.source(media_id)).duration_ms)
        self.editor.set_source_transcript(self.source(media_id), [list(cue) for cue in cues])

    def text(self, words: str, track: str, start_ms: int, duration_ms: int, *, y: float = .78, size: float = .05,
             name: str = "Title", **style) -> str:
        from effects import Graphic
        project = self.editor.project
        width, height = project.width, project.height
        graphic = Graphic(kind="text", text=words, x=width * .06, y=height * y, width=width * .88,
                          height=height * size * 2.4, font_size=max(12, round(height * size)), color="#ffffff",
                          **style)
        return self.editor.add_graphic(graphic, track, start_ms, duration_ms, name=name)


def _talking_head(b: Builder) -> None:
    """T1: one speaker to camera, 6 s at 1080p, NASA's own captions, a light grade."""
    clip = b.clip("T1", "v1", 0, 3000, 6000)
    color = b.editor.add_effect(clip, "color")
    b.editor.update_effect(clip, color, {"exposure": 0.05, "saturation": 1.1})
    b.transcript("T1")
    for start, end, words in b.cues("T1", 3000, 9000):
        b.editor.add_caption(start, words, end - start)


def _conversation(b: Builder) -> None:
    """C1 (an interviewer and a guest, 800x450 at 23.976 fps, with both speakers named in NASA's captions) with
    its sound unlinked to its own track, then the noisy Apollo 13 air-to-ground radio (D4) on a second voice track
    starting under the interview's last second (a J-cut), over a title card. (The podcast C2 cannot be imported
    yet: its MP3 carries cover art that the app reads as a 90 000 fps picture.)"""
    interview = b.clip("C1", "v1", 0, 12000, 5000)
    b.editor.unlink_audio(interview)
    for start, end, words in b.cues("C1", 12000, 17000):
        b.editor.add_caption(start, words, end - start)
    radio = b.clip("D4", "a2", 4000, 30000, 3000)
    b.editor.set_clip_audio(radio, fade_in_ms=300, fade_out_ms=300)
    b.text("Apollo 13 - space to ground, 1970", "v2", 5000, 2000, y=.42, size=.06, alignment="center")


def _quran(b: Builder) -> None:
    """Q5 (live recitation on video, CC0) then Q3 (Al-Zalzalah, CC BY-SA) over mosque b-roll (B2). Both
    recitations are protected over their whole length; no music, no verse captions (no verified text yet)."""
    b.clip("Q5", "v1", 0, 60000, 4000)
    b.clip("B2", "v1", 4000, 1000, 3000)
    recitation = b.clip("Q3", "a1", 4000, 2000, 3000)
    b.editor.set_clip_audio(recitation, fade_in_ms=200, fade_out_ms=400)
    b.text("Recitation by Aaqib Azeez", "v2", 300, 3000, y=.84, size=.045, alignment="center")


def _vertical(b: Builder) -> None:
    """A 1080x1920 Short: the NASA vertical clip V1 with word-pop captions from its own SRT, then the waves (V3)
    with a cross dissolve."""
    first = b.clip("V1", "v1", 0, 0, 5500)
    second = b.clip("V3", "v1", 5500, 2000, 1500)
    b.editor.add_transition(first, second, "cross_dissolve", 500)  # The incoming clip moves up to V2.
    from effects import Graphic
    width, height = b.editor.project.width, b.editor.project.height
    captions = b.editor.add_track("Video")
    for start, end, words in b.cues("V1", 0, 5500):
        b.editor.add_graphic(Graphic(kind="text", text=words, x=width * .08, y=height * .66, width=width * .84,
                                     height=height * .12, font_size=round(height / 32), color="#ffffff",
                                     alignment="center", highlight_color="#ffd400", highlight_animation="pop"),
                             captions, start, end - start, name="Caption")


def _documentary(b: Builder) -> None:
    """T2's interview answer under b-roll (the 4K waterfall B3, then the book B6, with a dissolve), a lower third
    and a credit line."""
    b.clip("T2", "v1", 0, 20000, 6000)
    water = b.clip("B3", "v2", 2000, 3000, 2000)
    book = b.clip("B6", "v2", 4000, 2000, 1000)
    b.editor.add_transition(water, book, "cross_dissolve", 400)
    titles = b.editor.add_track("Video")
    b.text("Bob Behnken - NASA astronaut", titles, 300, 1700, y=.8, size=.05, background="#101010")
    b.text("Credit: NASA / Johnson Space Center. B-roll: Mixkit.", titles, 5000, 1000, y=.88, size=.035)


def _music_ducking(b: Builder) -> None:
    """Sound-heavy, not Islamic: a Hindi story read aloud (H2) on A1, instrumental music (M2) on A2 that ducks
    under A1, with fades, over city b-roll (B4, no sound)."""
    b.clip("B4", "v1", 0, 2000, 6000)
    speech = b.clip("H2", "a1", 1000, 10000, 4500)
    music = b.clip("M2", "a2", 0, 0, 6000)
    b.editor.set_clip_audio(speech, fade_in_ms=50, fade_out_ms=50)
    b.editor.set_clip_audio(music, gain_db=-4.0, fade_in_ms=300, fade_out_ms=800)
    b.editor.set_track_state("a2", duck_under="a1", duck_ratio=8.0)


def _motion(b: Builder) -> None:
    """Motion graphics over an open movie: drifting noise behind the Big Buck Bunny trailer (O1) as a scaled
    picture-in-picture with a keyframed scale, particles, and a typewriter title with a gradient."""
    from effects import Graphic
    width, height = b.editor.project.width, b.editor.project.height
    b.editor.add_graphic(Graphic(kind="noise", x=0, y=0, width=width, height=height, color="#101830",
                                 gradient_color="#3a5a9a", noise_speed=40.0), "v1", 0, 5000, name="Noise")
    movie = b.clip("O1", "v2", 0, 5000, 5000)
    transform = b.editor.add_effect(movie, "transform")
    b.editor.update_effect(movie, transform, {"scale": 0.55})
    b.editor.set_keyframe(movie, transform, "scale", 0, 0.5)
    b.editor.set_keyframe(movie, transform, "scale", 5000, 0.62)
    effects_track = b.editor.add_track("Video")
    b.editor.add_graphic(Graphic(kind="particles", x=0, y=0, width=width, height=height, particle_count=80,
                                 color="#ffffff", gradient_color="#ffd400"), effects_track, 0, 5000, name="Particles")
    titles = b.editor.add_track("Video")
    b.text("Motion graphics", titles, 500, 4500, y=.08, size=.07, gradient_color="#ffd400", reveal_cps=12.0,
           bold=True)


def _difficult(b: Builder) -> None:
    """Hard files cut together on a 1080p 30 fps timeline: 4K at 59.94 fps (D1), the variable-frame-rate lecture
    across its 15-second still (T3), a variable-frame-rate 240p phone clip (D3), 10-bit AV1 (D6), with 12-bit
    ProRes 4444 (D2) above it. D2 is almost wholly transparent (its picture under the alpha is white), so the AV1
    shows through only while the alpha is honoured."""
    at = 0
    for media_id, in_ms, length in (("D1", 30000, 1500), ("T3", 124000, 1500), ("D3", 5000, 1000),
                                     ("D6", 100000, 3000)):
        b.clip(media_id, "v1", at, in_ms, length)
        at += length
    b.clip("D2", "v2", 4000, 4500, 1500)


def _complex(b: Builder) -> None:
    """A busy timeline: Sintel (O2) dissolving into a 1440p 60 fps screen recording at double speed (S1), then a
    laptop close-up at half speed with blended frames (B5) fading in; a vertical clip (V4, 23.976 fps) as a
    picture-in-picture on its own track above; music (M3) with fades under it all; a typewriter title and two
    markers. (The Theora tutorial S2 cannot be imported yet: the app does not take .ogv files.)"""
    editor = b.editor
    first = b.clip("O2", "v1", 0, 10000, 2000)
    second = b.clip("S1", "v1", 2000, 20000, 4000)
    editor.set_clip_speed(second, 2.0)
    third = b.clip("B5", "v1", editor.project.clip(second).end_ms, 3000, 1000)
    editor.set_clip_speed(third, 0.5, "blend")
    editor.add_transition(first, second, "cross_dissolve", 500)  # The incoming clip moves up to V2.
    fade = editor.add_effect(third, "fade")
    editor.update_effect(third, fade, {"in_ms": 300})
    inset = b.clip("V4", editor.add_track("Video"), 1000, 5000, 4000)
    transform = editor.add_effect(inset, "transform")
    editor.update_effect(inset, transform, {"scale": 0.4, "x": editor.project.width * .32,
                                            "y": -editor.project.height * .05})
    music = b.clip("M3", "a1", 0, 0, editor.project.duration_ms)
    editor.set_clip_audio(music, gain_db=-14.0, fade_in_ms=500, fade_out_ms=1000)
    titles = editor.add_track("Video")
    b.text("A complex timeline", titles, 300, 2200, y=.08, size=.06, reveal_cps=20.0)
    editor.add_marker(2000, "Screen recording")
    editor.add_marker(4000, "Slow motion", color="blue")


SPECS: tuple[Spec, ...] = (
    Spec("talking-head-captions", "Talking head with captions", False, ("T1",), 1920, 1080, 30, _talking_head,
         sidecars=("T1",)),
    Spec("conversation-two-tracks", "Conversation on two voice tracks", False, ("C1", "D4"), 1280, 720,
         "24000/1001", _conversation, sidecars=("C1",)),
    Spec("quran-recitation-protected", "Quran recitation with protected ranges", True, ("Q5", "Q3", "B2"),
         1280, 720, 30, _quran),
    Spec("vertical-short", "Vertical Short with word-pop captions", False, ("V1", "V3"), 1080, 1920, 30, _vertical,
         sidecars=("V1",)),
    Spec("documentary-broll-titles", "Documentary with b-roll and titles", False, ("T2", "B3", "B6"), 1280, 720, 30,
         _documentary),
    Spec("music-ducking", "Music ducked under speech (not Islamic)", False, ("B4", "H2", "M2"), 1280, 720, 30,
         _music_ducking),
    Spec("motion-graphics", "Motion graphics over an open movie", False, ("O1",), 1280, 720, 30, _motion),
    Spec("difficult-files", "Difficult files: 4K, variable frame rate, 10 and 12 bit", False,
         ("D1", "T3", "D3", "D6", "D2"), 1920, 1080, 30, _difficult),
    Spec("complex-timeline", "Complex timeline", False, ("O2", "S1", "B5", "V4", "M3"), 1280, 720, 30, _complex),
)


def record_for(spec: Spec, manifest: dict[str, dict], root: Path) -> dict:
    """What the check needs to trust the project later: every file with its SHA-256, licence and credit."""
    media = []
    for media_id in spec.media:
        entry = manifest[media_id]
        media.append({"id": media_id, "path": str((root / entry["path"]).resolve()), "sha256": entry["sha256"],
                      "bytes": entry.get("bytes"), "category": entry.get("category", ""),
                      "restrictions": list(entry.get("restrictions", [])),
                      "licence": entry.get("licence", {}).get("name", ""),
                      "credit": entry.get("attribution", {}).get("text", "")})
        for side in entry.get("sidecars", [])[:1] if media_id in spec.sidecars else []:
            media.append({"id": f"{media_id} captions", "path": str((root / side["path"]).resolve()),
                          "sha256": side["sha256"], "bytes": side.get("bytes"), "category": "captions",
                          "restrictions": [], "licence": entry.get("licence", {}).get("name", ""), "credit": ""})
    return {"schema": 1, "name": PREFIX + spec.name, "title": spec.title, "islamic": spec.islamic,
            "about": (spec.fill.__doc__ or "").strip(), "built": time.strftime("%Y-%m-%d %H:%M:%S"),
            "media": media}


def build_one(spec: Spec, folder: Path, manifest: dict[str, dict], root: Path, hasher: Hasher,
              manifest_path: Path = MANIFEST) -> Path:
    """Build and save one project, or raise SkipProject with the reason (nothing is saved then)."""
    sys.path.insert(0, str(REPO))
    from project import Editor, Project
    from project_store import save_project
    problems = rule_problems(spec.islamic, spec.media, manifest)
    problems += media_problems(spec.media, manifest, root, hasher, spec.sidecars)
    if problems:
        raise SkipProject(" ".join(problems))
    project = Project.new(PREFIX + spec.name)
    editor = Editor(project)
    editor.set_sequence_settings(width=spec.width, height=spec.height, fps=spec.fps)
    try:
        spec.fill(Builder(editor, spec, manifest, root))
    except SkipProject:
        raise
    except Exception as error:  # noqa: BLE001 - a file the app cannot read is a reason, not a crash
        raise SkipProject(f"The project could not be built: {type(error).__name__}: {error}") from error
    record = record_for(spec, manifest, root)
    record.update(manifest=str(Path(manifest_path).resolve()), root=str(Path(root).resolve()))
    problems = project_rule_problems(editor.project, record, manifest, root)
    if problems:
        raise SkipProject(" ".join(problems))
    out = folder / "projects"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{PREFIX}{spec.name}.cutroom"
    save_project(editor.project, path)
    record["duration_ms"] = editor.project.duration_ms
    (out / f"{PREFIX}{spec.name}{RECORD_SUFFIX}").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return path


def build(folder: Path, *, manifest_path: Path = MANIFEST, root: Path = REPO, names: list[str] | None = None,
          rebuild: bool = False, specs: tuple[Spec, ...] = SPECS) -> dict:
    """Build the golden projects from the golden media. An existing project is kept unless ``rebuild`` (a rebuilt
    project is compared with its approved render like any change). Returns {"built", "kept", "skipped"}; skipped
    maps a project's name to the reason."""
    from golden_projects import _qt_application
    _qt_application()
    manifest = load_manifest(manifest_path)
    hasher = Hasher()
    result = {"built": [], "kept": [], "skipped": {}}
    for spec in specs:
        name = PREFIX + spec.name
        if names and name not in names and spec.name not in names:
            continue
        path = folder / "projects" / f"{name}.cutroom"
        if path.exists() and not rebuild:
            result["kept"].append(name)
            continue
        try:
            build_one(spec, folder, manifest, root, hasher, manifest_path)
            result["built"].append(name)
        except SkipProject as reason:
            result["skipped"][name] = str(reason)
    return result


# ----------------------------------------------------------------------------- the check's side
def record_path(project_path: Path) -> Path:
    return project_path.with_name(project_path.stem + RECORD_SUFFIX)


def before_render(project_path: Path, hasher: Hasher | None = None) -> list[str]:
    """Why a recorded project must not be rendered now (its files are missing or changed), or [] (also for a
    project without a record, such as the synthetic set)."""
    record_file = record_path(project_path)
    if not record_file.exists():
        return []
    record = json.loads(record_file.read_text(encoding="utf-8"))
    hasher = hasher or Hasher()
    problems = []
    for item in record.get("media", []):
        problem = file_problem(Path(item["path"]), item["sha256"], f"{item['id']} ({Path(item['path']).name})",
                               hasher, item.get("bytes"))
        if problem:
            problems.append(problem)
    return problems


def after_load(project_path: Path) -> list[str]:
    """The owner's rules on the project as it is now (it may have been edited since it was built)."""
    record_file = record_path(project_path)
    if not record_file.exists():
        return []
    from project_store import load_project
    record = json.loads(record_file.read_text(encoding="utf-8"))
    manifest, root = None, None
    if record.get("manifest") and Path(record["manifest"]).is_file() and record.get("root"):
        manifest, root = load_manifest(Path(record["manifest"])), Path(record["root"])
    return project_rule_problems(load_project(project_path), record, manifest, root)


def summary(result: dict) -> str:
    lines = []
    for label, key in (("Built", "built"), ("Kept (already there; --rebuild makes them again)", "kept")):
        if result[key]:
            lines.append(f"{label}: {', '.join(result[key])}")
    for name, reason in result["skipped"].items():
        lines.append(f"Skipped {name}: {reason}")
    return "\n".join(lines) or "Nothing to build."
