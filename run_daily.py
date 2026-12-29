#!/usr/bin/env python3
"""每日一键运行（核心池 + 全市场两层）。

用法：
  python3 run_daily.py            # 用缓存数据重算（不耗 Wind）
  python3 run_daily.py --wind     # 先拉 1 次 Wind 快照（核心池 10 只）再重算
  python3 run_daily.py --full     # 含全市场快照拉取 + 全市场信号扫描（免费源，约 1-2 分钟）

【两层结构】
- 第一层（核心池 10 只）：Wind 快照 → 日K 追加 → 引擎 → 看板。1 次 Wind 调用/日。
- 第二层（全市场 5000+ 只）：新浪快照 → 日K 追加 → 全市场信号扫描 → 看板全市场板块。
  免费源，不耗 Wind 积分。

【Wind 额度纪律】默认不调 Wind。只有显式 --wind 才发 1 次快照调用（实测 0.0001 分/次）。
【交易日纪律】--wind 只在交易日执行；非交易日直接退出，不消耗额度。
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

PY = sys.executable


def step(name: str, args: list[str]) -> int:
    print(f"\n== {name} ==")
    r = subprocess.run([PY] + args, cwd=str(ROOT))
    return r.returncode


def is_trading_day(day: str) -> bool:
    """用交易日历判断；取不到日历就退化为工作日判断。"""
    try:
        import fetch  # noqa: E402
        return day in set(fetch.trading_calendar())
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 交易日历不可用（{exc}），退化为工作日判断")
        return dt.date.fromisoformat(day).weekday() < 5


def refresh_snapshot() -> None:
    import wind_data  # noqa: E402
    uni = json.loads((ROOT / "data" / "universe.json").read_text(encoding="utf-8"))
    codes = [u["code"] for u in uni]
    df = wind_data.snapshot(codes, tag="snapshot_daily")
    wind_data.save_snapshot(df)
    print(f"[OK] Wind 快照 {len(df)} 只，日期 {df['最新交易日'].iloc[0]}")


def refresh_market() -> None:
    """第一层免费源：全市场快照 + 日K追加 + 信号扫描。"""
    import market_snapshot  # noqa: E402
    today = dt.date.today().isoformat()
    spot = market_snapshot.fetch_spot()
    market_snapshot.save_spot(spot, today)
    res = market_snapshot.append_spot_bars(spot, today)
    print(f"[OK] 全市场快照 {len(spot)} 只；日K追加 {res['appended']} 只，跳过 {res['skipped']} 只")
    rc = step("全市场信号扫描", ["src/market_scan.py"])
    return rc


def main() -> None:
    today = dt.date.today().isoformat()
    do_wind = "--wind" in sys.argv
    do_full = "--full" in sys.argv

    if do_wind:
        if not is_trading_day(today):
            print(f"[SKIP] {today} 非交易日，不拉 Wind、不出报告。")
            return
        refresh_snapshot()
        import update_kline  # noqa: E402
        res = update_kline.append_snapshot()
        print(f"[OK] 核心池快照并入日K：追加 {len(res['appended'])} 只，跳过 {len(res['skipped'])} 只")
        for code, d, c in res["appended"]:
            print(f"     + {code} {d} 收盘 {c}")
        if not res["appended"]:
            print("[NOTE] 快照日期未晚于本地日K（数据未更新或已并入），按现有数据重算。")

    if do_full:
        if not is_trading_day(today):
            print(f"[SKIP] {today} 非交易日，不拉全市场。")
        else:
            refresh_market()

    rc = step("核心池引擎（因子+策略+回测）", ["src/engine.py"])
    if rc:
        sys.exit(rc)
    rc = step("全市场验证（基准超额 + 样本外）", ["src/validate_market.py"])
    if rc:
        sys.exit(rc)
    rc = step("日报（HTML）+ 评估", ["src/report.py"])
    if rc:
        sys.exit(rc)
    rc = step("评分卡", ["src/scorecard.py"])
    if rc:
        sys.exit(rc)
    print("\n全部完成。输出：output/daily_report.html, output/evaluation.md, "
          "output/validation.md, output/scorecards.json")


if __name__ == "__main__":
    main()
