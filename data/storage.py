"""本地 Parquet 存储.

约定的目录结构::

    {data_dir}/
        daily/{stock_code}.parquet      # 日线行情
        stock_list/latest.parquet       # 股票列表快照（可选）
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from config.settings import get_settings

logger = logging.getLogger(__name__)

# 支持的子目录类型
SUPPORTED_DATA_TYPES: frozenset[str] = frozenset({"daily", "stock_list"})


def get_stock_path(
    stock_code: str,
    data_type: str = "daily",
    base_dir: Path | None = None,
) -> Path:
    """返回标准化的 Parquet 文件路径.

    :param stock_code: 6 位股票代码（不带市场后缀）。
    :param data_type: 数据子目录名，必须在 :data:`SUPPORTED_DATA_TYPES` 中。
    :param base_dir: 数据根目录；为 ``None`` 时取全局配置。
    :returns: 形如 ``{base_dir}/{data_type}/{stock_code}.parquet`` 的路径。
    """
    if data_type not in SUPPORTED_DATA_TYPES:
        raise ValueError(
            f"不支持的 data_type: {data_type!r}，可选: {sorted(SUPPORTED_DATA_TYPES)}"
        )
    base = base_dir if base_dir is not None else get_settings().data_dir
    return base / data_type / f"{stock_code}.parquet"


def save_dataframe(df: pd.DataFrame, path: Path) -> None:
    """将 DataFrame 写入 Parquet 文件，自动创建父目录.

    :param df: 待保存的数据。
    :param path: 目标文件路径。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, engine="pyarrow", index=False)
    logger.debug("已写入 %d 行 -> %s", len(df), path)


def load_dataframe(path: Path) -> pd.DataFrame:
    """从 Parquet 文件加载 DataFrame.

    :param path: 源文件路径。
    :returns: 加载得到的 DataFrame。
    :raises FileNotFoundError: 文件不存在。
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Parquet 文件不存在: {path}")
    return pd.read_parquet(path, engine="pyarrow")


def stock_data_exists(stock_code: str, data_type: str = "daily") -> bool:
    """检查指定股票的数据文件是否存在."""
    return get_stock_path(stock_code, data_type=data_type).exists()


def get_data_last_date(stock_code: str, data_type: str = "daily") -> pd.Timestamp | None:
    """读取已存数据中最新的交易日，若文件不存在或为空返回 ``None``.

    :param stock_code: 股票代码。
    :param data_type: 数据子目录。
    """
    path = get_stock_path(stock_code, data_type=data_type)
    if not path.exists():
        return None
    try:
        df = load_dataframe(path)
    except Exception as exc:  # 兜底：损坏的 parquet
        logger.warning("读取 %s 失败: %s", path, exc)
        return None
    if df.empty or "date" not in df.columns:
        return None
    return pd.to_datetime(df["date"]).max()


def get_data_date_range(
    stock_code: str, data_type: str = "daily"
) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """返回已存数据的 ``(first, last)`` 交易日；不存在 / 为空返回 ``None``."""
    path = get_stock_path(stock_code, data_type=data_type)
    if not path.exists():
        return None
    try:
        df = load_dataframe(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 %s 失败: %s", path, exc)
        return None
    if df.empty or "date" not in df.columns:
        return None
    dates = pd.to_datetime(df["date"])
    return dates.min(), dates.max()


def verify_completeness(
    stock_code: str,
    expected_start: str,
    expected_end: str,
    data_type: str = "daily",
) -> dict[str, object]:
    """检查本地缓存是否覆盖 ``[expected_start, expected_end]``.

    返回字典含 ``exists / row_count / actual_start / actual_end /
    missing_start_days / missing_end_days / complete``，纯查询无副作用。
    """
    rng = get_data_date_range(stock_code, data_type=data_type)
    exp_start = pd.to_datetime(expected_start)
    exp_end = pd.to_datetime(expected_end)
    if rng is None:
        return {
            "exists": False,
            "row_count": 0,
            "actual_start": None,
            "actual_end": None,
            "missing_start_days": (exp_end - exp_start).days,
            "missing_end_days": 0,
            "complete": False,
        }
    actual_start, actual_end = rng
    miss_start = max(0, (actual_start - exp_start).days)
    miss_end = max(0, (exp_end - actual_end).days)
    try:
        df_count = len(
            load_dataframe(get_stock_path(stock_code, data_type=data_type))
        )
    except Exception:  # noqa: BLE001
        df_count = 0
    return {
        "exists": True,
        "row_count": df_count,
        "actual_start": actual_start.strftime("%Y-%m-%d"),
        "actual_end": actual_end.strftime("%Y-%m-%d"),
        "missing_start_days": miss_start,
        "missing_end_days": miss_end,
        "complete": miss_start == 0 and miss_end == 0,
    }
