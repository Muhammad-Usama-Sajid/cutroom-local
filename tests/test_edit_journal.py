"""The durable job journal of Complete Edit (edit_journal.py; plan v2 Phase C "Resumable Complete Edit"): a fake
stage runner that crashes at a chosen stage, then resumes and skips the finished stages (their input hash unchanged)
or runs them again (a changed media file); the transcribe stage's window bookkeeping; the prompt saved with the plan
stage; the 7-day cleanup of finished jobs. No Qt, no network, no model: everything is a fake in a temporary folder."""

import json
import os
from pathlib import Path
import tempfile
import unittest

import edit_journal
from edit_journal import (INLINE_BYTES, Journal, RecordingProvider, hash_of, media_hash, run_stage, stage_words,
                          transcribe_windows)

DAY = 86400.0
STAGES = ("probe", "transcribe", "plan", "check", "apply")


class Crash(Exception):
    """The fake runner's crash at a chosen stage."""


class FakeRunner:
    """Runs the five Complete Edit stages through the journal; each stage's input hash is the media files plus the
    earlier stage's output hash, the way the window does it. ``crash_at`` raises inside that stage."""

    def __init__(self, journal: Journal, media: list, crash_at: str | None = None):
        self.journal, self.media, self.crash_at = journal, [str(path) for path in media], crash_at
        self.ran: list[str] = []
        self.skipped: list[str] = []

    def run(self, job_id: str) -> dict:
        outputs, previous = {}, ""
        for name in STAGES:
            input_hash = hash_of(name, media_hash(self.media), previous)

            def work(name=name):
                if name == self.crash_at:
                    raise Crash(f"crashed in {name}")
                self.ran.append(name)
                return {"stage": name, "sizes": [os.path.getsize(path) for path in self.media]}
            output, skipped = run_stage(self.journal, job_id, name, input_hash, work, skippable=name != "apply")
            if skipped:
                self.skipped.append(name)
            outputs[name] = output
            previous = self.journal.stage(job_id, name).output_hash
        self.journal.finish_job(job_id, "done")
        return outputs


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-journal-")
        self.addCleanup(self.temporary.cleanup)
        self.data = Path(self.temporary.name) / "data"
        self.media = self.data.parent / "talk.mp4"
        self.media.write_bytes(b"x" * 1000)
        self.journal = Journal(self.data)

    def _job(self, journal=None):
        return (journal or self.journal).start_job(project_id="p1", project_name="Talk", project_path="",
                                                   goal="clean_talk", mode="local", finish="preview", stages=STAGES)

    def test_a_crash_leaves_the_job_unfinished_with_the_stages_before_it_done(self):
        job = self._job()
        self.assertEqual([row.status for row in self.journal.stages(job.id)], ["waiting"] * 5)
        runner = FakeRunner(self.journal, [self.media], crash_at="plan")
        with self.assertRaises(Crash):
            runner.run(job.id)
        rows = {row.name: row for row in self.journal.stages(job.id)}
        self.assertEqual([rows[name].status for name in STAGES], ["done", "done", "failed", "waiting", "waiting"])
        self.assertEqual(rows["plan"].error, "Crash: crashed in plan")
        self.assertEqual([item.id for item in self.journal.unfinished()], [job.id])
        self.assertEqual(self.journal.job(job.id).status, "running")
        self.assertEqual(stage_words(self.journal.stages(job.id)),
                         ("the talk's pauses, the transcript", "the plan, the check, the edit"))
        # Write-ahead: a stage is "running" from before its work; a hard crash (the process dies) leaves just that.
        self.journal.begin_stage(job.id, "plan", "h")
        self.assertEqual(self.journal.stage(job.id, "plan").status, "running")
        self.assertEqual(sum(row.status == "running" for row in self.journal.stages(job.id)), 1)

    def test_resume_skips_the_finished_stages_and_runs_the_rest(self):
        job = self._job()
        first = FakeRunner(self.journal, [self.media], crash_at="plan")
        with self.assertRaises(Crash):
            first.run(job.id)
        probe_started = self.journal.stage(job.id, "probe").started
        second = FakeRunner(self.journal, [self.media])
        outputs = second.run(job.id)
        self.assertEqual(second.skipped, ["probe", "transcribe"], "Unchanged input and a kept output: skipped")
        self.assertEqual(second.ran, ["plan", "check", "apply"])
        self.assertEqual(outputs["probe"], {"stage": "probe", "sizes": [1000]}, "The kept output is read back")
        self.assertEqual(self.journal.stage(job.id, "probe").started, probe_started, "Not run again")
        self.assertEqual(self.journal.job(job.id).status, "done")
        self.assertEqual(self.journal.unfinished(), [])
        # A finished job's apply stage never counts as done for a later run (it changes the project).
        third = FakeRunner(self.journal, [self.media])
        third.run(job.id)
        self.assertEqual(third.skipped, ["probe", "transcribe", "plan", "check"])
        self.assertEqual(third.ran, ["apply"])

    def test_a_changed_media_file_runs_the_stages_again(self):
        job = self._job()
        first = FakeRunner(self.journal, [self.media], crash_at="check")
        with self.assertRaises(Crash):
            first.run(job.id)
        self.media.write_bytes(b"y" * 2000)  # The owner replaced the recording: size and time differ.
        second = FakeRunner(self.journal, [self.media])
        outputs = second.run(job.id)
        self.assertEqual(second.skipped, [])
        self.assertEqual(second.ran, list(STAGES))
        self.assertEqual(outputs["probe"]["sizes"], [2000])
        # A stage whose input hash changed drops the old output file and windows (begin_stage).
        self.journal.record_window(job.id, "transcribe", str(self.media), 0, 1000, {"words": []})
        self.journal.begin_stage(job.id, "transcribe", "another input")
        self.assertEqual(self.journal.windows(job.id, "transcribe", str(self.media)), [])

    def test_transcription_resumes_window_by_window(self):
        job = self._job()
        calls = []

        class Cues(list):
            left_out: list = []

        def fake_transcribe(path, model, *, in_ms, duration_ms, cancel_event=None, **options):
            calls.append((in_ms, duration_ms, options.get("max_len")))
            if len(calls) == 3 and not fake_transcribe.recovered:
                raise Crash("the PC died in window 3")
            cues = Cues([[100, 400, f"w{in_ms // 1000}"]])  # Relative to in_ms, as transcription.transcribe gives.
            cues.left_out = [[500, 600, "Thank you.", "a sign-off line", []]] if in_ms == 0 else []
            return cues
        fake_transcribe.recovered = False

        def stage():
            return transcribe_windows(self.journal, job.id, self.media, "model.bin", 25_000,
                                      transcribe=fake_transcribe, window_ms=10_000, max_len=1)
        with self.assertRaises(Crash):
            run_stage(self.journal, job.id, "transcribe", "h", stage)
        self.assertEqual(calls, [(0, 10_000, 1), (10_000, 10_000, 1), (20_000, 5_000, 1)])
        windows = self.journal.windows(job.id, "transcribe", str(self.media))
        self.assertEqual([(w["start_ms"], w["end_ms"]) for w in windows], [(0, 10_000), (10_000, 20_000)])
        self.assertEqual(windows[0]["words"]["words"], [[100, 400, "w0"]], "Window times are source times")
        self.assertEqual(windows[0]["words"]["left_out"][0][:3], [500, 600, "Thank you."])
        fake_transcribe.recovered = True
        (words, left_out), skipped = run_stage(self.journal, job.id, "transcribe", "h", stage)
        self.assertFalse(skipped)
        self.assertEqual(calls[3:], [(20_000, 5_000, 1)], "Only the window that was not finished is transcribed")
        self.assertEqual(words, [[100, 400, "w0"], [10_100, 10_400, "w10"], [20_100, 20_400, "w20"]])
        self.assertEqual(left_out, [[500, 600, "Thank you.", "a sign-off line", []]])
        # The done stage is skipped next time, its output read back.
        output, skipped = run_stage(self.journal, job.id, "transcribe", "h", stage)
        self.assertTrue(skipped)
        self.assertEqual(output[0], words)
        self.assertEqual(len(calls), 4)

    def test_the_prompt_is_saved_with_the_plan_stage(self):
        job = self._job()

        class Model:
            id, model, reports_progress = "local", "qwen3", False

            def complete_json(self, system, prompt, schema, **options):
                return {"summary": "ok", "steps": [], "options": options}
        provider = RecordingProvider(Model(), self.journal, job.id)
        self.assertEqual((provider.id, provider.model), ("local", "qwen3"), "Everything else is the provider's own")
        answer = provider.complete_json("You are Cutroom's planner.", "The transcript: بسم اللہ", {"type": "object"},
                                        timeout=5)
        self.assertEqual(answer["options"], {"timeout": 5})
        provider.complete_json("You are Cutroom's planner.", "Your previous plan failed: fix it.", {})
        text = self.journal.text(job.id, edit_journal.PROMPT_FILE)
        self.assertEqual(text.count("=== request at "), 2, "Every round of the plan is kept")
        self.assertIn("--- system ---\nYou are Cutroom's planner.\n--- prompt ---\nThe transcript: بسم اللہ", text)
        self.assertIn("Your previous plan failed", text)
        self.assertTrue((self.journal.job_folder(job.id) / "prompt.txt").is_file(), "Under the data folder only")
        self.journal.discard(job.id)
        self.assertFalse(self.journal.job_folder(job.id).exists(), "Discard removes the prompt with the job")
        self.assertIsNone(self.journal.job(job.id))

    def test_finished_jobs_are_cleaned_after_seven_days(self):
        clock = {"now": 1_800_000_000.0}
        journal = Journal(self.data, now=lambda: clock["now"])
        old = self._job(journal)
        journal.finish_stage(old.id, "probe", {"big": "x" * (INLINE_BYTES + 10)})  # A file in the job folder.
        journal.finish_job(old.id, "done")
        self.assertTrue((journal.job_folder(old.id) / "probe.json").is_file())
        clock["now"] += 6 * DAY
        recent = self._job(journal)
        journal.finish_job(recent.id, "failed", note="the model failed")
        clock["now"] += 60
        unfinished = self._job(journal)
        clock["now"] += 2 * DAY  # The old job is 8 days old, the recent one 2 days.
        self.assertEqual(journal.cleanup(), 1)
        self.assertEqual([job.id for job in journal.jobs()], [unfinished.id, recent.id])
        self.assertFalse(journal.job_folder(old.id).exists(), "Its folder went with it")
        self.assertEqual(journal.stages(old.id), [])
        clock["now"] += 6 * DAY
        self.assertEqual(journal.cleanup(), 1, "The failed job after its 7 days")
        self.assertEqual([job.id for job in journal.jobs()], [unfinished.id], "An unfinished job is never cleaned")

    def test_big_outputs_live_in_the_job_folder_and_a_lost_file_means_no_skip(self):
        job = self._job()
        big = {"words": ["w"] * 2000}
        output_hash = self.journal.finish_stage(job.id, "transcribe", big)
        row = self.journal.stage(job.id, "transcribe")
        self.assertEqual((row.status, row.has_output, row.output_hash), ("done", True, output_hash))
        target = self.journal.job_folder(job.id) / "transcribe.json"
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), big)
        self.assertEqual(self.journal.output(job.id, "transcribe"), big)
        self.journal.begin_stage(job.id, "transcribe", "h2")
        self.journal.finish_stage(job.id, "transcribe", big)
        self.assertTrue(self.journal.can_skip(job.id, "transcribe", "h2"))
        self.assertFalse(self.journal.can_skip(job.id, "transcribe", "h3"), "Another input: no skip")
        target.unlink()
        self.assertFalse(self.journal.can_skip(job.id, "transcribe", "h2"), "The output is gone: no skip")
        small = self.journal.finish_stage(job.id, "probe", {"a": 1})
        self.assertEqual(len(small), 64)
        self.assertEqual(self.journal.output(job.id, "probe"), {"a": 1})
        with self.assertRaises(ValueError):
            self.journal.start_job(project_id="p", project_name="n", project_path="", goal="g", mode="local",
                                   finish="preview", stages=("probe", "dance"))

    def test_hashes_follow_the_files(self):
        before = media_hash([self.media])
        self.assertEqual(media_hash([str(self.media)]), before)
        self.assertNotEqual(media_hash([self.media.with_name("gone.mp4")]), before, "A missing file counts as missing")
        self.media.write_bytes(b"x" * 1001)
        self.assertNotEqual(media_hash([self.media]), before)
        self.assertEqual(hash_of("a", [1, 2], {"k": "v"}), hash_of("a", [1, 2], {"k": "v"}))
        self.assertNotEqual(hash_of("a"), hash_of("b"))


if __name__ == "__main__":
    unittest.main()
