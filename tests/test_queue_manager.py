"""Unit tests for QueueManager state machine, concurrency, pause/resume, and retry."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time
import unittest

from downloader.core.models import AppSettings, DownloadTask, TaskStatus
from downloader.core.queue_manager import QueueManager
from downloader.db.repository import DownloadRepository


class TestQueueManager(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "queue_test.db"
        self.repo = DownloadRepository(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_successful_download_lifecycle(self) -> None:
        def fake_cmd(task: DownloadTask, settings: AppSettings) -> list[str]:
            code = (
                "import time; "
                "print('MD_META|Test Title|Test Uploader|60|https://example.com/t.jpg', flush=True); "
                "print('MD_PROG|downloading|500|1000|1000|2000.0|1', flush=True); "
                "time.sleep(0.05); "
                "print('MD_PROG|finished|1000|1000|1000|0.0|0', flush=True); "
                "print('MD_DEST|C:\\\\Downloads\\\\Test Title.mp4', flush=True)"
            )
            return [sys.executable, "-c", code]

        qm = QueueManager(self.repo, command_builder=fake_cmd)
        task = qm.enqueue("https://example.com/watch?v=1")
        assert task.id is not None
        finished = qm.wait_for_idle(timeout=5.0)
        self.assertTrue(finished)

        updated = self.repo.get_task(task.id)
        assert updated is not None
        self.assertEqual(updated.status, TaskStatus.COMPLETED)
        self.assertEqual(updated.title, "Test Title")
        self.assertEqual(updated.uploader, "Test Uploader")
        self.assertEqual(updated.progress, 100.0)
        self.assertEqual(updated.output_path, r"C:\Downloads\Test Title.mp4")
        self.assertIsNotNone(updated.completed_at)
        qm.shutdown()

    def test_pause_and_resume_lifecycle(self) -> None:
        mode = {"should_hang": True}

        def fake_cmd(task: DownloadTask, settings: AppSettings) -> list[str]:
            if mode["should_hang"]:
                code = (
                    "import time; "
                    "print('MD_PROG|downloading|250|1000|1000|1000.0|3', flush=True); "
                    "time.sleep(10)"
                )
            else:
                code = (
                    "print('MD_PROG|downloading|1000|1000|1000|5000.0|0', flush=True); "
                    "print('MD_DEST|C:\\\\Downloads\\\\Resumed.mp4', flush=True)"
                )
            return [sys.executable, "-c", code]

        qm = QueueManager(self.repo, command_builder=fake_cmd)
        task = qm.enqueue("https://example.com/watch?v=pause_test")
        assert task.id is not None

        # Wait until task enters downloading state
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            curr = self.repo.get_task(task.id)
            if curr and curr.status == TaskStatus.DOWNLOADING:
                break
            time.sleep(0.05)

        qm.pause_task(task.id)
        qm.wait_for_idle(timeout=4.0)

        paused = self.repo.get_task(task.id)
        assert paused is not None
        self.assertEqual(paused.status, TaskStatus.PAUSED)
        self.assertAlmostEqual(paused.progress, 25.0)

        # Now resume and allow completion
        mode["should_hang"] = False
        qm.resume_task(task.id)
        qm.wait_for_idle(timeout=5.0)

        completed = self.repo.get_task(task.id)
        assert completed is not None
        self.assertEqual(completed.status, TaskStatus.COMPLETED)
        self.assertEqual(completed.output_path, r"C:\Downloads\Resumed.mp4")
        qm.shutdown()

    def test_failure_and_retry(self) -> None:
        attempts = {"count": 0}

        def fake_cmd(task: DownloadTask, settings: AppSettings) -> list[str]:
            attempts["count"] += 1
            if attempts["count"] == 1:
                code = "import sys; print('ERROR: Video unavailable', flush=True); sys.exit(1)"
            else:
                code = "print('MD_DEST|C:\\\\Downloads\\\\Retried.mp4', flush=True)"
            return [sys.executable, "-c", code]

        qm = QueueManager(self.repo, command_builder=fake_cmd)
        task = qm.enqueue("https://example.com/watch?v=fail_test")
        assert task.id is not None
        qm.wait_for_idle(timeout=5.0)

        failed = self.repo.get_task(task.id)
        assert failed is not None
        self.assertEqual(failed.status, TaskStatus.FAILED)
        self.assertIn("Video unavailable", failed.error_message)

        qm.retry_task(task.id)
        qm.wait_for_idle(timeout=5.0)

        retried = self.repo.get_task(task.id)
        assert retried is not None
        self.assertEqual(retried.status, TaskStatus.COMPLETED)
        qm.shutdown()


if __name__ == "__main__":
    unittest.main()
