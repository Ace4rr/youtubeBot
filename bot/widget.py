"""Self-contained Telegram widget-sandbox HTML, grid widget, and standalone Antigravity HTML generator."""

from __future__ import annotations

import html
import json
import math
import urllib.parse
import zlib
from typing import Any

from .youtube import format_duration

MAX_WIDGET_RAW_BYTES = 32768
MAX_WIDGET_ZLIB_BYTES = 4096
MAX_QUERY_ANSWER_BYTES = 1024
GRID_PAGE_SIZE = 6


def _trim_utf8(text: str, max_bytes: int) -> str:
    """Trim a string so its UTF-8 encoding fits within max_bytes, appending '…' if cut."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    if max_bytes <= 3:
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    ellipsis = "…".encode("utf-8")
    budget = max_bytes - len(ellipsis)
    cut = encoded[:budget].decode("utf-8", errors="ignore").rstrip()
    return cut + "…"


def _encode_json_compact(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def build_card_payload(
    videos: list[dict[str, Any]],
    index: int,
    filter_key: str,
) -> str:
    """Build a compact JSON state payload strictly <= 1024 UTF-8 bytes."""
    total = len(videos)
    if total == 0:
        return _encode_json_compact({"f": filter_key, "i": 0, "n": 0})

    safe_idx = index % total
    v = videos[safe_idx]

    title = v["title"]
    channel = v["channel"]
    note = v["note"]
    who = v["added_by_name"]
    thumb = v.get("thumb_b64", "")
    dur = format_duration(int(v.get("duration_sec", 0)))

    def _make_obj(t_lim: int, c_lim: int, n_lim: int, w_lim: int, include_thumb: bool) -> dict[str, Any]:
        obj: dict[str, Any] = {
            "f": filter_key,
            "i": safe_idx,
            "n": total,
            "id": int(v["id"]),
            "v": str(v["yt_id"]),
            "t": _trim_utf8(title, t_lim),
            "c": _trim_utf8(channel, c_lim),
            "w": _trim_utf8(who, w_lim),
            "l": 1 if v.get("liked_by_me") else 0,
            "m": 1 if v.get("is_match") else 0,
            "s": 1 if v.get("watched") else 0,
            "bg": str(v.get("bg_color") or "#333446"),
        }
        if dur:
            obj["d"] = dur
        if note and n_lim > 0:
            obj["nt"] = _trim_utf8(note, n_lim)
        if include_thumb and thumb:
            obj["th"] = thumb
        return obj

    attempts = (
        (110, 48, 80, 24, True),
        (80, 36, 56, 20, True),
        (56, 28, 36, 16, True),
        (42, 22, 0, 14, True),
        (110, 48, 80, 24, False),
        (60, 30, 40, 16, False),
    )
    for t_lim, c_lim, n_lim, w_lim, use_thumb in attempts:
        raw = _encode_json_compact(_make_obj(t_lim, c_lim, n_lim, w_lim, use_thumb))
        if len(raw.encode("utf-8")) <= MAX_QUERY_ANSWER_BYTES:
            return raw

    minimal = {
        "f": filter_key,
        "i": safe_idx,
        "n": total,
        "id": int(v["id"]),
        "v": str(v["yt_id"]),
        "t": _trim_utf8(title, 40),
        "c": _trim_utf8(channel, 20),
        "l": 1 if v.get("liked_by_me") else 0,
        "m": 1 if v.get("is_match") else 0,
        "s": 1 if v.get("watched") else 0,
        "bg": "#333446",
    }
    return _encode_json_compact(minimal)


def build_grid_payload(
    videos: list[dict[str, Any]],
    page: int,
    filter_key: str,
) -> str:
    """Build a compact paginated 6-card grid JSON payload strictly <= 1024 UTF-8 bytes."""
    total = len(videos)
    if total == 0:
        return _encode_json_compact({"f": filter_key, "p": 0, "tp": 1, "n": 0, "it": []})

    total_pages = max(1, math.ceil(total / GRID_PAGE_SIZE))
    safe_page = page % total_pages
    start = safe_page * GRID_PAGE_SIZE
    slice_videos = videos[start : start + GRID_PAGE_SIZE]

    def _make_items(items_src: list[dict[str, Any]], t_lim: int, c_lim: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for v in items_src:
            item: dict[str, Any] = {
                "v": str(v["yt_id"]),
                "t": _trim_utf8(str(v["title"]), t_lim),
                "c": _trim_utf8(str(v["channel"]), c_lim),
                "bg": str(v.get("bg_color") or "#333446"),
            }
            dur = format_duration(int(v.get("duration_sec", 0)))
            if dur:
                item["d"] = dur
            if v.get("is_match"):
                item["m"] = 1
            out.append(item)
        return out

    for t_lim, c_lim in ((64, 28), (48, 22), (34, 18), (24, 14)):
        raw = _encode_json_compact(
            {
                "f": filter_key,
                "p": safe_page,
                "tp": total_pages,
                "n": total,
                "it": _make_items(slice_videos, t_lim, c_lim),
            }
        )
        if len(raw.encode("utf-8")) <= MAX_QUERY_ANSWER_BYTES:
            return raw

    for count in range(len(slice_videos) - 1, 0, -1):
        raw = _encode_json_compact(
            {
                "f": filter_key,
                "p": safe_page,
                "tp": total_pages,
                "n": total,
                "it": _make_items(slice_videos[:count], 24, 14),
            }
        )
        if len(raw.encode("utf-8")) <= MAX_QUERY_ANSWER_BYTES:
            return raw

    return _encode_json_compact({"f": filter_key, "p": safe_page, "tp": total_pages, "n": total, "it": []})


_WIDGET_TEMPLATE = r"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:'Google Sans','Inter',-apple-system,BlinkMacSystemFont,sans-serif;background:#24273a;color:#cad5fb;padding:12px;font-size:13px;line-height:1.4;font-variant-numeric:tabular-nums}
.tabs{display:flex;gap:4px;overflow-x:auto;margin-bottom:8px;scrollbar-width:none}
.tab{border:1px solid #48495b;border-radius:8px;padding:4px 8px;font-size:12px;font-weight:500;background:#333446;color:#939ab7;white-space:nowrap;cursor:pointer}
.tab.on{background:#8aadf4;border-color:#8aadf4;color:#24273a;font-weight:600}
.pv{position:relative;width:100%;aspect-ratio:16/9;border-radius:8px;overflow:hidden;background:#333446;border:1px solid #48495b;margin-bottom:8px;cursor:pointer}
.pv img{width:100%;height:100%;object-fit:cover;display:block}
.pvf{width:100%;height:100%;display:flex;align-items:center;justify-content:center;font-size:20px;color:#939ab7;background:linear-gradient(180deg,#333446,#2a2d3d)}
.bdg{position:absolute;font-size:11px;font-weight:600;padding:2px 6px;border-radius:6px;background:rgba(30,32,48,.88);color:#dce4ff;border:1px solid #48495b}
.dur{right:8px;bottom:8px}
.idx{left:8px;bottom:8px}
.mtc{left:8px;top:8px;background:#ed8796;border-color:#ed8796;color:#24273a}
.tt{font-size:14px;font-weight:600;color:#dce4ff;margin-bottom:4px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mt{font-size:12px;color:#939ab7;margin-bottom:8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nt{font-size:12px;background:#333446;border-left:2px solid #8aadf4;padding:4px 8px;border-radius:0 6px 6px 0;margin-bottom:8px;color:#cad5fb;word-break:break-word}
.row{display:flex;gap:4px;margin-bottom:4px}
.btn{flex:1;border:1px solid #48495b;border-radius:8px;padding:8px 4px;font-size:12px;font-weight:500;background:#333446;color:#cad5fb;cursor:pointer;text-align:center}
.btn.nav{flex:0 0 36px;color:#dce4ff}
.btn.lk{background:#ed8796;border-color:#ed8796;color:#24273a;font-weight:600}
.btn.go{flex:1.4;background:#8aadf4;border-color:#8aadf4;color:#24273a;font-weight:600}
.btn.dn{background:#a6da95;border-color:#a6da95;color:#24273a;font-weight:600}
.sub{display:flex;gap:4px}
.sub .btn{padding:6px;font-size:11px;color:#939ab7}
.sub .btn.warn{background:#ed8796;border-color:#ed8796;color:#24273a;font-weight:600}
.emp{text-align:center;padding:32px 12px;color:#939ab7}
.emp b{display:block;font-size:14px;font-weight:600;color:#dce4ff;margin-bottom:4px}
.ld{opacity:.55}
</style>
</head>
<body>
<div id="app"></div>
<script>
var S=__INIT__;
var B=0,D=0,E="";
var F=[["all","Все"],["match","♥ Мэтчи"],["short","◷ <20м"],["long","◴ 20+м"],["watched","Архив"]];
var H=function(s){return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;")};
function R(){
var a=document.getElementById("app"),o='<div class="tabs">';
for(var k=0;k<F.length;k++){var f=F[k];o+='<button class="tab'+(S.f===f[0]?" on":"")+'" data-a="f" data-v="'+f[0]+'">'+f[1]+"</button>"}
o+="</div>";
if(!S.n){
o+='<div class="emp"><b>Пока пусто</b>Пришли ссылку на YouTube</div>';
if(S.f!=="all")o+='<div class="row"><button class="btn" data-a="f" data-v="all">Показать все</button></div>';
a.innerHTML=o;return;
}
o+='<div class="pv'+(B?" ld":"")+'" data-a="o">';
if(S.th)o+='<img src="data:image/jpeg;base64,'+S.th+'">';
else o+='<div class="pvf">▶</div>';
if(S.m)o+='<span class="bdg mtc">♥ Мэтч</span>';
o+='<span class="bdg idx">'+(S.i+1)+" / "+S.n+"</span>";
if(S.d)o+='<span class="bdg dur">'+H(S.d)+"</span>";
o+='</div><div class="tt">'+H(S.t)+"</div>";
o+='<div class="mt">'+H(S.c)+(S.w?" · от "+H(S.w):"")+"</div>";
if(S.nt)o+='<div class="nt">↳ '+H(S.nt)+"</div>";
o+='<div class="row">';
o+='<button class="btn nav" data-a="p">‹</button>';
o+='<button class="btn'+(S.l?" lk":"")+'" data-a="l">'+(S.l?"♥ Ждём":"♡ Хочу")+"</button>";
o+='<button class="btn go" data-a="o">▶ Смотреть</button>';
o+='<button class="btn nav'+(S.s?" dn":"")+'" data-a="w">'+(S.s?"↺":"✓")+"</button>";
o+='<button class="btn nav" data-a="n">›</button>';
o+="</div><div class='sub'>";
o+='<button class="btn" data-a="r">⚄ Рулетка</button>';
o+='<button class="btn'+(D?" warn":"")+'" data-a="x">'+(D?"× Точно?":"× Удалить")+"</button>";
o+="</div>";
if(E)o+='<div class="mt" style="margin-top:4px;text-align:center">'+H(E)+"</div>";
a.innerHTML=o;
}
function Q(cmd){
if(B)return;
B=1;E="";R();
try{
TelegramWidget.request(cmd).then(function(res){
B=0;D=0;
var raw=res&&typeof res==="object"&&"result" in res?res.result:res;
if(typeof raw==="string"&&raw[0]==="{"){S=JSON.parse(raw)}
else if(raw){E=String(raw)}
R();
},function(){B=0;E="Ошибка связи";R()});
}catch(ex){B=0;R()}
}
document.getElementById("app").addEventListener("click",function(ev){
var el=ev.target;
while(el&&el.id!=="app"&&!el.getAttribute("data-a"))el=el.parentElement;
if(!el||!el.getAttribute)return;
var ac=el.getAttribute("data-a");
if(!ac)return;
if(ac==="o"&&S.v){
if(window.TelegramWidget&&TelegramWidget.openLink)TelegramWidget.openLink("https://youtu.be/"+S.v);
return;
}
if(ac==="f"){D=0;Q("g:"+el.getAttribute("data-v")+":0");return}
if(ac==="p"){D=0;Q("g:"+S.f+":"+(S.i-1));return}
if(ac==="n"){D=0;Q("g:"+S.f+":"+(S.i+1));return}
if(ac==="l"){D=0;Q("l:"+S.id+":"+S.f+":"+S.i);return}
if(ac==="w"){D=0;Q("w:"+S.id+":"+S.f+":"+S.i);return}
if(ac==="r"){D=0;Q("r:"+S.f);return}
if(ac==="x"){if(!D){D=1;R();return}D=0;Q("x:"+S.id+":"+S.f+":"+S.i)}
});
R();
</script>
</body>
</html>"""


