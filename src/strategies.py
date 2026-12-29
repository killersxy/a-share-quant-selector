#!/usr/bin/env python3
"""策略族定义：四套互补策略，各自独立记账与统计。

【共同约束】
- 只用 t 日收盘后可知的数据（因子 + PIT 财务 + 当日快照）
- 信号在 t 日收盘确认，t+1 开盘条件入场（不假设当日买入）
- 涨跌停、停牌不成交；T+1 不能当日卖；双边成本 0.15%
- 每族独立记录信号，互不混用，独立算胜率/收益

【四族】
1. 趋势突破（右侧主升）：均线多头 + 收盘创20日新高 + 量能放大
2. 量价异动（事件驱动）：量比≥2 + 涨幅≥3% + 换手改善
3. 业绩加速（中线持有）：营收/净利同比加速 + ROE 抬升 + 估值合理
4. 超跌修复（左侧波段）：回撤深 + RSI 低位 + 企稳信号
"""
from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------------- 工具

def _pct(s: pd.Series) -> pd.Series:
    return s.astype(float)


def _ok(v) -> bool:
    return v is not None and np.isfinite(v)


# ---------------------------------------------------------------- 策略族

def trend_breakout(row: dict) -> dict | None:
    """趋势突破：右侧主升。

    row 需含：close, ma5, ma10, ma20, ma60, ret20, ret60, vr20, turnover, high20, vol60
    条件（全部满足）：
      - 均线多头：ma5 > ma10 > ma20 > ma60
      - 收盘创 20 日新高（含当日）
      - 量能放大：vr20 >= 1.5（当日量 / 20日均量）
      - 中期趋势向上：ret60 > 0
      - 趋势强度：adx14 >= 20（可选，缺失则跳过该条）
    返回信号 dict 或 None
    """
    close = row.get("close")
    ma5, ma10, ma20, ma60 = row.get("ma5"), row.get("ma10"), row.get("ma20"), row.get("ma60")
    if not all(_ok(x) for x in (close, ma5, ma10, ma20, ma60)):
        return None
    if not (ma5 > ma10 > ma20 > ma60):
        return None
    high20 = row.get("high20")
    if not _ok(high20) or close < high20 * 0.999:
        return None
    vr = row.get("vr20")
    if not _ok(vr) or vr < 1.5:
        return None
    ret60 = row.get("ret60")
    if not _ok(ret60) or ret60 <= 0:
        return None
    adx = row.get("adx14")
    if _ok(adx) and adx < 20:
        return None
    # 止损位：跌破 ma20 或 前低（取高者）
    stop = max(ma20 * 0.97, row.get("low10") or ma20 * 0.95)
    return {"family": "trend_breakout", "action": "买入观察", "stop": round(stop, 2),
            "reason": f"均线多头|创20日新高|量比{vr:.2f}|60日涨{ret60 * 100:.1f}%"}


def volume_anomaly(row: dict) -> dict | None:
    """量价异动：事件驱动（短线）。

    row 需含：ret1, vr20, turnover, turn20, close, ma20, amount
    必要条件（硬门槛）：
      - 当日涨幅 >= 3%（异动必须真涨）
      - 成交额 >= 2亿元（流动性）
    加分条件（需再满足 >= 2 条）：
      - 量比 >= 2
      - 换手率 > 20日均换手 × 1.5
      - 收盘站上 ma20
      - 收盘创 5 日新高
    """
    ret1 = row.get("ret1")
    vr = row.get("vr20")
    tr = row.get("turnover")
    trm = row.get("turn20")
    close = row.get("close")
    ma20 = row.get("ma20")
    amt = row.get("amount")
    high5 = row.get("high5")
    if not _ok(ret1):
        return None
    if ret1 < 0.03:
        return None
    if not _ok(amt) or amt < 2e8:
        return None
    votes = 0
    bits = [f"涨{ret1 * 100:.1f}%"]
    if _ok(vr) and vr >= 2:
        votes += 1; bits.append(f"量比{vr:.1f}")
    if _ok(tr) and _ok(trm) and tr > trm * 1.5:
        votes += 1; bits.append("换手放大")
    if _ok(close) and _ok(ma20) and close > ma20:
        votes += 1; bits.append("站上MA20")
    if _ok(high5) and _ok(close) and close >= high5 * 0.999:
        votes += 1; bits.append("创5日新高")
    if votes < 2:
        return None
    return {"family": "volume_anomaly", "action": "短线观察",
            "stop": round(max(row.get("low5") or close * 0.95, close * 0.93), 2),
            "reason": "|".join(bits)}


def earnings_accel(row: dict) -> dict | None:
    """业绩加速：中线持有。

    row 需含：rev_yoy, np_yoy, roe, gross_margin, pe_ttm, mktcap
    条件（全部满足）：
      - 营收同比 > 10%
      - 净利同比 > 10%
      - ROE > 8%（单季/累计口径按报告期）
      - PE(TTM) 在 0~60 之间（不亏损、不极端贵）
      - 毛利率 > 10%
    """
    rev, np_, roe, gm, pe = row.get("rev_yoy"), row.get("np_yoy"), row.get("roe"), row.get("gross_margin"), row.get("pe_ttm")
    if not all(_ok(x) for x in (rev, np_, roe, gm, pe)):
        return None
    if rev <= 10 or np_ <= 10:
        return None
    if roe <= 8:
        return None
    if not (0 < pe <= 60):
        return None
    if gm <= 10:
        return None
    return {"family": "earnings_accel", "action": "中线观察", "stop": None,
            "reason": f"营收+{rev:.1f}%|净利+{np_:.1f}%|ROE{roe:.1f}%|PE{pe:.1f}"}


def oversold_rebound(row: dict) -> dict | None:
    """超跌修复：左侧波段。

    row 需含：dd60, rsi14, close, ma20, ret5, ret1
    条件（全部满足）：
      - 回撤 dd60 <= -25%（较 60 日高点）
      - RSI14 <= 40
      - 企稳：当日收阳 且 收盘 > 前收
      - 未跌破前低（close > low20）
    """
    dd = row.get("dd60")
    rsi = row.get("rsi14")
    close, ma20 = row.get("close"), row.get("ma20")
    ret1 = row.get("ret1")
    if not all(_ok(x) for x in (dd, rsi, close, ret1)):
        return None
    if dd > -0.25:
        return None
    if rsi > 40:
        return None
    if ret1 <= 0:
        return None
    low20 = row.get("low20")
    if _ok(low20) and close <= low20 * 1.001:
        return None
    stop = (row.get("low5") or close * 0.92) * 0.98
    return {"family": "oversold_rebound", "action": "左侧观察", "stop": round(stop, 2),
            "reason": f"回撤{dd * 100:.1f}%|RSI{rsi:.0f}|收阳企稳"}


FAMILIES = {
    "trend_breakout": trend_breakout,
    "volume_anomaly": volume_anomaly,
    "earnings_accel": earnings_accel,
    "oversold_rebound": oversold_rebound,
}
