"""组合回测演示：watchlist 中的 3 只股票同时跑 SmaCross 策略.

运行::

    cd /Users/daiweiwei/workbench/ai/quant-trading
    python -m examples.run_portfolio

约定：

- 总资金 30 万，按等权分配（每只 10 万）；
- 每只股票分别跑 ``SmaCross(fast=5, slow=20)``；
- 最终汇总成组合级绩效，并打印明细表；
- 已配置飞书 Webhook 时会推送一份组合摘要。
"""

from __future__ import annotations

import logging

from backtest.portfolio import (
    StockSpec,
    format_portfolio_report,
    run_portfolio_backtest,
)
from signals.feishu import get_webhook_url, send_backtest_report
from strategies.sma_cross import SmaCross


# ---------------------------------------------------------------------- #
# 配置
# ---------------------------------------------------------------------- #
INITIAL_CASH = 300_000.0
COMMISSION = 2.5e-4
RISK_FREE_RATE = 0.02

START_DATE = "20250101"
END_DATE = "20251231"
START_DATE_SHORT = "20260105"
END_DATE_SHORT = "20260430"

WATCHLIST: list[StockSpec] = [
    StockSpec(code="000001", name="平安银行", start_date=START_DATE, end_date=END_DATE),
    StockSpec(code="600519", name="贵州茅台", start_date=START_DATE, end_date=END_DATE),
    # 600506 数据只有 2026 区间，单独使用对应起止日
    StockSpec(
        code="600506",
        name="统一股份",
        start_date=START_DATE_SHORT,
        end_date=END_DATE_SHORT,
    ),
]

STRATEGY_PARAMS = {"fast": 5, "slow": 20, "stake": 100}


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("backtrader").setLevel(logging.WARNING)


def _push_to_feishu(report) -> None:
    log = logging.getLogger(__name__)
    if not get_webhook_url():
        log.info("未配置飞书 Webhook，跳过推送")
        return
    # 把组合报告塞进 send_backtest_report 的字段语义
    payload = {
        "total_return_pct": report.total_return_pct,
        "annual_return_pct": 0.0,  # 组合级年化暂不计算
        "max_drawdown_pct": report.weighted_max_drawdown_pct,
        "sharpe_ratio": report.weighted_sharpe,
        "win_rate": 0.0,
        "total_trades": report.total_trades,
    }
    label = f"组合回测 ({len(report.stocks)} 只 / SmaCross)"
    stock_label = ", ".join(f"{s.spec.name}({s.spec.code})" for s in report.stocks)
    ok = send_backtest_report(
        report_data=payload,
        trades=[],
        strategy_name=label,
        stock_code=stock_label,
    )
    log.info("飞书推送 [组合回测]: %s", "成功" if ok else "失败")


def main() -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    report = run_portfolio_backtest(
        strategy_cls=SmaCross,
        stocks=WATCHLIST,
        initial_cash=INITIAL_CASH,
        commission=COMMISSION,
        risk_free_rate=RISK_FREE_RATE,
        strategy_params=STRATEGY_PARAMS,
    )
    log.info("\n" + format_portfolio_report(report))
    _push_to_feishu(report)


if __name__ == "__main__":
    main()
