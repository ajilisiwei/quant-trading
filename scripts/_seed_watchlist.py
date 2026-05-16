"""一次性 / 幂等脚本：从 ``data/recommended_watchlist.yaml`` 批量 seed watchlist.

用法::

    .venv/bin/python -m scripts._seed_watchlist
    .venv/bin/python -m scripts._seed_watchlist --yaml custom.yaml --dry-run

行为：

- 读取 YAML，对每条记录：
  - 若 code 已存在 → ``update(name, sector)``（不变更 sort_order，保留人工排序）
  - 若不存在 → ``add(code, name, sector, sort_order=index)``
- 完全幂等：重复执行只会刷新 name/sector，不会重复插入或破坏顺序。
- 退出码 0 = 成功；非 0 = YAML 缺失 / 结构错误。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

import yaml

from data.watchlist_store import (
    ConflictError,
    NotFoundError,
    WatchlistStore,
    get_default_store,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("seed_watchlist")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_YAML = PROJECT_ROOT / "data" / "recommended_watchlist.yaml"


def load_yaml(path: Path) -> list[dict[str, Any]]:
    """Read recommended watchlist YAML and return list of stock dicts.

    Expected schema:

        version: 1
        stocks:
          - code: "600519"
            name: 贵州茅台
            sector: 白酒
    """
    if not path.exists():
        raise FileNotFoundError(f"YAML not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"YAML root must be mapping, got {type(raw).__name__}")
    stocks = raw.get("stocks") or []
    if not isinstance(stocks, list):
        raise ValueError("YAML 'stocks' must be a list")
    out: list[dict[str, Any]] = []
    for i, item in enumerate(stocks):
        if not isinstance(item, dict):
            logger.warning("skip item #%d (not a mapping): %r", i, item)
            continue
        code = str(item.get("code", "")).strip()
        if not code:
            logger.warning("skip item #%d (missing code)", i)
            continue
        out.append(
            {
                "code": code,
                "name": str(item.get("name", "")).strip(),
                "sector": str(item.get("sector", "")).strip(),
            }
        )
    return out


def seed(
    store: WatchlistStore,
    stocks: list[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Idempotently seed/update watchlist. Returns counts dict."""
    added = 0
    updated = 0
    skipped = 0
    for i, item in enumerate(stocks):
        code = item["code"]
        name = item["name"]
        sector = item["sector"]
        existing = store.get(code)
        if existing is None:
            if dry_run:
                logger.info("[dry-run] would ADD %s %s [%s]", code, name, sector)
            else:
                try:
                    store.add(
                        code=code,
                        name=name,
                        sector=sector,
                        sort_order=i,
                    )
                except ConflictError:
                    # 并发场景下兜底
                    skipped += 1
                    continue
            added += 1
        else:
            # 已存在 → 仅在 name 或 sector 变化时 update
            need_update = (
                (name and existing.get("name") != name)
                or (sector and existing.get("sector") != sector)
            )
            if not need_update:
                skipped += 1
                continue
            if dry_run:
                logger.info(
                    "[dry-run] would UPDATE %s name=%r->%r sector=%r->%r",
                    code, existing.get("name"), name,
                    existing.get("sector"), sector,
                )
            else:
                try:
                    store.update(code, name=name, sector=sector)
                except NotFoundError:
                    skipped += 1
                    continue
            updated += 1
    return {"added": added, "updated": updated, "skipped": skipped}


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--yaml",
        type=Path,
        default=DEFAULT_YAML,
        help=f"path to recommended watchlist YAML (default: {DEFAULT_YAML})",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="不写库，只打印将要做的变更",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        stocks = load_yaml(args.yaml)
    except (FileNotFoundError, ValueError) as exc:
        logger.error("load yaml failed: %s", exc)
        return 2
    logger.info("loaded %d stocks from %s", len(stocks), args.yaml)
    store = get_default_store()
    result = seed(store, stocks, dry_run=args.dry_run)
    logger.info(
        "seed done: added=%d updated=%d skipped=%d (total in db=%d)",
        result["added"], result["updated"], result["skipped"], store.count(),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
