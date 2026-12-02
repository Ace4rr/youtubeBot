"""YouTube URL parsing, metadata fetching, and micro-thumbnail compression."""

from __future__ import annotations

import base64
import io
import re
from typing import Any

import httpx
from PIL import Image

YOUTUBE_URL_RE = re.compile(
    r"(?P<url>(?:https?://)?(?:www\.|m\.|music\.)?"
    r"(?:youtube\.com/(?:watch\?(?:[^\s]*&)?v=|shorts/|live/|embed/)|youtu\.be/)"
    r"(?P<id>[A-Za-z0-9_-]{11})(?:[^\s]*)?)",
    re.IGNORECASE,
)

LENGTH_SECONDS_RE = re.compile(r'"lengthSeconds":"(\d+)"')

MAX_MICRO_THUMB_B64_CHARS = 600


def extract_youtube_id_and_note(text: str) -> tuple[str | None, str]:
    """Extract the first YouTube 11-char video ID and remaining text as a note."""
    if not text:
        return None, ""
    match = YOUTUBE_URL_RE.search(text)
    if not match:
        return None, ""
    yt_id = match.group("id")
    matched_url = match.group("url")
    remaining = text.replace(matched_url, " ", 1)
    note = " ".join(remaining.split()).strip(" -–—|")
    return yt_id, note[:120]


def format_duration(seconds: int) -> str:
    """Format seconds into M:SS or H:MM:SS. Returns '' when duration is 0."""
    if seconds <= 0:
        return ""
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def make_micro_thumb(img_bytes: bytes) -> tuple[str, str]:
    """Create a tiny <= 600-char base64 JPEG thumbnail and darkened hex accent color."""
    if not img_bytes:
        return "", "#1e293b"
    try:
        with Image.open(io.BytesIO(img_bytes)) as img:
            rgb = img.convert("RGB")

            # Compute pleasant darkened dominant color for card fallback/gradient
            pixel = rgb.resize((1, 1), Image.Resampling.BILINEAR).getpixel((0, 0))
            r, g, b = (max(18, min(140, int(c * 0.65))) for c in pixel)
            bg_color = f"#{r:02x}{g:02x}{b:02x}"

            # Center-crop to 16:9 if needed (hqdefault often has 4:3 black bars)
            w, h = rgb.size
            target_ratio = 16 / 9
            current_ratio = w / max(1, h)
            if current_ratio < target_ratio - 0.05:
                new_h = max(1, int(w / target_ratio))
                top = max(0, (h - new_h) // 2)
                rgb = rgb.crop((0, top, w, top + new_h))

            for size, quality in (
                ((72, 40), 28),
                ((64, 36), 24),
                ((56, 32), 20),
                ((48, 27), 16),
            ):
                resized = rgb.resize(size, Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                resized.save(buf, format="JPEG", quality=quality, optimize=True)
                encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                if len(encoded) <= MAX_MICRO_THUMB_B64_CHARS:
                    return encoded, bg_color
            return "", bg_color
    except Exception:
        return "", "#1e293b"


async def fetch_youtube_metadata(yt_id: str, client: httpx.AsyncClient) -> dict[str, Any]:
    """Fetch title, channel, duration_sec, micro-thumbnail, and dominant bg_color."""
    canonical_url = f"https://youtu.be/{yt_id}"
    watch_url = f"https://www.youtube.com/watch?v={yt_id}"

    title = f"YouTube ({yt_id})"
    channel = "YouTube"
    duration_sec = 0
    thumb_b64 = ""
    bg_color = "#1e293b"

    # 1. oEmbed for reliable title & author_name
    try:
        resp = await client.get(
            "https://www.youtube.com/oembed",
            params={"url": watch_url, "format": "json"},
            timeout=5.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            title = str(data.get("title") or title).strip()[:200]
            channel = str(data.get("author_name") or channel).strip()[:120]
    except Exception:
        pass

    # 2. Best-effort duration scrape
    try:
        page_resp = await client.get(
            watch_url,
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"},
            timeout=5.0,
            follow_redirects=True,
        )
        if page_resp.status_code == 200:
            dur_match = LENGTH_SECONDS_RE.search(page_resp.text)
            if dur_match:
                duration_sec = int(dur_match.group(1))
    except Exception:
        pass

    # 3. Thumbnail download -> micro-thumbnail for sandboxed widget
    for thumb_name in ("mqdefault.jpg", "hqdefault.jpg"):
        try:
            t_resp = await client.get(
                f"https://i.ytimg.com/vi/{yt_id}/{thumb_name}",
                timeout=5.0,
            )
            if t_resp.status_code == 200 and t_resp.content:
                thumb_b64, bg_color = make_micro_thumb(t_resp.content)
                break
        except Exception:
            continue

    return {
        "yt_id": yt_id,
        "url": canonical_url,
        "title": title,
        "channel": channel,
        "duration_sec": duration_sec,
        "thumb_b64": thumb_b64,
        "bg_color": bg_color,
    }
