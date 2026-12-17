"""證交所公開資料（rwd JSON 介面）：個股日行情、漲跌家數、三大法人、當沖、融資融券、處置股。

每次請求間隔 >= 3 秒（避免被封鎖），失敗重試 3 次。欄位以「名稱包含關鍵字」比對，避免改版時位置變動。
只保留上市普通股（4 碼、首碼 1～9）。
"""
from __future__ import annotations

import time

import pandas as pd
import requests

BASE = "https://www.twse.com.tw/rwd/zh"
UA = {"User-Agent": "Mozilla/5.0 (tx-trend-lab research; personal use)"}
_last = [0.0]


def get_json(path: str, params: dict, pause: float = 3.0, retries: int = 3) -> dict:
    for attempt in range(retries):
        wait = pause - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = requests.get(f"{BASE}/{path}", params={**params, "response": "json"}, headers=UA, timeout=60)
            _last[0] = time.time()
            r.raise_for_status()
            return r.json()
        except Exception:
            _last[0] = time.time()
            if attempt == retries - 1:
                raise
            time.sleep(10 * (attempt + 1))
    return {}


def _tables(js: dict) -> list[dict]:
    if "tables" in js:
        return [t for t in js["tables"] if t.get("fields")]
    if js.get("fields"):
        return [{"title": js.get("title", ""), "fields": js["fields"], "data": js.get("data", [])}]
    return []


def _find(tables, *must):
    for t in tables:
        f = "".join(t["fields"])
        if all(m in f for m in must):
            return t
    return None


def _num(x):
    if x is None:
        return None
    s = str(x).replace(",", "").replace("X", "").strip()
    if s in ("", "--", "---", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _col(fields, key):
    for i, f in enumerate(fields):
        if key in f:
            return i
    return None


def _common(code: str) -> bool:
    code = str(code).strip()
    return len(code) == 4 and code.isdigit() and code[0] != "0"


def fetch_mi_index(date: str) -> tuple[pd.DataFrame, dict]:
    """date: YYYYMMDD。回傳（個股日行情, 漲跌家數）。非交易日回傳空表。"""
    js = get_json("afterTrading/MI_INDEX", {"date": date, "type": "ALLBUT0999"})
    tabs = _tables(js)
    t = _find(tabs, "證券代號", "收盤價")
    if t is None:
        return pd.DataFrame(), {}
    F = t["fields"]
    idx = {k: _col(F, k) for k in ("證券代號", "證券名稱", "成交股數", "成交金額", "開盤價", "最高價", "最低價", "收盤價", "漲跌(+/-)", "漲跌價差")}
    rows = []
    for r in t["data"]:
        code = str(r[idx["證券代號"]]).strip()
        if not _common(code):
            continue
        sign = str(r[idx["漲跌(+/-)"]]) if idx["漲跌(+/-)"] is not None else ""
        diff = _num(r[idx["漲跌價差"]]) if idx["漲跌價差"] is not None else None
        if diff is not None and "-" in sign:
            diff = -diff
        rows.append({"date": date, "code": code, "name": str(r[idx["證券名稱"]]).strip(),
                     "volume": _num(r[idx["成交股數"]]), "value": _num(r[idx["成交金額"]]),
                     "open": _num(r[idx["開盤價"]]), "high": _num(r[idx["最高價"]]),
                     "low": _num(r[idx["最低價"]]), "close": _num(r[idx["收盤價"]]), "change": diff})
    breadth = {}
    b = next((x for x in tabs if "漲跌" in x.get("title", "") and "類型" in "".join(x["fields"])), None)
    if b:
        ci = _col(b["fields"], "股票")
        for r in b["data"]:
            label = str(r[0])
            val = str(r[ci]) if ci is not None else ""
            n = _num(val.split("(")[0])
            if "上漲" in label:
                breadth["up"] = n
            elif "下跌" in label:
                breadth["down"] = n
            elif "持平" in label:
                breadth["flat"] = n
    breadth["date"] = date
    return pd.DataFrame(rows), breadth


def fetch_t86(date: str) -> pd.DataFrame:
    js = get_json("fund/T86", {"date": date, "selectType": "ALLBUT0999"})
    t = _find(_tables(js), "證券代號", "投信")
    if t is None:
        return pd.DataFrame()
    F = t["fields"]
    i_code = _col(F, "證券代號")
    i_fi = next((i for i, f in enumerate(F) if "外陸資買賣超" in f and "不含" in f), _col(F, "外陸資買賣超"))
    i_it = next((i for i, f in enumerate(F) if "投信買賣超" in f), None)
    i_dl = next((i for i, f in enumerate(F) if f.startswith("自營商買賣超")), None)
    i_all = _col(F, "三大法人買賣超")
    rows = []
    for r in t["data"]:
        code = str(r[i_code]).strip()
        if _common(code):
            rows.append({"date": date, "code": code, "fi": _num(r[i_fi]), "it": _num(r[i_it]) if i_it is not None else None,
                         "dl": _num(r[i_dl]) if i_dl is not None else None, "inst": _num(r[i_all]) if i_all is not None else None})
    return pd.DataFrame(rows)


def fetch_daytrade(date: str) -> pd.DataFrame:
    """當日沖銷交易標的及成交量值：列出的股票＝當天可當沖；含當沖成交股數。"""
    js = get_json("dayTrading/TWTB4U", {"date": date, "selectType": "All"})
    t = _find(_tables(js), "證券代號", "當日沖銷")
    if t is None:
        return pd.DataFrame()
    F = t["fields"]
    i_code, i_flag = _col(F, "證券代號"), _col(F, "註記")
    i_vol = next((i for i, f in enumerate(F) if "成交股數" in f), None)
    rows = []
    for r in t["data"]:
        code = str(r[i_code]).strip()
        if _common(code):
            rows.append({"date": date, "code": code, "dt_volume": _num(r[i_vol]) if i_vol is not None else None,
                         "no_sell_first": str(r[i_flag]).strip() not in ("", " ") if i_flag is not None else False})
    return pd.DataFrame(rows)


def fetch_margin(date: str) -> pd.DataFrame:
    js = get_json("marginTrading/MI_MARGN", {"date": date, "selectType": "ALL"})
    tabs = _tables(js)
    t = _find(tabs, "代號", "今日餘額")
    if t is None:
        return pd.DataFrame()
    F = t["fields"]
    i_code = _col(F, "代號")
    bal = [i for i, f in enumerate(F) if "今日餘額" in f]
    lim = [i for i, f in enumerate(F) if "限額" in f]
    rows = []
    for r in t["data"]:
        code = str(r[i_code]).strip()
        if _common(code):
            rows.append({"date": date, "code": code, "margin_bal": _num(r[bal[0]]) if bal else None,
                         "short_bal": _num(r[bal[1]]) if len(bal) > 1 else None,
                         "margin_limit": _num(r[lim[0]]) if lim else None})
    return pd.DataFrame(rows)


def fetch_punish(start: str, end: str) -> pd.DataFrame:
    js = get_json("announcement/punish", {"startDate": start, "endDate": end})
    t = _find(_tables(js), "證券代號", "處置")
    if t is None:
        return pd.DataFrame()
    F = t["fields"]
    i_code, i_period = _col(F, "證券代號"), _col(F, "處置起迄")
    rows = []
    for r in t["data"]:
        code = str(r[i_code]).strip()
        period = str(r[i_period]) if i_period is not None else ""
        rows.append({"code": code, "period": period})
    return pd.DataFrame(rows)
