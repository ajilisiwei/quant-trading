"""演示飞书信号推送.

运行方式::

    export QT_FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/xxx"
    python -m examples.send_signal

功能：

1. 模拟发送一条 BUY 信号；
2. 模拟发送一条 SELL 信号；
3. 发送一条回测报告（使用一组示例绩效数据）。

未配置 ``QT_FEISHU_WEBHOOK`` 时，仅打印提示信息而不抛异常。
"""

from __future__ import annotations

import logging

from signals.feishu import (
    ENV_FEISHU_WEBHOOK,
    get_webhook_url,
    send_backtest_report,
    send_feishu_signal,
)


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _demo_buy() -> bool:
    return send_feishu_signal(
        signal_type="BUY",
        stock_code="600519",
        stock_name="贵州茅台",
        price=1700.50,
        reason="金叉信号: MA5(1700.83) 上穿 MA20(1685.21)",
        strategy="SmaCross",
    )


def _demo_sell() -> bool:
    return send_feishu_signal(
        signal_type="SELL",
        stock_code="000001",
        stock_name="平安银行",
        price=10.83,
        reason="死叉信号: MA5(10.80) 下穿 MA20(10.82)",
        strategy="SmaCross",
    )


def _demo_backtest_report() -> bool:
    report_data = {
        "total_return_pct": 18.42,
        "annual_return_pct": 21.05,
        "max_drawdown_pct": -7.31,
        "sharpe_ratio": 1.62,
        "win_rate": 56.25,
        "total_trades": 16,
    }
    trades = [
        {"date": "2026-01-08", "side": "BUY", "price": 10.51, "size": 100},
        {"date": "2026-01-22", "side": "SELL", "price": 10.92, "size": 100},
        {"date": "2026-02-11", "side": "BUY", "price": 10.74, "size": 100},
        {"date": "2026-02-26", "side": "SELL", "price": 11.18, "size": 100},
        {"date": "2026-03-12", "side": "BUY", "price": 11.02, "size": 100},
        {"date": "2026-03-30", "side": "SELL", "price": 11.85, "size": 100},
    ]
    return send_backtest_report(
        report_data=report_data,
        trades=trades,
        strategy_name="SmaCross 双均线",
        stock_code="000001",
    )


def main() -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    if not get_webhook_url():
        log.warning(
            "未检测到飞书 Webhook 配置。请设置环境变量 %s 或在 config/config.yaml 中"
            " feishu.webhook_url 处填入，例如:\n"
            "    export %s='https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx'",
            ENV_FEISHU_WEBHOOK,
            ENV_FEISHU_WEBHOOK,
        )
        return

    log.info("发送 BUY 信号 ...")
    log.info("BUY 结果: %s", _demo_buy())

    log.info("发送 SELL 信号 ...")
    log.info("SELL 结果: %s", _demo_sell())

    log.info("发送回测报告 ...")
    log.info("Backtest 结果: %s", _demo_backtest_report())


if __name__ == "__main__":
    main()
