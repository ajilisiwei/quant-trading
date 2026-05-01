"""从 ``config/config.yaml`` 加载 broker 配置.

期望结构::

    broker:
      paper:
        db_path: "data/paper_account.db"   # 相对项目根
        initial_cash: 1000000
        commission: 0.00025
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import yaml

from broker.paper import (
    DEFAULT_COMMISSION,
    DEFAULT_INITIAL_CASH,
    PaperBroker,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "paper_account.db"


@dataclass(frozen=True)
class PaperBrokerConfig:
    db_path: Path
    initial_cash: float
    commission: float


def _resolve_path(raw: object) -> Path:
    if not raw:
        return DEFAULT_DB_PATH
    p = Path(str(raw))
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p


def load_paper_broker_config(
    config_path: Path | None = None,
) -> PaperBrokerConfig:
    """读取 YAML 中的 ``broker.paper`` 字段，缺失时回退到默认值."""
    path = config_path if config_path is not None else DEFAULT_CONFIG_PATH

    db_path = DEFAULT_DB_PATH
    initial_cash = DEFAULT_INITIAL_CASH
    commission = DEFAULT_COMMISSION

    if not path.exists():
        logger.warning("broker 配置文件不存在 (%s)，使用默认值", path)
        return PaperBrokerConfig(db_path, initial_cash, commission)

    try:
        with path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("读取 broker 配置失败 (%s): %s", path, exc)
        return PaperBrokerConfig(db_path, initial_cash, commission)

    if not isinstance(raw, dict):
        return PaperBrokerConfig(db_path, initial_cash, commission)
    paper_cfg = (raw.get("broker") or {}).get("paper")
    if not isinstance(paper_cfg, dict):
        return PaperBrokerConfig(db_path, initial_cash, commission)

    db_path = _resolve_path(paper_cfg.get("db_path"))
    try:
        ic = float(paper_cfg.get("initial_cash", initial_cash))
        if ic >= 0:
            initial_cash = ic
    except (TypeError, ValueError):
        pass
    try:
        cm = float(paper_cfg.get("commission", commission))
        if 0 <= cm <= 1:
            commission = cm
    except (TypeError, ValueError):
        pass

    return PaperBrokerConfig(db_path, initial_cash, commission)


def open_paper_broker(config_path: Path | None = None) -> PaperBroker:
    """快捷构造：根据配置打开（必要时初始化）一个 :class:`PaperBroker`."""
    cfg = load_paper_broker_config(config_path)
    return PaperBroker(
        db_path=cfg.db_path,
        initial_cash=cfg.initial_cash,
        commission=cfg.commission,
    )


__all__ = [
    "PaperBrokerConfig",
    "load_paper_broker_config",
    "open_paper_broker",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_DB_PATH",
]
