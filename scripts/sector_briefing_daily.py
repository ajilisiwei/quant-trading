"""板块每日简报 cron 脚本（每工作日跑 2 次：盘后 + 次日早盘前）.

调用::

    python -m scripts.sector_briefing_daily                  # slot=auto（按当前时刻判断）
    python -m scripts.sector_briefing_daily --slot evening
    python -m scripts.sector_briefing_daily --slot morning --no-push  # 调试用

cron 示例（结合 sector_flow_snapshot 15:40 + 17:50 入库）::

    # 盘后 15:55 — 反映当日资金流向（依赖 15:40 快照入库）
    55 15 * * 1-5 cd /app && python -m scripts.sector_briefing_daily --slot evening
    # 次日早盘前 08:00 — 反映隔夜消息面 + 持续主线
    0  8  * * 2-6 cd /app && python -m scripts.sector_briefing_daily --slot morning

退出码：0 = 成功（含飞书推送或显式 --no-push）；1 = 分析失败；2 = 参数非法。
"""

from __future__ import annotations

import argparse
import logging
import sys

from utils.clock import now as clock_now

logger = logging.getLogger(__name__)


_VALID_SLOTS = {"morning", "evening", "auto"}


def _auto_slot() -> str:
    """按当前时间自动判断 slot：14:30 后 → evening；其余 → morning."""
    h = clock_now().hour
    return "evening" if h >= 14 else "morning"


def main() -> int:
    parser = argparse.ArgumentParser(description="板块每日简报")
    parser.add_argument(
        "--slot", default="auto",
        choices=sorted(_VALID_SLOTS),
        help="时段；auto = 按当前小时自动判断",
    )
    parser.add_argument(
        "--no-push", action="store_true",
        help="跳过飞书推送（调试用）",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s :: %(message)s",
    )

    slot = args.slot if args.slot != "auto" else _auto_slot()
    logger.info("生成板块简报 slot=%s push=%s", slot, not args.no_push)

    try:
        from llm.qa.sector_briefing import analyze_sector_briefing
    except Exception as exc:  # noqa: BLE001
        logger.exception("import 失败: %s", exc)
        return 1

    try:
        briefing = analyze_sector_briefing(slot=slot)
    except Exception as exc:  # noqa: BLE001
        logger.exception("analyze_sector_briefing 失败: %s", exc)
        return 1

    payload = briefing.model_dump()
    briefing_date = (payload.get("as_of") or "")[:10] or clock_now().strftime(
        "%Y-%m-%d"
    )
    payload["briefing_date"] = briefing_date
    payload["slot"] = slot

    # 落库
    try:
        from llm.session import get_session_store

        store = get_session_store()
        rid = store.save_sector_briefing(
            payload, briefing_date=briefing_date, slot=slot,
        )
        payload["id"] = rid
        logger.info(
            "落库 ok id=%d theme=%s confidence=%s",
            rid, payload.get("main_theme"), payload.get("confidence"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("save_sector_briefing 失败: %s", exc)
        return 1

    # 飞书推送
    if not args.no_push:
        try:
            from signals.feishu_sector_briefing import push_sector_briefing

            ok = push_sector_briefing(payload, briefing_id=rid)
            if ok:
                store.mark_briefing_pushed(rid)
                logger.info("飞书推送 ok")
            else:
                logger.warning("飞书推送失败（已落库，UI 仍可看到）")
        except Exception as exc:  # noqa: BLE001
            logger.exception("飞书推送异常: %s", exc)

    return 0


if __name__ == "__main__":
    sys.exit(main())
