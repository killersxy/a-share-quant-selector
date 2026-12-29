# A股辅助量化选股系统

核心池 10 只的量化评分与策略信号系统。
**收盘后出候选、人做最终决定、不自动下单。**

- 策略底层逻辑：[docs/策略逻辑.md](docs/策略逻辑.md)
- 每日看板（GitHub Pages）：<https://killersxy.github.io/a-share-quant-selector/>

## 快速开始

```bash
python3 run_daily.py           # 用缓存快照重算（不耗 Wind 额度）
python3 run_daily.py --wind    # 先拉 1 次 Wind 快照、并入日K，再重算（耗 1 次额度）
```

打开 `output/daily_report.html` 看每日看板，`output/evaluation.md` 看策略评估结论。

> `--wind` 仅在交易日执行：非交易日直接退出，不拉数、不耗额度。
> 仓库不包含行情数据文件（见 `.gitignore`），首次运行需按下方「数据准备」重建本地数据。

## 数据准备（首次）

```bash
python3 src/bootstrap_wind.py    # 10 只全历史前复权日K，每只 1 次 Wind 调用（幂等，已存在跳过）
python3 src/build_financial.py   # 全市场业绩报表 → 筛核心池
python3 src/pit_finance.py       # 法定披露截止日 PIT 对齐
python3 src/build_panel.py       # 估值+指数面板
```

## Wind 额度纪律（重要）

**Wind 额度不多，尽量省着用。**

| 场景 | 调用次数 | 说明 |
|---|---|---|
| 每日快照（`run_daily.py --wind`） | **1 次** | 一个 `get_stock_price_indicators` 调用用逗号批量取全部 10 只，一次返回 50 字段 |
| 历史 K 线 | 已一次性引导完 | 10 只 × 1 次，本地 `data/wind/kline/` 已落盘，以后不再需要 |
| 关键位校验 | 按需 | 只在候选票定稿前用 `src/wind.py` 复核 |

- 预算硬上限：`src/wind.py` 的 `DAILY_LIMIT = 3`，超额直接报错拒绝调用。
- 已用记录：`data/wind_budget.json`（按日期记账，保留最近 30 天）。
- 默认**不调 Wind**：`run_daily.py` 不带 `--wind` 时零调用。
- Wind 调用依赖本机 `wind-mcp-skill`（默认 `~/.agents/skills/wind-mcp-skill`，可用环境变量 `WIND_MCP_SKILL` 覆盖）。

## 数据源分工

| 数据 | 来源 | 落盘位置 |
|---|---|---|
| 前复权日 K（量价） | Wind `get_stock_kline`，一次性引导 | `data/wind/kline/*.pkl` |
| 当日截面（量价/多周期涨跌/均线/资金流/市值/PE/PB/股息率） | Wind `get_stock_price_indicators` 批量 1 次 | `data/wind/snapshot.json` |
| 估值历史（PE/PB/市值，日频） | akshare 百度估值 | `data/panel/panel.pkl` |
| 财务（营收/净利同比、ROE、毛利率） | akshare 业绩报表，**按法定披露截止日做 PIT 对齐** | `data/financial/pit_finance.pkl` |
| 交易日历 | akshare 新浪日历 | `data/cache/` |

> 为什么财务用保守的法定披露截止日：`stock_yjbb_em` 的「最新公告日期」实测是**报告期数据最近更新日**（会被追溯修订拉晚，例如金盘科技 2023 年报显示 2025-04-03），用它做 PIT 会系统性延迟且不可信。改成法定截止日后，数据只会「晚可用」，不会「提前可知」——保守偏误，不虚高回测。

## 四套策略族（`src/strategies.py`）

| 策略族 | 逻辑 | 状态（样本外检验后） |
|---|---|---|
| 业绩加速 `earnings_accel` | 营收增速>10% 且 净利增速>10% 且 ROE>8% 且 0<PE(TTM)≤60 且 毛利率>10% | **启用（主策略）** |
| 趋势突破 `trend_breakout` | 均线多头（5>10>20>60）+ 创20日新高 + 量比≥1.5 + 60日涨 | **启用（观察）** |
| 量价异动 `volume_anomaly` | 涨≥3% + 额≥2亿 + 量比/换手/站上MA20/创5日新高 至少2条 | **已停用** |
| 超跌修复 `oversold_rebound` | 回撤≥25% + RSI≤40 + 收阳企稳 | **已停用** |

