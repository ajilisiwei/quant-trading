"""项目配置.

支持三种来源的配置加载（优先级从高到低）：
1. 显式构造的 Settings 实例
2. 环境变量（前缀 ``QT_``）
3. YAML 配置文件
4. 代码内默认值
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# 项目根目录：此文件位于 <root>/config/settings.py，向上 2 级
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 环境变量前缀
ENV_PREFIX = "QT_"


@dataclass
class Settings:
    """项目运行期配置.

    所有路径相关字段统一使用 :class:`pathlib.Path`。
    """

    # 数据存储根目录（按子目录划分：daily/、minute/ 等）
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")

    # AKShare HTTP 请求超时，单位秒
    akshare_timeout: int = 30

    # AKShare 接口失败时最大重试次数
    akshare_max_retries: int = 3

    # 重试退避基数，单位秒（指数退避：base * 2^attempt）
    akshare_retry_backoff: float = 1.0

    # HTTP 代理地址，例如 "http://127.0.0.1:7890"；None 表示不使用代理
    proxy: str | None = None

    # 默认并发下载 worker 数
    max_workers: int = 5

    # 日志级别
    log_level: str = "INFO"

    def ensure_dirs(self) -> None:
        """确保必要的目录存在."""
        (self.data_dir / "daily").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "stock_list").mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # 加载入口
    # ------------------------------------------------------------------ #
    @classmethod
    def from_env(cls, base: Settings | None = None) -> Settings:
        """从环境变量加载配置.

        :param base: 基础配置（未被环境变量覆盖的字段保留其值）。
        :returns: 合并后的新 :class:`Settings` 实例。
        """
        merged: dict[str, Any] = _settings_to_dict(base or cls())
        for f in fields(cls):
            env_key = f"{ENV_PREFIX}{f.name.upper()}"
            raw = os.environ.get(env_key)
            if raw is None:
                continue
            merged[f.name] = _coerce(raw, f.type)
        return cls(**merged)

    @classmethod
    def from_yaml(cls, path: Path | str, base: Settings | None = None) -> Settings:
        """从 YAML 文件加载配置.

        :param path: YAML 文件路径。
        :param base: 基础配置（YAML 中未声明的字段保留其值）。
        :returns: 合并后的新 :class:`Settings` 实例。
        """
        yaml_path = Path(path)
        if not yaml_path.exists():
            raise FileNotFoundError(f"配置文件不存在: {yaml_path}")

        with yaml_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}

        if not isinstance(raw, dict):
            raise ValueError(f"配置文件根节点必须是字典: {yaml_path}")

        merged: dict[str, Any] = _settings_to_dict(base or cls())
        valid_keys = {f.name for f in fields(cls)}
        # 已知"被其他模块独立解析"的顶层键，这里不报警（避免 spam）：
        # - feishu/backtest/markets/portfolio/broker/risk 各自有专门的 loader
        siblings = {"feishu", "backtest", "markets", "portfolio", "broker", "risk"}
        for k, v in raw.items():
            if k not in valid_keys:
                if k not in siblings:
                    logger.warning("忽略未知配置项: %s", k)
                continue
            merged[k] = _coerce(v, _field_type(cls, k))
        return cls(**merged)


# ---------------------------------------------------------------------- #
# 内部工具
# ---------------------------------------------------------------------- #
def _settings_to_dict(s: Settings) -> dict[str, Any]:
    """将 dataclass 转为 dict（不做深拷贝，路径类型保留）."""
    return {f.name: getattr(s, f.name) for f in fields(s)}


def _field_type(cls: type, name: str) -> Any:
    return next(f.type for f in fields(cls) if f.name == name)


def _coerce(value: Any, target_type: Any) -> Any:
    """将原始值（环境变量字符串 / YAML 标量）转换为目标类型.

    仅支持本配置使用到的几种类型，不追求通用。
    """
    type_str = str(target_type)

    # 已经是目标类型，直接返回
    if isinstance(value, Path):
        return value

    if "Path" in type_str:
        return Path(str(value)).expanduser().resolve()

    if "int" in type_str and "Optional" not in type_str:
        return int(value)

    if "float" in type_str:
        return float(value)

    if "bool" in type_str:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    # str | None
    if "None" in type_str or "Optional" in type_str:
        if value in (None, "", "null", "None"):
            return None
        return str(value)

    return value


# ---------------------------------------------------------------------- #
# 单例访问
# ---------------------------------------------------------------------- #
_cached: Settings | None = None


def get_settings(reload: bool = False) -> Settings:
    """获取全局配置单例.

    :param reload: 强制重新加载（忽略缓存）。
    :returns: 全局唯一的 :class:`Settings` 实例。
    """
    global _cached
    if _cached is not None and not reload:
        return _cached

    settings = Settings()

    # 优先级：YAML < 环境变量
    yaml_path_env = os.environ.get(f"{ENV_PREFIX}CONFIG_FILE")
    default_yaml = PROJECT_ROOT / "config" / "config.yaml"
    yaml_path = Path(yaml_path_env) if yaml_path_env else default_yaml
    if yaml_path.exists():
        try:
            settings = Settings.from_yaml(yaml_path, base=settings)
        except Exception as exc:  # pragma: no cover - 兜底日志
            logger.warning("加载 YAML 配置失败 (%s): %s", yaml_path, exc)

    settings = Settings.from_env(base=settings)
    settings.ensure_dirs()

    _cached = settings
    return _cached
