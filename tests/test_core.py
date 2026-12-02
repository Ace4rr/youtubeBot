"""Unit tests for FilmBot core modules and widget-sandbox byte budgets."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import unittest
import zlib
from unittest.mock import patch

from PIL import Image

from bot.config import load_config, parse_allowed_user_ids, parse_user_labels
from bot.db import Database
from bot.widget import (
    MAX_QUERY_ANSWER_BYTES,
    MAX_WIDGET_RAW_BYTES,
    MAX_WIDGET_ZLIB_BYTES,
    build_card_payload,
    render_widget_html,
)
from bot.youtube import extract_youtube_id_and_note, format_duration, make_micro_thumb


class ConfigTests(unittest.TestCase):
    def test_parse_allowed_user_ids_valid(self) -> None:
        self.assertEqual(parse_allowed_user_ids("111, 222 ,111"), frozenset({111, 222}))

    def test_parse_allowed_user_ids_empty_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_allowed_user_ids("  ,  ")

    def test_parse_allowed_user_ids_invalid_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_allowed_user_ids("123,abc")

    def test_parse_user_labels(self) -> None:
        labels = parse_user_labels("101:Аня, 202: Макс , broken")
        self.assertEqual(labels, {101: "Аня", 202: "Макс"})

    def test_load_config_requires_token_and_ids(self) -> None:
        with patch.dict(os.environ, {"BOT_TOKEN": "", "ALLOWED_USER_IDS": "123"}, clear=True):
            with self.assertRaises(ValueError):
                load_config()
        with patch.dict(os.environ, {"BOT_TOKEN": "tok", "ALLOWED_USER_IDS": ""}, clear=True):
            with self.assertRaises(ValueError):
                load_config()


class YouTubeTests(unittest.TestCase):
    def test_extract_youtube_urls_and_notes(self) -> None:
        cases = [
            ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ", ""),
            ("https://youtu.be/dQw4w9WgXcQ?t=42 глянем вечером!", "dQw4w9WgXcQ", "глянем вечером!"),
            ("крутой обзор https://m.youtube.com/shorts/abcdefghijk", "abcdefghijk", "крутой обзор"),
            ("https://youtube.com/live/1234567890_?feature=share", "1234567890_", ""),
            ("https://www.youtube.com/embed/AbCdEfGhIjK", "AbCdEfGhIjK", ""),
            ("https://vimeo.com/12345678", None, ""),
        ]
        for text, expected_id, expected_note in cases:
            yt_id, note = extract_youtube_id_and_note(text)
            self.assertEqual(yt_id, expected_id, msg=text)
            self.assertEqual(note, expected_note, msg=text)

    def test_format_duration(self) -> None:
        self.assertEqual(format_duration(0), "")
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(3661), "1:01:01")

    def test_make_micro_thumb_fits_budget(self) -> None:
        img = Image.new("RGB", (320, 180), color=(210, 80, 50))
        # Add noise so JPEG isn't trivially tiny
        for x in range(0, 320, 4):
            for y in range(0, 180, 4):
                img.putpixel((x, y), ((x * 7) % 255, (y * 13) % 255, ((x + y) * 3) % 255))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)

        b64, bg_color = make_micro_thumb(buf.getvalue())
        self.assertTrue(b64)
        self.assertLessEqual(len(b64), 600)
        self.assertRegex(bg_color, r"^#[0-9a-f]{6}$")
        # Must decode cleanly back to an image
        decoded = base64.b64decode(b64)
        with Image.open(io.BytesIO(decoded)) as out:
            self.assertEqual(out.format, "JPEG")


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = Database(":memory:")
        self.db.upsert_user(1, "Аня")
        self.db.upsert_user(2, "Макс")

    def tearDown(self) -> None:
        self.db.close()

    def test_add_duplicate_like_match_filters_and_roulette(self) -> None:
        v1, new1 = self.db.add_video(
            yt_id="vid00000001",
            url="https://youtu.be/vid00000001",
            title="Короткое видео",
            channel="Канал А",
            duration_sec=600,
            note="за ужином",
            thumb_b64="",
            bg_color="#112233",
            added_by=1,
        )
        self.assertTrue(new1)
        self.assertEqual(v1["like_count"], 1)
        self.assertFalse(v1["is_match"])

        # Duplicate detection
        _, new1_dup = self.db.add_video(
            yt_id="vid00000001",
            url="https://youtu.be/vid00000001",
            title="Другое",
            channel="Канал А",
            duration_sec=600,
            note="",
            thumb_b64="",
            bg_color="#112233",
            added_by=2,
        )
        self.assertFalse(new1_dup)

        # Second video (long, no match)
        v2, _ = self.db.add_video(
            yt_id="vid00000002",
            url="https://youtu.be/vid00000002",
            title="Длинный подкаст про космос",
            channel="Космос ТВ",
            duration_sec=3600,
            note="",
            thumb_b64="",
            bg_color="#223344",
            added_by=2,
        )

        # Partner likes v1 -> creates mutual match
        liked_now, total_likes = self.db.toggle_like(v1["id"], 2)
        self.assertTrue(liked_now)
        self.assertEqual(total_likes, 2)

        all_list = self.db.list_videos("all", user_id=1, total_allowed_count=2)
        self.assertEqual(len(all_list), 2)
        self.assertEqual(all_list[0]["id"], v1["id"])  # match sorted first
        self.assertTrue(all_list[0]["is_match"])

        self.assertEqual(len(self.db.list_videos("match", user_id=1, total_allowed_count=2)), 1)
        self.assertEqual(len(self.db.list_videos("short", user_id=1, total_allowed_count=2)), 1)
        self.assertEqual(len(self.db.list_videos("long", user_id=1, total_allowed_count=2)), 1)

        # Roulette prioritizes matches
        for _ in range(5):
            picked = self.db.pick_random(total_allowed_count=2)
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked["id"], v1["id"])

        # Search
        found = self.db.search_videos("космос")
        self.assertEqual([v["id"] for v in found], [v2["id"]])

        # Mark watched -> moves to watched filter
        self.assertTrue(self.db.toggle_watched(v1["id"]))
        self.assertEqual(len(self.db.list_videos("watched", user_id=1, total_allowed_count=2)), 1)
        self.assertEqual(len(self.db.list_videos("all", user_id=1, total_allowed_count=2)), 1)

        stats = self.db.get_stats(total_allowed_count=2)
        self.assertEqual(stats["unwatched"], 1)
        self.assertEqual(stats["watched"], 1)
        self.assertEqual(stats["matches"], 0)

        # Delete
        self.assertTrue(self.db.delete_video(v2["id"]))
        self.assertEqual(len(self.db.list_videos("all", user_id=1, total_allowed_count=2)), 0)


class WidgetTests(unittest.TestCase):
    def test_build_card_payload_never_exceeds_1024_utf8_bytes(self) -> None:
        huge_videos = [
            {
                "id": 999,
                "yt_id": "dQw4w9WgXcQ",
                "title": "Очень длинное русское название видео " * 12,
                "channel": "Очень длинный канал " * 8,
                "note": "Комментарий для совместного просмотра " * 10,
                "added_by_name": "ОченьДлинноеИмяПартнера",
                "duration_sec": 4523,
                "liked_by_me": True,
                "is_match": True,
                "watched": False,
                "bg_color": "#334155",
                "thumb_b64": "A" * 580,
            }
        ]
        payload = build_card_payload(huge_videos, 0, "all")
        self.assertLessEqual(len(payload.encode("utf-8")), MAX_QUERY_ANSWER_BYTES)
        parsed = json.loads(payload)
        self.assertEqual(parsed["id"], 999)
        self.assertEqual(parsed["v"], "dQw4w9WgXcQ")

    def test_render_widget_html_sandbox_and_size_budgets(self) -> None:
        sample = [
            {
                "id": 1,
                "yt_id": "dQw4w9WgXcQ",
                "title": "Классный выпуск про путешествия",
                "channel": "Travel Channel",
                "note": "Глянем в пятницу",
                "added_by_name": "Аня",
                "duration_sec": 1245,
                "liked_by_me": True,
                "is_match": True,
                "watched": False,
                "bg_color": "#283845",
                "thumb_b64": "B" * 550,
            }
        ]
        payload = build_card_payload(sample, 0, "all")
        html_doc = render_widget_html(payload)
        raw = html_doc.encode("utf-8")
        compressed = zlib.compress(raw, 9)

        self.assertLessEqual(len(raw), MAX_WIDGET_RAW_BYTES)
        self.assertLessEqual(len(compressed), MAX_WIDGET_ZLIB_BYTES)

        # Sandbox compliance checks: no <form>, <input>, fetch, XMLHttpRequest, or external img/script/link URLs
        lower = html_doc.lower()
        self.assertNotIn("<form", lower)
        self.assertNotIn("<input", lower)
        self.assertNotIn("fetch(", lower)
        self.assertNotIn("xmlhttprequest", lower)
        self.assertNotIn("@import", lower)

        # Only allowed external URL in widget template is inside TelegramWidget.openLink
        urls = re.findall(r"https?://[^\s'\"<>]+", html_doc)
        for u in urls:
            self.assertTrue(u.startswith("https://youtu.be/"), msg=f"Unexpected URL in widget: {u}")


if __name__ == "__main__":
    unittest.main()
