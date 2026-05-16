"""A 股停牌列表获取与本地缓存（Sprint 11 §4.4 / §4.5 依赖项）.

EOD pipeline 在生成信号前会调用本模块，跳过当日停牌的标的；
开盘撮合脚本也会用 :func:`is_halted` 取消落在停牌日的挂单。

设计原则：

- 数据源：AKShare ``stock_tfp_em(date=YYYYMMDD)``（东财每日停复牌一览）。

  历史上曾用 ``stock_zh_a_stop_em``，但该接口在 akshare>=1.18 的签名变成
  ``stock_zh_a_stop_em()``（无 date 参数）且语义改成了"涨停统计"，并非
  停牌列表。``stock_tfp_em`` 才是正确替代：返回字段含
  ``[代码, 名称, 停牌时间, 停牌截止时间, 停牌期限, 停牌原因, 所属市场, 预计复牌时间]``。

- 缓存路径：``data/halts/{YYYY-MM-DD}.parquet``，按交易日切片。
- 列规范：``[code, name, halt_reason, since_date, expected_resume]``。
  AKShare 字段缺失时填 ``None`` / ``NaT``。
- 失败软处理：网络 / 字段异常仅 warn，返回空 DataFrame，
  调用方按 "未停牌" 处理（宁愿误下单也别把无辜股票当停牌）。
- 空交易日也会写入空 DataFrame，用以区分「未拉取」与「拉过了，没停牌」。
- 内存层：``is_halted`` 走 LRU（最多 5000 条），减少 parquet 反序列化。
"""

from __future__ import annotations

import logging
from datetime import date
from functools import lru_cache
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HALTS_DIR = PROJECT_ROOT / "data" / "halts"

# 标准化输出列（与 §7 数据模型一致）
_OUTPUT_COLS: tuple[str, ...] = (
    "code",
    "name",
    "halt_reason",
    "since_date",
    "expected_resume",
)

# AKShare 中文字段 → 英文字段的候选映射（不同版本字段名可能微调）
_CN_EN_MAP: dict[str, str] = {
    "代码": "code",
    "股票代码": "code",
    "名称": "name",
    "股票名称": "name",
    "暂停原因": "halt_reason",
    "停牌原因": "halt_reason",
    "停牌事项说明": "halt_reason",
    "暂停日期": "since_date",
    "停牌时间": "since_date",
    "停牌起始时间": "since_date",
    "停牌开始日期": "since_date",
    "停牌截止时间": "halt_until",
    "停牌期限": "halt_duration",
    "所属市场": "market",
    "复牌时间": "expected_resume",
    "预计复牌": "expected_resume",
    "预计复牌时间": "expected_resume",
    "复牌日期": "expected_resume",
}

_LRU_MAXSIZE = 5000


def cache_path(target_date: date) -> Path:
    """返回 ``target_date`` 对应的本地 parquet 路径.

    路径形如 ``data/halts/2026-05-02.parquet``。本函数仅生成路径，
    不创建父目录（写入函数会自行 mkdir）。
    """
    return HALTS_DIR / f"{target_date.isoformat()}.parquet"


def _empty_frame() -> pd.DataFrame:
    """构造空但 schema 正确的 DataFrame，避免下游列丢失."""
    return pd.DataFrame({col: pd.Series(dtype="object") for col in _OUTPUT_COLS})


def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """把 AKShare 原始 DataFrame 规整为 ``_OUTPUT_COLS`` schema.

    - 中文列名 → 英文列名
    - 缺失列补 None
    - ``code`` 强制 str（防止 60 开头被解析成 int）
    """
    if raw is None or raw.empty:
        return _empty_frame()

    df = raw.rename(columns=_CN_EN_MAP).copy()
    for col in _OUTPUT_COLS:
        if col not in df.columns:
            df[col] = None

    df = df[list(_OUTPUT_COLS)]
    # code 必须为 6 位字符串
    df["code"] = df["code"].astype(str).str.strip().str.zfill(6)
    df["name"] = df["name"].astype(str).where(df["name"].notna(), None)
    return df.reset_index(drop=True)


