#!/usr/bin/env python3
"""XAUUSD Echtzeit-News-Sentiment. Nur Python 3.8+, keine Pakete nötig.
Start:  python3 xauusd_news.py   ->   http://localhost:8000
"""
import os, base64, hmac, json, re, threading, time, html, statistics, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
from datetime import datetime, timezone

PORT = int(os.environ.get("PORT", 8000))            # Cloud-Hoster setzen PORT selbst
HOST = "0.0.0.0" if "PORT" in os.environ else "127.0.0.1"
PASSWORD = os.environ.get("ACCESS_PASSWORD", "")     # optional: Passwortschutz
REFRESH_SECONDS = 60       # wie oft neu geladen wird
MAX_AGE_HOURS = 96         # ältere News werden ignoriert
HALF_LIFE_HOURS = 6        # neuere News zählen stärker

def gnews(q):
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q + " when:4d", "hl": "en-US", "gl": "US", "ceid": "US:en"})

# (Name, URL, muss_Gold_Bezug_haben)
FEEDS = [
    ("GoogleNews Gold", gnews("gold price OR XAUUSD"), False),
    ("GoogleNews Fed/USD", gnews("Fed rate OR dollar index OR Treasury yields gold"), False),
    ("GoogleNews Geopolitik", gnews("gold safe haven geopolitical OR central bank gold buying"), False),
    ("FXStreet", "https://www.fxstreet.com/rss/news", True),
    ("Investing.com", "https://www.investing.com/rss/news_11.rss", True),
]
RELEVANT = re.compile(r"gold|xau|bullion|fed\b|fomc|powell|dollar|dxy|yield|treasur|inflation|cpi|pce|"
                      r"nfp|payroll|rate (cut|hike)|safe.haven|central bank|tariff|geopolit", re.I)

# (Regex, Gewicht)  + = bullish für Gold, - = bearish für Gold
RULES = [
    (r"gold (price )?(rises|rallies|jumps|surges|climbs|gains|hits record|record high|advances|extends gains)", 3),
    (r"gold (price )?(falls|drops|slips|slides|tumbles|declines|retreats|extends losses|sinks|slumps)", -3),
    (r"(rate cut|rate cuts|cuts rates|dovish|easing|rate-cut bets|lower rates)", 2),
    (r"(rate hike|rate hikes|hawkish|higher for longer|tightening)", -2),
    (r"(dollar|usd|dxy|greenback)\s+(weakens|falls|slides|drops|slumps|declines|retreats|softens)", 2),
    (r"(dollar|usd|dxy|greenback)\s+(strengthens|rises|jumps|surges|climbs|gains|rallies|firms)", -2),
    (r"(yields?|treasury yields?)\s+(fall|drop|slide|decline|retreat|tumble)", 2),
    (r"(yields?|treasury yields?)\s+(rise|jump|surge|climb|spike|rally)", -2),
    (r"(safe.haven|geopolitical|war|conflict|escalat|tensions|crisis|sanctions)", 2),
    (r"(ceasefire|de-escalat|peace deal|truce)", -1),
    (r"central banks? (buy|buying|purchases?|accumulat)", 2),
    (r"(etf inflows?|gold etf.*(inflow|buy)|holdings rise)", 2),
    (r"(etf outflows?|holdings fall|etf.*outflow)", -2),
    (r"(inflation (rises|accelerates|hotter|higher)|hot cpi|hotter[- ]than[- ]expected)", -1),
    (r"(inflation (cools|slows|eases|falls)|cooler[- ]than[- ]expected|soft cpi)", 1),
    (r"(weak|soft|disappointing|misses?|slowing|contracts?).{0,25}(jobs|payrolls|nfp|data|gdp|retail sales|employment)", 2),
    (r"(strong|robust|beats?|hot|solid).{0,25}(jobs|payrolls|nfp|gdp|retail sales|employment)", -2),
    (r"(risk[- ]on|stocks? (rally|surge|record))", -1),
    (r"(risk[- ]off|stocks? (tumble|plunge|sell.?off|slump))", 1),
    (r"(bullish|upside|breakout)", 1),
    (r"(bearish|downside|breakdown|sell.?off)", -1),
    (r"(tariffs?|trade war)", 1),
]
RULES = [(re.compile(p, re.I), w) for p, w in RULES]

ALL_NEWS = []
STATE = {"items": [], "score": 0, "bias": "neutral", "updated": None, "errors": []}
LOCK = threading.Lock()

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (xauusd-news)"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return r.read()

