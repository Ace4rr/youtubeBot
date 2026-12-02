"""Unit tests for FilmBot core modules, grid views, and widget-sandbox byte budgets."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import subprocess
import time
import unittest
import urllib.parse
import zlib
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

from bot.config import Config, load_config, parse_allowed_user_ids, parse_user_labels
from bot.db import Database
from bot.main import FILTER_LABELS, FilmBot
from bot.sheets import DEFAULT_STATUS, SheetsSync, build_video_payload
from bot.webapp import WebAppServer, render_miniapp_html, verify_telegram_init_data
from bot.widget import (
    MAX_QUERY_ANSWER_BYTES,
    MAX_WIDGET_RAW_BYTES,
    MAX_WIDGET_ZLIB_BYTES,
    build_card_payload,
    build_grid_payload,
    render_grid_widget_html,
    render_standalone_grid_html,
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

    def test_notify_mode_defaults_to_none_and_accepts_add(self) -> None:
        with patch.dict(os.environ, {"BOT_TOKEN": "tok", "ALLOWED_USER_IDS": "123"}, clear=True):
            self.assertEqual(load_config().notify_mode, "none")
        with patch.dict(os.environ, {"BOT_TOKEN": "tok", "ALLOWED_USER_IDS": "123", "NOTIFY_MODE": "add"}, clear=True):
            self.assertEqual(load_config().notify_mode, "add")

    def test_sheets_config_defaults_and_parses(self) -> None:
        with patch.dict(os.environ, {"BOT_TOKEN": "tok", "ALLOWED_USER_IDS": "123"}, clear=True):
            cfg = load_config()
            self.assertEqual(cfg.sheets_webhook_url, "")
            self.assertEqual(cfg.sheets_webhook_secret, "")
        with patch.dict(
            os.environ,
            {
                "BOT_TOKEN": "tok",
                "ALLOWED_USER_IDS": "123",
                "SHEETS_WEBHOOK_URL": "  https://script.google.com/macros/s/test/exec  ",
                "SHEETS_WEBHOOK_SECRET": "  my-secret  ",
            },
            clear=True,
        ):
            cfg = load_config()
            self.assertEqual(cfg.sheets_webhook_url, "https://script.google.com/macros/s/test/exec")
            self.assertEqual(cfg.sheets_webhook_secret, "my-secret")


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
        for x in range(0, 320, 4):
            for y in range(0, 180, 4):
                img.putpixel((x, y), ((x * 7) % 255, (y * 13) % 255, ((x + y) * 3) % 255))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)

        b64, bg_color = make_micro_thumb(buf.getvalue())
        self.assertTrue(b64)
        self.assertLessEqual(len(b64), 600)
        self.assertRegex(bg_color, r"^#[0-9a-f]{6}$")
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

        liked_now, total_likes = self.db.toggle_like(v1["id"], 2)
        self.assertTrue(liked_now)
        self.assertEqual(total_likes, 2)

        all_list = self.db.list_videos("all", user_id=1, total_allowed_count=2)
        self.assertEqual(len(all_list), 2)
        self.assertEqual(all_list[0]["id"], v1["id"])
        self.assertTrue(all_list[0]["is_match"])

        self.assertEqual(len(self.db.list_videos("match", user_id=1, total_allowed_count=2)), 1)
        self.assertEqual(len(self.db.list_videos("short", user_id=1, total_allowed_count=2)), 1)
        self.assertEqual(len(self.db.list_videos("long", user_id=1, total_allowed_count=2)), 1)

        for _ in range(5):
            picked = self.db.pick_random(total_allowed_count=2)
            self.assertIsNotNone(picked)
            assert picked is not None
            self.assertEqual(picked["id"], v1["id"])

        found = self.db.search_videos("космос")
        self.assertEqual([v["id"] for v in found], [v2["id"]])

        self.assertTrue(self.db.toggle_watched(v1["id"]))
        self.assertEqual(len(self.db.list_videos("watched", user_id=1, total_allowed_count=2)), 1)
        self.assertEqual(len(self.db.list_videos("all", user_id=1, total_allowed_count=2)), 1)

        # list_all_videos puts unwatched before watched archive
        combined = self.db.list_all_videos(user_id=1, total_allowed_count=2)
        self.assertEqual([v["id"] for v in combined], [v2["id"], v1["id"]])

        stats = self.db.get_stats(total_allowed_count=2)
        self.assertEqual(stats["unwatched"], 1)
        self.assertEqual(stats["watched"], 1)
        self.assertEqual(stats["matches"], 0)

        self.assertTrue(self.db.delete_video(v2["id"]))
        self.assertEqual(len(self.db.list_videos("all", user_id=1, total_allowed_count=2)), 0)

        # Re-adding an archived video restores it back into the active feed
        restored, is_new_restored = self.db.add_video(
            yt_id="vid00000001",
            url="https://youtu.be/vid00000001",
            title="Короткое видео",
            channel="Канал А",
            duration_sec=600,
            note="пересмотреть",
            thumb_b64="",
            bg_color="#112233",
            added_by=2,
        )
        self.assertTrue(is_new_restored)
        self.assertTrue(restored.get("restored"))
        self.assertFalse(restored["watched"])
        self.assertEqual(restored["note"], "пересмотреть")
        self.assertEqual(restored["like_count"], 1)
        self.assertEqual(restored["added_by"], 2)
        self.assertEqual(len(self.db.list_videos("watched", user_id=2, total_allowed_count=2)), 0)
        self.assertEqual(len(self.db.list_videos("all", user_id=2, total_allowed_count=2)), 1)


class WidgetTests(unittest.TestCase):
    def _sample_videos(self, count: int = 8) -> list[dict]:
        return [
            {
                "id": i + 1,
                "yt_id": f"vid0000000{i}",
                "title": f"Очень длинное русское название ролика номер {i + 1} про технологии",
                "channel": f"Русский Канал {i + 1}",
                "note": "Заметка </script> с тегом",
                "added_by_name": "Аня",
                "duration_sec": 320 + i * 250,
                "liked_by_me": i % 2 == 0,
                "is_match": i % 2 == 0,
                "watched": i == count - 1,
                "bg_color": "#283845",
                "thumb_b64": "B" * 550 if i == 0 else "",
            }
            for i in range(count)
        ]

    def _assert_sandbox_compliant(self, html_doc: str) -> None:
        raw = html_doc.encode("utf-8")
        compressed = zlib.compress(raw, 9)
        self.assertLessEqual(len(raw), MAX_WIDGET_RAW_BYTES)
        self.assertLessEqual(len(compressed), MAX_WIDGET_ZLIB_BYTES)

        lower = html_doc.lower()
        self.assertNotIn("<form", lower)
        self.assertNotIn("<input", lower)
        self.assertNotIn("fetch(", lower)
        self.assertNotIn("xmlhttprequest", lower)
        self.assertNotIn("@import", lower)
        self.assertIn("#24273a", lower)
        self.assertIn("архив", lower)
        self.assertNotIn("клик по", lower)
        self.assertNotIn("✅", html_doc)

        urls = re.findall(r"https?://[^\s'\"<>]+", html_doc)
        for u in urls:
            self.assertTrue(u.startswith("https://youtu.be/"), msg=f"Unexpected URL in widget: {u}")
        self._assert_valid_js(html_doc)

    def _assert_valid_js(self, html_doc: str) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            return
        match = re.search(r"<script>(.*)</script>", html_doc, re.S)
        self.assertIsNotNone(match)
        assert match is not None
        res = subprocess.run(
            [node_bin, "--check"],
            input=match.group(1),
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_filter_labels_clean_archive(self) -> None:
        self.assertEqual(FILTER_LABELS["watched"], "Архив")
        for label in FILTER_LABELS.values():
            self.assertNotIn("✅", label)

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
        sample = self._sample_videos(1)
        payload = build_card_payload(sample, 0, "all")
        html_doc = render_widget_html(payload)
        self._assert_sandbox_compliant(html_doc)

    def test_build_grid_payload_pagination_and_1024_budget(self) -> None:
        videos = self._sample_videos(8)
        p0 = build_grid_payload(videos, 0, "all")
        p1 = build_grid_payload(videos, 1, "all")
        self.assertLessEqual(len(p0.encode("utf-8")), MAX_QUERY_ANSWER_BYTES)
        self.assertLessEqual(len(p1.encode("utf-8")), MAX_QUERY_ANSWER_BYTES)
        d0 = json.loads(p0)
        d1 = json.loads(p1)
        self.assertEqual(d0["tp"], 2)
        self.assertEqual(len(d0["it"]), 6)
        self.assertEqual(len(d1["it"]), 2)

    def test_render_grid_widget_html_sandbox_and_size_budgets(self) -> None:
        videos = self._sample_videos(8)
        payload = build_grid_payload(videos, 0, "all")
        html_doc = render_grid_widget_html(payload)
        self._assert_sandbox_compliant(html_doc)

    def test_render_standalone_grid_html_antigravity_and_xss_safe(self) -> None:
        videos = self._sample_videos(4)
        stats = {"unwatched": 3, "unwatched_sec": 2400, "watched": 1, "matches": 2}
        html_doc = render_standalone_grid_html(videos, stats)
        self.assertIn("<h1>FilmBot</h1>", html_doc)
        self.assertNotIn("· Сетка", html_doc)
        self.assertIn("#24273a", html_doc)
        self.assertIn("#333446", html_doc)
        self.assertIn('<a class="card" href="https://youtu.be/vid00000000"', html_doc)
        self.assertIn("Архив", html_doc)
        self.assertNotIn("клик по", html_doc.lower())
        self.assertNotIn("✅", html_doc)
        # Ensure raw </script> in video note was escaped as <\/script>
        self.assertNotIn("Заметка </script>", html_doc)
        self.assertIn(r"Заметка <\/script>", html_doc)
        self._assert_valid_js(html_doc)


def _sign_init_data(bot_token: str, user_id: int, auth_date: int | None = None, first_name: str = "Аня") -> str:
    ts = int(time.time()) if auth_date is None else auth_date
    fields = {
        "auth_date": str(ts),
        "query_id": "AAEAAAE",
        "user": json.dumps({"id": user_id, "first_name": first_name}, ensure_ascii=False, separators=(",", ":")),
    }
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    fields["hash"] = sig
    return urllib.parse.urlencode(fields)


class WebAppTests(unittest.IsolatedAsyncioTestCase):
    def test_verify_telegram_init_data(self) -> None:
        token = "123456:TEST_TOKEN"
        allowed = frozenset({101, 202})

        valid = _sign_init_data(token, 101)
        user = verify_telegram_init_data(valid, token, allowed)
        self.assertIsNotNone(user)
        assert user is not None
        self.assertEqual(user["id"], 101)

        # Tampered signature rejected
        self.assertIsNone(verify_telegram_init_data(valid + "0", token, allowed))

        # Expired auth_date rejected
        expired = _sign_init_data(token, 101, auth_date=int(time.time()) - 200000)
        self.assertIsNone(verify_telegram_init_data(expired, token, allowed))

        # Valid signature for non-allowed user rejected
        stranger = _sign_init_data(token, 999)
        self.assertIsNone(verify_telegram_init_data(stranger, token, allowed))

    def test_render_miniapp_html_design_and_js(self) -> None:
        doc = render_miniapp_html()
        self.assertIn("<h1>FilmBot</h1>", doc)
        self.assertNotIn("· Сетка", doc)
        self.assertIn("https://telegram.org/js/telegram-web-app.js", doc)
        self.assertIn("#24273a", doc)
        self.assertIn("#333446", doc)
        self.assertIn("Архив", doc)
        self.assertNotIn("клик по", doc.lower())
        self.assertNotIn("✅", doc)
        node_bin = shutil.which("node")
        if node_bin:
            matches = re.findall(r"<script>(.*?)</script>", doc, re.S)
            self.assertEqual(len(matches), 1)
            res = subprocess.run([node_bin, "--check"], input=matches[0], text=True, encoding="utf-8", capture_output=True)
            self.assertEqual(res.returncode, 0, msg=res.stderr)

    async def test_webapp_server_auth_and_actions(self) -> None:
        token = "123456:TEST_TOKEN"
        allowed = frozenset({101, 202})
        db = Database(":memory:")
        db.add_video(
            yt_id="dQw4w9WgXcQ",
            url="https://youtu.be/dQw4w9WgXcQ",
            title="Тестовое видео",
            channel="Канал",
            duration_sec=180,
            note="проверка",
            thumb_b64="",
            bg_color="#333446",
            added_by=101,
        )
        srv = WebAppServer(
            db=db,
            bot_token=token,
            allowed_user_ids=allowed,
            user_labels={101: "Аня", 202: "Макс"},
            host="127.0.0.1",
            port=0,
        )
        await srv.start()
        try:
            base = f"http://127.0.0.1:{srv.bound_port}"
            async with httpx.AsyncClient() as client:
                r_html = await client.get(f"{base}/")
                self.assertEqual(r_html.status_code, 200)
                self.assertIn("text/html", r_html.headers["content-type"])
                self.assertNotIn("Тестовое видео", r_html.text)

                r_unauth = await client.get(f"{base}/api/videos")
                self.assertEqual(r_unauth.status_code, 403)

                init_202 = _sign_init_data(token, 202, first_name="Макс")
                r_ok = await client.get(f"{base}/api/videos", headers={"X-Telegram-Init-Data": init_202})
                self.assertEqual(r_ok.status_code, 200)
                data = r_ok.json()
                self.assertEqual(len(data["videos"]), 1)
                self.assertFalse(data["videos"][0]["m"])

                vid_id = data["videos"][0]["id"]
                r_like = await client.post(
                    f"{base}/api/action",
                    headers={"X-Telegram-Init-Data": init_202},
                    json={"op": "like", "id": vid_id},
                )
                self.assertEqual(r_like.status_code, 200)
                liked_data = r_like.json()
                self.assertTrue(liked_data["videos"][0]["m"])
        finally:
            await srv.stop()
            db.close()


class SheetsSyncTests(unittest.IsolatedAsyncioTestCase):
    def test_build_video_payload(self) -> None:
        payload = build_video_payload(
            {
                "yt_id": "dQw4w9WgXcQ",
                "url": "https://youtu.be/dQw4w9WgXcQ",
                "title": "Test Title",
                "note": "за ужином",
            },
            secret="sec123",
            added_date="2026-12-03",
        )
        self.assertEqual(
            payload,
            {
                "secret": "sec123",
                "yt_id": "dQw4w9WgXcQ",
                "title": "Test Title",
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "status": DEFAULT_STATUS,
                "date": "2026-12-03",
                "note": "за ужином",
            },
        )
        auto_date_payload = build_video_payload({"yt_id": "dQw4w9WgXcQ", "title": "X"}, secret="s")
        self.assertRegex(auto_date_payload["date"], r"^\d{4}-\d{2}-\d{2}$")

    async def test_disabled_sheets_sync_makes_no_requests(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={"ok": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sync = SheetsSync("", "sec", client)
            self.assertFalse(sync.enabled)
            ok = await sync.append_video({"yt_id": "dQw4w9WgXcQ", "title": "Test"})
            self.assertFalse(ok)
            self.assertEqual(calls, 0)

    async def test_append_video_follows_apps_script_redirect_and_handles_statuses(self) -> None:
        captured_bodies: list[dict[str, object]] = []
        responses = [
            {"ok": True, "status": "added", "row": 15},
            {"ok": True, "status": "duplicate", "row": 9},
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/macros/s/test/exec" and request.method == "POST":
                captured_bodies.append(json.loads(request.content.decode("utf-8")))
                return httpx.Response(
                    302,
                    headers={"Location": "https://script.googleusercontent.com/macros/echo?user_content_key=abc"},
                )
            if request.url.host == "script.googleusercontent.com" and request.method == "GET":
                return httpx.Response(200, json=responses.pop(0))
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            sync = SheetsSync("https://script.google.com/macros/s/test/exec", "sec123", client)
            self.assertTrue(sync.enabled)
            self.assertTrue(
                await sync.append_video(
                    {"yt_id": "dQw4w9WgXcQ", "title": "Video 1", "note": "note 1"}
                )
            )
            self.assertTrue(
                await sync.append_video(
                    {"yt_id": "dQw4w9WgXcQ", "title": "Video 1", "note": ""}
                )
            )

        self.assertEqual(len(captured_bodies), 2)
        self.assertEqual(captured_bodies[0]["secret"], "sec123")
        self.assertEqual(captured_bodies[0]["url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(captured_bodies[0]["status"], "К просмотру")
        self.assertEqual(captured_bodies[0]["note"], "note 1")

    async def test_append_video_handles_errors_gracefully(self) -> None:
        async def run_with_handler(handler):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                sync = SheetsSync("https://script.google.com/macros/s/test/exec", "sec123", client)
                return await sync.append_video({"yt_id": "dQw4w9WgXcQ", "title": "Test"})

        self.assertFalse(await run_with_handler(lambda req: httpx.Response(200, json={"ok": False, "error": "unauthorized"})))
        self.assertFalse(await run_with_handler(lambda req: httpx.Response(200, text="<html>Sign in</html>")))

        def raise_connect_error(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("network down", request=req)

        self.assertFalse(await run_with_handler(raise_connect_error))

    async def test_handle_youtube_link_syncs_only_brand_new_videos(self) -> None:
        db = Database(":memory:")
        cfg = Config(
            bot_token="123:ABC",
            allowed_user_ids=frozenset({101}),
            user_labels={101: "Федя"},
            notify_mode="none",
            db_path=db.db_path,
            sheets_webhook_url="https://script.google.com/macros/s/test/exec",
            sheets_webhook_secret="sec123",
        )

        class DummyAPI:
            def __init__(self) -> None:
                self.send_message = AsyncMock(return_value={})

        synced_yt_ids: list[str] = []

        class StubSheets:
            enabled = True

            async def append_video(self, video: dict[str, object]) -> bool:
                synced_yt_ids.append(str(video["yt_id"]))
                return True

        async with httpx.AsyncClient() as client:
            bot = FilmBot(cfg, db, DummyAPI(), client, sheets=StubSheets())  # type: ignore[arg-type]
            meta = {
                "yt_id": "dQw4w9WgXcQ",
                "url": "https://youtu.be/dQw4w9WgXcQ",
                "title": "Test Video",
                "channel": "Test Channel",
                "duration_sec": 120,
                "thumb_b64": "",
                "bg_color": "#1e293b",
            }
            with patch("bot.main.fetch_youtube_metadata", AsyncMock(return_value=meta)):
                # 1. Brand-new video -> should sync
                await bot.handle_youtube_link(101, 101, "dQw4w9WgXcQ", "посмотреть")
                await bot.drain_bg_tasks()
                self.assertEqual(synced_yt_ids, ["dQw4w9WgXcQ"])

                # 2. Duplicate video -> should NOT sync again
                await bot.handle_youtube_link(101, 101, "dQw4w9WgXcQ", "")
                await bot.drain_bg_tasks()
                self.assertEqual(synced_yt_ids, ["dQw4w9WgXcQ"])

                # 3. Archive video and restore by re-sending link -> should NOT sync again
                videos = db.list_videos("all", user_id=101, total_allowed_count=1)
                db.toggle_watched(videos[0]["id"])
                await bot.handle_youtube_link(101, 101, "dQw4w9WgXcQ", "")
                await bot.drain_bg_tasks()
                self.assertEqual(synced_yt_ids, ["dQw4w9WgXcQ"])

        db.close()


if __name__ == "__main__":
    unittest.main()
