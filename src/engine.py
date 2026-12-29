#!/usr/bin/env python3
"""主引擎：把面板、因子、策略、回测串起来。

流程：
1. 读 Wind 前复权日K（data/wind/kline/*.pkl）→ 逐票算日频技术指标
2. 读 PIT 财务（data/financial/pit_finance.pkl）→ 按 available_from 对齐到交易日
3. 逐交易日、逐票计算策略族信号
4. backtest 对每个信号做「次日开盘条件入场」模拟
5. 输出 signals/trades/family_stats/daily

输出 output/
- signals.csv, trades.csv, family_stats.json
- daily/YYYY-MM-DD.json  每日候选池
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import factors  # noqa: E402
import strategies  # noqa: E402
import backtest  # noqa: E402

OUT = ROOT / "output"
OUT.mkdir(parents=True, exist_ok=True)
WDIR = ROOT / "data" / "wind" / "kline"
PANEL = ROOT / "data" / "panel" / "panel.pkl"
PIT = ROOT / "data" / "financial" / "pit_finance.pkl"


def load_names() -> dict[str, str]:
    uni = json.loads((ROOT / "data" / "universe.json").read_text(encoding="utf-8"))
    return {u["code"]: u["name"] for u in uni}


def limit_up_ratio(code: str) -> float:
    """涨停幅度：创业板/科创板 20%，北交所 30%，其余 10%。"""
    num = code.split(".")[0]
    if num.startswith(("300", "301", "688")):
        return 0.20
    if num.startswith(("8", "92", "4")):   # 北交所
        return 0.30
    return 0.10


def attach_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """补 RSI14、滚动极值、涨停价。"""
    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    df["rsi14"] = 100 - 100 / (1 + rs)
    df["low5"] = df["low"].rolling(5, min_periods=2).min()
    df["low10"] = df["low"].rolling(10, min_periods=3).min()
    df["low20"] = df["low"].rolling(20, min_periods=5).min()
    df["high20"] = df["high"].rolling(20, min_periods=5).max()
    df["high5"] = df["high"].rolling(5, min_periods=2).max()
    df["prev_close"] = df["close"].shift(1)
    return df


def load_price() -> dict[str, pd.DataFrame]:
    out = {}
    for fp in sorted(WDIR.glob("*.pkl")):
        code = fp.stem.replace("_", ".")
        df = pd.read_pickle(fp)
        df = factors.build_price_factors(df)
        df = attach_indicators(df)
        # 涨停价（用于回测的一字板判断）
        df["limit_up"] = (df["prev_close"] * (1 + limit_up_ratio(code))).round(2)
        out[code] = df
    return out


def attach_financial(df: pd.DataFrame, pit: pd.DataFrame, code: str) -> pd.DataFrame:
    """按 available_from 把 PIT 财务指标对齐到交易日（as-of 向前填充）。"""
    if pit.empty or code not in set(pit["code"]):
        for c in ("rev_yoy", "np_yoy", "roe", "gross_margin"):
            df[c] = np.nan
        return df
    sub = pit[pit["code"] == code].sort_values("available_from")
    cols = ["rev_yoy", "np_yoy", "roe", "gross_margin"]
    sub = sub[["available_from"] + cols].drop_duplicates("available_from", keep="last")
    before = len(df)
    df = df.merge(sub, left_on="date", right_on="available_from", how="left")
    assert len(df) == before, "merge 后行数变化，需检查日期重复"
    for c in cols:
        df[c] = df[c].ffill()
    df = df.drop(columns=["available_from"])
    return df


def load_valuation_map() -> dict[str, pd.DataFrame]:
    if not PANEL.exists():
        return {}
    p = pd.read_pickle(PANEL)
    out = {}
    for code, g in p.groupby("code"):
        out[code] = g[["date", "pe_ttm", "pb", "mktcap"]].drop_duplicates("date")
    return out


def run() -> dict:
    names = load_names()
    prices = load_price()
    pit = pd.read_pickle(PIT) if PIT.exists() else pd.DataFrame()
    valmap = load_valuation_map()
    print(f"股票 {len(prices)} 只，PIT 财务 {len(pit)} 行")

    prepared: dict[str, pd.DataFrame] = {}
    for code, df in prices.items():
        df = attach_financial(df, pit, code)
        val = valmap.get(code)
        if val is not None and len(val):
            df = df.merge(val, on="date", how="left")
        else:
            for c in ("pe_ttm", "pb", "mktcap"):
                df[c] = np.nan
        df["code"] = code
        df["name"] = names.get(code, code)
        prepared[code] = df

    all_signals = []
    signal_rows = []
    for code, df in prepared.items():
        for i in range(60, len(df)):
            row = df.iloc[i].to_dict()
            if not np.isfinite(row.get("close") or np.nan):
                continue
            for fam, fn in strategies.FAMILIES.items():
                sig = fn(row)
                if not sig:
                    continue
                rec = {
                    "code": code, "name": names.get(code, code), "date": row["date"],
                    "family": fam, "action": sig["action"], "stop": sig.get("stop"),
                    "reason": sig["reason"], "close": round(float(row["close"]), 3),
                }
                all_signals.append(rec)
                signal_rows.append(rec)

    print(f"信号总数 {len(all_signals)}")
    sigdf = pd.DataFrame(all_signals)

    # 回测（用已准备好的 df，避免重复计算）
    trades = []
    for sig in all_signals:
        df = prepared[sig["code"]]
        idx = df.index[df["date"] == sig["date"]]
        if len(idx) == 0:
            continue
        pos = idx[0]
        bars = df.iloc[pos: pos + 25].to_dict("records")
        res = backtest.simulate_trade(sig, bars)
        res.update({
            "code": sig["code"], "name": sig["name"], "family": sig["family"],
            "signalDate": sig["date"], "signalClose": sig["close"], "reason": sig["reason"],
        })
        trades.append(res)

    tdf = pd.DataFrame(trades)
    tdf.to_csv(OUT / "trades.csv", index=False)
    sigdf.to_csv(OUT / "signals.csv", index=False)

    stats = {}
    for fam in strategies.FAMILIES:
        sub = [t for t in trades if t["family"] == fam]
        stats[fam] = backtest.summarize(sub)
    (OUT / "family_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    # 最新信号日候选池
    if len(sigdf):
        last_date = sigdf["date"].max()
        today = sigdf[sigdf["date"] == last_date].sort_values(["family", "code"])
        (OUT / "daily").mkdir(parents=True, exist_ok=True)
        (OUT / "daily" / f"{last_date}.json").write_text(
            json.dumps(today.to_dict("records"), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n最新信号日 {last_date}: {len(today)} 条信号")
    return stats


if __name__ == "__main__":
    run()
