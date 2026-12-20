"""The Video Map (task EYES, 15 Nov 2026): TransNetV2's windows and cuts, the FFmpeg fallback on the CPU, keyframes,
the free-area grid, the pitch track, the moment score (a missing signal re-weighted, 8 s apart, never inside a
protected recitation), the cache by content key, the one-line descriptions from a seeing model, the short text
within its token budget and in chunks for a long talk, the pinned model downloads and the graphics-card list. No
real model and no network: fake ONNX sessions, a fake picture model and a scripted seeing model stand in; every
folder is a temporary one (never the owner's data folder)."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import media_engine
import onnx_runtime
import video_map
import vision


class _Input:
    name = "input"


class FakeTransNet:
    """TransNetV2's interface; a frame whose next frame differs a lot is "the last frame of a shot"."""

    def __init__(self):
        self.runs = 0

    def get_inputs(self):
        return [_Input()]

    def get_providers(self):
        return ["CPUExecutionProvider"]

    def run(self, _names, feed):
        self.runs += 1
        frames = feed["input"][0].astype(np.float32)
        assert frames.shape == (100, 27, 48, 3)
        change = np.abs(frames[1:] - frames[:-1]).mean(axis=(1, 2, 3))
        out = np.zeros((1, 100, 1), np.float32)
        out[0, :-1, 0] = (change > 40).astype(np.float32)
        return [out, out]


class FakeEmotion:
    """HSEmotion's interface: every face smiles."""

    def __init__(self):
        self.faces = 0

    def get_inputs(self):
        return [_Input()]

    def run(self, _names, feed):
        batch = feed["input"]
        assert batch.shape[1:] == (3, 224, 224)
        self.faces += len(batch)
        logits = np.zeros((len(batch), 8), np.float32)
        logits[:, 4] = 5.0
        return [logits]


class FakePictures:
    """semantic_index's embedder: a picture's vector is its mean colour (blue, green, red) padded; a text's vector
    points at "red" when it says red, else "blue"."""
    key, supports_text, floor = "fake-pictures", True, 0.0

    def __init__(self):
        self.pictures = self.texts_asked = 0

    def images(self, paths):
        import cv2
        rows = []
        for path in paths:
            picture = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
            mean = picture.reshape(-1, 3).mean(axis=0) + 1.0
            rows.append(np.concatenate([mean / np.linalg.norm(mean), np.zeros(5)]))
            self.pictures += 1
        return np.asarray(rows, np.float32)

    def texts(self, texts):
        self.texts_asked += len(texts)
        rows = []
        for text in texts:
            vector = np.zeros(8, np.float32)
            vector[2 if "red" in text else 0] = 1.0
            rows.append(vector)
        return np.asarray(rows, np.float32)


class FakeFaces:
    """A face detector that finds one face on the left of every frame (YuNet's row: x, y, w, h, 10 landmarks,
    score)."""

    def __init__(self, _model, size):
        self.size = size

    def detect(self, _frame):
        width, height = self.size
        row = [0.05 * width, 0.2 * height, 0.2 * width, 0.4 * height] + [0.0] * 10 + [0.99]
        return 1, np.asarray([row], np.float32)


class LineSeer:
    """A seeing model that answers one line per tile."""
    id, model, supports_images = "scripted", "eyes-1", True

    def __init__(self):
        self.calls = 0

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self.calls += 1
        count = int(prompt.split(" tiles")[0].split()[-1])
        return {"lines": [f"{number}|coloured card number {number}|0|calm" for number in range(1, count + 1)]}


def _make_video(target: Path) -> Path:
    """9 s: blue 3 s, yellow 3 s, black 3 s (two hard cuts FFmpeg's scene score sees too), 320 x 180 at 25 fps,
    with a tone."""
    ffmpeg, _ = media_engine.discover_tools()
    parts = []
    for colour in ("blue", "yellow", "black"):
        parts += ["-f", "lavfi", "-i", f"color=c={colour}:s=320x180:r=25:d=3"]
    parts += ["-f", "lavfi", "-i", "sine=frequency=180:sample_rate=16000:duration=9"]
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *parts, "-filter_complex",
                    "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-g", "25", "-c:a", "aac", "-shortest", str(target)],
                   check=True, capture_output=True)
    return target


