"""数据层 demo.

演示三件事：
1. 拉取并打印 A 股股票列表（不含行业，更快）；
2. 批量下载样例股票最近 1 年的日线数据；
3. 加载本地数据并打印统计。

运行::

    cd /Users/daiweiwei/workbench/ai/quant-trading
    python -m examples.demo_data
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pandas as pd

from config.settings import get_settings
from data.fetcher import fetch_stock_list
from data.pipeline import download_all_stocks
from data.storage import get_stock_path, load_dataframe


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main() -> None:
    settings = get_settings()
    _setup_logging(settings.log_level)
    log = logging.getLogger("demo")

    # ------------------------------------------------------------------ #
    # 1) 股票列表
    # ------------------------------------------------------------------ #
    log.info("=== Step 1: 拉取 A 股股票列表 ===")
    stock_list = fetch_stock_list(with_industry=False)
    log.info("共 %d 只 A 股", len(stock_list))
    log.info("前 5 条样例:\n%s", stock_list.head().to_string(index=False))

    # ------------------------------------------------------------------ #
    # 2) 下载样例股票最近 1 年的日线
    # ------------------------------------------------------------------ #
    log.info("=== Step 2: 下载样例股票最近 1 年日线 ===")
    sample_codes: list[str] = [
        "600519",  # 贵州茅台
        "000001",  # 平安银行
        "300750",  # 宁德时代
        "002415",  # 海康威视
    ]
    end_dt = datetime.now().date()
    start_dt = end_dt - timedelta(days=365)
    stats = download_all_stocks(
        start_date=start_dt.strftime("%Y%m%d"),
        end_date=end_dt.strftime("%Y%m%d"),
        max_workers=4,
        stock_codes=sample_codes,
    )
    log.info("下载结果: %s", stats.as_dict())

    # ------------------------------------------------------------------ #
    # 3) 加载并展示统计
    # ------------------------------------------------------------------ #
    log.info("=== Step 3: 读取本地数据并展示统计 ===")
    for code in sample_codes:
        path = get_stock_path(code)
        if not path.exists():
            log.warning("%s 无本地数据", code)
            continue
        df: pd.DataFrame = load_dataframe(path)
        if df.empty:
            log.warning("%s 数据为空", code)
            continue
        log.info(
            "代码=%s 行数=%d 区间=[%s, %s] 最新收盘=%.2f",
            code,
            len(df),
            df["date"].min().date(),
            df["date"].max().date(),
            float(df["close"].iloc[-1]),
        )


if __name__ == "__main__":
    main()
