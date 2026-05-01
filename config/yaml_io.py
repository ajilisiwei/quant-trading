"""YAML round-trip 读写 — 保留注释 / 顺序 / 引号风格。

用 ``ruamel.yaml`` 的 round-trip 模式，避免 ``yaml.safe_dump`` 把整份 config.yaml
里的注释和缩进风格吞掉的问题。

读：
    >>> from config.yaml_io import load_round_trip, dump_round_trip
    >>> data = load_round_trip(Path("config/config.yaml"))
    >>> data["portfolio"]["watchlist"].pop(0)         # 任意 mutation
    >>> dump_round_trip(Path("config/config.yaml"), data)  # 注释保留

仅在需要写回时使用。只读路径继续用 ``yaml.safe_load`` 更轻量。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

# 单例 YAML 实例：全局共享配置，避免每次构造
_yaml = YAML(typ="rt")  # round-trip
_yaml.preserve_quotes = True
_yaml.indent(mapping=2, sequence=4, offset=2)
_yaml.width = 4096  # 不主动 wrap 长行（避免 webhook 等被换行）


def load_round_trip(path: Path) -> Any:
    """读取 YAML，保留注释与结构信息（支持后续写回）.

    返回 ``ruamel.yaml.comments.CommentedMap`` / ``CommentedSeq``，行为兼容
    ``dict`` / ``list``。文件不存在时返回空 dict。
    """
    if not path.exists():
        return _yaml.load("{}\n")
    with path.open("r", encoding="utf-8") as f:
        loaded = _yaml.load(f)
    return loaded if loaded is not None else _yaml.load("{}\n")


def dump_round_trip(path: Path, data: Any) -> None:
    """写回 YAML，保留 ``load_round_trip`` 读到的注释与结构.

    若上层传入纯 ``dict`` / ``list``（例如全新创建的配置），同样可用，
    只是没有注释可保留。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        _yaml.dump(data, f)
