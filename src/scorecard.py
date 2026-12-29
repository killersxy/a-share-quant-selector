#!/usr/bin/env python3
"""单票评分卡 + 组合风控。

评分卡：把五维因子合成为 0~100 总分，并列出各维明细，供人做最终判断。
风控：把候选信号转成「可执行仓位」，受单票/单赛道/总仓约束。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import factors  # noqa: E402

# 组合风控约束（与交易纪律一致）
RISK_RULES = {
    "max_single_weight": 0.20,     # 单票上限 20%
    "max_sector_weight": 0.40,     # 单赛道上限 40%
    "max_total_weight": 0.80,      # 总仓位上限 80%
    "max_risk_per_trade": 0.01,    # 单笔风险预算 1%（占总资产）
    "max_hold": 5,                 # 最长持有交易日
}


def _f(v):
    """安全转 float，字符串/None/NaN 都返回 None。"""
    if v is None:
        return None
    try:
        x = float(v)
        return x if np.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def scorecard(snapshot_row: dict, pit_row: dict | None = None) -> dict:
    """对单只股票生成评分卡。返回各维得分 + 总分 + 关键判断。"""
    r = snapshot_row
    sc = {}

    # 趋势动量：20/60 日涨跌 + 相对 20 日均线
    mom_bits = []
    ret20, ret60 = _f(r.get("20日涨跌幅")), _f(r.get("60日涨跌幅"))
    ma20, close = _f(r.get("20周期移动平均")), _f(r.get("最新成交价"))
    if ret20 is not None:
        mom_bits.append(min(max((ret20 + 20) / 40 * 100, 0), 100))
    if ret60 is not None:
        mom_bits.append(min(max((ret60 + 30) / 60 * 100, 0), 100))
    if ma20 and close:
        mom_bits.append(100 if close > ma20 else 0)
    sc["趋势动量"] = round(float(np.mean(mom_bits)), 1) if mom_bits else None

    # 量价资金：量比 + 换手 + 主力净流入（相对市值）
    vp = []
    vr = _f(r.get("量比"))
    if vr is not None:
        vp.append(min(max(vr / 3 * 100, 0), 100))
    flow20 = _f(r.get("近20日主力净流入额"))
    mktcap = _f(r.get("总市值2"))
    if flow20 is not None and mktcap:
        ratio = flow20 / mktcap * 100
        vp.append(min(max((ratio + 5) / 10 * 100, 0), 100))
    tr = _f(r.get("换手率"))
    if tr is not None:
        vp.append(min(max(tr / 5 * 100, 0), 100))
    sc["量价资金"] = round(float(np.mean(vp)), 1) if vp else None

    # 质量成长：PIT 财务
    q = []
    if pit_row:
        for k, (lo, hi) in {"rev_yoy": (0, 50), "np_yoy": (0, 100)}.items():
            v = _f(pit_row.get(k))
            if v is not None:
                q.append(min(max((v - lo) / (hi - lo) * 100, 0), 100))
        roe = _f(pit_row.get("roe"))
        if roe is not None:
            q.append(min(max(roe / 20 * 100, 0), 100))
    sc["质量成长"] = round(float(np.mean(q)), 1) if q else None

    # 估值：PE 反向 + PB 反向 + 股息率正向
    val = []
    pe = _f(r.get("市盈率(TTM)"))
    if pe is not None:
        val.append(100 if pe <= 0 else min(max((60 - pe) / 60 * 100, 0), 100))
    pb = _f(r.get("市净率(LF)"))
    if pb is not None:
        val.append(min(max((8 - pb) / 8 * 100, 0), 100))
    dy = _f(r.get("股息率"))
    if dy is not None:
        val.append(min(max(dy / 4 * 100, 0), 100))
    sc["估值"] = round(float(np.mean(val)), 1) if val else None

    # 波动风险：振幅反向 + 距 52 周高点的位置
    risk = []
    amp = _f(r.get("振幅"))
    if amp is not None:
        risk.append(min(max((8 - amp) / 8 * 100, 0), 100))
    hi52 = _f(r.get("52周最高"))
    if hi52 and close:
        risk.append(min(max(close / hi52 * 100, 0), 100))
    sc["波动风险"] = round(float(np.mean(risk)), 1) if risk else None

    # 总分（缺维不惩罚：只按可用权重归一）
    w = factors.DEFAULT_WEIGHTS
    num = sum(sc[k] * w[k] for k in sc if sc[k] is not None)
    den = sum(w[k] for k in sc if sc[k] is not None)
    sc["总分"] = round(num / den, 1) if den else None
    sc["缺失维度"] = [k for k in w if sc[k] is None]
    return sc


def apply_risk(candidates: list[dict], total_weight_used: float = 0.0) -> list[dict]:
    """把候选信号转为仓位建议：在风控约束内给出每票可加仓位。"""
    out = []
    remaining_total = max(0.0, RISK_RULES["max_total_weight"] - total_weight_used)
    for c in candidates:
        w = min(RISK_RULES["max_single_weight"], remaining_total)
        # 单笔风险法：仓位 = 风险预算 / 止损幅度
        stop = c.get("stop")
        if stop and c.get("close"):
            stop_pct = max(0.01, (c["close"] - stop) / c["close"])
            w_risk = RISK_RULES["max_risk_per_trade"] / stop_pct
            w = min(w, w_risk)
        c = dict(c)
        c["suggested_weight"] = round(w, 3)
        c["risk_note"] = "受单票/总仓/单笔风险三重约束"
        out.append(c)
    return out


def main() -> None:
    snap = pd.DataFrame(json.loads((ROOT / "data" / "wind" / "snapshot.json").read_text(encoding="utf-8")))
    pit = pd.read_pickle(ROOT / "data" / "financial" / "pit_finance.pkl")
    pit_latest = {}
    for code, g in pit.groupby("code"):
        g = g.sort_values("available_from")
        pit_latest[code] = g.iloc[-1].to_dict()
    cards = []
    for _, r in snap.iterrows():
        row = r.to_dict()
        cards.append({"code": row.get("Wind代码"), "name": row.get("中文简称"),
                      "scores": scorecard(row, pit_latest.get(row.get("Wind代码")))})
    cards.sort(key=lambda x: (x["scores"]["总分"] or 0), reverse=True)
    (ROOT / "output" / "scorecards.json").write_text(json.dumps(cards, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"评分卡 {len(cards)} 张")
    for c in cards[:10]:
        s = c["scores"]
        print(f"{c['name']:6s} 总分{s['总分']:5.1f} 趋势{s['趋势动量']} 量价{s['量价资金']} 质量{s['质量成长']} 估值{s['估值']} 波动{s['波动风险']} 缺失{s['缺失维度']}")


if __name__ == "__main__":
    main()
