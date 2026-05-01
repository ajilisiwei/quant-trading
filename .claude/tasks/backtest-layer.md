# 任务：Backtrader 数据适配器 + 示例策略 + 绩效分析

## 项目路径
/Users/daiweiwei/workbench/ai/quant-trading

## 环境
- 已激活的 venv: source .venv/bin/activate
- 依赖已安装: akshare, pandas, pyarrow, pyyaml, tqdm
- 需要安装: backtrader (pip install backtrader)

## 已有代码结构
- data/fetcher.py — fetch_daily(code, start, end) 获取日线
- data/storage.py — save/load DataFrame 到 Parquet
- config/settings.py — 配置管理

## 目标
实现 Backtrader 数据馈送层，让本地存储的 Parquet 数据可以直接喂给 Backtrader 跑回测。

## 具体要实现的文件

### 1. backtest/feed.py — Backtrader 数据馈送

Backtrader 需要 `bt.feeds.PandasData` 的子类来定义数据列映射。

```python
import backtrader as bt

class AStockData(bt.feeds.PandasData):
    """A 股日线数据馈送（从本地 Parquet 加载）。

    字段映射：
    - date → datetime（索引）
    - open → open
    - high → high
    - low → low
    - close → close
    - volume → volume
    - openinterest → 0（A 股无持仓兴趣，固定 0）
    """
    params = (
        ("datetime", "date"),
        ("open", "open"),
        ("high", "high"),
        ("low", "low"),
        ("close", "close"),
        ("volume", "volume"),
        ("openinterest", None),  # A 股不需要
    )
```

但需要补一个工具函数：

```python
def load_backtrader_data(
    stock_code: str,
    start_date: str = None,
    end_date: str = None,
    adjust: str = "qfq",
) -> bt.feeds.PandasData:
    """从本地 Parquet 加载股票数据，返回 Backtrader 数据馈送。

    流程：
    1. 检查本地 Parquet 是否存在
    2. 如果不存在或日期范围不够，调 fetcher.fetch_daily() 下载并缓存
    3. 用 PandasData 包装
    4. 返回
    """
```

### 2. backtest/metrics.py — 绩效分析

策略跑完后需要计算关键指标。提供一个函数：

```python
def analyze_performance(
    cerebro_or_strategy,
    risk_free_rate: float = 0.02,  # 2% 无风险利率
) -> dict:
    """计算回测绩效指标。

    返回字典包含：
    - total_return_pct: 总收益率(%)
    - annual_return_pct: 年化收益率(%)
    - max_drawdown_pct: 最大回撤(%)
    - sharpe_ratio: 夏普比率
    - win_rate: 胜率(%)
    - total_trades: 总交易次数
    - avg_holding_days: 平均持仓天数
    """
```

使用 backtrader 自带的 analyzers: `bt.analyzers.SharpeRatio`, `bt.analyzers.DrawDown`, `bt.analyzers.Returns`, `bt.analyzers.TradeAnalyzer`。

### 3. strategies/sma_cross.py — 示例策略

经典双均线交叉策略：

```python
class SmaCross(bt.Strategy):
    """双均线交叉策略。

    参数：
    - fast: 快线周期（默认 5）
    - slow: 慢线周期（默认 20）
    - stake: 每次买入股数（默认 100）
    
    规则：
    - 金叉（fast 上穿 slow）→ 买入
    - 死叉（fast 下穿 slow）→ 卖出
    - 已有持仓时不再买入
    """
    params = (
        ("fast", 5),
        ("slow", 20),
        ("stake", 100),
    )
```

### 4. strategies/mean_reversion.py — 均值回归策略

```python
class MeanReversion(bt.Strategy):
    """布林带均值回归策略。

    参数：
    - period: 布林带周期（默认 20）
    - devfactor: 标准差倍数（默认 2）
    - stake: 每次买入股数（默认 100）

    规则：
    - 价格触及下轨 → 买入
    - 价格回到中轨或触及上轨 → 卖出
    """
```

### 5. examples/run_backtest.py — 回测演示

```python
"""运行回测演示。

使用方法：
    python -m examples.run_backtest

流程：
    1. 加载 stocks_config（在文件里定义一个股票列表+日期）
    2. 如果本地没有数据，自动下载
    3. 用 SmaCross 策略跑回测
    4. 打印绩效报表
    5. 用 MeanReversion 再跑一次
    6. 对比两种策略
    
一个股票跑完整流程即可。
"""
```

## 约束
- 所有代码有 type hints + 中文 docstring
- 回测要有详细的 log（开仓/平仓时间、价格、盈亏）
- 不要依赖 matplotlib（在 CLI 环境下不需要绘图）
- 资金管理：初始资金 100,000，手续费万 2.5，每笔 100 股
- 回测日期用 2025 年数据

## 验收标准
1. `python -m examples.run_backtest` 能打印出两支策略的对比
2. 日志显示每笔交易明细（开仓日期、价格、平仓日期、价格、盈亏）
3. 绩效指标完整（收益率、夏普、最大回撤、胜率、交易次数）
