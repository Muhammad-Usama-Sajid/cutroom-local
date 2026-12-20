"""The Publishing panel with a stand-in logic and a stand-in api: no real host, no publishing.py, no network.

The stand-in logic (FakePub) follows docs/PUBLISHING.md and the panel's brief: ``platforms``, ``set_client``,
``sign_in``, ``sign_out``, ``targets``, ``prepare``, ``chapters_text``, ``credits_text``, ``write_with_model``,
``suggested_frames``, ``frame``, ``check``, ``publish``, ``packages``, ``retry``, ``remove`` and ``PublishError``; it
records every call. The stand-in api follows docs/EXTENSION_API_V2.md as far as the panel uses it: ``run_job`` (runs
the work at once, on this thread), ``show_status``, ``data_dir``, ``settings``, ``playhead_ms``, ``open_url``,
``log``.

Run from the repository root (the file runs as a script too, so the package folder needs no __init__ here):

    $env:QT_QPA_PLATFORM='offscreen'
    .\\.venv\\Scripts\\python.exe -B extensions/publishing/tests/test_panel.py
"""

from __future__ import annotations

from copy import deepcopy
import datetime
import importlib.util
import logging
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]


def tiny_png() -> bytes:
    """A valid 1x1 PNG (QPixmap reads it without complaint)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x15\x18\x1d")) + chunk(b"IEND", b""))


PNG = tiny_png()


def load_module(name: str):
    """Load a file of the package as the extension's own loader does."""
    full = f"cutroom_extension_publishing.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


panel_module = load_module("panel")

PLATFORMS = [
    {"id": "youtube", "title": "YouTube", "signed_in": True, "needs_client": False,
     "accounts": [{"id": "UC1", "title": "Haider Cooks"}, {"id": "UC2", "title": "Haider Travels"}],
     "limits": {"title": "100 characters", "description": "5000 characters", "tags": "500 characters in all"}},
    {"id": "tiktok", "title": "TikTok", "signed_in": False, "needs_client": True, "accounts": [],
     "limits": {"caption": "2200 characters with the hashtags", "length": "10 minutes"}},
    {"id": "folder", "title": "Folder", "signed_in": True, "needs_client": False, "accounts": [], "limits": {}},
]
TARGETS = ["YouTube 1080p", "YouTube 4K", "Shorts / TikTok 1080x1920"]
CHAPTERS = "0:00 Intro\n0:05 The sauce\n0:12 Serving"
CREDITS = "Music: Morning Light by Ana (CC BY 4.0)\nPhoto: Old harbour by Bo, via Wikimedia Commons"
LOUDNESS = {"id": "loudness", "check": "loudness", "message": "The loudness is -19.2 LUFS; YouTube plays at -14",
            "fix": "Auto Edit's audio.normalize_loudness brings it to -14 LUFS", "at_ms": None, "overridable": True}
SPELLING = {"id": "spelling-1", "check": "spelling", "message": "The caption says 'recieve'; it is 'receive'",
            "fix": "The Captions panel's Find and Replace", "at_ms": 4200, "overridable": True}
POLICY = {"id": "policy", "check": "policy", "message": "The content policy refused the export at 0:07",
          "fix": "Remove the clip the policy names", "at_ms": 7000, "overridable": False}


# ----------------------------------------------------------------------------- the stand-ins
class PublishError(ValueError):
    """What the real logic raises for a refusal (a sentence the owner can read)."""


