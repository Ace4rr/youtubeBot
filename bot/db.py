"""Lightweight SQLite persistence for the couple's YouTube watchlist."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path
from typing import Any


VALID_FILTERS = ("all", "match", "short", "long", "watched")


class Database:
    """Thread-safe / single-process SQLite storage for videos, users, and likes."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if str(self.db_path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                display_name TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                yt_id TEXT UNIQUE NOT NULL,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                channel TEXT NOT NULL,
                duration_sec INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT '',
                thumb_b64 TEXT NOT NULL DEFAULT '',
                bg_color TEXT NOT NULL DEFAULT '#1e293b',
                added_by INTEGER NOT NULL,
                watched INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS likes (
                video_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (video_id, user_id),
                FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_videos_watched_created
                ON videos (watched, created_at DESC);
            """
        )
        self.conn.commit()

    def upsert_user(self, user_id: int, display_name: str) -> None:
        clean_name = (display_name or str(user_id)).strip()[:48]
        self.conn.execute(
            """
            INSERT INTO users (user_id, display_name)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET display_name = excluded.display_name
            """,
            (user_id, clean_name),
        )
        self.conn.commit()

    def get_user_name(self, user_id: int, labels: dict[int, str] | None = None) -> str:
        if labels and user_id in labels:
            return labels[user_id]
        row = self.conn.execute(
            "SELECT display_name FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if row and row["display_name"]:
            return str(row["display_name"])
        return f"User {user_id}"

    def _row_to_dict(
        self,
        row: sqlite3.Row,
        viewer_id: int = 0,
        total_allowed_count: int = 2,
        labels: dict[int, str] | None = None,
    ) -> dict[str, Any]:
        video_id = int(row["id"])
        like_rows = self.conn.execute(
            "SELECT user_id FROM likes WHERE video_id = ?",
            (video_id,),
        ).fetchall()
        liked_by = [int(r["user_id"]) for r in like_rows]
        match_threshold = min(2, max(1, total_allowed_count))
        added_by = int(row["added_by"])
        return {
            "id": video_id,
            "yt_id": str(row["yt_id"]),
            "url": str(row["url"]),
            "title": str(row["title"]),
            "channel": str(row["channel"]),
            "duration_sec": int(row["duration_sec"]),
            "note": str(row["note"]),
            "thumb_b64": str(row["thumb_b64"]),
            "bg_color": str(row["bg_color"]),
            "added_by": added_by,
            "added_by_name": self.get_user_name(added_by, labels),
            "watched": bool(row["watched"]),
            "created_at": str(row["created_at"]),
            "liked_by": liked_by,
            "like_count": len(liked_by),
            "liked_by_me": viewer_id in liked_by,
            "is_match": len(liked_by) >= match_threshold,
        }

    def get_video(
        self,
        video_id: int,
        viewer_id: int = 0,
        total_allowed_count: int = 2,
        labels: dict[int, str] | None = None,
    ) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        if not row:
            return None
        return self._row_to_dict(row, viewer_id=viewer_id, total_allowed_count=total_allowed_count, labels=labels)

    def add_video(
        self,
        *,
        yt_id: str,
        url: str,
        title: str,
        channel: str,
        duration_sec: int,
        note: str,
        thumb_b64: str,
        bg_color: str,
        added_by: int,
        auto_like_author: bool = True,
        total_allowed_count: int = 2,
        labels: dict[int, str] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a video or return the existing row if yt_id already exists."""
        existing = self.conn.execute("SELECT * FROM videos WHERE yt_id = ?", (yt_id,)).fetchone()
        if existing:
            vid = int(existing["id"])
            clean_note = (note or "")[:120]
            if bool(existing["watched"]):
                self.conn.execute(
                    """
                    UPDATE videos
                    SET watched = 0,
                        added_by = ?,
                        note = CASE WHEN ? != '' THEN ? ELSE note END,
                        created_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (added_by, clean_note, clean_note, vid),
                )
                self.conn.execute("DELETE FROM likes WHERE video_id = ?", (vid,))
                if auto_like_author:
                    self.conn.execute(
                        "INSERT OR IGNORE INTO likes (video_id, user_id) VALUES (?, ?)",
                        (vid, added_by),
                    )
                self.conn.commit()
                existing = self.conn.execute("SELECT * FROM videos WHERE id = ?", (vid,)).fetchone()
                res = self._row_to_dict(
                    existing,
                    viewer_id=added_by,
                    total_allowed_count=total_allowed_count,
                    labels=labels,
                )
                res["restored"] = True
                return res, True

            if clean_note and not existing["note"]:
                self.conn.execute(
                    "UPDATE videos SET note = ? WHERE id = ?",
                    (clean_note, vid),
                )
                self.conn.commit()
                existing = self.conn.execute("SELECT * FROM videos WHERE id = ?", (vid,)).fetchone()
            return (
                self._row_to_dict(
                    existing,
                    viewer_id=added_by,
                    total_allowed_count=total_allowed_count,
                    labels=labels,
                ),
                False,
            )

        cur = self.conn.execute(
            """
            INSERT INTO videos (yt_id, url, title, channel, duration_sec, note, thumb_b64, bg_color, added_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                yt_id,
                url,
                (title or f"YouTube ({yt_id})")[:200],
                (channel or "YouTube")[:120],
                max(0, int(duration_sec)),
                (note or "")[:120],
                thumb_b64 or "",
                bg_color or "#1e293b",
                added_by,
            ),
        )
        video_id = int(cur.lastrowid)
        if auto_like_author:
            self.conn.execute(
                "INSERT OR IGNORE INTO likes (video_id, user_id) VALUES (?, ?)",
                (video_id, added_by),
            )
        self.conn.commit()
        row = self.conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return (
            self._row_to_dict(
                row,
                viewer_id=added_by,
                total_allowed_count=total_allowed_count,
                labels=labels,
            ),
            True,
        )

    def list_videos(
        self,
        filter_key: str = "all",
        user_id: int = 0,
        total_allowed_count: int = 2,
        labels: dict[int, str] | None = None,
    ) -> list[dict[str, Any]]:
        """List videos for a given filter, ordered by mutual matches first then newest."""
        fkey = filter_key if filter_key in VALID_FILTERS else "all"
        match_threshold = min(2, max(1, total_allowed_count))

        if fkey == "watched":
            where_clause = "v.watched = 1"
            order_clause = "v.created_at DESC, v.id DESC"
        else:
            clauses = ["v.watched = 0"]
            if fkey == "short":
                clauses.append("v.duration_sec > 0 AND v.duration_sec <= 1200")
            elif fkey == "long":
                clauses.append("v.duration_sec > 1200")
            where_clause = " AND ".join(clauses)
            order_clause = "(like_cnt >= ?) DESC, like_cnt DESC, v.created_at DESC, v.id DESC"

        having_clause = "HAVING like_cnt >= ?" if fkey == "match" else ""
        sql = f"""
            SELECT v.*, COUNT(l.user_id) AS like_cnt
            FROM videos v
            LEFT JOIN likes l ON l.video_id = v.id
            WHERE {where_clause}
            GROUP BY v.id
            {having_clause}
            ORDER BY {order_clause}
        """

        params: list[Any] = []
        if fkey == "match":
            params.append(match_threshold)
        if fkey != "watched":
            params.append(match_threshold)

        rows = self.conn.execute(sql, params).fetchall()
        return [
            self._row_to_dict(
                r,
                viewer_id=user_id,
                total_allowed_count=total_allowed_count,
                labels=labels,
            )
            for r in rows
        ]

    def list_all_videos(
        self,
        user_id: int = 0,
        total_allowed_count: int = 2,
        labels: dict[int, str] | None = None,
    ) -> list[dict[str, Any]]:
        """List all videos: unwatched (matches first) followed by watched archive."""
        match_threshold = min(2, max(1, total_allowed_count))
        rows = self.conn.execute(
            """
            SELECT v.*, COUNT(l.user_id) AS like_cnt
            FROM videos v
            LEFT JOIN likes l ON l.video_id = v.id
            GROUP BY v.id
            ORDER BY
                v.watched ASC,
                (CASE WHEN v.watched = 0 THEN (like_cnt >= ?) ELSE 0 END) DESC,
                (CASE WHEN v.watched = 0 THEN like_cnt ELSE 0 END) DESC,
                v.created_at DESC,
                v.id DESC
            """,
            (match_threshold,),
        ).fetchall()
        return [
            self._row_to_dict(
                r,
                viewer_id=user_id,
                total_allowed_count=total_allowed_count,
                labels=labels,
            )
            for r in rows
        ]

    def search_videos(
        self,
        query: str,
        viewer_id: int = 0,
        total_allowed_count: int = 2,
        labels: dict[int, str] | None = None,
    ) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []
        like_q = f"%{q}%"
        rows = self.conn.execute(
            """
            SELECT * FROM videos
            WHERE title LIKE ? COLLATE NOCASE
               OR channel LIKE ? COLLATE NOCASE
               OR note LIKE ? COLLATE NOCASE
            ORDER BY watched ASC, created_at DESC, id DESC
            LIMIT 25
            """,
            (like_q, like_q, like_q),
        ).fetchall()
        return [
            self._row_to_dict(
                r,
                viewer_id=viewer_id,
                total_allowed_count=total_allowed_count,
                labels=labels,
            )
            for r in rows
        ]

    def toggle_like(self, video_id: int, user_id: int) -> tuple[bool, int]:
        """Toggle user's like on a video. Returns (is_liked_now, total_likes)."""
        exists = self.conn.execute(
            "SELECT 1 FROM likes WHERE video_id = ? AND user_id = ?",
            (video_id, user_id),
        ).fetchone()
        if exists:
            self.conn.execute(
                "DELETE FROM likes WHERE video_id = ? AND user_id = ?",
                (video_id, user_id),
            )
            liked_now = False
        else:
            self.conn.execute(
                "INSERT OR IGNORE INTO likes (video_id, user_id) VALUES (?, ?)",
                (video_id, user_id),
            )
            liked_now = True
        self.conn.commit()
        cnt_row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM likes WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return liked_now, int(cnt_row["cnt"]) if cnt_row else 0

    def toggle_watched(self, video_id: int) -> bool:
        """Flip watched status and return the new boolean value."""
        row = self.conn.execute("SELECT watched FROM videos WHERE id = ?", (video_id,)).fetchone()
        if not row:
            return False
        new_val = 0 if row["watched"] else 1
        self.conn.execute("UPDATE videos SET watched = ? WHERE id = ?", (new_val, video_id))
        self.conn.commit()
        return bool(new_val)

    def delete_video(self, video_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def pick_random(
        self,
        max_minutes: int | None = None,
        total_allowed_count: int = 2,
        viewer_id: int = 0,
        labels: dict[int, str] | None = None,
    ) -> dict[str, Any] | None:
        """Pick a random unwatched video, prioritizing mutual matches first."""
        videos = self.list_videos("all", user_id=viewer_id, total_allowed_count=total_allowed_count, labels=labels)
        if max_minutes is not None and max_minutes > 0:
            max_sec = max_minutes * 60
            filtered = [v for v in videos if 0 < v["duration_sec"] <= max_sec]
            if filtered:
                videos = filtered
            else:
                # Include unknown-duration videos if strict filter yielded nothing
                videos = [v for v in videos if v["duration_sec"] <= max_sec]

        if not videos:
            return None

        matches = [v for v in videos if v["is_match"]]
        pool = matches if matches else videos
        return random.choice(pool)

    def get_stats(self, total_allowed_count: int = 2) -> dict[str, int]:
        unwatched = self.conn.execute("SELECT COUNT(*) AS c, COALESCE(SUM(duration_sec), 0) AS dur FROM videos WHERE watched = 0").fetchone()
        watched = self.conn.execute("SELECT COUNT(*) AS c FROM videos WHERE watched = 1").fetchone()
        match_threshold = min(2, max(1, total_allowed_count))
        matches = self.conn.execute(
            """
            SELECT COUNT(*) AS c FROM (
                SELECT v.id
                FROM videos v
                JOIN likes l ON l.video_id = v.id
                WHERE v.watched = 0
                GROUP BY v.id
                HAVING COUNT(l.user_id) >= ?
            )
            """,
            (match_threshold,),
        ).fetchone()
        return {
            "unwatched": int(unwatched["c"]) if unwatched else 0,
            "unwatched_sec": int(unwatched["dur"]) if unwatched else 0,
            "watched": int(watched["c"]) if watched else 0,
            "matches": int(matches["c"]) if matches else 0,
        }
