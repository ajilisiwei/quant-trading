"""网格搜索演示：在统一股份上对 SmaCross 参数做穷举搜索.

运行::

    cd /Users/daiweiwei/workbench/ai/quant-trading
    python -m examples.run_optimization

注意点：

- 所选时间窗口必须在本地有数据（执行前可先 ``python -m scripts.daily_signal_scan``
  或手动调 ``data.fetcher.fetch_daily`` 拉一遍）；
- 网格大小 = ``len(fast) * len(slow)``，9 组合 = 9 次回测，耗时数秒级；
- 输出会同时打印控制台 + 推送一条飞书摘要（如已配置 webhook）。
"""

from __future__ import annotations

import logging

from backtest.optimizer import (
    format_optimization_table,
    grid_search,
)
from signals.feishu import get_webhook_url, send_backtest_report
from strategies.sma_cross import SmaCross


# ---------------------------------------------------------------------- #
# 配置
# ---------------------------------------------------------------------- #
TARGET_CODE = "600506"
TARGET_NAME = "统一股份"
START_DATE = "20260105"
END_DATE = "20260430"

# 9 组合：3 × 3
PARAM_GRID = {
    "fast": [3, 5, 8],
    "slow": [15, 20, 30],
}

OPTIMIZE_METRIC = "sharpe_ratio"


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("backtrader").setLevel(logging.WARNING)


def _push_best_to_feishu(result, target_label: str) -> None:
    log = logging.getLogger(__name__)
    if not get_webhook_url():
        log.info("未配置飞书 Webhook，跳过推送")
        return
    best = result.best
    label = f"{SmaCross.__name__} 最优 {best.params}"
    ok = send_backtest_report(
        report_data=best.report.as_dict(),
        trades=[],  # 网格搜索不记录成交明细
        strategy_name=label,
        stock_code=target_label,
    )
    log.info("飞书推送 [网格搜索最优]: %s", "成功" if ok else "失败")


def main() -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    result = grid_search(
        strategy_cls=SmaCross,
        stock_code=TARGET_CODE,
        start_date=START_DATE,
        end_date=END_DATE,
        param_grid=PARAM_GRID,
        metric=OPTIMIZE_METRIC,
    )

    log.info("\n" + format_optimization_table(result))

    target_label = f"{TARGET_CODE} {TARGET_NAME}"
    _push_best_to_feishu(result, target_label)


if __name__ == "__main__":
    main()
