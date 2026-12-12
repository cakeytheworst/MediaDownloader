"""Headless/offscreen smoke tests for MediaDownloader Qt6 UI components."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from downloader.core.models import DownloadTask, TaskStatus
from downloader.core.queue_manager import QueueManager
from downloader.db.repository import DownloadRepository
from downloader.ui.main_window import MainWindow
from downloader.ui.qt import QApplication
from downloader.ui.settings_dialog import SettingsDialog


class TestMediaDownloaderUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "ui_test.db"
        self.repo = DownloadRepository(self.db_path)
        self.qm = QueueManager(self.repo)

    def tearDown(self) -> None:
        self.qm.shutdown()
        self._tmpdir.cleanup()

    def test_main_window_and_queue_cards(self) -> None:
        win = MainWindow(self.repo, self.qm)
        self.assertEqual(win.tabs.count(), 2)

        t1 = self.qm.enqueue("https://example.com/v1", title="UI Video 1", auto_start=False)
        assert t1.id is not None
        win.refresh_all_views()
        self.assertIn(t1.id, win.queue_view._cards)

        # Transition task to COMPLETED and verify it moves to history view
        self.repo.update_progress(t1.id, status=TaskStatus.COMPLETED, progress=100.0)
        win._on_task_changed(t1.id)
        self.assertNotIn(t1.id, win.queue_view._cards)
        self.assertIn(t1.id, win.history_view._cards)
        win.close()

    def test_settings_dialog_roundtrip(self) -> None:
        current = self.repo.get_settings()
        dlg = SettingsDialog(current)
        dlg.concurrent_spin.setValue(4)
        dlg.chk_subtitles.setChecked(True)
        dlg.theme_combo.setCurrentIndex(dlg.theme_combo.findData("light"))
        dlg.sb_combo.setCurrentIndex(dlg.sb_combo.findData("mark"))
        dlg.chk_clipboard_monitor.setChecked(True)
        dlg.chk_notify_complete.setChecked(False)
        dlg.chk_minimize_tray.setChecked(True)
        built = dlg.build_settings()
        self.assertEqual(built.max_concurrent_downloads, 4)
        self.assertTrue(built.embed_subtitles)
        self.assertEqual(built.theme_mode, "light")
        self.assertEqual(built.sponsorblock_mode, "mark")
        self.assertTrue(built.clipboard_monitor)
        self.assertFalse(built.notify_on_complete)
        self.assertTrue(built.minimize_to_tray)
        dlg.close()


if __name__ == "__main__":
    unittest.main()
