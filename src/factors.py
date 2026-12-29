#!/usr/bin/env python3
"""因子层：五维打分（趋势动量 / 量价资金 / 质量成长 / 估值 / 波动风险）。

【设计原则】
1. 无未来函数：任一 t 日的因子只用 t 日及之前的数据
2. 双口径打分：时序分位（相对自身历史）+ 池内分位（相对同池 peers）
   —— 池子只有 10 只，纯截面分位会退化成 10% 一档的粗排序
3. 数据缺失 → 该维 NaN 并标记，不补 0、不猜值
4. 财务数据按「公告日」对齐，不用报告期（见 quality_factors）

【因子构建】
时序部分：对每只票用 Wind 前复权日K算指标，滚动窗口转为自身历史分位（0~100）
截面部分：同一交易日对池内 10 只做百分位排序（0~100）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# 五维权重（可调，改动需记录版本）
DEFAULT_WEIGHTS = {
    "趋势动量": 0.30,
    "量价资金": 0.25,
    "质量成长": 0.20,
    "估值": 0.15,
    "波动风险": 0.10,
}


# ---------------------------------------------------------------- 时序因子

def rolling_pct(s: pd.Series, window: int = 250, min_periods: int = 60) -> pd.Series:
    """滚动分位（0~100）：当前值在自身过去 window 日中的百分位。"""
    def f(x):
        if len(x) < min_periods:
            return np.nan
        last = x[-1]
        if not np.isfinite(last):
            return np.nan
        return float((x < last).sum()) / max(len(x) - 1, 1) * 100.0
    return s.rolling(window, min_periods=min_periods).apply(f, raw=True)


def build_price_factors(df: pd.DataFrame) -> pd.DataFrame:
    """单票日频技术指标（输入：date/open/high/low/close/volume/amount/turnover，前复权）。"""
    d = df.sort_values("date").reset_index(drop=True).copy()
    c, h, l, v = d["close"], d["high"], d["low"], d["volume"]
    n = len(d)

    for w in (5, 10, 20, 60, 120, 250):
        d[f"ma{w}"] = c.rolling(w, min_periods=max(3, w // 2)).mean()

    d["ret1"] = c.pct_change()
    d["ret5"] = c.pct_change(5)
    d["ret20"] = c.pct_change(20)
    d["ret60"] = c.pct_change(60)
    d["ret250"] = c.pct_change(250)

    d["bias20"] = c / d["ma20"] - 1
    d["bias60"] = c / d["ma60"] - 1
    d["ma_align"] = ((d["ma5"] > d["ma10"]) & (d["ma10"] > d["ma20"]) & (d["ma20"] > d["ma60"])).astype(float)
    d["ma_align"] = d["ma_align"].where(d["ma60"].notna())

    d["vol20"] = d["ret1"].rolling(20, min_periods=10).std() * np.sqrt(244)
    d["vol60"] = d["ret1"].rolling(60, min_periods=20).std() * np.sqrt(244)
    neg = d["ret1"].where(d["ret1"] < 0, 0.0)
    d["downvol60"] = neg.rolling(60, min_periods=20).std() * np.sqrt(244)

    d["dd60"] = c / c.rolling(60, min_periods=20).max() - 1
    d["dd250"] = c / c.rolling(250, min_periods=60).max() - 1

    d["vma20"] = v.rolling(20, min_periods=10).mean()
    d["vr20"] = v / d["vma20"].replace(0, np.nan)
    if "turnover" in d:
        d["turn20"] = d["turnover"].rolling(20, min_periods=10).mean()
    else:
        d["turn20"] = np.nan

    # 放量上涨强度（只对上涨日计）
    d["up_vol_strength"] = d["ret1"].clip(lower=0) * d["vr20"].clip(upper=5)

    # ADX 近似（趋势强度）
    up = h.diff()
    dn = -l.diff()
    plus_dm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=d.index)
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=d.index)
    tr = pd.concat([(h - l), (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr14 = tr.rolling(14, min_periods=7).mean()
    pdi = 100 * plus_dm.rolling(14, min_periods=7).mean() / atr14.replace(0, np.nan)
    mdi = 100 * minus_dm.rolling(14, min_periods=7).mean() / atr14.replace(0, np.nan)
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    d["adx14"] = dx.rolling(14, min_periods=7).mean()

    d["sharpe20"] = d["ret20"] / d["vol20"].replace(0, np.nan)
    d["tradable"] = (d["volume"] > 0)
    return d


def trend_score(d: pd.DataFrame, win: int = 250) -> pd.Series:
    """趋势动量分：相对自身历史的综合位置 0~100。"""
    comp = (
        0.30 * rolling_pct(d["ret20"], win)
        + 0.25 * rolling_pct(d["ret60"], win)
        + 0.20 * rolling_pct(d["bias20"], win)
        + 0.15 * rolling_pct(d["adx14"], win)
        + 0.10 * d["ma_align"] * 100
    )
    return comp


def volume_score(d: pd.DataFrame, win: int = 250) -> pd.Series:
    """量价资金分（仅 K 线口径；资金流数据由快照维度并入）。"""
    comp = (
        0.40 * rolling_pct(d["vr20"], win)
        + 0.25 * rolling_pct(d["turn20"], win)
        + 0.20 * rolling_pct(d["up_vol_strength"], win)
        + 0.15 * rolling_pct(d["vr20"] * d["ret1"].abs(), win)
    )
    return comp


def risk_score(d: pd.DataFrame, win: int = 250) -> pd.Series:
    """波动风险分 0~100：越低波动 → 越高分（正向打分，已反向）。"""
    # 波动率、回撤越小越好；故用 100 - 分位
    comp = (
        0.40 * (100 - rolling_pct(d["vol60"], win))
        + 0.30 * (100 - rolling_pct(d["downvol60"], win))
        + 0.30 * (100 - rolling_pct(d["dd60"], win))
    )
    return comp


# ---------------------------------------------------------------- 质量成长（PIT）

def build_quality_panel(fin: dict, dates_index: pd.Index) -> pd.DataFrame:
    """由财务摘要（按报告期）+ 业绩报表公告日 → PIT 质量成长指标。

    fin: {code: {report_period: {指标: 值}}}
    返回 DataFrame(index=date, columns=[code...]) 的 PIT 指标字典 list[dict]
    说明：公告日缺失时，用报告期后保守基准日（季报次月末、年报次年4月末）作为
    publish_proxy，并在输出中标记 pit_proxy=True。
    """
    raise NotImplementedError("由 quality.py 实现")
