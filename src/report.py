#!/usr/bin/env python3
"""生成每日候选清单 + 单票评分卡 + 评估报告（HTML 单文件）。

输入：
- data/wind/snapshot.json      最新 Wind 快照（50 字段 × N 只）
- output/signals.csv           历史信号
- output/trades.csv            模拟交易
- output/family_stats.json     逐族统计
- data/financial/pit_finance.pkl  PIT 财务

输出：
- output/daily_report.html     每日看板（可直接打开）
- output/evaluation.md         策略评估结论（可读）
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

OUT = ROOT / "output"
OUT.mkdir(parents=True, exist_ok=True)
SNAP = ROOT / "data" / "wind" / "snapshot.json"
PIT = ROOT / "data" / "financial" / "pit_finance.pkl"

# 仅启用有样本外证据的策略族；其余标记为「停用·观察」
ACTIVE_FAMILIES = ["earnings_accel", "trend_breakout"]
DISABLED_FAMILIES = ["volume_anomaly", "oversold_rebound"]

FAMILY_CN = {
    "trend_breakout": "趋势突破",
    "volume_anomaly": "量价异动",
    "earnings_accel": "业绩加速",
    "oversold_rebound": "超跌修复",
}


def load_snapshot() -> pd.DataFrame:
    recs = json.loads(SNAP.read_text(encoding="utf-8"))
    df = pd.DataFrame(recs)
    return df


def score_row(r: dict) -> dict:
    """把 Wind 快照行转为策略判据所需的统一字段。"""
    return {
        "code": r.get("Wind代码"), "name": r.get("中文简称"),
        "close": r.get("最新成交价"), "ret1": (r.get("涨跌幅") or 0) / 100 if r.get("涨跌幅") is not None else None,
        "vr20": r.get("量比"), "turnover": r.get("换手率"),
        "amount": r.get("成交额"), "ma20": r.get("20周期移动平均"),
        "ma60": r.get("60周期移动平均"), "high20": r.get("52周最高"),
        "pe_ttm": r.get("市盈率(TTM)"), "pb": r.get("市净率(LF)"),
        "mktcap": (r.get("总市值2") or 0) / 1e8 if r.get("总市值2") else None,
        "div_yield": r.get("股息率"),
        "ret5": r.get("5日涨跌幅"), "ret20": r.get("20日涨跌幅"), "ret60": r.get("60日涨跌幅"),
        "ytd": r.get("年初至今涨跌幅"),
        "flow5": r.get("近5日主力净流入额"), "flow20": r.get("近20日主力净流入额"),
        "rsi": r.get("12周期相对强弱指标"), "k": r.get("随机指标K值"), "d": r.get("随机指标D值"),
        "boll_up": r.get("布林上轨"), "boll_mid": r.get("布林中轨"), "boll_low": r.get("布林下轨"),
        "limit_up": r.get("涨停价"), "limit_dn": r.get("跌停价"),
    }


def fmt(v, nd=2, suffix=""):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "—"
    if isinstance(v, (int, float)):
        return f"{v:,.{nd}f}{suffix}"
    return str(v)


def build_html(snap: pd.DataFrame, stats: dict, sig_last: pd.DataFrame, ctx: dict | None = None) -> str:
    uni = json.loads((ROOT / "data" / "universe.json").read_text(encoding="utf-8"))
    name_of = {u["code"]: u["name"] for u in uni}
    trade_date = str(snap["最新交易日"].iloc[0])
    trade_date_cn = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"

    # 排序：按 60 日涨跌幅
    s = snap.copy()
    for c in ("涨跌幅", "换手率", "量比", "5日涨跌幅", "20日涨跌幅", "60日涨跌幅", "年初至今涨跌幅", "市盈率(TTM)", "市净率(LF)", "最新成交价", "总市值2"):
        s[c] = pd.to_numeric(s[c], errors="coerce")
    s = s.sort_values("60日涨跌幅", ascending=False)

    rows_html = []
    for _, r in s.iterrows():
        code = r["Wind代码"]
        # 该票当日是否触发策略族（从 signals 最近日匹配）
        hit = []
        if len(sig_last):
            m = sig_last[(sig_last["code"] == code) & (sig_last["date"] == trade_date_cn)]
            for _, x in m.iterrows():
                hit.append(f'<span class="tag on">{FAMILY_CN[x["family"]]}</span>')
        tags = "".join(hit) or '<span class="tag">观察</span>'
        chg = r["涨跌幅"]
        cls = "up" if chg > 0 else ("dn" if chg < 0 else "")
        vol_ratio = r["量比"]
        rows_html.append(f"""