def parse(name, url, need_rel):
    root = ET.fromstring(fetch(url))
    out = []
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        src = it.findtext("source") or name
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate"))
            if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if not title or (need_rel and not RELEVANT.search(title)):
            continue
        out.append({"title": title, "link": link, "source": src, "time": dt})
    return out

def score(title):
    s, hits = 0, []
    for rx, w in RULES:
        if rx.search(title):
            s += w; hits.append(w)
    return max(-5, min(5, s))

def refresh():
    seen, items, errors = set(), [], []
    now = datetime.now(timezone.utc)
    for name, url, rel in FEEDS:
        try:
            for n in parse(name, url, rel):
                key = re.sub(r"\W+", "", n["title"].lower())[:70]
                age = (now - n["time"]).total_seconds() / 3600
                if key in seen or age > MAX_AGE_HOURS or age < -1:
                    continue
                seen.add(key)
                n["score"] = score(n["title"])
                n["age"] = age
                items.append(n)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}")
    items.sort(key=lambda x: x["time"], reverse=True)
    num = den = 0.0
    for n in items:
        wgt = 0.5 ** (n["age"] / HALF_LIFE_HOURS)
        num += n["score"] * wgt
        den += wgt if n["score"] else 0
    total = max(-100, min(100, round(100 * num / (den * 5 + 3) * 1.8))) if den else 0
    bias = "bullish" if total > 12 else "bearish" if total < -12 else "neutral"
    out = [{"title": n["title"], "link": n["link"], "source": n["source"],
            "time": n["time"].isoformat(), "score": n["score"]} for n in items[:80]]
    with LOCK:
        ALL_NEWS[:] = [{"title": n["title"], "link": n["link"], "source": n["source"],
                        "ts": n["time"].timestamp(), "score": n["score"]} for n in items]
        STATE.update(items=out, score=total, bias=bias, errors=errors,
                     updated=datetime.now().strftime("%d.%m.%Y %H:%M:%S"))

def loop():
    while True:
        try: refresh()
        except Exception as e: STATE["errors"] = [str(e)]
        time.sleep(REFRESH_SECONDS)


# ---------------- Kurs-Daten & Bewegungs-Erkennung ----------------
IV = {"1m": ("1m", "1d", 60), "5m": ("5m", "3d", 300), "15m": ("15m", "5d", 900), "1h": ("60m", "1mo", 3600)}
SYMBOLS = ["XAUUSD=X", "GC=F"]   # Spot, sonst Gold-Future als Ersatz
PRICE_CACHE = {}

def fetch_prices(iv):
    key = iv
    c = PRICE_CACHE.get(key)
    if c and time.time() - c[0] < 25:
        return c[1]
    yi, rng, _ = IV[iv]
    last_err = "keine Daten"
    for sym in SYMBOLS:
        try:
            url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
                   f"?interval={yi}&range={rng}&includePrePost=false")
            r = json.loads(fetch(url))["chart"]["result"][0]
            ts, q = r["timestamp"], r["indicators"]["quote"][0]
            candles = []
            for i, t in enumerate(ts):
                o, h, l, cl = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                if None in (o, h, l, cl): continue
                candles.append({"time": t, "open": o, "high": h, "low": l, "close": cl})
            if len(candles) > 30:
                res = (sym, candles)
                PRICE_CACHE[key] = (time.time(), res)
                return res
        except Exception as e:
            last_err = f"{sym}: {type(e).__name__}"
    raise RuntimeError(last_err)

def detect(candles, k):
    bodies = [abs(c["close"] - c["open"]) for c in candles]
    cur, groups = None, []
    for i in range(20, len(candles)):
        avg = sum(bodies[i - 20:i]) / 20
        if avg > 0 and bodies[i] > k * avg and bodies[i] > 0.0003 * candles[i]["close"]:
            d = 1 if candles[i]["close"] > candles[i]["open"] else -1
            if cur and cur["dir"] == d and i - cur["end"] <= 2:
                cur["end"] = i
            else:
                if cur: groups.append(cur)
                cur = {"dir": d, "start": i, "end": i, "avg": avg}
    if cur: groups.append(cur)
    ev = []
    for g in groups:
        a, b = candles[g["start"]], candles[g["end"]]
        move = b["close"] - a["open"]
        if abs(move) < 2.4 * k * g["avg"]:
            continue
        ev.append({"start": a["time"], "end": b["time"], "dir": g["dir"], "move": round(move, 2),
                   "pct": round(100 * move / a["open"], 3), "from": a["open"], "to": b["close"]})
    return ev