class FakePub:
    PublishError = PublishError

    def __init__(self):
        self.platform_list = deepcopy(PLATFORMS)
        self.package_list: list[dict] = []
        self.calls: dict[str, list] = {name: [] for name in (
            "set_client", "sign_in", "sign_out", "prepare", "write_with_model", "frame", "check", "publish", "retry",
            "remove")}
        self.chapters = CHAPTERS
        self.credits = CREDITS
        self.findings: list[dict] = []
        self.package_findings: list[dict] = []   # What a refused publish leaves in the package.
        self.prepare_error = ""
        self.publish_error = ""
        self.write_error = ""
        self.during_publish = None
        self.during_write = None
        self.cancel_seen = False
        self.counter = 0

    def _package(self, package_id):
        return next(package for package in self.package_list if package["id"] == package_id)

    def platforms(self):
        return deepcopy(self.platform_list)

    def set_client(self, platform_id, client_id, client_secret):
        self.calls["set_client"].append((platform_id, client_id, client_secret))
        next(record for record in self.platform_list if record["id"] == platform_id)["needs_client"] = False

    def sign_in(self, platform_id):
        self.calls["sign_in"].append(platform_id)
        account = {"id": "UC3", "title": "Haider Vlogs"}
        record = next(record for record in self.platform_list if record["id"] == platform_id)
        record["accounts"].append(account)
        record["signed_in"] = True
        return dict(account)

    def sign_out(self, platform_id, account_id):
        self.calls["sign_out"].append((platform_id, account_id))
        record = next(record for record in self.platform_list if record["id"] == platform_id)
        record["accounts"] = [account for account in record["accounts"] if account["id"] != account_id]
        record["signed_in"] = bool(record["accounts"])

    def targets(self):
        return list(TARGETS)

    def prepare(self, platform, options):
        self.calls["prepare"].append((platform, deepcopy(options)))
        if self.prepare_error:
            raise PublishError(self.prepare_error)
        self.counter += 1
        package = {"id": f"pkg-{self.counter}", "platform": platform, "title": options["title"] or "My Project",
                   "state": "draft", "privacy": options["privacy"], "url": "", "folder": ""}
        self.package_list.append(package)
        return deepcopy(package)

    def chapters_text(self):
        return self.chapters

    def credits_text(self):
        return self.credits

    def write_with_model(self, package_id):
        self.calls["write_with_model"].append(package_id)
        if self.during_write is not None:
            self.during_write()
        if self.write_error:
            raise PublishError(self.write_error)
        return {"title": "Pasta in ten minutes", "description": "A quick dinner for two.\n\n0:00 Intro",
                "tags": ["pasta", "quick dinner"]}

    def suggested_frames(self):
        return [1000, 4000, 8000]

    def frame(self, ms, out_png):
        self.calls["frame"].append((ms, Path(out_png)))
        Path(out_png).write_bytes(PNG)
        return Path(out_png)

    def check(self, package_id):
        self.calls["check"].append(package_id)
        self._package(package_id)["state"] = "checked"
        return deepcopy(self.findings)

    def publish(self, package_id, upload_anyway=(), progress=None, cancel=None):
        self.calls["publish"].append((package_id, list(upload_anyway)))
        package = self._package(package_id)
        progress(40, "Exporting the video...")
        if self.during_publish is not None:
            self.during_publish()
        if cancel.is_set():
            self.cancel_seen = True
            package["state"] = "failed"
            raise InterruptedError("Cancelled.")
        if self.publish_error:
            package.update(state="failed", error=self.publish_error, findings=deepcopy(self.package_findings))
            raise PublishError(self.publish_error)
        progress(100)
        if package["platform"] == "folder":
            package.update(state="uploaded", folder=f"C:/packages/{package_id}")
            return {"state": "uploaded", "id": package_id, "url": "", "folder": package["folder"]}
        package.update(state="uploaded", url=f"https://youtu.be/{package_id}")
        return {"state": "uploaded", "id": package_id, "url": package["url"], "folder": ""}

    def packages(self):
        return deepcopy(self.package_list)

    def retry(self, package_id):
        self.calls["retry"].append(package_id)
        package = self._package(package_id)
        package.update(state="uploaded", url=f"https://youtu.be/{package_id}", error="")
        return {"state": "uploaded", "id": package_id, "url": package["url"], "folder": ""}

    def remove(self, package_id):
        self.calls["remove"].append(package_id)
        self.package_list = [package for package in self.package_list if package["id"] != package_id]


class FakeSettings:
    """api.settings: get / set of JSON values."""

    def __init__(self):
        self.values: dict = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class FakeAPI:
    api_version = 2
    app_version = "0.5.0"

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.playhead_ms = 2000
        self.settings = FakeSettings()
        self.jobs: list[str] = []
        self.status: list[str] = []
        self.opened: list[str] = []
        self.stop_next_job = False   # The app's own cancel (as on closing).
        self.log = logging.getLogger("test.publishing")

    def show_status(self, text):
        self.status.append(text)

    def open_url(self, url):
        self.opened.append(url)

    def run_job(self, work, done, failed=None, label=""):
        """Runs the work at once (the tests have no worker thread)."""
        self.jobs.append(label)
        cancel = threading.Event()
        if self.stop_next_job:
            self.stop_next_job = False
            cancel.set()
        try:
            result = work(cancel, lambda value: None)
        except Exception as error:  # The app reports a failed job through failed(message).
            if failed is None:
                raise
            failed(str(error))
            return
        done(result)


