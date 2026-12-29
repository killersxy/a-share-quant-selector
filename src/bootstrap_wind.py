#!/usr/bin/env python3
"""一次性引导：拉取核心池全部股票的全历史 Wind 前复权日K，落本地 parquet/pickle。

每只 1 次 Wind 调用。已存在的文件跳过（幂等），避免重复消耗额度。
用法：python3 src/bootstrap_wind.py [--force]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import wind_data  # noqa: E402

WDIR = ROOT / "data" / "wind"
KDIR = WDIR / "kline"
KDIR.mkdir(parents=True, exist_ok=True)


def main(force: bool = False) -> None:
    universe = json.loads((ROOT / "data" / "universe.json").read_text(encoding="utf-8"))
    ok, fail = [], []
    for u in universe:
        code = u["code"]
        fp = KDIR / f"{code.replace('.', '_')}.pkl"
        if fp.exists() and not force:
            print(f"[SKIP] {code} {u['name']} 已存在，跳过（省额度）")
            ok.append(code)
            continue
        try:
            df = wind_data.kline_wind(code)
            df.to_pickle(fp)
            ok.append(code)
            print(f"[OK] {code} {u['name']} {len(df)} 行 {df['date'].min()}→{df['date'].max()}")
        except Exception as exc:  # noqa: BLE001
            fail.append((code, str(exc)))
            print(f"[FAIL] {code} {u['name']}: {exc}")
            break  # 探针失败立即终止，不扩散
    print(f"\n完成 {len(ok)}/{len(universe)}，失败 {len(fail)}")


if __name__ == "__main__":
    main("--force" in sys.argv)
