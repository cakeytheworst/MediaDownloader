"""Unit tests for yt-dlp command construction and progress line parsing."""

from __future__ import annotations

import tempfile
import unittest

from downloader.core.models import DownloadOptions, DownloadTask
from downloader.core.ytdlp_client import build_download_args, parse_ytdlp_line


class TestYtDlpClient(unittest.TestCase):
    def test_parse_progress_line(self) -> None:
        line = "MD_PROG|downloading|5242880|10485760|NA|1048576.5|5"
        event = parse_ytdlp_line(line)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.phase, "downloading")
        self.assertAlmostEqual(event.progress or 0.0, 50.0)
        self.assertEqual(event.downloaded_bytes, 5242880)
        self.assertEqual(event.total_bytes, 10485760)
        self.assertAlmostEqual(event.speed_bps or 0.0, 1048576.5)
        self.assertEqual(event.eta_seconds, 5)

    def test_parse_meta_and_dest_lines(self) -> None:
        meta_line = "MD_META|My Awesome Video|Channel Name|305|https://img.example.com/thumb.jpg"
        meta_event = parse_ytdlp_line(meta_line)
        self.assertIsNotNone(meta_event)
        assert meta_event is not None
        self.assertEqual(meta_event.phase, "meta")
        self.assertEqual(meta_event.title, "My Awesome Video")
        self.assertEqual(meta_event.uploader, "Channel Name")
        self.assertEqual(meta_event.duration, 305.0)
        self.assertEqual(meta_event.thumbnail, "https://img.example.com/thumb.jpg")

        dest_line = r"MD_DEST|D:\Downloads\My Awesome Video [abc].mp4"
        dest_event = parse_ytdlp_line(dest_line)
        self.assertIsNotNone(dest_event)
        assert dest_event is not None
        self.assertEqual(dest_event.phase, "dest")
        self.assertEqual(dest_event.output_path, r"D:\Downloads\My Awesome Video [abc].mp4")

    def test_parse_postprocess_marker(self) -> None:
        for line in (
            '[Merger] Merging formats into "video.mp4"',
            "[SponsorBlock] Fetching SponsorBlock segments",
            "[ModifyChapters] Removing 2 segments",
        ):
            evt = parse_ytdlp_line(line)
            self.assertIsNotNone(evt)
            assert evt is not None
            self.assertEqual(evt.phase, "post_processing")
            self.assertEqual(evt.progress, 100.0)

    def test_build_download_args_presets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            opts_1080 = DownloadOptions(
                quality_preset="1080p",
                output_dir=tmpdir,
                embed_metadata=True,
                embed_thumbnail=True,
                embed_subtitles=True,
                subtitle_langs="en",
            )
            task = DownloadTask(id=1, url="https://youtube.com/watch?v=123", options=opts_1080)
            args = build_download_args(task)
            self.assertIn("--continue", args)
            self.assertIn("--part", args)
            self.assertIn("--no-playlist", args)
            self.assertIn("https://youtube.com/watch?v=123", args)
            # Check height<=1080 filter is present
            fmt_idx = args.index("-f")
            self.assertIn("height<=1080", args[fmt_idx + 1])

            # Audio MP3 preset
            opts_mp3 = DownloadOptions(
                quality_preset="audio_mp3",
                audio_only=True,
                audio_ext="mp3",
                output_dir=tmpdir,
            )
            task_audio = DownloadTask(id=2, url="https://youtube.com/watch?v=456", options=opts_mp3)
            args_audio = build_download_args(task_audio)
            fmt_idx_a = args_audio.index("-f")
            self.assertEqual(args_audio[fmt_idx_a + 1], "bestaudio/best")

    def test_build_download_args_sponsorblock(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            opts_mark = DownloadOptions(
                output_dir=tmpdir,
                sponsorblock_mode="mark",
                sponsorblock_categories="sponsor,intro",
            )
            args_mark = build_download_args(
                DownloadTask(id=3, url="https://youtube.com/watch?v=789", options=opts_mark)
            )
            self.assertIn("--sponsorblock-mark", args_mark)
            self.assertEqual(args_mark[args_mark.index("--sponsorblock-mark") + 1], "sponsor,intro")

            opts_remove = DownloadOptions(
                output_dir=tmpdir,
                sponsorblock_mode="remove",
                sponsorblock_categories="sponsor,selfpromo",
            )
            args_remove = build_download_args(
                DownloadTask(id=4, url="https://youtube.com/watch?v=000", options=opts_remove)
            )
            self.assertIn("--sponsorblock-remove", args_remove)
            self.assertEqual(
                args_remove[args_remove.index("--sponsorblock-remove") + 1], "sponsor,selfpromo"
            )


if __name__ == "__main__":
    unittest.main()
