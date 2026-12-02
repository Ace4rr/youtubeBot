"""Telegram Mini App (WebApp) HTTP server with HMAC initData authentication."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qsl

from .db import Database
from .youtube import format_duration

logger = logging.getLogger("filmbot.webapp")

MAX_BODY_BYTES = 16384


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    allowed_user_ids: frozenset[int],
    max_age_sec: int = 86400,
) -> dict[str, Any] | None:
    """Verify Telegram WebApp initData HMAC-SHA256 signature and user allowlist."""
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None

    received_hash = pairs.pop("hash", "")
    if not received_hash:
        return None

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        return None
    now = int(time.time())
    if auth_date <= 0 or abs(now - auth_date) > max_age_sec:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(received_hash.lower(), expected_hash.lower()):
        return None

    user_raw = pairs.get("user")
    if not user_raw:
        return None
    try:
        user = json.loads(user_raw)
        uid = int(user.get("id", 0))
    except Exception:
        return None

    if uid not in allowed_user_ids:
        return None
    return dict(user)


_MINIAPP_TEMPLATE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>FilmBot · Сетка</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{
--bg-base:#24273a;
--bg-surface:#333446;
--bg-surface-hover:#383a4e;
--bg-elevated:#3d4051;
--border:#48495b;
--divider:#3c3f52;
--text-heading:#dce4ff;
--text-main:#cad5fb;
--text-sub:#b4c2eb;
--text-muted:#939ab7;
--accent-blue:#8aadf4;
--accent-mauve:#c6a0f6;
--accent-rose:#ed8796;
--accent-green:#a6da95;
--font-sans:'Google Sans','Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
html,body{background:var(--bg-base);color:var(--text-main);font-family:var(--font-sans);font-size:13px;line-height:1.5;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
.wrap{max-width:1120px;margin:0 auto;padding:16px 16px 36px}
.top{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:8px;padding-bottom:12px;border-bottom:1px solid var(--divider);margin-bottom:12px}
h1{font-size:16px;font-weight:600;color:var(--text-heading);letter-spacing:-.01em}
.stats{font-size:12px;color:var(--text-muted)}
.stats b{color:var(--text-heading);font-weight:500}
.controls{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.tabs{display:flex;flex-wrap:wrap;gap:6px}
.tab{border:1px solid var(--border);border-radius:8px;padding:6px 10px;font-family:inherit;font-size:12px;font-weight:500;background:var(--bg-surface);color:var(--text-muted);cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:border-color .15s ease,background-color .15s ease,color .15s ease}
.tab:hover{border-color:var(--accent-blue);color:var(--text-heading)}
.tab.on{background:var(--accent-blue);border-color:var(--accent-blue);color:var(--bg-base);font-weight:600}
.tab .cnt{font-size:11px;opacity:.8}
.tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px;flex:1;justify-content:flex-end;min-width:220px}
.search-box{position:relative;flex:1;max-width:220px;min-width:140px}
.search-box svg{position:absolute;left:10px;top:50%;transform:translateY(-50%);color:var(--text-muted);pointer-events:none}
input[type=search],select{width:100%;background:var(--bg-surface);color:var(--text-heading);border:1px solid var(--border);border-radius:8px;padding:6px 10px;font-family:inherit;font-size:12px;outline:none;transition:border-color .15s ease}
input[type=search]{padding-left:32px}
input[type=search]::placeholder{color:var(--text-muted)}
input[type=search]:focus,select:focus{border-color:var(--accent-blue)}
select{width:auto;cursor:pointer}
.rand-btn{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--border);border-radius:8px;padding:6px 12px;background:var(--bg-surface);color:var(--text-heading);font-family:inherit;font-size:12px;font-weight:500;cursor:pointer;transition:border-color .15s ease,color .15s ease}
.rand-btn svg{color:var(--text-muted)}
.rand-btn:hover{border-color:var(--accent-mauve);color:var(--accent-mauve)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px}
.card{display:flex;flex-direction:column;background:var(--bg-surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;transition:border-color .15s ease,background-color .15s ease}
.card:hover{background:var(--bg-surface-hover);border-color:var(--accent-blue)}
.card.hl{border-color:var(--accent-mauve)}
.open{cursor:pointer}
.thumb{position:relative;width:100%;aspect-ratio:16/9;overflow:hidden;background:#2a2d3d}
.thumb img{width:100%;height:100%;object-fit:cover;display:block}
.badge{position:absolute;font-size:11px;font-weight:600;padding:2px 6px;border-radius:6px;background:rgba(30,32,48,.88);color:var(--text-heading);border:1px solid rgba(72,73,91,.8)}
.badge.dur{right:8px;bottom:8px}
.badge.match{left:8px;top:8px;background:var(--accent-rose);border-color:var(--accent-rose);color:var(--bg-base)}
.badge.arch{left:8px;bottom:8px;background:var(--bg-elevated);color:var(--text-sub)}
.body{padding:12px;display:flex;flex-direction:column;gap:4px;flex:1}
.title{font-size:13px;font-weight:600;color:var(--text-heading);line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.meta{font-size:12px;color:var(--text-muted);display:flex;align-items:center;justify-content:space-between;gap:8px}
.meta span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.note{margin-top:4px;font-size:12px;color:var(--text-sub);background:rgba(36,39,58,.55);border-left:2px solid var(--accent-blue);padding:4px 8px;border-radius:0 6px 6px 0;word-break:break-word}
.acts{display:flex;gap:4px;padding:0 12px 12px}
.abtn{flex:1;border:1px solid var(--border);border-radius:8px;padding:6px 4px;font-family:inherit;font-size:12px;font-weight:500;background:var(--bg-base);color:var(--text-muted);cursor:pointer;text-align:center;transition:border-color .15s ease,color .15s ease,background-color .15s ease}
.abtn:hover{border-color:var(--accent-blue);color:var(--text-heading)}
.abtn.lk{background:var(--accent-rose);border-color:var(--accent-rose);color:var(--bg-base);font-weight:600}
.abtn.dn{background:var(--accent-green);border-color:var(--accent-green);color:var(--bg-base);font-weight:600}
.abtn.warn{background:var(--accent-rose);border-color:var(--accent-rose);color:var(--bg-base);font-weight:600}
.abtn.del{flex:0 0 36px}
.abtn.del.warn{flex:0 0 auto;padding:6px 10px}
.empty{grid-column:1/-1;text-align:center;padding:48px 20px;background:var(--bg-surface);border:1px dashed var(--border);border-radius:12px;color:var(--text-muted)}
.empty b{display:block;font-size:14px;font-weight:600;color:var(--text-heading);margin-bottom:4px}
@media (max-width:600px){.wrap{padding:12px 12px 28px}.tools{min-width:100%}.search-box{max-width:none}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <h1>FilmBot · Сетка</h1>
    <div class="stats" id="stats"></div>
  </header>

  <div class="controls" id="controls">
    <div class="tabs" id="tabs"></div>
    <div class="tools">
      <div class="search-box">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
        <input id="q" type="search" placeholder="Поиск">
      </div>
      <select id="sort">
        <option value="smart">Сначала мэтчи</option>
        <option value="new">Сначала новые</option>
        <option value="short">Сначала короткие</option>
        <option value="long">Сначала длинные</option>
      </select>
      <button class="rand-btn" id="rnd" type="button">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M16 3h5v5"/><path d="M4 20 21 3"/><path d="M21 16v5h-5"/><path d="M15 15l6 6"/><path d="M4 4l5 5"/></svg>
        Случайное
      </button>
    </div>
  </div>

  <main class="grid" id="grid"><div class="empty"><b>Загрузка</b></div></main>
</div>

<script>
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) {
  tg.ready();
  tg.expand();
  if (tg.setHeaderColor) tg.setHeaderColor('#24273a');
  if (tg.setBackgroundColor) tg.setBackgroundColor('#24273a');
}

let VIDEOS = [];
let STATS = { unwatched: 0, unwatched_sec: 0, watched: 0, matches: 0 };
let currentFilter = 'all';
let highlightId = null;
let confirmDelId = null;
let busy = false;

const FILTERS = [
  { id: 'all', label: 'Все' },
  { id: 'match', label: '♥ Мэтчи' },
  { id: 'short', label: '◷ <20м' },
  { id: 'long', label: '◴ 20+м' },
  { id: 'watched', label: 'Архив' }
];

function esc(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function matchFilter(v, f) {
  if (f === 'watched') return !!v.w;
  if (v.w) return false;
  if (f === 'match') return !!v.m;
  if (f === 'short') return v.ds > 0 && v.ds <= 1200;
  if (f === 'long') return v.ds > 1200;
  return true;
}

function renderStats() {
  const h = Math.floor((STATS.unwatched_sec || 0) / 3600);
  const m = Math.floor(((STATS.unwatched_sec || 0) % 3600) / 60);
  const dur = h > 0 ? h + ' ч ' + m + ' мин' : m + ' мин';
  document.getElementById('stats').innerHTML =
    '<b>' + STATS.unwatched + '</b> в очереди · ' +
    '<b>' + STATS.matches + '</b> мэтчей · ' +
    '<b>' + STATS.watched + '</b> в архиве · ' +
    '<b>' + esc(dur) + '</b>';
}

function renderTabs() {
  document.getElementById('tabs').innerHTML = FILTERS.map(function (f) {
    const cnt = VIDEOS.filter(function (v) { return matchFilter(v, f.id); }).length;
    const on = currentFilter === f.id ? ' on' : '';
    return '<button class="tab' + on + '" data-f="' + f.id + '" type="button">' +
      esc(f.label) + ' <span class="cnt">' + cnt + '</span></button>';
  }).join('');
}

function getVisibleVideos() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const sortMode = document.getElementById('sort').value;
  let list = VIDEOS.filter(function (v) {
    if (!matchFilter(v, currentFilter)) return false;
    if (!q) return true;
    return (v.t + ' ' + v.c + ' ' + v.nt + ' ' + v.who).toLowerCase().includes(q);
  });
  if (sortMode === 'new') list.sort(function (a, b) { return b.id - a.id; });
  else if (sortMode === 'short') list.sort(function (a, b) { return (a.ds || 999999) - (b.ds || 999999); });
  else if (sortMode === 'long') list.sort(function (a, b) { return b.ds - a.ds; });
  return list;
}

function renderGrid() {
  const grid = document.getElementById('grid');
  const list = getVisibleVideos();
  if (!list.length) {
    grid.innerHTML = '<div class="empty"><b>Ничего не найдено</b>Попробуйте другой фильтр или запрос</div>';
    return;
  }
  grid.innerHTML = list.map(function (v) {
    const imgUrl = 'https://i.ytimg.com/vi/' + encodeURIComponent(v.v) + '/hqdefault.jpg';
    const fbAttr = v.th ? (' data-fb="' + esc(v.th) + '"') : '';
    const hl = highlightId === v.id ? ' hl' : '';
    const isDel = confirmDelId === v.id;
    return '<article class="card' + hl + '" id="card-' + v.id + '">' +
      '<div class="open" data-open="' + esc(v.v) + '">' +
        '<div class="thumb">' +
          '<img loading="lazy" src="' + imgUrl + '" alt=""' + fbAttr + '>' +
          (v.m ? '<span class="badge match">♥ Мэтч</span>' : '') +
          (v.w ? '<span class="badge arch">Архив</span>' : '') +
          (v.d ? '<span class="badge dur">' + esc(v.d) + '</span>' : '') +
        '</div>' +
        '<div class="body">' +
          '<div class="title">' + esc(v.t) + '</div>' +
          '<div class="meta"><span>' + esc(v.c) + '</span><span>от ' + esc(v.who) + '</span></div>' +
          (v.nt ? '<div class="note">' + esc(v.nt) + '</div>' : '') +
        '</div>' +
      '</div>' +
      '<div class="acts">' +
        '<button class="abtn' + (v.l ? ' lk' : '') + '" data-op="like" data-id="' + v.id + '" type="button">' + (v.l ? '♥ Ждём' : '♡ Хочу') + '</button>' +
        '<button class="abtn' + (v.w ? ' dn' : '') + '" data-op="watch" data-id="' + v.id + '" type="button">' + (v.w ? '↺' : '✓') + '</button>' +
        '<button class="abtn del' + (isDel ? ' warn' : '') + '" data-op="delete" data-id="' + v.id + '" type="button">' + (isDel ? 'Точно?' : '×') + '</button>' +
      '</div>' +
    '</article>';
  }).join('');
}

function renderAll() {
  renderStats();
  renderTabs();
  renderGrid();
}

function showMessage(title, sub) {
  document.getElementById('controls').style.display = 'none';
  document.getElementById('grid').innerHTML = '<div class="empty"><b>' + esc(title) + '</b>' + esc(sub || '') + '</div>';
}

async function loadVideos() {
  const initData = tg && tg.initData ? tg.initData : '';
  if (!initData) {
    showMessage('Откройте в Telegram', 'Страница доступна только внутри бота');
    return;
  }
  try {
    const resp = await fetch('/api/videos', { headers: { 'X-Telegram-Init-Data': initData } });
    if (!resp.ok) {
      showMessage('Нет доступа', 'Пользователь не найден в списке доступа');
      return;
    }
    const data = await resp.json();
    VIDEOS = data.videos || [];
    STATS = data.stats || STATS;
    renderAll();
  } catch (e) {
    showMessage('Ошибка сети', 'Попробуйте открыть сетку ещё раз');
  }
}

async function sendAction(op, id) {
  if (busy || !tg || !tg.initData) return;
  busy = true;
  try {
    const resp = await fetch('/api/action', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Telegram-Init-Data': tg.initData
      },
      body: JSON.stringify({ op: op, id: id })
    });
    if (resp.ok) {
      const data = await resp.json();
      VIDEOS = data.videos || [];
      STATS = data.stats || STATS;
      renderAll();
    }
  } finally {
    busy = false;
  }
}

document.getElementById('grid').addEventListener('error', function (ev) {
  const img = ev.target;
  if (!img || img.tagName !== 'IMG' || img.dataset.fbDone) return;
  img.dataset.fbDone = '1';
  if (img.dataset.fb) img.src = 'data:image/jpeg;base64,' + img.dataset.fb;
  else img.style.display = 'none';
}, true);

document.getElementById('grid').addEventListener('click', function (ev) {
  const actBtn = ev.target.closest('button[data-op]');
  if (actBtn) {
    const op = actBtn.getAttribute('data-op');
    const id = Number(actBtn.getAttribute('data-id'));
    if (op === 'delete' && confirmDelId !== id) {
      confirmDelId = id;
      renderGrid();
      return;
    }
    confirmDelId = null;
    sendAction(op, id);
    return;
  }
  const opener = ev.target.closest('[data-open]');
  if (!opener) return;
  const url = 'https://youtu.be/' + encodeURIComponent(opener.getAttribute('data-open'));
  if (tg && tg.openLink) tg.openLink(url);
  else window.open(url, '_blank', 'noopener,noreferrer');
});

document.getElementById('tabs').addEventListener('click', function (ev) {
  const btn = ev.target.closest('button[data-f]');
  if (!btn) return;
  currentFilter = btn.getAttribute('data-f');
  highlightId = null;
  confirmDelId = null;
  renderTabs();
  renderGrid();
});

document.getElementById('q').addEventListener('input', renderGrid);
document.getElementById('sort').addEventListener('change', renderGrid);
document.getElementById('rnd').addEventListener('click', function () {
  const unwatched = VIDEOS.filter(function (v) { return !v.w; });
  const matches = unwatched.filter(function (v) { return v.m; });
  const pool = matches.length ? matches : unwatched;
  if (!pool.length) return;
  const pick = pool[Math.floor(Math.random() * pool.length)];
  currentFilter = 'all';
  document.getElementById('q').value = '';
  highlightId = pick.id;
  confirmDelId = null;
  renderTabs();
  renderGrid();
  const el = document.getElementById('card-' + pick.id);
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
});

loadVideos();
</script>
</body>
</html>"""