### 样本外结论（必须看）

| 策略族 | 训练段(≤2022) | 测试段(≥2023) | 判断 |
|---|---|---|---|
| 业绩加速 | PIT 财务 2023 起，无训练段 | 196 笔 / 胜率 52.6% / 均收益 +1.44% | **唯一站得住**，2023-2026 逐年为正 |
| 趋势突破 | 78 笔 / 44.9% / 0.00% | 18 笔 / 44.4% / +2.38% | 方向对，样本太少不下结论 |
| 量价异动 | 679 笔 / 44.3% / -0.11% | 287 笔 / 37.6% / -0.57% | 两段都负，淘汰 |
| 超跌修复 | 682 笔 / 46.5% / -0.20% | 119 笔 / 52.1% / +1.12% | 训练段为负，不可信 |

**只有业绩加速有样本外正期望证据。** 其余三族要么被淘汰，要么只能观察。

## 回测口径（`src/backtest.py`）

- 日 K「收盘确认 → 次日开盘条件入场」：开盘不涨停、未停牌、跳空在 [-1%, +3%]、开盘高于防守位
- T+1，止损破位（跳空破位按开盘价成交），2R 止盈，最长持有 5 个交易日
- 同日止损止盈同时触及 → 保守取止损
- 双边各 0.15% 成本，另算 2 倍摩擦压力
- 每笔独立名义 1 万元；最大回撤按 100 万总资金净值曲线算

## 风控约束（`src/scorecard.py`）

单票 ≤ 20%、单赛道 ≤ 40%、总仓 ≤ 80%、单笔风险 ≤ 总资产 1%（仓位 = 风险预算 / 止损幅度）。

## 文件清单

```
量化选股系统/
├── run_daily.py               一键运行（--wind 拉快照并并入日K）
├── docs/策略逻辑.md            策略底层逻辑说明
├── src/
│   ├── wind.py                Wind 调用封装 + 每日预算硬上限
│   ├── wind_data.py           Wind 快照/K线解析
│   ├── bootstrap_wind.py      历史K线一次性引导（幂等，跑过会跳过）
│   ├── update_kline.py        快照 → 当日日K 追加（含除权检测）
│   ├── fetch.py               akshare 免费源（新浪日K/百度估值/财务/日历/指数）
│   ├── build_panel.py         面板数据构建
│   ├── build_financial.py     业绩报表落盘
│   ├── pit_finance.py         法定披露截止日 PIT 对齐
│   ├── factors.py             五维因子（时序+截面）
│   ├── strategies.py          四套策略族
│   ├── backtest.py            回测引擎
│   ├── engine.py              主流程（因子→信号→回测→候选）
│   ├── scorecard.py           单票评分卡 + 组合风控
│   └── report.py              日报 HTML + 评估报告
├── data/
│   ├── universe.json          核心池（10 只）
│   ├── wind/kline/*.pkl       Wind 前复权日K
│   ├── wind/snapshot.json     最新 Wind 快照
│   ├── financial/pit_finance.pkl  PIT 财务
│   ├── panel/panel.pkl        估值+指数面板
│   └── wind_budget.json       Wind 每日调用记账
└── output/
    ├── signals.csv            全部信号
    ├── trades.csv             全部模拟交易
    ├── family_stats.json      逐族统计
    ├── scorecards.json        单票评分卡
    ├── evaluation.md          策略评估结论
    └── daily_report.html      每日看板
```

## 已知限制

1. **核心池只有 10 只**：横截面分位意义有限，评分卡总分是绝对阈值法而非池内排序。
2. **业绩加速的 PIT 财务只覆盖 2023 年起**：样本 196 笔，统计功效仍偏弱，需继续累积。
3. **量价异动已停用**，但代码保留，可在样本足够后重新验证。
4. **不接券商、不自动下单**：信号仅作观察资格，买入仍需人判断。
5. 快照是收盘后数据（15:30 后），不是盘中实时。

## 声明

本系统为研究与自我纪律工具，不构成投资建议。历史绩效不保证未来表现。
