"""Unit tests for SQLite database and DownloadRepository."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from downloader.core.models import AppSettings, DownloadOptions, DownloadTask, TaskStatus
from downloader.db.repository import DownloadRepository


class TestDownloadRepository(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_downloads.db"
        self.repo = DownloadRepository(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_add_and_get_task(self) -> None:
        opts = DownloadOptions(quality_preset="1080p", embed_subtitles=True)
        task = DownloadTask(
            id=None,
            url="https://example.com/video1",
            title="Sample Video",
            uploader="Test Channel",
            duration=125.0,
            options=opts,
        )
        saved = self.repo.add_task(task)
        self.assertIsNotNone(saved.id)

        fetched = self.repo.get_task(saved.id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(fetched.url, "https://example.com/video1")
        self.assertEqual(fetched.title, "Sample Video")
        self.assertEqual(fetched.uploader, "Test Channel")
        self.assertEqual(fetched.duration, 125.0)
        self.assertEqual(fetched.status, TaskStatus.QUEUED)
        self.assertEqual(fetched.options.quality_preset, "1080p")
        self.assertTrue(fetched.options.embed_subtitles)

    def test_update_progress_and_history_separation(self) -> None:
        t1 = self.repo.add_task(DownloadTask(id=None, url="https://example.com/1", title="One"))
        t2 = self.repo.add_task(DownloadTask(id=None, url="https://example.com/2", title="Two"))
        assert t1.id is not None and t2.id is not None

        self.repo.update_progress(
            t1.id,
            status=TaskStatus.DOWNLOADING,
            progress=42.5,
            speed_bps=1048576.0,
            eta_seconds=12,
        )
        self.repo.update_progress(
            t2.id,
            status=TaskStatus.COMPLETED,
            progress=100.0,
            output_path=r"C:\Downloads\Two.mp4",
            completed_at="2026-11-15T00:00:00+00:00",
        )

        queue_tasks = self.repo.list_queue_tasks()
        history_tasks = self.repo.list_history_tasks()

        self.assertEqual(len(queue_tasks), 1)
        self.assertEqual(queue_tasks[0].id, t1.id)
        self.assertAlmostEqual(queue_tasks[0].progress, 42.5)
        self.assertEqual(queue_tasks[0].status, TaskStatus.DOWNLOADING)

        self.assertEqual(len(history_tasks), 1)
        self.assertEqual(history_tasks[0].id, t2.id)
        self.assertEqual(history_tasks[0].output_path, r"C:\Downloads\Two.mp4")

        cleared = self.repo.clear_completed()
        self.assertEqual(cleared, 1)
        self.assertEqual(len(self.repo.list_history_tasks()), 0)

    def test_recover_interrupted_tasks(self) -> None:
        t1 = self.repo.add_task(
            DownloadTask(id=None, url="https://example.com/active", status=TaskStatus.DOWNLOADING)
        )
        t2 = self.repo.add_task(
            DownloadTask(id=None, url="https://example.com/queued", status=TaskStatus.QUEUED)
        )
        assert t1.id is not None and t2.id is not None

        recovered = self.repo.recover_interrupted_tasks()
        self.assertEqual(recovered, 1)

        after_t1 = self.repo.get_task(t1.id)
        after_t2 = self.repo.get_task(t2.id)
        assert after_t1 is not None and after_t2 is not None
        self.assertEqual(after_t1.status, TaskStatus.PAUSED)
        self.assertEqual(after_t2.status, TaskStatus.QUEUED)

    def test_settings_persistence(self) -> None:
        settings = self.repo.get_settings()
        self.assertEqual(settings.default_quality_preset, "best")

        updated = AppSettings(
            output_dir=r"D:\MyVideos",
            filename_template="%(title)s.%(ext)s",
            default_quality_preset="1080p",
            max_concurrent_downloads=4,
            embed_metadata=False,
            embed_thumbnail=True,
            embed_subtitles=True,
            subtitle_langs="en,vi",
            theme_mode="light",
            sponsorblock_mode="remove",
            sponsorblock_categories="sponsor,intro",
            clipboard_monitor=True,
            notify_on_complete=False,
            minimize_to_tray=True,
        )
        self.repo.save_settings(updated)

        reloaded = self.repo.get_settings()
        self.assertEqual(reloaded.output_dir, r"D:\MyVideos")
        self.assertEqual(reloaded.filename_template, "%(title)s.%(ext)s")
        self.assertEqual(reloaded.default_quality_preset, "1080p")
        self.assertEqual(reloaded.max_concurrent_downloads, 4)
        self.assertFalse(reloaded.embed_metadata)
        self.assertTrue(reloaded.embed_subtitles)
        self.assertEqual(reloaded.subtitle_langs, "en,vi")
        self.assertEqual(reloaded.theme_mode, "light")
        self.assertEqual(reloaded.sponsorblock_mode, "remove")
        self.assertEqual(reloaded.sponsorblock_categories, "sponsor,intro")
        self.assertTrue(reloaded.clipboard_monitor)
        self.assertFalse(reloaded.notify_on_complete)
        self.assertTrue(reloaded.minimize_to_tray)


if __name__ == "__main__":
    unittest.main()
