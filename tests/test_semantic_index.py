"""Semantic media index (plan v2 Phase C, step 18; semantic_index.py): one vector per shot cached by the file's
hash, search ranking, the words search without any model, and the picture model's download / use refusals. A FAKE
embedder gives deterministic vectors; no FFmpeg, no network. The recorded checksums are checked against the real
files (and one picture through the real vision graph) only when test_media/models/siglip2-base-224/ holds them."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy

import semantic_index
from project import Editor, Project, Source

CONCEPTS = ("mosque", "river", "mountain", "city", "lake", "garden", "crowd", "desk")


def concept_vector(text: str):
    """"mosque" -> its axis; "0.3 river, 0.95 lake" -> a mix; an unknown word -> a small fixed noise vector."""
    vector = numpy.zeros(len(CONCEPTS) + 8, dtype=numpy.float32)
    for part in str(text).split(","):
        bits = part.split()
        if not bits:
            continue
        weight, word = (float(bits[0]), bits[1]) if len(bits) == 2 else (1.0, bits[0])
        if word in CONCEPTS:
            vector[CONCEPTS.index(word)] += weight
        else:
            noise = numpy.random.RandomState(zlib.crc32(word.encode("utf-8"))).rand(8).astype(numpy.float32)
            vector[len(CONCEPTS):] += 0.2 * noise
    return vector


class FakeEmbedder:
    """Pictures are text files naming what they show; a text query is its concept's axis."""

    key = "fake-embedder"
    floor = 0.5
    supports_text = True

    def __init__(self):
        self.image_calls = 0

    def images(self, paths):
        self.image_calls += 1
        return semantic_index.normalized([concept_vector(Path(path).read_text(encoding="utf-8")) for path in paths])

    def texts(self, texts):
        return semantic_index.normalized([concept_vector(text) for text in texts])


class FakeStore:
    """A VisionStore without FFmpeg: ``plan[path] = (duration_ms, [(cut_ms, label), ...] or "still label")``; a
    frame is a text file holding the label of the shot it falls in."""

    def __init__(self, root):
        self.root = Path(root)
        self.plan = {}
        self.frame_calls = 0

    def add(self, path, duration_ms, shots):
        self.plan[str(Path(path))] = (duration_ms, shots)

    def info(self, path, cancel=None):
        duration, shots = self.plan[str(Path(path))]
        return {"duration_ms": duration, "still": isinstance(shots, str), "video": True}

    def shots(self, path, cancel=None):
        _duration, shots = self.plan[str(Path(path))]
        return [] if isinstance(shots, str) else [cut for cut, _label in shots[1:]]

    def frames(self, path, times, height=360, cancel=None):
        self.frame_calls += 1
        _duration, shots = self.plan[str(Path(path))]
        out = []
        for ms in times:
            label = shots if isinstance(shots, str) else [name for cut, name in shots if cut <= ms][-1]
            target = self.root / "frames" / f"{Path(path).stem}-{ms}.txt"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(label, encoding="utf-8")
            out.append(target)
        return out


def media_file(folder, name, content=b""):
    path = Path(folder) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content or name.encode("utf-8") * 50)
    return path


def visual_source(source_id, path, duration_ms, media_type="Video", bin_path=""):
    source = Source(source_id, str(path), Path(path).name, media_type, duration_ms, True, media_type == "Video",
                    1920, 1080, 30.0 if media_type == "Video" else 0.0)
    source.bin = bin_path
    return source