_GRID_WIDGET_TEMPLATE = r"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:'Google Sans','Inter',-apple-system,BlinkMacSystemFont,sans-serif;background:#24273a;color:#cad5fb;padding:12px;font-size:12px;line-height:1.35;font-variant-numeric:tabular-nums}
.tabs{display:flex;gap:4px;overflow-x:auto;margin-bottom:8px;scrollbar-width:none}
.tab{border:1px solid #48495b;border-radius:8px;padding:4px 8px;font-size:11px;font-weight:500;background:#333446;color:#939ab7;white-space:nowrap;cursor:pointer}
.tab.on{background:#8aadf4;border-color:#8aadf4;color:#24273a;font-weight:600}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px}
.cd{background:#333446;border:1px solid #48495b;border-radius:8px;overflow:hidden;cursor:pointer;display:flex;flex-direction:column}
.th{position:relative;width:100%;aspect-ratio:16/9;display:flex;align-items:center;justify-content:center;background:linear-gradient(180deg,#3a3d52,#2c2e3e);color:#939ab7;font-size:12px}
.bg{position:absolute;font-size:10px;font-weight:600;padding:2px 6px;border-radius:6px;background:rgba(30,32,48,.88);color:#dce4ff}
.dr{right:6px;bottom:6px}
.mc{left:6px;top:6px;background:#ed8796;color:#24273a}
.bd{padding:8px}
.tt{font-size:12px;font-weight:600;color:#dce4ff;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin-bottom:4px;min-height:32px}
.ch{font-size:11px;color:#939ab7;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pg{display:flex;align-items:center;gap:8px}
.btn{border:1px solid #48495b;border-radius:8px;padding:4px 12px;font-size:12px;font-weight:500;background:#333446;color:#dce4ff;cursor:pointer}
.info{flex:1;text-align:center;font-size:11px;color:#939ab7}
.emp{text-align:center;padding:32px 12px;color:#939ab7}
.emp b{display:block;font-size:13px;font-weight:600;color:#dce4ff;margin-bottom:4px}
.ld{opacity:.55}
</style>
</head>
<body>
<div id="app"></div>
<script>
var S=__INIT__,B=0,E="";
var F=[["all","Все"],["match","♥ Мэтчи"],["short","◷ <20м"],["long","◴ 20+м"],["watched","Архив"]];
var H=function(s){return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;")};
function R(){
var a=document.getElementById("app"),o='<div class="tabs">';
for(var k=0;k<F.length;k++){var f=F[k];o+='<button class="tab'+(S.f===f[0]?" on":"")+'" data-a="f" data-v="'+f[0]+'">'+f[1]+"</button>"}
o+="</div>";
if(!S.n||!S.it||!S.it.length){
o+='<div class="emp"><b>В этом разделе пусто</b>Пришли ссылку на YouTube</div>';
a.innerHTML=o;return;
}
o+='<div class="grid'+(B?" ld":"")+'">';
for(var i=0;i<S.it.length;i++){
var x=S.it[i];
o+='<div class="cd" data-a="o" data-v="'+H(x.v)+'">';
o+='<div class="th">▶';
if(x.m)o+='<span class="bg mc">♥</span>';
if(x.d)o+='<span class="bg dr">'+H(x.d)+"</span>";
o+='</div><div class="bd"><div class="tt">'+H(x.t)+'</div><div class="ch">'+H(x.c)+"</div></div></div>";
}
o+="</div>";
if(S.tp>1){
o+='<div class="pg"><button class="btn" data-a="p">‹</button>';
o+='<div class="info">'+(S.p+1)+" / "+S.tp+" · всего "+S.n+"</div>";
o+='<button class="btn" data-a="n">›</button></div>';
}else{
o+='<div class="info">Всего: '+S.n+"</div>";
}
if(E)o+='<div class="info" style="margin-top:4px">'+H(E)+"</div>";
a.innerHTML=o;
}
function Q(cmd){
if(B)return;
B=1;E="";R();
try{
TelegramWidget.request(cmd).then(function(res){
B=0;
var raw=res&&typeof res==="object"&&"result" in res?res.result:res;
if(typeof raw==="string"&&raw[0]==="{"){S=JSON.parse(raw)}
else if(raw){E=String(raw)}
R();
},function(){B=0;E="Ошибка связи";R()});
}catch(ex){B=0;R()}
}
document.getElementById("app").addEventListener("click",function(ev){
var el=ev.target;
while(el&&el.id!=="app"&&!el.getAttribute("data-a"))el=el.parentElement;
if(!el||!el.getAttribute)return;
var ac=el.getAttribute("data-a");
if(ac==="o"){
var vid=el.getAttribute("data-v");
if(vid&&window.TelegramWidget&&TelegramWidget.openLink)TelegramWidget.openLink("https://youtu.be/"+vid);
return;
}
if(ac==="f"){Q("G:"+el.getAttribute("data-v")+":0");return}
if(ac==="p"){Q("G:"+S.f+":"+(S.p-1));return}
if(ac==="n"){Q("G:"+S.f+":"+(S.p+1))}
});
R();
</script>
</body>
</html>"""


def render_widget_html(initial_payload_json: str) -> str:
    """Render self-contained widget-sandbox card HTML within 32KB raw / 4KB zlib limits."""
    safe_json = initial_payload_json.replace("</", "<\\/")
    html_doc = _WIDGET_TEMPLATE.replace("__INIT__", safe_json)

    raw_bytes = html_doc.encode("utf-8")
    compressed = zlib.compress(raw_bytes, 9)
    if len(raw_bytes) <= MAX_WIDGET_RAW_BYTES and len(compressed) <= MAX_WIDGET_ZLIB_BYTES:
        return html_doc

    obj = json.loads(initial_payload_json)
    obj.pop("th", None)
    fallback_json = _encode_json_compact(obj).replace("</", "<\\/")
    return _WIDGET_TEMPLATE.replace("__INIT__", fallback_json)


def render_grid_widget_html(initial_payload_json: str) -> str:
    """Render self-contained widget-sandbox 2-column grid HTML within 32KB raw / 4KB zlib limits."""
    safe_json = initial_payload_json.replace("</", "<\\/")
    html_doc = _GRID_WIDGET_TEMPLATE.replace("__INIT__", safe_json)

    raw_bytes = html_doc.encode("utf-8")
    compressed = zlib.compress(raw_bytes, 9)
    if len(raw_bytes) <= MAX_WIDGET_RAW_BYTES and len(compressed) <= MAX_WIDGET_ZLIB_BYTES:
        return html_doc

    obj = json.loads(initial_payload_json)
    items = list(obj.get("it") or [])
    while len(items) > 1:
        items.pop()
        obj["it"] = items
        candidate = _GRID_WIDGET_TEMPLATE.replace("__INIT__", _encode_json_compact(obj).replace("</", "<\\/"))
        c_raw = candidate.encode("utf-8")
        if len(c_raw) <= MAX_WIDGET_RAW_BYTES and len(zlib.compress(c_raw, 9)) <= MAX_WIDGET_ZLIB_BYTES:
            return candidate
    return html_doc


_STANDALONE_GRID_TEMPLATE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FilmBot · Сетка</title>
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
--font-sans:'Google Sans','Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:var(--bg-base);color:var(--text-main);font-family:var(--font-sans);font-size:13px;line-height:1.5;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:24px 20px 44px}
.top{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:12px;padding-bottom:16px;border-bottom:1px solid var(--divider);margin-bottom:16px}
h1{font-size:16px;font-weight:600;color:var(--text-heading);letter-spacing:-.01em}
.stats{font-size:12px;color:var(--text-muted)}
.stats b{color:var(--text-heading);font-weight:500}
.controls{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.tabs{display:flex;flex-wrap:wrap;gap:8px}
.tab{border:1px solid var(--border);border-radius:8px;padding:6px 12px;font-family:inherit;font-size:12px;font-weight:500;background:var(--bg-surface);color:var(--text-muted);cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:border-color .15s ease,background-color .15s ease,color .15s ease}
.tab:hover{border-color:var(--accent-blue);color:var(--text-heading)}
.tab.on{background:var(--accent-blue);border-color:var(--accent-blue);color:var(--bg-base);font-weight:600}
.tab .cnt{font-size:11px;opacity:.8}
.tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px;flex:1;justify-content:flex-end;min-width:240px}
.search-box{position:relative;flex:1;max-width:240px;min-width:160px}
.search-box svg{position:absolute;left:10px;top:50%;transform:translateY(-50%);color:var(--text-muted);pointer-events:none}
input[type=search],select{width:100%;background:var(--bg-surface);color:var(--text-heading);border:1px solid var(--border);border-radius:8px;padding:6px 10px;font-family:inherit;font-size:12px;outline:none;transition:border-color .15s ease}
input[type=search]{padding-left:32px}
input[type=search]::placeholder{color:var(--text-muted)}
input[type=search]:focus,select:focus{border-color:var(--accent-blue)}
select{width:auto;cursor:pointer}
.rand-btn{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--border);border-radius:8px;padding:6px 12px;background:var(--bg-surface);color:var(--text-heading);font-family:inherit;font-size:12px;font-weight:500;cursor:pointer;transition:border-color .15s ease,color .15s ease}
.rand-btn svg{color:var(--text-muted)}
.rand-btn:hover{border-color:var(--accent-mauve);color:var(--accent-mauve)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px}
.card{display:flex;flex-direction:column;text-decoration:none;color:inherit;background:var(--bg-surface);border:1px solid var(--border);border-radius:12px;overflow:hidden;transition:border-color .15s ease,background-color .15s ease}
.card:hover{background:var(--bg-surface-hover);border-color:var(--accent-blue)}
.card.hl{border-color:var(--accent-mauve)}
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
.empty{grid-column:1/-1;text-align:center;padding:48px 20px;background:var(--bg-surface);border:1px dashed var(--border);border-radius:12px;color:var(--text-muted)}
.empty b{display:block;font-size:14px;font-weight:600;color:var(--text-heading);margin-bottom:4px}
@media (max-width:600px){.wrap{padding:16px 12px 32px}.tools{min-width:100%}.search-box{max-width:none}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <h1>FilmBot · Сетка</h1>
    <div class="stats" id="stats">__STATIC_STATS__</div>
  </header>

  <div class="controls">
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

  <main class="grid" id="grid">__STATIC_GRID__</main>
</div>

<script>
const VIDEOS = __VIDEOS__;
const STATS = __STATS__;
let currentFilter = 'all';
let highlightId = null;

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
  const el = document.getElementById('tabs');
  el.innerHTML = FILTERS.map(function (f) {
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

  if (sortMode === 'new') {
    list.sort(function (a, b) { return b.id - a.id; });
  } else if (sortMode === 'short') {
    list.sort(function (a, b) { return (a.ds || 999999) - (b.ds || 999999); });
  } else if (sortMode === 'long') {
    list.sort(function (a, b) { return b.ds - a.ds; });
  }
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
    return '<a class="card' + hl + '" id="card-' + v.id + '" href="https://youtu.be/' + encodeURIComponent(v.v) + '" target="_blank" rel="noopener noreferrer">' +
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
    '</a>';
  }).join('');
}

document.getElementById('grid').addEventListener('error', function (ev) {
  const img = ev.target;
  if (!img || img.tagName !== 'IMG' || img.dataset.fbDone) return;
  img.dataset.fbDone = '1';
  if (img.dataset.fb) {
    img.src = 'data:image/jpeg;base64,' + img.dataset.fb;
  } else {
    img.style.display = 'none';
  }
}, true);

document.getElementById('tabs').addEventListener('click', function (ev) {
  const btn = ev.target.closest('button[data-f]');
  if (!btn) return;
  currentFilter = btn.getAttribute('data-f');
  highlightId = null;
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
  renderTabs();
  renderGrid();
  const el = document.getElementById('card-' + pick.id);
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
});

renderStats();
renderTabs();
renderGrid();
</script>
</body>
</html>"""


def _render_static_cards_html(videos: list[dict[str, Any]]) -> str:
    """Server-side pre-render unwatched cards so the HTML works even before JS runs."""
    unwatched = [v for v in videos if not v.get("watched")]
    if not unwatched:
        return '<div class="empty"><b>Список пуст</b>Отправь боту ссылку на YouTube</div>'
    parts: list[str] = []
    for v in unwatched:
        yt_id = urllib.parse.quote(str(v["yt_id"]), safe="-_")
        dur = format_duration(int(v.get("duration_sec", 0)))
        title = html.escape(str(v["title"]))
        channel = html.escape(str(v["channel"]))
        who = html.escape(str(v.get("added_by_name") or ""))
        note = html.escape(str(v.get("note") or ""))
        badges = []
        if v.get("is_match"):
            badges.append('<span class="badge match">♥ Мэтч</span>')
        if dur:
            badges.append(f'<span class="badge dur">{html.escape(dur)}</span>')
        note_html = f'<div class="note">{note}</div>' if note else ""
        parts.append(
            f'<a class="card" href="https://youtu.be/{yt_id}" target="_blank" rel="noopener noreferrer">'
            f'<div class="thumb"><img loading="lazy" src="https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg" alt="">'
            f'{"".join(badges)}</div>'
            f'<div class="body"><div class="title">{title}</div>'
            f'<div class="meta"><span>{channel}</span><span>от {who}</span></div>'
            f'{note_html}</div></a>'
        )
    return "".join(parts)


def render_standalone_grid_html(videos: list[dict[str, Any]], stats: dict[str, int]) -> str:
    """Render a full clickable Antigravity-styled YouTube video grid HTML document."""
    compact_videos = [
        {
            "id": int(v["id"]),
            "v": str(v["yt_id"]),
            "t": str(v["title"]),
            "c": str(v["channel"]),
            "who": str(v.get("added_by_name") or ""),
            "nt": str(v.get("note") or ""),
            "ds": int(v.get("duration_sec", 0)),
            "d": format_duration(int(v.get("duration_sec", 0))),
            "m": bool(v.get("is_match")),
            "w": bool(v.get("watched")),
            "bg": str(v.get("bg_color") or "#333446"),
            "th": str(v.get("thumb_b64") or ""),
        }
        for v in videos
    ]
    hours = stats.get("unwatched_sec", 0) // 3600
    mins = (stats.get("unwatched_sec", 0) % 3600) // 60
    dur_str = f"{hours} ч {mins} мин" if hours else f"{mins} мин"
    static_stats = (
        f"<b>{stats.get('unwatched', 0)}</b> в очереди · "
        f"<b>{stats.get('matches', 0)}</b> мэтчей · "
        f"<b>{stats.get('watched', 0)}</b> в архиве · "
        f"<b>{html.escape(dur_str)}</b>"
    )
    videos_json = json.dumps(compact_videos, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    stats_json = json.dumps(stats, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return (
        _STANDALONE_GRID_TEMPLATE
        .replace("__STATIC_STATS__", static_stats)
        .replace("__STATIC_GRID__", _render_static_cards_html(videos))
        .replace("__VIDEOS__", videos_json)
        .replace("__STATS__", stats_json)
    )