class TransNetTests(unittest.TestCase):
    def test_windows_of_one_hundred_frames_every_fifty_in_any_chunks(self):
        frames = np.zeros((230, 27, 48, 3), np.uint8)
        frames[70:] = 200
        frames[171:] = 30
        session = FakeTransNet()
        whole = video_map.transnet_probabilities([frames], session)
        chunked = video_map.transnet_probabilities([frames[:13], frames[13:150], frames[150:]], FakeTransNet())
        self.assertEqual(len(whole), 230)
        self.assertEqual(whole, chunked, "The decoder's chunk size changes nothing")
        self.assertEqual([index for index, value in enumerate(whole) if value > 0.5], [69, 170])
        self.assertEqual(session.runs, 5, "Windows at -25, 25, 75, 125, 175 (padded) cover 230 frames")
        self.assertEqual(video_map.cuts_from_probabilities(whole, 9200), [2800, 6840],
                         "A one-frame run marks the old shot's last frame: the cut is the next frame")

    def test_a_dissolve_cuts_in_its_middle_and_short_shots_are_dropped(self):
        probabilities = [0.0] * 100
        probabilities[40:50] = [0.9] * 10
        self.assertEqual(video_map.cuts_from_probabilities(probabilities, 4000), [1800])
        self.assertEqual(video_map.clean_cuts([300, 2000, 2300, 3000, 9800], 10_000), [2000, 3000],
                         "Shots under 0.5 s (also the first and the last) are not kept")

    def test_keyframes_one_per_shot_and_one_every_five_seconds(self):
        self.assertEqual(video_map.keyframe_times(0, 4000), [2000])
        self.assertEqual(video_map.keyframe_times(10_000, 22_000), [12_000, 16_000, 20_000])


class PictureAndSoundTests(unittest.TestCase):
    def test_free_areas_leave_out_the_face_the_text_and_busy_edges(self):
        picture = np.full((180, 320, 3), 40, np.uint8)
        full, busy = video_map.free_cells(picture, faces=[(20, 30, 60, 50)], text=[(115, 150, 90, 20)])
        self.assertGreater(full[0], 0.2, "The face's cell")
        self.assertGreater(full[3], 0.2, "The body below the face")
        self.assertGreater(full[7], 0.2, "The text line")
        regions = video_map.free_regions(full, busy)
        self.assertIn("right", regions)
        self.assertNotIn("left", regions)
        self.assertNotIn("bottom", regions)
        stripes = picture.copy()
        stripes[:60, 220:, :] = 0
        stripes[:60:4, 220:, :] = 255
        _full, busy = video_map.free_cells(stripes)
        self.assertTrue(busy[2] and not busy[4], "Fine stripes in the top-right make it busy")
        self.assertNotIn("top-right", video_map.free_regions(_full, busy))

    def test_the_pitch_track_finds_a_voice_and_not_noise(self):
        rate = video_map.AUDIO_RATE
        times = np.arange(rate) / rate
        tone = 0.3 * np.sin(2 * np.pi * 220 * times)
        pitches, voiced = video_map.pitch_track(tone)
        self.assertGreater(sum(voiced) / len(voiced), 0.9)
        self.assertAlmostEqual(float(np.median([p for p, v in zip(pitches, voiced) if v])), 24.0, delta=0.5,
                               msg="220 Hz is two octaves above 55 Hz")
        noise = np.random.default_rng(1).normal(0, 0.3, rate).astype(np.float32)
        self.assertLess(sum(video_map.pitch_track(noise)[1]) / 50, 0.2)

    def test_energy_rises_with_loudness_pitch_and_words(self):
        voice = {"loudness": [-30.0, -30.0, -12.0, -30.0, -60.0], "pitch_range": [2.0, 2.0, 8.0, 2.0, 0.0],
                 "speech": [1.0, 1.0, 1.0, 1.0, 0.0]}
        words = [[2000 + 100 * k, 2080 + 100 * k, "w"] for k in range(8)]
        curve = video_map.energy_curve(voice, words)
        self.assertEqual(max(range(5), key=lambda second: curve[second]), 2)
        self.assertEqual(curve[4], 0.0, "Nobody speaks: no energy")


