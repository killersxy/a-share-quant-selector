#!/usr/bin/env python3
"""全市场每日信号扫描（免费源，不耗 Wind 积分）。

【做什么】
在最新交易日收盘后，对全市场 5000+ 只票跑四族判据，输出：
- output/market_signals/<date>.json   当日全部触发信号
- output/market_signals/<date>.csv
- 同时按行业/策略族汇总，供看板展示

【为什么不用 engine_market.py 全量重跑】
全量回测（5031 只 × 9 年）需要 1.5 分钟；每日扫描只需要「最新一天」的信号，
用同一套向量化判据但只算最后 90 个交易日（保证 rolling 指标预热），快得多。

【重要】这里只输出「信号」，不代表有 alpha。
全市场验证（validate_market.py）显示：四族在全市场均无显著正超额，
信号仅供观察与人工复核，不构成买入建议。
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

import engine_market as em  # noqa: E402
import valuation  # noqa: E402

OUT = ROOT / "output" / "market_signals"
OUT.mkdir(parents=True, exist_ok=True)
MKT = ROOT / "data" / "market"


def latest_trade_date(codes: list[str], limit: int = 400) -> str:
    """全市场最新交易日：取抽样票末日的众数（避免个别停牌票拖累）。"""
    from collections import Counter
    days = []
    for code in codes[:limit]:
        fp = MKT / "kline" / f"{code.replace('.', '_')}.pkl"
        if not fp.exists():
            continue
        try:
            d = pd.read_pickle(fp)
            if len(d):
                days.append(str(d["date"].iloc[-1]))
        except Exception:  # noqa: BLE001
            continue
    return Counter(days).most_common(1)[0][0] if days else dt.date.today().isoformat()


def scan(target_date: str | None = None, limit: int | None = None) -> dict:
    pool = json.loads((MKT / "pool.json").read_text(encoding="utf-8"))
    name_of = {x["code"]: x["name"] for x in pool}
    pit = pd.read_pickle(ROOT / "data" / "financial" / "pit_market.pkl")
    val = valuation.build_valuation(pit)
    by = {c: g for c, g in val.groupby("code")}

    codes = [x["code"] for x in pool]
    if limit:
        codes = codes[:limit]
    if target_date is None:
        target_date = latest_trade_date(codes)

    sigs = []
    scanned = 0
    for code in codes:
        df = em.load_one(code)
        if df is None:
            continue
        if target_date and str(df["date"].iloc[-1]) != target_date:
            continue
        scanned += 1
        df = em.attach_financial(df, by.get(code, pd.DataFrame()))
        df = em.attach_valuation(df, by.get(code, pd.DataFrame()))
        rows = em.build_signal_rows(code, name_of.get(code, code), df, cooldown=12)
        for r in rows:
            if r["date"] == target_date:
                sigs.append(r)
    day = target_date
    # 排序：按族内优先级（业绩加速 > 趋势突破 > 量价异动 > 超跌修复）+ 涨幅
    prio = {"earnings_accel": 0, "trend_breakout": 1, "volume_anomaly": 2, "oversold_rebound": 3}
    sigs.sort(key=lambda s: (prio.get(s["family"], 9), -abs(float(s.get("close") or 0))))
    out = {
        "date": day,
        "scanned": scanned,
        "signals": sigs,
        "byFamily": pd.Series([s["family"] for s in sigs]).value_counts().to_dict() if sigs else {},
        "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
        "note": "全市场四族信号仅为观察项；全市场验证显示无显著正超额，不构成买入建议。",
    }
    (OUT / f"{day}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if sigs:
        pd.DataFrame(sigs).to_csv(OUT / f"{day}.csv", index=False)
    return out


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 and len(sys.argv[1]) == 10 else None
    res = scan(target)
    print(f"全市场扫描 {res['date']}：{res['scanned']} 只，信号 {len(res['signals'])} 条")
    print(res["byFamily"])
    for s in res["signals"][:20]:
        print(f"  {s['name']:8s} {s['family']:16s} {s['reason']}")


if __name__ == "__main__":
    main()
