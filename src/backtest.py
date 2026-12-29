#!/usr/bin/env python3
"""回测引擎：日K「收盘确认 → 次日开盘条件入场」。

【模拟规则】（与既有复盘看板的模拟口径对齐）
- 信号在 t 日收盘确认（只用 t 日及之前数据）
- t+1 日开盘入场，要求：
  · 未涨停开盘（开盘价 < 涨停价×0.999），否则视为一字板无法成交 → 跳过
  · 未停牌（volume > 0）
  · 开盘相对前收的跳空在 [-1%, +3%] 内，否则放弃（追高/低开过大都不做）
  · 开盘价高于防守位（stop）
- T+1：入场次日才能卖出（A股规则）
- 止损：跌破 stop 即止损；止盈：2R（R = 入场价 - stop）
- 最长持有 N 个交易日（默认 5）
- 成本：双边各 0.15%（佣金+印花税+滑点），另算 2 倍摩擦压力
- 同日触发止损与止盈：保守取止损
- 缺数据/一字板/停牌：不成交，不计输赢

【输出】逐笔交易明细 + 汇总指标（胜率、平均收益、盈亏比、最大回撤）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

COST_PER_SIDE = 0.0015          # 单边成本
COST_STRESS = 0.0030            # 2 倍摩擦压力
MAX_HOLD = 5                    # 最长持有交易日
REWARD_RISK = 2.0               # 止盈 = 2R
GAP_MIN, GAP_MAX = -0.01, 0.03  # 入场跳空窗口


def simulate_trade(signal: dict, bars: list[dict], cost: float = COST_PER_SIDE) -> dict:
    """对单个信号做逐笔模拟。bars 为信号日之后（含次日）的日K序列。

    signal: {code, name, family, date, close, stop, ...}
    返回交易结果 dict。
    """
    date = signal["date"]
    stop = signal.get("stop")
    entry_ready = False
    entry_price = entry_px = None
    shares = 1.0  # 名义 1 单位

    # 1) 找入场日：t+1 起第一个可交易日
    entry_idx = None
    for i, b in enumerate(bars):
        if b["date"] <= date:
            continue
        prev_close = b.get("prev_close")
        o = b["open"]
        if b.get("volume", 0) <= 0:
            continue  # 停牌
        limit_up = b.get("limit_up")
        if limit_up and o >= limit_up * 0.999:
            return {"status": "SKIPPED", "reason": "一字涨停无法成交", "entryDate": None}
        gap = o / prev_close - 1 if prev_close else 0
        if gap > GAP_MAX or gap < GAP_MIN:
            return {"status": "SKIPPED", "reason": f"跳空{gap * 100:.1f}%超出窗口", "entryDate": None}
        if stop is not None and o <= stop:
            return {"status": "SKIPPED", "reason": "开盘已破防守位", "entryDate": None}
        entry_idx = i
        entry_price = o
        break
    if entry_idx is None:
        return {"status": "NO_DATA", "reason": "无后续交易日数据", "entryDate": None}

    # 2) 持有期：从入场次日开始检查（T+1）
    R = entry_price - stop if stop is not None and stop < entry_price else entry_price * 0.05
    target = entry_price + REWARD_RISK * R if stop is not None else None

    exit_price = exit_reason = exit_date = None
    held = 0
    for j in range(entry_idx + 1, len(bars)):
        b = bars[j]
        held += 1
        h, l, c, o = b["high"], b["low"], b["close"], b["open"]
        # 跳空低开跌破止损 → 按开盘价成交（更保守，贴近真实）
        if stop is not None and o <= stop:
            exit_price, exit_reason, exit_date = o, "STOP_GAP", b["date"]
            break
        # 同日止损与止盈：保守取止损
        if stop is not None and l <= stop:
            exit_price, exit_reason, exit_date = stop, "STOP", b["date"]
            break
        if target is not None and h >= target:
            exit_price, exit_reason, exit_date = target, "TARGET", b["date"]
            break
        if held >= MAX_HOLD:
            exit_price, exit_reason, exit_date = c, "TIME", b["date"]
            break
    if exit_price is None:
        last = bars[-1]
        exit_price, exit_reason, exit_date = last["close"], "OPEN", last["date"]

    gross = exit_price / entry_price - 1
    net = (1 - cost) * (1 + gross) * (1 - cost) - 1
    stress = (1 - COST_STRESS) * (1 + gross) * (1 - COST_STRESS) - 1
    return {
        "status": "CLOSED", "entryDate": bars[entry_idx]["date"], "entryPrice": round(entry_price, 3),
        "exitDate": exit_date, "exitPrice": round(exit_price, 3), "exitReason": exit_reason,
        "gross": round(gross * 100, 2), "net": round(net * 100, 2), "stress": round(stress * 100, 2),
        "heldSessions": held, "stop": stop, "target": round(target, 3) if target else None,
    }


def summarize(trades: list[dict], notional: float = 10000.0, capital: float = 1000000.0) -> dict:
    """汇总一批已平仓交易。

    净值口径：每笔独立名义本金 1 万元（与既有复盘看板模拟一致，非全仓复利）；
    按平仓时间先后累计，初始资金 100 万元，最大回撤为净值相对峰值的回撤（占总资金%）。
    这样避免把连续亏损按复利放大成失真数字。
    """
    closed = [t for t in trades if t.get("status") == "CLOSED"]
    n = len(closed)
    if n == 0:
        return {"n": 0, "winRate": None, "avgNet": None, "avgStress": None,
                "profitFactor": None, "totalPnL": None, "maxDD": None, "trades": 0}
    closed = sorted(closed, key=lambda t: t.get("exitDate") or "")
    nets = [t["net"] for t in closed]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None
    eq = [capital]
    for x in nets:
        eq.append(eq[-1] + notional * x / 100.0)
    total_pnl = eq[-1] - capital
    peak, mdd = capital, 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return {
        "n": n, "winRate": round(len(wins) / n * 100, 1),
        "avgNet": round(float(np.mean(nets)), 2),
        "avgStress": round(float(np.mean([t["stress"] for t in closed])), 2),
        "profitFactor": round(pf, 2) if pf else None,
        "totalPnL": round(total_pnl, 0),
        "maxDD": round(mdd * 100, 2),
        "trades": n,
    }
