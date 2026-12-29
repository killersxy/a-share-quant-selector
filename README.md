# A股辅助量化选股系统

**两层结构**：核心池 10 只（Wind 精算） + 全市场 5000+ 只（免费源扫描）。
**收盘后出候选、人做最终决定、不自动下单。**

- 策略底层逻辑：[docs/策略逻辑.md](docs/策略逻辑.md)
- 全市场验证报告：[output/validation.md](output/validation.md)
- 每日看板（GitHub Pages）：<https://killersxy.github.io/a-share-quant-selector/>

## 快速开始

```bash
python3 run_daily.py            # 用缓存数据重算（不耗 Wind，约 6 秒）
python3 run_daily.py --wind     # 先拉 1 次 Wind 快照（核心池 10 只）再重算
python3 run_daily.py --full     # 含全市场快照拉取 + 全市场信号扫描（免费源，约 1-2 分钟）
```

打开 `output/daily_report.html` 看每日看板，`output/validation.md` 看全市场验证结论。

> `--wind` / `--full` 仅在交易日执行：非交易日直接退出，不拉数、不耗额度。
> 仓库不包含行情数据文件（见 `.gitignore`），首次运行需按下方「数据准备」重建本地数据。

## 数据准备（首次）

```bash
# 核心池（Wind）
python3 src/bootstrap_wind.py       # 10 只全历史前复权日K，每只 1 次 Wind 调用（幂等）
python3 src/build_financial.py      # 全市场业绩报表 → 筛核心池
python3 src/pit_finance.py          # 法定披露截止日 PIT 对齐
python3 src/build_panel.py          # 估值+指数面板

# 全市场（免费源，约 10 分钟）
python3 src/build_pool.py           # 全市场代码表（剔除 ST/北交所/次新）→ 5032 只
python3 src/market_data.py          # 2017 年起前复权日K（新浪，5031 只 / 974 万行）
python3 src/build_financial_market.py  # 全市场 31 期业绩报表 PIT（2019 年起）
```

## Wind 额度纪律

**实测单价（2026-12-29，Alice Market 后台扣分明细）：**

| 工具 | 单价 | 说明 |
|---|---|---|
| `get_stock_price_indicators`（个股快照） | **0.0001 分/次** | A 股个股行情近乎免费 |
| `get_index_price_indicators`（指数） | 0.6 分/次 | 指数不免费，不用于批量 |
| `get_fund_price_indicators`（基金） | 0.6 分/次 | 基金不免费，不用于批量 |

**结论：积分不是约束，真正的约束是「调用次数（约 1000 次/日）」与串行耗时。**

| 场景 | 调用次数 | 说明 |
|---|---|---|
| 每日快照（`run_daily.py --wind`） | **1 次** | 一个 `get_stock_price_indicators` 逗号批量取 10 只，一次返回 50 字段 |
| 历史 K 线 | 已一次性引导完 | 10 只 × 1 次，本地 `data/wind/kline/` 已落盘 |
| 关键位校验 | 按需 | 只在候选票定稿前用 `src/wind.py` 复核 |

- 预算硬上限：`src/wind.py` 的 `DAILY_LIMIT = 10`（按调用次数设，不是按积分）。
- 已用记录：`data/wind_budget.json`（按日期记账，保留最近 30 天）。
- 默认**不调 Wind**：`run_daily.py` 不带 `--wind` 时零调用。
- Wind 调用依赖本机 `wind-mcp-skill`（默认 `~/.agents/skills/wind-mcp-skill`，可用环境变量 `WIND_MCP_SKILL` 覆盖）。

## 数据源分工（分层池）

| 层 | 数据 | 来源 | 落盘位置 |
|---|---|---|---|
| 第一层 全市场 | 代码表（5032 只） | akshare `stock_info_a_code_name` | `data/market/pool.json` |
| 第一层 全市场 | 前复权日K（2017 年起，974 万行） | 新浪 `stock_zh_a_hist_sina`（免费） | `data/market/kline/*.pkl` |
| 第一层 全市场 | 财务（31 期，2019 年起） | akshare 业绩报表，**法定披露截止日 PIT** | `data/financial/pit_market.pkl` |
| 第一层 全市场 | 当日快照（14 列） | 新浪 `stock_zh_a_spot_sina`（免费，约 17 秒） | `data/market/spot_<date>.json` |
| 第二层 核心池 | 前复权日K（量价） | Wind `get_stock_kline`，一次性引导 | `data/wind/kline/*.pkl` |
| 第二层 核心池 | 当日截面（50 字段） | Wind `get_stock_price_indicators` 批量 1 次 | `data/wind/snapshot.json` |
| 第二层 核心池 | 估值历史（PE/PB/市值） | akshare 百度估值 | `data/panel/panel.pkl` |
| 第二层 核心池 | 财务 | akshare 业绩报表，PIT 对齐 | `data/financial/pit_finance.pkl` |

