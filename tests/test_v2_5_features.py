"""Unit & headless UI tests for MediaDownloader v2.5 features."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from downloader.config import APP_VERSION, get_fonts_dir
from downloader.core.audio_platforms import (
    build_spotify_search_query,
    detect_platform_label,
    is_audio_platform_url,
    is_soundcloud_url,
    is_spotify_url,
    is_youtube_url,
    parse_spotify_embed_entity,
    parse_spotify_url_parts,
)
from downloader.core.models import DownloadOptions, DownloadTask, MediaInfo
from downloader.core.queue_manager import QueueManager
from downloader.core.ytdlp_client import YtDlpClient, build_download_args
from downloader.db.repository import DownloadRepository
from downloader.ui.animations import (
    ButtonHoverAnimator,
    blend_colors,
    install_button_hover_animation,
)
from downloader.ui.glyphs import render_brand_logo_pixmap
from downloader.ui.main_window import MainWindow
from downloader.ui.qt import QApplication, QEvent, QFontDatabase, QPushButton, Qt
from downloader.ui.queue_view import TaskCardWidget
from downloader.ui.theme import compile_stylesheet, get_theme_tokens, load_custom_fonts
from downloader.ui.widgets import LinkPreviewCard


class TestV25Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_data_dir = os.environ.get("MEDIADOWNLOADER_DATA_DIR")
        os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._tmpdir.name
        self.db_path = Path(self._tmpdir.name) / "v2_5_test.db"
        self.repo = DownloadRepository(self.db_path)
        self.qm = QueueManager(self.repo)

    def tearDown(self) -> None:
        self.qm.shutdown()
        if self._prev_data_dir is None:
            os.environ.pop("MEDIADOWNLOADER_DATA_DIR", None)
        else:
            os.environ["MEDIADOWNLOADER_DATA_DIR"] = self._prev_data_dir
        self._tmpdir.cleanup()

    def test_version_and_platform_detection(self) -> None:
        self.assertEqual(APP_VERSION, "4.0.0")

        self.assertTrue(is_spotify_url("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"))
        self.assertTrue(is_spotify_url("https://open.spotify.com/intl-en/album/1ATL5GLyefJaxhQzSPVrLX"))
        self.assertTrue(is_spotify_url("https://spotify.link/abc123"))
        self.assertTrue(is_spotify_url("spotify:track:4uLU6hMCjMI75M1A2tKUQC"))
        self.assertFalse(is_spotify_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))

        self.assertTrue(is_soundcloud_url("https://soundcloud.com/artist/track-name"))
        self.assertTrue(is_soundcloud_url("https://on.soundcloud.com/xyz99"))
        self.assertTrue(is_soundcloud_url("https://m.soundcloud.com/artist/sets/album"))
        self.assertFalse(is_soundcloud_url("https://open.spotify.com/track/123"))

        self.assertTrue(is_audio_platform_url("https://open.spotify.com/track/123"))
        self.assertTrue(is_audio_platform_url("https://soundcloud.com/a/b"))
        self.assertFalse(is_audio_platform_url("https://vimeo.com/123"))

        self.assertTrue(is_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertTrue(is_youtube_url("https://youtu.be/dQw4w9WgXcQ"))
        self.assertTrue(is_youtube_url("https://music.youtube.com/watch?v=123"))
        self.assertFalse(is_youtube_url("https://open.spotify.com/track/123"))

        self.assertEqual(detect_platform_label("https://open.spotify.com/track/123"), "Spotify")
        self.assertEqual(detect_platform_label("https://soundcloud.com/a/b"), "SoundCloud")
        self.assertEqual(detect_platform_label("https://youtube.com/watch?v=1"), "YouTube")
        self.assertEqual(detect_platform_label("https://youtube.com/playlist?list=1", is_playlist=True), "YouTube")
        self.assertEqual(detect_platform_label("https://vimeo.com/album/1", is_playlist=True), "Playlist")
        self.assertEqual(detect_platform_label("https://vimeo.com/123"), "Media")

        self.assertEqual(
            parse_spotify_url_parts("https://open.spotify.com/intl-fr/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc"),
            ("playlist", "37i9dQZF1DXcBWIGoYBM5M"),
        )

    def test_spotify_entity_parsing_and_download_args(self) -> None:
        track_entity = {
            "type": "track",
            "id": "4uLU6hMCjMI75M1A2tKUQC",
            "title": "Never Gonna Give You Up",
            "artists": [{"name": "Rick Astley"}],
            "duration": 213573,
            "visualIdentity": {
                "image": [{"url": "https://i.scdn.co/image/small"}, {"url": "https://i.scdn.co/image/large"}]
            },
        }
        track_info = parse_spotify_embed_entity(
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            track_entity,
        )
        self.assertFalse(track_info.is_playlist)
        self.assertEqual(track_info.title, "Never Gonna Give You Up")
        self.assertEqual(track_info.uploader, "Rick Astley")
        self.assertAlmostEqual(track_info.duration or 0.0, 213.573, places=2)
        self.assertEqual(track_info.thumbnail, "https://i.scdn.co/image/large")

        album_entity = {
            "type": "album",
            "id": "album123",
            "title": "Sample Album",
            "subtitle": "Various Artists",
            "coverArt": {"sources": [{"url": "https://i.scdn.co/image/cover"}]},
            "trackList": [
                {"uri": "spotify:track:trk1", "title": "Song One", "subtitle": "Artist A", "duration": 180000},
                {"uri": "spotify:track:trk2", "title": "Song Two", "subtitle": "Artist B", "duration": 200000},
            ],
        }
        album_info = parse_spotify_embed_entity("https://open.spotify.com/album/album123", album_entity)
        self.assertTrue(album_info.is_playlist)
        self.assertEqual(len(album_info.entries), 2)
        self.assertEqual(album_info.entries[0].url, "https://open.spotify.com/track/trk1")
        self.assertEqual(album_info.entries[1].title, "Song Two")

        self.assertEqual(
            build_spotify_search_query("Never Gonna Give You Up", "Rick Astley"),
            "ytsearch1:Rick Astley - Never Gonna Give You Up",
        )

        # Verify Spotify and SoundCloud force audio extraction even with "best" preset
        with tempfile.TemporaryDirectory() as tmpdir:
            opts = DownloadOptions(quality_preset="best", output_dir=tmpdir, sponsorblock_mode="remove")
            self.assertEqual(opts.summary_badge("https://open.spotify.com/track/123"), "Audio (MP3)")
            self.assertEqual(opts.summary_badge("https://soundcloud.com/artist/track"), "Audio (MP3)")

            sp_task = DownloadTask(
                id=10,
                url="https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
                title="Never Gonna Give You Up",
                uploader="Rick Astley",
                options=opts,
            )
            self.assertTrue(sp_task.is_audio_task)
            sp_args = build_download_args(sp_task)
            self.assertEqual(sp_args[sp_args.index("-f") + 1], "bestaudio/best")
            self.assertEqual(sp_args[-1], "ytsearch1:Rick Astley - Never Gonna Give You Up")
            self.assertNotIn("--sponsorblock-remove", sp_args)

            sc_task = DownloadTask(
                id=11,
                url="https://soundcloud.com/artist/song",
                options=opts,
            )
            self.assertTrue(sc_task.is_audio_task)
            sc_args = build_download_args(sc_task)
            self.assertEqual(sc_args[sc_args.index("-f") + 1], "bestaudio/best")
            self.assertEqual(sc_args[-1], "https://soundcloud.com/artist/song")
            self.assertNotIn("--sponsorblock-remove", sc_args)

    def test_light_mode_palette_and_pill_qss(self) -> None:
        light = get_theme_tokens("light")
        self.assertEqual(light.bg_main, "#f7f7f7")
        self.assertEqual(light.bg_surface, "#ffffff")
        self.assertEqual(light.bg_input, "#f2f2f2")
        self.assertEqual(light.bg_button, "#f5f5f5")
        self.assertEqual(light.accent_primary, "#d37373")
        self.assertEqual(light.accent_text, "#ffffff")

        self.assertTrue((get_fonts_dir() / "Montserrat-Black.ttf").is_file())
        self.assertEqual(load_custom_fonts(), "Montserrat")
        self.assertEqual(QFontDatabase.weight("Montserrat", "Black"), 900)

        qss_light = compile_stylesheet("light")
        self.assertIn(light.bg_main, qss_light)
        self.assertIn(light.bg_button, qss_light)
        self.assertIn(light.accent_primary, qss_light)
        self.assertIn(light.bg_input, qss_light)
        self.assertIn("font-weight: 900", qss_light)
        self.assertNotIn("{BG_BUTTON}", qss_light)
        self.assertNotIn("{BG_INPUT}", qss_light)
        self.assertIn("border-radius: 21px", qss_light)
        self.assertIn("border-radius: 16px", qss_light)
        self.assertIn("border-radius: 14px", qss_light)

    def test_button_hover_color_fade_animator(self) -> None:
        btn = QPushButton("Download")
        btn.setObjectName("PrimaryButton")
        animator = install_button_hover_animation(btn, "light")
        self.assertIsInstance(animator, ButtonHoverAnimator)
        self.assertAlmostEqual(animator.hover_progress(), 0.0)

        animator.set_hover_progress(0.5)
        self.assertIn("background-color:", btn.styleSheet())
        self.assertIn("border-radius: 21px", btn.styleSheet())

        animator.set_hover_progress(1.0)
        mid = blend_colors("#e05a47", "#cc4b38", 0.5)
        self.assertEqual(mid.red(), round((0xE0 + 0xCC) / 2))

        animator.set_hover_progress(0.0)
        self.assertIn("background-color:", btn.styleSheet())
        self.assertIn(":hover", btn.styleSheet())

    def test_bottom_gradient_focus_rise_and_3s_link_preview(self) -> None:
        win = MainWindow(self.repo, self.qm)
        win._preview_duration_ms = 120  # Speed up 3s timer for unit test verification

        # Stub preview metadata lookup so unit test stays offline & deterministic
        class _StubClient(YtDlpClient):
            def extract_info(self, url: str, *, allow_playlist: bool = True, timeout: int = 45) -> MediaInfo:
                return MediaInfo(
                    url=url,
                    id="stub1",
                    title="Midnight City",
                    uploader="M83",
                    duration=243.0,
                    thumbnail="",
                    is_playlist=False,
                )

        win._create_preview_client = lambda: _StubClient()  # type: ignore[method-assign]
        win.show()
        self.app.processEvents()

        # Gradient starts lowered before user clicks URL bar
        self.assertAlmostEqual(win.gradient_overlay.rise_progress(), 0.0)
        self.assertAlmostEqual(win.gradient_overlay.peak_alpha(), 0.0)

        # Focusing URL bar triggers gradient rise via FocusIn eventFilter
        win.eventFilter(win.url_input, QEvent(QEvent.Type.FocusIn))
        self.app.processEvents()
        self.assertEqual(win.gradient_overlay._anim.endValue(), 1.0)
        win.gradient_overlay.show_gradient(animate=False)
        self.assertAlmostEqual(win.gradient_overlay.rise_progress(), 1.0)
        self.assertAlmostEqual(win.gradient_overlay.peak_alpha(), 0.18)

        # Switching to light mode updates overlay color mode and boosted alpha
        win._on_toggle_theme()
        self.assertEqual(win.gradient_overlay._theme_mode, "light")
        self.assertAlmostEqual(win.gradient_overlay.peak_alpha(), 0.32)

        # Focusing out lowers gradient via FocusOut eventFilter
        win.eventFilter(win.url_input, QEvent(QEvent.Type.FocusOut))
        self.app.processEvents()
        self.assertEqual(win.gradient_overlay._anim.endValue(), 0.0)
        win.gradient_overlay.hide_gradient(animate=False)
        self.assertAlmostEqual(win.gradient_overlay.rise_progress(), 0.0)

        # Pasting a link expands the preview card inside DownloadBox and keeps it open until cleared
        clip = QApplication.clipboard()
        assert clip is not None
        clip.setText("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")
        win._on_paste_url()
        self.app.processEvents()

        self.assertTrue(win.download_box.isAncestorOf(win.link_preview))
        self.assertFalse(win.link_preview.isHidden())
        self.assertEqual(win.link_preview.platform_name(), "Spotify")
        self.assertEqual(win.link_preview.platform_badge.toolTip(), "Spotify")
        self.assertFalse(win.link_preview.platform_badge.pixmap().isNull())

        # Clearing the URL input smoothly collapses and hides the embedded preview card
        win.url_input.clear()
        self.app.processEvents()

        import time

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not win.link_preview.isHidden():
            self.app.processEvents()
            time.sleep(0.02)

        self.assertTrue(win.link_preview.isHidden())
        win.close()

    def test_link_preview_card_3000ms_default_timer(self) -> None:
        card = LinkPreviewCard()
        self.assertTrue(card.isHidden())
        card.show_loading("https://soundcloud.com/artist/track", theme_mode="light")
        self.assertFalse(card.isHidden())
        self.assertEqual(card.platform_name(), "SoundCloud")
        self.assertEqual(card.platform_badge.toolTip(), "SoundCloud")
        self.assertFalse(card.platform_badge.pixmap().isNull())
        self.assertEqual(card._hide_timer.interval(), 3000)

        info = MediaInfo(
            url="https://soundcloud.com/artist/track",
            title="Ambient Waves",
            uploader="LoFi Artist",
            duration=195.0,
        )
        card.show_media_info(info, theme_mode="light")
        self.assertEqual(card.title_label.text(), "Ambient Waves")
        self.assertIn("LoFi Artist", card.meta_label.text())
        self.assertIn("03:15", card.meta_label.text())
        card.dismiss(animate=False)
        self.assertTrue(card.isHidden())

    def test_brand_logos_on_preview_and_task_cards(self) -> None:
        for label in ("YouTube", "Spotify", "SoundCloud", "Media"):
            pix = render_brand_logo_pixmap(label, 16, "#85756c")
            self.assertFalse(pix.isNull(), f"Brand logo {label} rendered null pixmap")

        yt_task = DownloadTask(
            id=1,
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="YouTube Sample",
            uploader="Channel",
            options=DownloadOptions(),
        )
        yt_card = TaskCardWidget(yt_task, theme_mode="light")
        self.assertEqual(yt_card.platform_logo.toolTip(), "YouTube")
        self.assertFalse(yt_card.platform_logo.pixmap().isNull())

        sp_task = DownloadTask(
            id=2,
            url="https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
            title="Spotify Sample",
            uploader="Artist",
            options=DownloadOptions(),
        )
        sp_card = TaskCardWidget(sp_task, theme_mode="dark")
        self.assertEqual(sp_card.platform_logo.toolTip(), "Spotify")
        self.assertFalse(sp_card.platform_logo.pixmap().isNull())


if __name__ == "__main__":
    unittest.main()
