#!/usr/bin/env python3
"""构建 PIT（point-in-time）财务面板。

数据来源：akshare stock_yjbb_em(报告期) 全市场业绩报表
关键字段：股票代码、营业总收入-同比增长、净利润-同比增长、净资产收益率、销售毛利率、最新公告日期

PIT 规则：一条财务记录只有在「公告日 <= 当前日期」时才可知。
  本脚本把每个报告期的记录按公告日排序，输出 finance_pit.pkl，
  以及每只票每个报告期的公告日字典 ann_dates.json。

【重要依赖】仅当公告日字段可用时才建 PIT；若公告日缺失，用保守兜底日并标记 pit_proxy。
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import fetch  # noqa: E402

FIN_DIR = ROOT / "data" / "financial"
FIN_DIR.mkdir(parents=True, exist_ok=True)

REPORT_PERIODS = [
    "20221231", "20230331", "20230630", "20230930", "20231231",
    "20240331", "20240630", "20240930", "20241231",
    "20250331", "20250630", "20250930", "20251231",
    "20260331", "20260630", "20260930",
]

# 保守兜底公告日：报告期结束后的法定披露截止日（若公告日字段缺失）
FALLBACK_DAYS = {"0331": "-04-30", "0630": "-08-31", "0930": "-10-31", "1231": "-04-30_NEXT"}


def fetch_yjbb(period: str, force: bool = False) -> pd.DataFrame:
    cp = FIN_DIR / f"yjbb_{period}.pkl"
    if cp.exists() and not force:
        return pd.read_pickle(cp)
    import akshare as ak
    df = ak.stock_yjbb_em(date=period)
    df.to_pickle(cp)
    return df


def is_wanted(df: pd.DataFrame, codes: set[str]) -> pd.DataFrame:
    df = df.copy()
    df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
    return df[df["股票代码"].isin(codes)]


def build_pit(universe: list[dict], force: bool = False) -> pd.DataFrame:
    codes = {u["code"].split(".")[0] for u in universe}
    name_of = {u["code"].split(".")[0]: u["name"] for u in universe}
    frames = []
    for p in REPORT_PERIODS:
        try:
            raw = fetch_yjbb(p, force)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] {p} 业绩报表失败: {exc}")
            continue
        sub = is_wanted(raw, codes)
        if sub.empty:
            print(f"[WARN] {p} 目标股票为空")
            continue
        sub = sub.copy()
        sub["report_period"] = p
        sub["ann_date"] = pd.to_datetime(sub["最新公告日期"], errors="coerce").dt.strftime("%Y-%m-%d")
        # 兜底：若公告日缺失，用报告期后保守日
        fb = FALLBACK_DAYS[p[4:]]
        if fb == "-04-30_NEXT":
            fy = str(int(p[:4]) + 1) + "-04-30"
        else:
            fy = p[:4] + fb
        sub["ann_date"] = sub["ann_date"].fillna(fy)
        sub["pit_proxy"] = sub["最新公告日期"].isna()
        frames.append(sub[["股票代码", "股票简称", "report_period", "ann_date", "pit_proxy",
                           "营业总收入-同比增长", "净利润-同比增长", "净资产收益率", "销售毛利率", "每股收益"]])
        print(f"[OK] {p} {len(sub)}只")
        time.sleep(0.5)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out = out.rename(columns={
        "股票代码": "code_num", "股票简称": "name_s",
        "营业总收入-同比增长": "rev_yoy", "净利润-同比增长": "np_yoy",
        "净资产收益率": "roe", "销售毛利率": "gross_margin", "每股收益": "eps",
    })
    out["code"] = out["code_num"].map(lambda c: next((u["code"] for u in universe if u["code"].startswith(c + ".")), None))
    out = out.dropna(subset=["code"])
    out = out.sort_values(["code", "report_period"]).reset_index(drop=True)
    out.to_pickle(FIN_DIR / "finance_pit.pkl")
    ann = {}
    for c, g in out.groupby("code"):
        ann[c] = {str(r.report_period): r.ann_date for r in g.itertuples()}
    (FIN_DIR / "ann_dates.json").write_text(json.dumps(ann, ensure_ascii=False, indent=1), encoding="utf-8")
    out.to_csv(FIN_DIR / "finance_pit.csv", index=False)
    print(f"\nPIT 面板 {len(out)} 行")
    return out


def main() -> None:
    universe = json.loads((ROOT / "data" / "universe.json").read_text(encoding="utf-8"))
    print(f"== 构建 PIT 财务面板，{len(universe)} 只，{len(REPORT_PERIODS)} 期 ==")
    df = build_pit(universe)
    if len(df):
        print(df.tail(12)[["code", "report_period", "ann_date", "rev_yoy", "np_yoy", "roe", "gross_margin"]].to_string())


if __name__ == "__main__":
    main()