class MomentTests(unittest.TestCase):
    def test_a_missing_or_flat_signal_is_left_out_and_the_rest_re_weighted(self):
        signals = {"energy": [0.0] * 10 + [1.0] * 4 + [0.0] * 16, "novelty": [0.0] * 30,
                   "instruction": [0.5] * 30}
        windows, used = video_map.moment_scores(30, signals)
        self.assertEqual(used, ["energy"], "Flat signals say nothing")
        best = max(windows, key=lambda item: item[1])
        self.assertEqual((best[0], best[1]), (10, 1.0))

    def test_moments_are_eight_seconds_apart_and_never_inside_a_protected_part(self):
        windows = [(second, 1.0 - abs(second - 20) / 40, {}) for second in range(0, 57)]
        chosen = video_map.pick_moments(windows, [{"start_ms": 18_000, "end_ms": 26_000}], count=4)
        starts = [item[0] for item in chosen]
        self.assertEqual(len(starts), 4)
        self.assertTrue(all(abs(a - b) >= 8000 for a in starts for b in starts if a != b))
        self.assertTrue(all(start + 4000 <= 18_000 or start >= 26_000 for start in starts))

    def test_segments_from_words(self):
        words = [[0, 300, "Patience"], [350, 600, "is"], [650, 900, "light."], [2000, 2300, "Who"],
                 [2350, 2600, "knows?"]]
        self.assertEqual([item["text"] for item in video_map.segments_of((), words)],
                         ["Patience is light.", "Who knows?"])
        cues = [[0, 1200, "At Kennedy Space Center,"], [1300, 2500, "teams prepare."], [2600, 3000, "Next."],
                [9000, 9500, "Late"]]
        self.assertEqual([(item["start_ms"], item["end_ms"], item["text"]) for item in video_map.segments_of(cues)],
                         [(0, 2500, "At Kennedy Space Center, teams prepare."), (2600, 3000, "Next."),
                          (9000, 9500, "Late")], "Subtitle lines are joined into sentences")


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-video-map-"))
        cls.video = _make_video(cls.folder / "cards.mp4")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def _models(self, gpu=True):
        return video_map.Models(shots=FakeTransNet(), shots_gpu=gpu, emotion=FakeEmotion(), embedder=FakePictures())

    def test_the_pass_its_cache_and_the_map(self):
        work = Path(tempfile.mkdtemp(dir=self.folder))
        store = vision.VisionStore(work / "data", detector_factory=FakeFaces)
        models = self._models()
        cues = [[500, 2500, "Welcome to the colours."], [3200, 5600, "Red is the colour of the rose."],
                [6300, 8700, "Green ends it."]]
        seer = LineSeer()
        forget = mock.patch.dict(video_map._TAG_VECTORS, clear=True)  # The tag vectors are filed on disk too.
        forget.start()
        self.addCleanup(forget.stop)
        vmap = video_map.build(self.video, store=store, models=models, provider=seer, instruction="something red",
                               cues=cues, protected=[[7000, 8800]], key_sentences=["S2"],
                               cache_dir=work / "cache")
        self.assertEqual(vmap["shot_method"], "transnet")
        self.assertEqual([shot["id"] for shot in vmap["shots"]], ["H1", "H2", "H3"])
        self.assertEqual([round(shot["start_ms"], -2) for shot in vmap["shots"]], [0, 3000, 6000])
        self.assertEqual(vmap["shots"][0]["faces"], 1)
        self.assertEqual(vmap["shots"][0]["expression"], "smiling")
        self.assertEqual(vmap["shots"][0]["face_at"], "left")
        self.assertIn("right", vmap["shots"][0]["free"])
        self.assertEqual(vmap["shots"][1]["description"], "coloured card number 2")
        self.assertEqual(seer.calls, 1, "Three shots, one sheet")
        self.assertTrue(vmap["shots"][2]["protected"])
        self.assertEqual([segment["id"] for segment in vmap["segments"]], ["S1", "S2", "S3"])
        self.assertTrue(vmap["segments"][1]["key"])
        self.assertTrue(vmap["moments"])
        self.assertEqual(vmap["moments"][0]["shots"][:1], ["H2"], "Red, the key sentence: the best moment")
        for moment in vmap["moments"]:
            self.assertTrue(moment["end_ms"] <= 7000 or moment["start_ms"] >= 8800, "Never inside the recitation")
        for name in ("shots", "keyframes", "faces", "pictures", "text", "free", "seeing", "moments", "total"):
            self.assertIn(name, vmap["timings"])
        text = video_map.text_view(vmap)
        self.assertIn("H2 0:03-0:06", text)
        self.assertIn("PROTECTED", text)
        self.assertIn("M1", text)
        self.assertIn('"Red is the colour of the rose." *', text)
        self.assertLessEqual(video_map.tokens(text), video_map.TEXT_TOKENS)
        # Again: nothing is decoded or run again; another instruction changes only the moments.
        fresh = self._models()
        again = video_map.build(self.video, store=store, models=fresh, provider=LineSeer(), instruction="green",
                                cues=cues, cache_dir=work / "cache")
        self.assertIn("cache", again["timings"])
        self.assertEqual((fresh.shots.runs, fresh.emotion.faces, fresh.embedder.pictures), (0, 0, 0))
        self.assertEqual([shot["start_ms"] for shot in again["shots"]], [shot["start_ms"] for shot in vmap["shots"]])
        self.assertEqual(again["shots"][1]["description"], "coloured card number 2", "Kept by the store")
        self.assertEqual(sorted(path.suffix for path in (work / "cache").iterdir()), [".json", ".npy"])

    def test_the_small_models_leave_the_card_to_a_seeing_model_on_this_pc(self):
        work = Path(tempfile.mkdtemp(dir=self.folder))
        store = vision.VisionStore(work / "data", detector_factory=FakeFaces)

        class CardEmotion(FakeEmotion):
            def get_providers(self):
                return ["DmlExecutionProvider", "CPUExecutionProvider"]

        class Ollama(LineSeer):
            id, endpoint = "ollama", ""

        pictures = FakePictures()
        pictures.vision = CardEmotion()
        models = video_map.Models(shots=FakeTransNet(), shots_gpu=True, emotion=CardEmotion(), embedder=pictures,
                                  data_dir=work / "no-models")
        names = models.names()
        vmap = video_map.build(self.video, store=store, models=models, provider=Ollama(), instruction="red",
                               cache_dir=work / "cache")
        self.assertTrue(vmap["timings"].get("card_released"))
        self.assertEqual((models.shots, models.emotion, pictures.vision), (None, None, None))
        self.assertIs(models.embedder, pictures, "The text half stays for the instruction")
        self.assertEqual(models.names(), names, "The same cache key after the release")
        again = video_map.build(self.video, store=store, models=models, provider=Ollama(), cache_dir=work / "cache")
        self.assertIn("cache", again["timings"])
        self.assertEqual(len(again["shots"]), 3)
        cpu = self._models(gpu=False)
        video_map.build(self.video, store=store, models=cpu, provider=Ollama(), cache_dir=None)
        self.assertIsNotNone(cpu.emotion, "Nothing on the card: nothing to let go of")

    def test_on_the_cpu_ffmpeg_finds_the_shots_and_missing_models_are_named(self):
        work = Path(tempfile.mkdtemp(dir=self.folder))
        store = vision.VisionStore(work / "data", face_model=work / "none.onnx")
        models = self._models(gpu=False)
        vmap = video_map.build(self.video, store=store, models=models, cache_dir=None)
        self.assertEqual(vmap["shot_method"], "ffmpeg")
        self.assertEqual(models.shots.runs, 0, "TransNetV2 is too slow on the CPU")
        self.assertEqual(len(vmap["shots"]), 3)
        self.assertTrue(any("graphics card" in note for note in vmap["notes"]))
        bare = video_map.build(self.video, store=store, models=video_map.Models(), cache_dir=None)
        self.assertEqual(len(bare["shots"]), 3)
        words = " ".join(bare["notes"])
        for missing in ("TransNetV2", "HSEmotion", "SigLIP", "face model", "seeing model"):
            self.assertIn(missing, words)
        self.assertGreater(bare["shots"][1]["novelty"], 0.0, "Novelty by colour without the picture model")


