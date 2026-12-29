#!/usr/bin/env python3
"""全市场引擎：向量化信号 + 逐票回测。

【与 engine.py 的关系】
- engine.py 保留为「核心池 10 只」管线（Wind 数据，每日 1 次快照）
- 本文件是「全市场 ~5000 只」管线，用于：
  a) 全市场回测验证（样本量从 196 笔 → 数千笔，检验策略是否真有边际）
  b) 每日全市场信号扫描（免费源日K + PIT 财务）

【性能设计】
- 逐票处理（加载 → 算因子 → 算信号 → 回测 → 释放），内存只占 1 只票
- 信号判定用 numpy 布尔向量化，与 strategies.py 逐行判据逐条等价
  （见 verify_equivalence()，对核心池做逐日逐票比对）
- 回测复用 backtest.simulate_trade，但用 numpy 数组而非 to_dict

【数据源】
- 日K：data/wind/kline（核心池，Wind）优先；否则 data/market/kline（全市场，新浪）
- 财务：data/financial/pit_market.pkl（全市场，PIT 法定截止日）
- 估值：PE(TTM)=close/ttm_eps，PB=close/bps（valuation.py 推算，核心池对照 Wind 误差<3%）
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
import strategies  # noqa: E402
import backtest  # noqa: E402
import valuation  # noqa: E402

OUT = ROOT / "output"
WDIR = ROOT / "data" / "wind" / "kline"
MDIR = ROOT / "data" / "market" / "kline"
PIT_MARKET = ROOT / "data" / "financial" / "pit_market.pkl"
POOL = ROOT / "data" / "market" / "pool.json"

FAMILIES = ["trend_breakout", "volume_anomaly", "earnings_accel", "oversold_rebound"]


def limit_up_ratio(code: str) -> float:
    num = code.split(".")[0]
    if num.startswith(("300", "301", "688")):
        return 0.20
    if num.startswith(("8", "92", "4")):
        return 0.30
    return 0.10


def attach_indicators(df: pd.DataFrame) -> pd.DataFrame:
    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    df["rsi14"] = 100 - 100 / (1 + rs)
    df["low5"] = df["low"].rolling(5, min_periods=2).min()
    df["low10"] = df["low"].rolling(10, min_periods=3).min()
    df["low20"] = df["low"].rolling(20, min_periods=5).min()
    df["high20"] = df["high"].rolling(20, min_periods=5).max()
    df["high5"] = df["high"].rolling(5, min_periods=2).max()
    df["prev_close"] = df["close"].shift(1)
    return df


def load_one(code: str) -> pd.DataFrame | None:
    """加载单票日K并算好因子。Wind 优先（核心池），否则新浪（全市场）。"""
    fp = WDIR / f"{code.replace('.', '_')}.pkl"
    if not fp.exists():
        fp = MDIR / f"{code.replace('.', '_')}.pkl"
    if not fp.exists():
        return None
    df = pd.read_pickle(fp)
    if df is None or len(df) < 80:
        return None
    df = df.copy()
    if "turnover" not in df.columns:
        df["turnover"] = np.nan
    df["turnover"] = pd.to_numeric(df["turnover"], errors="coerce")
    df = factors.build_price_factors(df)
    df = attach_indicators(df)
    df["limit_up"] = (df["prev_close"] * (1 + limit_up_ratio(code))).round(2)
    return df


def attach_financial(df: pd.DataFrame, pit: pd.DataFrame) -> pd.DataFrame:
    """按 available_from 把 PIT 财务对齐到交易日（as-of 向前填充）。"""
    cols = ["rev_yoy", "np_yoy", "roe", "gross_margin", "ttm_eps", "bps", "industry"]
    if pit.empty:
        for c in cols:
            df[c] = np.nan
        return df
    sub = pit.sort_values(["available_from", "report_period"])
    sub = sub[["available_from"] + cols].drop_duplicates("available_from", keep="last")
    before = len(df)
    df = df.merge(sub, left_on="date", right_on="available_from", how="left")
    assert len(df) == before, "merge 后行数变化"
    for c in cols:
        df[c] = df[c].ffill()
    df = df.drop(columns=["available_from"])
    return df


# ---------------------------------------------------------------- 向量化信号

def signals_vec(df: pd.DataFrame) -> dict[str, np.ndarray]:
    """四族判据的向量化版本，与 strategies.py 逐行判据等价。

    返回 {family: bool ndarray}，长度与 df 相同。
    """
    out = {}
    c, h, l = df["close"], df["high"], df["low"]
    ma5, ma10, ma20, ma60 = df["ma5"], df["ma10"], df["ma20"], df["ma60"]

    # 趋势突破
    out["trend_breakout"] = (
        ma5.notna() & ma10.notna() & ma20.notna() & ma60.notna()
        & (ma5 > ma10) & (ma10 > ma20) & (ma20 > ma60)
        & df["high20"].notna() & (c >= df["high20"] * 0.999)
        & df["vr20"].notna() & (df["vr20"] >= 1.5)
        & df["ret60"].notna() & (df["ret60"] > 0)
        & (df["adx14"].isna() | (df["adx14"] >= 20))
    ).to_numpy()

    # 量价异动
    hard = df["ret1"].notna() & (df["ret1"] >= 0.03) & df["amount"].notna() & (df["amount"] >= 2e8)
    votes = (
        (df["vr20"].notna() & (df["vr20"] >= 2)).astype(int)
        + (df["turnover"].notna() & df["turn20"].notna() & (df["turnover"] > df["turn20"] * 1.5)).astype(int)
        + (df["close"].notna() & ma20.notna() & (df["close"] > ma20)).astype(int)
        + (df["high5"].notna() & df["close"].notna() & (df["close"] >= df["high5"] * 0.999)).astype(int)
    )
    out["volume_anomaly"] = (hard & (votes >= 2)).to_numpy()

    # 业绩加速
    out["earnings_accel"] = (
        df["rev_yoy"].notna() & df["np_yoy"].notna() & df["roe"].notna()
        & df["gross_margin"].notna() & df["pe_ttm"].notna()
        & (df["rev_yoy"] > 10) & (df["np_yoy"] > 10) & (df["roe"] > 8)
        & (df["pe_ttm"] > 0) & (df["pe_ttm"] <= 60) & (df["gross_margin"] > 10)
    ).to_numpy()

    # 超跌修复
    out["oversold_rebound"] = (
        df["dd60"].notna() & df["rsi14"].notna() & df["close"].notna() & df["ret1"].notna()
        & (df["dd60"] <= -0.25) & (df["rsi14"] <= 40) & (df["ret1"] > 0)
        & ~(df["low20"].notna() & (df["close"] <= df["low20"] * 1.001))
    ).to_numpy()
    return out


def stops_vec(df: pd.DataFrame) -> dict[str, np.ndarray]:
    """各族的防守位（与 strategies.py 的 stop 计算一致）。"""
    c, ma20 = df["close"], df["ma20"]
    tb = np.maximum((ma20 * 0.97).to_numpy(), df["low10"].fillna(ma20 * 0.95).to_numpy())
    va = np.maximum(df["low5"].fillna(c * 0.95).to_numpy(), (c * 0.93).to_numpy())
    os_ = (df["low5"].fillna(c * 0.92).to_numpy()) * 0.98
    return {"trend_breakout": tb, "volume_anomaly": va, "earnings_accel": None, "oversold_rebound": os_}


def reasons_vec(df: pd.DataFrame, fam: str) -> list[str]:
    """生成触发依据（只对命中行调用，成本低）。"""
    return [""] * len(df)


def build_signal_rows(code: str, name: str, df: pd.DataFrame, cooldown: int = 12) -> list[dict]:
    """单票 → 信号列表（含 stop 与 reason）。

    【冷却期去重】同一只票、同一策略族，相邻信号间隔 < cooldown 个交易日时
    只保留第一个。原因：一条财报数据会在其后的每个交易日重复触发同一信号
    （业绩加速尤其严重：单票单季可重复上百次），不去重会把样本量夸大数十倍、
    统计显著性完全失真。cooldown=12 表示「约两周内只算一个独立信号簇」。
    """
    sig = signals_vec(df)
    stops = stops_vec(df)
    rows = []
    n = len(df)
    for fam in FAMILIES:
        mask = sig[fam]
        if not mask.any():
            continue
        idx = np.flatnonzero(mask)
        # 冷却期去重：保留间隔 >= cooldown 的首个信号
        kept = []
        last = -10 ** 9
        for i in idx:
            if i - last >= cooldown:
                kept.append(i)
                last = i
        for i in kept:
            r = df.iloc[i]
            stop = None
            if fam == "trend_breakout":
                stop = round(float(stops[fam][i]), 2)
                reason = f"均线多头|创20日新高|量比{float(r['vr20']):.2f}|60日涨{float(r['ret60']) * 100:.1f}%"
            elif fam == "volume_anomaly":
                stop = round(float(stops[fam][i]), 2)
                bits = [f"涨{float(r['ret1']) * 100:.1f}%"]
                if float(r["vr20"]) >= 2:
                    bits.append(f"量比{float(r['vr20']):.1f}")
                if float(r["turnover"]) > float(r["turn20"]) * 1.5:
                    bits.append("换手放大")
                if float(r["close"]) > float(r["ma20"]):
                    bits.append("站上MA20")
                if float(r["close"]) >= float(r["high5"]) * 0.999:
                    bits.append("创5日新高")
                reason = "|".join(bits)
            elif fam == "earnings_accel":
                stop = None
                reason = (f"营收+{float(r['rev_yoy']):.1f}%|净利+{float(r['np_yoy']):.1f}%"
                          f"|ROE{float(r['roe']):.1f}%|PE{float(r['pe_ttm']):.1f}")
            else:
                stop = round(float(stops[fam][i]), 2)
                reason = f"回撤{float(r['dd60']) * 100:.1f}%|RSI{float(r['rsi14']):.0f}|收阳企稳"
            rows.append({
                "code": code, "name": name, "date": str(r["date"]), "family": fam,
                "action": {"trend_breakout": "买入观察", "volume_anomaly": "短线观察",
                           "earnings_accel": "中线观察", "oversold_rebound": "左侧观察"}[fam],
                "stop": stop, "reason": reason, "close": round(float(r["close"]), 3),
                "industry": str(r.get("industry") or ""),
            })
    return rows


def verify_equivalence(codes: list[str], names: dict, pit_by_code: dict, val_by_code: dict,
                       sample_days: int = 400) -> dict:
    """向量化判据 vs 逐行判据 等价性校验（核心池逐日逐票比对）。"""
    mism = {f: 0 for f in FAMILIES}
    total = {f: 0 for f in FAMILIES}
    for code in codes:
        df = load_one(code)
        if df is None:
            continue
        df = attach_financial(df, pit_by_code.get(code, pd.DataFrame()))
        df = attach_valuation(df, val_by_code.get(code, pd.DataFrame()))
        df["name"] = names.get(code, code)
        vec = signals_vec(df)
        df = df.reset_index(drop=True)
        for i in range(60, min(len(df), 60 + sample_days)):
            row = df.iloc[i].to_dict()
            for fam in FAMILIES:
                sig = strategies.FAMILIES[fam](row)
                total[fam] += 1
                if bool(vec[fam][i]) != (sig is not None):
                    mism[fam] += 1
    return {"total": total, "mismatch": mism}


def attach_valuation(df: pd.DataFrame, val: pd.DataFrame) -> pd.DataFrame:
    """用 PIT 的 ttm_eps/bps + 当日收盘价推算 PE/PB。"""
    if val is None or val.empty:
        df["pe_ttm"] = np.nan
        df["pb"] = np.nan
        df["mktcap"] = np.nan
        return df
    df["pe_ttm"] = np.where(df["ttm_eps"] > 0, df["close"] / df["ttm_eps"], np.nan)
    df["pb"] = np.where(df["bps"] > 0, df["close"] / df["bps"], np.nan)
    df["mktcap"] = np.nan
    return df


def simulate_fast(sig: dict, bars: dict) -> dict:
    """向量化回测（与 backtest.simulate_trade 等价，但用 numpy 数组）。

    bars: dict of arrays（date/open/high/low/close/volume/prev_close/limit_up），
          已截取信号日之后至多 25 根。
    返回与 backtest.simulate_trade 同构的 dict。
    """
    date = sig["date"]
    stop = sig.get("stop")
    dts = bars["date"]
    n = len(dts)
    # 找信号日位置（bars 已从信号日起截取）
    start = 0
    while start < n and dts[start] <= date:
        start += 1
    entry_idx = None
    for i in range(start, n):
        if bars["volume"][i] <= 0:
            continue
        o = bars["open"][i]
        lu = bars["limit_up"][i]
        if lu and o >= lu * 0.999:
            return {"status": "SKIPPED", "reason": "一字涨停无法成交", "entryDate": None}
        pc = bars["prev_close"][i]
        gap = o / pc - 1 if pc else 0
        if gap > backtest.GAP_MAX or gap < backtest.GAP_MIN:
            return {"status": "SKIPPED", "reason": f"跳空{gap * 100:.1f}%超出窗口", "entryDate": None}
        if stop is not None and o <= stop:
            return {"status": "SKIPPED", "reason": "开盘已破防守位", "entryDate": None}
        entry_idx = i
        break
    if entry_idx is None:
        return {"status": "NO_DATA", "reason": "无后续交易日数据", "entryDate": None}

    entry_price = float(bars["open"][entry_idx])
    R = entry_price - stop if stop is not None and stop < entry_price else entry_price * 0.05
    target = entry_price + backtest.REWARD_RISK * R if stop is not None else None
    exit_price = exit_reason = exit_date = None
    held = 0
    for j in range(entry_idx + 1, n):
        held += 1
        o, h, l, c = bars["open"][j], bars["high"][j], bars["low"][j], bars["close"][j]
        if stop is not None and o <= stop:
            exit_price, exit_reason, exit_date = o, "STOP_GAP", dts[j]
            break
        if stop is not None and l <= stop:
            exit_price, exit_reason, exit_date = stop, "STOP", dts[j]
            break
        if target is not None and h >= target:
            exit_price, exit_reason, exit_date = target, "TARGET", dts[j]
            break
        if held >= backtest.MAX_HOLD:
            exit_price, exit_reason, exit_date = c, "TIME", dts[j]
            break
    if exit_price is None:
        exit_price, exit_reason, exit_date = float(bars["close"][-1]), "OPEN", dts[-1]

    gross = exit_price / entry_price - 1
    cost = backtest.COST_PER_SIDE
    net = (1 - cost) * (1 + gross) * (1 - cost) - 1
    stress = (1 - backtest.COST_STRESS) * (1 + gross) * (1 - backtest.COST_STRESS) - 1
    return {
        "status": "CLOSED", "entryDate": dts[entry_idx], "entryPrice": round(entry_price, 3),
        "exitDate": exit_date, "exitPrice": round(exit_price, 3), "exitReason": exit_reason,
        "gross": round(gross * 100, 2), "net": round(net * 100, 2), "stress": round(stress * 100, 2),
        "heldSessions": held, "stop": stop, "target": round(target, 3) if target else None,
    }


def bars_arrays(df: pd.DataFrame, pos: int, ahead: int = 25) -> dict:
    """截取 [pos, pos+ahead] 的数组字典。"""
    sl = df.iloc[pos: pos + ahead + 1]
    return {c: sl[c].to_numpy() for c in ("date", "open", "high", "low", "close", "volume", "prev_close", "limit_up")}


def main() -> None:
    pool = json.loads(POOL.read_text(encoding="utf-8"))
    name_of = {x["code"]: x["name"] for x in pool}
    pit = pd.read_pickle(PIT_MARKET)
    val = valuation.build_valuation(pit)
    # 估值表已包含全部 PIT 字段（rev_yoy/np_yoy/roe/gross_margin/ttm_eps/bps/industry）
    pit_by = {c: g for c, g in val.groupby("code")}
    val_by = pit_by
    print(f"全市场池 {len(pool)} 只，PIT {len(pit)} 行，估值 {len(val)} 行")

    limit = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
    codes = [x["code"] for x in pool]
    if limit:
        codes = codes[:limit]

    all_signals: list[dict] = []
    trades: list[dict] = []
    missing = 0
    for k, code in enumerate(codes):
        df = load_one(code)
        if df is None:
            missing += 1
            continue
        df = attach_financial(df, pit_by.get(code, pd.DataFrame()))
        df = attach_valuation(df, val_by.get(code, pd.DataFrame()))
        df["name"] = name_of.get(code, code)
        sigs = build_signal_rows(code, name_of.get(code, code), df)
        if sigs:
            df = df.reset_index(drop=True)
            date_pos = {str(d): i for i, d in enumerate(df["date"])}
            for s in sigs:
                pos = date_pos.get(s["date"])
                if pos is None:
                    continue
                res = simulate_fast(s, bars_arrays(df, pos))
                res.update({"code": code, "name": s["name"], "family": s["family"],
                            "signalDate": s["date"], "signalClose": s["close"], "reason": s["reason"]})
                trades.append(res)
            all_signals.extend(sigs)
        if (k + 1) % 500 == 0:
            print(f"  {k + 1}/{len(codes)} 信号 {len(all_signals)} 笔 {len(trades)}", flush=True)

    print(f"完成：{len(codes)} 只（缺 {missing}），信号 {len(all_signals)}，交易 {len(trades)}")
    if limit:
        return
    sigdf = pd.DataFrame(all_signals)
    tdf = pd.DataFrame(trades)
    OUT.mkdir(parents=True, exist_ok=True)
    sigdf.to_csv(OUT / "signals_market.csv", index=False)
    tdf.to_csv(OUT / "trades_market.csv", index=False)
    stats = {}
    for fam in FAMILIES:
        sub = [t for t in trades if t["family"] == fam]
        stats[fam] = backtest.summarize(sub)
    (OUT / "family_stats_market.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