def fetch_halts(target_date: date) -> pd.DataFrame:
    """从 AKShare 拉取 ``target_date`` 的停牌列表.

    数据源：``ak.stock_tfp_em(date='YYYYMMDD')``（东财每日停复牌一览）。
    旧实现用的 ``stock_zh_a_stop_em(date=...)`` 在新版 akshare 已变签名（无 date
    参数）且语义不再是停牌列表，故已替换。

    :param target_date: 目标交易日。
    :returns: ``[code, name, halt_reason, since_date, expected_resume]``；
        AKShare 失败 / 当日无停牌时返回空 DataFrame，不抛异常。
    """
    try:
        import akshare as ak

        # AKShare 接口对日期要求 YYYYMMDD 字符串
        raw = _call_akshare_halts(ak, target_date.strftime("%Y%m%d"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("AKShare 停牌列表拉取失败 (%s): %s", target_date, exc)
        return _empty_frame()

    if raw is None or (hasattr(raw, "empty") and raw.empty):
        return _empty_frame()

    try:
        return _normalize(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("停牌列表字段规整失败 (%s): %s", target_date, exc)
        return _empty_frame()


def _call_akshare_halts(ak, yyyymmdd: str):  # noqa: ANN001
    """优雅适配 akshare 多版本：优先 ``stock_tfp_em``，回退 ``stock_zh_a_stop_em``.

    akshare 历史上有两个相关接口：

    - ``stock_tfp_em(date=YYYYMMDD)``：当前可用，**正确的停复牌列表**。
    - ``stock_zh_a_stop_em``：旧名；某些老版本仍可用且需要 ``date`` 参数，
      新版变成了"涨停统计"无 ``date`` 参数。

    顺序：tfp_em → 老 stop_em (有 date 参数) → 不再尝试新 stop_em（语义错位）。
    """
    fn_tfp = getattr(ak, "stock_tfp_em", None)
    if fn_tfp is not None:
        try:
            return fn_tfp(date=yyyymmdd)
        except TypeError:  # 极老版本签名不同
            return fn_tfp(yyyymmdd)

    fn_legacy = getattr(ak, "stock_zh_a_stop_em", None)
    if fn_legacy is not None:
        try:
            return fn_legacy(date=yyyymmdd)
        except TypeError:
            # 新版无 date 参数 → 语义已变（"涨停统计"），不要误用，返回 None
            logger.info(
                "akshare stock_zh_a_stop_em 已无 date 参数（语义变涨停统计），"
                "且未找到 stock_tfp_em，跳过停牌拉取。",
            )
            return None

    return None


def _save_cache(target_date: date, df: pd.DataFrame) -> None:
    path = cache_path(target_date)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 即便是空 df 也写入，用以表达「拉取过了」
        df.to_parquet(path, index=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("写入停牌缓存失败 (%s): %s", path, exc)


def _load_from_disk(target_date: date) -> pd.DataFrame | None:
    path = cache_path(target_date)
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取停牌缓存失败 (%s): %s", path, exc)
        return None
    # 防御性：旧缓存可能缺列
    for col in _OUTPUT_COLS:
        if col not in df.columns:
            df[col] = None
    return df[list(_OUTPUT_COLS)]


def load_halts(target_date: date, refresh: bool = False) -> pd.DataFrame:
    """读取本地缓存；缓存缺失或 ``refresh=True`` 时拉取并落盘.

    :param target_date: 目标交易日。
    :param refresh: True 时强制重新拉取，覆盖本地缓存。
    :returns: 停牌 DataFrame；远程失败时返回空 DataFrame。
    """
    if not refresh:
        cached = _load_from_disk(target_date)
        if cached is not None:
            return cached

    fetched = fetch_halts(target_date)
    _save_cache(target_date, fetched)
    # 写入后清掉 LRU，避免读到上一轮的旧值
    _is_halted_cached.cache_clear()
    return fetched


@lru_cache(maxsize=_LRU_MAXSIZE)
def _is_halted_cached(code: str, iso_date: str) -> bool:
    """LRU 缓存层；key 为 ``(code, iso_date)``，避免反复读 parquet."""
    target_date = date.fromisoformat(iso_date)
    df = _load_from_disk(target_date)
    if df is None:
        logger.warning(
            "停牌缓存缺失 (%s)，is_halted 默认返回 False (graceful degradation)",
            iso_date,
        )
        return False
    if df.empty:
        return False
    return bool((df["code"].astype(str) == code).any())


def is_halted(code: str, target_date: date) -> bool:
    """O(1) 判断 ``code`` 在 ``target_date`` 是否停牌.

    缓存缺失时返回 ``False`` 并 warn —— 宁可让交易尝试发出再被
    broker 拒绝，也不要因数据缺失而误杀正常标的。
    """
    normalized = str(code).strip().zfill(6)
    return _is_halted_cached(normalized, target_date.isoformat())


def list_halted_codes(target_date: date) -> set[str]:
    """返回 ``target_date`` 全部停牌代码集合."""
    df = _load_from_disk(target_date)
    if df is None or df.empty:
        return set()
    return set(df["code"].astype(str).tolist())


def clear_cache(before: date | None = None) -> int:
    """删除本地停牌缓存.

    :param before: 仅删除日期早于 ``before`` 的缓存；None 表示全部删除。
    :returns: 实际删除的文件数量。
    """
    if not HALTS_DIR.exists():
        return 0

    removed = 0
    for path in HALTS_DIR.glob("*.parquet"):
        try:
            file_date = date.fromisoformat(path.stem)
        except ValueError:
            # 非日期命名的文件（例如 .gitkeep）跳过
            continue
        if before is None or file_date < before:
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                logger.warning("删除停牌缓存失败 (%s): %s", path, exc)

    if removed:
        _is_halted_cached.cache_clear()
    return removed


__all__ = [
    "HALTS_DIR",
    "PROJECT_ROOT",
    "cache_path",
    "clear_cache",
    "fetch_halts",
    "is_halted",
    "list_halted_codes",
    "load_halts",
]
