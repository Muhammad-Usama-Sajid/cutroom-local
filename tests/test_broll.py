"""B-roll proposals (plan v2 Phase C, step 18; broll.py, broll_dialog.py): anchor words from the transcript, the
cautious bar that drops weak matches, never over a protected part (recitation), Place as one undo that records each
insert with its anchor word, source and approval. A FAKE embedder; no real model, no FFmpeg, no network."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import broll
import command_catalog
import command_layer
import semantic_index
from project import Editor, Project, clone_data
from tests.test_semantic_index import FakeEmbedder, FakeStore, media_file, visual_source

command_catalog.install_commands()

# The talk: "Today we visit the old mosque ... by the river ... then the lake" (media time, ms).
WORDS = [[1000, 1300, "Today"], [1300, 1500, "we"], [1500, 1900, "visit"], [1900, 2100, "the"],
         [2100, 2400, "old"], [2400, 3000, "mosque"], [9000, 9400, "beside"], [9400, 9600, "the"],
         [9600, 10200, "river"], [18000, 18300, "near"], [18300, 18500, "the"], [18500, 19000, "garden"],
         [26000, 26600, "mosque"], [30000, 30500, "crowd"]]


class Talk:
    """A project with a talk (V1) and B-roll media: a walk (city / mosque / river shots), a lake shot that only
    half looks like a river, a garden picture and a street shot with a small crowd."""

    def __init__(self, folder, *, talk_start=0, talk_in=0):
        self.folder = Path(folder)
        self.store = FakeStore(self.folder)
        self.embedder = FakeEmbedder()
        self.cache = self.folder / "cache"
        editor = Editor(Project.new("Talk"))
        talk_path = media_file(self.folder / "media", "talk.mp4")
        self.talk = editor.add_source(visual_source("src-talk", talk_path, 60000))
        editor.set_source_transcript(self.talk, [[1000, 31000, " ".join(word for _s, _e, word in WORDS)]], WORDS)
        files = {"walk.mp4": (30000, [(0, "city"), (8000, "mosque"), (16000, "0.4 river, 0.9 lake")]),
                 "garden.jpg": (5000, "garden"), "street.mp4": (12000, [(0, "0.45 crowd, 0.9 city")])}
        self.sources = {}
        for name, (duration, shots) in files.items():
            path = media_file(self.folder / "media", name)
            self.store.add(path, duration, shots)
            kind = "Image" if name.endswith(".jpg") else "Video"
            self.sources[name] = editor.add_source(visual_source(f"src-{Path(name).stem}", path, duration, kind))
        self.clip = editor.add_clip(self.talk, "v1", start_ms=talk_start, in_ms=talk_in, duration_ms=40000)
        semantic_index.build_index(editor.project, embedder=self.embedder, store=self.store, cache_dir=self.cache,
                                   compute=True)
        self.editor = Editor(editor.project)

    def propose(self, **kwargs):
        return broll.propose(self.editor.project, self.clip, embedder=self.embedder, store=self.store,
                             cache_dir=self.cache, **kwargs)


class BrollTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cutroom-broll-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        saved = (semantic_index.EMBEDDER, semantic_index.CACHE_DIR, semantic_index.DATA_DIR, semantic_index.STORE)
        self.addCleanup(self._restore, saved)

    @staticmethod
    def _restore(saved):
        semantic_index.EMBEDDER, semantic_index.CACHE_DIR, semantic_index.DATA_DIR, semantic_index.STORE = saved


class AnchorTests(BrollTestCase):
    def test_anchor_words_skip_stop_words_and_short_words_and_follow_the_clip_on_the_timeline(self):
        talk = Talk(self.folder, talk_start=5000, talk_in=500)
        found = broll.anchors(talk.editor.project, talk.clip)
        words = [item["word"] for item in found]
        self.assertEqual(words, ["visit", "mosque", "beside", "river", "near", "garden", "crowd"])
        self.assertNotIn("today", words, "A stop word")
        self.assertNotIn("old", words, "Three letters or fewer")
        mosque = next(item for item in found if item["word"] == "mosque")
        self.assertEqual(mosque["at_ms"], 5000 + 2400 - 500, "The first time it is said, in timeline time")
        topics = broll.anchors(talk.editor.project, talk.clip, topics=["Old mosque"])
        self.assertIn("old mosque", [item["word"] for item in topics])

    def test_the_cautious_bar(self):
        self.assertGreater(broll.threshold([0.6] * 10, 0.1), 0.6, "A flat list has no clear winner")
        self.assertLess(broll.threshold([0.95, 0.05, 0.0, 0.02, 0.01], 0.1), 0.95)
        self.assertEqual(broll.threshold([0.0] * 5, 0.5), 0.5, "Never under the model's floor")

    def test_a_models_margin_replaces_the_spread_rule(self):
        # SigLIP-like cosines (docs/research/semantic-index.md): three right pictures among eight raise the spread,
        # so the spread rule refused the best one; the measured margin above the median keeps it.
        several_right = [0.13, 0.12, 0.11, 0.05, 0.04, 0.03, 0.02, 0.01]
        self.assertGreater(broll.threshold(several_right, 0.10), 0.13, "The old rule: nothing offered")
        entry = semantic_index.MODELS[semantic_index.DEFAULT_MODEL]
        self.assertEqual((entry["floor"], entry["margin"]), (0.07, 0.055), "The measured SigLIP 2 bar")
        bar = broll.threshold(several_right, entry["floor"], entry["margin"])
        self.assertAlmostEqual(bar, 0.045 + 0.055)
        self.assertLess(bar, 0.13)
        nothing_shows = [0.09, 0.08, 0.07, 0.06, 0.05, 0.05, 0.04, 0.03]   # "camel", "patience": 0.09 at most
        self.assertGreater(broll.threshold(nothing_shows, entry["floor"], entry["margin"]), 0.09)
        self.assertEqual(broll.threshold([-0.01] * 8, entry["floor"], entry["margin"]), 0.07, "The floor stays")

    def test_propose_uses_the_embedders_margin(self):
        talk = Talk(self.folder)
        self.assertEqual({item["anchor"] for item in talk.propose()["proposals"]}, {"mosque", "garden"})
        talk.embedder.margin = 1.5   # Nothing can stand that far above the median (cosines end at 1).
        self.assertEqual(talk.propose()["proposals"], [])


class ProposalTests(BrollTestCase):
    def test_the_right_shot_is_proposed_and_weak_or_unclear_matches_are_dropped(self):
        talk = Talk(self.folder)
        result = talk.propose()
        self.assertEqual(result["method"], "picture")
        by_word = {item["anchor"]: item for item in result["proposals"]}
        self.assertEqual(set(by_word), {"mosque", "garden"})
        mosque = by_word["mosque"]
        self.assertEqual((mosque["source_id"], mosque["at_ms"]), ("src-walk", 2400))
        self.assertTrue(8000 <= mosque["in_ms"] and mosque["in_ms"] + mosque["duration_ms"] <= 16000,
                        "Inside the mosque shot")
        self.assertTrue(broll.MIN_MS <= mosque["duration_ms"] <= broll.MAX_MS)
        self.assertEqual(by_word["garden"]["in_ms"], 0)
        # "river": the lake shot is only 0.4 river, "crowd": the street shot is mostly city - both under the floor.
        self.assertNotIn("river", by_word, "A weak match is not offered")
        self.assertNotIn("crowd", by_word)
        self.assertEqual(len({item["source_id"] + str(item["in_ms"]) for item in result["proposals"]}),
                         len(result["proposals"]), "A shot is offered once")

    def test_proposals_keep_apart_and_respect_the_limit(self):
        talk = Talk(self.folder)
        result = talk.propose(limit=1)
        self.assertEqual(len(result["proposals"]), 1)
        items = talk.propose()["proposals"]
        for first, second in zip(items, items[1:]):
            self.assertGreaterEqual(second["at_ms"] - (first["at_ms"] + first["duration_ms"]), broll.MIN_GAP_MS)

    def test_proposals_never_cover_a_protected_range(self):
        talk = Talk(self.folder)
        # Recitation from 3 s to 20 s of the media: the first "mosque" (2.4 s) has 0.6 s before it - too short -
        # and "garden" (18.5 s) is inside it. The second "mosque" (26 s) is free.
        talk.editor.set_source_protected_ranges(talk.talk, [[3000, 20000]])
        result = talk.propose()
        spans = broll.protected_spans(talk.editor.project)
        self.assertEqual(spans, [[3000, 20000]])
        self.assertTrue(result["proposals"])
        for item in result["proposals"]:
            self.assertFalse(item["at_ms"] < 20000 and item["at_ms"] + item["duration_ms"] > 3000, item)
        self.assertEqual([item["at_ms"] for item in result["proposals"]], [26000])

    def test_without_the_model_the_words_search_proposes_by_name_with_a_note(self):
        talk = Talk(self.folder)
        result = broll.propose(talk.editor.project, talk.clip)
        self.assertEqual(result["method"], "words")
        self.assertEqual(result["note"], semantic_index.NO_MODEL_NOTE)
        self.assertEqual([item["anchor"] for item in result["proposals"]], ["garden"])  # garden.jpg by its name


class ApplyTests(BrollTestCase):
    def test_place_is_one_undo_mutes_the_sound_and_records_each_insert(self):
        talk = Talk(self.folder)
        semantic_index.EMBEDDER = talk.embedder
        semantic_index.configure(cache_dir=talk.cache, store=talk.store)
        proposals = command_layer.run(talk.editor, "broll.propose", {"clip_id": talk.clip})["proposals"]
        self.assertEqual(len(proposals), 2)
        before = clone_data(talk.editor.project)
        created = command_layer.run(talk.editor, "broll.apply", {"clip_id": talk.clip, "proposals": proposals})
        project = talk.editor.project
        self.assertEqual(len(created), 2)
        names = [track.name for track in project.tracks]
        self.assertEqual(names[:2], ["V1", broll.TRACK_NAME], "Right above the talk")
        for clip_id in created:
            clip = project.clip(clip_id)
            self.assertFalse(clip.sound, "B-roll never brings its sound")
            self.assertEqual(project.track(clip.track_id).name, broll.TRACK_NAME)
        records = project.broll_inserts
        self.assertEqual([item["anchor"] for item in records], ["mosque", "garden"])
        self.assertTrue(all(item["approved"] == "owner" for item in records))
        self.assertEqual(records[0]["source_id"], "src-walk")
        self.assertEqual([row["clip_id"] for row in broll.inserts_report(project)], created)
        # Saved and opened again, the record stays; a project from before schema 18 opens with none.
        data = project.to_dict()
        self.assertEqual(Project.from_dict(data).broll_inserts, records)
        old = before.to_dict()
        old.pop("broll_inserts")
        old["schema_version"] = 17
        self.assertEqual(Project.from_dict(old).broll_inserts, [])
        # One undo takes every insert, the new track and the records away.
        talk.editor.undo()
        self.assertEqual(talk.editor.project, before)
        # Proposed again after placing: the covered times are not offered twice.
        talk.editor.redo()
        self.assertEqual(command_layer.run(talk.editor, "broll.propose", {"clip_id": talk.clip})["proposals"], [])

    def test_place_refuses_a_protected_range_and_model_plans_cannot_place(self):
        talk = Talk(self.folder)
        proposals = talk.propose()["proposals"]
        talk.editor.set_source_protected_ranges(talk.talk, [[2000, 2600]])
        with self.assertRaises(ValueError) as caught:
            talk.editor.apply_broll(talk.clip, proposals)
        self.assertIn("protected", str(caught.exception))
        self.assertEqual(talk.editor.project.broll_inserts, [])
        import auto_plan
        self.assertIn("broll.apply", auto_plan.NOT_FOR_MODELS)

    def test_a_landscape_insert_fills_a_vertical_frame(self):
        # Proof run 4 (2 Dec 2026): every 16:9 Pixabay clip came into the 9:16 Short as a thin strip with black bars.
        import tracking
        talk = Talk(self.folder)
        talk.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        project = talk.editor.project
        wide, tall = project.source("src-walk"), project.source("src-street")
        wide.width, wide.height = 1920, 1080
        tall.width, tall.height = 1080, 1920
        proposals = [{"anchor": anchor, "at_ms": at, "duration_ms": 3000, "source_id": source.id, "asset_id": "",
                      "in_ms": 0, "score": 0.8} for anchor, at, source in (("city", 4000, wide),
                                                                         ("crowd", 12000, tall))]
        created = talk.editor.apply_broll(talk.clip, proposals)
        filled, own = (talk.editor.project.clip(clip_id) for clip_id in created)
        transform = next(effect for effect in filled.effects if effect.kind == "transform")
        self.assertAlmostEqual(transform.params["scale"], tracking.fill_scale(talk.editor.project, wide), places=3)
        self.assertGreater(transform.params["scale"], 1.5, "the 16:9 picture grows to fill the 9:16 height")
        self.assertEqual((transform.params["x"], transform.params["y"]), (0.0, 0.0), "centred")
        self.assertFalse(any(effect.kind == "transform" for effect in own.effects), "a tall clip is left as it is")

    def test_a_library_picture_must_be_in_the_media_bin_first(self):
        talk = Talk(self.folder)
        proposal = {"anchor": "dome", "at_ms": 40000 - 4000, "duration_ms": 3000, "source_id": "",
                    "asset_id": "abc", "in_ms": 0, "score": 0.5}
        with self.assertRaises(ValueError) as caught:
            talk.editor.apply_broll(talk.clip, [proposal])
        self.assertIn("Media Bin first", str(caught.exception))


class DialogTests(BrollTestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_review_list_places_only_ticked_rows_in_one_undo(self):
        import broll_dialog
        talk = Talk(self.folder)
        semantic_index.EMBEDDER = talk.embedder
        semantic_index.configure(cache_dir=talk.cache, store=None)

        class Status:
            message = ""

            def showMessage(self, text):
                Status.message = text

        class Window:
            editor = talk.editor
            vision = None

            def statusBar(self):
                return Status()

            def _edit(self, operation):
                operation()
                return True

        dialog = broll_dialog.ProposeBrollDialog(Window(), talk.clip)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.ticked(), [], "Nothing starts ticked")
        self.assertFalse(dialog.place())
        before = clone_data(talk.editor.project)
        dialog.table.item(0, 0).setCheckState(broll_dialog.Qt.CheckState.Checked)
        self.assertTrue(dialog.place())
        self.assertEqual(len(talk.editor.project.broll_inserts), 1)
        self.assertIn("1 B-roll insert placed", Status.message)
        talk.editor.undo()
        self.assertEqual(talk.editor.project, before)

    def test_find_shots_lists_ranked_shots_and_says_when_the_model_is_missing(self):
        import broll_dialog
        talk = Talk(self.folder)

        class Window:
            editor = talk.editor
            vision = None

        semantic_index.configure()   # No data folder: no model, the words search.
        dialog = broll_dialog.FindShotsDialog(Window())
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.index_button.isEnabled(), "Index Pictures needs the picture model")
        dialog.query.setText("garden")
        dialog.search()
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual(dialog.table.item(0, 1).text(), "garden.jpg")
        self.assertEqual(dialog.table.item(1, 1).text(), "talk.mp4", "Where the word is spoken, lower")
        self.assertIn("Install the picture model", dialog.note.text())
        semantic_index.EMBEDDER = talk.embedder
        semantic_index.configure(cache_dir=talk.cache, store=talk.store)
        dialog.query.setText("mosque")
        dialog.search()
        self.assertEqual(dialog.hits[0]["source_id"], "src-walk")
        self.assertEqual(dialog.hits[0]["method"], "picture")

    def test_find_shots_opens_without_loading_the_picture_model(self):
        """Architecture audit (17 Nov 2026): opening Find Shots hashed the model files and built the ONNX sessions on
        the window's thread. Now it takes a quick look and the model loads once in the background."""
        from pathlib import Path
        from unittest import mock
        import broll_dialog
        import checksums
        talk = Talk(self.folder)
        data = Path(self.folder) / "data"
        model = semantic_index.model_folder(data)
        model.mkdir(parents=True)
        vision = model / semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"]["vision"]["file"]
        vision.write_bytes(b"a stand-in model")
        files = semantic_index.MODELS[semantic_index.DEFAULT_MODEL]["files"]
        saved = {key: dict(item) for key, item in files.items()}

        def restore():
            for key, item in saved.items():
                files[key].clear()
                files[key].update(item)
        self.addCleanup(restore)
        for item in files.values():
            item.update(size=16, sha256=checksums.file_sha256(vision))
        semantic_index.configure(data_dir=data)

        class Window:
            editor = talk.editor
            vision = None

        with mock.patch.object(semantic_index, "load_embedder", side_effect=AssertionError("loaded on the window")), \
                mock.patch.object(semantic_index, "warm_up") as warm:
            dialog = broll_dialog.FindShotsDialog(Window())
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.index_button.isEnabled())
        warm.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
