"""Model downloads are pinned (11 November 2026 research, R2 / R5): the whisper.cpp models, the YuNet face model and
the MediaPipe person model come from a fixed revision and must match their published SHA-256. A changed or damaged
file is refused and removed, never used; a good one is kept and not fetched again.
"""

import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import media_engine as engine
import subject_isolation
import tracking
import transcription


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class ModelPinTests(unittest.TestCase):
    def test_the_urls_name_a_fixed_revision_not_a_moving_one(self):
        self.assertIn(transcription.MODEL_REVISION, transcription.MODEL_STORE)
        self.assertNotIn("/main/", transcription.MODEL_STORE)
        self.assertIn(tracking.FACE_MODEL_COMMIT, tracking.FACE_MODEL_URL)
        self.assertNotIn("/latest/", subject_isolation.MODEL_URL)
        for _name, (file_name, _mb, _note) in transcription.MODELS.items():
            size, sha = transcription.MODEL_FILES[file_name]
            self.assertGreater(size, 1_000_000)
            self.assertEqual(len(sha), 64)
        for sha in (tracking.FACE_MODEL_SHA256, subject_isolation.MODEL_SHA256):
            self.assertEqual(len(sha), 64)

    def test_draft_and_accurate_modes_name_pinned_models(self):
        """Owner's decision R04: Draft uses a small fast model, Accurate a higher-quality one."""
        self.assertEqual(set(transcription.MODES), {"draft", "accurate"})
        for mode, name in transcription.MODES.items():
            self.assertIn(name, transcription.MODELS, mode)
            self.assertIn(transcription.MODELS[name][0], transcription.MODEL_FILES)
        draft, accurate = (transcription.MODEL_FILES[transcription.MODELS[transcription.MODES[mode]][0]][0]
                           for mode in ("draft", "accurate"))
        self.assertLess(draft, accurate, "Accurate is the larger model")
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(transcription.model_for_mode("draft", folder))
            target = transcription.model_dir(folder) / transcription.MODELS["small"][0]
            target.parent.mkdir(parents=True)
            target.write_bytes(b"x" * 2_000_000)  # An incomplete download is not offered.
            self.assertIsNone(transcription.model_for_mode("draft", folder))
            with patch.dict(transcription.MODEL_FILES, {target.name: (2_000_000, "0" * 64)}):
                self.assertEqual(transcription.model_for_mode("draft", folder), target)
            with self.assertRaises(ValueError):
                transcription.model_for_mode("fast", folder)

    def test_the_voice_activity_model_is_never_listed_as_a_speech_model(self):
        with tempfile.TemporaryDirectory() as folder:
            models = transcription.model_dir(folder)
            models.mkdir(parents=True)
            (models / "ggml-base.bin").write_bytes(b"m" * 2_000_000)
            (models / transcription.VAD_FILE).write_bytes(b"v" * 2_000_000)
            self.assertEqual([path.name for path in transcription.available_models(folder)], ["ggml-base.bin"])

    def test_the_whisper_test_model_matches_its_pin(self):
        model = Path(__file__).resolve().parents[1] / "test_media" / "models" / "ggml-base.bin"
        if not model.is_file():
            self.skipTest("test_media/models/ggml-base.bin is not on this PC")
        size, sha = transcription.MODEL_FILES["ggml-base.bin"]
        self.assertEqual(model.stat().st_size, size)
        self.assertEqual(hashlib.sha256(model.read_bytes()).hexdigest(), sha)

    def test_a_whisper_model_with_the_wrong_checksum_is_refused(self):
        good, bad = b"g" * 1_200_000, b"b" * 1_200_000
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(transcription.MODEL_FILES,
                           {"ggml-tiny.bin": (len(good), hashlib.sha256(good).hexdigest())}):
            with patch("urllib.request.urlopen", return_value=FakeResponse(bad)):
                with self.assertRaisesRegex(engine.MediaError, "checksum"):
                    transcription.download_model("tiny", folder)
            self.assertEqual([path.name for path in transcription.model_dir(folder).iterdir()], [],
                             "Nothing is left behind")
            with patch("urllib.request.urlopen", return_value=FakeResponse(good)):
                path = transcription.download_model("tiny", folder)
            self.assertEqual(path.read_bytes(), good)
            with patch("urllib.request.urlopen", side_effect=AssertionError("already there")):
                self.assertEqual(transcription.download_model("tiny", folder), path)

    def test_a_person_model_with_the_wrong_checksum_is_refused(self):
        good, bad = b"p" * 200_000, b"q" * 200_000
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(subject_isolation, "MODEL_SHA256", hashlib.sha256(good).hexdigest()):
            with patch("urllib.request.urlopen", return_value=FakeResponse(bad)):
                with self.assertRaisesRegex(engine.MediaError, "checksum"):
                    subject_isolation.download_model(folder)
            self.assertFalse(subject_isolation.model_path(folder).exists())
            with patch("urllib.request.urlopen", return_value=FakeResponse(good)):
                path = subject_isolation.download_model(folder)
            self.assertEqual(path.read_bytes(), good)
            path.write_bytes(bad)  # A file changed on disk is not trusted: it is fetched again.
            with patch("urllib.request.urlopen", return_value=FakeResponse(good)):
                self.assertEqual(subject_isolation.download_model(folder).read_bytes(), good)


if __name__ == "__main__":
    unittest.main()