def render_miniapp_html() -> str:
    """Return the unslopped Antigravity Telegram Mini App HTML shell."""
    return _MINIAPP_TEMPLATE


def _serialize_videos_payload(
    db: Database,
    viewer_id: int,
    allowed_count: int,
    user_labels: dict[int, str],
) -> dict[str, Any]:
    videos = db.list_all_videos(
        user_id=viewer_id,
        total_allowed_count=allowed_count,
        labels=user_labels,
    )
    stats = db.get_stats(allowed_count)
    compact = [
        {
            "id": int(v["id"]),
            "v": str(v["yt_id"]),
            "t": str(v["title"]),
            "c": str(v["channel"]),
            "who": str(v.get("added_by_name") or ""),
            "nt": str(v.get("note") or ""),
            "ds": int(v.get("duration_sec", 0)),
            "d": format_duration(int(v.get("duration_sec", 0))),
            "l": bool(v.get("liked_by_me")),
            "m": bool(v.get("is_match")),
            "w": bool(v.get("watched")),
            "th": str(v.get("thumb_b64") or ""),
        }
        for v in videos
    ]
    return {"videos": compact, "stats": stats}


class WebAppServer:
    """Minimal asyncio HTTP/1.1 server for the Telegram Mini App."""

    def __init__(
        self,
        *,
        db: Database,
        bot_token: str,
        allowed_user_ids: frozenset[int],
        user_labels: dict[int, str],
        host: str = "0.0.0.0",
        port: int = 8080,
        on_match: Callable[[int, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.db = db
        self.bot_token = bot_token
        self.allowed_user_ids = allowed_user_ids
        self.user_labels = user_labels
        self.host = host
        self.port = port
        self.on_match = on_match
        self._server: asyncio.AbstractServer | None = None
        self._html_bytes = render_miniapp_html().encode("utf-8")

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        logger.info("Mini App HTTP server listening on %s:%s", self.host, self.bound_port)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _send_response(
        self,
        writer: asyncio.StreamWriter,
        status: str,
        content_type: str,
        body: bytes,
    ) -> None:
        headers = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + body)
        await writer.drain()

    async def _send_json(self, writer: asyncio.StreamWriter, status: str, obj: dict[str, Any]) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        await self._send_response(writer, status, "application/json; charset=utf-8", body)

    def _auth_user(self, headers: dict[str, str]) -> int | None:
        init_data = headers.get("x-telegram-init-data", "")
        user = verify_telegram_init_data(init_data, self.bot_token, self.allowed_user_ids)
        if not user:
            return None
        uid = int(user["id"])
        name = user.get("first_name") or user.get("username") or str(uid)
        self.db.upsert_user(uid, str(name))
        return uid

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        except Exception:
            writer.close()
            return

        try:
            head_text = raw_head.decode("iso-8859-1")
            lines = head_text.split("\r\n")
            req_parts = lines[0].split(" ")
            if len(req_parts) < 2:
                await self._send_response(writer, "400 Bad Request", "text/plain; charset=utf-8", b"Bad Request")
                return

            method = req_parts[0].upper()
            path = req_parts[1].split("?", 1)[0]

            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            content_len = int(headers.get("content-length", "0") or "0")
            if content_len < 0 or content_len > MAX_BODY_BYTES:
                await self._send_response(writer, "413 Payload Too Large", "text/plain; charset=utf-8", b"Too Large")
                return

            body = b""
            if content_len > 0:
                body = await asyncio.wait_for(reader.readexactly(content_len), timeout=10.0)

            if method == "GET" and path in {"/", "/grid"}:
                await self._send_response(writer, "200 OK", "text/html; charset=utf-8", self._html_bytes)
                return

            if method == "GET" and path == "/health":
                await self._send_json(writer, "200 OK", {"ok": True})
                return

            if method == "GET" and path == "/api/videos":
                uid = self._auth_user(headers)
                if uid is None:
                    await self._send_json(writer, "403 Forbidden", {"error": "forbidden"})
                    return
                payload = _serialize_videos_payload(self.db, uid, len(self.allowed_user_ids), self.user_labels)
                await self._send_json(writer, "200 OK", payload)
                return

            if method == "POST" and path == "/api/action":
                uid = self._auth_user(headers)
                if uid is None:
                    await self._send_json(writer, "403 Forbidden", {"error": "forbidden"})
                    return
                try:
                    req = json.loads(body.decode("utf-8"))
                    op = str(req.get("op") or "")
                    vid = int(req.get("id") or 0)
                except Exception:
                    await self._send_json(writer, "400 Bad Request", {"error": "invalid_json"})
                    return

                allowed_count = len(self.allowed_user_ids)
                if op == "like" and vid > 0:
                    liked_now, total_likes = self.db.toggle_like(vid, uid)
                    if liked_now and total_likes >= min(2, max(1, allowed_count)) and allowed_count > 1 and self.on_match:
                        v = self.db.get_video(vid, viewer_id=uid, total_allowed_count=allowed_count, labels=self.user_labels)
                        if v:
                            await self.on_match(uid, v)
                elif op == "watch" and vid > 0:
                    self.db.toggle_watched(vid)
                elif op == "delete" and vid > 0:
                    self.db.delete_video(vid)
                else:
                    await self._send_json(writer, "400 Bad Request", {"error": "invalid_action"})
                    return

                payload = _serialize_videos_payload(self.db, uid, allowed_count, self.user_labels)
                await self._send_json(writer, "200 OK", payload)
                return

            await self._send_json(writer, "404 Not Found", {"error": "not_found"})
        except Exception as exc:
            logger.debug("WebApp HTTP request error: %s", exc)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
