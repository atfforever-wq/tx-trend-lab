"""離線測試：不連網，用合成資料驗證統計、連續合約與每筆成交聚合邏輯。"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ttl.sources import finmind, taifex_tick  # noqa: E402
from ttl.validate import stats  # noqa: E402


def test_binom_known_values():
    # 10 次中 8 次以上，p=0.5：(45+10+1)/1024
    assert stats.binom_sf(8, 10) == pytest.approx(56 / 1024)
    assert stats.binom_sf(0, 10) == 1.0
    assert stats.binom_sf(11, 10) == 0.0


def test_required_hits_thresholds():
    assert stats.required_hits(60) == 37
    assert stats.required_hits(250) == 139
    # 門檻本身 p<0.05，少一次就不行
    assert stats.binom_sf(37, 60) < 0.05 <= stats.binom_sf(36, 60)


def test_hit_rate_test_vs_baseline():
    r = stats.hit_rate_test(hits=150, n=250, baseline=0.53)
    assert r["hit_rate"] == 0.6 and r["pass"] is True
    r2 = stats.hit_rate_test(hits=135, n=250, baseline=0.53)
    assert r2["pass"] is False


def test_interval_and_brier():
    cov = stats.interval_coverage([99, 95], [105, 110], [98, 96], [106, 108])
    assert cov["coverage"] == 0.5 and cov["avg_width"] == 10
    assert stats.brier([0.5, 0.5], [1, 0]) == 0.25


def test_continuous_front_picks_max_volume_and_drops_spreads():
    df = pd.DataFrame([
        {"date": "2026-12-15", "futures_id": "TX", "contract_date": "202612", "open": 1, "max": 2,
         "min": 0.5, "close": 1.5, "spread": 0, "spread_per": 0, "volume": 100,
         "settlement_price": 1.5, "open_interest": 10, "trading_session": "position"},
        {"date": "2026-12-15", "futures_id": "TX", "contract_date": "202701", "open": 1, "max": 2,
         "min": 0.5, "close": 1.6, "spread": 0, "spread_per": 0, "volume": 900,
         "settlement_price": 1.6, "open_interest": 10, "trading_session": "position"},
        {"date": "2026-12-15", "futures_id": "TX", "contract_date": "202612/202701", "open": 1,
         "max": 2, "min": 0.5, "close": 0.1, "spread": 0, "spread_per": 0, "volume": 9999,
         "settlement_price": 0, "open_interest": 0, "trading_session": "position"},
    ])
    out = finmind.continuous_front(df)
    assert len(out) == 1 and out.loc[0, "contract_date"] == "202701"
    assert {"high", "low"} <= set(out.columns)


def test_tick_parse_and_1min():
    csv = ("成交日期,商品代號,到期月份(週別),成交時間,成交價格,成交數量(B+S),近月價格,遠月價格,開盤集合競價\n"
           "20261216,TX     ,202612     ,084500,23000,10,-,-,*\n"
           "20261216,TX     ,202612     ,084530,23010,4,-,-,\n"
           "20261216,TX     ,202612     ,084610,22990,6,-,-,\n"
           "20261216,TX     ,202612/202701,084610,50,2,-,-,\n"
           "20261216,MTX    ,202612     ,084500,23000,2,-,-,\n").encode("big5")
    ticks = taifex_tick.parse_csv(csv)
    bars = taifex_tick.to_1min(ticks, "TX")
    assert len(bars) == 2
    first = bars.iloc[0]
    assert (first["open"], first["high"], first["low"], first["close"]) == (23000, 23010, 23000, 23010)
    assert first["volume"] == 7  # (10+4)/2


def test_zip_link_parser():
    html = ('<a href="/file/taifex/Dailydownload/DailydownloadCSV/Daily_2026_12_16.zip">csv</a>'
            '<a href="/file/taifex/Dailydownload/Daily_2026_12_16_rpt.zip">rpt</a>'
            "<input onclick=\"window.open('/file/taifex/Dailydownload/DailydownloadCSV/Daily_2026_12_15.zip')\">")
    links = taifex_tick.list_zip_links(html)
    assert links == [
        "https://www.taifex.com.tw/file/taifex/Dailydownload/DailydownloadCSV/Daily_2026_12_16.zip",
        "https://www.taifex.com.tw/file/taifex/Dailydownload/DailydownloadCSV/Daily_2026_12_15.zip",
    ]
