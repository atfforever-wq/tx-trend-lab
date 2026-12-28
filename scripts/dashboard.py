"""台指投資儀表板：產生 docs/dashboard.html（GitHub Pages 靜態頁，資料內嵌）。

內容：今晚判斷、關鍵指標、台指期日 K＋均線、期貨法人淨部位、國際指標、策略績效（研究回測＋前瞻實績）、
各版本台帳、因素體檢、提醒紀錄。資料抓不到時改用 repo 內的歷史檔，頁面會標示資料日期。
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from ttl import data  # noqa: E402

TPE = timezone(timedelta(hours=8))
OUT = ROOT / "docs" / "dashboard.html"


def rj(p: Path) -> list:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def tx_series(tx: pd.DataFrame, n: int = 260) -> dict:
    t = tx.copy()
    shift = t["close"] - t["raw_close"]
    for k in ("open", "high", "low", "close"):
        t["r" + k] = t[k] - shift
    c = t["close"]
    last_shift = float(shift.iloc[-1])
    mas = {f"ma{w}": (c.rolling(w).mean() - last_shift) for w in (20, 60, 200)}
    t = t.tail(n)
    candles = [{"time": d, "open": round(o), "high": round(h), "low": round(lo), "close": round(cl)}
               for d, o, h, lo, cl in zip(t["date"], t["ropen"], t["rhigh"], t["rlow"], t["rclose"])]
    # 均線以最新合約價位顯示（換月調整後連續），與 K 線同一條價格軸
    k_shift = (t["rclose"] - (t["close"] - last_shift)).round().values
    out = {"candles": candles}
    for k, s in mas.items():
        s = s.loc[t.index] + k_shift
        out[k] = [{"time": d, "value": round(float(v))} for d, v in zip(t["date"], s) if np.isfinite(v)]
    return out


def chips_history() -> pd.DataFrame:
    try:
        from fetch_chips import get
        start = (datetime.now(TPE) - timedelta(days=420)).strftime("%Y-%m-%d")
        f = get("TaiwanFuturesInstitutionalInvestors", "TX", start, datetime.now(TPE).strftime("%Y-%m-%d"))
        if len(f):
            return f
    except Exception as e:
        print("法人期貨下載失敗，改用歷史檔", e)
    return pd.read_csv(ROOT / "data" / "chips_fut_inst.csv")


def chips_series(f: pd.DataFrame) -> dict:
    out = {}
    for who in ("外資", "投信", "自營商"):
        x = f[f["institutional_investors"] == who].sort_values("date").tail(260)
        net = x["long_open_interest_balance_volume"] - x["short_open_interest_balance_volume"]
        out[who] = [{"time": d, "value": int(v)} for d, v in zip(x["date"], net)]
    return out


def global_series() -> dict:
    out = {}
    for sym, name, f in (("^SOX", "費城半導體", "sox"), ("^VIX", "VIX 恐慌指數", "vix"), ("TWD=X", "美元兌台幣", None),
                         ("^IXIC", "那斯達克", "nasdaq")):
        s = None
        try:
            from ttl.sources import yahoo
            s = yahoo.fetch_daily(sym, "1y")[["date", "close"]]
        except Exception as e:
            print(sym, "下載失敗", e)
        if (s is None or s.empty) and f and (ROOT / "data" / f"{f}.csv").exists():
            s = pd.read_csv(ROOT / "data" / f"{f}.csv")[["date", "close"]].tail(250)
        if s is not None and len(s):
            out[name] = [{"time": str(d)[:10], "value": round(float(v), 2)} for d, v in zip(s["date"], s["close"])]
    return out


def research_curves() -> dict:
    """研究回測（2018-07 起，占一口合約價值的累積報酬 %）：每天都做／ON1／ON2。"""
    try:
        import review
        X = review.load()
    except Exception as e:
        print("研究資料載入失敗", e)
        return {}
    s = ((X.fi5 > 5000).astype(int) + (X.it5 > 3000).astype(int) + (X.vix > 25).astype(int)
         + (X.sox < -0.02).astype(int) - (X.sox > 0.02).astype(int))
    m2 = (s >= 1) | (X.up.astype(bool) & (s >= 0))
    out = {}
    for nm, m in (("每天都過夜做多", pd.Series(True, index=X.index)), ("ON1 只看趨勢", X.up.astype(bool)), ("ON2 綜合判斷", m2)):
        r = (X.on.where(m, 0) * 100).cumsum()
        r = r.iloc[::3]   # 每 3 天取一點，減少頁面大小
        out[nm] = [{"time": d.strftime("%Y-%m-%d"), "value": round(float(v), 1)} for d, v in r.items()]
    stats = []
    for nm, m in (("每天都過夜做多", pd.Series(True, index=X.index)), ("ON1 只看趨勢", X.up.astype(bool)), ("ON2 綜合判斷", m2)):
        r = X.on.where(m, 0)
        row = {"name": nm}
        for a, b in (("2018-07", "2021"), ("2022", "2023"), ("2024", "2099")):
            z = r[a:b]
            eq = z.cumsum()
            row[a[:4]] = {"ann": round(100 * z.sum() / max(len(z) / 245, 0.1), 1), "dd": round(100 * float((eq - eq.cummax()).min()), 1),
                          "n": int(m[a:b].sum())}
        stats.append(row)
    return {"curves": out, "stats": stats, "until": X.index.max().strftime("%Y-%m-%d")}


def ledger_rows() -> list:
    locks = rj(ROOT / "ledger" / "overnight.jsonl")
    sc = {r["id"]: r for r in rj(ROOT / "ledger" / "overnight_scores.jsonl")}
    lb = {r["date"]: r for r in rj(ROOT / "ledger" / "laoba_v2.jsonl")}
    rows = []
    for r in locks[-40:]:
        s = sc.get(r["id"], {})
        o2 = r.get("on2") or {}
        hm = r.get("hmm") or {}
        on2d = o2.get("action") if o2 and not hm.get("high_vol", True) else ("空手" if o2 else "—")
        rows.append({"date": r["trade_date"], "on1": r["action"], "on2": o2.get("action", "—"), "score": o2.get("score", "—"),
                     "on2d": on2d, "pnl1": s.get("pnl_ntd"), "pnl2": s.get("on2_pnl_ntd"),
                     "lb1": (lb.get(r["trade_date"]) or {}).get("ntd")})
    return rows


def main():
    tx = data.load(refresh=True)
    now = datetime.now(TPE)
    mon = json.loads((ROOT / "docs" / "monitor.json").read_text(encoding="utf-8")) if (ROOT / "docs" / "monitor.json").exists() else {}
    locks = rj(ROOT / "ledger" / "overnight.jsonl")
    cur = locks[-1] if locks else {}
    preview = {}
    try:
        import overnight as O
        st = O.trend_state(tx)
        fs = O.factor_score(mon) if mon else {"score": None, "items": [], "missing": []}
        hm = O.hmm_high_vol(tx)
        a2 = "做多1口微台" if fs["score"] is not None and (fs["score"] >= 1 or (st["up"] and fs["score"] >= 0)) else "空手"
        preview = {"based_on": st["based_on"], "action": "做多1口微台" if st["up"] else "空手", **st,
                   "on2": {**fs, "action": a2}, "hmm": hm}
    except Exception as e:
        print("預估失敗", e)
    payload = {
        "updated": now.strftime("%Y-%m-%d %H:%M"),
        "preview": preview,
        "tx": tx_series(tx),
        "chips": chips_series(chips_history()),
        "global": global_series(),
        "research": research_curves(),
        "ledger": ledger_rows(),
        "laoba": rj(ROOT / "ledger" / "laoba_v2.jsonl")[-30:],
        "alerts": rj(ROOT / "ledger" / "alerts.jsonl")[-20:],
        "monitor": mon,
        "current": cur,
        "review": (ROOT / "reports" / "factor_review.md").read_text(encoding="utf-8") if (ROOT / "reports" / "factor_review.md").exists() else "",
    }
    page = TEMPLATE.replace("__DATA__", json.dumps(payload, ensure_ascii=False).replace("</", "<\\/"))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    print("儀表板", OUT, len(page) // 1024, "KB")


TEMPLATE = r"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>台指投資儀表板</title>
<script src="https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
.viz-root{color-scheme:dark;--surface-0:#111;--surface-1:#191919;--surface-2:#222;--line:#2e2e2e;
--text-primary:#efefef;--text-secondary:#9c9c9c;--series-1:#338ced;--series-2:#e76624;--series-3:#00a888;--series-4:#d28e05;--series-7:#9887ef;
--up:#eb6263;--down:#0aac23;--good:#0aac23;--warn:#d28e05;--bad:#eb6263}
*{box-sizing:border-box}body{margin:0;background:var(--surface-0);color:var(--text-primary);font-family:-apple-system,"Noto Sans TC","Microsoft JhengHei",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:16px}
h1{font-size:22px;margin:4px 0 2px}h2{font-size:16px;margin:0 0 10px}.sub{color:var(--text-secondary);font-size:12px}
.grid{display:grid;gap:12px}.g4{grid-template-columns:repeat(4,1fr)}.g3{grid-template-columns:repeat(3,1fr)}.g2{grid-template-columns:repeat(2,1fr)}
@media(max-width:820px){.g4{grid-template-columns:repeat(2,1fr)}.g3,.g2{grid-template-columns:1fr}}
.card{background:var(--surface-1);border:1px solid var(--line);border-radius:12px;padding:14px}
.kpi .v{font-size:24px;font-weight:700;margin-top:4px}.kpi .l{color:var(--text-secondary);font-size:12px}.kpi .d{font-size:12px;margin-top:2px}
.hero{display:grid;grid-template-columns:1.4fr 1fr 1fr;gap:12px}@media(max-width:820px){.hero{grid-template-columns:1fr}}
.sig{font-size:28px;font-weight:800}.badge{display:inline-block;padding:2px 8px;border-radius:99px;font-size:12px;border:1px solid var(--line);margin:2px 4px 2px 0}
.chart{height:340px}.chart.sm{height:200px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:6px 6px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}th{color:var(--text-secondary);font-weight:500}
.pos{color:var(--up)}.neg{color:var(--down)}.muted{color:var(--text-secondary)}
.legend span{display:inline-flex;align-items:center;margin-right:12px;font-size:12px;color:var(--text-secondary)}.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;margin-right:5px}
.tabs button{background:var(--surface-2);color:var(--text-primary);border:1px solid var(--line);border-radius:8px;padding:4px 10px;margin-right:6px;cursor:pointer;font-size:12px}
.tabs button.on{border-color:var(--series-1)}
pre{white-space:pre-wrap;font-size:12px;color:var(--text-secondary);margin:0}
.scroll{overflow-x:auto}
</style></head><body class="viz-root"><div class="wrap">
<h1>台指投資儀表板</h1><div class="sub" id="upd"></div>
<div style="margin:6px 0 14px" class="sub"><a style="color:var(--series-1)" href="trend.html">每日判斷頁</a>　·　<a style="color:var(--series-1)" href="index.html">預測台帳</a></div>

<div class="hero">
 <div class="card"><div class="sub">今晚部位（12:20 鎖定；13:40～13:45 進場，隔天 08:45 出場）</div><div class="sig" id="sig"></div><div id="sigd" class="sub" style="margin-top:6px"></div></div>
 <div class="card"><div class="sub">ON2 綜合分數</div><div class="sig" id="score"></div><div id="items"></div></div>
 <div class="card"><div class="sub">市場狀態</div><div class="sig" id="regime"></div><div id="regd" class="sub" style="margin-top:6px"></div></div>
</div>

<div class="grid g4" style="margin-top:12px" id="kpis"></div>

<div class="card" style="margin-top:12px"><h2>台指期日 K（近一年）與均線</h2>
 <div class="legend"><span><i style="background:var(--series-1)"></i>20 日線</span><span><i style="background:var(--series-2)"></i>60 日線</span><span><i style="background:var(--series-7)"></i>200 日線（年線）</span><span class="muted">K 棒：紅漲綠跌</span></div>
 <div id="c_tx" class="chart"></div></div>

<div class="grid g2" style="margin-top:12px">
 <div class="card"><h2>期貨法人淨未平倉（口）</h2><div class="legend"><span><i style="background:var(--series-1)"></i>外資</span><span><i style="background:var(--series-2)"></i>投信</span><span><i style="background:var(--series-3)"></i>自營商</span></div><div id="c_oi" class="chart"></div></div>
 <div class="card"><h2>策略研究回測：累積報酬（占一口合約價值 %）</h2><div class="legend" id="eqleg"></div><div id="c_eq" class="chart"></div><div class="sub" id="equntil"></div></div>
</div>

<div class="grid g3" style="margin-top:12px" id="globals"></div>

<div class="grid g2" style="margin-top:12px">
 <div class="card scroll"><h2>策略三段績效（每年平均／最大回撤）</h2><table id="stats"></table><div class="sub" style="margin-top:6px">ON2 因素若只用 2018–2021 資料挑選結果相同，2022 年起可視為近似樣本外。</div></div>
 <div class="card scroll"><h2>前瞻台帳（1 口微台，扣成本，元）</h2><table id="ledger"></table><div class="sub" style="margin-top:6px">ON2-D＝ON2 做多且非高波動狀態（建議 5 萬元使用）；LB1＝老巴式盤中影子模擬。</div></div>
</div>

<div class="grid g2" style="margin-top:12px">
 <div class="card scroll"><h2>重大波動與轉折提醒（最近 20 則）</h2><table id="alerts"></table></div>
 <div class="card"><h2>每月因素體檢</h2><pre id="review"></pre></div>
</div>
<div class="sub" style="margin:14px 0 30px">個人研究工具，模擬與回測結果不代表未來績效，不是投資建議。報酬以一口合約價值計算，未含槓桿；5 萬元操作 1 口微台約 7.7 倍槓桿。</div>
</div>
<script>
const D=__DATA__;
const $=id=>document.getElementById(id);const fmt=(v,d=0)=>v==null||v==='—'?'—':Number(v).toLocaleString('zh-TW',{maximumFractionDigits:d,minimumFractionDigits:d});
const cls=v=>v>0?'pos':(v<0?'neg':'');const css=k=>getComputedStyle(document.body).getPropertyValue(k).trim();
$('upd').textContent='更新：'+D.updated+'（台北時間）';
const today=D.updated.slice(0,10);const useP=!(D.current&&D.current.on2&&D.current.trade_date>=today);
const cur=useP?(D.preview||{}):D.current,o2=cur.on2||{},hm=cur.hmm||{},tr=useP?(D.preview||{}):((D.monitor||{}).trend||{});
const on2d=o2.action?(hm.high_vol?'空手':o2.action):'—';
$('sig').textContent='ON2-D：'+on2d;$('sig').style.color=on2d.includes('做多')?css('--up'):css('--text-primary');
$('sigd').innerHTML='ON2：'+(o2.action||'—')+'　ON1：'+(cur.action||'—')+'<br>'+(useP?'<b>預估</b>：依 '+(cur.based_on||'—')+' 收盤與最新籌碼；下一交易日 12:20 正式鎖定':'交易日 '+cur.trade_date+'（依 '+cur.based_on+' 收盤）');
$('score').textContent=(o2.score??'—');$('items').innerHTML=(o2.items||[]).map(t=>'<span class="badge">'+t+'</span>').join('');
$('regime').textContent=(tr.up?'多頭':'非多頭')+'｜'+('high_vol' in hm?(hm.high_vol?'高波動':'低波動'):'波動待更新');
$('regd').innerHTML='收盤 '+fmt(tr.close)+'　年線 '+fmt(tr.ma200)+'（'+fmt(tr.vs_ma200_pct,1)+'%）<br>20／60 日線 '+fmt(tr.ma20)+'／'+fmt(tr.ma60)+'　距高點 '+fmt(tr.from_peak_pct,1)+'%'+(hm.state_daily_vol_pct?'<br>目前狀態日波動約 '+hm.state_daily_vol_pct+'%':'');
// KPI
const k=[];const c=D.tx.candles,last=c[c.length-1],prev=c[c.length-2];
k.push(['台指期近月',fmt(last.close),(last.close-prev.close),fmt(100*(last.close/prev.close-1),2)+'%　'+last.time]);
const oi=(D.monitor.futures_oi||{});['外資','投信'].forEach(w=>{const x=oi[w];if(x)k.push([w+'期貨淨部位（口）',fmt(x.net_oi),x.chg5,'5 日 '+(x.chg5>0?'+':'')+fmt(x.chg5)+'　'+x.date])});
const g=(D.monitor.global||{});[['VIX','VIX'],['費半','費城半導體'],['美元兌台幣','美元兌台幣'],['那斯達克','那斯達克'],['美債10年','美債 10 年']].forEach(([key,lab])=>{const x=g[key];if(x)k.push([lab,fmt(x.close,2),x.chg1_pct,'1 日 '+(x.chg1_pct>0?'+':'')+x.chg1_pct+'%　20 日 '+(x.chg20_pct??'—')+'%'])});
const cf=(D.monitor['cash_flows_億']||[])[0];if(cf){const f=Object.keys(cf).find(x=>x.includes('外資'));if(f)k.push(['外資現貨買賣超（億）',fmt(cf[f],1),cf[f],cf.date])}
$('kpis').innerHTML=k.slice(0,8).map(([l,v,ch,d])=>'<div class="card kpi"><div class="l">'+l+'</div><div class="v">'+v+'</div><div class="d '+cls(ch)+'">'+d+'</div></div>').join('');
// 圖表共用
const base={layout:{background:{color:css('--surface-1')},textColor:css('--text-secondary'),fontFamily:'inherit'},grid:{vertLines:{color:css('--line')},horzLines:{color:css('--line')}},
 rightPriceScale:{borderColor:css('--line')},timeScale:{borderColor:css('--line')},crosshair:{mode:0},localization:{locale:'zh-TW'}};
function mk(id,opt){const el=$(id);const ch=LightweightCharts.createChart(el,Object.assign({},base,opt||{},{width:el.clientWidth,height:el.clientHeight}));new ResizeObserver(()=>ch.applyOptions({width:el.clientWidth})).observe(el);return ch}
const ctx=mk('c_tx');const cs=ctx.addCandlestickSeries({upColor:css('--up'),downColor:css('--down'),borderUpColor:css('--up'),borderDownColor:css('--down'),wickUpColor:css('--up'),wickDownColor:css('--down')});cs.setData(D.tx.candles);
[['ma20','--series-1'],['ma60','--series-2'],['ma200','--series-7']].forEach(([key,col])=>{const s=ctx.addLineSeries({color:css(col),lineWidth:2,priceLineVisible:false,lastValueVisible:false});s.setData(D.tx[key])});ctx.timeScale().fitContent();
const coi=mk('c_oi');[['外資','--series-1'],['投信','--series-2'],['自營商','--series-3']].forEach(([w,col])=>{if(D.chips[w]){const s=coi.addLineSeries({color:css(col),lineWidth:2,priceLineVisible:false});s.setData(D.chips[w])}});coi.timeScale().fitContent();
const rs=D.research||{};const eqc=[['每天都過夜做多','--series-4'],['ON1 只看趨勢','--series-7'],['ON2 綜合判斷','--series-1']];
$('eqleg').innerHTML=eqc.map(([n,col])=>'<span><i style="background:var('+col+')"></i>'+n+'</span>').join('');
if(rs.curves){const ce=mk('c_eq');eqc.forEach(([n,col])=>{if(rs.curves[n]){const s=ce.addLineSeries({color:css(col),lineWidth:2,priceLineVisible:false});s.setData(rs.curves[n])}});ce.timeScale().fitContent();$('equntil').textContent='資料至 '+rs.until+'；扣微台來回 8 點成本。'}
// 國際小圖
const gl=D.global||{};$('globals').innerHTML=Object.keys(gl).slice(0,3).map((n,i)=>'<div class="card"><h2>'+n+'</h2><div id="g'+i+'" class="chart sm"></div></div>').join('');
Object.keys(gl).slice(0,3).forEach((n,i)=>{const ch=mk('g'+i);const s=ch.addAreaSeries({lineColor:css('--series-1'),topColor:'rgba(51,140,237,.25)',bottomColor:'rgba(51,140,237,0)',lineWidth:2,priceLineVisible:false});s.setData(gl[n]);ch.timeScale().fitContent()});
// 表格
if(rs.stats){$('stats').innerHTML='<tr><th>版本</th><th>2018-07～21</th><th>2022～23</th><th>2024 起</th></tr>'+rs.stats.map(r=>'<tr><td>'+r.name+'</td>'+['2018','2022','2024'].map(y=>'<td><span class="'+cls(r[y].ann)+'">'+r[y].ann+'%</span> <span class="muted">／'+r[y].dd+'%</span></td>').join('')+'</tr>').join('')}
const L=D.ledger||[];$('ledger').innerHTML='<tr><th>日期</th><th>ON1</th><th>ON2（分數）</th><th>ON2-D</th><th>ON1 損益</th><th>ON2 損益</th><th>LB1 盤中</th></tr>'+(L.length?L.slice().reverse().map(r=>'<tr><td>'+r.date+'</td><td>'+r.on1+'</td><td>'+r.on2+'（'+r.score+'）</td><td>'+r.on2d+'</td><td class="'+cls(r.pnl1)+'">'+fmt(r.pnl1)+'</td><td class="'+cls(r.pnl2)+'">'+fmt(r.pnl2)+'</td><td class="'+cls(r.lb1)+'">'+fmt(r.lb1)+'</td></tr>').join(''):'<tr><td colspan=7 class="muted">尚無紀錄</td></tr>');
const lb=D.laoba||[];if(lb.length){const tot=lb.reduce((a,b)=>a+b.ntd,0);$('ledger').insertAdjacentHTML('afterend','<div class="sub" style="margin-top:6px">LB1 近 '+lb.length+' 天（含回補模擬）累計 <span class="'+cls(tot)+'">'+fmt(tot)+'</span> 元</div>')}
const A=D.alerts||[];$('alerts').innerHTML='<tr><th>時間</th><th>提醒</th></tr>'+(A.length?A.slice().reverse().map(a=>'<tr><td>'+a.time.replace('T',' ').slice(5,16)+'</td><td style="text-align:left;white-space:normal">'+(a.level>=2?'🚨 ':'⚠️ ')+a.title+'</td></tr>').join(''):'<tr><td colspan=2 class="muted">尚無提醒</td></tr>');
$('review').textContent=D.review||'下次月檢：每月 1 日';
</script></body></html>"""


if __name__ == "__main__":
    main()
