#!/usr/bin/env python3
"""建立本地面板数据：核心池全历史日K + 估值 + 财务 + 指数基准。

输出：
- data/panel/panel.parquet   每行 (code, date) 的全字段面板
- data/panel/meta.json       覆盖范围、抓取时间、字段清单、数据缺口
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import fetch  # noqa: E402

PANEL_DIR = ROOT / "data" / "panel"
PANEL_DIR.mkdir(parents=True, exist_ok=True)


def load_universe() -> list[dict]:
    return json.loads((ROOT / "data" / "universe.json").read_text(encoding="utf-8"))


def build_kline_panel(universe: list[dict]) -> pd.DataFrame:
    frames = []
    for u in universe:
        code = u["code"]
        try:
            qfq = fetch.kline(code, "qfq")
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] {code} 前复权K线失败: {exc}")
            continue
        raw = fetch.kline(code, "")
        # 不复权收盘用于市值/价格校验；前复权用于收益与指标
        m = qfq[["date", "open", "high", "low", "close", "volume", "amount", "turnover"]].copy()
        m = m.rename(columns={"open": "open_q", "high": "high_q", "low": "low_q", "close": "close_q",
                              "volume": "volume", "amount": "amount", "turnover": "turnover"})
        r = raw[["date", "close"]].rename(columns={"close": "close_raw"})
        r["outstanding_share"] = raw["outstanding_share"].values if "outstanding_share" in raw.columns else None
        m = m.merge(r, on="date", how="left")
        m["code"] = code
        m["name"] = u["name"]
        frames.append(m)
        print(f"[OK] {code} {u['name']} 日K {len(m)} 行 {m['date'].min()}→{m['date'].max()}")
    df = pd.concat(frames, ignore_index=True)
    return df.sort_values(["code", "date"]).reset_index(drop=True)


def build_valuation_panel(universe: list[dict]) -> pd.DataFrame:
    frames = []
    for u in universe:
        code = u["code"]
        row = {"code": code, "name": u["name"]}
        for ind, col in [("总市值", "mktcap"), ("市盈率(TTM)", "pe_ttm"), ("市净率", "pb")]:
            try:
                v = fetch.valuation(code, ind, "全部").rename(columns={ind: col})
                v[col] = pd.to_numeric(v[col], errors="coerce")
                row[f"{col}_latest"] = float(v[col].dropna().iloc[-1]) if len(v) and v[col].notna().any() else None
                frames.append(v[["date", col]].assign(code=code))
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] {code} {ind} 失败: {exc}")
                row[f"{col}_latest"] = None
        print(f"[OK] {code} 估值 市值={row.get('mktcap_latest')} PE={row.get('pe_ttm_latest')} PB={row.get('pb_latest')}")
    if not frames:
        return pd.DataFrame()
    val = pd.concat(frames, ignore_index=True)
    val = val.pivot_table(index=["code", "date"], values=["mktcap", "pe_ttm", "pb"], aggfunc="last").reset_index()
    return val.sort_values(["code", "date"]).reset_index(drop=True)


def build_financial_panel(universe: list[dict]) -> dict:
    """财务摘要：每只票取关键指标，按报告期。返回 {code: {report_date: {...}}}。"""
    keys = ["营业收入", "归母净利润", "扣非净利润", "净资产收益率(ROE)", "毛利率", "净利率", "每股收益", "资产负债率", "经营现金流量净额"]
    out: dict = {}
    for u in universe:
        code = u["code"]
        try:
            df = fetch.financial_abstract(code)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] {code} 财务摘要失败: {exc}")
            continue
        cols = [c for c in df.columns if str(c)[:1].isdigit()]
        recs = {}
        for c in cols:
            rd = str(c)
            sub = df[df["指标"].isin(keys)]
            vals = {}
            for _, r in sub.iterrows():
                vals[str(r["指标"])] = r[c]
            if vals:
                recs[rd] = vals
        out[code] = recs
        print(f"[OK] {code} 财务 {len(recs)} 期")
    return out


def build_index_panel() -> pd.DataFrame:
    frames = []
    for sym, name in [("sh000300", "沪深300"), ("sh000001", "上证指数"), ("sz399006", "创业板指"), ("sh000905", "中证500")]:
        try:
            d = fetch.index_daily(sym)
            d = d[["date", "close"]].rename(columns={"close": f"idx_{name}"})
            frames.append(d)
            print(f"[OK] {name} {len(d)} 行")
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] {name} 失败: {exc}")
    if not frames:
        return pd.DataFrame()
    out = frames[0]
    for f in frames[1:]:
        out = out.merge(f, on="date", how="outer")
    return out.sort_values("date").reset_index(drop=True)


def main() -> None:
    universe = load_universe()
    print(f"== 核心池 {len(universe)} 只 ==")

    kpanel = build_kline_panel(universe)
    vpanel = build_valuation_panel(universe)
    fin = build_financial_panel(universe)
    ipanel = build_index_panel()

    if len(kpanel):
        panel = kpanel.merge(vpanel, on=["code", "date"], how="left") if len(vpanel) else kpanel
        panel = panel.merge(ipanel, on="date", how="left") if len(ipanel) else panel
        panel.to_pickle(PANEL_DIR / "panel.pkl")

    meta = {
        "builtAt": dt.datetime.now().isoformat(timespec="seconds"),
        "universe": universe,
        "panelRows": int(len(panel)) if len(kpanel) else 0,
        "panelStart": str(kpanel["date"].min()) if len(kpanel) else None,
        "panelEnd": str(kpanel["date"].max()) if len(kpanel) else None,
        "stocks": sorted(kpanel["code"].unique().tolist()) if len(kpanel) else [],
        "financialPeriods": {c: sorted(v.keys())[-4:] for c, v in fin.items()},
        "warnings": [],
    }
    (PANEL_DIR / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (PANEL_DIR / "financial.json").write_text(json.dumps(fin, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n面板 {meta['panelRows']} 行，{meta['panelStart']} → {meta['panelEnd']}")


if __name__ == "__main__":
    main()