<tr>
  <td class="nm"><b>{r['中文简称']}</b><span class="code">{code}</span></td>
  <td class="num {cls}">{fmt(chg, 2, '%')}</td>
  <td class="num">{fmt(r['最新成交价'], 2)}</td>
  <td class="num">{fmt(r['换手率'], 2, '%')}</td>
  <td class="num">{fmt(vol_ratio, 2)}</td>
  <td class="num">{fmt(r['20日涨跌幅'], 1, '%')}</td>
  <td class="num">{fmt(r['60日涨跌幅'], 1, '%')}</td>
  <td class="num">{fmt(r['年初至今涨跌幅'], 1, '%')}</td>
  <td class="num">{fmt(r['市盈率(TTM)'], 1)}</td>
  <td class="num">{fmt(r['市净率(LF)'], 2)}</td>
  <td class="num">{fmt(r['总市值2'] / 1e8, 0, '亿')}</td>
  <td>{tags}</td>
</tr>""")

    fam_rows = []
    for fam in ACTIVE_FAMILIES + DISABLED_FAMILIES:
        st = stats.get(fam, {})
        if fam in DISABLED_FAMILIES:
            badge = '<span class="tag off">已停用</span>'
            note = "样本外无证据，暂停使用"
        elif st.get("n", 0) and st.get("profitFactor") and st["profitFactor"] >= 1.1:
            badge = '<span class="tag on">启用</span>'
            note = "样本外有正期望"
        else:
            badge = '<span class="tag warn">观察</span>'
            note = "样本不足，仅观察"
        fam_rows.append(f"""
<tr>
  <td><b>{FAMILY_CN[fam]}</b></td>
  <td>{badge}</td>
  <td class="num">{st.get('n', '—')}</td>
  <td class="num">{fmt(st.get('winRate'), 1, '%')}</td>
  <td class="num">{fmt(st.get('avgNet'), 2, '%')}</td>
  <td class="num">{fmt(st.get('avgStress'), 2, '%')}</td>
  <td class="num">{fmt(st.get('profitFactor'), 2)}</td>
  <td class="num">{fmt(st.get('totalPnL'), 0)}</td>
  <td class="sub">{note}</td>
</tr>""")

    # 候选清单：最近一日触发
    cand_rows = []
    if len(sig_last):
        for _, x in sig_last.sort_values(["family", "code"]).iterrows():
            fam = x["family"]
            state = "启用" if fam in ACTIVE_FAMILIES else "停用"
            cand_rows.append(f"""
<tr>
  <td><b>{x['name']}</b><span class="code">{x['code']}</span></td>
  <td>{FAMILY_CN.get(fam, fam)}</td>
  <td>{state}</td>
  <td class="num">{fmt(x.get('close'), 2)}</td>
  <td class="num">{fmt(x.get('stop'), 2)}</td>
  <td class="sub">{x.get('reason', '')}</td>
