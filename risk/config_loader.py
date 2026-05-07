"""从 ``config/config.yaml`` 加载风控规则.

期望的 YAML 结构::

    risk:
      max_position_pct: 0.3
      daily_loss_limit_pct: -3.0
      max_sector_pct: 0.4              # 单行业最大集中度（可选）
      blacklist:
        - code: "688999"
          reason: "ST 风险"
        - code: "300999"
      sectors:                         # 代码 → 行业 映射（可选）
        '600519': "食品饮料"
        '000001': "银行"

行业映射也会自动从 ``portfolio.watchlist[*].sector`` 兜底读取，
便于把行业归类与 watchlist 维护放在一起。

字段缺失时使用默认值（不限制）。读取失败仅打日志，不抛异常，避免阻塞主流程。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from risk.types import BlacklistEntry, RiskRules

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"


def _coerce_float(value: Any, default: float | None) -> float | None:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_blacklist(raw: Any) -> tuple[BlacklistEntry, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[BlacklistEntry] = []
    for item in raw:
        if isinstance(item, str):
            out.append(BlacklistEntry(code=item, reason=""))
            continue
        if isinstance(item, dict) and item.get("code"):
            out.append(
                BlacklistEntry(
                    code=str(item["code"]),
                    reason=str(item.get("reason", "")),
                )
            )
    return tuple(out)


def _parse_sectors(raw: Any) -> dict[str, str]:
    """解析 ``risk.sectors`` 块为 ``{code: sector}`` 字典."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for code, sector in raw.items():
        if code is None or sector is None:
            continue
        sector_str = str(sector).strip()
        if sector_str:
            out[str(code)] = sector_str
    return out


def _sectors_from_watchlist(watchlist_raw: Any) -> dict[str, str]:
    """从 ``portfolio.watchlist[*].sector`` 兜底提取行业映射."""
    if not isinstance(watchlist_raw, list):
        return {}
    out: dict[str, str] = {}
    for item in watchlist_raw:
        if not isinstance(item, dict):
            continue
        code = item.get("code")
        sector = item.get("sector")
        if code is None or sector is None:
            continue
        sector_str = str(sector).strip()
        if sector_str:
            out[str(code)] = sector_str
    return out


def load_risk_rules(config_path: Path | None = None) -> RiskRules:
    """从 YAML 配置加载 :class:`RiskRules`.

    :param config_path: YAML 路径；为 ``None`` 时使用 ``DEFAULT_CONFIG_PATH``。
    :returns: 解析后的规则；任何缺失/异常都会回退到默认值（不限制）。
    """
    path = config_path if config_path is not None else DEFAULT_CONFIG_PATH

    if not path.exists():
        logger.warning("风控配置文件不存在 (%s)，使用默认（不限制）", path)
        return RiskRules()

    try:
        with path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("读取风控配置失败 (%s): %s", path, exc)
        return RiskRules()

    if not isinstance(raw, dict):
        return RiskRules()

    risk_cfg = raw.get("risk") if isinstance(raw.get("risk"), dict) else {}

    max_pos = _coerce_float(risk_cfg.get("max_position_pct"), 1.0)
    if max_pos is None or max_pos < 0:
        max_pos = 1.0
    if max_pos > 1.0:
        max_pos = 1.0

    max_sector = _coerce_float(risk_cfg.get("max_sector_pct"), 1.0)
    if max_sector is None or max_sector < 0:
        max_sector = 1.0
    if max_sector > 1.0:
        max_sector = 1.0

    daily_loss = _coerce_float(risk_cfg.get("daily_loss_limit_pct"), None)

    max_daily_trades_raw = risk_cfg.get("max_daily_trades")
    max_daily_trades: int | None
    if max_daily_trades_raw is None:
        max_daily_trades = None
    else:
        try:
            value = int(max_daily_trades_raw)
            max_daily_trades = value if value > 0 else None
        except (TypeError, ValueError):
            max_daily_trades = None

    blacklist = _parse_blacklist(risk_cfg.get("blacklist"))

    # 行业映射优先级（从低到高）：
    #   1. config.yaml 的 portfolio.watchlist[*].sector（用于历史 seed）
    #   2. SQLite watchlist 表里的 sector 列（运行时主源）
    #   3. config.yaml 的 risk.sectors（手动覆盖）
    sectors = _sectors_from_watchlist(
        (raw.get("portfolio") or {}).get("watchlist")
        if isinstance(raw.get("portfolio"), dict)
        else None
    )
    try:
        from data.watchlist_store import get_default_store

        sectors.update(get_default_store().sectors_map())
    except Exception as exc:  # noqa: BLE001
        # DB 缺失 / 损坏不应阻断风控加载
        logger.debug("watchlist DB sectors 读取失败（忽略）: %s", exc)
    sectors.update(_parse_sectors(risk_cfg.get("sectors")))

    block_st = bool(risk_cfg.get("block_st_stocks", False))

    rules = RiskRules(
        max_position_pct=max_pos,
        daily_loss_limit_pct=daily_loss,
        blacklist=blacklist,
        max_sector_pct=max_sector,
        sectors=sectors,
        max_daily_trades=max_daily_trades,
        block_st_stocks=block_st,
    )
    logger.info(
        "风控规则已加载 | max_position_pct=%.2f daily_loss_limit_pct=%s "
        "blacklist=%d max_sector_pct=%.2f sectors=%d max_daily_trades=%s "
        "block_st=%s",
        rules.max_position_pct,
        rules.daily_loss_limit_pct,
        len(rules.blacklist),
        rules.max_sector_pct,
        len(rules.sectors),
        rules.max_daily_trades,
        rules.block_st_stocks,
    )
    return rules


__all__ = ["load_risk_rules", "DEFAULT_CONFIG_PATH"]
