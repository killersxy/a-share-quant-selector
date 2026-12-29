#!/usr/bin/env python3
"""全市场每日快照（新浪免费源）+ 当日日K追加。

【定位】分层池的第一层：免费源覆盖全市场 5000+ 只，用于每日全市场信号扫描。
Wind 只对候选（≤50 只）做精算，见 wind_precision.py。

【数据】ak.stock_zh_a_spot_sina() 返回 14 列：
  代码(sh600000) 名称 最新价 涨跌额 涨跌幅 买入 卖出 昨收 今开 最高 最低 成交量 成交额 时间戳
→ 可拼出当日日K（open/high/low/close/volume/amount），turnover 缺失（下一轮全量刷新补齐）

【输出】
- data/market/spot_<date>.json  当日全市场快照
- data/market/kline/<code>.pkl  追加当日 bar（已存在则跳过）
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

MKT = ROOT / "data" / "market"
KDIR = MKT / "kline"


def fetch_spot() -> pd.DataFrame:
    """拉全市场快照（新浪），返回标准化列：code/name/price/chg/prev/open/high/low/volume/amount。"""
    import akshare as ak
    df = ak.stock_zh_a_spot_sina()
    if df is None or df.empty:
        raise RuntimeError("全市场快照为空")
    df = df.copy()
    # 代码形如 sh600000 / sz000001 / bj920000 → 600000.SH
    sym = df["代码"].astype(str).str.lower()
    num = sym.str[2:]
    suf = sym.str[:2].map({"sh": ".SH", "sz": ".SZ", "bj": ".BJ"}).fillna(".SZ")
    df["code"] = num + suf
    df["name"] = df["名称"].astype(str).str.replace(r"\s+", "", regex=True)
    for c in ("最新价", "涨跌幅", "昨收", "今开", "最高", "最低", "成交量", "成交额"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    out = df.rename(columns={
        "最新价": "price", "涨跌幅": "chg", "昨收": "prev", "今开": "open",
        "最高": "high", "最低": "low", "成交量": "volume", "成交额": "amount",
    })[["code", "name", "price", "chg", "prev", "open", "high", "low", "volume", "amount"]]
    out = out[out["code"].str.match(r"^\d{6}\.(SH|SZ)$")]
    return out.reset_index(drop=True)


def append_spot_bars(spot: pd.DataFrame, date: str | None = None) -> dict:
    """把快照拼成当日日K，追加到各票 kline（已有该日则跳过）。"""
    date = date or dt.date.today().isoformat()
    appended = skipped = missing = 0
    for _, r in spot.iterrows():
        code = r["code"]
        if not (np.isfinite(r["open"]) and np.isfinite(r["high"]) and np.isfinite(r["low"]) and np.isfinite(r["price"])):
            skipped += 1
            continue
        if not (r["volume"] and r["volume"] > 0):
            skipped += 1   # 停牌
            continue
        fp = KDIR / f"{code.replace('.', '_')}.pkl"
        if not fp.exists():
            missing += 1
            continue
        df = pd.read_pickle(fp)
        if date in set(df["date"].astype(str)):
            skipped += 1
            continue
        new = pd.DataFrame([{
            "date": date, "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
            "close": float(r["price"]), "volume": float(r["volume"]), "amount": float(r["amount"]),
            "turnover": np.nan,
        }])
        df = pd.concat([df, new], ignore_index=True)
        for c in ("open", "high", "low", "close", "turnover"):
            df[c] = df[c].astype("float32")
        df.to_pickle(fp)
        appended += 1
    return {"date": date, "appended": appended, "skipped": skipped, "missing": missing}


def save_spot(spot: pd.DataFrame, date: str) -> Path:
    fp = MKT / f"spot_{date}.json"
    spot.to_json(fp, orient="records", force_ascii=False)
    return fp


def main() -> None:
    date = dt.date.today().isoformat()
    print(f"拉取全市场快照 {date} ...", flush=True)
    spot = fetch_spot()
    print(f"[OK] {len(spot)} 只")
    save_spot(spot, date)
    res = append_spot_bars(spot, date)
    print(f"[OK] 日K追加 {res}")


if __name__ == "__main__":
    main()