def _synthetic_map(minutes: float, shot_s: int = 7, segment_s: int = 5) -> dict:
    duration = int(minutes * 60_000)
    shots, segments = [], []
    for number, start in enumerate(range(0, duration, shot_s * 1000), 1):
        shots.append({"id": f"H{number}", "start_ms": start, "end_ms": min(duration, start + shot_s * 1000),
                      "faces": 1, "face_size": "medium", "face_at": "centre", "expression": "calm",
                      "text_on_screen": number % 4 == 0, "free": ["top", "right"], "tags": ["mosque", "book"],
                      "description": "man speaking at a desk with books behind", "kind": "talk", "speech": 0.9,
                      "protected": False, "novelty": 0.2})
    for number, start in enumerate(range(0, duration, segment_s * 1000), 1):
        segments.append({"id": f"S{number}", "start_ms": start, "end_ms": start + segment_s * 1000 - 200,
                         "text": "Today we talk about patience and the reward that comes with it in this life",
                         "key": number % 9 == 0, "shot": "", "protected": False})
    moments = [{"id": f"M{n}", "start_ms": n * 13_000, "end_ms": n * 13_000 + 5000, "score": 0.8,
                "why": ["strong voice", "key sentence"], "shots": [f"H{n * 2}"], "segments": [f"S{n * 3}"]}
               for n in range(1, max(4, int(minutes * 4)))]
    return {"media": {"duration_ms": duration, "width": 1080, "height": 1920}, "shot_method": "transnet",
            "shots": shots, "segments": segments, "moments": moments, "energy": [0.5] * (duration // 1000),
            "energy_marks": [(15, "peak"), (44, "low")], "protected": [], "instruction": "make a short"}


class TextTests(unittest.TestCase):
    def test_two_minutes_fit_a_small_model(self):
        text = video_map.text_view(_synthetic_map(2))
        self.assertLessEqual(video_map.tokens(text), video_map.TEXT_TOKENS)
        self.assertGreater(video_map.tokens(text), 300)
        self.assertIn("H18 ", text)
        self.assertIn("MOMENTS", text)

    def test_a_long_talk_comes_in_chunks_that_each_fit(self):
        vmap = _synthetic_map(60)
        chunks = video_map.text_chunks(vmap)
        self.assertGreater(len(chunks), 5)
        self.assertTrue(all(video_map.tokens(chunk) <= video_map.TEXT_TOKENS for chunk in chunks))
        self.assertTrue(all(chunk.startswith("VIDEO 1:00:00") for chunk in chunks), "The header in every chunk")
        shown = {line.split()[0] for chunk in chunks for line in chunk.splitlines() if line.startswith("H")}
        self.assertEqual(shown, {shot["id"] for shot in vmap["shots"]}, "Every shot in some chunk")


class ModelFileTests(unittest.TestCase):
    def test_downloads_need_agreement_and_the_recorded_checksum(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(video_map.AgreementNeeded):
                video_map.download_model(folder, "transnetv2")
            fetched = []

            def fetch(url, target, size, sha256, progress=None, cancel_event=None):
                fetched.append((url, size, sha256))
                Path(target).write_bytes(b"not the model")
            with self.assertRaisesRegex(video_map.VideoMapError, "did not match"):
                video_map.download_model(folder, "hsemotion", agreed=True, fetch=fetch)
            self.assertFalse(video_map.model_path(folder, "hsemotion").exists())
            self.assertIn("520a051c64cd191521e5934655314e769a319684", fetched[0][0], "Pinned to one commit")
            self.assertEqual(video_map.model_status(folder, "transnetv2")[0], None)
            for entry in video_map.MODELS.values():
                self.assertEqual(len(entry["sha256"]), 64)
                self.assertIn(entry["licence"], ("MIT", "Apache-2.0"))

    def test_the_new_models_may_run_on_the_graphics_card(self):
        with mock.patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "gpu"}), \
                mock.patch.object(onnx_runtime, "gpu_provider", return_value="DmlExecutionProvider"):
            for key in ("transnetv2", "hsemotion"):
                self.assertTrue(onnx_runtime.uses_gpu(Path("x") / video_map.MODELS[key]["file"]), key)

    def test_nothing_is_cached_without_a_folder(self):
        self.assertIsNone(video_map.CACHE_DIR, "Tests and the command line keep nothing on disk by default")


if __name__ == "__main__":
    unittest.main()