class Scene:
    """A project with two B-roll videos and a picture, a fake store and a fake embedder."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.store = FakeStore(self.folder)
        self.embedder = FakeEmbedder()
        self.cache = self.folder / "cache"
        self.editor = Editor(Project.new("Scene"))
        a = media_file(self.folder / "media", "walk.mp4")
        b = media_file(self.folder / "media", "hills.mp4")
        c = media_file(self.folder / "media", "photo1.jpg")
        self.store.add(a, 30000, [(0, "city"), (8000, "mosque"), (16000, "river")])
        self.store.add(b, 50000, [(0, "mountain")])            # One 50 s shot: three parts of at most 20 s.
        self.store.add(c, 5000, "garden")
        self.walk = self.editor.add_source(visual_source("src-walk", a, 30000))
        self.hills = self.editor.add_source(visual_source("src-hills", b, 50000))
        self.photo = self.editor.add_source(visual_source("src-photo", c, 5000, "Image"))


class ShotsTests(unittest.TestCase):
    def test_shots_between_cuts_long_ones_in_parts_and_a_still_is_one(self):
        self.assertEqual(semantic_index.shots_of([8000, 16000], 30000),
                         [[0, 8000, 4000], [8000, 16000, 12000], [16000, 30000, 23000]])
        parts = semantic_index.shots_of([], 50000)
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(end - start <= semantic_index.MAX_SHOT_MS for start, end, _key in parts))
        self.assertEqual(semantic_index.shots_of([], 5000, still=True), [[0, 5000, 0]])

    def test_words_fold_case_urdu_variants_and_plurals(self):
        self.assertEqual(semantic_index.words_of("Mosques_at-night"), ["mosque", "at", "night"])
        self.assertEqual(semantic_index.words_of("cityWalk"), ["city", "walk"])
        self.assertEqual(semantic_index.words_of("كتاب"), semantic_index.words_of("کتاب"))  # Arabic / Urdu kaf


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cutroom-semantic-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.scene = Scene(self.folder)

    def test_indexing_caches_by_the_files_hash_and_reuses_it(self):
        path = self.scene.editor.project.source(self.scene.walk).path
        first = semantic_index.index_file(path, embedder=self.scene.embedder, store=self.scene.store,
                                          cache_dir=self.scene.cache)
        self.assertFalse(first["cached"])
        self.assertEqual([shot[:2] for shot in first["shots"]], [[0, 8000], [8000, 16000], [16000, 30000]])
        self.assertEqual(first["vectors"].shape[0], 3)
        self.assertEqual(list(Path(self.scene.cache).rglob("*.npz")).__len__(), 1)
        again = semantic_index.index_file(path, embedder=self.scene.embedder, store=self.scene.store,
                                          cache_dir=self.scene.cache)
        self.assertTrue(again["cached"])
        self.assertEqual(self.scene.embedder.image_calls, 1, "The second look runs no model")
        numpy.testing.assert_allclose(again["vectors"], first["vectors"])
        # A renamed copy has the same content: the same cache. A changed file is indexed again.
        copy = Path(self.folder) / "copy of walk.mp4"
        shutil.copyfile(path, copy)
        self.assertTrue(semantic_index.read_cached(copy, self.scene.embedder.key, self.scene.cache)["cached"])
        changed = media_file(Path(self.folder) / "media", "walk.mp4", b"other content" * 40)
        self.assertIsNone(semantic_index.read_cached(changed, self.scene.embedder.key, self.scene.cache))
        # Another model never reads this model's vectors.
        self.assertIsNone(semantic_index.read_cached(copy, "another-model", self.scene.cache))

    def test_search_ranks_the_right_shot_first(self):
        result = semantic_index.search(self.scene.editor.project, "mosque", embedder=self.scene.embedder,
                                       store=self.scene.store, cache_dir=self.scene.cache, compute=True)
        self.assertEqual(result["method"], "picture")
        best = result["hits"][0]
        self.assertEqual((best["source_id"], best["start_ms"], best["end_ms"]), ("src-walk", 8000, 16000))
        self.assertGreater(best["score"], 0.95)
        self.assertLess(result["hits"][1]["score"], 0.2)
        scores = [hit["score"] for hit in result["hits"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        mountain = semantic_index.search(self.scene.editor.project, "mountain", embedder=self.scene.embedder,
                                         store=self.scene.store, cache_dir=self.scene.cache, top=3)
        self.assertEqual({hit["source_id"] for hit in mountain["hits"]}, {"src-hills"})

    def test_a_search_reads_the_cache_only_and_leaves_new_files_to_the_words_search(self):
        project = self.scene.editor.project
        empty = semantic_index.search(project, "garden", embedder=self.scene.embedder, store=self.scene.store,
                                      cache_dir=self.scene.cache, compute=False)
        self.assertEqual(self.scene.store.frame_calls, 0, "No frame is read during a search")
        self.assertEqual(empty["method"], "words")
        self.assertEqual(empty["note"], semantic_index.PARTLY_NOTE)
        semantic_index.build_index(project, embedder=self.scene.embedder, store=self.scene.store,
                                   cache_dir=self.scene.cache, compute=True)
        found = semantic_index.search(project, "garden", embedder=self.scene.embedder, store=self.scene.store,
                                      cache_dir=self.scene.cache, compute=False)
        self.assertEqual(found["method"], "picture")
        self.assertEqual(found["hits"][0]["source_id"], "src-photo")

    def test_search_by_a_picture(self):
        query = Path(self.folder) / "query.txt"
        query.write_text("river", encoding="utf-8")
        result = semantic_index.search(self.scene.editor.project, image=query, embedder=self.scene.embedder,
                                       store=self.scene.store, cache_dir=self.scene.cache, compute=True)
        self.assertEqual((result["hits"][0]["source_id"], result["hits"][0]["start_ms"]), ("src-walk", 16000))


class WordsSearchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cutroom-semantic-words-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_the_fallback_finds_by_name_folder_spoken_words_and_library_tags_without_any_model(self):
        editor = Editor(Project.new("Words"))
        editor.add_source(visual_source("src-a", Path(self.folder) / "Badshahi Mosque.mp4", 20000))
        editor.add_source(visual_source("src-b", Path(self.folder) / "clip0042.mp4", 20000, bin_path="Rivers/Ravi"))
        editor.add_source(visual_source("src-c", Path(self.folder) / "interview.mp4", 60000))
        editor.add_source(visual_source("src-d", Path(self.folder) / "کتاب خانہ.mp4", 10000))
        editor.set_source_transcript("src-c", [[40000, 42000, "we walked along the river at dawn"]],
                                     [[40000, 40300, "we"], [40300, 40800, "walked"], [40800, 41000, "along"],
                                      [41000, 41200, "the"], [41200, 41700, "river"]])
        from asset_library import AssetLibrary
        library = AssetLibrary(Path(self.folder) / "data")
        picture = media_file(Path(self.folder) / "in", "img_001.png")
        library.import_file(picture, "image", name="Stock 1", tags=["minaret", "dome"],
                            provenance={"license": "Pexels License", "credit": "A. Photographer"})
        project = editor.project
        result = semantic_index.search(project, "mosque", library=library)
        self.assertEqual(result["method"], "words")
        self.assertEqual(result["note"], semantic_index.NO_MODEL_NOTE)
        self.assertEqual(result["hits"][0]["source_id"], "src-a")
        self.assertLessEqual(result["hits"][0]["score"], semantic_index.WORDS_SCALE)
        river = semantic_index.search(project, "rivers", library=library)["hits"]
        by_source = {hit["source_id"]: hit for hit in river}
        self.assertIn("src-b", by_source, "Found by its Media Bin folder")
        spoken = by_source["src-c"]
        self.assertEqual((spoken["start_ms"], spoken["key_ms"]), (40200, 41200), "The shot where it is said")
        self.assertLess(spoken["score"], by_source["src-b"]["score"], "A spoken word counts less than a folder")
        tagged = semantic_index.search(project, "minaret", library=library)["hits"]
        self.assertEqual((tagged[0]["origin"], tagged[0]["licence"]), ("library", "Pexels License"))
        urdu = semantic_index.search(project, "كتاب")["hits"]  # Arabic kaf finds the Urdu-spelt name.
        self.assertEqual(urdu[0]["source_id"], "src-d")
        self.assertEqual(semantic_index.search(project, "volcano", library=library)["hits"], [])


class ModelRefusalTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="cutroom-semantic-model-"))
        self.addCleanup(shutil.rmtree, self.data, True)
        self.saved = {key: dict(item) for key, item in semantic_index.MODELS[semantic_index.DEFAULT_MODEL]
                      ["files"].items()}
        self.addCleanup(self._restore)

    def _restore(self):
        files = semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"]
        for key, item in self.saved.items():
            files[key].clear()
            files[key].update(item)

    def never_fetch(self, *args, **kwargs):
        raise AssertionError("Nothing may be downloaded")

    def forget_checksums(self):
        for item in semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"].values():
            item.update(size=0, sha256="")

    def test_download_refuses_without_recorded_checksums_and_without_agreement(self):
        with self.assertRaises(semantic_index.AgreementNeeded):
            semantic_index.download_model(self.data, fetch=self.never_fetch)
        self.forget_checksums()
        with self.assertRaises(semantic_index.SemanticIndexError) as caught:
            semantic_index.download_model(self.data, agreed=True, fetch=self.never_fetch)
        self.assertIn("checksums are not recorded", str(caught.exception))
        for item in semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"].values():
            item.update(size=10, sha256="a" * 64)
        with self.assertRaises(semantic_index.AgreementNeeded):
            semantic_index.download_model(self.data, fetch=self.never_fetch)

    def test_a_download_with_the_wrong_checksum_is_removed(self):
        def wrong_fetch(_url, target, _size, _sha, **_kwargs):
            Path(target).write_bytes(b"a changed file")

        with self.assertRaisesRegex(semantic_index.SemanticIndexError, "did not match its recorded checksum"):
            semantic_index.download_model(self.data, agreed=True, fetch=wrong_fetch)
        self.assertEqual(list(semantic_index.model_folder(self.data).iterdir()), [], "Nothing wrong is kept")

    def test_the_recorded_model_is_pinned_and_the_real_files_verify(self):
        entry = semantic_index.MODELS[semantic_index.DEFAULT_MODEL]
        self.assertTrue(semantic_index.recorded())
        doc = (Path(__file__).resolve().parents[1] / "docs" / "research" / "semantic-index.md").read_text(
            encoding="utf-8")
        for item in entry["files"].values():
            self.assertIn(f"/resolve/{entry['revision']}/", item["url"], "A fixed revision, never main")
            self.assertIn(item["sha256"], doc, "The doc records the same checksum")
        real = Path(__file__).resolve().parents[1] / "test_media" / "models" / semantic_index.DEFAULT_MODEL
        if not all((real / item["file"]).is_file() for item in entry["files"].values()):
            self.skipTest(f"test_media/models/{semantic_index.DEFAULT_MODEL}/ does not hold the model's files")
        folder = semantic_index.model_folder(self.data)
        folder.mkdir(parents=True)
        for item in entry["files"].values():
            self.assertEqual((real / item["file"]).stat().st_size, item["size"])
            try:
                os.link(real / item["file"], folder / item["file"])  # No copy of 400 MB: the same file.
            except OSError:
                shutil.copyfile(real / item["file"], folder / item["file"])
        paths, why = semantic_index.model_status(self.data)
        self.assertEqual((set(paths or ()), why), ({"vision", "text", "tokenizer"}, ""), "Every checksum matches")
        import onnx_runtime
        if not onnx_runtime.available():
            self.skipTest("ONNX Runtime is not installed")
        embedder = semantic_index.ModelEmbedder(onnx_runtime.session(paths["vision"]))
        portrait = Path(__file__).resolve().parents[1] / "test_media" / "photos" / "portrait.jpg"
        vectors = embedder.images([portrait])
        self.assertEqual(vectors.shape, (1, 768))
        self.assertAlmostEqual(float(numpy.linalg.norm(vectors[0])), 1.0, places=4)

    def test_a_model_file_is_used_only_when_its_checksum_matches(self):
        self.assertEqual(semantic_index.model_status(self.data)[0], None)
        self.assertIsNone(semantic_index.load_embedder(self.data))
        folder = semantic_index.model_folder(self.data)
        folder.mkdir(parents=True)
        vision = folder / "vision_model_quantized.onnx"
        vision.write_bytes(b"not a real model")
        paths, why = semantic_index.model_status(self.data)
        self.assertIsNone(paths)
        self.assertIn("does not match", why, "With the real checksums recorded, a wrong file is not used")
        self.forget_checksums()
        paths, why = semantic_index.model_status(self.data)
        self.assertIsNone(paths)
        self.assertIn("not recorded", why)
        for item in semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"].values():
            item.update(size=16, sha256="b" * 64)
        paths, why = semantic_index.model_status(self.data)
        self.assertIsNone(paths)
        self.assertIn("does not match", why)
        self.assertIsNone(semantic_index.load_embedder(self.data))
        from checksums import file_sha256
        for item in semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"].values():
            item.update(sha256=file_sha256(vision))
        paths, _why = semantic_index.model_status(self.data)
        self.assertEqual(paths, {"vision": vision})


class LoadOnceTests(ModelRefusalTests):
    def test_the_model_is_hashed_and_loaded_once_and_again_only_when_its_file_changes(self):
        """Architecture audit (17 Nov 2026): every search and every Find Shots window hashed the model files and built
        new ONNX sessions again (on the window's thread when the dialog opened)."""
        from unittest import mock
        import checksums
        import onnx_runtime
        folder = semantic_index.model_folder(self.data)
        folder.mkdir(parents=True)
        vision = folder / "vision_model_quantized.onnx"
        vision.write_bytes(b"a stand-in model")
        files = semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"]
        for item in files.values():
            item.update(size=16, sha256=checksums.file_sha256(vision))
        hashed = mock.Mock(wraps=checksums.file_sha256)
        with mock.patch.object(semantic_index, "file_sha256", hashed), \
                mock.patch.object(onnx_runtime, "available", return_value=True), \
                mock.patch.object(onnx_runtime, "session", side_effect=lambda path: object()) as sessions, \
                mock.patch.object(semantic_index, "ModelEmbedder", side_effect=lambda *a, **k: object()):
            first = semantic_index.load_embedder(self.data)
            self.assertIs(semantic_index.load_embedder(self.data), first, "kept, not loaded again")
            self.assertEqual((hashed.call_count, sessions.call_count), (1, 1))
            self.assertEqual(semantic_index.model_present(self.data), (True, ""), "the quick look reads no file")
            self.assertEqual(hashed.call_count, 1)
            vision.write_bytes(b"a newer model 16")
            os.utime(vision, ns=(vision.stat().st_atime_ns, vision.stat().st_mtime_ns + 10_000_000))
            self.assertIsNone(semantic_index.load_embedder(self.data), "a changed file is checked again (no match)")
            self.assertEqual(hashed.call_count, 2)


class RealModelBarTests(unittest.TestCase):
    """The measured B-roll bar (floor 0.07, margin 0.055; docs/research/semantic-index.md) with the real SigLIP 2
    files and one frame of each golden B-roll clip: a word the pictures show passes it on the right picture, a talk
    word nothing shows does not. Skipped without the files, ONNX Runtime, tokenizers or FFmpeg."""

    def test_right_words_pass_and_words_nothing_shows_do_not(self):
        root = Path(__file__).resolve().parents[1]
        entry = semantic_index.MODELS[semantic_index.DEFAULT_MODEL]
        real = root / "test_media" / "models" / semantic_index.DEFAULT_MODEL
        clips = sorted((root / "test_media" / "golden" / "broll").glob("*.mp4"))
        if not all((real / item["file"]).is_file() for item in entry["files"].values()) or len(clips) < 8:
            self.skipTest("test_media/models/siglip2-base-224/ or the golden B-roll clips are not on this PC")
        import onnx_runtime
        if not onnx_runtime.available():
            self.skipTest("ONNX Runtime is not installed")
        try:
            from tokenizers import Tokenizer
            import media_engine
            ffmpeg = media_engine.discover_tools()[0]
        except Exception:  # noqa: BLE001
            self.skipTest("tokenizers or FFmpeg is not on this PC")
        import subprocess
        import broll
        folder = Path(tempfile.mkdtemp(prefix="cutroom-semantic-real-"))
        self.addCleanup(shutil.rmtree, folder, True)
        pictures = []
        for clip in clips:
            picture = folder / f"{clip.stem}.jpg"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", "3", "-i", str(clip), "-frames:v", "1", "-vf",
                            "scale=448:-2", str(picture)], check=True, timeout=120)
            pictures.append(picture)
        embedder = semantic_index.ModelEmbedder(
            onnx_runtime.session(real / entry["files"]["vision"]["file"]),
            onnx_runtime.session(real / entry["files"]["text"]["file"]),
            Tokenizer.from_file(str(real / entry["files"]["tokenizer"]["file"])))
        self.assertEqual((embedder.floor, embedder.margin), (0.07, 0.055))
        images = embedder.images(pictures)
        words = {"typing": "typing_on_a_laptop", "laptop": "typing_on_a_laptop", "waterfall": "waterfall",
                 "آبشار": "waterfall", "camel": None, "football": None, "family": None, "patience": None}
        scores = embedder.texts(list(words)) @ images.T
        for (word, expected), row in zip(words.items(), scores):
            bar = broll.threshold(row, embedder.floor, embedder.margin)
            best = int(numpy.argmax(row))
            if expected:
                self.assertIn(expected, pictures[best].stem, word)
                self.assertGreaterEqual(float(row[best]), bar, f"{word}: {row[best]:.3f} under the bar {bar:.3f}")
            else:
                self.assertLess(float(row[best]), bar, f"{word} nothing shows, yet {pictures[best].stem} passed")


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cutroom-semantic-command-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        saved = (semantic_index.EMBEDDER, semantic_index.CACHE_DIR, semantic_index.DATA_DIR, semantic_index.STORE)
        self.addCleanup(self._restore, saved)
        import command_catalog
        command_catalog.install_commands()

    @staticmethod
    def _restore(saved):
        semantic_index.EMBEDDER, semantic_index.CACHE_DIR, semantic_index.DATA_DIR, semantic_index.STORE = saved

    def test_media_search_semantic_uses_the_picture_index_and_changes_nothing(self):
        import command_layer
        from project import clone_data
        scene = Scene(self.folder)
        semantic_index.build_index(scene.editor.project, embedder=scene.embedder, store=scene.store,
                                   cache_dir=scene.cache, compute=True)
        semantic_index.EMBEDDER = scene.embedder
        semantic_index.configure(cache_dir=scene.cache, store=scene.store)
        before = clone_data(scene.editor.project)
        result = command_layer.run(scene.editor, "media.search_semantic", {"text": "river", "top": 2})
        self.assertEqual(result["method"], "picture")
        self.assertEqual((result["hits"][0]["source_id"], result["hits"][0]["start_ms"]), ("src-walk", 16000))
        self.assertEqual(len(result["hits"]), 2)
        self.assertEqual(scene.editor.project, before)
        with self.assertRaises(ValueError):
            command_layer.run(scene.editor, "media.search_semantic", {"text": "  "})


if __name__ == "__main__":
    unittest.main()
