# A 股量化交易系统

基于 Python 的 A 股自动化交易系统，支持回测、信号生成、半自动交易。

## 项目结构

```
quant-trading/
├── data/             # 数据获取和存储
├── strategies/       # 策略实现
├── backtest/         # 回测引擎
├── risk/             # 风控模块
├── signals/          # 信号推送（飞书等）
├── broker/           # 交易接口
├── config/           # 配置文件
├── utils/            # 工具函数
├── notebooks/        # 分析笔记
└── scripts/          # 定时任务入口
```

## 开发计划

见 docs/roadmap.md
