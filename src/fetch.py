#!/usr/bin/env python3
"""免费数据源（akshare）取数与交叉校验。

【分工】日常取数全走本模块；Wind 仅用于候选票定稿前的关键位校验。
数据源：
- 日K（前复权/不复权）：新浪 stock_zh_a_hist_sina
- 总市值/PE/PB 历史：百度 stock_zh_valuation_baidu
- 财务摘要（按报告期）：东财/同花顺财务摘要 stock_financial_abstract
- 交易日历：calendar_trade_date_hist_sina
- 指数日线：index_zh_daily_sina

【已知问题】
- 东财 push2 接口限流严重（stoc_zh_a_spot_em 等），不使用
- akshare 1.20.46 起多接口更名，见各函数注释
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
CACHE.mkdir(parents=True, exist_ok=True)


def _sina_symbol(code: str) -> str:
    """000400.SZ -> sz000400"""
    return ("sh" if code.endswith(".SH") else "sz") + code.split(".")[0]


def _cache_path(kind: str, key: str) -> Path:
    return CACHE / f"{kind}_{key}.pkl"


def _read_cache(path: Path, max_age_hours: float = 12) -> pd.DataFrame | None:
    if not path.exists():
        return None
    age = time.time() - path.stat().st_mtime
    if age > max_age_hours * 3600:
        return None
    try:
        return pd.read_pickle(path)
    except Exception:
        return None


def kline(code: str, adjust: str = "qfq", force: bool = False) -> pd.DataFrame:
    """日K：返回 date/open/high/low/close/volume/amount/outstanding_share/turnover 的 DataFrame。

    adjust: '' 不复权 | 'qfq' 前复权 | 'hfq' 后复权
    """
    key = f"{code.replace('.', '_')}_{adjust or 'none'}"
    cp = _cache_path("kline", key)
    if not force:
        df = _read_cache(cp)
        if df is not None and len(df) > 100:
            return df
    sym = _sina_symbol(code)
    df = ak.stock_zh_a_hist_sina(symbol=sym, adjust=adjust) if adjust else ak.stock_zh_a_hist_sina(symbol=sym)
    if df is None or df.empty:
        raise RuntimeError(f"{code} 日K为空")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low", "close", "volume", "amount", "outstanding_share", "turnover"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    df.to_pickle(cp)
    return df


def valuation(code: str, indicator: str = "总市值", period: str = "全部", force: bool = False) -> pd.DataFrame:
    """百度估值历史序列。返回列 date + 指标同名中文列名（如 '总市值'）。"""
    key = f"{code.replace('.', '_')}_{indicator.replace('(', '').replace(')', '')}"
    cp = _cache_path("val", key)
    if not force:
        df = _read_cache(cp)
        if df is not None and len(df) > 20:
            return df
    df = ak.stock_zh_valuation_baidu(symbol=code.split(".")[0], indicator=indicator, period=period)
    if df is None or df.empty:
        raise RuntimeError(f"{code} {indicator} 为空")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df.rename(columns={"value": indicator})
    df = df.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    df.to_pickle(cp)
    return df


def financial_abstract(code: str, force: bool = False) -> pd.DataFrame:
    """财务摘要（按报告期，列为 YYYYMMDD 报告期）。含常用指标：营业收入、归母净利润、ROE、毛利率等。"""
    key = f"{code.replace('.', '_')}"
    cp = _cache_path("fin", key)
    if not force:
        df = _read_cache(cp, max_age_hours=24 * 7)
        if df is not None and len(df) > 0:
            return df
    df = ak.stock_financial_abstract(symbol=code.split(".")[0])
    if df is None or df.empty:
        raise RuntimeError(f"{code} 财务摘要为空")
    df.to_pickle(cp)
    return df


def trading_calendar(force: bool = False) -> list[str]:
    """交易日历（新浪）：YYYY-MM-DD 列表。"""
    cp = _cache_path("cal", "trade")
    if not force:
        df = _read_cache(cp, max_age_hours=24 * 30)
        if df is not None and len(df) > 100:
            return df["trade_date"].tolist()
    df = ak.calendar_trade_date_hist_sina()
    df = df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    df.to_pickle(cp)
    return df["trade_date"].tolist()


def index_daily(symbol: str = "sh000300", force: bool = False) -> pd.DataFrame:
    """指数日线：sh000300 沪深300 / sh000001 上证 / sz399006 创业板 / sh000905 中证500"""
    key = symbol
    cp = _cache_path("idx", key)
    if not force:
        df = _read_cache(cp, max_age_hours=24 * 3)
        if df is not None and len(df) > 100:
            return df
    df = ak.index_zh_daily_sina(symbol=symbol)
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low", "close", "volume"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.sort_values("date").reset_index(drop=True)
    df.to_pickle(cp)
    return df
