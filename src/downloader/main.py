"""Entry point for MediaDownloader GUI and embedded --ytdlp-cli subprocess mode."""

from __future__ import annotations

import sys


def _run_embedded_ytdlp_cli() -> int:
    """Execute yt_dlp.main() when invoked with --ytdlp-cli in frozen .exe mode."""
    import yt_dlp

    # Strip the '--ytdlp-cli' flag so yt_dlp receives standard CLI arguments
    sys.argv = [sys.argv[0], *sys.argv[2:]]
    yt_dlp.main()
    return 0


def main() -> int:
    """Launch MediaDownloader desktop application (or embedded yt-dlp CLI worker)."""
    if len(sys.argv) >= 2 and sys.argv[1] == "--ytdlp-cli":
        return _run_embedded_ytdlp_cli()

    from downloader.core.ffmpeg_utils import ensure_bundled_binaries_staged
    from downloader.core.queue_manager import QueueManager
    from downloader.db.repository import DownloadRepository
    from downloader.ui.main_window import MainWindow
    from downloader.ui.qt import QApplication
    from downloader.ui.theme import apply_theme
    from downloader.ui.widgets import create_app_icon

    ensure_bundled_binaries_staged()

    app = QApplication(sys.argv)
    app.setApplicationName("MediaDownloader")
    app.setOrganizationName("MediaDownloader")
    app.setWindowIcon(create_app_icon())

    repo = DownloadRepository()
    settings = repo.get_settings()
    apply_theme(app, settings.theme_mode)

    qm = QueueManager(repo)
    # Resume scheduling any tasks that were left in QUEUED state
    qm.schedule()

    window = MainWindow(repo, qm)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
