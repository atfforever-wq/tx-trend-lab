"""單一網頁（docs/index.html）：風險燈號、夜盤方向、ON2-D、籌碼、真實成績。只放經驗證或正式採用的資訊。

檔案分工（避免兩個排程同時改同一檔而衝突）：
- daily.py     寫 docs/index.html（內嵌方向判斷與當時的過夜資料）
- overnight.py 寫 docs/monitor.json 的 site 欄位；網頁開啟時會自動讀取最新的 monitor.json
- 舊網址 trend.html、dashboard.html 自動轉到首頁
ON1、ON2、LB1 仍在 ledger/ 背景記錄，不在網頁顯示。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ttl.market_calendar import TW_HOLIDAYS as HOLIDAYS, is_tw_trading as is_trading, next_tw as next_trading  # noqa: E402

DOCS = ROOT / "docs"
CAPITAL = 50000          # Neo 的資金（元），用於換算風險
MULT = 10                # 微台每點 10 元
CHECKPOINT = 250         # ON2-D 第一個檢查點（筆）
TIER_HIST = {"弱": "約 50%", "中": "55%～61%", "強": "68%～75%", "很強": "83%～86%"}


def rj(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def clean(x):
    """NaN／無限大改成 None，否則瀏覽器無法解析 JSON。"""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def on2d_action(r: dict) -> str | None:
    """正式規則 ON2-D 的動作；舊紀錄沒有 on2d_action 欄位時，依同一規則由 on2 與 hmm 推得。"""
    if r.get("on2d_action"):
        return r["on2d_action"]
    o2, hm = r.get("on2"), r.get("hmm") or {}
    if not o2 or "high_vol" not in hm:
        return None
    return o2["action"] if not hm["high_vol"] else "空手"


def night_state(monitor: dict, ledger: Path = ROOT / "ledger") -> dict:
    """過夜規則、風險、籌碼與 ON2-D 成績。"""
    sc = {r["id"]: r for r in rj(ledger / "overnight_scores.jsonl")}
    locks = [r for r in rj(ledger / "overnight.jsonl") if is_trading(r["trade_date"])]
    nights, trades, total, rows = 0, 0, 0, []
    for r in locks:
        act, s = on2d_action(r), sc.get(r["id"])
        pnl = None
        if act and s and s.get("counted"):
            pnl = s.get("on2d_pnl_ntd")
            if pnl is None:
                pnl = (s.get("on2_pnl_ntd") or 0) if act != "空手" else 0
            nights += 1; trades += act != "空手"; total += pnl
        rows.append({"date": r["trade_date"], "action": act, "pnl": pnl, "late": r.get("status") != "locked"})
    cur = locks[-1] if locks else {}
    hm = cur.get("hmm") or {}
    close = (monitor.get("trend") or {}).get("close") or cur.get("close")
    return clean({
        "updated": monitor.get("time"), "close": close, "close_date": (monitor.get("trend") or {}).get("based_on"),
        "high_vol": hm.get("high_vol"), "vol": hm.get("state_daily_vol_pct"),
        "trade_date": cur.get("trade_date"), "action": on2d_action(cur) if cur else None,
        "locked_at": cur.get("locked_at"), "status": cur.get("status"),
        "missing": (cur.get("on2") or {}).get("missing") or [],
        "valid": cur.get("signal_valid"), "reasons": cur.get("block_reasons") or [], "quality": monitor.get("quality"),
        "oi": monitor.get("futures_oi") or {}, "cash": monitor.get("cash_flows_億") or [],
        "nights": nights, "trades": trades, "total": total, "rows": rows[-10:]})


def direction_state(fc: list[dict], scores: list[dict]) -> dict:
    """夜盤方向（v1.3）；當天沒有 v1.3 時以 v1.2 費半備援。"""
    sc = {r["id"]: r for r in scores}
    out = {"cur": None, "counted": 0, "hits": 0, "late": 0, "late_hits": 0, "rows": []}
    by = {}
    for f in fc:
        by.setdefault(f["based_on"], {})[f["version"]] = f
    for b in sorted(by):
        f = by[b].get("v1.3") or by[b].get("v1.2")
        s = sc.get(f["id"])
        out["rows"].append({"date": (s or {}).get("target_date") or f.get("target_date_expected") or next_trading(b),
                            "call": f["call"], "conf": f.get("confidence"), "v": f["version"],
                            "hit": (s or {}).get("hit"), "late": f["status"] != "locked"})
        s3 = sc.get(by[b]["v1.3"]["id"]) if "v1.3" in by[b] else None
        if s3 and s3.get("hit") is not None:
            k = ("counted", "hits") if s3.get("counted") else ("late", "late_hits")
            out[k[0]] += 1; out[k[1]] += bool(s3["hit"])
    if by:
        b = max(by)
        f = by[b].get("v1.3") or by[b].get("v1.2")
        out["cur"] = {**out["rows"][-1], "based_on": b, "prior": f["prior_close"], "expected": f["expected_open"],
                      "move": f.get("night_move_pct"), "sox": f.get("sox_ret_pct"), "locked_at": f["locked_at"],
                      "hist": TIER_HIST.get(f.get("confidence")) if f["version"] == "v1.3" else None}
    out["rows"] = out["rows"][-10:]
    return clean(out)


def write_index(fc, scores, path: Path = DOCS / "index.html", monitor_path: Path = DOCS / "monitor.json", ledger: Path = ROOT / "ledger"):
    mon = json.loads(monitor_path.read_text(encoding="utf-8")) if monitor_path.exists() else {}
    d = {"night": night_state(mon, ledger), "dir": direction_state(fc, scores), "holidays": sorted(HOLIDAYS),
         "capital": CAPITAL, "mult": MULT, "checkpoint": CHECKPOINT}
    path.parent.mkdir(exist_ok=True)
    path.write_text(TEMPLATE.replace("__DATA__", json.dumps(d, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")), encoding="utf-8")


def write_monitor_site(monitor: dict, path: Path = DOCS / "monitor.json", ledger: Path = ROOT / "ledger"):
    m = clean({**{k: v for k, v in monitor.items() if k != "site"}, "site": night_state(monitor, ledger)})
    path.write_text(json.dumps(m, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")


def write_redirect(name: str, docs: Path = DOCS):
    (docs / name).write_text('<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=./">'
                             '<title>已併入首頁</title></head><body><a href="./">已併入首頁，請按這裡</a></body></html>', encoding="utf-8")


TEMPLATE = r"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>台指期每日觀察</title>
<style>
:root{--bg:#f5f6f8;--card:#fff;--ink:#1b2430;--sub:#5d6876;--line:#e2e6eb;--up:#c62f2f;--down:#1d7f4c;--warn:#b45309;--warnbg:#fff4e0}
@media(prefers-color-scheme:dark){:root{--bg:#12161c;--card:#1b212a;--ink:#e8ecf1;--sub:#9ba7b5;--line:#2d3541;--up:#ff7b74;--down:#58c98c;--warn:#f4b45f;--warnbg:#33291a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.65 "Noto Sans TC","Microsoft JhengHei",-apple-system,sans-serif}
main{max-width:860px;margin:0 auto;padding:20px 16px 40px}h1{font-size:22px;margin:0}h2{font-size:15px;margin:0 0 6px;color:var(--sub);font-weight:600}
.sub{color:var(--sub);font-size:14px}.notice{background:var(--warnbg);color:var(--warn);border-radius:8px;padding:9px 13px;margin:14px 0;font-size:15px}
.top{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.top,.two{margin-bottom:12px}.top section,.two section{margin:0}section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px;min-width:0}
.big{font-size:26px;font-weight:700;line-height:1.35}.up{color:var(--up)}.down{color:var(--down)}.warn{color:var(--warn)}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}th,td{padding:6px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}th{color:var(--sub);font-weight:500}.scroll{overflow-x:auto}.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:700px){.top,.two{grid-template-columns:1fr}th,td{padding:6px 3px;font-size:13px}}
</style></head><body><main>
<h1>台指期每日觀察</h1><div class="sub" id="upd"></div>
<div class="notice">目前是紙上交易階段，沒有任何規則通過實單標準。這一頁用來了解風險，不是進出場建議。</div>
<div id="alarm"></div><div class="top"><section id="risk"></section><section id="dir"></section><section id="pos"></section></div>
<div class="two"><section id="oi"></section><section id="cash"></section></div>
<section id="perf"></section><section id="sys"></section>
<div class="sub">資料來源：期交所、證交所、FinMind、Yahoo Finance。研究中的規則只在背景記錄，不在這裡顯示。</div>
</main><script>
const D=__DATA__;
const $=i=>document.getElementById(i),E=x=>String(x??'—').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const N=x=>x==null?'—':Number(x).toLocaleString('en-US'),S=x=>x==null?'—':(x>0?'+':x<0?'−':'')+Math.abs(x).toLocaleString('en-US');
const C=x=>x>0?'up':x<0?'down':'',md=d=>d?d.slice(5).replace('-','/'):'—',tm=t=>t?md(t.slice(0,10))+' '+t.slice(11,16):'—';
const today=()=>new Date(Date.now()+288e5).toISOString().slice(0,10),trading=d=>{const w=new Date(d+'T00:00Z').getUTCDay();return w>0&&w<6&&!D.holidays.includes(d)};
function draw(){const n=D.night,r=D.dir,t=today();
$('upd').textContent='盤後資料更新 '+tm(n.updated)+'｜最近收盤 '+N(n.close)+'（'+md(n.close_date)+'）';
const loss=n.close?Math.round(n.close*D.mult*.05):null;
$('risk').innerHTML='<h2>風險燈號</h2>'+(n.high_vol==null?'<div class="big warn">資料缺漏</div>':'<div class="big '+(n.high_vol?'warn':'')+'">'+(n.high_vol?'高波動':'一般波動')+'</div><div>平均每日波動約 '+E(n.vol)+'%</div>')
+(loss?'<div class="sub">指數若跌 5%，1 口微台約虧 '+N(loss)+' 元，等於 '+N(D.capital)+' 元資金的 '+Math.round(100*loss/D.capital)+'%。</div>':'');
const c=r.cur;let h='<h2>夜盤方向</h2>';
if(!c)h+='<div class="big">等待資料</div>';else{const old=c.date<t||c.hit!=null;
h+='<div class="big '+(old?'':c.call==='偏漲'?'up':c.call==='偏跌'?'down':'')+'">'+E(c.call)+'</div><div>'+md(c.date)+' 收盤與前一日相比'+(old?'（已過，等待下次更新）':'')+'</div><div class="sub">'
+(c.v==='v1.3'?'夜盤 '+S(c.move)+'%，強度「'+E(c.conf)+'」，歷史命中 '+E(c.hist):'夜盤資料暫缺，改用費半 '+S(c.sox)+'%')+'。開盤價通常已反映，開盤後進場沒有優勢。'+(c.late?'開盤後才鎖定，不計分。':'')+'</div>'}
$('dir').innerHTML=h;
const stale=n.trade_date!==t&&trading(t);
$('pos').innerHTML='<h2>過夜規則 ON2-D（紙上）</h2><div class="big'+(n.valid===false?' warn':'')+'">'+(n.valid===false?'禁止操作':E(n.action||'資料缺漏'))+'</div><div>'+md(n.trade_date)+' 晚上'+(stale?'<span class="warn">（今天尚未更新）</span>':'')+'</div><div class="sub">'+tm(n.locked_at)+' 鎖定'+(n.status==='late'?'，太晚，不計分':'')+(n.missing.length?'；缺資料：'+E(n.missing.join('、')):'')+'。'+(n.valid===false?'資料異常：'+E(n.reasons.join('；')):(n.action==='空手'&&n.high_vol?'原因：目前高波動，規則要求空手。':'高波動時一律空手。'))+'</div>';
$('oi').innerHTML='<h2>法人台指期淨部位（口）</h2><div class="scroll"><table><tr><th>身分</th><th>淨部位</th><th>5 日變化</th><th>日期</th></tr>'+(Object.entries(n.oi).map(([k,v])=>'<tr><td>'+E(k)+'</td><td>'+S(v.net_oi)+'</td><td class="'+C(v.chg5)+'">'+S(v.chg5)+'</td><td>'+md(v.date)+'</td></tr>').join('')||'<tr><td colspan="4">資料缺漏</td></tr>')+'</table></div>';
const pick=(o,f)=>{const k=Object.keys(o).filter(f);return k.length?Math.round(10*k.reduce((a,b)=>a+(o[b]||0),0))/10:null};
$('cash').innerHTML='<h2>法人現貨買賣超（億元）</h2><div class="scroll"><table><tr><th>日期</th><th>外資</th><th>投信</th><th>自營商</th></tr>'+(n.cash.map(o=>{const v=[pick(o,k=>k.startsWith('外資')),pick(o,k=>k==='投信'),pick(o,k=>k.startsWith('自營商'))];return '<tr><td>'+E(o.date.slice(4,6)+'/'+o.date.slice(6))+'</td>'+v.map(x=>'<td class="'+C(x)+'">'+S(x)+'</td>').join('')+'</tr>'}).join('')||'<tr><td colspan="4">資料缺漏</td></tr>')+'</table></div>';
const m={};r.rows.forEach(x=>(m[x.date]??={}).d=x);n.rows.forEach(x=>(m[x.date]??={}).n=x);
$('perf').innerHTML='<h2>真實成績（事前鎖定才計分）</h2><p style="margin:4px 0"><b>ON2-D：</b>計分 '+n.nights+' 晚，做多 '+n.trades+' 筆，累計 '+(n.trades?S(n.total):0)+' 元。'+(n.trades<D.checkpoint?'距第一個檢查點還差 '+(D.checkpoint-n.trades)+' 筆。':'')+'</p><p style="margin:4px 0"><b>夜盤方向：</b>'+(r.counted?'計分 '+r.counted+' 天，命中 '+r.hits+' 天。':'還沒有計分紀錄。')+(r.late?'另有 '+r.late+' 天太晚鎖定、不計分（命中 '+r.late_hits+' 天）。':'')+'</p><div class="scroll"><table><tr><th>日期</th><th>夜盤方向</th><th>結果</th><th>ON2-D</th><th>損益</th></tr>'
+Object.keys(m).sort().reverse().slice(0,10).map(d=>{const a=m[d].d,b=m[d].n;return '<tr><td>'+md(d)+'</td><td>'+(a?E(a.call)+(a.v==='v1.2'?'（費半）':''):'—')+'</td><td>'+(!a?'—':a.hit==null?'待計':(a.hit?'對':'錯')+(a.late?'（不計）':''))+'</td><td>'+(b?E(b.action||'未記錄'):'漏鎖定')+'</td><td>'+(!b||!b.action?'—':b.pnl==null?'待計':S(b.pnl))+'</td></tr>'}).join('')+'</table></div>';}
const W=['缺漏','失敗','異常','延遲'];
function sys(h){const q=D.night.quality||{},t=Date.now(),old=h&&h.updated?(t-Date.parse(h.updated))/6e4:null;
const bad=[];if(q.ok===false)bad.push('資料異常，禁止依系統訊號操作');if(h&&h.items)h.items.filter(x=>x.affects&&W.includes(x.state)).forEach(x=>bad.push(x.name+'：'+x.detail));
if(old!=null&&old>180&&trading(today()))bad.push('監控已 '+Math.round(old/60)+' 小時沒有更新');
$('alarm').innerHTML=bad.length?'<div class="notice" role="alert"><b>注意：</b>'+bad.map(E).join('；')+'</div>':'';
const row=(a,b,c,w)=>'<tr><td>'+E(a)+'</td><td class="'+(w?'warn':'')+'">'+E(b)+'</td><td style="white-space:normal;text-align:left">'+E(c)+'</td></tr>';
let r=(h&&h.items||[]).map(x=>row(x.name,x.state,x.detail,W.includes(x.state))).join('');
Object.entries(q.second||{}).forEach(([k,v])=>r+=row(k+' 第二來源',v.state,v.by,v.state!=='一致'));
(q.issues||[]).filter(i=>i.level!=='info'&&i.code!=='second').forEach(i=>r+=row(i.src,i.level==='block'?'異常':'注意',i.msg,1));
$('sys').innerHTML='<h2>資料與排程狀態</h2><div class="sub">'+(h&&h.updated?'監控更新 '+tm(h.updated)+'。':'監控狀態尚未產生。')+'提醒由 GitHub 排程執行，會延遲，不是即時監控。</div><div class="scroll"><table><tr><th>項目</th><th>狀態</th><th style="text-align:left">說明</th></tr>'+(r||row('—','等待','下次排程後產生',0))+'</table></div>'}
draw();let H=null;sys(H);
fetch('health.json?t='+Date.now()).then(x=>x.ok?x.json():null).then(j=>{H=j;sys(H)}).catch(()=>{});
fetch('monitor.json?t='+Date.now()).then(x=>x.ok?x.json():null).then(j=>{if(j&&j.site&&(j.site.updated||'')>=(D.night.updated||'')){D.night=j.site;draw();sys(H)}}).catch(()=>{});
</script></body></html>"""
