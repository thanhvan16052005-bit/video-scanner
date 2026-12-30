from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from src.models import VideoInsight, VideoMetadata

DEFAULT_CACHE_PATH = Path("data") / "cache.db"


class InsightCache:
    """SQLite cache lưu kết quả phân tích theo (platform, video_id) để tránh gọi lại AI."""

    def __init__(self, db_path: Path | str = DEFAULT_CACHE_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS insights (
                    platform TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    analyzed_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    insight_json TEXT NOT NULL,
                    PRIMARY KEY (platform, video_id)
                )
                """
            )
            conn.commit()

    def get(self, platform: str, video_id: str) -> Optional[VideoInsight]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT insight_json FROM insights WHERE platform = ? AND video_id = ?",
                (platform, video_id),
            ).fetchone()
        if not row:
            return None
        return VideoInsight.model_validate_json(row[0])

    def set(self, metadata: VideoMetadata, insight: VideoInsight) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO insights (
                    platform, video_id, analyzed_at, metadata_json, insight_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    metadata.platform,
                    metadata.video_id,
                    now_iso,
                    metadata.model_dump_json(),
                    insight.model_dump_json(),
                ),
            )
            conn.commit()

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM insights").fetchone()
        return int(row[0]) if row else 0

    def clear(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM insights")
            conn.commit()
            return cur.rowcount
