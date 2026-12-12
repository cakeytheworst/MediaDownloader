"""Repository for CRUD operations on downloads and application settings."""

from __future__ import annotations

from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

from downloader.core.models import (
    AppSettings,
    DownloadOptions,
    DownloadTask,
    TaskStatus,
    utc_now_iso,
)
from downloader.db.database import Database


class DownloadRepository:
    """Persists and queries DownloadTask and AppSettings records."""

    def __init__(self, db: Database | Path | str | None = None) -> None:
        if isinstance(db, Database):
            self.db = db
        else:
            self.db = Database(db)
        self._lock = threading.RLock()
        self._settings_cache: AppSettings | None = None

    # ------------------------------------------------------------------
    # Startup Recovery
    # ------------------------------------------------------------------
    def recover_interrupted_tasks(self) -> int:
        """Reset any tasks left in active states from an abrupt shutdown to PAUSED."""
        now = utc_now_iso()
        active_values = (
            TaskStatus.FETCHING_INFO.value,
            TaskStatus.DOWNLOADING.value,
            TaskStatus.POST_PROCESSING.value,
        )
        with self._lock, self.db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE downloads
                SET status = ?, speed_bps = 0.0, eta_seconds = NULL, updated_at = ?
                WHERE status IN (?, ?, ?)
                """,
                (TaskStatus.PAUSED.value, now, *active_values),
            )
            conn.commit()
            return cur.rowcount

    # ------------------------------------------------------------------
    # Download Task CRUD
    # ------------------------------------------------------------------
    def _insert_task_row(
        self,
        conn: sqlite3.Connection,
        task: DownloadTask,
        now: str,
    ) -> DownloadTask:
        task.created_at = task.created_at or now
        task.updated_at = now
        cur = conn.execute(
            """
            INSERT INTO downloads (
                url, title, uploader, duration, thumbnail, status,
                progress, speed_bps, eta_seconds, total_bytes, downloaded_bytes,
                output_path, error_message, options_json,
                created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task.url,
                task.title,
                task.uploader,
                task.duration,
                task.thumbnail,
                task.status.value,
                task.progress,
                task.speed_bps,
                task.eta_seconds,
                task.total_bytes,
                task.downloaded_bytes,
                task.output_path,
                task.error_message,
                task.options.to_json(),
                task.created_at,
                task.updated_at,
                task.completed_at,
            ),
        )
        task.id = int(cur.lastrowid)
        return task

    def add_task(self, task: DownloadTask) -> DownloadTask:
        """Insert a new download task and return it with its assigned ID."""
        now = utc_now_iso()
        with self._lock, self.db.connect() as conn:
            self._insert_task_row(conn, task, now)
            conn.commit()
        return task

    def add_tasks_bulk(self, tasks: list[DownloadTask]) -> list[DownloadTask]:
        """Insert multiple download tasks in a single SQLite transaction."""
        if not tasks:
            return []
        now = utc_now_iso()
        with self._lock, self.db.connect() as conn:
            for task in tasks:
                self._insert_task_row(conn, task, now)
            conn.commit()
        return tasks

    def get_task(self, task_id: int) -> DownloadTask | None:
        """Fetch a single task by ID."""
        with self._lock, self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM downloads WHERE id = ?",
                (task_id,),
            ).fetchone()
        return self._row_to_task(row) if row else None

    def list_tasks(self, include_completed: bool = True) -> list[DownloadTask]:
        """List all tasks ordered by ID ascending (queue order)."""
        query = "SELECT * FROM downloads"
        params: tuple[Any, ...] = ()
        if not include_completed:
            query += " WHERE status != ?"
            params = (TaskStatus.COMPLETED.value,)
        query += " ORDER BY id ASC"
        with self._lock, self.db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_task(r) for r in rows]

    def list_queue_tasks(self) -> list[DownloadTask]:
        """Return tasks that belong in the active Queue tab (not completed)."""
        with self._lock, self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM downloads WHERE status != ? ORDER BY id ASC",
                (TaskStatus.COMPLETED.value,),
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def list_history_tasks(self) -> list[DownloadTask]:
        """Return completed tasks ordered by completion time descending."""
        with self._lock, self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM downloads WHERE status = ? ORDER BY completed_at DESC, id DESC",
                (TaskStatus.COMPLETED.value,),
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def update_task(self, task: DownloadTask) -> None:
        """Persist all mutable fields of a DownloadTask."""
        if task.id is None:
            raise ValueError("Cannot update DownloadTask without an id")
        task.updated_at = utc_now_iso()
        with self._lock, self.db.connect() as conn:
            conn.execute(
                """
                UPDATE downloads SET
                    url = ?,
                    title = ?,
                    uploader = ?,
                    duration = ?,
                    thumbnail = ?,
                    status = ?,
                    progress = ?,
                    speed_bps = ?,
                    eta_seconds = ?,
                    total_bytes = ?,
                    downloaded_bytes = ?,
                    output_path = ?,
                    error_message = ?,
                    options_json = ?,
                    updated_at = ?,
                    completed_at = ?
                WHERE id = ?
                """,
                (
                    task.url,
                    task.title,
                    task.uploader,
                    task.duration,
                    task.thumbnail,
                    task.status.value,
                    task.progress,
                    task.speed_bps,
                    task.eta_seconds,
                    task.total_bytes,
                    task.downloaded_bytes,
                    task.output_path,
                    task.error_message,
                    task.options.to_json(),
                    task.updated_at,
                    task.completed_at,
                    task.id,
                ),
            )
            conn.commit()

    def update_progress(
        self,
        task_id: int,
        *,
        status: TaskStatus | None = None,
        progress: float | None = None,
        speed_bps: float | None = None,
        eta_seconds: int | None = None,
        total_bytes: int | None = None,
        downloaded_bytes: int | None = None,
        output_path: str | None = None,
        title: str | None = None,
        uploader: str | None = None,
        duration: float | None = None,
        thumbnail: str | None = None,
        error_message: str | None = None,
        completed_at: str | None = None,
    ) -> None:
        """Lightweight partial update for frequent progress callbacks."""
        assignments: list[str] = ["updated_at = ?"]
        values: list[Any] = [utc_now_iso()]

        fields: dict[str, Any] = {
            "status": status.value if status is not None else None,
            "progress": progress,
            "speed_bps": speed_bps,
            "eta_seconds": eta_seconds,
            "total_bytes": total_bytes,
            "downloaded_bytes": downloaded_bytes,
            "output_path": output_path,
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "thumbnail": thumbnail,
            "error_message": error_message,
            "completed_at": completed_at,
        }
        for col, val in fields.items():
            if val is not None:
                assignments.append(f"{col} = ?")
                values.append(val)

        values.append(task_id)
        sql = f"UPDATE downloads SET {', '.join(assignments)} WHERE id = ?"
        with self._lock, self.db.connect() as conn:
            conn.execute(sql, tuple(values))
            conn.commit()

    def update_tasks_status_bulk(
        self,
        task_ids: list[int],
        status: TaskStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        """Batch-update status (and optional error message) in a single SQLite transaction."""
        if not task_ids:
            return
        placeholders = ", ".join("?" for _ in task_ids)
        now = utc_now_iso()
        if error_message is not None:
            sql = (
                f"UPDATE downloads SET status = ?, error_message = ?, speed_bps = 0.0, "
                f"eta_seconds = NULL, updated_at = ? WHERE id IN ({placeholders})"
            )
            params: tuple[Any, ...] = (status.value, error_message, now, *task_ids)
        else:
            sql = (
                f"UPDATE downloads SET status = ?, speed_bps = 0.0, "
                f"eta_seconds = NULL, updated_at = ? WHERE id IN ({placeholders})"
            )
            params = (status.value, now, *task_ids)
        with self._lock, self.db.connect() as conn:
            conn.execute(sql, params)
            conn.commit()

    def delete_task(self, task_id: int) -> None:
        """Delete a task record from SQLite."""
        with self._lock, self.db.connect() as conn:
            conn.execute("DELETE FROM downloads WHERE id = ?", (task_id,))
            conn.commit()

    def clear_completed(self) -> int:
        """Delete all completed tasks from history."""
        with self._lock, self.db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM downloads WHERE status = ?",
                (TaskStatus.COMPLETED.value,),
            )
            conn.commit()
            return cur.rowcount

    def _row_to_task(self, row: sqlite3.Row) -> DownloadTask:
        status_str = row["status"]
        try:
            status = TaskStatus(status_str)
        except ValueError:
            status = TaskStatus.QUEUED
        return DownloadTask(
            id=int(row["id"]),
            url=row["url"],
            title=row["title"] or "",
            uploader=row["uploader"] or "",
            duration=row["duration"],
            thumbnail=row["thumbnail"] or "",
            status=status,
            progress=float(row["progress"] or 0.0),
            speed_bps=float(row["speed_bps"] or 0.0),
            eta_seconds=row["eta_seconds"],
            total_bytes=row["total_bytes"],
            downloaded_bytes=int(row["downloaded_bytes"] or 0),
            output_path=row["output_path"] or "",
            error_message=row["error_message"] or "",
            options=DownloadOptions.from_json(row["options_json"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
        )

    # ------------------------------------------------------------------
    # Settings CRUD
    # ------------------------------------------------------------------
    def get_settings(self) -> AppSettings:
        """Load AppSettings from in-memory cache or the SQLite settings table."""
        with self._lock:
            if self._settings_cache is not None:
                return replace(self._settings_cache)
            defaults = AppSettings()
            raw_map: dict[str, Any] = asdict(defaults)
            with self.db.connect() as conn:
                rows = conn.execute("SELECT key, value FROM settings").fetchall()
            for row in rows:
                k = row["key"]
                if k in raw_map:
                    try:
                        raw_map[k] = json.loads(row["value"])
                    except json.JSONDecodeError:
                        raw_map[k] = row["value"]
            loaded = AppSettings(**raw_map)
            self._settings_cache = replace(loaded)
            return loaded

    def save_settings(self, settings: AppSettings) -> None:
        """Save all AppSettings fields to SQLite in a single transaction."""
        data = asdict(settings)
        rows = [(k, json.dumps(v)) for k, v in data.items()]
        with self._lock, self.db.connect() as conn:
            conn.executemany(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                rows,
            )
            conn.commit()
            self._settings_cache = replace(settings)
