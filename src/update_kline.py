#!/usr/bin/env python3
"""把最新 Wind 快照追加进前复权日 K 文件，保证信号引擎能算到最新交易日。

背景：历史日 K 是一次性引导落盘的；日常只拉 1 次 Wind 快照（50 字段）。
快照里自带 今日开/高/低/最新成交价/成交量/成交额/换手率，可直接拼成当日日 K。

规则：
- 幂等：该交易日已在 K 线里则跳过
- 停牌（成交量 <= 0）跳过，不造假 K 线
- 除权除息检测：快照「前收盘价」与本地最后一根收盘不一致（差 > 0.2%）
  → 前复权因子变化，先把历史 OHLC × (前收盘价 / 本地最后收盘) 再追加当日真实价
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

KDIR = ROOT / "data" / "wind" / "kline"
SNAP = ROOT / "data" / "wind" / "snapshot.json"


def _f(v):
    try:
        x = float(v)
        return x if np.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def append_snapshot() -> dict:
    """返回 {appended: [...], skipped: [...], adjusted: [...]}。"""
    if not SNAP.exists():
        return {"appended": [], "skipped": [], "adjusted": []}
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    res = {"appended": [], "skipped": [], "adjusted": []}
    for r in snap:
        code = r.get("Wind代码")
        if not code:
            continue
        fp = KDIR / f"{code.replace('.', '_')}.pkl"
        if not fp.exists():
            res["skipped"].append((code, "无历史K线文件"))
            continue
        raw_date = str(r.get("最新交易日", ""))[:8]
        if len(raw_date) != 8:
            res["skipped"].append((code, "快照无日期"))
            continue
        d = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
        df = pd.read_pickle(fp)
        if d in set(df["date"]):
            res["skipped"].append((code, "已存在"))
            continue
        vol = _f(r.get("成交量"))
        if vol is None or vol <= 0:
            res["skipped"].append((code, "停牌/无成交"))
            continue
        close = _f(r.get("最新成交价"))
        op = _f(r.get("今日开盘价"))
        hi = _f(r.get("今日最高价"))
        lo = _f(r.get("今日最低价"))
        if close is None or op is None or hi is None or lo is None or close <= 0:
            res["skipped"].append((code, "快照价格缺失"))
            continue
        prev_close = _f(r.get("前收盘价"))
        last_close = float(df["close"].iloc[-1])
        if prev_close and last_close > 0 and abs(prev_close / last_close - 1) > 0.002:
            # 前复权因子变化（分红/送转）：历史价格整体缩放，保持序列连续
            k = prev_close / last_close
            for c in ("open", "high", "low", "close", "avprice"):
                if c in df.columns:
                    df[c] = (df[c].astype(float) * k).round(4)
            res["adjusted"].append((code, round(k, 4)))
        amount = _f(r.get("成交额")) or 0.0
        turnover = _f(r.get("换手率"))
        new = {
            "date": d, "open": op, "close": close, "high": hi, "low": lo,
            "amount": amount, "volume": vol,
            # 与历史 K 线口径一致：turnover 为百分数（如 1.217 表示 1.217%）
            "turnover": turnover if turnover is not None else np.nan,
            "avprice": (amount / vol) if vol else np.nan, "code": code,
        }
        df = pd.concat([df, pd.DataFrame([new])], ignore_index=True)
        df = df.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
        df.to_pickle(fp)
        res["appended"].append((code, d, close))
    return res


def main() -> None:
    res = append_snapshot()
    print(f"追加 {len(res['appended'])} 只，跳过 {len(res['skipped'])} 只，复权调整 {len(res['adjusted'])} 只")
    for x in res["appended"]:
        print("  +", x)
    for x in res["adjusted"]:
        print("  复权调整:", x)


if __name__ == "__main__":
    main()
