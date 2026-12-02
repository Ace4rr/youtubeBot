"""One-way sync of newly added videos to Google Sheets via Apps Script Web App."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import httpx

logger = logging.getLogger("filmbot.sheets")

DEFAULT_STATUS = "К просмотру"


def build_video_payload(
    video: dict[str, Any],
    secret: str,
    added_date: str | None = None,
) -> dict[str, str]:
    """Build the JSON payload expected by the Google Apps Script webhook."""
    yt_id = str(video.get("yt_id") or "").strip()
    url = f"https://www.youtube.com/watch?v={yt_id}" if yt_id else str(video.get("url") or "").strip()
    date_str = added_date or datetime.now().strftime("%Y-%m-%d")
    return {
        "secret": secret,
        "yt_id": yt_id,
        "title": str(video.get("title") or "").strip(),
        "url": url,
        "status": DEFAULT_STATUS,
        "date": date_str,
        "note": str(video.get("note") or "").strip(),
    }


class SheetsSync:
    """Async client that appends new videos to a Google Sheet via Apps Script."""

    def __init__(
        self,
        webhook_url: str,
        secret: str,
        http: httpx.AsyncClient,
        timeout: float = 12.0,
    ) -> None:
        self.webhook_url = webhook_url.strip()
        self.secret = secret.strip()
        self.http = http
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.webhook_url)

    async def append_video(self, video: dict[str, Any]) -> bool:
        """Send a newly added video to the Google Apps Script webhook."""
        if not self.enabled:
            return False

        payload = build_video_payload(video, self.secret)
        yt_id = payload["yt_id"] or payload["url"]
        try:
            resp = await self.http.post(
                self.webhook_url,
                json=payload,
                follow_redirects=True,
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                logger.warning(
                    "Google Sheets sync failed for %s: HTTP %s",
                    yt_id,
                    resp.status_code,
                )
                return False

            try:
                data = resp.json()
            except ValueError:
                logger.warning(
                    "Google Sheets sync returned non-JSON for %s "
                    "(check that Web App access is set to 'Anyone'): %s",
                    yt_id,
                    resp.text[:160].strip(),
                )
                return False

            if isinstance(data, dict) and data.get("ok") is True:
                logger.info(
                    "Synced video %s to Google Sheets (status=%s, row=%s)",
                    yt_id,
                    data.get("status"),
                    data.get("row"),
                )
                return True

            logger.warning("Google Sheets sync rejected %s: %s", yt_id, data)
            return False
        except httpx.HTTPError as exc:
            logger.warning("Google Sheets sync failed for %s: %s", yt_id, exc)
            return False
        except Exception as exc:
            logger.warning("Google Sheets sync failed for %s: %s", yt_id, exc)
            return False
