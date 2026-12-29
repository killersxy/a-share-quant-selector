#!/usr/bin/env python3
"""PIT 公告日对齐：把财务摘要（按报告期）转成「某交易日可知」的财务面板。

【为什么不用 stock_yjbb_em 的最新公告日期】
实测该字段是「该报告期数据最近一次更新日期」，会被追溯修订拉晚
（如金盘科技 2023 年报显示 2025-04-03），作 PIT 会系统性延迟，不可用。

【采用口径】法定披露截止日（保守上界）：
  年报(1231)   → 次年 04-30
  一季报(0331) → 当年 04-30
  中报(0630)   → 当年 08-31
  三季报(0930) → 当年 10-31
这是「该数据最晚可知日」的保守上界：若公司早披露，延后使用只会让
因子生效偏晚，不会引入未来函数（保守偏误，不虚高）。

输出：
- data/financial/pit_finance.pkl  每只票每个交易日可用的财务指标（长表）
- 同时保留 data/financial/finance_pit.pkl（原业绩报表，含增速/ROE/毛利率）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
FIN_DIR = ROOT / "data" / "financial"
FIN_DIR.mkdir(parents=True, exist_ok=True)


def legal_deadline(report_period: str) -> str:
    """法定披露截止日（保守上界）。report_period 形如 '20241231'。"""
    y, md = report_period[:4], report_period[4:]
    if md == "1231":
        return f"{int(y) + 1}-04-30"
    if md == "0331":
        return f"{y}-04-30"
    if md == "0630":
        return f"{y}-08-31"
    if md == "0930":
        return f"{y}-10-31"
    raise ValueError(f"未知报告期 {report_period}")


def attach_available_date(df: pd.DataFrame) -> pd.DataFrame:
    """给每条财务记录加上 available_from（法定截止日，保守 PIT）。"""
    df = df.copy()
    df["available_from"] = df["report_period"].astype(str).map(legal_deadline)
    df["ann_date"] = df["available_from"]  # 统一字段名，覆盖旧的不可靠值
    df["pit_note"] = "法定披露截止日（保守上界）"
    return df


def build() -> pd.DataFrame:
    src = FIN_DIR / "finance_pit.pkl"
    if not src.exists():
        raise FileNotFoundError("先运行 build_financial.py 生成 finance_pit.pkl")
    df = pd.read_pickle(src)
    out = attach_available_date(df)
    out.to_pickle(FIN_DIR / "pit_finance.pkl")
    out.to_csv(FIN_DIR / "pit_finance.csv", index=False)
    print(f"PIT 财务面板 {len(out)} 行，可用日期范围 {out['available_from'].min()} → {out['available_from'].max()}")
    print(out.tail(10)[["code", "report_period", "available_from", "rev_yoy", "np_yoy", "roe", "gross_margin"]].to_string())
    return out


if __name__ == "__main__":
    build()
