# MediaDownloader

A modern Windows / cross-platform desktop video & audio downloader built with **Python**, **Qt6**, **yt-dlp**, and **FFmpeg**.

## Features
- **100% Out-of-the-Box Bundle**: Ships with `yt-dlp`, `ffmpeg.exe`, and `ffprobe.exe` pre-bundled.
- **Download Queue with Pause, Resume, Cancel & Retry**: Uses `.part` continuation files and clean process-tree management so downloads pause and resume reliably even across app restarts.
- **Smart Default + Advanced Format Picker**:
  - **Quick Download**: 1-click download using your chosen quality preset (`Best MP4`, `4K`, `2K`, `1080p`, `720p`, `Audio MP3`, `Audio M4A`).
  - **Choose Format / Playlist...**: Inspect specific video/audio streams, toggle subtitle/thumbnail/metadata embedding, and check/uncheck individual videos in playlists or channels.
- **SQLite Persistence**: Saves your active queue, download history, and settings in `%LOCALAPPDATA%\MediaDownloader\mediadownloader.db`.
- **In-App `yt-dlp` Updater**: Update `yt-dlp` directly from **Settings & Updater** without rebuilding the application.

## Running from Source

```powershell
$env:PYTHONPATH = "src"
python -m downloader.main
```

## Running Tests

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

## Building Standalone `MediaDownloader.exe`

```powershell
pyinstaller build.spec --noconfirm
```

The executable bundle will be generated at `dist\MediaDownloader\MediaDownloader.exe`.