# ----------------------------------------------------------------------------- tests
class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="publishing-panel-")
        self.root = Path(self.directory.name)
        self.api = FakeAPI(self.root / "data")
        self.pub = FakePub()
        self.panel = panel_module.PublishPanel(self.api, self.pub)
        self.opened = []
        self.panel.open_external = self.opened.append

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()
        self.directory.cleanup()

    def choose(self, combo, data):
        index = combo.findData(data)
        self.assertGreaterEqual(index, 0, f"{data} is in {combo.accessibleName()}")
        combo.setCurrentIndex(index)

    def items(self, combo) -> list:
        return [combo.itemText(index) for index in range(combo.count())]

    def queue_texts(self) -> list:
        return [self.panel.queue.item(row).text() for row in range(self.panel.queue.count())]

    def finding_texts(self) -> list:
        from PySide6.QtWidgets import QLabel
        return [label.text() for label in self.panel.findings_box.findChildren(QLabel)]

    def test_accounts_list_each_platform_with_sign_in_and_sign_out(self):
        rows = self.panel.account_rows
        self.assertEqual(sorted(rows), ["tiktok", "youtube"], "the folder package needs no account")
        youtube, tiktok = rows["youtube"], rows["tiktok"]
        self.assertEqual(self.items(youtube["combo"]), ["Haider Cooks", "Haider Travels"])
        self.assertTrue(youtube["sign_in"].isEnabled() and youtube["sign_out"].isEnabled())
        self.assertTrue(youtube["keys"].isHidden(), "YouTube has its app keys")
        self.assertFalse(tiktok["keys"].isHidden(), "TikTok needs the owner's app keys")
        self.assertFalse(tiktok["sign_in"].isEnabled())
        self.assertFalse(tiktok["sign_out"].isEnabled(), "no TikTok account to sign out of")
        self.assertEqual(self.panel.channel_combo.currentData(), "UC1", "the first channel is the default")

        self.panel.sign_in("youtube")
        self.assertEqual(self.pub.calls["sign_in"], ["youtube"])
        self.assertIn("Signing in to YouTube", self.api.jobs)
        self.assertEqual(self.items(self.panel.account_rows["youtube"]["combo"]),
                         ["Haider Cooks", "Haider Travels", "Haider Vlogs"])
        self.assertEqual(self.panel.channel_combo.currentData(), "UC3", "the new account becomes the channel")
        self.assertEqual(self.panel.status.text(), "Signed in to YouTube as Haider Vlogs.")

        self.panel.account_rows["youtube"]["combo"].setCurrentIndex(1)
        self.panel.sign_out("youtube")
        self.assertEqual(self.pub.calls["sign_out"], [("youtube", "UC2")])
        self.assertEqual(self.items(self.panel.account_rows["youtube"]["combo"]), ["Haider Cooks", "Haider Vlogs"])
        self.assertEqual(self.panel.status.text(),
                         "Signed out of YouTube (Haider Travels); its tokens on this PC are deleted.")
        self.assertEqual(self.api.status[-1], self.panel.status.text())

        self.panel.sign_in("tiktok")
        self.assertEqual(self.pub.calls["sign_in"], ["youtube"], "no sign-in without the app keys")
        self.assertIn("Set up the app keys for TikTok first", self.panel.status.text())

    def test_the_app_keys_dialog_saves_through_set_client(self):
        from PySide6.QtWidgets import QLineEdit
        dialog = panel_module.AppKeysDialog(self.panel._platform("tiktok"), self.panel)
        try:
            self.assertEqual(dialog.id_label, "Client key")
            self.assertIn("your own app on TikTok for Developers", dialog.note.text())
            self.assertIn("kept on this PC", dialog.note.text())
            self.assertEqual(dialog.client_secret.echoMode(), QLineEdit.EchoMode.Password)
            dialog.client_id.setText(" key-1 ")
            dialog.client_secret.setText(" s3cret ")
            self.assertEqual(dialog.values(), ("key-1", "s3cret"))
        finally:
            dialog.deleteLater()
        youtube = panel_module.AppKeysDialog(self.panel._platform("youtube"), self.panel)
        try:
            self.assertEqual(youtube.id_label, "Client id")
            self.assertIn("Google Cloud Console", youtube.note.text())
        finally:
            youtube.deleteLater()

        self.panel.set_up_keys("tiktok", "  ", "s3cret")
        self.assertEqual(self.pub.calls["set_client"], [])
        self.assertEqual(self.panel.status.text(), "Type the client key of your TikTok app registration first.")
        self.panel.set_up_keys("tiktok", " key-1 ", " s3cret ")
        self.assertEqual(self.pub.calls["set_client"], [("tiktok", "key-1", "s3cret")])
        row = self.panel.account_rows["tiktok"]
        self.assertTrue(row["sign_in"].isEnabled(), "Sign in comes on once the keys are saved")
        self.assertTrue(row["keys"].isHidden())
        self.assertEqual(self.panel.status.text(), "Saved the app keys for TikTok; you can sign in now.")

    def test_the_form_prepares_a_package_with_the_chosen_values(self):
        from PySide6.QtCore import QDate, QDateTime, QTime
        panel = self.panel
        self.assertEqual(self.items(panel.target_combo)[1:], TARGETS)
        self.choose(panel.platform_combo, "youtube")
        self.choose(panel.channel_combo, "UC2")
        self.choose(panel.target_combo, "YouTube 4K")
        panel.title_edit.setText("  Pasta night  ")
        panel.description_edit.setPlainText("A quick dinner.")
        panel.tags_edit.setText("pasta, dinner ,, Pasta, #Shorts")
        self.choose(panel.privacy_combo, "unlisted")
        self.assertFalse(panel.schedule_edit.isEnabled(), "Now is the default")
        panel.now_box.setChecked(False)
        self.assertTrue(panel.schedule_edit.isEnabled())
        panel.schedule_edit.setDateTime(QDateTime(QDate(2031, 3, 4), QTime(18, 30)))
        package_id = panel.prepare_package()
        schedule = datetime.datetime(2031, 3, 4, 18, 30).astimezone().isoformat(timespec="seconds")
        self.assertEqual(self.pub.calls["prepare"], [("youtube", {
            "title": "Pasta night", "description": "A quick dinner.", "tags": ["pasta", "dinner", "#Shorts"],
            "privacy": "unlisted", "schedule": schedule, "target": "YouTube 4K", "thumbnail_ms": 2000,
            "thumbnail_path": "", "channel": "UC2"})])
        self.assertEqual(package_id, "pkg-1")
        self.assertEqual(self.queue_texts(), ["Pasta night - YouTube: draft"])

        self.choose(panel.platform_combo, "folder")
        self.assertEqual(self.items(panel.channel_combo), ["Not needed for this platform"])
        self.assertFalse(panel.channel_combo.isEnabled())
        self.assertFalse(panel.platform_hint.isHidden())
        self.assertEqual(panel.form_values()[1]["channel"], "")

    def test_the_package_is_reused_while_the_form_is_unchanged_and_a_past_schedule_is_refused(self):
        from PySide6.QtCore import QDateTime
        panel = self.panel
        panel.title_edit.setText("Pasta night")
        first = panel.prepare_package()
        self.assertEqual(panel.prepare_package(), first)
        self.assertEqual(len(self.pub.calls["prepare"]), 1, "nothing changed: the same package")
        panel.title_edit.setText("Pasta night, take two")
        second = panel.prepare_package()
        self.assertNotEqual(second, first)
        self.assertEqual(self.pub.calls["remove"], [first], "the unsent draft of before is replaced")
        self.assertEqual(self.queue_texts(), ["Pasta night, take two - YouTube: draft"])

        panel.now_box.setChecked(False)
        panel.schedule_edit.setDateTime(QDateTime.currentDateTime().addSecs(-3600))
        self.assertEqual(panel.prepare_package(), "")
        self.assertEqual(panel.status.text(), "The schedule is in the past: choose a later time, or tick Now.")
        self.assertEqual(len(self.pub.calls["prepare"]), 2)

    def test_insert_chapters_and_credits_at_the_cursor(self):
        from PySide6.QtGui import QTextCursor
        edit = self.panel.description_edit
        edit.setPlainText("A quick dinner.")
        edit.moveCursor(QTextCursor.MoveOperation.End)
        self.panel.insert_chapters()
        self.assertEqual(edit.toPlainText(), f"A quick dinner.\n\n{CHAPTERS}")
        self.assertEqual(self.panel.status.text(), "Inserted 3 chapter lines into the description.")
        self.panel.insert_credits()
        self.assertEqual(edit.toPlainText(), f"A quick dinner.\n\n{CHAPTERS}\n\n{CREDITS}")
        self.assertEqual(self.panel.status.text(), "Inserted 2 credit lines into the description.")
        edit.moveCursor(QTextCursor.MoveOperation.Start)
        self.panel.insert_chapters()
        self.assertTrue(edit.toPlainText().startswith(f"{CHAPTERS}\n\nA quick dinner."), "a blank line after it")

        edit.setPlainText("Pasta " + chr(0x1F35D) + " night.\nSecond line.")
        edit.moveCursor(QTextCursor.MoveOperation.End)
        self.panel.insert_credits()
        self.assertEqual(edit.toPlainText(), "Pasta " + chr(0x1F35D) + f" night.\nSecond line.\n\n{CREDITS}",
                         "an emoji before the cursor changes nothing")

        before = edit.toPlainText()
        self.pub.chapters = ""
        self.pub.credits = ""
        self.panel.insert_chapters()
        self.assertIn("no markers", self.panel.status.text())
        self.panel.insert_credits()
        self.assertEqual(self.panel.status.text(), "No asset in this project needs a credit line.")
        self.assertEqual(edit.toPlainText(), before)

    def test_write_with_the_model_fills_the_fields_for_editing(self):
        panel = self.panel
        panel.title_edit.setText("Draft")
        busy = []
        self.pub.during_write = lambda: busy.append((panel.check_button.isEnabled(), panel.publish_button.isEnabled(),
                                                     panel.write_button.isEnabled()))
        panel.write_with_model()
        self.assertEqual(busy, [(False, False, False)], "Check and Publish wait for the model's text")
        self.assertTrue(panel.publish_button.isEnabled() and panel.write_button.isEnabled())
        self.assertEqual(self.pub.calls["write_with_model"], ["pkg-1"])
        self.assertIn("Writing with the model", self.api.jobs)
        self.assertEqual(panel.title_edit.text(), "Pasta in ten minutes")
        self.assertEqual(panel.description_edit.toPlainText(), "A quick dinner for two.\n\n0:00 Intro")
        self.assertEqual(panel.tags_edit.text(), "pasta, quick dinner")
        self.assertEqual(panel.status.text(),
                         "The model wrote the title, the description and the tags: edit them here before you publish.")
        panel.title_edit.setText("Pasta in 10 minutes")
        panel.prepare_package()
        self.assertEqual(self.pub.calls["prepare"][-1][1]["title"], "Pasta in 10 minutes", "the edit is used")
        self.assertEqual(self.pub.calls["prepare"][-1][1]["tags"], ["pasta", "quick dinner"])

        self.pub.write_error = "No model is set up for Publishing: choose one in Auto Edit's settings."
        panel.write_with_model()
        self.assertEqual(panel.status.text(), self.pub.write_error)
        self.assertEqual(panel.title_edit.text(), "Pasta in 10 minutes", "a refusal leaves the form as it was")

    def test_the_thumbnail_choices(self):
        panel = self.panel
        self.assertFalse(panel.thumb_buttons[1].isEnabled(), "no suggested frame before they are shown")
        self.assertEqual(panel.thumbnail_choice(), (2000, ""), "the frame at the playhead by default")
        panel.load_frames()
        self.assertIn("Rendering the frames", self.api.jobs)
        self.assertEqual([ms for ms, _path in self.pub.calls["frame"]], [2000, 1000, 4000, 8000])
        self.assertEqual({path.parent for _ms, path in self.pub.calls["frame"]}, {self.api.data_dir / "frames"})
        self.assertTrue(all(not button.icon().isNull() for button in panel.thumb_buttons[:4]), "small pictures")
        self.assertTrue(panel.thumb_buttons[3].isEnabled())
        self.assertEqual(panel.thumb_buttons[2].toolTip(), "The frame suggested: 0:04.")
        panel.thumb_buttons[2].click()
        self.assertEqual(panel.thumbnail_choice(), (4000, ""))
        self.assertEqual(panel.form_values()[1]["thumbnail_ms"], 4000)

        panel.choose_picture(str(self.root / "missing.png"))
        self.assertEqual(panel.status.text(), "The picture missing.png is not there.")
        self.assertTrue(panel.thumb_buttons[panel_module.PICTURE_ID].isHidden())
        picture = self.root / "cover.png"
        picture.write_bytes(PNG)
        panel.choose_picture(str(picture))
        button = panel.thumb_buttons[panel_module.PICTURE_ID]
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isChecked())
        self.assertEqual(panel.picture_label.text(), "cover.png")
        options = panel.form_values()[1]
        self.assertEqual((options["thumbnail_ms"], options["thumbnail_path"]), (None, str(picture)))
        panel.thumb_buttons[0].click()
        self.assertEqual(panel.thumbnail_choice(), (2000, ""), "the playhead's time when the frames were shown")

    def test_check_lists_the_findings_with_upload_anyway_boxes_but_none_for_the_policy(self):
        self.pub.findings = [LOUDNESS, SPELLING, POLICY]
        self.panel.title_edit.setText("Pasta night")
        self.panel.check()
        self.assertEqual(self.pub.calls["check"], ["pkg-1"])
        self.assertIn("Checking the package", self.api.jobs)
        self.assertEqual(sorted(self.panel.override_boxes), ["loudness", "spelling-1"])
        texts = self.finding_texts()
        self.assertIn("The loudness is -19.2 LUFS; YouTube plays at -14.", texts)
        self.assertIn("Fix: Auto Edit's audio.normalize_loudness brings it to -14 LUFS.", texts)
        self.assertIn("At 0:04: The caption says 'recieve'; it is 'receive'.", texts)
        self.assertIn("The content policy's refusal cannot be overridden.", texts)
        names = [box.accessibleName() for box in self.panel.override_boxes.values()]
        self.assertFalse(any("content policy" in name for name in names), "no box for the policy")
        self.assertIn("3 findings to look at", self.panel.findings_summary.text())
        self.assertEqual(self.panel.status.text(), "The check found 3 things to look at; each has its fix below.")
        self.assertEqual(self.queue_texts(), ["Pasta night - YouTube: checked"])
        self.assertFalse(self.panel.working.isVisibleTo(self.panel), "the working line goes when the check ends")

    def test_publish_refuses_while_a_finding_is_not_overridden_and_passes_upload_anyway(self):
        panel = self.panel
        self.pub.findings = [LOUDNESS, SPELLING]
        panel.title_edit.setText("Pasta night")
        panel.check()
        panel.publish(notice_answer=True)
        self.assertEqual(self.pub.calls["publish"], [])
        self.assertEqual(panel.status.text(),
                         "Not published: The loudness is -19.2 LUFS; YouTube plays at -14. Fix it and press Check "
                         "again, or tick Upload anyway for it. 2 findings are still open.")
        panel.override_boxes["loudness"].setChecked(True)
        panel.publish(notice_answer=True)
        self.assertEqual(self.pub.calls["publish"], [])
        self.assertIn("'recieve'", panel.status.text())
        panel.override_boxes["spelling-1"].setChecked(True)
        self.assertIn("ticked Upload anyway", panel.findings_summary.text())
        panel.publish(notice_answer=True)
        self.assertEqual(self.pub.calls["publish"], [("pkg-1", ["loudness", "spelling-1"])])
        self.assertEqual(len(self.pub.calls["prepare"]), 1, "the checked package is the one published")
        self.assertIn("Exporting and publishing", self.api.jobs)
        self.assertEqual(panel.status.text(), "Published 'Pasta night' to YouTube as a private video; Open on the "
                                              "platform shows it (https://youtu.be/pkg-1).")
        self.assertEqual(self.queue_texts(), ["Pasta night - YouTube: uploaded (private)"])
        self.assertTrue(panel.open_platform_button.isEnabled(), "the published package is chosen in the queue")

        self.pub.findings = [POLICY]
        panel.title_edit.setText("Another video")
        panel.check()
        self.assertEqual(panel.override_boxes, {})
        panel.publish(notice_answer=True)
        self.assertEqual(len(self.pub.calls["publish"]), 1)
        self.assertEqual(panel.status.text(), "Not published: The content policy refused the export at 0:07. This "
                                              "finding cannot be overridden: fix it, then check again.")

    def test_cancel_during_publish(self):
        panel = self.panel
        self.choose(panel.platform_combo, "folder")
        seen = {}

        def press_cancel():
            seen.update(percent=panel.progress.value(), status=panel.status.text(),
                        working=panel.working.isVisibleTo(panel), cancel=panel.cancel_button.isEnabled(),
                        publish=panel.publish_button.isEnabled(), check=panel.check_button.isEnabled())
            panel.cancel_button.click()

        self.pub.during_publish = press_cancel
        panel.publish()
        self.assertEqual(seen, {"percent": 40, "status": "Exporting the video...", "working": True, "cancel": True,
                                "publish": False, "check": False})
        self.assertTrue(self.pub.cancel_seen, "the logic saw the cancel")
        self.assertEqual(panel.status.text(), "Cancelled: nothing more is sent. The package stays in the queue; "
                                              "Retry starts it again.")
        self.assertFalse(panel.working.isVisibleTo(panel))
        self.assertTrue(panel.publish_button.isEnabled())
        self.assertEqual(self.queue_texts(), ["My Project - Folder: failed"])

        self.pub.during_publish = None
        self.pub.cancel_seen = False
        self.api.stop_next_job = True   # The app stops the job (closing): the same flag reads it.
        panel.publish()
        self.assertTrue(self.pub.cancel_seen)
        self.assertIn("Cancelled", panel.status.text())

    def test_the_queue_shows_states_with_retry_and_the_open_buttons(self):
        folder = self.root / "packages" / "2026-11-07-folder-hand-post"
        folder.mkdir(parents=True)
        self.pub.package_list = [
            {"id": "pkg-a", "platform": "youtube", "title": "Old talk", "state": "failed", "url": "", "folder": "",
             "error": "The upload stopped: the network went away"},
            {"id": "pkg-b", "platform": "youtube", "title": "Pasta night", "state": "uploaded", "privacy": "private",
             "url": "https://youtu.be/b", "folder": ""},
            {"id": "pkg-c", "platform": "folder", "title": "Hand post", "state": "uploaded", "url": "",
             "folder": str(folder)}]
        panel = self.panel
        panel.refresh_queue()
        self.assertEqual(self.queue_texts(), ["Old talk - YouTube: failed",
                                              "Pasta night - YouTube: uploaded (private)",
                                              "Hand post - Folder: uploaded"])
        self.assertTrue(panel.queue_empty.isHidden())
        panel.queue.setCurrentRow(0)
        self.assertIn("The upload stopped: the network went away.", panel.queue.item(0).toolTip())
        self.assertTrue(panel.retry_button.isEnabled())
        self.assertFalse(panel.open_platform_button.isEnabled())
        panel.retry()
        self.assertEqual(self.pub.calls["retry"], ["pkg-a"], "retry takes the package id alone here")
        self.assertIn("Retrying the package", self.api.jobs)
        self.assertEqual(self.queue_texts()[0], "Old talk - YouTube: uploaded")
        self.assertIn("Published 'Old talk' to YouTube", panel.status.text())

        panel.queue.setCurrentRow(1)
        self.assertFalse(panel.retry_button.isEnabled(), "only a failed package is retried")
        panel.open_on_platform()
        self.assertEqual(self.api.opened, ["https://youtu.be/b"])
        panel.queue.setCurrentRow(2)
        self.assertFalse(panel.open_platform_button.isEnabled())
        panel.open_folder()
        self.assertEqual([url.toLocalFile() for url in self.opened], [folder.as_posix()])
        panel.remove_package()
        self.assertEqual(self.pub.calls["remove"], ["pkg-c"])
        self.assertEqual(len(self.queue_texts()), 2)
        self.assertEqual(panel.status.text(), "Removed 'Hand post' from the queue.")

    def test_the_first_publish_to_a_platform_shows_its_limits_and_the_private_only_rule_once(self):
        panel = self.panel
        asked = []
        panel.notice_dialog = lambda text: asked.append(text) or True
        panel.title_edit.setText("Pasta night")
        panel.publish()
        self.assertEqual(len(asked), 1)
        self.assertIn("- Title: 100 characters.", asked[0])
        self.assertIn("- Tags: 500 characters in all.", asked[0])
        self.assertIn("Until the YouTube Data API verification is done, YouTube keeps every upload private", asked[0])
        self.assertTrue(self.api.settings.get("first_publish_notice_youtube"))
        self.assertEqual(len(self.pub.calls["publish"]), 1)
        panel.title_edit.setText("Second video")
        panel.publish()
        self.assertEqual(len(asked), 1, "shown once per platform")
        self.assertEqual(len(self.pub.calls["publish"]), 2)

        panel.set_up_keys("tiktok", "key-1", "s3cret")
        self.choose(panel.platform_combo, "tiktok")
        panel.publish(notice_answer=False)
        self.assertEqual(len(self.pub.calls["publish"]), 2, "the owner stopped at the notice: nothing is sent")
        self.assertEqual(panel.status.text(), "Not published; nothing was sent to TikTok.")
        self.assertIn("the TikTok app audit", panel.last_notice)
        self.assertIsNone(self.api.settings.get("first_publish_notice_tiktok"), "asked again next time")

        panel.notice_dialog = lambda text: self.fail("the folder package has no notice")
        self.choose(panel.platform_combo, "folder")
        panel.publish()
        self.assertEqual(len(self.pub.calls["publish"]), 3)
        self.assertEqual(self.pub.calls["remove"], ["pkg-3"], "the TikTok draft was replaced by the folder one")
        self.assertIn("Wrote the upload package of 'Second video' to C:/packages/pkg-4", panel.status.text())

    def test_every_refusal_is_a_sentence_never_a_traceback(self):
        panel = self.panel
        self.choose(panel.platform_combo, "folder")
        self.pub.publish_error = "Sign in to YouTube again: the channel's sign-in was withdrawn."
        self.pub.package_findings = [LOUDNESS]
        panel.publish()
        self.assertEqual(panel.status.text(), self.pub.publish_error)
        self.assertEqual(self.api.status[-1], self.pub.publish_error)
        self.assertNotIn("Traceback", panel.status.text())
        self.assertEqual(sorted(panel.override_boxes), ["loudness"], "the refused package's findings are shown")
        self.assertEqual(self.queue_texts(), ["My Project - Folder: failed"])
        self.assertTrue(panel.publish_button.isEnabled())

        self.pub.prepare_error = "The export target 'YouTube 8K' is not one of the targets."
        panel.title_edit.setText("Changed")
        panel.check()
        self.assertEqual(panel.status.text(), self.pub.prepare_error)
        self.assertEqual(self.pub.calls["check"], [])

        self.pub.prepare_error = ""
        self.pub.publish_error = "the upload server answered 503"
        panel.publish()
        self.assertEqual(panel.status.text(), "Exporting and publishing failed: the upload server answered 503.")

    def test_the_small_helpers(self):
        self.assertEqual(panel_module.parse_tags(" a, b ,, A,\n#c "), ["a", "b", "#c"])
        self.assertEqual(panel_module.limit_lines({"summary": "Up to 10 minutes", "title": 1}), ["Up to 10 minutes."])
        self.assertTrue(panel_module.can_override(LOUDNESS))
        self.assertFalse(panel_module.can_override(dict(POLICY, overridable=True)), "never the content policy")
        self.assertNotIn("private", panel_module.notice_text({"id": "x", "title": "X", "private_only": False}))
        received = {}

        def plain(package_id):
            received["plain"] = package_id

        def flexible(package_id, progress=None, cancel=None):
            received["flexible"] = (package_id, progress, cancel)

        panel_module.call_with_optional(plain, "pkg-1", progress=1, cancel=2)
        panel_module.call_with_optional(flexible, "pkg-2", progress=1, cancel=2)
        self.assertEqual(received, {"plain": "pkg-1", "flexible": ("pkg-2", 1, 2)})
        job_event = threading.Event()
        flag = panel_module.CancelFlag()
        flag.job_event = job_event
        self.assertFalse(flag.is_set())
        job_event.set()
        self.assertTrue(flag.is_set(), "the app's own cancel counts")

    def test_the_panel_fits_at_360_px(self):
        panel = self.panel
        panel.load_frames()
        panel.choose_picture(str(self._picture()))
        self.pub.findings = [LOUDNESS, SPELLING, POLICY]
        panel.check()
        panel.resize(360, 900)
        self.app.processEvents()
        self.assertLessEqual(panel.minimumSizeHint().width(), 360)
        self.assertLessEqual(panel.content.minimumSizeHint().width()
                             + panel.scroll.verticalScrollBar().sizeHint().width(), 360)

    def _picture(self) -> Path:
        picture = self.root / "cover.png"
        picture.write_bytes(PNG)
        return picture


