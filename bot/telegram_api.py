"""Minimal async Telegram Bot API client (with Bot API 10.4 widget support)."""

from __future__ import annotations

import json
from typing import Any

import httpx


class TelegramAPIError(Exception):
    """Raised when Telegram Bot API returns ok=False."""

    def __init__(self, method: str, error_code: int, description: str) -> None:
        self.method = method
        self.error_code = error_code
        self.description = description
        super().__init__(f"Telegram API {method} failed ({error_code}): {description}")


class TelegramAPI:
    """Thin async wrapper around Telegram Bot API HTTP endpoints."""

    def __init__(self, token: str, client: httpx.AsyncClient) -> None:
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.client = client

    async def call(self, method: str, payload: dict[str, Any] | None = None, timeout: float = 20.0) -> Any:
        clean_payload = {k: v for k, v in (payload or {}).items() if v is not None}
        resp = await self.client.post(f"{self.base_url}/{method}", json=clean_payload, timeout=timeout)
        try:
            data = resp.json()
        except Exception as exc:
            raise TelegramAPIError(method, resp.status_code, resp.text[:200]) from exc

        if not data.get("ok"):
            raise TelegramAPIError(
                method,
                int(data.get("error_code", resp.status_code)),
                str(data.get("description", "Unknown Telegram error")),
            )
        return data.get("result")

    async def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict[str, Any]]:
        res = await self.call(
            "getUpdates",
            {
                "offset": offset,
                "timeout": timeout,
                "allowed_updates": ["message", "callback_query", "widget_query"],
            },
            timeout=float(timeout + 10),
        )
        return list(res or [])

    async def set_my_commands(self, commands: list[dict[str, str]]) -> Any:
        return await self.call("setMyCommands", {"commands": commands})

    async def set_chat_menu_button(self, chat_id: int, text: str, webapp_url: str) -> Any:
        return await self.call(
            "setChatMenuButton",
            {
                "chat_id": chat_id,
                "menu_button": {
                    "type": "web_app",
                    "text": text,
                    "web_app": {"url": webapp_url},
                },
            },
        )

    async def send_message(
        self,
        chat_id: int,
        text: str,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_web_page_preview: bool = False,
    ) -> dict[str, Any]:
        return await self.call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
                "disable_web_page_preview": disable_web_page_preview,
            },
        )

    async def send_photo(
        self,
        chat_id: int,
        photo: str,
        caption: str,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sendPhoto",
            {
                "chat_id": chat_id,
                "photo": photo,
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            },
        )

    async def edit_message_media(
        self,
        chat_id: int,
        message_id: int,
        media: dict[str, Any],
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        return await self.call(
            "editMessageMedia",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "media": media,
                "reply_markup": reply_markup,
            },
        )

    async def edit_message_caption(
        self,
        chat_id: int,
        message_id: int,
        caption: str,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        return await self.call(
            "editMessageCaption",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            },
        )

    async def edit_message_reply_markup(
        self,
        chat_id: int,
        message_id: int,
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        return await self.call(
            "editMessageReplyMarkup",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": reply_markup,
            },
        )

    async def send_widget(
        self,
        chat_id: int,
        html_content: str,
        height: int = 440,
        allow_queries: bool = True,
        caption: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "sendWidget",
            {
                "chat_id": chat_id,
                "html": html_content,
                "height": height,
                "allow_queries": allow_queries,
                "caption": caption,
                "parse_mode": "HTML" if caption else None,
                "reply_markup": reply_markup,
            },
        )

    async def answer_widget_query(self, widget_query_id: str, data: str) -> Any:
        return await self.call(
            "answerWidgetQuery",
            {
                "widget_query_id": widget_query_id,
                "data": data,
            },
        )

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
        show_alert: bool = False,
    ) -> Any:
        return await self.call(
            "answerCallbackQuery",
            {
                "callback_query_id": callback_query_id,
                "text": text,
                "show_alert": show_alert,
            },
        )

    async def send_document(
        self,
        chat_id: int,
        filename: str,
        content: bytes,
        mime_type: str = "text/html",
        caption: str | None = None,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        form_data: dict[str, str] = {"chat_id": str(chat_id)}
        if caption:
            form_data["caption"] = caption
            form_data["parse_mode"] = parse_mode
        if reply_markup is not None:
            form_data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)

        resp = await self.client.post(
            f"{self.base_url}/sendDocument",
            data=form_data,
            files={"document": (filename, content, mime_type)},
            timeout=30.0,
        )
        try:
            data = resp.json()
        except Exception as exc:
            raise TelegramAPIError("sendDocument", resp.status_code, resp.text[:200]) from exc

        if not data.get("ok"):
            raise TelegramAPIError(
                "sendDocument",
                int(data.get("error_code", resp.status_code)),
                str(data.get("description", "Unknown Telegram error")),
            )
        return dict(data.get("result") or {})
