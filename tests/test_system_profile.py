"""Hardware detection that recommends local models (owner's decisions S04 and 24).

- system_profile reads the processor (name, cores), memory (total, free) and the graphics adapters with their own
  video memory (DXGI through ctypes; PowerShell's CIM when DXGI cannot be asked), once per run.
- ai_local says for every model its download size, the memory it uses and its limits, and in plain words when it
  does not suit the PC: the owner's 8 GB laptop with Qwen3-VL 4B installed (13 November) is warned about.
- Set Up Local AI shows the recommendation with an Advanced button for a manual choice; a model that does not suit
  the PC is marked and warned about, and nothing is downloaded without the owner pressing Download and Install (a
  model that does not suit the PC is asked about once more).
No model is downloaded and no server is asked: the install is a mocked signal.
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

import ai_local
import system_profile

# The owner's laptop (13 November 2026): 7.8 GB, Intel UHD Graphics 620 sharing the PC's memory.
OWNER_PC = {"memory_gb": 7.8, "free_memory_gb": 2.0, "graphics_card": False, "vram_gb": 0.12,
            "adapters": ["Intel(R) UHD Graphics 620"], "recommended": "qwen3-4b", "vision_recommended": None,
            "build": "cpu", "summary": "Intel(R) Core(TM) i7-8665U (4 cores, 8 threads); 7.8 GB of memory"}
GAMING_PC = {"memory_gb": 32.0, "graphics_card": True, "vram_gb": 4.0, "adapters": ["NVIDIA GeForce RTX 3050"],
             "recommended": "qwen3-8b", "vision_recommended": "qwen3-vl-4b", "build": "vulkan", "summary": "big PC"}


class SystemProfileTests(unittest.TestCase):
    def setUp(self):
        system_profile.reset_for_tests()
        self.addCleanup(system_profile.reset_for_tests)

    def test_this_pc_is_read_and_kept_for_the_run(self):
        profile = system_profile.profile()
        self.assertTrue(profile["cpu"]["name"])
        self.assertGreater(profile["cpu"]["cores"], 0)
        self.assertGreaterEqual(profile["cpu"]["threads"], profile["cpu"]["cores"])
        self.assertGreater(profile["memory_gb"], 0)
        self.assertLessEqual(profile["free_memory_gb"], profile["memory_gb"])
        for item in profile["graphics"]:
            self.assertTrue(item["name"])
            self.assertGreaterEqual(item["vram_gb"], 0)
        with mock.patch.object(system_profile, "_read_graphics", side_effect=AssertionError("read twice")), \
                mock.patch.object(system_profile, "_read_cpu", side_effect=AssertionError("read twice")):
            again = system_profile.profile()  # Kept: only the memory is read again.
        self.assertEqual(again["cpu"], profile["cpu"])
        self.assertIn("GB of memory", system_profile.summary(again))

    def test_dxgi_first_then_cim(self):
        cards = [system_profile.card("NVIDIA GeForce RTX 3050", 4 * 1024 ** 3, 8 * 1024 ** 3, "NVIDIA"),
                 system_profile.card("Intel(R) UHD Graphics 620", 128 * 1024 ** 2, 4 * 1024 ** 3, "Intel")]
        with mock.patch.object(system_profile, "_dxgi_cards", return_value=cards), \
                mock.patch.object(system_profile, "_cim_cards", side_effect=AssertionError("not needed")):
            profile = system_profile.profile(refresh=True)
        self.assertEqual(profile["vram_gb"], 4.0)
        self.assertTrue(profile["graphics_card"])
        self.assertEqual([item["own_memory"] for item in profile["graphics"]], [True, False])
        self.assertIn("NVIDIA GeForce RTX 3050 (4.0 GB of its own)", system_profile.summary(profile))
        self.assertIn("Intel(R) UHD Graphics 620 (shares the PC's memory)", system_profile.summary(profile))
        with mock.patch.object(system_profile, "_dxgi_cards", side_effect=OSError("no DXGI")), \
                mock.patch.object(system_profile, "_cim_cards", return_value=cards[1:]) as cim:
            profile = system_profile.profile(refresh=True)
        cim.assert_called_once()
        self.assertFalse(profile["graphics_card"])

    def test_the_pc_check_uses_the_graphics_memory_for_the_build(self):
        small_card = [system_profile.card("NVIDIA GeForce GT 1030", 2 * 1024 ** 3, 0, "NVIDIA")]
        with mock.patch.object(system_profile, "_dxgi_cards", return_value=small_card), \
                mock.patch.object(ai_local, "memory_gb", return_value=(32.0, 20.0)):
            system_profile.profile(refresh=True)
            check = ai_local.pc_check()
        self.assertTrue(check["graphics_card"])
        self.assertEqual(check["vram_gb"], 2.0)
        self.assertEqual(check["recommended"], "qwen3-8b")
        self.assertEqual(check["build"], "cpu", "The 8B does not fit in a 2 GB card: the processor build")
        self.assertIn("NVIDIA GeForce GT 1030 (2.0 GB of its own)", check["summary"])
        self.assertIn("cores", check["summary"])
        self.assertEqual(set(check["advice"]), set(ai_local.MODELS))


class ModelAdviceTests(unittest.TestCase):
    def test_the_owners_laptop_with_qwen3_vl_4b_is_warned_plainly(self):
        advice = ai_local.fit("qwen3-vl-4b", OWNER_PC)
        self.assertEqual(advice["level"], "slow")
        warning = advice["warning"]
        self.assertIn("Qwen3-VL 4B (4-bit, sees pictures) is meant for PCs with 16 GB of memory and a graphics card",
                      warning)
        self.assertIn("This PC has 7.8 GB and no graphics card of its own", warning)
        self.assertIn("looking at frames takes minutes", warning)
        self.assertIn("Cutroom's face and scene detectors", warning)
        self.assertIn("For plans, Qwen3 4B (4-bit) suits this PC.", warning)

    def test_sizes_memory_and_limits(self):
        need = ai_local.model_need("qwen3-vl-4b")
        self.assertEqual(need["download_gb"], 2.7, "The model and its image encoder")
        self.assertGreater(need["running_gb"], need["download_gb"])
        self.assertEqual((need["pc_gb"], need["graphics_card"], need["vision"]), (16, True, True))
        text = ai_local.limits_text("qwen3-4b")
        self.assertIn("Download 2.3 GB.", text)
        self.assertIn("Uses about 3.3 GB of memory while it runs", text)
        self.assertIn("meant for PCs with 6 GB of memory or more", text)
        self.assertIn("reads up to 12,288 tokens at a time", text)

    def test_what_fits_and_what_does_not(self):
        self.assertEqual(ai_local.fit("qwen3-4b", OWNER_PC), {"level": "fits", "warning": ""})
        self.assertEqual(ai_local.fit("qwen3-1.7b", OWNER_PC)["level"], "fits")
        too_big = ai_local.fit("qwen3-8b", {"memory_gb": 7.8, "graphics_card": False})
        self.assertEqual(too_big["level"], "no")
        self.assertIn("will not fit on this PC", too_big["warning"])
        self.assertIn("Qwen3 4B (4-bit) suits this PC.", too_big["warning"])
        self.assertEqual(ai_local.fit("qwen3-vl-4b", GAMING_PC)["level"], "fits")
        card = ai_local.fit("qwen3-8b", GAMING_PC, "vulkan")
        self.assertEqual(card["level"], "no", "5.7 GB do not go into a 4 GB card")
        self.assertIn("card's own memory", card["warning"])
        self.assertEqual(ai_local.fit("qwen3-4b", GAMING_PC, "vulkan")["level"], "fits")
        self.assertEqual(ai_local.fit("qwen3-8b", {})["level"], "fits", "Unknown memory: nothing to warn about")
        # A check without "graphics_card" (an older caller) judges the card by the adapters' names.
        self.assertEqual(ai_local.fit("qwen3-vl-2b", {"memory_gb": 14.0, "adapters": ["AMD Radeon RX 6600"]})["level"],
                         "fits")


class LocalSetupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, check, current=None):
        from ai_local_ui import LocalSetupDialog
        dialog = LocalSetupDialog(check, current)
        self.addCleanup(dialog.deleteLater)
        self.sent = []
        dialog.installRequested.connect(lambda *values: self.sent.append(values))
        return dialog

    def test_the_recommendation_with_size_memory_and_limits_and_advanced_for_a_manual_choice(self):
        dialog = self.dialog(OWNER_PC)
        self.assertIn("Recommended for this PC for 8 GB of memory: Qwen3 4B (4-bit).", dialog.advice_label.text())
        self.assertIn("needs 12 GB of memory and a graphics card", dialog.advice_label.text())
        self.assertTrue(dialog.manual.isHidden(), "The manual choice waits behind Advanced")
        self.assertEqual(dialog.choice(), ("qwen3-4b", "cpu"))
        self.assertIn("Download 2.3 GB.", dialog.details.text())
        self.assertTrue(dialog.warning.isHidden())
        labels = [dialog.model.itemText(index) for index in range(dialog.model.count())]
        self.assertIn("Qwen3 8B (4-bit) - 4.7 GB (will not fit on this PC)", labels)
        self.assertIn("Qwen3-VL 4B (4-bit, sees pictures) - 2.7 GB (too large for this PC: slow)", labels)
        self.assertIn("Qwen3 4B (4-bit) - 2.3 GB (recommended for this PC)", labels)
        dialog.advanced_button.setChecked(True)
        self.assertFalse(dialog.manual.isHidden())
        dialog.model.setCurrentIndex(dialog.model.findData("qwen3-8b"))
        self.assertFalse(dialog.warning.isHidden())
        self.assertTrue(dialog.warning.text().startswith("Warning: Qwen3 8B (4-bit) will not fit on this PC"))
        dialog.advanced_button.setChecked(False)
        self.assertEqual(dialog.choice(), ("qwen3-4b", "cpu"), "Back to the recommendation")
        self.assertTrue(dialog.warning.isHidden())

    def test_an_installed_model_that_does_not_suit_the_pc_is_warned_about(self):
        dialog = self.dialog(OWNER_PC, {"model_key": "qwen3-vl-4b", "build": "cpu"})
        self.assertEqual(dialog.status.text(), "Installed: Qwen3-VL 4B (4-bit, sees pictures).")
        self.assertFalse(dialog.installed_warning.isHidden())
        self.assertIn("The installed model: Qwen3-VL 4B (4-bit, sees pictures) is meant for PCs with 16 GB",
                      dialog.installed_warning.text())
        fine = self.dialog(OWNER_PC, {"model_key": "qwen3-4b", "build": "cpu"})
        self.assertTrue(fine.installed_warning.isHidden())

    def test_nothing_is_downloaded_without_the_owners_yes(self):
        dialog = self.dialog(OWNER_PC)
        dialog.advanced_button.setChecked(True)
        dialog.model.setCurrentIndex(dialog.model.findData("qwen3-vl-4b"))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            dialog._install()
        self.assertIn("Download and install Qwen3-VL 4B (4-bit, sees pictures) anyway?", asked.call_args[0][2])
        self.assertEqual(self.sent, [], "Declined: nothing downloaded")
        self.assertTrue(dialog.install_button.isEnabled())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog._install()
        self.assertEqual(self.sent, [("qwen3-vl-4b", "cpu")])
        other = self.dialog(OWNER_PC)
        with mock.patch.object(QMessageBox, "question", side_effect=AssertionError("asked for a model that fits")):
            other._install()
        self.assertEqual(self.sent[-1], ("qwen3-4b", "cpu"))

    def test_a_minimal_check_still_opens(self):
        dialog = self.dialog({"summary": "test PC", "recommended": "qwen3-4b", "build": "cpu"})
        self.assertEqual(dialog.choice(), ("qwen3-4b", "cpu"))
        self.assertTrue(dialog.card_button.isHidden())

    def test_an_install_on_the_processor_switches_to_the_graphics_card_in_one_click(self):
        """Audit of 14 November 2026: the owner's model was installed "cpu" on his old laptop and copied to one
        with an RTX 2060; the PC check now chooses the card."""
        card_pc = {**GAMING_PC, "vram_gb": 6.0, "adapters": ["Intel(R) UHD Graphics 630", "NVIDIA GeForce RTX 2060"],
                   "graphics": [{"name": "Intel(R) UHD Graphics 630", "vram_gb": 0.1, "own_memory": False},
                                {"name": "NVIDIA GeForce RTX 2060", "vram_gb": 6.0, "own_memory": True}]}
        dialog = self.dialog(card_pc, {"model_key": "qwen3-4b", "build": "cpu"})
        self.assertFalse(dialog.card_button.isHidden())
        self.assertIn("graphics card (NVIDIA GeForce RTX 2060, 6.0 GB of its own) runs it much faster",
                      dialog.card_note.text())
        self.assertIn("(37 MB, checked) and keeps the model", dialog.card_note.text())
        dialog.card_button.click()
        self.assertEqual(self.sent, [("qwen3-4b", "vulkan")], "The same model on the graphics-card build")
        self.assertFalse(dialog.card_button.isEnabled())
        dialog.finished_install("Done.", True)
        self.assertTrue(dialog.card_button.isHidden())
        for current in ({"model_key": "qwen3-4b", "build": "vulkan"}, None):
            self.assertTrue(self.dialog(card_pc, current).card_button.isHidden())
        self.assertTrue(self.dialog(OWNER_PC, {"model_key": "qwen3-4b", "build": "cpu"}).card_button.isHidden())

    def test_the_card_offer_closed_is_no_answer(self):
        from PySide6.QtCore import QTimer
        from ai_local_ui import CARD_OFFER, ask_use_card
        self.assertEqual(CARD_OFFER.format(card="NVIDIA GeForce RTX 2060, 6.0 GB of its own", size=37),
                         "Cutroom's own model plans on the processor on this PC, but the graphics card (NVIDIA "
                         "GeForce RTX 2060, 6.0 GB of its own) can run it many times faster. Download the "
                         "graphics-card version of llama.cpp (37 MB, checked) and use it? The model stays as it is.")
        QTimer.singleShot(50, lambda: QApplication.activeModalWidget().close())
        self.assertIsNone(ask_use_card(None, "the graphics card"))

    def test_model_settings_warns_about_a_vision_model_on_this_pc(self):
        import tempfile
        import ai_providers
        from auto_edit_ui import ModelSettingsDialog
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai_providers, "_pc_check", return_value=dict(OWNER_PC)):
            settings = ai_providers.AISettings(folder)
            settings.choose("vision", "local", "qwen3-vl-4b")
            dialog = ModelSettingsDialog(settings)
            self.addCleanup(dialog.deleteLater)
            note = dialog.vision_note.text()
        self.assertIn("Qwen3-VL 4B (4-bit, sees pictures) is meant for PCs with 16 GB of memory and a graphics card.",
                      note)
        self.assertIn("Warning: Qwen3-VL 4B (4-bit, sees pictures) is meant for PCs with 16 GB", note)
        self.assertIn("This PC has 7.8 GB and no graphics card of its own", note)


if __name__ == "__main__":
    unittest.main()
