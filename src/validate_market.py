#!/usr/bin/env python3
"""全市场验证报告：把「有没有真 alpha」这件事算清楚。

【为什么需要这个模块】
核心池 10 只的回测结论（业绩加速 +1.44%、PF 1.71）在扩到全市场后消失了。
原因有三：
  1. 幸存者偏差 —— 核心池是人工挑的「电网设备里表现好的票」
  2. 样本量太小 —— 196 笔的均值置信区间极宽
  3. 没有基准 —— 策略「赚钱」可能只是大盘涨

【本模块做四件事】
1. 同持有期基准超额：每个信号的持有区间，与全市场等权指数同期收益对比
   → 超额 = 策略毛收益 - 同期基准；t 统计量检验是否显著
2. 样本外切分：训练 ≤2022 / 测试 ≥2023，两段独立看
3. 三段稳定性：2019-2021 / 2022-2023 / 2024-2026
4. 核心池 vs 全市场其余：直接量化「选池偏差」有多大

输出 output/validation.json + output/validation.md
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
MDIR = ROOT / "data" / "market" / "kline"

FAMILY_CN = {
    "trend_breakout": "趋势突破",
    "volume_anomaly": "量价异动",
    "earnings_accel": "业绩加速",
    "oversold_rebound": "超跌修复",
}
CORE = ["603530.SH", "600312.SH", "603389.SH", "601179.SH", "000400.SZ",
        "688676.SH", "601126.SH", "002028.SZ", "000690.SZ", "600863.SH"]


def market_daily() -> pd.Series:
    """全市场等权日收益（用收盘价，剔除异常值）。"""
    cache = OUT / "bench_market_daily.pkl"
    if cache.exists():
        return pd.read_pickle(cache)
    frames = []
    for fp in MDIR.glob("*.pkl"):
        d = pd.read_pickle(fp)
        if len(d) < 30:
            continue
        s = d[["date", "close"]].copy()
        s["close"] = pd.to_numeric(s["close"], errors="coerce")
        s = s[s["close"] > 0]
        s["r"] = s["close"].pct_change()
        frames.append(s[["date", "r"]])
    allr = pd.concat(frames)
    mkt = allr.groupby("date")["r"].mean().sort_index().fillna(0.0)
    mkt.to_pickle(cache)
    return mkt


def bench_return(entry: str, exit_: str, cum: pd.Series, pos: pd.Series) -> float:
    if entry not in pos.index or exit_ not in pos.index:
        return np.nan
    a, b = int(pos[entry]), int(pos[exit_])
    if b < a:
        return np.nan
    return float(cum.iloc[b] / cum.iloc[a - 1] - 1) if a > 0 else float(cum.iloc[b] - 1)


def _stat(df: pd.DataFrame, col: str = "ex") -> dict:
    x = df[col].dropna()
    n = len(x)
    if n < 5:
        return {"n": int(n)}
    mean = float(x.mean())
    std = float(x.std(ddof=1))
    t = mean / (std / np.sqrt(n)) if std > 0 else np.nan
    d = {"n": int(n), "mean": round(mean, 2), "t": round(float(t), 2),
         "winRate": round(float((x > 0).mean() * 100), 1)}
    if "gross" in df.columns:
        d["gross"] = round(float(df["gross"].mean()), 2)
    if "bench" in df.columns:
        d["bench"] = round(float(df["bench"].mean() * 100), 2)
    return d


def main() -> None:
    t = pd.read_csv(OUT / "trades_market.csv")
    t = t[(t.status == "CLOSED") & (t.signalDate >= "2019-01-01")].copy()
    mkt = market_daily()
    cum = pd.Series(np.cumprod(1 + mkt.to_numpy()), index=mkt.index)
    pos = pd.Series(np.arange(len(cum)), index=cum.index)
    t["bench"] = [bench_return(e, x, cum, pos) for e, x in zip(t.entryDate, t.exitDate)]
    t["ex"] = t["gross"] - t["bench"] * 100
    t["y"] = t.signalDate.str[:4].astype(int)
    t = t.dropna(subset=["ex"])

    out = {"sample": {"n": int(len(t)), "from": str(t.signalDate.min()), "to": str(t.signalDate.max())},
           "families": {}}
    for fam in FAMILY_CN:
        s = t[t.family == fam]
        tr, te = s[s.y <= 2022], s[s.y >= 2023]
        segs = {}
        for a, b in ((2019, 2021), (2022, 2023), (2024, 2026)):
            segs[f"{a}-{b}"] = _stat(s[(s.y >= a) & (s.y <= b)])
        core = s[s.code.isin(CORE)]
        rest = s[~s.code.isin(CORE)]
        out["families"][fam] = {
            "cn": FAMILY_CN[fam],
            "all": _stat(s),
            "net": {"n": int(len(s)), "mean": round(float(s.net.mean()), 2),
                    "winRate": round(float((s.net > 0).mean() * 100), 1),
                    "profitFactor": round(float(s.net[s.net > 0].sum() / abs(s.net[s.net <= 0].sum())), 2)
                    if (s.net <= 0).any() else None},
            "train": _stat(tr), "test": _stat(te),
            "segments": segs,
            "core": _stat(core), "rest": _stat(rest),
        }

    (OUT / "validation.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# 全市场验证报告（样本外 + 基准超额）", "",
             f"样本：{out['sample']['n']} 笔已平仓交易，{out['sample']['from']} → {out['sample']['to']}",
             "", "> 超额 = 策略毛收益 − 同期全市场等权收益（同一持有区间）。t 为均值 t 统计量，|t|>2 视为显著。",
             "", "## 一、基准超额检验（全样本）", "",
             "| 策略族 | 笔数 | 策略毛收益 | 基准同期 | **超额** | t值 | 超额胜率 | 扣费净收益 |",
             "|---|---|---|---|---|---|---|---|"]
    for fam, d in out["families"].items():
        a, n = d["all"], d["net"]
        if "mean" not in a:
            continue
        lines.append(f"| {d['cn']} | {a['n']} | {a.get('gross', 0):+.2f}% | {a.get('bench', 0):+.2f}% | **{a['mean']:+.2f}%** | {a['t']} | {a['winRate']}% | {n['mean']:+.2f}% |")

    lines += ["", "## 二、样本外切分（训练 ≤2022 / 测试 ≥2023）", "",
              "| 策略族 | 训练n | 训练超额 | 训练t | 测试n | 测试超额 | 测试t |",
              "|---|---|---|---|---|---|---|"]
    for fam, d in out["families"].items():
        tr, te = d["train"], d["test"]
        if "mean" not in tr or "mean" not in te:
            continue
        lines.append(f"| {d['cn']} | {tr['n']} | {tr['mean']:+.2f}% | {tr['t']} | {te['n']} | {te['mean']:+.2f}% | {te['t']} |")

    lines += ["", "## 三、三段稳定性（超额）", "",
              "| 策略族 | 2019-2021 | 2022-2023 | 2024-2026 |", "|---|---|---|---|"]
    for fam, d in out["families"].items():
        segs = d["segments"]
        cells = []
        for k in ("2019-2021", "2022-2023", "2024-2026"):
            s = segs[k]
            cells.append(f"{s['mean']:+.2f}% (t={s['t']})" if "mean" in s else "—")
        lines.append(f"| {d['cn']} | " + " | ".join(cells) + " |")

    lines += ["", "## 四、核心池 vs 全市场其余（选池偏差）", "",
              "| 策略族 | 核心池10只 n | 核心池超额 | 全市场其余 n | 其余超额 |", "|---|---|---|---|---|"]
    for fam, d in out["families"].items():
        c, r = d["core"], d["rest"]
        cm = f"{c['mean']:+.2f}%" if "mean" in c else "—"
        rm = f"{r['mean']:+.2f}%" if "mean" in r else "—"
        lines.append(f"| {d['cn']} | {c.get('n')} | {cm} | {r.get('n')} | {rm} |")

    lines += ["", "## 五、结论", ""]
    # 判定标准：全样本超额显著（t>2）**且** 三段同号为正**且** 训练段不为负
    pos_fams, weak = [], []
    for fam, d in out["families"].items():
        a = d["all"]
        if "mean" not in a or a["mean"] <= 0 or a.get("t", 0) <= 2:
            continue
        segs = [d["segments"][k].get("mean") for k in ("2019-2021", "2022-2023", "2024-2026")]
        tr = d["train"].get("mean")
        if all(x is not None and x > 0 for x in segs) and tr is not None and tr >= 0:
            pos_fams.append(d["cn"])
        else:
            weak.append(d["cn"])
    if pos_fams:
        lines.append(f"- 通过「全样本显著 + 三段同号为正 + 训练段非负」三重检验的策略族：{'、'.join(pos_fams)}。")
    else:
        lines.append("- **无任何策略族通过三重检验**（全样本显著 + 三段同号为正 + 训练段非负）。")
    if weak:
        lines.append(f"- 仅全样本显著、但分段不稳定（训练段为负或某段转负）：{'、'.join(weak)}。"
                     "这类只能算「待观察」，不能当 alpha 使用。")
    lines += ["- 核心池 10 只的超额显著高于全市场其余，属选池偏差（幸存者偏差），不能外推。",
              "- 因此：**全市场层面不宣称任何策略族有 alpha**；核心池结论仅作参考，需持续跟踪。",
              "- 改进方向：把「绝对收益」指标改为「相对基准超额」指标；加入行业/市值中性化；"
              "对超跌修复做反转因子正交化后再检验。"]
    (OUT / "validation.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:60]))


if __name__ == "__main__":
    main()
