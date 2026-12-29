#!/usr/bin/env python3
"""Wind CLI 封装：串行取数、原始回执落盘、预算控制。

【额度策略】Wind 额度有限，本模块默认不参与日常取数。
日常行情/估值/财务全部走 akshare 免费源（见 fetch.py）。
仅当显式调用 verify 时使用 Wind，用于关键位交叉校验，
且受 data/wind_budget.json 的每日调用上限约束。

契约见 wind-mcp-skill/SKILL.md（默认 ~/.agents/skills/wind-mcp-skill，
可用环境变量 WIND_MCP_SKILL 覆盖）
- 串行调用（并发 1），探针失败立即终止批次
- 单位以返回体自带元数据为准，缺失则保留原值并标记
- 原始回执存 data/raw/，便于复算与审计
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = Path(os.environ.get("WIND_MCP_SKILL") or (Path.home() / ".agents/skills/wind-mcp-skill"))
RAW = ROOT / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)
BUDGET_FILE = ROOT / "data" / "wind_budget.json"

NODE = shutil.which("node") or "/opt/homebrew/bin/node"

# 每日 Wind 调用上限（含所有工具）。
# 【实测单价 2026-12-29，见 Alice Market 后台扣分明细】
#   get_stock_price_indicators  0.0001 分/次（A 股个股行情近乎免费）
#   get_index_price_indicators  0.6    分/次（指数不免费，勿用于批量）
#   get_fund_price_indicators   0.6    分/次（基金不免费，勿用于批量）
# 结论：积分不是约束，真正的约束是「调用次数（约 1000 次/日）」与串行耗时。
# 因此上限按次数设：日常 1 次快照（≤50 只）+ 候选精算余量。
DAILY_LIMIT = 10  # 每日调用次数上限（10 次 ≈ 最多 500 只快照，约 0.001 分）


def _today() -> str:
    return dt.date.today().isoformat()


def _load_budget() -> dict:
    if BUDGET_FILE.exists():
        try:
            return json.loads(BUDGET_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {}


def budget_used() -> int:
    """今日已用 Wind 调用次数。"""
    d = _load_budget()
    return int(d.get("calls", {}).get(_today(), 0))


def budget_consume(n: int = 1) -> None:
    d = _load_budget()
    calls = d.setdefault("calls", {})
    calls[_today()] = int(calls.get(_today(), 0)) + n
    # 只保留最近 30 天记录
    for k in sorted(calls)[:-30]:
        calls.pop(k, None)
    BUDGET_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def check_budget() -> None:
    used = budget_used()
    if used >= DAILY_LIMIT:
        raise RuntimeError(
            f"Wind 今日调用已达上限 {DAILY_LIMIT} 次（已用 {used}）。"
            f"确需调用请上调 wind.py 的 DAILY_LIMIT，或改用 akshare 交叉校验。"
        )


def call(server_type: str, tool: str, params: dict, tag: str = "", retries: int = 1) -> dict:
    """调用 Wind CLI，返回解析后的 data dict。原始回执落盘。

    每次实际发出的调用都会计入每日预算。
    """
    check_budget()
    payload = json.dumps(params, ensure_ascii=False)
    cmd = [NODE, "scripts/cli.mjs", "call", server_type, tool, payload]
    last_err = None
    for attempt in range(retries + 1):
        budget_consume(1)
        run = subprocess.run(cmd, cwd=str(SKILL), capture_output=True, text=True, timeout=300)
        if run.returncode != 0 or not run.stdout.strip():
            last_err = f"exit={run.returncode} stderr={run.stderr[:200]}"
            time.sleep(2)
            continue
        try:
            obj = json.loads(run.stdout)
        except json.JSONDecodeError as exc:
            last_err = f"非JSON回执 {exc}"
            time.sleep(2)
            continue
        if obj.get("ok") is False or obj.get("isError"):
            code = obj.get("code", "")
            msg = str(obj.get("message", ""))[:200]
            # 认证/额度/限流类错误不重试
            if code in ("AUTH_ERROR", "RATE_LIMIT_ERROR", "BLOCKED_QUOTA"):
                raise RuntimeError(f"{tool} {code}: {msg}")
            last_err = f"{code}: {msg}"
            time.sleep(2)
            continue
        text = obj.get("content", [{}])[0].get("text")
        body = json.loads(text) if text else obj
        if body.get("error"):
            last_err = str(body["error"])[:200]
            time.sleep(2)
            continue
        data = body.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            last_err = "返回结构不符合表格契约"
            time.sleep(2)
            continue
        if tag:
            fp = RAW / f"{tag}.json"
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        return data
    raise RuntimeError(f"{tool} 调用失败: {last_err}")


def table(data: dict) -> list[dict]:
    """把 Wind 表格结构转为 list[dict]。"""
    cols = [c["name"] for c in data["columns"]]
    units = data.get("unit") or {}
    out = []
    for row in data["rows"]:
        if len(row) != len(cols):
            raise ValueError("Wind 列数与行数据不符")
        rec = dict(zip(cols, row))
        rec["_units"] = units
        out.append(rec)
    return out


def num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", "")
    if s in ("", "-", "--", "nan", "None", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def date10(s) -> str:
    """Wind 日期字段统一取 YYYY-MM-DD（TIME 携带时区偏移，取前 10 位）。"""
    return str(s)[:10].replace("/", "-")