def match_news(ev, iv_sec):
    before, after = max(3600, 6 * iv_sec), 1200
    lo, hi = ev["start"] - before, ev["end"] + after
    cands = []
    with LOCK: pool = list(ALL_NEWS)
    for n in pool:
        if lo <= n["ts"] <= hi:
            aligned = n["score"] * ev["dir"]
            cands.append((aligned > 0, abs(n["score"]), -abs(n["ts"] - ev["start"]), aligned, n))
    cands.sort(key=lambda x: x[:3], reverse=True)
    out = []
    for _, _, _, aligned, n in cands[:3]:
        out.append({"title": n["title"], "link": n["link"], "source": n["source"],
                    "delta_min": round((n["ts"] - ev["start"]) / 60),
                    "fit": "passt" if aligned > 0 else "gegenläufig" if aligned < 0 else "neutral"})
    return out

def chart_data(iv, k):
    sym, candles = fetch_prices(iv)
    events = detect(candles, k)
    oldest_news = min((n["ts"] for n in ALL_NEWS), default=None)
    for e in events:
        e["news"] = match_news(e, IV[iv][2])
        e["no_news_data"] = oldest_news is None or e["start"] < oldest_news
    events.reverse()
    return {"symbol": sym, "candles": candles, "events": events[:25]}

