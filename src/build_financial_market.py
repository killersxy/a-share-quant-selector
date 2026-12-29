#!/usr/bin/env python3
"""全市场 PIT 财务面板（akshare 免费源，不耗 Wind 积分）。

【与旧版 build_financial.py 的区别】
- 旧版只筛核心池 10 只（is_wanted）；本版全市场（约 5000+ 只沪深 A 股）
- 新增保留「所处行业」字段（来自业绩报表），用于赛道约束（单赛道 ≤40%）
- 输出 data/financial/pit_market.pkl（全市场）+ pit_finance.pkl（核心池，兼容旧管线）

【PIT 口径】仍用法定披露截止日（见 pit_finance.py）：
  年报 → 次年 04-30；一季报 → 04-30；中报 → 08-31；三季报 → 10-31
  「最新公告日期」字段实测不可靠（被追溯修订拉晚），不用。

【字段】code_num/name_s/report_period/rev_yoy/np_yoy/roe/gross_margin/eps/bps/industry
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import build_financial as bf  # noqa: E402
import pit_finance as pf  # noqa: E402

FIN = ROOT / "data" / "financial"
MARKET = ROOT / "data" / "market"


def hs_filter(df: pd.DataFrame) -> pd.DataFrame:
    """只保留沪深 A 股代码段（60/68/00/30），剔除北交所/新三板。"""
    df = df.copy()
    df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
    return df[df["股票代码"].str.startswith(("60", "68", "00", "30"))]


def build_market_pit(force: bool = False, periods: list[str] | None = None) -> pd.DataFrame:
    out_fp = FIN / "pit_market.pkl"
    if out_fp.exists() and not force:
        return pd.read_pickle(out_fp)

    frames = []
    for p in (periods or bf.REPORT_PERIODS):
        try:
            raw = bf.fetch_yjbb(p, force=False)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] {p} 业绩报表失败: {exc}")
            continue
        sub = hs_filter(raw)
        if sub.empty:
            continue
        sub = sub.copy()
        sub["report_period"] = p
        sub["ann_date"] = pd.to_datetime(sub["最新公告日期"], errors="coerce").dt.strftime("%Y-%m-%d")
        fb = bf.FALLBACK_DAYS[p[4:]]
        fy = str(int(p[:4]) + 1) + "-04-30" if fb == "-04-30_NEXT" else p[:4] + fb
        sub["ann_date"] = sub["ann_date"].fillna(fy)
        sub["pit_proxy"] = sub["最新公告日期"].isna()
        frames.append(sub[["股票代码", "股票简称", "report_period", "ann_date", "pit_proxy",
                           "营业总收入-同比增长", "净利润-同比增长", "净资产收益率",
                           "销售毛利率", "每股收益", "每股净资产", "所处行业"]])
        print(f"[OK] {p} {len(sub)}只", flush=True)
        time.sleep(0.2)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out = out.rename(columns={
        "股票代码": "code_num", "股票简称": "name_s",
        "营业总收入-同比增长": "rev_yoy", "净利润-同比增长": "np_yoy",
        "净资产收益率": "roe", "销售毛利率": "gross_margin", "每股收益": "eps",
        "每股净资产": "bps", "所处行业": "industry",
    })
    out = pf.attach_available_date(out)
    out["code"] = out["code_num"].map(lambda c: f"{c}.SH" if c.startswith(("60", "68")) else f"{c}.SZ")
    out = out.sort_values(["code", "report_period"]).reset_index(drop=True)
    out.to_pickle(out_fp)
    print(f"全市场 PIT 面板 {len(out)} 行，{out['code'].nunique()} 只，{out['report_period'].nunique()} 期")
    return out


def main() -> None:
    out = build_market_pit(force=True)
    print(out.tail(5)[["code", "name_s", "report_period", "available_from", "rev_yoy", "np_yoy", "roe"]].to_string())


if __name__ == "__main__":
    main()