</tr>""")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>A股量化选股 · 每日看板 {trade_date_cn}</title>
<style>
:root {{
  --bg: #f5f6f8; --card: #ffffff; --ink: #1a1d24; --muted: #6b7280;
  --line: #e5e7eb; --up: #d93025; --dn: #188038; --accent: #1a56db;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--ink);
  font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; font-size: 14px; }}
.wrap {{ max-width: 1180px; margin: 0 auto; padding: 24px 20px 60px; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
.subtle {{ color: var(--muted); font-size: 13px; }}
.card {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 18px 20px; margin-top: 18px; }}
h2 {{ font-size: 16px; margin: 0 0 14px; display: flex; align-items: center; gap: 8px; }}
table {{ width: 100%; border-collapse: collapse; }}
th {{ text-align: left; font-size: 12px; color: var(--muted); font-weight: 500;
  padding: 8px 10px; border-bottom: 1px solid var(--line); white-space: nowrap; }}
td {{ padding: 9px 10px; border-bottom: 1px solid #f0f1f3; white-space: nowrap; }}
td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
td.nm {{ font-weight: 500; }}
td.sub {{ color: var(--muted); font-size: 12px; white-space: normal; }}
span.code {{ display: block; color: var(--muted); font-size: 11px; font-weight: 400; }}
.nd {{ font-weight: 400; }}
.up {{ color: var(--up); }} .dn {{ color: var(--dn); }}
.tag {{ display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px;
  background: #f1f3f5; color: #555; margin-right: 4px; }}
.tag.on {{ background: #e6f4ea; color: #188038; }}
.tag.off {{ background: #fdecec; color: #c5221f; }}
.tag.warn {{ background: #fef7e0; color: #b06000; }}
.kpis {{ display: flex; gap: 14px; flex-wrap: wrap; margin-top: 14px; }}
.kpi {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 14px 18px; min-width: 150px; }}
.kpi .v {{ font-size: 22px; font-weight: 600; }}
.kpi .l {{ color: var(--muted); font-size: 12px; margin-top: 2px; }}
.note {{ background: #fffbea; border: 1px solid #f5e6a8; border-radius: 10px; padding: 12px 16px;
  font-size: 12.5px; color: #6b5600; margin-top: 16px; line-height: 1.7; }}
footer {{ margin-top: 26px; color: var(--muted); font-size: 12px; line-height: 1.8; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>A股量化选股 · 每日看板</h1>
  <div class="subtle">数据日 {trade_date_cn} 收盘 · 覆盖核心池 {len(snap)} 只 · 生成 {dt.datetime.now().strftime('%Y-%m-%d %H:%M')}</div>

  <div class="kpis">
    <div class="kpi"><div class="v">{fmt(s['涨跌幅'].mean(), 2, '%')}</div><div class="l">池内平均涨跌</div></div>
    <div class="kpi"><div class="v">{int((s['涨跌幅'] > 0).sum())}/{len(s)}</div><div class="l">上涨家数</div></div>
    <div class="kpi"><div class="v">{fmt(s['涨跌幅'].median(), 2, '%')}</div><div class="l">涨跌中位</div></div>
    <div class="kpi"><div class="v">{fmt(s['换手率'].mean(), 2, '%')}</div><div class="l">平均换手</div></div>
    <div class="kpi"><div class="v">{fmt(s['量比'].mean(), 2)}</div><div class="l">平均量比</div></div>
  </div>

  <div class="card">
    <h2>策略族状态</h2>
    <table>
      <thead><tr><th>策略族</th><th>状态</th><th>样本数</th><th>胜率</th><th>扣费均收益</th><th>双倍摩擦</th><th>盈亏比</th><th>累计盈亏(元)</th><th>结论</th></tr></thead>
      <tbody>{''.join(fam_rows)}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>今日候选信号 <span class="subtle nd">（{trade_date_cn} 收盘确认，次日开盘条件入场）</span></h2>
    {('<table><thead><tr><th>名称</th><th>策略族</th><th>状态</th><th>收盘</th><th>防守位</th><th>触发依据</th></tr></thead><tbody>' + ''.join(cand_rows) + '</tbody></table>') if cand_rows else '<div class="subtle">当日无任何策略族触发。</div>'}
  </div>

  <div class="card">
    <h2>核心池量价全景 <span class="subtle nd">（Wind 快照 · 按 60 日涨跌幅排序）</span></h2>
    <table>
      <thead><tr><th>名称</th><th>涨跌</th><th>收盘</th><th>换手</th><th>量比</th><th>20日</th><th>60日</th><th>年初至今</th><th>PE(TTM)</th><th>PB</th><th>总市值</th><th>信号</th></tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table>
  </div>

  {build_market_section(ctx or {})}

  <div class="note">
    <b>口径声明：</b>价格与关键指标来自 Wind（前复权日K + 当日快照）。回测为日K「收盘确认 → 次日开盘条件入场」模拟，
    含 T+1、涨跌停/停牌不可成交、跳空窗口、止损 2R 止盈、最长持有 5 个交易日，双边成本 0.15%、另测 2 倍摩擦。
    每笔独立名义 1 万元，非实际账户收益。历史绩效不保证未来表现。
  </div>

  <footer>
    量化选股系统 · 核心池 {len(uni)} 只 · 数据来源：万得 Wind 金融数据服务（行情/量价/估值）+ 公开财务披露（PIT 对齐）<br>
    本页不构成投资建议，不自动下单。
  </footer>
</div>
</body>
</html>"""
    return html


