"""FilmBot main polling loop and Telegram handlers."""

from __future__ import annotations

import asyncio
import html
import logging
import random
import signal
import time
from collections.abc import Coroutine
from typing import Any

import httpx

from .config import Config, load_config
from .db import VALID_FILTERS, Database
from .sheets import SheetsSync
from .telegram_api import TelegramAPI, TelegramAPIError
from .webapp import WebAppServer
from .widget import (
    build_card_payload,
    build_grid_payload,
    render_grid_widget_html,
    render_standalone_grid_html,
    render_widget_html,
)
from .youtube import extract_youtube_id_and_note, fetch_youtube_metadata, format_duration

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("filmbot")

FILTER_LABELS = {
    "all": "Все",
    "match": "♥ Мэтчи",
    "short": "◷ <20м",
    "long": "◴ 20+м",
    "watched": "Архив",
}


class FilmBot:
    """Core bot application coordinating SQLite, YouTube metadata, and Telegram widgets."""

    def __init__(
        self,
        config: Config,
        db: Database,
        api: TelegramAPI,
        http: httpx.AsyncClient,
        sheets: SheetsSync | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.api = api
        self.http = http
        self.sheets = sheets if sheets is not None else SheetsSync(
            config.sheets_webhook_url,
            config.sheets_webhook_secret,
            http,
        )
        self._denied_logged: set[int] = set()
        self._cached_webapp_url: str | None = config.webapp_url or None
        self._webapp_url_checked_at: float = 0.0
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _spawn_bg_task(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def drain_bg_tasks(self, timeout: float = 5.0) -> None:
        if not self._bg_tasks:
            return
        _, pending = await asyncio.wait(list(self._bg_tasks), timeout=timeout)
        for task in pending:
            task.cancel()

    async def resolve_webapp_url(self) -> str | None:
        if self.config.webapp_url:
            self._cached_webapp_url = self.config.webapp_url
            return self._cached_webapp_url
        now = time.monotonic()
        if self._cached_webapp_url and (now - self._webapp_url_checked_at) < 60.0:
            return self._cached_webapp_url
        if not self.config.cloudflared_metrics_url:
            return None
        try:
            resp = await self.http.get(self.config.cloudflared_metrics_url, timeout=2.0)
            if resp.status_code == 200:
                data = resp.json()
                host = str(data.get("hostname") or "").strip().rstrip("/")
                if host:
                    if not host.startswith(("http://", "https://")):
                        host = f"https://{host}"
                    self._cached_webapp_url = host
                    self._webapp_url_checked_at = now
                    return host
        except Exception:
            pass
        self._webapp_url_checked_at = now
        return self._cached_webapp_url

    def _grid_button(self, text: str = "▦ Лента") -> dict[str, Any]:
        if self._cached_webapp_url:
            return {"text": text, "web_app": {"url": self._cached_webapp_url}}
        return {"text": text, "callback_data": "open_grid"}

    async def reset_menu_buttons(self) -> None:
        for uid in self.config.allowed_user_ids:
            try:
                await self.api.set_commands_menu_button(uid)
            except TelegramAPIError as exc:
                logger.info("Could not reset menu button for %s: %s", uid, exc.description)

    def _is_allowed(self, user: dict[str, Any] | None) -> int | None:
        if not user:
            return None
        uid = int(user.get("id", 0))
        if uid in self.config.allowed_user_ids:
            name = (
                user.get("first_name")
                or user.get("username")
                or str(uid)
            )
            self.db.upsert_user(uid, str(name))
            return uid
        if uid and uid not in self._denied_logged:
            self._denied_logged.add(uid)
            logger.warning("Blocked unauthorized Telegram user_id=%s", uid)
        return None

    def _allowed_count(self) -> int:
        return len(self.config.allowed_user_ids)

    def _partner_ids(self, actor_id: int) -> list[int]:
        return [uid for uid in self.config.allowed_user_ids if uid != actor_id]

    async def _notify_partners(self, actor_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        if self.config.notify_mode != "add":
            return
        for partner_id in self._partner_ids(actor_id):
            try:
                await self.api.send_message(
                    partner_id,
                    text,
                    reply_markup=reply_markup,
                    disable_web_page_preview=True,
                )
            except TelegramAPIError as exc:
                # Partner may not have started the bot yet
                logger.info("Could not notify partner %s: %s", partner_id, exc.description)

    def _format_video_caption(self, video: dict[str, Any], index: int | None = None, total: int | None = None) -> str:
        title = html.escape(video["title"])
        channel = html.escape(video["channel"])
        who = html.escape(video["added_by_name"])
        dur = format_duration(int(video.get("duration_sec", 0)))
        parts = []
        if index is not None and total:
            parts.append(f"<b>[{index + 1}/{total}]</b>")
        if video.get("is_match"):
            parts.append("<b>♥ Мэтч</b>")
        if video.get("watched"):
            parts.append("[Архив]")
        header = " ".join(parts)
        lines = [f"{header}\n<b>{title}</b>" if header else f"<b>{title}</b>"]
        meta = channel
        if dur:
            meta += f" · ◷ {dur}"
        meta += f" · от {who}"
        lines.append(meta)
        if video.get("note"):
            lines.append(f"↳ {html.escape(video['note'])}")
        return "\n".join(lines)

    def _fallback_keyboard(
        self,
        videos: list[dict[str, Any]],
        index: int,
        filter_key: str,
        confirm_delete: bool = False,
    ) -> dict[str, Any]:
        filter_buttons = [
            {
                "text": f"· {label}" if fk == filter_key else label,
                "callback_data": f"fb:g:{fk}:0",
            }
            for fk, label in FILTER_LABELS.items()
        ]
        row1 = filter_buttons[:3]
        row2 = filter_buttons[3:] + [self._grid_button()]
        if not videos:
            return {"inline_keyboard": [row1, row2]}

        safe_idx = index % len(videos)
        v = videos[safe_idx]
        like_label = "♥ Ждём" if v.get("liked_by_me") else "♡ Хочу"
        watch_label = "↺ Вернуть" if v.get("watched") else "✓ Глянули"
        delete_btn = (
            {"text": "× Точно?", "callback_data": f"fb:x:{v['id']}:{filter_key}:{safe_idx}"}
            if confirm_delete
            else {"text": "× Удалить", "callback_data": f"fb:xc:{v['id']}:{filter_key}:{safe_idx}"}
        )
        return {
            "inline_keyboard": [
                row1,
                row2,
                [
                    {"text": "◀", "callback_data": f"fb:g:{filter_key}:{safe_idx - 1}"},
                    {"text": like_label, "callback_data": f"fb:l:{v['id']}:{filter_key}:{safe_idx}"},
                    {"text": "▶ Смотреть", "url": v["url"]},
                    {"text": watch_label, "callback_data": f"fb:w:{v['id']}:{filter_key}:{safe_idx}"},
                    {"text": "▶", "callback_data": f"fb:g:{filter_key}:{safe_idx + 1}"},
                ],
                [
                    {"text": "⚄ Рулетка", "callback_data": f"fb:r:{filter_key}"},
                    delete_btn,
                ],
            ]
        }

    async def send_browser_view(self, chat_id: int, user_id: int, filter_key: str = "all") -> None:
        fkey = filter_key if filter_key in VALID_FILTERS else "all"
        videos = self.db.list_videos(
            fkey,
            user_id=user_id,
            total_allowed_count=self._allowed_count(),
            labels=self.config.user_labels,
        )
        payload = build_card_payload(videos, 0, fkey)
        widget_html = render_widget_html(payload)

        try:
            await self.api.send_widget(
                chat_id=chat_id,
                html_content=widget_html,
                height=440,
                allow_queries=True,
            )
            return
        except TelegramAPIError as exc:
            logger.warning("sendWidget unavailable (%s: %s), falling back to photo carousel", exc.error_code, exc.description)

        if not videos:
            await self.api.send_message(
                chat_id,
                "Список пока пуст. Пришли мне ссылку на YouTube!",
                reply_markup=self._fallback_keyboard(videos, 0, fkey),
            )
            return

        v = videos[0]
        thumb_url = f"https://i.ytimg.com/vi/{v['yt_id']}/hqdefault.jpg"
        caption = self._format_video_caption(v, 0, len(videos))
        kb = self._fallback_keyboard(videos, 0, fkey)
        try:
            await self.api.send_photo(chat_id, thumb_url, caption, reply_markup=kb)
        except TelegramAPIError:
            await self.api.send_message(chat_id, caption, reply_markup=kb)

    async def send_grid_view(self, chat_id: int, user_id: int, filter_key: str = "all") -> None:
        webapp_url = await self.resolve_webapp_url()
        if webapp_url:
            stats = self.db.get_stats(self._allowed_count())
            await self.api.send_message(
                chat_id,
                f"▦ <b>Лента</b> · в очереди: <b>{stats['unwatched']}</b> · мэтчей: <b>{stats['matches']}</b>",
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "▦ Открыть ленту", "web_app": {"url": webapp_url}},
                            {"text": "↗ HTML-файл", "callback_data": "open_html"},
                        ]
                    ]
                },
            )
            return

        fkey = filter_key if filter_key in VALID_FILTERS else "all"
        videos = self.db.list_videos(
            fkey,
            user_id=user_id,
            total_allowed_count=self._allowed_count(),
            labels=self.config.user_labels,
        )
        payload = build_grid_payload(videos, 0, fkey)
        grid_html = render_grid_widget_html(payload)

        try:
            await self.api.send_widget(
                chat_id=chat_id,
                html_content=grid_html,
                height=540,
                allow_queries=True,
            )
            return
        except TelegramAPIError as exc:
            logger.warning("sendWidget grid unavailable (%s: %s), falling back to HTML file", exc.error_code, exc.description)

        await self.send_html_grid_file(chat_id, user_id)

    async def send_html_grid_file(self, chat_id: int, user_id: int) -> None:
        videos = self.db.list_all_videos(
            user_id=user_id,
            total_allowed_count=self._allowed_count(),
            labels=self.config.user_labels,
        )
        stats = self.db.get_stats(self._allowed_count())
        html_doc = render_standalone_grid_html(videos, stats)
        caption = (
            f"▦ <b>Лента</b> · в очереди: <b>{stats['unwatched']}</b> · "
            f"мэтчей: <b>{stats['matches']}</b>"
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "▤ Листать", "callback_data": "open_list"},
                    {"text": "⚄ Что глянуть", "callback_data": "open_random"},
                ]
            ]
        }
        await self.api.send_document(
            chat_id=chat_id,
            filename="filmbot-feed.html",
            content=html_doc.encode("utf-8"),
            mime_type="text/html",
            caption=caption,
            reply_markup=kb,
        )

    async def send_start(self, chat_id: int, user_id: int) -> None:
        await self.resolve_webapp_url()
        name = html.escape(self.db.get_user_name(user_id, self.config.user_labels))
        text = (
            f"Привет, <b>{name}</b>\n\n"
            "Общий список YouTube-видео для просмотра вдвоём.\n\n"
            "<b>Как пользоваться:</b>\n"
            "• Отправь ссылку на YouTube (можно с комментарием, например: <i>«глянем за ужином»</i>).\n"
            "• <b>▤ Листать</b> — карточка по одному видео с превью, лайками и фильтрами.\n"
            "• <b>▦ Лента</b> — Mini App лента как на YouTube.\n"
            "• Когда видео лайкнули оба, появляется метка <b>♥ Мэтч</b>.\n\n"
            "<b>Команды:</b>\n"
            "/list — листать по одной карточке\n"
            "/feed — открыть Mini App ленту\n"
            "/html — скачать HTML-ленту\n"
            "/matches — только общие мэтчи\n"
            "/random [минуты] — рулетка (сначала мэтчи)\n"
            "/find &lt;текст&gt; — поиск по очереди\n"
            "/stats — статистика очереди"
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "▤ Листать", "callback_data": "open_list"},
                    self._grid_button(),
                ],
                [
                    {"text": "♥ Мэтчи", "callback_data": "open_matches"},
                    {"text": "⚄ Что глянуть", "callback_data": "open_random"},
                ],
                [
                    {"text": "≡ Статистика", "callback_data": "open_stats"},
                ],
            ]
        }
        await self.api.send_message(chat_id, text, reply_markup=kb)

    async def send_stats(self, chat_id: int) -> None:
        stats = self.db.get_stats(self._allowed_count())
        hours = stats["unwatched_sec"] // 3600
        mins = (stats["unwatched_sec"] % 3600) // 60
        dur_text = f"{hours} ч {mins} мин" if hours else f"{mins} мин"
        text = (
            "≡ <b>Статистика очереди</b>\n\n"
            f"• В очереди: <b>{stats['unwatched']}</b>\n"
            f"• Общих мэтчей: <b>{stats['matches']}</b>\n"
            f"• Архив: <b>{stats['watched']}</b>\n"
            f"• Примерное время: <b>{dur_text}</b>"
        )
        await self.api.send_message(chat_id, text)

    async def send_random_pick(self, chat_id: int, user_id: int, max_minutes: int | None = None) -> None:
        pick = self.db.pick_random(
            max_minutes=max_minutes,
            total_allowed_count=self._allowed_count(),
            viewer_id=user_id,
            labels=self.config.user_labels,
        )
        if not pick:
            await self.api.send_message(chat_id, "Подходящих непросмотренных видео не найдено.")
            return

        caption = "⚄ <b>Выбор рулетки</b>\n\n" + self._format_video_caption(pick)
        kb = {
            "inline_keyboard": [
                [
                    {"text": "▶ Смотреть", "url": pick["url"]},
                    {"text": "▤ Листать", "callback_data": "open_list"},
                ]
            ]
        }
        thumb_url = f"https://i.ytimg.com/vi/{pick['yt_id']}/hqdefault.jpg"
        try:
            await self.api.send_photo(chat_id, thumb_url, caption, reply_markup=kb)
        except TelegramAPIError:
            await self.api.send_message(chat_id, caption, reply_markup=kb)

    async def handle_youtube_link(self, chat_id: int, user_id: int, yt_id: str, note: str) -> None:
        meta = await fetch_youtube_metadata(yt_id, self.http)
        video, is_new = self.db.add_video(
            yt_id=meta["yt_id"],
            url=meta["url"],
            title=meta["title"],
            channel=meta["channel"],
            duration_sec=meta["duration_sec"],
            note=note,
            thumb_b64=meta["thumb_b64"],
            bg_color=meta["bg_color"],
            added_by=user_id,
            auto_like_author=True,
            total_allowed_count=self._allowed_count(),
            labels=self.config.user_labels,
        )
        dur = format_duration(int(video.get("duration_sec", 0)))
        dur_str = f" · ◷ {dur}" if dur else ""
        title_esc = html.escape(video["title"])
        chan_esc = html.escape(video["channel"])

        if video.get("restored"):
            reply = f"↺ <b>Возвращено из архива:</b> {title_esc}\n{chan_esc}{dur_str}"
            if video.get("note"):
                reply += f"\n↳ {html.escape(video['note'])}"
        elif is_new:
            reply = f"✓ <b>Добавлено:</b> {title_esc}\n{chan_esc}{dur_str}"
            if video.get("note"):
                reply += f"\n↳ {html.escape(video['note'])}"
        else:
            reply = f"• <b>Уже в очереди:</b> {title_esc}\n{chan_esc}{dur_str}"

        await self.resolve_webapp_url()
        kb = {
            "inline_keyboard": [
                [
                    {"text": "▤ Листать", "callback_data": "open_list"},
                    self._grid_button(),
                ],
                [
                    {"text": "▶ Смотреть", "url": video["url"]},
                ],
            ]
        }
        await self.api.send_message(chat_id, reply, reply_markup=kb, disable_web_page_preview=True)

        if is_new:
            if not video.get("restored") and self.sheets.enabled:
                self._spawn_bg_task(self.sheets.append_video(video))

            who = html.escape(self.db.get_user_name(user_id, self.config.user_labels))
            p_text = f"+ <b>{who}</b> добавил(а) видео:\n<b>{title_esc}</b>\n{chan_esc}{dur_str}"
            if video.get("note"):
                p_text += f"\n↳ {html.escape(video['note'])}"
            p_kb = {
                "inline_keyboard": [
                    [
                        {"text": "♥ Тоже хочу", "callback_data": f"ql:{video['id']}"},
                        self._grid_button(),
                    ]
                ]
            }
            await self._notify_partners(user_id, p_text, reply_markup=p_kb)

    async def handle_message(self, msg: dict[str, Any]) -> None:
        user_id = self._is_allowed(msg.get("from"))
        if user_id is None:
            return
        chat_id = int(msg["chat"]["id"])
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not text:
            return

        if text.startswith("/start") or text.startswith("/help"):
            await self.send_start(chat_id, user_id)
            return
        if text.startswith("/list"):
            await self.send_browser_view(chat_id, user_id, "all")
            return
        if text.startswith("/feed") or text.startswith("/grid"):
            await self.send_grid_view(chat_id, user_id, "all")
            return
        if text.startswith("/html"):
            await self.send_html_grid_file(chat_id, user_id)
            return
        if text.startswith("/matches"):
            await self.send_browser_view(chat_id, user_id, "match")
            return
        if text.startswith("/stats"):
            await self.send_stats(chat_id)
            return
        if text.startswith("/random"):
            parts = text.split(maxsplit=1)
            max_min: int | None = None
            if len(parts) == 2 and parts[1].strip().isdigit():
                max_min = int(parts[1].strip())
            await self.send_random_pick(chat_id, user_id, max_minutes=max_min)
            return
        if text.startswith("/find"):
            parts = text.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                await self.api.send_message(chat_id, "Использование: <code>/find ключевое слово</code>")
                return
            results = self.db.search_videos(
                parts[1],
                viewer_id=user_id,
                total_allowed_count=self._allowed_count(),
                labels=self.config.user_labels,
            )
            if not results:
                await self.api.send_message(chat_id, "⌕ Ничего не найдено.")
                return
            lines = ["⌕ <b>Результаты поиска:</b>\n"]
            for v in results[:10]:
                mark = "✓" if v["watched"] else ("♥" if v["is_match"] else "·")
                dur = format_duration(v["duration_sec"])
                dur_part = f" ({dur})" if dur else ""
                lines.append(
                    f"{mark} <a href=\"{html.escape(v['url'])}\">{html.escape(v['title'])}</a>{dur_part}"
                )
            await self.api.send_message(chat_id, "\n".join(lines), disable_web_page_preview=True)
            return

        yt_id, note = extract_youtube_id_and_note(text)
        if yt_id:
            await self.handle_youtube_link(chat_id, user_id, yt_id, note)
            return

        await self.api.send_message(
            chat_id,
            "Пришли ссылку на YouTube, чтобы добавить видео, или открой /list или /feed.",
        )

    async def _apply_card_action(
        self,
        action_str: str,
        user_id: int,
    ) -> tuple[list[dict[str, Any]], int, str]:
        """Process compact g/l/w/r/x action string and return (videos, index, filter_key)."""
        parts = action_str.split(":")
        op = parts[0] if parts else "g"
        filter_key = "all"
        idx = 0

        if op == "g":
            filter_key = parts[1] if len(parts) > 1 and parts[1] in VALID_FILTERS else "all"
            idx = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
        elif op == "l" and len(parts) >= 4:
            vid = int(parts[1])
            filter_key = parts[2] if parts[2] in VALID_FILTERS else "all"
            idx = int(parts[3]) if parts[3].lstrip("-").isdigit() else 0
            self.db.toggle_like(vid, user_id)
        elif op == "w" and len(parts) >= 4:
            vid = int(parts[1])
            filter_key = parts[2] if parts[2] in VALID_FILTERS else "all"
            idx = int(parts[3]) if parts[3].lstrip("-").isdigit() else 0
            self.db.toggle_watched(vid)
        elif op == "x" and len(parts) >= 4:
            vid = int(parts[1])
            filter_key = parts[2] if parts[2] in VALID_FILTERS else "all"
            idx = int(parts[3]) if parts[3].lstrip("-").isdigit() else 0
            self.db.delete_video(vid)
        elif op == "r":
            filter_key = parts[1] if len(parts) > 1 and parts[1] in VALID_FILTERS else "all"

        videos = self.db.list_videos(
            filter_key,
            user_id=user_id,
            total_allowed_count=self._allowed_count(),
            labels=self.config.user_labels,
        )
        if op == "r" and videos:
            match_indices = [i for i, v in enumerate(videos) if v["is_match"]]
            pool = match_indices if match_indices else list(range(len(videos)))
            idx = random.choice(pool)
        elif videos:
            idx = idx % len(videos)
        else:
            idx = 0

        return videos, idx, filter_key

    async def handle_widget_query(self, query: dict[str, Any]) -> None:
        user_id = self._is_allowed(query.get("from"))
        if user_id is None:
            return
        qid = str(query["id"])
        cmd = str(query.get("data") or "g:all:0").strip()
        try:
            if cmd.startswith("G:"):
                parts = cmd.split(":")
                fkey = parts[1] if len(parts) > 1 and parts[1] in VALID_FILTERS else "all"
                page = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
                videos = self.db.list_videos(
                    fkey,
                    user_id=user_id,
                    total_allowed_count=self._allowed_count(),
                    labels=self.config.user_labels,
                )
                payload = build_grid_payload(videos, page, fkey)
            else:
                videos, idx, fkey = await self._apply_card_action(cmd, user_id)
                payload = build_card_payload(videos, idx, fkey)
        except Exception as exc:
            logger.exception("Error handling widget_query %r: %s", cmd, exc)
            payload = '{"f":"all","p":0,"tp":1,"n":0,"it":[]}' if cmd.startswith("G:") else '{"f":"all","i":0,"n":0}'
        await self.api.answer_widget_query(qid, payload)

    async def handle_callback_query(self, cb: dict[str, Any]) -> None:
        user_id = self._is_allowed(cb.get("from"))
        cb_id = str(cb["id"])
        if user_id is None:
            return

        data = str(cb.get("data") or "")
        msg = cb.get("message") or {}
        chat_id = int(msg.get("chat", {}).get("id", user_id))
        message_id = int(msg.get("message_id", 0))

        if data == "open_list":
            await self.api.answer_callback_query(cb_id)
            await self.send_browser_view(chat_id, user_id, "all")
            return
        if data == "open_grid":
            await self.api.answer_callback_query(cb_id)
            await self.send_grid_view(chat_id, user_id, "all")
            return
        if data == "open_html":
            await self.api.answer_callback_query(cb_id)
            await self.send_html_grid_file(chat_id, user_id)
            return
        if data == "open_matches":
            await self.api.answer_callback_query(cb_id)
            await self.send_browser_view(chat_id, user_id, "match")
            return
        if data == "open_random":
            await self.api.answer_callback_query(cb_id)
            await self.send_random_pick(chat_id, user_id)
            return
        if data == "open_stats":
            await self.api.answer_callback_query(cb_id)
            await self.send_stats(chat_id)
            return

        if data.startswith("ql:"):
            vid = int(data.split(":", 1)[1])
            liked_now, total_likes = self.db.toggle_like(vid, user_id)
            is_match = total_likes >= min(2, max(1, self._allowed_count()))
            toast = "♥ Мэтч! Оба хотите посмотреть" if (liked_now and is_match) else ("♥ Лайк поставлен" if liked_now else "Лайк убран")
            await self.api.answer_callback_query(cb_id, toast)
            if message_id:
                try:
                    btn_text = "♥ В мэтчах" if liked_now else "♥ Тоже хочу"
                    await self.api.edit_message_reply_markup(
                        chat_id,
                        message_id,
                        reply_markup={
                            "inline_keyboard": [
                                [
                                    {"text": btn_text, "callback_data": f"ql:{vid}"},
                                    self._grid_button(),
                                ]
                            ]
                        },
                    )
                except TelegramAPIError:
                    pass
            return

        if data.startswith("fb:xc:"):
            parts = data[6:].split(":")
            fkey = parts[1] if len(parts) > 1 and parts[1] in VALID_FILTERS else "all"
            idx = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
            videos = self.db.list_videos(
                fkey,
                user_id=user_id,
                total_allowed_count=self._allowed_count(),
                labels=self.config.user_labels,
            )
            await self.api.answer_callback_query(cb_id, "Нажмите ещё раз для удаления")
            if message_id and videos:
                try:
                    await self.api.edit_message_reply_markup(
                        chat_id,
                        message_id,
                        reply_markup=self._fallback_keyboard(videos, idx, fkey, confirm_delete=True),
                    )
                except TelegramAPIError:
                    pass
            return

        if data.startswith("fb:"):
            action_str = data[3:]
            videos, idx, fkey = await self._apply_card_action(action_str, user_id)
            await self.api.answer_callback_query(cb_id)
            if not message_id:
                return
            kb = self._fallback_keyboard(videos, idx, fkey)
            if not videos:
                try:
                    await self.api.edit_message_caption(chat_id, message_id, "В этом разделе пока пусто.", reply_markup=kb)
                except TelegramAPIError:
                    await self.api.send_message(chat_id, "В этом разделе пока пусто.", reply_markup=kb)
                return
            v = videos[idx]
            caption = self._format_video_caption(v, idx, len(videos))
            thumb_url = f"https://i.ytimg.com/vi/{v['yt_id']}/hqdefault.jpg"
            try:
                await self.api.edit_message_media(
                    chat_id,
                    message_id,
                    media={"type": "photo", "media": thumb_url, "caption": caption, "parse_mode": "HTML"},
                    reply_markup=kb,
                )
            except TelegramAPIError:
                try:
                    await self.api.edit_message_caption(chat_id, message_id, caption, reply_markup=kb)
                except TelegramAPIError:
                    pass
            return

        await self.api.answer_callback_query(cb_id)

    async def process_update(self, upd: dict[str, Any]) -> None:
        if "widget_query" in upd:
            await self.handle_widget_query(upd["widget_query"])
        elif "callback_query" in upd:
            await self.handle_callback_query(upd["callback_query"])
        elif "message" in upd:
            await self.handle_message(upd["message"])