PAGE = """<!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>XAUUSD News + Chart</title>
<script src="https://unpkg.com/lightweight-charts@4.1.3/dist/lightweight-charts.standalone.production.js"></script>
<style>
:root{--bg:#14130f;--card:#1e1c16;--tx:#f1ede0;--mut:#a39d8a;--bd:#38342a;--gold:#e3b341;--bull:#3ecf8e;--bear:#ff6b5b;--neu:#9a9482}
@media(prefers-color-scheme:light){:root{--bg:#f6f4ee;--card:#fff;--tx:#1d1b16;--mut:#6f6a5c;--bd:#e4dfd0;--gold:#b8860b;--bull:#13815b;--bear:#c0392b;--neu:#7a7565}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font-family:-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:980px;margin:0 auto;padding:16px}h1{font-size:20px;margin:0 0 4px}h1 span{color:var(--gold)}h2{font-size:15px;margin:0 0 8px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:16px;margin:12px 0}
.big{font-size:34px;font-weight:700;text-align:center}.bullish{color:var(--bull)}.bearish{color:var(--bear)}.neutral{color:var(--neu)}
.bar{position:relative;height:12px;border-radius:6px;background:linear-gradient(90deg,var(--bear),var(--neu),var(--bull));margin:12px 0 4px}
.pin{position:absolute;top:-4px;width:6px;height:20px;border-radius:3px;background:var(--tx);transform:translateX(-50%);transition:left .5s}
.sc{display:flex;justify-content:space-between;font-size:11px;color:var(--mut)}
.it{border-left:4px solid var(--neu);padding:2px 0 2px 12px;margin:14px 0}.it.bullish{border-color:var(--bull)}.it.bearish{border-color:var(--bear)}
a{color:var(--tx)}.it a{text-decoration:none;font-weight:600}.it a:hover{text-decoration:underline}
.m{font-size:12px;color:var(--mut);margin-top:3px}.tag{font-size:11px;font-weight:700;border:1px solid currentColor;border-radius:99px;padding:1px 8px;margin-right:6px}
.sub{color:var(--mut);font-size:12px}.row{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:8px}
button,select{font:inherit;font-size:13px;padding:6px 12px;border-radius:8px;border:1px solid var(--bd);background:var(--bg);color:var(--tx);cursor:pointer}
button.on{background:var(--gold);border-color:var(--gold);color:#fff;font-weight:600}
#chart{width:100%;height:400px}
.ev{border:1px solid var(--bd);border-left-width:5px;border-radius:10px;padding:10px 12px;margin:10px 0}
.ev.bullish{border-left-color:var(--bull)}.ev.bearish{border-left-color:var(--bear)}.ev.flash{outline:2px solid var(--gold)}
.ev .n{font-size:13px;margin:6px 0 0 0}.ev .n a{font-weight:600;text-decoration:none}.ev .n a:hover{text-decoration:underline}
</style></head><body><main>
<h1><span>XAU/USD</span> Chart + News</h1><div class="sub" id="up">Lade ...</div>

<div class="card"><div class="big neutral" id="b">-</div>
<div class="bar"><div class="pin" id="p" style="left:50%"></div></div>
<div class="sc"><span>Bearish -100</span><span id="s">0</span><span>Bullish +100</span></div></div>

<div class="card"><div class="row" id="ctl"></div>
<div class="sub" id="sym" style="margin-bottom:6px"></div><div id="chart"></div></div>

<div class="card"><h2>Pushes &amp; Dumps: moegliche Ausloeser</h2>
<div class="sub">Pfeile im Chart = auffaellig starke Bewegung. Die News-Zuordnung ist eine zeitliche Naehe, kein Beweis fuer Ursache.</div>
<div id="evs"></div></div>

<div class="card"><h2>Alle aktuellen News</h2><div id="l"></div></div>
<div class="sub">Regelbasierte Stichwort-Bewertung, keine Anlageberatung.</div>

<script>
var IVS=['1m','5m','15m','1h'],KS=[['Hoch',2],['Mittel',2.5],['Niedrig',3.5]];
var iv='5m',kv=2.5,first=true,chart,series,events=[];
function css(n){return getComputedStyle(document.documentElement).getPropertyValue(n).trim()}
function off(t){return t-new Date().getTimezoneOffset()*60}
function fmt(t){return new Date(t*1000).toLocaleString('de-DE',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'})}
function el(tag,cls,txt){var e=document.createElement(tag);if(cls)e.className=cls;if(txt!==undefined)e.textContent=txt;return e}
function safeLink(a,u){if(/^https?:\\/\\//.test(u)){a.href=u;a.target='_blank';a.rel='noopener'}}

function buildCtl(){
 var c=document.getElementById('ctl');c.textContent='';
 IVS.forEach(function(x){var b=el('button',x===iv?'on':'',x);b.onclick=function(){iv=x;first=true;buildCtl();loadChart()};c.append(b)});
 var s=el('select');KS.forEach(function(k){var o=el('option','',  'Empfindlichkeit: '+k[0]);o.value=k[1];if(k[1]===kv)o.selected=true;s.append(o)});
 s.onchange=function(){kv=parseFloat(s.value);loadChart()};c.append(s);
}
function initChart(){
 var box=document.getElementById('chart');
 chart=LightweightCharts.createChart(box,{width:box.clientWidth,height:400,
  layout:{background:{color:'transparent'},textColor:css('--tx')},
  grid:{vertLines:{color:css('--bd')},horzLines:{color:css('--bd')}},
  rightPriceScale:{borderColor:css('--bd')},timeScale:{borderColor:css('--bd'),timeVisible:true,secondsVisible:false}});
 series=chart.addCandlestickSeries({upColor:css('--bull'),downColor:css('--bear'),borderVisible:false,
  wickUpColor:css('--bull'),wickDownColor:css('--bear'),priceFormat:{type:'price',precision:2,minMove:0.01}});
 window.addEventListener('resize',function(){chart.applyOptions({width:box.clientWidth})});
 chart.subscribeClick(function(p){
  if(!p.time)return;var best=null,bd=1e12;
  events.forEach(function(e,i){var d=Math.abs(off(e.start)-p.time);if(d<bd){bd=d;best=i}});
  if(best!==null&&bd<3*3600){var n=document.getElementById('evs').children[best];
   if(n){n.scrollIntoView({behavior:'smooth',block:'center'});n.classList.add('flash');setTimeout(function(){n.classList.remove('flash')},1800)}}
 });
}
async function loadChart(){
 try{
  var r=await fetch('/api/chart?iv='+iv+'&k='+kv);var d=await r.json();
  if(d.error){document.getElementById('sym').textContent='Kursdaten nicht verfuegbar: '+d.error;return}
  document.getElementById('sym').textContent='Quelle: Yahoo Finance ('+d.symbol+(d.symbol==='GC=F'?', Gold-Future als Ersatz fuer Spot':'')+')';
  if(!chart)initChart();
  series.setData(d.candles.map(function(c){return{time:off(c.time),open:c.open,high:c.high,low:c.low,close:c.close}}));
  events=d.events;
  var mk=events.slice().sort(function(a,b){return a.start-b.start}).map(function(e){
   return{time:off(e.start),position:e.dir>0?'belowBar':'aboveBar',color:e.dir>0?css('--bull'):css('--bear'),
    shape:e.dir>0?'arrowUp':'arrowDown',text:(e.move>0?'+':'')+e.move.toFixed(1)}});
  series.setMarkers(mk);if(first){chart.timeScale().fitContent();first=false}
  renderEvents();
 }catch(e){document.getElementById('sym').textContent='Chart-Fehler: '+e}
}
function renderEvents(){
 var box=document.getElementById('evs');box.textContent='';
 if(!events.length){box.append(el('div','sub','Keine auffaelligen Bewegungen im Zeitraum (Empfindlichkeit erhoehen?).'));return}
 events.forEach(function(e){
  var c=e.dir>0?'bullish':'bearish';var d=el('div','ev '+c);
  var h=el('b','',(e.dir>0?'PUSH ':'DUMP ')+(e.move>0?'+':'')+e.move.toFixed(2)+' $ ('+(e.pct>0?'+':'')+e.pct+'%)');
  h.style.color='var(--'+(e.dir>0?'bull':'bear')+')';
  d.append(h,el('div','m',fmt(e.start)+(e.end!==e.start?' - '+fmt(e.end):'')+' | '+e.from.toFixed(2)+' -> '+e.to.toFixed(2)));
  if(e.news.length){
   e.news.forEach(function(n){
    var p=el('div','n');var a=el('a','',n.title);safeLink(a,n.link);
    var dm=n.delta_min<0?Math.abs(n.delta_min)+' Min. vorher':n.delta_min+' Min. nachher';
    p.append(el('span','tag '+(n.fit==='passt'?c:'neutral'),n.fit),a,el('span','m',' '+n.source+' | '+dm));d.append(p)});
  }else{
   d.append(el('div','m',e.no_news_data?'Fuer diesen Zeitpunkt sind keine News geladen.':'Keine passende News gefunden: vermutlich Orderflow, Liquiditaet, Technik oder Daten ohne Schlagzeile.'));
  }
  box.append(d)});
}
async function loadNews(){
 try{
  var d=await (await fetch('/api/news')).json();
  var b=document.getElementById('b');b.textContent=d.bias.toUpperCase()+' ('+(d.score>0?'+':'')+d.score+')';b.className='big '+d.bias;
  document.getElementById('p').style.left=((d.score+100)/2)+'%';document.getElementById('s').textContent=d.score;
  document.getElementById('up').textContent='News-Stand: '+(d.updated||'...')+(d.errors.length?'  Warnung: '+d.errors.join(', '):'');
  var l=document.getElementById('l');l.textContent='';
  d.items.forEach(function(n){
   var c=n.score>0?'bullish':n.score<0?'bearish':'neutral';var e=el('div','it '+c);
   var a=el('a','',n.title);safeLink(a,n.link);var m=el('div','m');
   m.append(el('span','tag '+c,c.toUpperCase()+(n.score?' '+(n.score>0?'+':'')+n.score:'')),n.source+' | '+new Date(n.time).toLocaleString('de-DE'));
   e.append(a,m);l.append(e)});
  if(!d.items.length)l.textContent='Noch keine News geladen ...';
 }catch(e){document.getElementById('up').textContent='Verbindung zum Server fehlt'}
}
buildCtl();loadNews();loadChart();setInterval(loadNews,30000);setInterval(loadChart,30000);
</script></main></body></html>"""

