"""The job queue (decisions P16 and Q21): order, states, the saved file and keeping Windows awake. No Qt here."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import job_queue
from job_queue import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, JobQueue, KeepAwake


def export_settings(name: str) -> dict:
    return {"values": {"path": f"C:/out/{name}", "quality": "Small File"}, "project": {"name": "Q"}}


class JobQueueTests(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-jobqueue-")
        self.path = Path(self._folder.name) / "queue.json"

    def tearDown(self):
        self._folder.cleanup()

    def saved(self) -> list[dict]:
        return json.loads(self.path.read_text(encoding="utf-8"))["items"]

    def test_every_change_is_saved_and_a_running_item_waits_again_after_a_restart(self):
        queue = JobQueue(self.path)
        first = queue.add("export", "Q -> one.mp4", export_settings("one.mp4"))
        second = queue.add("export", "Q -> two.mp4", export_settings("two.mp4"))
        self.assertEqual([item["status"] for item in self.saved()], ["waiting", "waiting"])
        queue.start(first)
        queue.set_progress(first, 40)
        self.assertEqual((self.saved()[0]["status"], self.saved()[0]["progress"]), ("running", 40))
        # Cutroom closed (or crashed) here. The next start:
        again = JobQueue(self.path)
        self.assertEqual([item["status"] for item in again.items], ["waiting", "waiting"])
        self.assertTrue(again.items[0]["interrupted"])
        self.assertEqual(again.items[0]["progress"], 0)
        self.assertEqual([item["title"] for item in again.interrupted], ["Q -> one.mp4"])
        self.assertIn("closed while this was running", again.items[0]["message"])
        self.assertEqual(self.saved()[0]["status"], "waiting", "The repaired state is written back")
        self.assertEqual(again.items[1]["id"], second["id"])
        self.assertEqual(again.items[1]["settings"], export_settings("two.mp4"))

    def test_states_order_and_owner_actions(self):
        queue = JobQueue(self.path)
        a, b, c = (queue.add("export", name, export_settings(name)) for name in ("a.mp4", "b.mp4", "c.mp4"))
        self.assertTrue(queue.move(c["id"], -1))
        self.assertEqual([item["title"] for item in queue.items], ["a.mp4", "c.mp4", "b.mp4"])
        self.assertFalse(queue.move(a["id"], -1), "The top item cannot move up")
        self.assertFalse(queue.move(b["id"], 1), "The last item cannot move down")
        self.assertEqual([item["title"] for item in self.saved()], ["a.mp4", "c.mp4", "b.mp4"])
        queue.start(a)
        self.assertFalse(queue.remove(a["id"]), "The running item is cancelled first, never removed")
        self.assertEqual(queue.summary(), "Queue: 1 of 3, 0 %")
        queue.set_progress(a, 40)
        self.assertEqual(queue.summary(), "Queue: 1 of 3, 40 %")
        self.assertEqual(queue.pause(), 2)
        self.assertIsNone(queue.next_waiting(), "Paused items wait for Resume")
        queue.fail(a, "Disk full")
        self.assertEqual((a["status"], a["error"]), ("failed", "Disk full"))
        self.assertEqual(queue.resume(), 2)
        self.assertIs(queue.next_waiting(), c)
        queue.start(c)
        self.assertEqual(queue.summary(), "Queue: 2 of 3, 0 %")
        queue.finish(c, "C:/out/c.mp4")
        self.assertEqual((c["status"], c["progress"]), ("done", 100))
        self.assertTrue(c["finished"] >= c["started"] >= c["added"])
        queue.cancel(b)
        self.assertEqual(queue.summary(), "", "Nothing runs: no status words")
        self.assertTrue(queue.retry(a["id"]))
        self.assertEqual((a["status"], a["error"]), ("waiting", ""))
        self.assertFalse(queue.retry(c["id"]), "Only a failed or cancelled item is retried")
        self.assertEqual(queue.clear_finished(), 2)
        self.assertEqual([item["title"] for item in self.saved()], ["a.mp4"])

    def test_a_broken_file_or_item_is_left_out_not_fatal(self):
        self.path.write_text("{ not json", encoding="utf-8")
        queue = JobQueue(self.path)
        self.assertEqual(queue.items, [])
        self.assertIn("could not be read", queue.load_error)
        good = {"id": "g", "kind": "export", "title": "ok", "settings": export_settings("ok.mp4"), "status": "done"}
        self.path.write_text(json.dumps({"version": 1, "items": [
            good, {"id": "x", "kind": "shutdown", "settings": {}},
            {"id": "y", "kind": "export", "settings": {"values": {}}}, "junk",
            dict(good, id="h", status="exploded", progress=900)]}), encoding="utf-8")
        queue = JobQueue(self.path)
        self.assertEqual([(item["id"], item["status"], item["progress"]) for item in queue.items],
                         [("g", "done", 0), ("h", "waiting", 0)])
        self.assertEqual(len(self.saved()), 2, "The dropped items are gone from the file too")
        with self.assertRaises(ValueError):
            queue.add("shutdown", "no", {})

    def test_keep_awake_asks_windows_once_and_lets_it_sleep_again(self):
        calls = []
        with patch.object(job_queue, "set_thread_execution_state", side_effect=lambda flags: calls.append(flags)):
            awake = KeepAwake()
            awake.hold()
            awake.hold()
            awake.release()
            awake.release()
        self.assertEqual(calls, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS])
        self.assertEqual(job_queue.WHEN_DONE, ("nothing", "close"), "Never a shutdown or sleep choice")


if __name__ == "__main__":
    unittest.main()
