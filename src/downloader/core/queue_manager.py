"""Download queue manager with concurrency control, pause/resume, and Qt signals."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import subprocess
import threading
import time
from typing import Callable

from downloader.core.audio_platforms import (
    apply_audio_tags,
    extract_spotify_info,
    is_spotify_url,
)
from downloader.core.ffmpeg_utils import _creationflags
from downloader.core.models import (
    AppSettings,
    DownloadOptions,
    DownloadTask,
    TaskStatus,
    utc_now_iso,
)
from downloader.core.ytdlp_client import build_download_args, parse_ytdlp_line
from downloader.db.repository import DownloadRepository
from downloader.ui.qt import QObject, Signal


def terminate_process_tree(proc: subprocess.Popen) -> None:
    """Reliably terminate a subprocess and all its children (e.g., ffmpeg)."""
    if proc.poll() is not None:
        return
    import psutil

    try:
        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.terminate()
            except psutil.Error:
                pass
        parent.terminate()
        _, alive = psutil.wait_procs([parent, *children], timeout=2.0)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
    except psutil.Error:
        try:
            proc.terminate()
        except Exception:
            pass


class QueueManager(QObject):
    """Coordinates queued downloads, worker threads, and SQLite state updates."""

    task_added = Signal(int)
    task_updated = Signal(int)
    task_removed = Signal(int)
    queue_changed = Signal()

    def __init__(
        self,
        repository: DownloadRepository,
        *,
        command_builder: Callable[[DownloadTask, AppSettings], list[str]] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.repo = repository
        self._command_builder = command_builder
        self._lock = threading.RLock()
        self._active_procs: dict[int, subprocess.Popen] = {}
        self._active_threads: dict[int, threading.Thread] = {}
        self._stop_reasons: dict[int, TaskStatus] = {}
        self._shutting_down = False

        # Recover any interrupted tasks from previous session
        self.repo.recover_interrupted_tasks()

    # ------------------------------------------------------------------
    # Public Queue Operations
    # ------------------------------------------------------------------
    def enqueue(
        self,
        url: str,
        *,
        options: DownloadOptions | None = None,
        title: str = "",
        uploader: str = "",
        duration: float | None = None,
        thumbnail: str = "",
        auto_start: bool = True,
    ) -> DownloadTask:
        """Create and persist a new DownloadTask, then schedule workers."""
        settings = self.repo.get_settings()
        task_options = options or settings.default_download_options()
        task = DownloadTask(
            id=None,
            url=url.strip(),
            title=title.strip(),
            uploader=uploader.strip(),
            duration=duration,
            thumbnail=thumbnail.strip(),
            status=TaskStatus.QUEUED,
            options=task_options,
        )
        saved = self.repo.add_task(task)
        assert saved.id is not None
        self.task_added.emit(saved.id)
        self.queue_changed.emit()
        if auto_start:
            self.schedule()
        return saved

    def enqueue_many(
        self,
        items: list[dict],
        *,
        base_options: DownloadOptions,
        auto_start: bool = True,
    ) -> list[DownloadTask]:
        """Enqueue multiple items (e.g., selected playlist entries) at once."""
        tasks: list[DownloadTask] = []
        for item in items:
            opts = replace(base_options, no_playlist=True, playlist_items="")
            tasks.append(
                DownloadTask(
                    id=None,
                    url=item["url"],
                    title=item.get("title", ""),
                    uploader=item.get("uploader", ""),
                    duration=item.get("duration"),
                    thumbnail=item.get("thumbnail", ""),
                    status=TaskStatus.QUEUED,
                    options=opts,
                )
            )
        created = self.repo.add_tasks_bulk(tasks)
        for saved in created:
            if saved.id is not None:
                self.task_added.emit(saved.id)
        if created:
            self.queue_changed.emit()
        if auto_start and created:
            self.schedule()
        return created

    def pause_task(self, task_id: int) -> None:
        """Pause a queued or active download task (preserving .part files)."""
        with self._lock:
            task = self.repo.get_task(task_id)
            if not task:
                return
            proc = self._active_procs.get(task_id)
            if proc is not None:
                self._stop_reasons[task_id] = TaskStatus.PAUSED
                terminate_process_tree(proc)
            elif task.status == TaskStatus.QUEUED:
                self.repo.update_progress(
                    task_id,
                    status=TaskStatus.PAUSED,
                    speed_bps=0.0,
                    eta_seconds=None,
                )
                self.task_updated.emit(task_id)
                self.queue_changed.emit()
        self.schedule()

    def resume_task(self, task_id: int) -> None:
        """Resume a paused, canceled, or failed task."""
        with self._lock:
            task = self.repo.get_task(task_id)
            if not task:
                return
            if task.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELED):
                self.repo.update_progress(
                    task_id,
                    status=TaskStatus.QUEUED,
                    error_message="",
                    speed_bps=0.0,
                )
                self.task_updated.emit(task_id)
                self.queue_changed.emit()
        self.schedule()

    def retry_task(self, task_id: int) -> None:
        """Retry a failed or canceled task."""
        self.resume_task(task_id)

    def cancel_task(self, task_id: int) -> None:
        """Cancel a queued or running task."""
        with self._lock:
            task = self.repo.get_task(task_id)
            if not task:
                return
            proc = self._active_procs.get(task_id)
            if proc is not None:
                self._stop_reasons[task_id] = TaskStatus.CANCELED
                terminate_process_tree(proc)
            elif task.status in (TaskStatus.QUEUED, TaskStatus.PAUSED):
                self.repo.update_progress(
                    task_id,
                    status=TaskStatus.CANCELED,
                    speed_bps=0.0,
                    eta_seconds=None,
                )
                self.task_updated.emit(task_id)
                self.queue_changed.emit()
        self.schedule()

    def remove_task(self, task_id: int) -> None:
        """Stop (if running) and delete a task from the database."""
        with self._lock:
            proc = self._active_procs.get(task_id)
            if proc is not None:
                self._stop_reasons[task_id] = TaskStatus.CANCELED
                terminate_process_tree(proc)
        # Wait briefly if worker thread is finishing
        worker = self._active_threads.get(task_id)
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=1.5)
        self.repo.delete_task(task_id)
        self.task_removed.emit(task_id)
        self.queue_changed.emit()
        self.schedule()

    def pause_all(self) -> None:
        """Pause all queued and active tasks."""
        queued_ids: list[int] = []
        with self._lock:
            tasks = self.repo.list_queue_tasks()
            for t in tasks:
                if t.id is None:
                    continue
                proc = self._active_procs.get(t.id)
                if proc is not None:
                    self._stop_reasons[t.id] = TaskStatus.PAUSED
                    terminate_process_tree(proc)
                elif t.status == TaskStatus.QUEUED:
                    queued_ids.append(t.id)
            if queued_ids:
                self.repo.update_tasks_status_bulk(queued_ids, TaskStatus.PAUSED)
        for tid in queued_ids:
            self.task_updated.emit(tid)
        if queued_ids:
            self.queue_changed.emit()
        self.schedule()

    def resume_all(self) -> None:
        """Resume all paused or failed tasks."""
        with self._lock:
            tasks = self.repo.list_queue_tasks()
            resume_ids = [
                t.id
                for t in tasks
                if t.id is not None and t.status in (TaskStatus.PAUSED, TaskStatus.FAILED)
            ]
            if resume_ids:
                self.repo.update_tasks_status_bulk(
                    resume_ids,
                    TaskStatus.QUEUED,
                    error_message="",
                )
        for tid in resume_ids:
            self.task_updated.emit(tid)
        self.queue_changed.emit()
        self.schedule()

    def clear_completed(self) -> int:
        """Delete completed tasks from history."""
        count = self.repo.clear_completed()
        self.queue_changed.emit()
        return count

    def shutdown(self) -> None:
        """Gracefully pause all running tasks on application exit."""
        with self._lock:
            self._shutting_down = True
            active_ids = list(self._active_procs.keys())
        for task_id in active_ids:
            self.pause_task(task_id)
        for t in list(self._active_threads.values()):
            if t.is_alive():
                t.join(timeout=2.0)

    def wait_for_idle(self, timeout: float = 10.0) -> bool:
        """Wait until all active worker threads finish (useful for tests)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if not self._active_threads:
                    queued = [
                        t
                        for t in self.repo.list_queue_tasks()
                        if t.status == TaskStatus.QUEUED
                    ]
                    if not queued:
                        return True
            time.sleep(0.05)
        return False

    # ------------------------------------------------------------------
    # Scheduler & Worker Loop
    # ------------------------------------------------------------------
    def schedule(self) -> None:
        """Start queued tasks up to max_concurrent_downloads."""
        with self._lock:
            if self._shutting_down:
                return
            settings = self.repo.get_settings()
            max_workers = max(1, int(settings.max_concurrent_downloads or 2))
            active_count = len(self._active_threads)
            slots = max_workers - active_count
            if slots <= 0:
                return

            queued_tasks = [
                t
                for t in self.repo.list_queue_tasks()
                if t.status == TaskStatus.QUEUED and t.id not in self._active_threads
            ]

            for task in queued_tasks[:slots]:
                assert task.id is not None
                task_id = task.id
                self._stop_reasons.pop(task_id, None)
                self.repo.update_progress(
                    task_id,
                    status=TaskStatus.FETCHING_INFO,
                    error_message="",
                    speed_bps=0.0,
                )
                self.task_updated.emit(task_id)
                thread = threading.Thread(
                    target=self._run_worker,
                    args=(task_id,),
                    name=f"DownloadWorker-{task_id}",
                    daemon=True,
                )
                self._active_threads[task_id] = thread
                thread.start()

    def _build_cmd(self, task: DownloadTask, settings: AppSettings) -> list[str]:
        if self._command_builder is not None:
            return self._command_builder(task, settings)
        return build_download_args(
            task,
            custom_ytdlp_path=settings.custom_ytdlp_path,
            custom_ffmpeg_path=settings.custom_ffmpeg_path,
        )

    def _run_worker(self, task_id: int) -> None:
        """Background worker executing yt-dlp for a single task."""
        last_emit_time = 0.0
        error_lines: list[str] = []

        try:
            task = self.repo.get_task(task_id)
            if not task:
                return
            settings = self.repo.get_settings()

            if is_spotify_url(task.url) and (not task.title or not task.uploader):
                try:
                    sp_info = extract_spotify_info(task.url, timeout=15)
                    if sp_info.is_playlist and sp_info.entries:
                        first = sp_info.entries[0]
                        task.url = first.url
                        task.title = first.title
                        task.uploader = first.uploader or sp_info.uploader
                        task.duration = first.duration
                        task.thumbnail = first.thumbnail or sp_info.thumbnail
                        self.repo.update_task(task)
                        self.task_updated.emit(task_id)
                        if len(sp_info.entries) > 1:
                            remaining = [
                                {
                                    "url": entry.url,
                                    "title": entry.title,
                                    "uploader": entry.uploader or sp_info.uploader,
                                    "duration": entry.duration,
                                    "thumbnail": entry.thumbnail or sp_info.thumbnail,
                                }
                                for entry in sp_info.entries[1:]
                            ]
                            self.enqueue_many(
                                remaining,
                                base_options=task.options,
                                auto_start=True,
                            )
                    else:
                        task.title = sp_info.title
                        task.uploader = sp_info.uploader
                        task.duration = sp_info.duration
                        task.thumbnail = sp_info.thumbnail
                        self.repo.update_progress(
                            task_id,
                            title=sp_info.title,
                            uploader=sp_info.uploader,
                            duration=sp_info.duration,
                            thumbnail=sp_info.thumbnail,
                        )
                        self.task_updated.emit(task_id)
                except Exception:
                    pass

            preserve_meta = is_spotify_url(task.url) and bool(task.title)
            cmd = self._build_cmd(task, settings)

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=_creationflags(),
            )
            with self._lock:
                self._active_procs[task_id] = proc
                if task_id in self._stop_reasons:
                    terminate_process_tree(proc)

            assert proc.stdout is not None
            try:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue

                    event = parse_ytdlp_line(line)
                    if event is not None:
                        now = time.monotonic()
                        if event.phase == "meta":
                            if preserve_meta:
                                current = self.repo.get_task(task_id)
                                self.repo.update_progress(
                                    task_id,
                                    title=None if (current and current.title) else event.title,
                                    uploader=None if (current and current.uploader) else event.uploader,
                                    duration=(
                                        None
                                        if (current and current.duration is not None)
                                        else event.duration
                                    ),
                                    thumbnail=None if (current and current.thumbnail) else event.thumbnail,
                                )
                            else:
                                self.repo.update_progress(
                                    task_id,
                                    title=event.title,
                                    uploader=event.uploader,
                                    duration=event.duration,
                                    thumbnail=event.thumbnail,
                                )
                            self.task_updated.emit(task_id)
                        elif event.phase == "dest":
                            self.repo.update_progress(task_id, output_path=event.output_path)
                            self.task_updated.emit(task_id)
                        elif event.phase == "post_processing":
                            self.repo.update_progress(
                                task_id,
                                status=TaskStatus.POST_PROCESSING,
                                progress=100.0,
                                speed_bps=0.0,
                                eta_seconds=None,
                            )
                            self.task_updated.emit(task_id)
                        elif event.phase == "downloading":
                            # Throttle SQLite writes & UI signals to ~10 Hz
                            if now - last_emit_time >= 0.1 or (event.progress and event.progress >= 100.0):
                                last_emit_time = now
                                self.repo.update_progress(
                                    task_id,
                                    status=TaskStatus.DOWNLOADING,
                                    progress=event.progress,
                                    downloaded_bytes=event.downloaded_bytes,
                                    total_bytes=event.total_bytes,
                                    speed_bps=event.speed_bps,
                                    eta_seconds=event.eta_seconds,
                                )
                                self.task_updated.emit(task_id)
                    else:
                        if "ERROR:" in line or "error:" in line.lower():
                            error_lines.append(line)
            finally:
                proc.stdout.close()

            retcode = proc.wait()

            with self._lock:
                stop_reason = self._stop_reasons.pop(task_id, None)

            if stop_reason is not None:
                self.repo.update_progress(
                    task_id,
                    status=stop_reason,
                    speed_bps=0.0,
                    eta_seconds=None,
                )
            elif retcode == 0:
                if is_spotify_url(task.url):
                    final_task = self.repo.get_task(task_id)
                    if final_task and final_task.output_path:
                        apply_audio_tags(
                            final_task.output_path,
                            title=final_task.title,
                            uploader=final_task.uploader,
                            thumbnail_url=final_task.thumbnail,
                        )
                self.repo.update_progress(
                    task_id,
                    status=TaskStatus.COMPLETED,
                    progress=100.0,
                    speed_bps=0.0,
                    eta_seconds=None,
                    completed_at=utc_now_iso(),
                )
            else:
                err_msg = error_lines[-1] if error_lines else f"yt-dlp exited with code {retcode}"
                if err_msg.startswith("ERROR:"):
                    err_msg = err_msg[len("ERROR:") :].strip()
                self.repo.update_progress(
                    task_id,
                    status=TaskStatus.FAILED,
                    speed_bps=0.0,
                    eta_seconds=None,
                    error_message=err_msg,
                )

        except Exception as exc:
            self.repo.update_progress(
                task_id,
                status=TaskStatus.FAILED,
                speed_bps=0.0,
                eta_seconds=None,
                error_message=str(exc),
            )
        finally:
            with self._lock:
                self._active_procs.pop(task_id, None)
                self._active_threads.pop(task_id, None)
            self.task_updated.emit(task_id)
            self.queue_changed.emit()
            if not self._shutting_down:
                self.schedule()