async def run_bot() -> None:
    config = load_config()
    db = Database(config.db_path)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    async with httpx.AsyncClient() as client:
        api = TelegramAPI(config.bot_token, client)
        bot = FilmBot(config, db, api, client)
        webapp = WebAppServer(
            db=db,
            bot_token=config.bot_token,
            allowed_user_ids=config.allowed_user_ids,
            user_labels=config.user_labels,
            port=config.webapp_port,
        )
        await webapp.start()

        await bot.reset_menu_buttons()

        async def _warm_webapp_url() -> None:
            for _ in range(10):
                if stop_event.is_set():
                    return
                url = await bot.resolve_webapp_url()
                if url:
                    logger.info("Mini App ready at %s", url)
                    return
                await asyncio.sleep(3)

        menu_task = asyncio.create_task(_warm_webapp_url())

        try:
            await api.set_my_commands(
                [
                    {"command": "list", "description": "Листать по одной карточке"},
                    {"command": "feed", "description": "Лента видео (Mini App)"},
                    {"command": "html", "description": "Скачать HTML-ленту"},
                    {"command": "matches", "description": "Показать общие мэтчи"},
                    {"command": "random", "description": "Случайное видео (можно: /random 20)"},
                    {"command": "find", "description": "Поиск по списку"},
                    {"command": "stats", "description": "Статистика очереди"},
                ]
            )
        except TelegramAPIError as exc:
            logger.warning("Failed to set bot commands: %s", exc.description)

        logger.info("FilmBot started. Allowed user IDs: %s", sorted(config.allowed_user_ids))
        offset: int | None = None

        try:
            while not stop_event.is_set():
                try:
                    updates = await api.get_updates(offset=offset, timeout=30)
                    for upd in updates:
                        offset = int(upd["update_id"]) + 1
                        await bot.process_update(upd)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.exception("Polling error: %s", exc)
                    await asyncio.sleep(3)
        finally:
            menu_task.cancel()
            await bot.drain_bg_tasks()
            await webapp.stop()

    db.close()
    logger.info("FilmBot stopped.")


def main() -> None:
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
