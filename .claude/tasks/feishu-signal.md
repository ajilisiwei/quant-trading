# 任务：飞书 Bot 信号推送模块

## 项目路径
/Users/daiweiwei/workbench/ai/quant-trading

## 环境
- venv: source .venv/bin/activate
- 依赖已安装：requests, akshare, backtrader, pandas, pyarrow

## 已有代码
- strategies/sma_cross.py — SmaCross 策略
- strategies/mean_reversion.py — MeanReversion 策略
- backtest/feed.py — 数据加载
- backtest/metrics.py — 绩效分析
- examples/run_backtest.py — 回测演示

## 目标
实现策略信号通过飞书 Bot 推送到群聊。飞书 Webhook 的 URL 格式是：
`https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`

## 具体实现

### 1. config/config.yaml — 配置文件
在 config/ 下创建一个 YAML 配置文件模板（不包含真实 key，通过环境变量 QT_FEISHU_WEBHOOK 传入）：

```yaml
# 飞书通知配置
feishu:
  webhook_url: "${QT_FEISHU_WEBHOOK}"
  
# 回测/运行配置
backtest:
  initial_cash: 100000
  commission: 0.00025
  stake: 100
```

### 2. signals/feishu.py — 飞书通知模块

```python
"""飞书 Bot 信号推送.

使用飞书群机器人 Webhook 发送策略信号、
每日简报和回测报告。
"""

# 核心函数：

def send_feishu_signal(
    signal_type: str,       # "BUY" / "SELL" / "HOLD"
    stock_code: str,        # "600519"
    stock_name: str,        # "贵州茅台"
    price: float,
    reason: str,            # "金叉信号: MA5(10.83)上穿MA20(10.81)"
    strategy: str = "",     # 策略名称
) -> bool:
    """发送单条交易信号到飞书群.

    使用飞书消息卡片（interactive card）格式，包含：
    - 标题：signal_type 对应颜色（BUY=绿色🟢, SELL=红色🔴, HOLD=灰色⚪）
    - 股票名称 + 代码
    - 当前价格
    - 信号原因
    - 策略名称
    - 时间戳
    """

def send_daily_summary(
    date: str,              # "2026-05-01"
    stats: dict,            # 包含持仓、盈亏等
    signals_today: list[dict] = None,
) -> bool:
    """发送每日收盘简报到飞书群.

    卡片内容：
    - 标题: "📊 每日简报 YYYY-MM-DD"
    - 今日信号数
    - 当前持仓摘要
    - 账户净值
    """

def send_backtest_report(
    report_data: dict,      # 回测绩效指标
    trades: list[dict],     # 交易明细列表
    strategy_name: str,
    stock_code: str,
) -> bool:
    """发送回测报告到飞书群（用于策略验证后通知）.
    
    卡片内容：
    - 策略名称 + 股票
    - 总收益率、年化收益、最大回撤
    - 夏普比率、胜率、交易次数
    - 交易明细列表
    """

def get_webhook_url() -> str:
    """从环境变量 QT_FEISHU_WEBHOOK 获取飞书 Webhook URL.

    优先级：
    1. 环境变量 QT_FEISHU_WEBHOOK
    2. config.yaml 中的 feishu.webhook_url
    """
```

### 3. examples/send_signal.py — 信号发送演示

```python
"""演示飞书信号推送.

运行方式：
    export QT_FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/xxx"
    python -m examples.send_signal

功能：
    1. 模拟发送一条 BUY 信号
    2. 模拟发送一条 SELL 信号
    3. 发送一条回测报告（使用上一次回测结果，如有缓存）
    
如果 QT_FEISHU_WEBHOOK 未设置，打印提示信息而不是崩溃。
"""
```

### 4. scripts/daily_report.py — 定时任务入口

```python
"""定时任务：每日收盘后运行。

用于 cronjob 调度：
    python -m scripts.daily_report

功能：
    1. 检查配置的持仓股票
    2. 获取当日收盘数据（15:00后）
    3. 计算当日盈亏
    4. 发送飞书简报
"""
```

## 飞书消息卡片格式参考（interactive card）

```python
card = {
    "msg_type": "interactive",
    "card": {
        "header": {
            "title": {"tag": "plain_text", "content": f"{emoji} {title}"},
            "template": color,  # "green" / "red" / "grey"
        },
        "elements": [
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": f"**股票**: {stock_name} ({stock_code})\n**价格**: {price:.2f}\n**原因**: {reason}"}
            },
            {"tag": "hr"},
            {
                "tag": "note",
                "elements": [{"tag": "plain_text", "content": f"来自 {strategy} · {timestamp}"}]
            },
        ]
    }
}
```

## 约束
- 所有函数有 type hints + 中文 docstring
- Webhook URL 从环境变量加载，**绝不可硬编码**在代码里
- Webhook 调用失败要有 warn 日志，不要抛异常
- Webhook URL 未配置时，所有发送函数返回 False 并打 warn 日志
- 消息卡片设计参考飞书官方文档格式
