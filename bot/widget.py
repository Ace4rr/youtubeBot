"""Self-contained Telegram widget-sandbox HTML & compact payload generator."""

from __future__ import annotations

import json
import zlib
from typing import Any

from .youtube import format_duration

MAX_WIDGET_RAW_BYTES = 32768
MAX_WIDGET_ZLIB_BYTES = 4096
MAX_QUERY_ANSWER_BYTES = 1024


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
        payload = {"f": filter_key, "i": 0, "n": 0}
        return _encode_json_compact(payload)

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
            "bg": str(v.get("bg_color") or "#1e293b"),
        }
        if dur:
            obj["d"] = dur
        if note and n_lim > 0:
            obj["nt"] = _trim_utf8(note, n_lim)
        if include_thumb and thumb:
            obj["th"] = thumb
        return obj

    # Try progressively tighter text limits before ever dropping the thumbnail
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

    # Final ultra-safe fallback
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
        "bg": "#1e293b",
    }
    return _encode_json_compact(minimal)


_WIDGET_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{
--bg:var(--tg-theme-bg-color,#17212b);
--sec:var(--tg-theme-secondary-bg-color,#232e3c);
--tx:var(--tg-theme-text-color,#f5f5f5);
--ht:var(--tg-theme-hint-color,#8b9bb4);
--ac:var(--tg-theme-button-color,#3390ec);
--at:var(--tg-theme-button-text-color,#ffffff);
}
body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;background:var(--bg);color:var(--tx);padding:10px;font-size:13px;line-height:1.35}
.tabs{display:flex;gap:4px;overflow-x:auto;margin-bottom:8px;scrollbar-width:none}
.tab{border:none;border-radius:12px;padding:5px 9px;font-size:11px;font-weight:600;background:var(--sec);color:var(--ht);white-space:nowrap;cursor:pointer}
.tab.on{background:var(--ac);color:var(--at)}
.pv{position:relative;width:100%;aspect-ratio:16/9;border-radius:10px;overflow:hidden;background:var(--sec);margin-bottom:8px;cursor:pointer}
.pv img{width:100%;height:100%;object-fit:cover;display:block}
.pvf{width:100%;height:100%;display:flex;align-items:center;justify-content:center;font-size:28px}
.bdg{position:absolute;font-size:11px;font-weight:700;padding:2px 6px;border-radius:6px;background:rgba(0,0,0,.72);color:#fff}
.dur{right:6px;bottom:6px}
.idx{left:6px;bottom:6px}
.mtc{left:6px;top:6px;background:#e11d48}
.ply{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:44px;height:30px;border-radius:8px;background:rgba(220,38,38,.92);color:#fff;display:flex;align-items:center;justify-content:center;font-size:14px}
.tt{font-size:14px;font-weight:700;margin-bottom:3px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mt{font-size:11px;color:var(--ht);margin-bottom:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nt{font-size:12px;background:var(--sec);padding:5px 8px;border-radius:7px;margin-bottom:8px;color:var(--tx);word-break:break-word}
.row{display:flex;gap:5px;margin-bottom:6px}
.btn{flex:1;border:none;border-radius:9px;padding:8px 4px;font-size:12px;font-weight:600;background:var(--sec);color:var(--tx);cursor:pointer;text-align:center}
.btn.nav{flex:0 0 38px}
.btn.lk{background:#be123c;color:#fff}
.btn.go{flex:1.4;background:var(--ac);color:var(--at)}
.btn.dn{background:#15803d;color:#fff}
.sub{display:flex;gap:5px}
.sub .btn{padding:6px;font-size:11px;color:var(--ht)}
.sub .btn.warn{background:#b91c1c;color:#fff}
.emp{text-align:center;padding:36px 12px;color:var(--ht)}
.emp b{display:block;font-size:15px;color:var(--tx);margin-bottom:4px}
.ld{opacity:.55}
</style>
</head>
<body>
<div id="app"></div>
<script>
var S=__INIT__;
var B=0,D=0,E="";
var F=[["all","Все"],["match","💕 Мэтчи"],["short","⚡ <20м"],["long","🍿 20+м"],["watched","✅ Архив"]];
var H=function(s){return String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;")};
function R(){
var a=document.getElementById("app"),o='<div class="tabs">';
for(var k=0;k<F.length;k++){var f=F[k];o+='<button class="tab'+(S.f===f[0]?" on":"")+'" data-a="f" data-v="'+f[0]+'">'+f[1]+"</button>"}
o+="</div>";
if(!S.n){
o+='<div class="emp"><b>Пока пусто</b>Пришли боту ссылку на YouTube, чтобы добавить видео</div>';
if(S.f!=="all")o+='<div class="row"><button class="btn" data-a="f" data-v="all">Показать все</button></div>';
a.innerHTML=o;return;
}
var bg=S.bg||"#1e293b";
o+='<div class="pv'+(B?" ld":"")+'" data-a="o">';
if(S.th)o+='<img src="data:image/jpeg;base64,'+S.th+'">';
else o+='<div class="pvf" style="background:linear-gradient(135deg,'+H(bg)+',#0f172a)">🎬</div>';
o+='<div class="ply">▶</div>';
if(S.m)o+='<span class="bdg mtc">💕 МЭТЧ</span>';
o+='<span class="bdg idx">'+(S.i+1)+"/"+S.n+"</span>";
if(S.d)o+='<span class="bdg dur">'+H(S.d)+"</span>";
o+='</div><div class="tt">'+H(S.t)+"</div>";
o+='<div class="mt">'+H(S.c)+(S.w?" • от "+H(S.w):"")+"</div>";
if(S.nt)o+='<div class="nt">💬 '+H(S.nt)+"</div>";
o+='<div class="row">';
o+='<button class="btn nav" data-a="p">◀</button>';
o+='<button class="btn'+(S.l?" lk":"")+'" data-a="l">'+(S.l?"❤️ Ждём":"🤍 Хочу")+"</button>";
o+='<button class="btn go" data-a="o">▶ Смотреть</button>';
o+='<button class="btn nav'+(S.s?" dn":"")+'" data-a="w">'+(S.s?"↩️":"✅")+"</button>";
o+='<button class="btn nav" data-a="n">▶</button>';
o+="</div><div class='sub'>";
o+='<button class="btn" data-a="r">🎲 Рулетка</button>';
o+='<button class="btn'+(D?" warn":"")+'" data-a="x">'+(D?"Точно удалить?":"🗑 Удалить")+"</button>";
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
},function(err){B=0;E="Ошибка связи";R()});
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


def render_widget_html(initial_payload_json: str) -> str:
    """Render self-contained widget-sandbox HTML within 32KB raw / 4KB zlib limits."""
    safe_json = initial_payload_json.replace("</", "<\\/")
    html = _WIDGET_TEMPLATE.replace("__INIT__", safe_json)

    raw_bytes = html.encode("utf-8")
    compressed = zlib.compress(raw_bytes, 9)
    if len(raw_bytes) <= MAX_WIDGET_RAW_BYTES and len(compressed) <= MAX_WIDGET_ZLIB_BYTES:
        return html

    # If initial thumbnail pushed compressed size above 4KB, strip initial thumbnail
    obj = json.loads(initial_payload_json)
    obj.pop("th", None)
    fallback_json = _encode_json_compact(obj).replace("</", "<\\/")
    return _WIDGET_TEMPLATE.replace("__INIT__", fallback_json)