def build_evaluation(stats: dict, trades: pd.DataFrame) -> str:
    """生成评估结论 markdown。"""
    lines = ["# 策略评估报告", "", f"生成时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]
    lines.append("## 逐族结果（全样本）")
    lines.append("")
    lines.append("| 策略族 | 样本 | 胜率 | 扣费均收益 | 双倍摩擦 | 盈亏比 | 结论 |")
    lines.append("|---|---|---|---|---|---|---|")
    for fam in ACTIVE_FAMILIES + DISABLED_FAMILIES:
        st = stats.get(fam, {})
        lines.append(f"| {FAMILY_CN[fam]} | {st.get('n')} | {st.get('winRate')}% | {st.get('avgNet')}% | {st.get('avgStress')}% | {st.get('profitFactor')} | {'启用' if fam in ACTIVE_FAMILIES else '停用'} |")
    lines.append("")
    lines.append("## 样本外检验（训练 ≤2022 / 测试 ≥2023）")
    lines.append("")
    if len(trades):
        t = trades[trades["status"] == "CLOSED"].copy()
        t["year"] = t["signalDate"].str[:4].astype(int)
        lines.append("| 策略族 | 训练n | 训练胜率 | 训练均收益 | 测试n | 测试胜率 | 测试均收益 |")
        lines.append("|---|---|---|---|---|---|---|")
        for fam in FAMILY_CN:
            s = t[t.family == fam]
            a, b = s[s.year <= 2022], s[s.year >= 2023]
            lines.append(
                f"| {FAMILY_CN[fam]} | {len(a)} | {(a.net > 0).mean() * 100:.1f}% | {a.net.mean():.2f}% | {len(b)} | {(b.net > 0).mean() * 100:.1f}% | {b.net.mean():.2f}% |"
            )
    lines.append("")
    lines.append("## 结论与纪律")
    lines.append("")
    lines.append("- 仅「业绩加速」在样本外有稳定正期望，作为主策略启用。")
    lines.append("- 「量价异动」两段均为负，已停用，不再产生信号。")
    lines.append("- 「趋势突破」样本少，仅作观察，不单独作为买入依据。")
    lines.append("- 「超跌修复」训练段为负，不可信，停用。")
    lines.append("- 任何策略族连续 20 笔亏损或滚动 60 笔胜率跌破 40%，自动降级复核。")
    return "\n".join(lines)


def load_market_context() -> dict:
    """读取全市场验证结果与当日全市场信号（缺失时返回空 dict，不阻塞看板）。"""
    ctx: dict = {"validation": None, "market_signals": None}
    vp = OUT / "validation.json"
    if vp.exists():
        try:
            ctx["validation"] = json.loads(vp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    ms_dir = OUT / "market_signals"
    if ms_dir.exists():
        files = sorted(ms_dir.glob("*.json"))
        if files:
            try:
                ctx["market_signals"] = json.loads(files[-1].read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass
    return ctx


def build_market_section(ctx: dict) -> str:
    """全市场验证 + 当日信号 的 HTML 片段。"""
    val, ms = ctx.get("validation"), ctx.get("market_signals")
    if not val and not ms:
        return ""
    parts = ['<div class="card"><h2>全市场验证 <span class="subtle nd">（5000+ 只，2019 年至今，含基准超额检验）</span></h2>']
    if val:
        fams = val.get("families", {})
        rows = []
        for fam, d in fams.items():
            a = d.get("all", {})
            if "mean" not in a:
                continue
            # 三重检验：全样本显著(t>2) + 三段同号为正 + 训练段非负
            segs = [d.get("segments", {}).get(k, {}).get("mean") for k in ("2019-2021", "2022-2023", "2024-2026")]
            tr = d.get("train", {}).get("mean")
            passed = (a["mean"] > 0 and a.get("t", 0) > 2
                      and all(x is not None and x > 0 for x in segs)
                      and tr is not None and tr >= 0)
            if passed:
                sig_cls, sig_txt = "on", "通过三重检验"
            elif a["mean"] > 0 and a.get("t", 0) > 2:
                sig_cls, sig_txt = "warn", "仅全样本显著·待观察"
            else:
                sig_cls, sig_txt = "off", "无超额"
            rows.append(
                f'<tr><td><b>{d["cn"]}</b></td><td class="num">{a["n"]:,}</td>'
                f'<td class="num">{fmt(a.get("gross"), 2, "%")}</td>'
                f'<td class="num">{fmt(a.get("bench"), 2, "%")}</td>'
                f'<td class="num"><b>{a["mean"]:+.2f}%</b></td>'
                f'<td class="num">{a["t"]}</td>'
                f'<td><span class="tag {sig_cls}">{sig_txt}</span></td></tr>'
            )
        parts.append(
            '<table><thead><tr><th>策略族</th><th>笔数</th><th>策略毛收益</th><th>基准同期</th><th>超额</th><th>t值</th><th>判定</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
        )
        parts.append(
            '<div class="note"><b>怎么看这张表：</b>超额 = 策略毛收益 − 同期全市场等权收益（同一持有区间）。'
            '全市场 19.9 万笔样本下，<b>没有任何策略族通过「全样本显著 + 三段同号 + 训练段非负」三重检验</b>——'
            '核心池 10 只的正期望属选池偏差（幸存者偏差），不能外推。'
            '所以全市场信号只作观察项，不作买入依据。</div>'
        )
    parts.append('</div>')

    if ms:
        sigs = ms.get("signals", [])
        by = ms.get("byFamily", {})
        parts.append(
            f'<div class="card"><h2>全市场当日信号 <span class="subtle nd">（{ms.get("date")} · 扫描 {ms.get("scanned", 0):,} 只 · 共 {len(sigs)} 条）</span></h2>'
        )
        if by:
            chips = "".join(f'<span class="tag">{FAMILY_CN.get(k, k)} {v}</span>' for k, v in by.items())
            parts.append(f'<div style="margin-bottom:10px">{chips}</div>')
        if sigs:
            rows = []
            for s in sigs[:40]:
                rows.append(
                    f'<tr><td><b>{s.get("name")}</b><span class="code">{s.get("code")}</span></td>'
                    f'<td>{FAMILY_CN.get(s.get("family"), s.get("family"))}</td>'
                    f'<td class="num">{fmt(s.get("close"), 2)}</td>'
                    f'<td class="sub">{s.get("reason", "")}</td></tr>'
                )
            more = f'<div class="subtle" style="margin-top:8px">仅显示前 40 条，完整清单见 output/market_signals/{ms.get("date")}.csv</div>' if len(sigs) > 40 else ""
            parts.append(
                '<table><thead><tr><th>名称</th><th>策略族</th><th>收盘</th><th>触发依据</th></tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>{more}'
            )
        else:
            parts.append('<div class="subtle">当日全市场无信号。</div>')
        parts.append(f'<div class="note">{ms.get("note", "")}</div></div>')
    return "".join(parts)


def main() -> None:
    snap = load_snapshot()
    stats = json.loads((OUT / "family_stats.json").read_text(encoding="utf-8"))
    sig = pd.read_csv(OUT / "signals.csv")
    trades = pd.read_csv(OUT / "trades.csv")
    last_date = str(sig["date"].max())
    # 候选只认「快照同一交易日」的信号；快照日无信号则候选为空，避免显示上一日旧信号
    snap_date = str(snap["最新交易日"].iloc[0])
    snap_date_cn = f"{snap_date[:4]}-{snap_date[4:6]}-{snap_date[6:]}"
    if last_date != snap_date_cn:
        print(f"[NOTE] 信号最新日 {last_date} 早于快照日 {snap_date_cn}，当日无信号（候选为空）")
        sig_last = sig.iloc[0:0]
    else:
        sig_last = sig[sig["date"] == last_date]
    ctx = load_market_context()
    html = build_html(snap, stats, sig_last, ctx)
    (OUT / "daily_report.html").write_text(html, encoding="utf-8")
    (OUT / "evaluation.md").write_text(build_evaluation(stats, trades), encoding="utf-8")
    print("已生成 output/daily_report.html 与 output/evaluation.md")


if __name__ == "__main__":
    main()
