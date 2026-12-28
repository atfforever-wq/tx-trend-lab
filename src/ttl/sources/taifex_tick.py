"""期交所「前 30 個交易日期貨每筆成交資料」：免費、每日更新，只保留 30 個交易日。

用途：每天下載一次，聚合成 1 分 K 自行累積盤中歷史。
下載頁：https://www.taifex.com.tw/cht/3/dlFutPrevious30DaysSalesData
下載網址不寫死，從下載頁解析 .zip 連結（網址格式改版時仍可運作）。

CSV 欄位（Big5，待雲端實測確認）：
成交日期, 商品代號, 到期月份(週別), 成交時間, 成交價格, 成交數量(B+S), 近月價格, 遠月價格, 開盤集合競價
"""
from __future__ import annotations

import io
import re
import zipfile
from urllib.parse import urljoin

import pandas as pd
import requests

PAGE = "https://www.taifex.com.tw/cht/3/dlFutPrevious30DaysSalesData"
UA = {"User-Agent": "Mozilla/5.0 (tx-trend-lab research)"}


def list_zip_links(html: str, base: str = PAGE) -> list[str]:
    """從下載頁 HTML 取出 CSV 版 zip 連結（排除 rpt 版），保留原順序並去重。"""
    links = re.findall(r"""[\w\-./:]+\.zip""", html, flags=re.I)
    seen, out = set(), []
    for link in links:
        url = urljoin(base, link)
        if "rpt" in url.lower() or url in seen:
            continue
        seen.add(url)
        out.append(url)
    return out


def fetch_page(timeout: int = 60) -> str:
    r = requests.get(PAGE, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.text


def download_csv(url: str, timeout: int = 120) -> pd.DataFrame:
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        files = [n for n in z.namelist() if not n.endswith("/")]
        if not files:
            raise ValueError("每筆成交 zip 內沒有檔案")
        name = next((n for n in files if n.lower().endswith(".csv")), files[0])
        raw = z.read(name)
    return parse_csv(raw)


def parse_csv(raw: bytes) -> pd.DataFrame:
    text = None
    for enc in ("big5", "cp950", "utf-8-sig"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("無法辨識每筆成交檔編碼")
    df = pd.read_csv(io.StringIO(text), dtype=str, skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    cols = list(df.columns)
    rename = {cols[0]: "date", cols[1]: "product", cols[2]: "expiry",
              cols[3]: "time", cols[4]: "price", cols[5]: "qty"}
    df = df.rename(columns=rename)
    for c in ("date", "product", "expiry", "time"):
        df[c] = df[c].astype(str).str.strip()
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["qty"] = pd.to_numeric(df["qty"], errors="coerce")
    return df.dropna(subset=["price"])


def to_1min(ticks: pd.DataFrame, product: str = "TX") -> pd.DataFrame:
    """取指定商品的近月單一合約（排除價差 '/'），以成交量最大的到期月為主，聚合 1 分 K。"""
    d = ticks[(ticks["product"] == product) & (~ticks["expiry"].str.contains("/"))].copy()
    if d.empty:
        return d
    front = d.groupby("expiry")["qty"].sum().idxmax()
    d = d[d["expiry"] == front].copy()
    t = d["time"].str.zfill(6)
    d["ts"] = pd.to_datetime(d["date"] + t, format="%Y%m%d%H%M%S", errors="coerce")
    d = d.dropna(subset=["ts"])
    d["minute"] = d["ts"].dt.floor("min")
    g = d.sort_values("ts", kind="stable").groupby("minute")   # 同一秒多筆成交須保留原始順序，否則開盤／收盤價會錯
    bars = pd.DataFrame({
        "open": g["price"].first(), "high": g["price"].max(),
        "low": g["price"].min(), "close": g["price"].last(),
        "volume": g["qty"].sum() / 2,  # 成交數量(B+S) 為買賣雙邊合計
    }).reset_index()
    bars.insert(1, "expiry", front)
    return bars
