from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union


class Database:
    """Thread-safe SQLite store for caches and recent TV launches."""

    def __init__(self, db_path: Union[str, Path]) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS provider_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS discover_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS deeplink_cache (
                    cache_key TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    is_fallback INTEGER NOT NULL DEFAULT 0,
                    expires_at REAL NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS recent_launches (
                    tmdb_id INTEGER PRIMARY KEY,
                    media_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    year TEXT NOT NULL DEFAULT '',
                    poster_path TEXT NOT NULL DEFAULT '',
                    service TEXT NOT NULL,
                    deep_link TEXT NOT NULL,
                    is_fallback INTEGER NOT NULL DEFAULT 0,
                    launched_at REAL NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _get_json_cache(self, table: str, key: str) -> Optional[Any]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                f"SELECT payload, expires_at FROM {table} WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= now:
                self._conn.execute(f"DELETE FROM {table} WHERE cache_key = ?", (key,))
                self._conn.commit()
                return None
            return json.loads(row["payload"])

    def _set_json_cache(self, table: str, key: str, data: Any, ttl_seconds: int) -> None:
        expires_at = time.time() + ttl_seconds
        payload = json.dumps(data)
        with self._lock:
            self._conn.execute(
                f"""
                INSERT INTO {table} (cache_key, payload, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload = excluded.payload,
                    expires_at = excluded.expires_at
                """,
                (key, payload, expires_at),
            )
            self._conn.commit()

    def get_provider_cache(self, key: str) -> Optional[List[Dict[str, str]]]:
        return self._get_json_cache("provider_cache", key)

    def set_provider_cache(
        self, key: str, providers: List[Dict[str, str]], ttl_seconds: int = 86400
    ) -> None:
        self._set_json_cache("provider_cache", key, providers, ttl_seconds)

    def get_discover_cache(self, key: str) -> Optional[Dict[str, Any]]:
        return self._get_json_cache("discover_cache", key)

    def set_discover_cache(
        self, key: str, payload: Dict[str, Any], ttl_seconds: int = 21600
    ) -> None:
        self._set_json_cache("discover_cache", key, payload, ttl_seconds)

    def get_deeplink_cache(self, key: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT url, is_fallback, expires_at FROM deeplink_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= now:
                self._conn.execute(
                    "DELETE FROM deeplink_cache WHERE cache_key = ?", (key,)
                )
                self._conn.commit()
                return None
            return {
                "url": row["url"],
                "is_fallback": bool(row["is_fallback"]),
            }

    def set_deeplink_cache(
        self,
        key: str,
        url: str,
        is_fallback: bool,
        ttl_seconds: int = 172800,
    ) -> None:
        expires_at = time.time() + ttl_seconds
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO deeplink_cache (cache_key, url, is_fallback, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    url = excluded.url,
                    is_fallback = excluded.is_fallback,
                    expires_at = excluded.expires_at
                """,
                (key, url, 1 if is_fallback else 0, expires_at),
            )
            self._conn.commit()

    def record_launch(
        self,
        tmdb_id: int,
        media_type: str,
        title: str,
        year: str,
        poster_path: str,
        service: str,
        deep_link: str,
        is_fallback: bool = False,
        max_items: int = 16,
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO recent_launches (
                    tmdb_id, media_type, title, year, poster_path,
                    service, deep_link, is_fallback, launched_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tmdb_id) DO UPDATE SET
                    media_type = excluded.media_type,
                    title = excluded.title,
                    year = excluded.year,
                    poster_path = excluded.poster_path,
                    service = excluded.service,
                    deep_link = excluded.deep_link,
                    is_fallback = excluded.is_fallback,
                    launched_at = excluded.launched_at
                """,
                (
                    tmdb_id,
                    media_type,
                    title,
                    year or "",
                    poster_path or "",
                    service,
                    deep_link,
                    1 if is_fallback else 0,
                    now,
                ),
            )
            self._conn.execute(
                """
                DELETE FROM recent_launches
                WHERE tmdb_id NOT IN (
                    SELECT tmdb_id FROM recent_launches
                    ORDER BY launched_at DESC
                    LIMIT ?
                )
                """,
                (max_items,),
            )
            self._conn.commit()

    def get_recent_launches(self, limit: int = 16) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT tmdb_id, media_type, title, year, poster_path,
                       service, deep_link, is_fallback, launched_at
                FROM recent_launches
                ORDER BY launched_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        results: List[Dict[str, Any]] = []
        for row in rows:
            poster_path = row["poster_path"] or ""
            poster_url = f"/api/poster/{poster_path.lstrip('/')}" if poster_path else ""
            results.append(
                {
                    "tmdb_id": row["tmdb_id"],
                    "media_type": row["media_type"],
                    "title": row["title"],
                    "year": row["year"],
                    "poster_path": poster_path,
                    "poster_url": poster_url,
                    "service": row["service"],
                    "deep_link": row["deep_link"],
                    "is_fallback": bool(row["is_fallback"]),
                    "launched_at": row["launched_at"],
                }
            )
        return results

    def get_last_launch(self) -> Optional[Dict[str, Any]]:
        items = self.get_recent_launches(limit=1)
        return items[0] if items else None
