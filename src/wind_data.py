#!/usr/bin/env python3
"""Wind 数据：快照（1 次调用覆盖全池）+ 历史日K（每只 1 次，一次性引导）。

设计目标：把 Wind 调用次数压到最低。
- 每日信号：1 次 get_stock_price_indicators（逗号分隔全部代码，单次上限 50）
  一次返回量价、多周期涨跌幅、均线、布林、KDJ、RSI、MACD、资金流、市值、估值等 40+ 字段
- 历史日K：每只 1 次 get_stock_kline，一次性拉全历史前复权后落本地，此后增量靠快照
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import wind  # noqa: E402

WDIR = ROOT / "data" / "wind"
WDIR.mkdir(parents=True, exist_ok=True)

# 快照字段（逐个来自 references/stock-indicators.md，禁止臆造）
SNAPSHOT_FIELDS = [
    "最新交易日", "交易时间", "中文简称", "最新成交价", "前收盘价", "今日开盘价", "今日最高价", "今日最低价",
    "涨跌幅", "成交量", "成交额", "换手率", "量比", "振幅",
    "总市值2", "总股本", "流通市值", "市盈率(TTM)", "市净率(LF)", "股息率",
    "5日涨跌幅", "10日涨跌幅", "20日涨跌幅", "60日涨跌幅", "年初至今涨跌幅",
    "5周期移动平均", "10周期移动平均", "20周期移动平均", "60周期移动平均", "120周期移动平均", "250日均线",
    "布林上轨", "布林中轨", "布林下轨", "随机指标K值", "随机指标D值", "12周期相对强弱指标",
    "指数平滑异同移动平均", "DIF快线", "涨停价", "跌停价", "52周最高", "52周最低",
    "当日主力净流入额", "近5日主力净流入额", "近20日主力净流入额", "近60日主力净流入额",
]


def snapshot(codes: list[str], tag: str = "snapshot") -> pd.DataFrame:
    """一次调用取全池快照（≤50 只）。返回 DataFrame，列名为 Wind 字段名 + code。"""
    if len(codes) > 50:
        raise ValueError("单次快照最多 50 只，请分批")
    data = wind.call("stock_data", "get_stock_price_indicators",
                     {"windcode": ",".join(codes), "indexes": ",".join(SNAPSHOT_FIELDS)},
                     tag=tag)
    df = pd.DataFrame(wind.table(data))
    df["最新交易日"] = df["最新交易日"].astype(str).str[:8]
    df["code"] = df["Wind代码"]
    return df


def kline_wind(code: str, begin: str = "2000-01-01", end: str = "2026-12-29", adjust: str = "0") -> pd.DataFrame:
    """单只日K（前复权），1 次 Wind 调用。返回标准列。"""
    data = wind.call("stock_data", "get_stock_kline",
                     {"windcode": code, "begin_date": begin, "end_date": end,
                      "period": "1d", "aftype": adjust},
                     tag=f"kline_{code.replace('.', '_')}_{adjust}")
    recs = []
    for r in data["rows"]:
        recs.append({
            "date": wind.date10(r[0]), "open": wind.num(r[1]), "close": wind.num(r[2]),
            "high": wind.num(r[3]), "low": wind.num(r[4]), "amount": wind.num(r[5]),
            "volume": wind.num(r[6]), "turnover": wind.num(r[7]), "avprice": wind.num(r[8]),
        })
    df = pd.DataFrame(recs).sort_values("date").drop_duplicates("date").reset_index(drop=True)
    df["code"] = code
    return df


def load_snapshot() -> pd.DataFrame:
    fp = WDIR / "snapshot.parquet"
    if fp.exists():
        return pd.read_parquet(fp) if _parquet_ok() else pd.read_pickle(fp.with_suffix(".pkl"))
    return pd.DataFrame()


def _parquet_ok() -> bool:
    try:
        import pyarrow  # noqa: F401
        return True
    except Exception:
        return False


def save_snapshot(df: pd.DataFrame) -> None:
    df.to_pickle(WDIR / "snapshot.pkl")
    # 同时落一份 json 便于人工查看
    (WDIR / "snapshot.json").write_text(
        df.to_json(orient="records", force_ascii=False, indent=1), encoding="utf-8")