**全市场估值口径**：没有免费的历史 PE/PB 序列，用 PIT 的 `每股收益`（拼 TTM）+ `每股净资产` 乘当日收盘价推算。
核心池 10 只对照 Wind 实测：PE 偏差 <3%、PB 偏差 <3%（华能蒙电因单季口径差异 20.6 vs 17.7，不影响 PE≤60 的过滤边界）。

> 为什么财务用保守的法定披露截止日：`stock_yjbb_em` 的「最新公告日期」实测是**报告期数据最近更新日**（会被追溯修订拉晚，例如金盘科技 2023 年报显示 2025-04-03），用它做 PIT 会系统性延迟且不可信。改成法定截止日后，数据只会「晚可用」，不会「提前可知」——保守偏误，不虚高回测。

## 四套策略族（`src/strategies.py`）

| 策略族 | 逻辑 |
|---|---|
| 业绩加速 `earnings_accel` | 营收增速>10% 且 净利增速>10% 且 ROE>8% 且 0<PE(TTM)≤60 且 毛利率>10% |
| 趋势突破 `trend_breakout` | 均线多头（5>10>20>60）+ 创20日新高 + 量比≥1.5 + 60日涨 |
| 量价异动 `volume_anomaly` | 涨≥3% + 额≥2亿 + 量比/换手/站上MA20/创5日新高 至少2条 |
| 超跌修复 `oversold_rebound` | 回撤≥25% + RSI≤40 + 收阳企稳 |

## 全市场验证结论（必须看）

**样本：199,039 笔已平仓交易，2019-01-02 → 2026-12-28（5031 只，信号冷却期 12 交易日去重）**

| 策略族 | 笔数 | 策略毛收益 | 基准同期 | **超额** | t值 | 判定 |
|---|---|---|---|---|---|---|
| 趋势突破 | 11,110 | -0.65% | +0.50% | **-1.14%** | -11.2 | 无超额 |
| 量价异动 | 83,503 | +0.08% | +0.52% | **-0.45%** | -18.35 | 无超额 |
| 业绩加速 | 43,623 | +0.36% | +0.45% | **-0.09%** | -2.91 | 无超额 |
| 超跌修复 | 60,803 | +1.16% | +1.04% | **+0.12%** | 5.81 | 仅全样本显著·待观察 |

**超额 = 策略毛收益 − 同期全市场等权收益（同一持有区间）。**

**三重检验（全样本显著 + 三段同号为正 + 训练段非负）：没有任何策略族通过。**

| 策略族 | 2019-2021 | 2022-2023 | 2024-2026 |
|---|---|---|---|
| 趋势突破 | -0.91% | -1.39% | -1.28% |
| 量价异动 | -0.28% | -0.43% | -0.56% |
| 业绩加速 | +0.10% | -0.25% | +0.04% |
| 超跌修复 | -0.07% | -0.11% | +0.35% |

### 核心池 10 只的正期望是选池偏差

| 策略族 | 核心池10只 n | 核心池超额 | 全市场其余 n | 其余超额 |
|---|---|---|---|---|
| 业绩加速 | 177 | **+1.17%** | 43,446 | **-0.09%** |
| 趋势突破 | 29 | +2.27% | 11,081 | -1.15% |
| 量价异动 | 290 | -0.03% | 83,213 | -0.45% |
| 超跌修复 | 100 | +0.28% | 60,703 | +0.12% |

核心池是人工挑的「电网设备里表现好的票」——**幸存者偏差**。扩到全市场后「业绩加速 +1.44%」消失（只剩 +0.06% 扣费净收益，PF 1.02）。

### 结论与纪律

1. **全市场层面不宣称任何策略族有 alpha。** 四族的「正收益」主要来自市场整体上涨（beta）。
2. 核心池结论仅作参考，需持续跟踪；不能外推到全市场。
3. 全市场信号只作**观察项**，不作买入依据。
4. 改进方向：指标改用「相对基准超额」；加入行业/市值中性化；对超跌修复做反转因子正交化后再检验。