class H(BaseHTTPRequestHandler):
    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        if not PASSWORD:
            return True
        try:
            raw = base64.b64decode(self.headers.get("Authorization", "").split(" ", 1)[1]).decode()
            return hmac.compare_digest(raw.split(":", 1)[1], PASSWORD)
        except Exception:
            return False

    def do_GET(self):
        if not self._authorized():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="XAUUSD"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api/news":
            with LOCK: body = json.dumps(STATE).encode()
            self._send(body, "application/json")
        elif u.path == "/api/chart":
            iv = q.get("iv", ["5m"])[0]
            if iv not in IV: iv = "5m"
            try: k = min(6.0, max(1.5, float(q.get("k", ["2.5"])[0])))
            except ValueError: k = 2.5
            try: data = chart_data(iv, k)
            except Exception as e: data = {"error": str(e)}
            self._send(json.dumps(data).encode(), "application/json")
        else:
            self._send(PAGE.encode(), "text/html; charset=utf-8")

    def log_message(self, *a): pass

if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), H)
    try:
        import ui                      # nur in Pythonista (iPhone) vorhanden
        try:
            import console; console.set_idle_timer_disabled(True)   # Display bleibt an
        except Exception:
            pass
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        v = ui.WebView(name="XAUUSD News")
        v.load_url(f"http://localhost:{PORT}")
        v.present("fullscreen")
    except ImportError:
        print(f"XAUUSD News + Chart laeuft auf http://localhost:{PORT}  (Beenden mit Strg+C)")
        srv.serve_forever()
