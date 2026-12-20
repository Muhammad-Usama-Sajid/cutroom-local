"""Styles from many references, Save as Style, style packages and fonts with licence warnings (the owner's decisions
P07-P11, Q18 and Q19 of 12 November 2026).

One style is learned from up to 25 reference videos (fewer with a plain note), pictures for the look and written
instructions; the notes win over what the videos show (given to Auto Edit first, marked in the Style DNA); a saved
style never changes by itself (Save as Style makes a new one); a .cutroomstyle package carries measurements and only
fonts whose licence allows sharing; the font list reads each file's OS/2 fsType and name table; reading the notes with
an AI follows the video's Local / Paid / Mixed mode and sends only the notes.
"""

import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox

import font_licences
import style_dna
import style_package
import style_profiles
from preset_store import PresetStore
from style_profiles import StyleProfileStore, profile_from_cuts

OFL = "This Font Software is licensed under the SIL Open Font License, Version 1.1."
MICROSOFT = ("Microsoft supplied font. You may use this font as permitted by the license terms. Any other use is "
             "prohibited. The following license, based on the MIT license, applies to the layout logic.")


def _face(family, fs_type, licence, base, os2=True):
    """One TrueType face's bytes whose table offsets count from ``base`` (a collection's faces sit after others)."""
    entries = [(nid, text.encode("utf-16-be")) for nid, text in ((1, family), (2, "Regular"),
                                                                  (4, f"{family} Regular"), (13, licence)) if text]
    records, storage = b"", b""
    for nid, raw in entries:
        records += struct.pack(">HHHHHH", 3, 1, 0x409, nid, len(raw), len(storage))
        storage += raw
    name = struct.pack(">HHH", 0, len(entries), 6 + 12 * len(entries)) + records + storage
    tables = ([(b"OS/2", struct.pack(">HhHHH", 4, 500, 400, 5, fs_type) + bytes(86))] if os2 else []) + \
        [(b"name", name)]
    offset = base + 12 + 16 * len(tables)
    directory, body = b"", b""
    for tag, data in tables:
        directory += struct.pack(">4sIII", tag, 0, offset + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    return struct.pack(">IHHHH", 0x00010000, len(tables), 0, 0, 0) + directory + body


def font_bytes(family, fs_type=0, licence="", os2=True):
    return _face(family, fs_type, licence, 0, os2)


def collection_bytes(*faces):
    """A .ttc with each (family, fs_type, licence) as a face."""
    header_size = 12 + 4 * len(faces)
    data, offsets = b"", []
    for family, fs_type, licence in faces:
        offsets.append(header_size + len(data))
        data += _face(family, fs_type, licence, header_size + len(data))
    return b"ttcf" + struct.pack(">HHI", 1, 0, len(faces)) + b"".join(struct.pack(">I", o) for o in offsets) + data


def reference(median_s=2.0, source="ref.mp4"):
    step = round(median_s * 1000)
    return profile_from_cuts([step * i for i in range(1, 20)], step * 20, source=source)


def measured_reference(median_s=2.0, source="ref.mp4"):
    """A reference profile with its measured style under "brain" (style_references.measure_samples on plain
    pictures: one colour per shot, a cut every ``median_s``), as style_references.learn gives it."""
    import numpy as np
    import style_references
    step = round(median_s * 1000)
    cuts = [step * i for i in range(1, 20)]
    samples = [(ms, np.full((64, 36, 3), 40 + 9 * (ms // step), np.uint8))
               for ms in range(0, step * 20, style_references.SAMPLE_MS)]
    profile = reference(median_s, source)
    profile["brain"] = style_references.measure_samples(samples, duration_ms=step * 20, cuts=cuts, name=source)
    return profile


def write_picture(path, colour_bgr, detail_left=False):
    import cv2
    import numpy as np
    image = np.zeros((90, 160, 3), dtype=np.uint8)
    image[:] = colour_bgr
    if detail_left:
        for x in range(4, 50, 4):
            image[:, x] = (255 - np.array(colour_bgr)).astype(np.uint8)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    encoded.tofile(str(path))


class FontLicenceTests(unittest.TestCase):
    def test_embedding_flags_are_read_and_the_least_restrictive_wins(self):
        self.assertEqual(font_licences.embedding(0), "installable")
        self.assertEqual(font_licences.embedding(0x0002), "restricted")
        self.assertEqual(font_licences.embedding(0x0004), "preview")
        self.assertEqual(font_licences.embedding(0x0008 | 0x0100), "editable")
        self.assertEqual(font_licences.embedding(0x0002 | 0x0004), "preview", "Several bits: the least restrictive")
        self.assertEqual(font_licences.embedding(None), "unknown")

    def test_a_free_licence_may_be_shared_and_a_closed_one_carries_a_warning(self):
        free = font_licences.read_font_bytes(font_bytes("Open Test Sans", 0, OFL))[0]
        self.assertEqual((free.family, free.fs_type, free.open_licence), ("Open Test Sans", 0, "SIL Open Font License"))
        self.assertTrue(free.shareable)
        self.assertFalse(free.status()[0])
        closed = font_licences.read_font_bytes(font_bytes("Closed Test", 8, MICROSOFT))[0]
        self.assertEqual(closed.open_licence, "", "Words of a closed licence win over the MIT licence it names")
        self.assertFalse(closed.shareable)
        self.assertTrue(closed.status()[0])
        restricted = font_licences.read_font_bytes(font_bytes("No Embed", 2, OFL))[0]
        self.assertFalse(restricted.shareable, "fsType forbids embedding")
        self.assertIn("no embedding allowed", restricted.status()[1])
        silent = font_licences.read_font_bytes(font_bytes("Silent", 0, ""))[0]
        self.assertFalse(silent.shareable)
        self.assertIn("not known", silent.status()[1])
        bare = font_licences.read_font_bytes(font_bytes("Bare", licence=OFL, os2=False))[0]
        self.assertEqual(bare.embedding, "unknown")
        with self.assertRaises(ValueError):
            font_licences.read_font_bytes(b"not a font at all")

    def test_files_collections_the_installed_list_and_alternatives(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_fonts_") as folder:
            Path(folder, "open.ttf").write_bytes(font_bytes("Open Test Sans", 0, OFL))
            Path(folder, "pair.ttc").write_bytes(collection_bytes(("Pair One", 0, OFL), ("Pair Two", 8, MICROSOFT)))
            Path(folder, "junk.ttf").write_bytes(b"junk")
            Path(folder, "readme.txt").write_text("not a font")
            faces = font_licences.read_font(Path(folder, "pair.ttc"))
            self.assertEqual([(f.family, f.index) for f in faces], [("Pair One", 0), ("Pair Two", 1)])
            index = font_licences.installed_fonts([folder], refresh=True)
            self.assertEqual(sorted(index), ["open test sans", "pair one", "pair two"], "The junk file is skipped")
            rows = {row["family"]: row for row in
                    font_licences.font_rows(["Pair Two", "Open Test Sans", "Made Up Qt Font"], index)}
            self.assertFalse(rows["Open Test Sans"]["warning"])
            self.assertTrue(rows["Pair Two"]["warning"])
            self.assertTrue(rows["Made Up Qt Font"]["warning"], "No file found: licence not known")
        self.assertEqual(font_licences.alternative("Arial"), "Liberation Sans")
        self.assertEqual(font_licences.alternative("Arial Narrow"), "Liberation Sans Narrow")
        self.assertEqual(font_licences.alternative("Jameel Noori Nastaleeq Kasheeda"), "Noto Nastaliq Urdu")
        self.assertEqual(font_licences.alternative("Some Arabic Display"), "Amiri")
        self.assertEqual(font_licences.alternative("Unknown Display"), "Noto Sans")
        self.assertEqual(font_licences.families_in({"graphic": {"font_family": "A"}, "layers": [{"font_family": "B"}]}),
                         {"A", "B"})


class CommentsWinTests(unittest.TestCase):
    def test_notes_mark_the_settings_they_speak_about(self):
        found = style_dna.comment_overrides("Fast cuts, jump cut every sentence. Captions at the top in yellow.\n"
                                            "No B-roll! Keep the music low. Thank you.")
        self.assertEqual(list(found), ["pace", "caption_preset", "caption_position", "broll_share", "music_level",
                                       "ducking"])
        self.assertEqual(found["broll_share"], "No B-roll!")
        self.assertEqual(style_dna.comment_overrides("Thank you, this is my favourite style."), {})
        self.assertEqual(style_dna.comment_overrides(""), {})

    def test_an_ai_answer_is_checked_and_only_the_notes_are_asked_about(self):
        system, prompt, schema = style_dna.instructions_request("Zoom in 20 % on punchlines.")
        self.assertIn("Zoom in 20 % on punchlines.", prompt)
        self.assertIn("zoom_percent", schema["properties"]["settings"]["properties"])
        dna, changed = style_dna.apply_instructions(style_dna.defaults(), {
            "settings": {"zoom_percent": 20, "pace": 500, "colour": "red", "zoom_on": "emphasis"},
            "why": {"zoom_percent": "Zoom in 20 %"}})
        self.assertEqual((dna["zoom_percent"], dna["pace"]), (20, style_dna.defaults()["pace"]),
                         "Out of range: left out, not guessed")
        self.assertEqual(sorted(changed), ["zoom_on", "zoom_percent"])
        self.assertEqual(changed["zoom_percent"], "Zoom in 20 %")

    def test_style_learning_follows_the_video_mode_and_sends_no_measurement(self):
        self.assertEqual([style_profiles.learning_side(mode) for mode in ("local", "mixed", "paid")],
                         ["local", "local", "paid"])
        provider = Mock()
        provider.complete_json.return_value = {"settings": {}}
        style_profiles.read_instructions(provider, "Calm pace, long shots.")
        system, prompt, _schema = provider.complete_json.call_args.args[:3]
        self.assertEqual(provider.complete_json.call_args.kwargs["name"], "style")
        self.assertIn("Calm pace, long shots.", prompt)
        for measured in ("shot_lengths", "median_ms", "cuts_per_minute", "palette"):
            self.assertNotIn(measured, system + prompt)
        with self.assertRaises(ValueError):
            style_profiles.read_instructions(provider, "  ")


class PictureLookTests(unittest.TestCase):
    def test_a_picture_look_is_measured_on_this_pc(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_look_") as folder:
            warm, cool = Path(folder, "warm.png"), Path(folder, "cool.png")
            write_picture(warm, (40, 140, 240))           # BGR: orange
            write_picture(cool, (200, 90, 20), detail_left=True)
            warm_look, cool_look = style_profiles.measure_picture(warm), style_profiles.measure_picture(cool)
            self.assertEqual(warm_look["orientation"], "landscape")
            self.assertGreater(warm_look["warmth"], 30)
            self.assertLess(cool_look["warmth"], -30)
            self.assertEqual(warm_look["palette"][0]["color"], "#f08c28")
            self.assertAlmostEqual(warm_look["palette"][0]["share"], 1.0)
            self.assertLess(cool_look["detail_x"], 0.42, "The detail sits on the left")
            combined = style_profiles.combine_looks([warm_look, cool_look])
            self.assertEqual(combined["pictures"], 2)
            self.assertEqual(len(combined["palette"]), 2, "Close colours of different pictures are one colour")
            self.assertIn("main colours #f08c28", style_profiles.look_words(combined))
            Path(folder, "broken.png").write_bytes(b"not a picture")
            with self.assertRaisesRegex(ValueError, "Not a picture"):
                style_profiles.measure_picture(Path(folder, "broken.png"))


class ManyReferencesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_refs_")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def fake_videos(self, count, broken=()):
        paths = []
        for index in range(count):
            path = self.root / f"ep{index:02d}.mp4"
            path.write_bytes(b"x")
            paths.append(path)

        def measure(path, _cancel=None):
            if Path(path).name in broken:
                raise RuntimeError("FFmpeg could not read it")
            return reference(1.0 + int(Path(path).stem[2:]) * 0.1, source=Path(path).name)
        return paths, measure

    def test_many_videos_each_measured_with_progress_and_one_failure_does_not_stop_the_rest(self):
        videos, measure = self.fake_videos(3, broken={"ep01.mp4"})
        picture = self.root / "look.png"
        write_picture(picture, (40, 140, 240))
        said = []
        with patch.object(style_profiles, "profile_from_video", side_effect=measure):
            result = style_profiles.learn_references(videos, [picture], progress=lambda *values: said.append(values))
        self.assertEqual(sorted(result["per_video"]), ["ep00.mp4", "ep02.mp4"])
        self.assertIn("ep01.mp4", result["failures"])
        self.assertEqual([row["ok"] for row in result["report"]], [True, False, True, True])
        self.assertEqual([values[0] for values in said], [25, 50, 75, 100])
        self.assertIn("Video 1 of 3 (ep00.mp4): 20 shots", said[0][1])
        self.assertIn("could not be read: FFmpeg could not read it", said[1][1])
        self.assertIn("Picture 1 of 1 (look.png)", said[3][1])
        store = StyleProfileStore(self.root / "profiles")
        version, combined = store.learn_references("Bayan", result, "Captions at the top. Calm pace.")
        self.assertEqual((version, combined["kind"], combined["videos"]), (1, "references", 2))
        self.assertIn("10-15 videos give a steadier style", combined["note"])
        self.assertIn("look", combined)
        self.assertEqual(store.notes("Bayan"), "Captions at the top. Calm pace.")
        references = store.references("Bayan")
        self.assertEqual(sorted(references["videos"]), ["ep00.style.json", "ep02.style.json"])
        self.assertEqual(sorted(references["pictures"]), ["look.look.json"])
        self.assertNotIn(str(self.root), json.dumps(references), "File names only, never a folder path")

    def test_limits_cancel_and_the_note_about_how_many(self):
        videos, measure = self.fake_videos(26)
        with self.assertRaisesRegex(ValueError, "at most 25"):
            style_profiles.learn_references(videos)
        with self.assertRaisesRegex(ValueError, "at least one"):
            style_profiles.learn_references([])
        cancel = threading.Event()
        cancel.set()
        from media_engine import RenderCancelled
        with self.assertRaises(RenderCancelled):
            style_profiles.learn_references(videos[:3], cancel_event=cancel)
        self.assertIn("10-15 videos give a steadier style", style_profiles.reference_note(4))
        self.assertEqual(style_profiles.reference_note(12), "")
        with patch.object(style_profiles, "profile_from_video", side_effect=measure):
            per_video, failures = style_profiles.learn_folder(self.root)
        self.assertEqual(len(per_video), 25)
        self.assertEqual(failures, {"ep25.mp4": "not used: a style takes at most 25 videos"})

    def test_the_notes_come_first_for_auto_edit_and_name_what_they_decide(self):
        store = StyleProfileStore(self.root / "style_profiles")  # The folder Auto Edit reads under the data folder
        store.learn("Calm", reference(6.0))
        plain = store.planner_text("Calm")
        self.assertTrue(plain.startswith("Follow the editor's style 'Calm' (its Style DNA"))
        store.set_notes("Calm", "No B-roll. Fast cuts.")
        text = store.planner_text("Calm")
        self.assertLess(text.index("No B-roll. Fast cuts."), text.index("Pace "), "The notes come before the targets")
        self.assertIn("WIN over the measured targets", text)
        self.assertIn("The instructions decide: Pace, B-roll share.", text)
        from auto_edit_window import AutoEditController
        store.set_auto_edit_style("Calm")
        window = Mock()
        window.data_dir = self.root
        self.assertEqual(AutoEditController.style_text(Mock(window=window)), text)

    def test_save_as_style_makes_a_new_style_and_the_old_one_never_changes(self):
        store = StyleProfileStore(self.root / "profiles")
        result = {"per_video": {"a.mp4": reference(2.0, "a.mp4")}, "looks": {}, "failures": {}}
        store.learn_references("Original", result, "Calm pace.")
        before = json.dumps(store.versions("Original"))
        dna = dict(store.style_dna("Original"), pace=80)
        self.assertEqual(store.save_as_style("Original", "Faster", dna), "Faster")
        self.assertEqual(json.dumps(store.versions("Original")), before, "The source style did not change")
        self.assertEqual(store.style_dna("Faster")["pace"], 80)
        self.assertEqual(store.notes("Faster"), "Calm pace.")
        self.assertEqual(sorted(store.references("Faster")["videos"]), ["a.style.json"])
        with self.assertRaisesRegex(ValueError, "exists already"):
            store.save_as_style("Original", "Faster")
        with self.assertRaises(ValueError):
            store.save_as_style("Nope", "Other")
        self.assertIn("saved as style", [entry["action"] for entry in store.decision_log()])


class StylePackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_package_")
        self.root = Path(self.temporary.name)
        fonts = self.root / "fonts"
        fonts.mkdir()
        (fonts / "OpenTest.ttf").write_bytes(font_bytes("Open Test Sans", 0, OFL))
        (fonts / "ClosedTest.ttf").write_bytes(font_bytes("Closed Test", 8, MICROSOFT))
        self.index = font_licences.installed_fonts([fonts], refresh=True)
        self.presets = PresetStore(self.root / "presets")
        from dataclasses import asdict
        from effects import Graphic
        for look, family in (("Yellow Top", "Closed Test"), ("Open Look", "Open Test Sans")):
            self.presets.save_preset("caption", look, {"graphic": asdict(Graphic(text="Caption", font_family=family)),
                                                       "effects": []})
        self.store = StyleProfileStore(self.root / "profiles")
        result = {"per_video": {"a.mp4": reference(2.0, "a.mp4"), "b.mp4": reference(3.0, "b.mp4")},
                  "looks": {}, "failures": {}}
        self.store.learn_references("Bayan", result, "Captions at the top.")
        self.store.save_style_dna("Bayan", dict(self.store.style_dna("Bayan"), caption_preset="Open Look"))
        self.store.save_style_dna("Bayan", dict(self.store.style_dna("Bayan"), caption_preset="Yellow Top"))

    def tearDown(self):
        self.temporary.cleanup()

    def test_a_package_carries_measurements_and_only_fonts_that_may_be_shared(self):
        summary = style_package.export_style(self.store, "Bayan", self.root / "out" / "bayan", presets=self.presets,
                                             font_index=self.index)
        self.assertEqual(summary["path"].suffix, ".cutroomstyle")
        with zipfile.ZipFile(summary["path"]) as archive:
            members = sorted(archive.namelist())
            manifest = json.loads(archive.read("manifest.json"))
            style = json.loads(archive.read("style.json"))
            references = json.loads(archive.read("references.json"))
        self.assertEqual(members, ["fonts/OpenTest.ttf", "manifest.json", "presets.json", "references.json",
                                   "style.json"], "No video, no closed font")
        fonts = {row["family"]: row for row in manifest["fonts"]}
        self.assertTrue(fonts["Open Test Sans"]["included"])
        self.assertFalse(fonts["Closed Test"]["included"])
        self.assertEqual(fonts["Closed Test"]["alternative"], "Noto Sans")
        self.assertEqual((len(style["versions"]), style["active"], style["notes"]), (3, 3, "Captions at the top."))
        self.assertEqual(sorted(fonts["Closed Test"]["used_by"]), ["Yellow Top"])
        self.assertEqual(sorted(references["videos"]), ["a.style.json", "b.style.json"])

    def test_import_makes_a_new_style_warns_about_missing_fonts_and_offers_the_alternative(self):
        path = style_package.export_style(self.store, "Bayan", self.root / "bayan.cutroomstyle", presets=self.presets,
                                          font_index=self.index)["path"]
        package = style_package.read_package(path)
        rows = {row["family"]: row for row in style_package.font_check(package, ["Noto Sans"])}
        self.assertFalse(rows["Open Test Sans"]["missing"], "In the package")
        self.assertTrue(rows["Closed Test"]["missing"])
        self.assertTrue(rows["Closed Test"]["alternative_installed"])
        with self.assertRaisesRegex(ValueError, "exists already"):
            style_package.import_style(self.store, path)
        other = StyleProfileStore(self.root / "other")
        presets = PresetStore(self.root / "other-presets")
        result = style_package.import_style(other, path, fonts_folder=self.root / "other-fonts", presets=presets,
                                            replace_fonts={"Closed Test": "Noto Sans"})
        self.assertEqual(result["name"], "Bayan")
        self.assertEqual(other.versions("Bayan"), self.store.versions("Bayan"))
        self.assertEqual(other.style_dna("Bayan"), self.store.style_dna("Bayan"))
        self.assertEqual(other.notes("Bayan"), "Captions at the top.")
        self.assertEqual(sorted(other.references("Bayan")["videos"]), ["a.style.json", "b.style.json"])
        self.assertEqual([Path(p).name for p in result["fonts_added"]], ["OpenTest.ttf"])
        looks = {p.name: p.payload["graphic"]["font_family"] for p in presets.list_presets("caption")}
        self.assertEqual(looks, {"Open Look": "Open Test Sans", "Yellow Top": "Noto Sans"},
                         "The alternative replaces only the missing font")
        again = style_package.import_style(other, path, name="Bayan 2", presets=presets)
        self.assertEqual(sorted(again["presets_kept"]), ["Open Look", "Yellow Top"], "Existing looks are kept")

    def test_a_damaged_or_strange_package_is_refused(self):
        bad = self.root / "bad.cutroomstyle"
        for members, words in (({"manifest.json": "{}"}, "not a Cutroom style package"),
                               ({"manifest.json": json.dumps({"format": style_package.FORMAT, "version": 99}),
                                 "style.json": "{}"}, "newer Cutroom"),
                               ({"manifest.json": "{}", "../evil.txt": "x"}, "does not expect"),
                               ({"manifest.json": "{ broken"}, "damaged")):
            with zipfile.ZipFile(bad, "w") as archive:
                for name, text in members.items():
                    archive.writestr(name, text)
            with self.assertRaisesRegex(ValueError, words):
                style_package.read_package(bad)
        bad.write_bytes(b"not a zip")
        with self.assertRaisesRegex(ValueError, "not a Cutroom style package"):
            style_package.read_package(bad)


class LearnPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_learn_panel_")
        self.folder = Path(self.temporary.name) / "style_profiles"
        StyleProfileStore(self.folder).learn("Calm Bayan", reference(6.0))
        from learn_panel import LearnPanel
        self.panel = LearnPanel(lambda: StyleProfileStore(self.folder))

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_notes_mark_the_dna_settings_they_decide(self):
        editor = self.panel.dna_editor
        self.assertEqual(editor.labels["pace"].text(), "Pace")
        self.assertTrue(editor.overrides_note.isHidden())
        self.panel.notes.setPlainText("Fast cuts. No B-roll.")
        self.assertEqual(editor.labels["pace"].text(), "Pace (notes decide)")
        self.assertIn("Fast cuts.", editor.labels["pace"].toolTip())
        self.assertEqual(editor.labels["broll_share"].text(), "B-roll share (notes decide)")
        self.assertEqual(editor.labels["music_level"].text(), "Music level")
        self.assertIn("Your notes decide 2 settings", editor.overrides_note.text())

    def test_save_as_style_from_the_editor_keeps_the_old_style(self):
        editor = self.panel.dna_editor
        editor.controls["pace"].setValue(90)
        with patch.object(QInputDialog, "getText", return_value=("Fast Bayan", True)):
            editor.save_as_button.click()
        store = StyleProfileStore(self.folder)
        self.assertEqual(store.names(), ["Calm Bayan", "Fast Bayan"])
        self.assertEqual(len(store.versions("Calm Bayan")), 1)
        self.assertEqual(store.style_dna("Fast Bayan")["pace"], 90)
        self.assertEqual(self.panel.selected(), "Fast Bayan")
        self.assertIn("did not change", editor.message.text())

    def test_an_ai_proposal_is_shown_marked_and_not_saved(self):
        dna = dict(style_dna.defaults(), zoom_percent=20)
        self.panel.show_proposal("Calm Bayan", dna, {"zoom_percent": "Zoom in 20 %"})
        self.assertEqual(self.panel.dna_editor.dna()["zoom_percent"], 20)
        self.assertEqual(self.panel.dna_editor.labels["zoom_percent"].text(), "Zoom amount (notes decide)")
        self.assertIn("Nothing is saved yet", self.panel.dna_editor.message.text())
        self.assertEqual(len(StyleProfileStore(self.folder).versions("Calm Bayan")), 1)

    def test_the_references_dialog_counts_limits_and_notes(self):
        from learn_panel import ReferencesDialog
        dialog = ReferencesDialog(existing=["Calm Bayan"])
        ok = dialog.buttons.button(dialog.buttons.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())
        self.assertEqual(dialog.add_files(dialog.videos, [f"C:/v/{i}.mp4" for i in range(3)], 25), 0)
        dialog.name_edit.setText("Calm Bayan")
        self.assertIn("10-15 videos give a steadier style", dialog.count_note.text())
        self.assertIn("becomes its new version", dialog.count_note.text())
        self.assertTrue(ok.isEnabled())
        self.assertEqual(dialog.add_files(dialog.videos, [f"C:/v/{i}.mp4" for i in range(30)], 25), 5)
        self.assertEqual(dialog.videos.count(), 25)
        self.assertIn("Enough for a steady style", dialog.count_note.text())
        dialog.instructions.setPlainText("No B-roll.")
        self.assertEqual(dialog.values()[0], "Calm Bayan")
        self.assertEqual(len(dialog.values()[1]), 25)
        self.assertEqual(dialog.values()[3], "No B-roll.")
        dialog.deleteLater()

    def test_the_fonts_list_shows_warnings_and_filters(self):
        from learn_panel import FontsDialog
        rows = [{"family": "Open Test Sans", "files": ["a.ttf"], "shareable": True, "warning": False,
                 "words": "SIL Open Font License: may be shared.", "alternative": ""},
                {"family": "Closed Test", "files": [], "shareable": False, "warning": True,
                 "words": "Licence not known.", "alternative": "Noto Sans"}]
        dialog = FontsDialog(rows)
        self.assertEqual(dialog.table.item(1, 1).text(), "Warning")
        self.assertEqual(dialog.table.item(0, 1).text(), "May be shared")
        dialog.only_warnings.setChecked(True)
        self.assertEqual([dialog.table.isRowHidden(i) for i in range(2)], [True, False])
        dialog.only_warnings.setChecked(False)
        dialog.search.setText("open")
        self.assertEqual([dialog.table.isRowHidden(i) for i in range(2)], [False, True])
        dialog.deleteLater()


class LearnMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_learn_menu_")
        self.root = Path(self.temporary.name)
        from main_window import MainWindow
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.reports = []
        self.window._report = lambda title, lines: self.reports.append((title, lines))
        self.window._start_job = lambda work, done, _label, _kind: done(work(threading.Event(), lambda *a: None))

    def tearDown(self):
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_the_learn_menu_learns_exports_and_imports(self):
        texts = [action.text() for action in self.window.menuBar().actions()
                 if action.text() == "Learn"][0:1]
        self.assertEqual(texts, ["Learn"])
        videos = [self.root / "a.mp4", self.root / "b.mp4"]
        result = {"per_video": {"a.mp4": measured_reference(2.0, "a.mp4"), "b.mp4": measured_reference(2.2, "b.mp4")},
                  "looks": {},
                  "failures": {}, "picture_failures": {},
                  "report": [{"file": "a.mp4", "kind": "video", "ok": True, "measured": "20 shots"},
                             {"file": "b.mp4", "kind": "video", "ok": True, "measured": "20 shots"}]}
        with patch("learn_panel.ReferencesDialog.exec", return_value=QDialog.DialogCode.Accepted), \
                patch("learn_panel.ReferencesDialog.values",
                      return_value=("Bayan", [str(v) for v in videos], [], "No B-roll.")), \
                patch("style_references.learn", return_value=result) as learn:
            self.window.learn_style_from_references()
        learn.assert_called_once()
        self.assertFalse(learn.call_args.kwargs["showcase"], "The showcase tick was not set")
        title, lines = self.reports[-1]
        self.assertEqual(title, "Learned 'Bayan' (version 1)")
        text = "\n".join(lines)
        self.assertIn("10-15 videos give a steadier style", text)
        self.assertIn("a.mp4 (video): 20 shots", text)
        store = self.window._style_store()
        self.assertEqual(store.notes("Bayan"), "No B-roll.")
        # Request 109: the style learned from the videos is also a playbook the edit brain follows.
        self.assertIn("The edit brain can now use this style: say 'edit like Bayan'.", text)
        import style_teacher
        library = style_teacher.TaughtStyles(self.root / "appdata" / "styles")
        self.assertEqual(library.names(), ["Bayan"])
        self.assertEqual(library.match("edit like bayan"), "Bayan")
        self.assertEqual(library.get("Bayan")["playbook"]["reference"]["videos"], 2)
        self.assertEqual(store.active("Bayan")["profile"]["reference_style"]["videos"], 2)
        target = self.root / "shared.cutroomstyle"
        with patch("main_window.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            self.window.export_style_package("Bayan")
        self.assertTrue(target.is_file())
        self.assertIn("no caption look with its own font", "\n".join(self.reports[-1][1]))
        with patch("main_window.QFileDialog.getOpenFileName", return_value=(str(target), "")), \
                patch.object(QInputDialog, "getText", return_value=("Bayan from Ali", True)):
            self.window.import_style_package()
        self.assertEqual(store.names(), ["Bayan", "Bayan from Ali"])
        self.assertEqual(self.reports[-1][1][0], "Imported as the style 'Bayan from Ali'.")

    def test_reading_notes_with_ai_follows_the_video_mode(self):
        store = self.window._style_store()
        store.learn("Calm", reference(6.0))
        store.set_notes("Calm", "Zoom in 20 % on punchlines.")
        controller = self.window.auto_edit
        provider = Mock()
        provider.complete_json.return_value = {"settings": {"zoom_percent": 20}, "why": {"zoom_percent": "20 %"}}
        claude = {"provider": "claude", "model": "claude-opus-5-5", "endpoint": ""}
        with patch.object(controller, "video_mode", return_value=("paid", 1.0)), \
                patch.object(controller.settings, "routed_choice", return_value=claude) as routed, \
                patch.object(controller, "_consent", return_value=True), \
                patch.object(controller, "_made", return_value=provider) as made:
            self.window.read_style_notes_with_ai("Calm")
        routed.assert_called_once_with("style", "paid")
        made.assert_called_once_with("style", claude)
        self.assertEqual(self.window.learn_panel.dna_editor.dna()["zoom_percent"], 20)
        self.assertEqual(len(store.versions("Calm")), 1, "Shown, not saved")
        provider.reset_mock()
        local = {"provider": "local", "model": "", "endpoint": "http://127.0.0.1:8735/v1"}
        with patch.object(controller, "video_mode", return_value=("local", 1.0)), \
                patch.object(controller.settings, "routed_choice", return_value=local), \
                patch("ai_local.installed", return_value=None), \
                patch.object(controller, "_made", return_value=provider) as made:
            self.window.read_style_notes_with_ai("Calm")
        made.assert_not_called()
        provider.complete_json.assert_not_called()
        self.assertIn("word rules", self.window.learn_panel.dna_editor.message.text())
        self.assertEqual(self.window.learn_panel.dna_editor.labels["zoom_percent"].text(), "Zoom amount (notes decide)")

    def test_the_fonts_list_opens_with_every_installed_font(self):
        shown = []
        with patch("learn_panel.FontsDialog.exec", lambda dialog: shown.append(dialog.rows) or 0):
            self.window.show_font_licences()
        from PySide6.QtGui import QFontDatabase
        self.assertEqual(len(shown[0]), len(set(QFontDatabase.families())))


if __name__ == "__main__":
    unittest.main()
