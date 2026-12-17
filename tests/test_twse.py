"""離線測試：證交所 JSON 解析（以模擬回應）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ttl.sources import twse  # noqa: E402


def test_mi_index_parse(monkeypatch):
    js = {"stat": "OK", "tables": [
        {"title": "漲跌證券數合計", "fields": ["類型", "整體市場", "股票"],
         "data": [["上漲(漲停)", "6,001(100)", "500(20)"], ["下跌(跌停)", "3,000(5)", "400(3)"], ["持平", "100", "80"]]},
        {"title": "每日收盤行情", "fields": ["證券代號", "證券名稱", "成交股數", "成交筆數", "成交金額", "開盤價", "最高價",
                                       "最低價", "收盤價", "漲跌(+/-)", "漲跌價差"],
         "data": [["2330", "台積電", "30,000,000", "1", "30,000,000,000", "1,000.00", "1,010.00", "990.00", "1,005.00",
                   "<p style= color:green>-</p>", "5.00"],
                  ["0050", "元大台灣50", "1", "1", "1", "1", "1", "1", "1", "+", "1"]]}]}
    monkeypatch.setattr(twse, "get_json", lambda *a, **k: js)
    df, b = twse.fetch_mi_index("20261217")
    assert list(df["code"]) == ["2330"] and df.loc[0, "close"] == 1005.0 and df.loc[0, "change"] == -5.0
    assert b["up"] == 500 and b["down"] == 400 and b["flat"] == 80


def test_t86_parse(monkeypatch):
    js = {"stat": "OK", "fields": ["證券代號", "證券名稱", "外陸資買進股數(不含外資自營商)", "外陸資買賣超股數(不含外資自營商)",
                                    "投信買賣超股數", "自營商買賣超股數", "三大法人買賣超股數"],
          "data": [["2330", "台積電", "9", "1,000", "-200", "50", "850"]]}
    monkeypatch.setattr(twse, "get_json", lambda *a, **k: js)
    df = twse.fetch_t86("20261217")
    assert df.loc[0, "fi"] == 1000 and df.loc[0, "it"] == -200 and df.loc[0, "inst"] == 850
