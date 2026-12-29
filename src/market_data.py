#!/usr/bin/env python3
"""全市场历史日K（新浪免费源，前复权）—— 分层池的「底层数据」。

【定位】
- 全市场（沪深 A 股，剔除 ST/北交所）历史日K，用于全市场回测验证与因子计算
- 免费源，不消耗 Wind 积分；Wind 只对候选票（≤50 只）做精算
- 一次性构建 + 增量刷新（按 manifest 判断哪些票需要补最新）

【口径对齐】（与 Wind 日K 一致，已实测）
- 前复权（adjust='qfq'），列：date/open/high/low/close/volume/amount/turnover
- 新浪 turnover 为小数（0.0166），Wind 为百分数（1.66）→ 统一乘 100
- volume（股）、amount（元）两源一致

【输出】
- data/market/kline/<code>.pkl   单只 DataFrame（float32 存储，控制体积）
- data/market/kline_meta.json    {"builtAt", "start", "count", "lastDate", "failed": [...]}
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

MKT = ROOT / "data" / "market"
KDIR = MKT / "kline"
KDIR.mkdir(parents=True, exist_ok=True)

START = "2017-01-01"     # 覆盖 2019 年起回测的 60 日预热与 250 日分位
COLS = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]


def _sym(code: str) -> str:
    return ("sh" if code.endswith(".SH") else "sz") + code.split(".")[0]


def fetch_one(code: str, skip_existing: bool = True) -> tuple[str, int, str]:
    """拉单只前复权日K，落 pkl。返回 (code, rows, msg)。"""
    fp = KDIR / f"{code.replace('.', '_')}.pkl"
    if skip_existing and fp.exists():
        try:
            old = pd.read_pickle(fp)
            fresh = len(old) and str(old["date"].iloc[-1]) >= (dt.date.today() - dt.timedelta(days=4)).isoformat()
            long_enough = len(old) and str(old["date"].iloc[0]) <= START
            if fresh and long_enough:
                return code, len(old), "cached"
        except Exception:  # noqa: BLE001
            pass
    import akshare as ak
    df = ak.stock_zh_a_hist_sina(symbol=_sym(code), adjust="qfq")
    if df is None or df.empty:
        return code, 0, "empty"
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    for c in COLS[1:]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    if "turnover" in df.columns:
        df["turnover"] = df["turnover"] * 100.0   # 小数 → 百分数，与 Wind 对齐
    df = df[df["date"] >= START][COLS].dropna(subset=["close"]).sort_values("date")
    df = df.drop_duplicates("date").reset_index(drop=True)
    if df.empty:
        return code, 0, "no-rows-in-window"
    for c in ("open", "high", "low", "close", "turnover"):
        df[c] = df[c].astype("float32")
    df.to_pickle(fp)
    return code, len(df), "ok"


def download(pool: list[dict], workers: int = 12, limit: int | None = None) -> dict:
    """多进程并行拉取。

    注意：新浪日K接口底层用 py_mini_racer（V8）解密，**非线程安全**，
    多线程会触发 V8 address_pool_manager 崩溃；必须用进程级并行。
    """
    todo = [x["code"] for x in pool]
    if limit:
        todo = todo[:limit]
    t0 = time.time()
    ok = fail = 0
    failed = []
    done = 0
    with cf.ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_one, c): c for c in todo}
        for fut in cf.as_completed(futs):
            code = futs[fut]
            try:
                _, n, msg = fut.result()
                if msg in ("ok", "cached"):
                    ok += 1
                else:
                    fail += 1
                    failed.append([code, msg])
            except Exception as exc:  # noqa: BLE001
                fail += 1
                failed.append([code, str(exc)[:120]])
            done += 1
            if done % 500 == 0:
                print(f"  {done}/{len(todo)} ok={ok} fail={fail} {round(time.time() - t0, 0)}s", flush=True)
    meta = {
        "builtAt": dt.datetime.now().isoformat(timespec="seconds"),
        "start": START,
        "requested": len(todo),
        "ok": ok,
        "failed": len(failed),
        "failedSample": failed[:30],
        "seconds": round(time.time() - t0, 1),
    }
    return meta


def write_meta(pool: list[dict]) -> dict:
    last, rows = {}, 0
    for x in pool:
        fp = KDIR / f"{x['code'].replace('.', '_')}.pkl"
        if fp.exists():
            d = pd.read_pickle(fp)
            rows += len(d)
            last[x["code"]] = str(d["date"].iloc[-1])
    meta = {
        "builtAt": dt.datetime.now().isoformat(timespec="seconds"),
        "start": START,
        "stocks": len(last),
        "rows": rows,
        "lastDateMin": min(last.values()) if last else None,
        "lastDateMax": max(last.values()) if last else None,
    }
    (MKT / "kline_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def main() -> None:
    pool = json.loads((MKT / "pool.json").read_text(encoding="utf-8"))
    limit = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
    print(f"全市场日K下载：{len(pool)} 只" + (f"（前 {limit} 只试跑）" if limit else ""))
    meta = download(pool, limit=limit)
    print(json.dumps(meta, ensure_ascii=False, indent=2)[:600])
    if not limit:
        print(json.dumps(write_meta(pool), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
