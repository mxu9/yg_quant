<div align="center">

# yg_quant

**A 股日频多因子研究与组合回测平台**

从行情入库、因子计算、网页评估，到约束组合回测、归因和迅投 QMT 实盘桥接。

仅供研究使用，不构成投资建议。

[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10--3.12-blue)](pyproject.toml)
[![uv](https://img.shields.io/badge/package%20manager-uv-blue)](pyproject.toml)
[![status](https://img.shields.io/badge/status-research%20only-orange)](#)
[![primary](https://img.shields.io/badge/primary-A--share%20long--only-informational)](#)

[安装](#安装) · [更新行情](#更新行情) · [更新因子](#更新因子) · [网页](#网页) · [因子评估](#因子评估) · [股票池](#股票池) · [策略回测](#策略回测) · [可拓展](#可拓展) · [贡献指南](CONTRIBUTING.md)

</div>

实盘把同一套 `score` 写成 QMT 可读的 JSON。内置小市值策略作参考：
周五收盘给名单，下个交易日开盘成交；因子 TopK 仅作为策略实现的演示。
入口统一使用 `uv run --locked python -m`，各命令加 `--help` 可看当前参数。

## 效果展示

**因子总览**

![因子总览](docs/screenshots/factor-eval.jpg)

**深度报告**

![深度报告](docs/screenshots/factor-detail-1.png)

![深度报告分层](docs/screenshots/factor-detail-2.png)

![深度报告多空](docs/screenshots/factor-detail-3.png)

**策略回测**

![小市值回测净值](docs/screenshots/backtest-nav.jpg)

**业绩归因**

![收益树](docs/screenshots/attribution-tree.png)

![十风格贡献](docs/screenshots/attribution-style.png)

## 目录

| 包 | 功能 |
|----|--------|
| `DailyUpdates` | 行情入库、因子增量 |
| `FactorEvaluates` | 因子评估 |
| `StyleCrowding` | 风格拥挤 |
| `frontend` / `App` | 网页与后端 |
| `StrategyEngine` | 回测、仓位、实盘桥、归因 |
| `Strategies` | 策略 |
| `Universes` | 股票池 |
| `qmt_scripts` | 拷进迅投 QMT 的脚本 |

## 安装

先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)。
默认开发环境为 Python 3.12；uv 会在需要时下载解释器，并创建项目虚拟环境 `.venv`。

```powershell
uv sync --locked
Copy-Item .env.example .env
```

`uv sync --locked` 默认包含测试所需的开发依赖，无需手动激活虚拟环境。
依赖声明在 `pyproject.toml`，具体版本由 `uv.lock` 锁定。

拉行情需要 `TUSHARE_TOKEN`，写进 `.env` 即可。前端：`cd frontend && npm install`。

数据默认在仓库根 `data/`，已 gitignore。环境变量一览见文末。

## 更新行情

```powershell
uv run --locked python -m DailyUpdates.data_fetcher.main_scheduler
```

空库从 `20050101` 重建，之后按最后交易日增量。增删数据集改 [`main_scheduler.py`](DailyUpdates/data_fetcher/main_scheduler.py) 里的 `dataset_config`。默认 Tushare；也可把 `data_source` 改成 `Akshare`。

SQLite 的 `market_data` 是唯一底账；调度器写库成功后，会原子发布
`market_projection/` 中的股票日频 float64 面板，供因子、评估和回测快速读取。
指数、ETF、财务和事件数据仍直接读取 SQLite。投影缺失、落后或损坏时读取会明确失败；
可用以下命令从底账全量重建：

```powershell
uv run --locked python -m DailyUpdates.storage.market_projection --rebuild
```

| 参数 | 含义 |
|------|------|
| `--start YYYYMMDD` | 可选起点。空库仍从 `20050101` 起；有库时与最后交易日取较晚者。也可用 `YG_QUANT_START_DATE`。 |

截止日用环境变量 `YG_QUANT_END_DATE`，默认当天。

库里是未复权价加一列 `adj_factor`。读的时候默认后复权：`原始价 × adj_factor`。对照原始价设 `YG_QUANT_PRICE_ADJUST=none`。

### ETF 复权因子

Tushare 行情调度成功后，`main_scheduler` 使用 `fund_adj` 补齐已有 ETF 行情的复权因子。
每轮最多检查指定区间内最近 10 个有缺口的交易日。首次迁移或中断后需要补齐全部历史时，
使用独立入口。建议先备份数据库。

```powershell
# 只读检查，支持尚未增加 adj_factor 的旧库
uv run --locked python -m DailyUpdates.data_fetcher.etf_adj_updater --check
# 全部历史，只补缺。按两年窗口分组，合并请求后对残留缺口逐只重试
uv run --locked python -m DailyUpdates.data_fetcher.etf_adj_updater
# 检查单只基金
uv run --locked python -m DailyUpdates.data_fetcher.etf_adj_updater --symbol 159915.SZ --check
# 重新获取指定范围的因子，允许覆盖有效值
uv run --locked python -m DailyUpdates.data_fetcher.etf_adj_updater `
    --symbol 159915.SZ --start 20240101 --end 20251231 --refresh
```

独立入口直接更新已有 `etf_data` 行的 `adj_factor`。未匹配记录保留缺失状态。
每批事务独立提交。刷新需指定证券或同时指定起止日期。退出码 0 表示执行成功或检查已完成，
1 表示失败，2 表示仍有缺口或刷新未完整返回。日常调度记录接口异常并继续股票流程，
数据库异常会中止执行。独立入口不会下载日线、发布股票投影或重算股票因子。

在安装了 ygquant-sdk 的项目中，可调用
`client.get_price("159915.SZ", adjust="qfq")` 查询前复权，`hfq` 查询后复权。
查询区间内缺少有效因子时，SDK 会报错。设置 `ETF_ADJ_LIVE=1` 后可单独运行
`tests/test_etf_adj_live.py`，它使用临时数据库验证历史回填和每日补缺。

## 更新因子

```powershell
uv run --locked python -m DailyUpdates.factor_updates.factor_updater
uv run --locked python -m DailyUpdates.factor_updates.factor_updater --only "style_*"
uv run --locked python -m DailyUpdates.factor_updates.factor_updater `
    --only "emotion_*,risk_*,technical_*,momentum_*"
uv run --locked python -m DailyUpdates.factor_updates.factor_updater `
    --only "quality_*,basics_*,growth_*,pershare_*"
uv run --locked python -m DailyUpdates.factor_updates.factor_updater --only lgbm_combo_8
uv run --locked python -m DailyUpdates.factor_updates.factor_updater --rebuild
```

改过实现或复权口径后必须 `--rebuild`，再重跑全库评估。因子放在 `DailyUpdates/factor_updates/factors/`，继承 `BaseFactor`。合成因子声明 `factor_dependencies`，更新器先算子因子；`--only` 会自动带上依赖。`lgbm_combo_8` 用与 `lgbm` 策略相同的 LambdaRank（lookback=252、horizon=20、blend=0.45、smooth=0.40），每 20 个交易日重拟合，中间日向前填充，写入后可当普通因子看 IC。

| 参数 | 含义 |
|------|------|
| `--rebuild` | 全量重算并覆盖已有序列。等价 `YG_QUANT_FACTOR_REBUILD=1`。 |
| `--only` | 只更新这些因子，逗号分隔，支持 `style_*` 这种前缀。也可用 `YG_QUANT_FACTOR_ONLY`。 |
| `--workers` | 计算线程数，默认 `8`。写入线程另由 `YG_QUANT_FACTOR_WRITE_WORKERS` 控制。 |

## 网页

```powershell
uv run --locked python -m App
```

```powershell
cd frontend
npm run dev
```

打开 `http://127.0.0.1:5173`。评估和回测的日志看跑
`uv run --locked python -m App` 的终端。

## 因子评估

远期收益：`fwd_ret_Nd[T] = open[T+1+N] / open[T+1] - 1`。默认 IC / RankIC 是 N=5；`ic_20` / `rank_ic_20` 用 N=20 的累计远期收益，给 20 日调仓筛因子。`ic_decay_20d` 只是把 5 日标签往后挪 20 日，不是 20 日持有期 IC。

```powershell
uv run --locked python -m FactorEvaluates.run_batch --start 2010-01-01
```

默认**不**组装 `X_T`，也**不**跑 `exposure` / `pure_ic` / `attribution`。需要时显式加：

```powershell
uv run --locked python -m FactorEvaluates.run_batch --start 2010-01-01 --xt
```

| 参数 | 默认 | 含义 |
|------|------|------|
| `--start` | `2010-01-01` | 评估起点 |
| `--end` | 行情最后交易日 | 评估终点（不是 trade_calendar 里尚未拉行情的未来开市日） |
| `--universe` | `all` | 股票池，与回测相同 |
| `--horizon` | `5` | 远期收益天数 N |
| `--batch-size` | `32` | 一次装入内存的因子个数 |
| `--n-workers` | `0` | 日度进程数；`0` 按内存自动选，`>0` 用指定值 |
| `--xt` | 关 | 启用暴露/纯化IC/归因并组装 X_T |
| `--run-id` | 自动 | 这次全库评估的目录名 |

新指标放进 `FactorEvaluates/metrics/`。

## 股票池

评估、回测、实盘、风格拥挤共用 `--universe`，不改底层数据。规则按当时信息：ST 用历史简称，指数用最近成分快照。

内置：`all`，指数 `hs300` / `zz500` / `zz1000` / `sz50` / `cyb` / `zzhz` / `sme` / `kcb50`，板块 `main` / `gem` / `star` / `bse`。新池在 `Universes/` 加一个 `Universe` 子类。

## 策略回测

信号在收盘 T 可得，目标仓位 T+1 开盘成交。策略只实现 `score(ctx) -> TargetHoldings`。

```powershell
uv run --locked python -m StrategyEngine --mode backtest `
    --start 2010-01-01 --factor alpha001 --n 50
uv run --locked python -m StrategyEngine --mode backtest --strategy equal `
    --factor chip_low_deposit,alpha074 --n 50 --rebalance 20
uv run --locked python -m StrategyEngine --mode backtest --strategy icir `
    --factor alpha001,alpha002,-turnover --n 50 --rebalance 20
uv run --locked python -m StrategyEngine --mode backtest --strategy lgbm `
    --factor chip_low_deposit,alpha074 --n 50 --rebalance 20
uv run --locked python -m StrategyEngine --mode backtest --strategy small_cap --start 2023-01-01
uv run --locked python -m StrategyEngine --mode backtest --strategy small_cap --allocator min_vol
uv run --locked python -m StrategyEngine --mode live `
    --strategy small_cap --cash 500000 --account 资金账号
uv run --locked python -m StrategyEngine --mode attribute --run small_cap_20260902_120000
```

`--mode` 必填。`equal`：各因子截面 z 等权平均后 Top N，作合成基准。`icir`：滚动 RankIC 的 ICIR 加权合成后再 Top N（负 ICIR 置 0）。`lgbm`：已实现持有期上用 LambdaRank 学截面排序，预测分与等权 z 混合后再 Top N。前缀 `-` 表示取负。策略自己的参数写在 `cli_fields` 里，CLI 启动时按 `--key` 自动登记（下划线变连字符，如 `anti_tail` → `--anti-tail`），默认值由该策略的 `from_cli` 处理。`python -m StrategyEngine --help` 列出当前已发现项。实盘写出 `data/strategy_runs/live/qmt_orders.json`，客户端脚本见 [`qmt_scripts/`](qmt_scripts/README.md)。归因读已有回测快照，不重跑策略。也可 `python -m StrategyEngine.attribution --run <快照id>`。

**通用**

| 参数 | 默认 | 含义 |
|------|------|------|
| `--mode` | 必填 | `backtest` 开盘撮合；`live` 写 QMT JSON；`attribute` 读某次回测做归因 |
| `--strategy` | `topk`（若存在） | `Strategies/` 里已发现的策略 |
| `--start` / `--end` | `2010-01-01` / 行情最后交易日 | 回测区间 |
| `--universe` | `all` | 股票池 |
| `--allocator` | `equal` | 候选选出后的权重。可选 `min_vol`、`max_sharpe`、`max_quadratic_utility`、`efficient_return`、`efficient_risk`、`multiobjective`、`min_l2`、`min_semivariance`、`min_cvar`、`min_cdar`、`hrp` |
| `--cash` | `1000000` | 回测初始资金；实盘是分配给该策略的资金 |
| `--commission` / `--stamp` | `0.0003` / `0.0005` | 佣金；印花税仅卖出 |
| `--benchmark` | 沪深300 | 基准指数代码；空字符串或 `--no-benchmark` 关闭 |
| `--out` | 自动 | 回测净值 CSV / 归因 JSON 路径 |

**策略参数**由各策略的 `cli_fields` 声明。新策略加字段只需改策略类。

**仓位优化**（`--allocator` 不是 `equal` 时）

| 参数 | 默认 | 含义 |
|------|------|------|
| `--allocator-lookback` | `252` | 收益回看交易日 |
| `--max-weight` | `1` | 单票上限，`1` 表示不限制 |
| `--mu-model` | `geometric` | 需要 μ 时：`geometric` / `arithmetic` / `ema` |
| `--risk-free-rate` | `0.02` | `max_sharpe` 年化无风险利率 |
| `--risk-aversion` | `1` | `max_quadratic_utility` 的风险厌恶 |
| `--target-return` | μ 的 60% 分位 | `efficient_return` 目标年化收益 |
| `--target-volatility` | 等权波动 × 1.15 | `efficient_risk` 目标年化波动 |
| `--l2-gamma` | `0.1` | `multiobjective` / `min_l2` 的 L2 系数 |
| `--tc-rate` | `0.001` | `multiobjective` 换手惩罚 |
| `--tail-confidence` | `0.95` | `min_cvar` / `min_cdar` 的 β |

**实盘 / 归因**

| 参数 | 含义 |
|------|------|
| `--account` | 写入 JSON 的 QMT 资金账号 |
| `--qmt-json` | 对接 JSON 路径，默认 `data/strategy_runs/live/qmt_orders.json` |
| `--run` | `attribute`：快照 id 或 JSON 路径 |

`python -m StrategyEngine.attribution` 只有 `--run`（必填）和 `--out`。

新策略、新分配器怎么加，见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 可拓展

数据源、因子、指标、股票池、策略都是放对目录、继承基类就会被扫到。仓位分配器还要在 `REGISTRY` 登记一行。

| 要加 | 放哪里 |
|------|--------|
| 数据源 | `DailyUpdates/data_fetcher/data_sources/` |
| 数据集 | `main_scheduler.py` 的 `dataset_config` |
| 因子 | `DailyUpdates/factor_updates/factors/` |
| 评估指标 | `FactorEvaluates/metrics/` |
| 股票池 | `Universes/` |
| 策略 | `Strategies/` |
| 仓位分配 | `StrategyEngine/allocators/` |

## StyleCrowding

```powershell
uv run --locked python -m StyleCrowding run --start 2018-01-01
uv run --locked python -m StyleCrowding incremental
```

| 子命令 | 参数 | 含义 |
|--------|------|------|
| `run` | `--start` / `--end` | 全量或指定区间，默认从 `2018-01-01` 到日历末日 |
| `run` | `--universe` | 股票池，默认 `all` |
| `run` | `--skip` | 跳过指标，如 `pairwise` |
| `run` | `--group` | 只跑这些分组，如 `10 5` |
| `run` | `--orientation` | `positive` / `reverse` |
| `incremental` | `--end` / `--skip` | 从上次发布的最后一天接着算 |

网页：**因子分析 → 风格拥挤**。详见 [`StyleCrowding/README.md`](StyleCrowding/README.md)。

## 测试

```powershell
uv run --locked python -m pytest tests
```

Akshare 真实接口默认跳过，设 `AKSHARE_LIVE=1` 才跑。

## 第三方

- Alpha101 按 Kakushadze, *101 Formulaic Alphas*, 2016（[arXiv:1601.00991](https://arxiv.org/abs/1601.00991)）。
- 风格轴是研究用实现，不是 MSCI 官方因子。

---

## 附录

### 数据目录

```text
data/
  yg_quant.db
  market_projection/
  factors/
  factor_eval/
  style_crowding/
  strategy_runs/
    backtest/
    live/
```

覆盖顺序：构造参数 > 环境变量 > `data/`。

| 变量 | 默认 |
|------|------|
| `YG_QUANT_DATA_DIR` | `<仓库根>/data` |
| `YG_QUANT_DB_PATH` | `<数据根>/yg_quant.db` |
| `YG_QUANT_MARKET_PROJECTION_DIR` | 库同级 `market_projection/` |
| `YG_QUANT_FACTOR_DIR` | 库同级 `factors/` |
| `YG_QUANT_EVAL_DIR` | 库同级 `factor_eval/` |
| `YG_QUANT_STYLE_CROWDING_DIR` | `<数据根>/style_crowding/` |
| `YG_QUANT_START_DATE` / `YG_QUANT_END_DATE` | 空库从 `20050101` 到当天 |
| `YG_QUANT_FACTOR_ONLY` | 全部因子 |
| `YG_QUANT_FACTOR_REBUILD` | 增量 |
| `YG_QUANT_FACTOR_WORKERS` | `8` |
| `YG_QUANT_PRICE_ADJUST` | `hfq` |
| `YG_QUANT_BETA_INDEX` | `index_SH000300` |

### 库表

行情底账在 `market_data`；股票日频数值列另发布为 `data/market_projection/` 下的
float64 读取投影，不替代 SQLite。因子在 `data/factors/` 的 bin，不进 SQLite。
其余是行业、股票资料、财务、指数成分等 sidecar。财务截面对齐用 `ann_date`。
