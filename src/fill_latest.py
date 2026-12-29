#!/usr/bin/env python3
"""补齐缺失交易日的日K：找出最后日期早于全市场最新日的票，重拉。

用法：python3 src/fill_latest.py [目标日期]
"""
from __future__ import annotations

import concurrent.futures as cf
import glob
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import market_data as m  # noqa: E402


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "2026-12-29"
    todo = []
    for f in glob.glob(str(ROOT / "data" / "market" / "kline" / "*.pkl")):
        d = pd.read_pickle(f)
        if len(d) and str(d["date"].iloc[-1]) < target:
            todo.append(Path(f).stem.replace("_", "."))
    print(f"需要补齐到 {target} 的票：{len(todo)}", flush=True)
    ok = fail = 0
    for i in range(0, len(todo), 200):
        chunk = todo[i:i + 200]
        try:
            with cf.ProcessPoolExecutor(6) as ex:
                for r in ex.map(m.fetch_one, chunk):
                    if r[2] == "ok":
                        ok += 1
                    else:
                        fail += 1
        except Exception as exc:  # noqa: BLE001
            print("batch fail", i, str(exc)[:80], flush=True)
        print(f"{i + len(chunk)}/{len(todo)} ok={ok} fail={fail}", flush=True)
    print("done", ok, fail)


if __name__ == "__main__":
    main()