class LogicCallsTests(unittest.TestCase):
    """The three calls the logic offers that the panel makes since the coordinator joined the two halves:
    model_ready() on the UI thread before the model's job, refresh() of a re-used package, set_approved()."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="publishing-panel-logic-")
        self.api = FakeAPI(Path(self.directory.name) / "data")
        pub = self.pub = FakePub()
        pub.log = []
        pub.ready_error = ""
        pub.model_ready = lambda: (pub.log.append(("model_ready", threading.current_thread() is
                                                   threading.main_thread())),
                                   pub.ready_error and (_ for _ in ()).throw(PublishError(pub.ready_error)))
        pub.refresh = lambda package_id: pub.log.append(("refresh", package_id))

        def set_approved(ident, approved):
            pub.log.append(("set_approved", ident, approved))
            for record in pub.platform_list:
                if record["id"] == ident:
                    record["private_only"] = not approved
        pub.set_approved = set_approved
        self.panel = panel_module.PublishPanel(self.api, pub)

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()
        self.directory.cleanup()

    def test_the_model_is_made_on_the_ui_thread_first_and_a_refusal_stops_the_job(self):
        self.panel.write_with_model()
        self.assertEqual(self.pub.log[0], ("model_ready", True))
        self.assertEqual(len(self.pub.calls["write_with_model"]), 1)
        self.pub.ready_error = "Cutroom asked before sending text to Gemini, and you said no."
        self.panel.write_with_model()
        self.assertEqual(len(self.pub.calls["write_with_model"]), 1, "No job after a refusal")
        self.assertEqual(self.panel.status.text(), self.pub.ready_error)

    def test_a_reused_package_is_read_again_from_the_project(self):
        first = self.panel.prepare_package()
        self.assertNotIn(("refresh", first), self.pub.log, "A new package is read fresh anyway")
        again = self.panel.prepare_package()
        self.assertEqual(again, first)
        self.assertIn(("refresh", first), self.pub.log)

    def test_the_approved_switch_sets_the_platform_and_redraws_its_row(self):
        row = next(row for ident, row in self.panel.account_rows.items() if ident != "folder")
        ident = next(ident for ident in self.panel.account_rows if ident != "folder")
        self.assertFalse(row["approved"].isChecked(), "Private only until the owner says the app is approved")
        row["approved"].setChecked(True)
        self.app.processEvents()
        self.assertIn(("set_approved", ident, True), self.pub.log)
        self.assertTrue(self.panel.account_rows[ident]["approved"].isChecked())
        self.assertIn("uploads may be public now", self.panel.status.text())


if __name__ == "__main__":
    unittest.main()
