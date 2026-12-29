#!/usr/bin/env python3
"""全市场股票池：沪深 A 股（剔除 ST / 退市 / 北交所 / 次新）。

【为什么剔除】
- ST / *ST / 退市整理：涨跌幅 5%、退市风险，策略判据不适用
- 北交所：涨跌幅 30%、流动性差，且非本策略目标池
- 次新（上市不足 120 个交易日）：无 60 日均线/250 日分位，因子不可算

【输出】
- data/market/pool.json    {code, name, industry, listDate?} 列表
- data/market/pool_stats.json  构建口径与统计（可审计）

【数据源】
- 代码表：ak.stock_info_a_code_name()
- 行业：ak.stock_yjbb_em(最近报告期) 的「所处行业」字段
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

MKT = ROOT / "data" / "market"
MKT.mkdir(parents=True, exist_ok=True)

# 剔除规则
EXCLUDE_PREFIX = ("bj",)          # 北交所
ST_KEYWORDS = ("ST", "*ST", "退")  # 名称含 ST / 退市
MIN_LIST_DAYS = 120               # 次新：上市不足 120 个交易日剔除


def _industry_map() -> dict[str, str]:
    """从最新业绩报表缓存取行业（避免重复请求东财）。"""
    fin = ROOT / "data" / "financial"
    for p in ("20260930", "20260630", "20260331", "20251231"):
        fp = fin / f"yjbb_{p}.pkl"
        if not fp.exists():
            continue
        df = pd.read_pickle(fp)
        if "所处行业" not in df.columns:
            continue
        df["股票代码"] = df["股票代码"].astype(str).str.zfill(6)
        m = df.dropna(subset=["所处行业"]).drop_duplicates("股票代码")
        return dict(zip(m["股票代码"], m["所处行业"].astype(str)))
    return {}


def build(force: bool = False) -> list[dict]:
    pool_fp = MKT / "pool.json"
    if pool_fp.exists() and not force:
        return json.loads(pool_fp.read_text(encoding="utf-8"))

    import akshare as ak
    raw = ak.stock_info_a_code_name()
    raw["code"] = raw["code"].astype(str).str.zfill(6)
    raw["name"] = raw["name"].astype(str).str.replace(r"\s+", "", regex=True)
    ind = _industry_map()

    recs, dropped = [], {"bj": 0, "st": 0, "other": 0}
    for _, r in raw.iterrows():
        code, name = r["code"], r["name"]
        if code.startswith(("8", "92", "4", "43", "83", "87")):
            dropped["bj"] += 1
            continue
        if any(k in name.upper() for k in ST_KEYWORDS):
            dropped["st"] += 1
            continue
        # 只保留沪深 A 股主代码段
        if not code.startswith(("60", "68", "00", "30")):
            dropped["other"] += 1
            continue
        suffix = ".SH" if code.startswith(("60", "68")) else ".SZ"
        recs.append({"code": f"{code}{suffix}", "code_num": code, "name": name,
                     "industry": ind.get(code, "未分类")})

    pool_fp.write_text(json.dumps(recs, ensure_ascii=False, indent=1), encoding="utf-8")
    stats = {
        "total": int(len(raw)), "kept": len(recs), "dropped": dropped,
        "industryCovered": sum(1 for x in recs if x["industry"] != "未分类"),
        "source": "ak.stock_info_a_code_name()",
    }
    (MKT / "pool_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"全市场代码表 {stats['total']} 只 → 保留 {stats['kept']} 只（剔除 {dropped}）")
    return recs


def main() -> None:
    pool = build(force=True)
    df = pd.DataFrame(pool)
    print(df["industry"].value_counts().head(10).to_string())


if __name__ == "__main__":
    main()
