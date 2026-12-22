import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Optional, Dict, Any


class LectureCacheManager:
    """كاش دائم (SQLite) بالبصمة SHA-256 يمنع إعادة دفع التكلفة لنفس المحاضرة."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lecture_cache (
                    cache_key TEXT PRIMARY KEY,
                    title TEXT,
                    mode TEXT,
                    primary_markdown TEXT,
                    smart_data_json TEXT,
                    full_transcript TEXT,
                    actual_model TEXT,
                    total_chunks INTEGER,
                    slides_count INTEGER,
                    warnings_json TEXT,
                    created_at REAL,
                    hit_count INTEGER DEFAULT 0
                )
                """
            )
            conn.commit()

    @staticmethod
    def build_cache_key(
        media_sha256: str,
        pdf_sha256: str,
        mode: str,
        start_sec: int = 0,
        end_sec: int = 0,
        filter_offtopic: bool = False,
        custom_notes: str = "",
    ) -> str:
        notes_hash = hashlib.sha256((custom_notes or "").strip().encode("utf-8")).hexdigest()[:12]
        raw = f"{media_sha256}:{pdf_sha256 or 'no_pdf'}:{mode}:s{start_sec}:e{end_sec}:f{int(bool(filter_offtopic))}:n{notes_hash}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM lecture_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE lecture_cache SET hit_count = hit_count + 1 WHERE cache_key = ?",
                (cache_key,),
            )
            conn.commit()
            return {
                "title": row["title"],
                "mode": row["mode"],
                "primary_markdown": row["primary_markdown"],
                "smart_data": json.loads(row["smart_data_json"] or "null"),
                "full_transcript": row["full_transcript"],
                "actual_model": row["actual_model"],
                "total_chunks": row["total_chunks"],
                "slides_count": row["slides_count"],
                "warnings": json.loads(row["warnings_json"] or "[]"),
                "hit_count": row["hit_count"] + 1,
            }

    def set(
        self,
        cache_key: str,
        title: str,
        mode: str,
        primary_markdown: str,
        smart_data: Optional[Dict[str, Any]],
        full_transcript: str,
        actual_model: str,
        total_chunks: int,
        slides_count: int,
        warnings: list,
    ) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO lecture_cache (
                    cache_key, title, mode, primary_markdown, smart_data_json,
                    full_transcript, actual_model, total_chunks, slides_count,
                    warnings_json, created_at, hit_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    cache_key,
                    title,
                    mode,
                    primary_markdown,
                    json.dumps(smart_data, ensure_ascii=False) if smart_data else "null",
                    full_transcript,
                    actual_model,
                    total_chunks,
                    slides_count,
                    json.dumps(warnings or [], ensure_ascii=False),
                    time.time(),
                ),
            )
            conn.commit()
