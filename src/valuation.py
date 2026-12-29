#!/usr/bin/env python3
"""全市场估值：由 PIT 财务 + 股价推算 PE(TTM) / PB。

【为什么需要】
- 核心池 10 只有 Wind 快照的现成 PE(TTM)/PB；
- 全市场没有免费的历史估值序列（百度估值逐只抓太慢、东财限流）。
- 但 PIT 财务里有「每股收益」「每股净资产」，乘上当日收盘价即可推 PE/PB。

【口径（保守，避免未来函数）】
- 每股收益取「最近一期已披露」的累计 EPS，TTM 近似：
    TTM_EPS = 最近年报 EPS + 本期累计 EPS - 去年同期累计 EPS
  当只有年报时 TTM_EPS = 年报 EPS
- PE(TTM) = 收盘价 / TTM_EPS（EPS<=0 记为 NaN，对应「亏损不参与」）
- PB = 收盘价 / BPS（BPS<=0 记为 NaN）
- 只在 available_from <= date 的期数里取，严格 as-of

【已知近似】
- 用 EPS 而非归母净利润/总市值，未考虑股本变动（增发/回购）
- TTM 用累计 EPS 拼装，与 Wind 的 TTM 口径可能有小幅差异（已用核心池对照验证）
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _period_key(p: str) -> str:
    return str(p)


def ttm_eps_by_period(g: pd.DataFrame) -> pd.DataFrame:
    """给单只票的 PIT 财务表补 ttm_eps 列（按 available_from 升序）。"""
    g = g.sort_values(["available_from", "report_period"]).copy()
    g["_rp"] = g["report_period"].astype(str)
    eps = {(r["_rp"]): r["eps"] for _, r in g.iterrows()}
    out = []
    for _, r in g.iterrows():
        rp = r["_rp"]
        y, md = rp[:4], rp[4:]
        cur = r.get("eps")
        if md == "1231":
            ttm = cur
        else:
            prev = eps.get(f"{int(y) - 1}{md}")
            last_ann = eps.get(f"{int(y) - 1}1231")
            if cur is not None and prev is not None and last_ann is not None and np.isfinite(cur) and np.isfinite(prev) and np.isfinite(last_ann):
                ttm = last_ann + cur - prev
            elif cur is not None and np.isfinite(cur):
                # 缺去年同期：用本期累计 × 年化系数（保守近似）
                k = {"0331": 4.0, "0630": 2.0, "0930": 4 / 3}.get(md, 1.0)
                ttm = cur * k
            else:
                ttm = np.nan
        out.append(ttm)
    g["ttm_eps"] = out
    return g


def build_valuation(pit: pd.DataFrame) -> pd.DataFrame:
    """全市场 PIT 财务 → 每只票每个可用日的 (pe_ttm, pb) 序列（长表）。

    返回列：code, available_from, ttm_eps, bps, pe_ttm_eps（仅 EPS 口径，PE 还需乘价格）
    实际 PE/PB 需在引擎里用当日收盘价算：pe = close / ttm_eps。
    """
    frames = []
    for code, g in pit.groupby("code"):
        if "eps" not in g.columns:
            continue
        g = ttm_eps_by_period(g)
        frames.append(g[["code", "available_from", "report_period", "ttm_eps", "bps", "roe",
                         "gross_margin", "rev_yoy", "np_yoy", "industry"]])
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    # 同一天有多期（年报与一季报同为 04-30）：保留报告期更晚的那条（更新）
    out["report_period"] = out["report_period"].astype(str)
    out = out.sort_values(["code", "available_from", "report_period"]).drop_duplicates(
        ["code", "available_from"], keep="last").reset_index(drop=True)
    return out