## 回测口径（`src/backtest.py`）

- 日 K「收盘确认 → 次日开盘条件入场」：开盘不涨停、未停牌、跳空在 [-1%, +3%]、开盘高于防守位
- T+1，止损破位（跳空破位按开盘价成交），2R 止盈，最长持有 5 个交易日
- 同日止损止盈同时触及 → 保守取止损
- 双边各 0.15% 成本，另算 2 倍摩擦压力
- 每笔独立名义 1 万元；最大回撤按 100 万总资金净值曲线算
- 全市场信号**冷却期去重**：同票同族相邻信号间隔 <12 交易日只保留第一个
  （一条财报会在其后每个交易日重复触发，不去重会把样本量夸大数十倍）

## 风控约束（`src/scorecard.py`）

单票 ≤ 20%、单赛道 ≤ 40%、总仓 ≤ 80%、单笔风险 ≤ 总资产 1%（仓位 = 风险预算 / 止损幅度）。

## 文件清单

```
量化选股系统/
├── run_daily.py               一键运行（--wind 核心池 / --full 含全市场）
├── docs/策略逻辑.md            策略底层逻辑说明
├── src/
│   ├── wind.py                Wind 调用封装 + 每日调用上限
│   ├── wind_data.py           Wind 快照/K线解析
│   ├── bootstrap_wind.py      历史K线一次性引导（幂等）
│   ├── update_kline.py        快照 → 当日日K 追加（含除权检测）
│   ├── fetch.py               akshare 免费源（新浪日K/百度估值/财务/日历/指数）
│   ├── build_panel.py         面板数据构建
│   ├── build_financial.py     业绩报表落盘（核心池）
│   ├── pit_finance.py         法定披露截止日 PIT 对齐
│   ├── factors.py             五维因子（时序+截面）
│   ├── strategies.py          四套策略族
│   ├── backtest.py            回测引擎
│   ├── engine.py              核心池主流程（因子→信号→回测→候选）
│   ├── scorecard.py           单票评分卡 + 组合风控
│   ├── report.py              日报 HTML + 评估报告
│   ├── build_pool.py          全市场股票池（剔除 ST/北交所/次新）
│   ├── market_data.py         全市场历史日K（新浪，多进程）
│   ├── build_financial_market.py  全市场 PIT 财务（31 期）
│   ├── valuation.py           全市场 PE/PB 推算（TTM EPS / BPS）
│   ├── engine_market.py       全市场向量化引擎（信号+回测）
│   ├── validate_market.py     全市场验证（基准超额 + 样本外 + 选池偏差）
│   ├── market_snapshot.py     全市场当日快照 + 日K追加
│   ├── market_scan.py         全市场每日信号扫描
│   └── fill_latest.py         补齐缺失交易日
├── data/
│   ├── universe.json          核心池（10 只）
│   ├── market/pool.json       全市场池（5032 只）
│   ├── market/kline/*.pkl     全市场前复权日K（新浪）
│   ├── wind/kline/*.pkl       Wind 前复权日K（核心池）
│   ├── wind/snapshot.json     最新 Wind 快照
│   ├── financial/pit_market.pkl   全市场 PIT 财务
│   ├── financial/pit_finance.pkl  核心池 PIT 财务
│   └── wind_budget.json       Wind 每日调用记账
└── output/
    ├── signals.csv / trades.csv      核心池信号与模拟交易
    ├── family_stats.json             核心池逐族统计
    ├── validation.json / .md         全市场验证报告
    ├── market_signals/<date>.json    全市场当日信号
    ├── scorecards.json               单票评分卡
    ├── evaluation.md                 策略评估结论
    └── daily_report.html             每日看板
```

## 已知限制

1. **全市场四族均无显著正超额**（见上）——这是当前最重要的结论。
2. **核心池只有 10 只**：横截面分位意义有限，评分卡总分是绝对阈值法而非池内排序。
3. **全市场估值是推算的**（TTM EPS / BPS），与 Wind 有 <3% 偏差。
4. **不接券商、不自动下单**：信号仅作观察资格，买入仍需人判断。
5. 快照是收盘后数据（15:30 后），不是盘中实时。
6. 全市场日K来自新浪免费源，极少数票（约 6 只）因停牌/退市缺最新数据。

## 声明

本系统为研究与自我纪律工具，不构成投资建议。历史绩效不保证未来表现。
