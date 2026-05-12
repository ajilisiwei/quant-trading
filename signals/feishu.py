"""飞书 Bot 信号推送.

使用飞书群机器人 Webhook（``https://open.feishu.cn/open-apis/bot/v2/hook/xxx``）
发送策略信号、每日简报和回测报告。

设计要点：

- Webhook URL 严禁硬编码，统一通过环境变量 ``QT_FEISHU_WEBHOOK`` 注入；
- 也允许 ``config/config.yaml`` 中 ``feishu.webhook_url`` 兜底，
  但环境变量优先级更高；
- 调用失败仅打 ``warning`` 日志，不抛异常，避免影响主交易流程；
- 未配置 Webhook 时所有发送函数返回 ``False``，方便单测和本地调试。
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
import yaml

from utils.clock import now as clock_now, now_iso

logger = logging.getLogger(__name__)

# 项目根目录：本文件位于 <root>/signals/feishu.py
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.yaml"

# 环境变量名（与 config.settings 的 QT_ 前缀保持一致）
ENV_FEISHU_WEBHOOK = "QT_FEISHU_WEBHOOK"
# 沙盒开关：``QT_FEISHU_SANDBOX=1`` 时所有 _post_card 不打 HTTP，只写入内存 ring buffer
# + 日志，便于回放 / 测试 不打扰真实订阅者
ENV_FEISHU_SANDBOX = "QT_FEISHU_SANDBOX"

# HTTP 请求超时（秒）
HTTP_TIMEOUT = 10

# 沙盒 ring buffer 容量
_SANDBOX_BUFFER_SIZE = 200

# 信号类型 → (emoji, 卡片配色)
_SIGNAL_THEME: dict[str, tuple[str, str]] = {
    "BUY": ("🟢", "green"),
    "SELL": ("🔴", "red"),
    "HOLD": ("⚪", "grey"),
}

# 形如 ${VAR} 的占位符匹配
_PLACEHOLDER_RE = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")


# ---------------------------------------------------------------------- #
# Webhook 解析
# ---------------------------------------------------------------------- #
def _resolve_env_placeholder(raw: str) -> str:
    """将形如 ``${QT_FEISHU_WEBHOOK}`` 的占位符替换为环境变量真实值."""

    def repl(match: re.Match[str]) -> str:
        return os.environ.get(match.group(1), "")

    return _PLACEHOLDER_RE.sub(repl, raw)


def _load_webhook_from_yaml(config_path: Path | None = None) -> str:
    """从 YAML 配置文件读取 ``feishu.webhook_url`` 字段."""
    # 默认值在调用时解析，便于测试通过 monkeypatch 覆盖 ``DEFAULT_CONFIG_PATH``
    if config_path is None:
        config_path = DEFAULT_CONFIG_PATH
    if not config_path.exists():
        return ""
    try:
        with config_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("读取飞书配置失败 (%s): %s", config_path, exc)
        return ""

    feishu_cfg = raw.get("feishu") if isinstance(raw, dict) else None
    if not isinstance(feishu_cfg, dict):
        return ""
    url = feishu_cfg.get("webhook_url") or ""
    return _resolve_env_placeholder(str(url)).strip()


def get_webhook_url() -> str:
    """获取飞书 Webhook URL.

    解析优先级：

    1. 环境变量 ``QT_FEISHU_WEBHOOK``
    2. ``config/config.yaml`` 中 ``feishu.webhook_url``（支持 ``${VAR}`` 占位符）

    :returns: Webhook URL；都未配置时返回空串。
    """
    env_url = os.environ.get(ENV_FEISHU_WEBHOOK, "").strip()
    if env_url:
        return env_url
    return _load_webhook_from_yaml()


# ---------------------------------------------------------------------- #
# 卡片构造工具
# ---------------------------------------------------------------------- #
def _now_str() -> str:
    return clock_now().strftime("%Y-%m-%d %H:%M:%S")


def _build_card(
    title: str,
    template_color: str,
    body_md: str,
    note: str | None = None,
) -> dict[str, Any]:
    """构造飞书 interactive card 消息体.

    :param title: 卡片标题（含 emoji）。
    :param template_color: 飞书卡片主题色，如 ``green/red/grey/blue``。
    :param body_md: 卡片正文（lark_md 富文本）。
    :param note: 底部备注（小字）。
    """
    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": body_md}},
    ]
    if note:
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "note",
                "elements": [{"tag": "plain_text", "content": note}],
            }
        )

    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": template_color,
            },
            "elements": elements,
        },
    }


def is_sandbox() -> bool:
    """飞书沙盒模式：``QT_FEISHU_SANDBOX=1/true/yes`` 时为 True."""
    raw = os.environ.get(ENV_FEISHU_SANDBOX, "").strip().lower()
    return raw in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------- #
# Sandbox ring buffer —— 替代 HTTP 推送，方便回放 UI 预览推送内容
# ---------------------------------------------------------------------- #
_SANDBOX_BUFFER: "deque[dict[str, Any]]" = deque(maxlen=_SANDBOX_BUFFER_SIZE)
_SANDBOX_LOCK = threading.Lock()


def sandbox_record(payload: dict[str, Any]) -> None:
    """记录一条飞书 payload 到沙盒环形缓冲（内部用，外部一般通过 ``_post_card`` 自动写）."""
    title = ""
    template = ""
    body_md = ""
    try:
        card = payload.get("card") or {}
        header = card.get("header") or {}
        title = (header.get("title") or {}).get("content", "")
        template = header.get("template", "")
        for el in card.get("elements") or []:
            if el.get("tag") == "div":
                body_md = (el.get("text") or {}).get("content", "")
                break
    except Exception:  # noqa: BLE001
        pass
    with _SANDBOX_LOCK:
        _SANDBOX_BUFFER.append(
            {
                "ts": now_iso(),
                "title": title,
                "template": template,
                "body_md": body_md,
                "raw": payload,
            }
        )


def sandbox_messages(limit: int = 50) -> list[dict[str, Any]]:
    """返回最近 ``limit`` 条沙盒中拦截下来的飞书消息（按时间倒序）."""
    with _SANDBOX_LOCK:
        items = list(_SANDBOX_BUFFER)
    items.reverse()
    return items[: max(1, min(limit, _SANDBOX_BUFFER_SIZE))]


def sandbox_clear() -> int:
    """清空沙盒缓冲，返回清掉条数."""
    with _SANDBOX_LOCK:
        n = len(_SANDBOX_BUFFER)
        _SANDBOX_BUFFER.clear()
    return n


def _post_card(payload: dict[str, Any]) -> bool:
    """向飞书 Webhook POST 一条卡片消息.

    沙盒模式（``QT_FEISHU_SANDBOX=1``）下：不打 HTTP，写入 ring buffer + 日志，返回 True.

    :returns: 飞书返回 ``code=0`` 视为成功，其余情况返回 ``False``。
    """
    if is_sandbox():
        sandbox_record(payload)
        title = (payload.get("card") or {}).get("header", {}).get("title", {}).get(
            "content", "(no title)"
        )
        logger.info("[飞书沙盒] 拦截推送: %s", title)
        return True

    url = get_webhook_url()
    if not url:
        logger.warning(
            "未配置飞书 Webhook（环境变量 %s 或 config.yaml feishu.webhook_url）",
            ENV_FEISHU_WEBHOOK,
        )
        return False

    try:
        response = requests.post(url, json=payload, timeout=HTTP_TIMEOUT)
    except requests.RequestException as exc:
        logger.warning("飞书 Webhook 请求失败: %s", exc)
        return False

    if response.status_code != 200:
        logger.warning(
            "飞书 Webhook 返回非 200: status=%d body=%s",
            response.status_code,
            response.text[:200],
        )
        return False

    try:
        body = response.json()
    except ValueError:
        logger.warning("飞书 Webhook 返回非 JSON: %s", response.text[:200])
        return False

    code = body.get("code", body.get("StatusCode", -1))
    if code != 0:
        logger.warning("飞书 Webhook 业务错误: %s", body)
        return False

    return True


# ---------------------------------------------------------------------- #
# 对外 API
# ---------------------------------------------------------------------- #
def send_feishu_signal(
    signal_type: str,
    stock_code: str,
    stock_name: str,
    price: float,
    reason: str,
    strategy: str = "",
    stop_loss: float | None = None,
    take_profit: float | None = None,
) -> bool:
    """发送单条交易信号到飞书群.

    :param signal_type: ``"BUY"`` / ``"SELL"`` / ``"HOLD"``，大小写不敏感。
    :param stock_code: 股票代码，例如 ``"600519"``。
    :param stock_name: 股票名称，例如 ``"贵州茅台"``。
    :param price: 当前价格。
    :param reason: 触发该信号的人类可读原因。
    :param strategy: 策略名称（可选），会显示在卡片底部。
    :param stop_loss: 建议止损价（可选，BUY 信号时由 ATR 自动算出）。
    :param take_profit: 建议止盈价（可选）。
    :returns: 推送是否成功。
    """
    sig = signal_type.upper()
    emoji, color = _SIGNAL_THEME.get(sig, ("⚪", "grey"))

    title = f"{emoji} {sig} 信号 - {stock_name}"
    lines = [
        f"**股票**: {stock_name} ({stock_code})",
        f"**价格**: {price:.2f}",
    ]
    if stop_loss is not None or take_profit is not None:
        sl_txt = f"{float(stop_loss):.2f}" if stop_loss is not None else "—"
        tp_txt = f"{float(take_profit):.2f}" if take_profit is not None else "—"
        # 计算风险收益比（仅 BUY 方向有意义）
        rr_txt = ""
        if (
            sig == "BUY"
            and stop_loss is not None
            and take_profit is not None
            and price > 0
            and float(stop_loss) < price < float(take_profit)
        ):
            risk = price - float(stop_loss)
            reward = float(take_profit) - price
            if risk > 0:
                rr_txt = f" · R:R {reward / risk:.2f}"
        lines.append(f"**止损/止盈**: {sl_txt} / {tp_txt}{rr_txt}")
    lines.append(f"**原因**: {reason}")
    body = "\n".join(lines)

    note_parts = [_now_str()]
    if strategy:
        note_parts.insert(0, f"策略: {strategy}")
    note = " · ".join(note_parts)

    return _post_card(_build_card(title, color, body, note))


def send_daily_summary(
    date: str,
    stats: dict[str, Any],
    signals_today: list[dict[str, Any]] | None = None,
) -> bool:
    """发送每日收盘简报到飞书群.

    :param date: 日期字符串，例如 ``"2026-05-01"``。
    :param stats: 摘要字段，建议包含：

        - ``net_value``: 当前账户净值（float）
        - ``daily_pnl``: 当日盈亏金额（float）
        - ``daily_pnl_pct``: 当日盈亏百分比（float）
        - ``positions``: 持仓数量（int）
        - ``positions_detail``: 持仓明细列表，元素可为 dict 或字符串

    :param signals_today: 当日信号列表，每项形如
        ``{"type": "BUY", "code": "600519", "name": "贵州茅台", "price": 1700.0}``。
    :returns: 推送是否成功。
    """
    signals_today = signals_today or []

    net_value = stats.get("net_value")
    daily_pnl = stats.get("daily_pnl")
    daily_pnl_pct = stats.get("daily_pnl_pct")
    positions = stats.get("positions", 0)
    positions_detail = stats.get("positions_detail") or []

    lines: list[str] = []
    if net_value is not None:
        lines.append(f"**账户净值**: {float(net_value):.2f}")
    if daily_pnl is not None:
        sign = "+" if float(daily_pnl) >= 0 else ""
        pnl_pct_str = (
            f" ({sign}{float(daily_pnl_pct):.2f}%)"
            if daily_pnl_pct is not None
            else ""
        )
        lines.append(f"**当日盈亏**: {sign}{float(daily_pnl):.2f}{pnl_pct_str}")
    lines.append(f"**当前持仓**: {positions} 只 / 今日信号 {len(signals_today)} 条")

    if positions_detail:
        lines.append("\n**持仓明细**:")
        for pos in positions_detail:
            if isinstance(pos, dict):
                code = pos.get("code", "")
                name = pos.get("name", "")
                qty = pos.get("qty", "")
                cost = pos.get("cost")
                # 调用方可能传入完整描述串（含 "股 @ 成本"）也可能只是数字。
                # 如果 qty 已包含 "股" 或 "成本" 字样 → 视为已格式化，原样输出。
                qty_str = str(qty)
                pre_formatted = "股" in qty_str or "成本" in qty_str
                if pre_formatted:
                    lines.append(f"- {name}({code}) {qty_str}")
                else:
                    cost_str = (
                        f" 成本 {float(cost):.2f}" if cost is not None else ""
                    )
                    lines.append(f"- {name}({code}) {qty_str} 股{cost_str}")
            else:
                lines.append(f"- {pos}")

    if signals_today:
        lines.append("\n**今日信号**:")
        for sig in signals_today:
            stype = str(sig.get("type", "")).upper()
            emoji, _ = _SIGNAL_THEME.get(stype, ("⚪", "grey"))
            price = sig.get("price")
            try:
                price_str = f" @ {float(price):.2f}" if price is not None else ""
            except (TypeError, ValueError):
                price_str = ""

            # 涨跌幅（如有）
            chg = sig.get("change_pct")
            try:
                chg_str = (
                    f" {('+' if float(chg) >= 0 else '')}{float(chg):.2f}%"
                    if chg is not None else ""
                )
            except (TypeError, ValueError):
                chg_str = ""

            # 策略名 + id（id 作为 fallback / 调试用）
            strat_name = sig.get("strategy_name") or sig.get("strategy") or ""
            strat_id = sig.get("strategy") or ""
            strat_label = (
                f"{strat_name} ({strat_id})"
                if strat_name and strat_id and strat_name != strat_id
                else strat_name or strat_id
            )

            reason = (sig.get("reason") or "").strip()

            # 主行：emoji 类型 名称(代码) @ 价 ±涨跌
            lines.append(
                f"- {emoji} **{stype}** {sig.get('name', '')}({sig.get('code', '')})"
                f"{price_str}{chg_str}"
            )
            # 副行：策略 + 触发原因（缩进区分主从）
            if strat_label and reason:
                lines.append(f"  ↳ 策略 `{strat_label}` · {reason}")
            elif strat_label:
                lines.append(f"  ↳ 策略 `{strat_label}`")
            elif reason:
                lines.append(f"  ↳ {reason}")

            # 止损 / 止盈（如风控带出）
            sl = sig.get("stop_loss")
            tp = sig.get("take_profit")
            extras: list[str] = []
            try:
                if sl is not None:
                    extras.append(f"止损 {float(sl):.2f}")
                if tp is not None:
                    extras.append(f"止盈 {float(tp):.2f}")
            except (TypeError, ValueError):
                pass
            if extras:
                lines.append(f"  ↳ {' · '.join(extras)}")

    title = f"📊 每日简报 {date}"
    color = "blue"
    if daily_pnl is not None:
        color = "green" if float(daily_pnl) >= 0 else "red"

    return _post_card(_build_card(title, color, "\n".join(lines), _now_str()))


def send_multi_account_summary(
    date: str,
    accounts: list[dict[str, Any]],
) -> bool:
    """多账户每日简报（Sprint 18 替代 daily_report.py 的伪持仓推送）.

    :param date: 标题日期 ``YYYY-MM-DD``。
    :param accounts: 账户摘要列表，每项形如::

            {
                "id": 5, "name": "[AI] 600506 统一股份", "strategy_id": "dsl_2",
                "net_value": 100123.45, "cash": 95000.0,
                "daily_pnl": 123.45, "daily_pnl_pct": 0.12,
                "cumulative_pnl_pct": 1.23,
                "positions": [
                    {"code":"600506","name":"统一股份","qty":100,
                     "cost":18.05,"last_price":18.25,"pnl_pct":1.11},
                ],
            }

    卡片颜色由所有账户的合计 PnL 决定（红=正/绿=负，A 股语义）；
    每个账户一段，含净值 / 现金 / 当日 / 累计 / 持仓明细。
    """
    if not accounts:
        return send_daily_summary(
            date=date,
            stats={"positions": 0, "positions_detail": [], "daily_pnl": None},
            signals_today=[],
        )

    total_net = sum(float(a.get("net_value") or 0) for a in accounts)
    # NOTE: 历史上这里存在 ``total_init`` 死代码，公式错误（`net - pct/100 * net`
    # 是 *减去单点收益*，而正确的反推应是 ``net / (1 + pct/100)``）。模板从未
    # 使用该值，已删除避免误导后续维护者。如需合计初始本金，请改用
    # ``sum(nv / (1 + pnl_pct/100) for ...)``。
    total_pnl_today = sum(float(a.get("daily_pnl") or 0) for a in accounts)
    total_pnl_today_pct = (
        (total_pnl_today / (total_net - total_pnl_today)) * 100.0
        if (total_net - total_pnl_today) else 0.0
    )
    total_positions = sum(len(a.get("positions") or []) for a in accounts)

    lines: list[str] = []
    sign_today = "+" if total_pnl_today >= 0 else ""
    lines.append(f"**合计净值**: ¥{total_net:,.2f}")
    lines.append(
        f"**今日合计盈亏**: {sign_today}¥{total_pnl_today:,.2f} "
        f"({sign_today}{total_pnl_today_pct:.2f}%)"
    )
    lines.append(f"**活跃账户**: {len(accounts)} 个 / 总持仓 {total_positions} 只")

    for a in accounts:
        nv = float(a.get("net_value") or 0)
        cash = float(a.get("cash") or 0)
        pnl_d = float(a.get("daily_pnl") or 0)
        pnl_d_pct = float(a.get("daily_pnl_pct") or 0)
        pnl_c_pct = float(a.get("cumulative_pnl_pct") or 0)
        sid = a.get("strategy_id") or ""
        sd = "+" if pnl_d >= 0 else ""
        sc = "+" if pnl_c_pct >= 0 else ""
        positions = a.get("positions") or []

        head_strat = f" `{sid}`" if sid else ""
        lines.append(
            f"\n**#{a.get('id', '?')} {a.get('name', '')}**{head_strat}"
        )
        lines.append(
            f"  净值 ¥{nv:,.2f}  现金 ¥{cash:,.2f}  当日 {sd}¥{pnl_d:,.2f} "
            f"({sd}{pnl_d_pct:.2f}%)  累计 {sc}{pnl_c_pct:.2f}%"
        )

        if positions:
            for p in positions:
                code = p.get("code", "")
                name = p.get("name", "")
                qty = p.get("qty", 0)
                cost = float(p.get("cost") or 0)
                last_price = float(p.get("last_price") or cost)
                pos_pnl_pct = float(p.get("pnl_pct") or 0)
                sp = "+" if pos_pnl_pct >= 0 else ""
                lines.append(
                    f"  · {name}({code}) {qty} 股 @ {cost:.2f} → {last_price:.2f} "
                    f"({sp}{pos_pnl_pct:.2f}%)"
                )
        else:
            lines.append("  · 暂无持仓（全现金）")

    title = f"📊 账户每日简报 {date}"
    color = "blue"
    if total_pnl_today > 0:
        color = "red"   # A 股语义：盈利 = 红
    elif total_pnl_today < 0:
        color = "green"
    return _post_card(_build_card(title, color, "\n".join(lines), _now_str()))


def send_backtest_report(
    report_data: dict[str, Any],
    trades: list[dict[str, Any]],
    strategy_name: str,
    stock_code: str,
) -> bool:
    """发送回测报告到飞书群.

    :param report_data: 绩效字段，键名建议与
        :class:`backtest.metrics.PerformanceReport` 对齐：

        - ``total_return_pct``
        - ``annual_return_pct``
        - ``max_drawdown_pct``
        - ``sharpe_ratio``
        - ``win_rate``
        - ``total_trades``

    :param trades: 交易明细列表，每项形如
        ``{"date": "2026-04-30", "side": "BUY", "price": 12.5, "size": 100}``。
        最多展示前 10 条以避免卡片过长。
    :param strategy_name: 策略名称。
    :param stock_code: 标的代码。
    :returns: 推送是否成功。
    """
    total_return = float(report_data.get("total_return_pct", 0.0))
    annual_return = float(report_data.get("annual_return_pct", 0.0))
    max_dd = float(report_data.get("max_drawdown_pct", 0.0))
    sharpe = float(report_data.get("sharpe_ratio", 0.0))
    win_rate = float(report_data.get("win_rate", 0.0))
    total_trades = int(report_data.get("total_trades", 0))

    lines = [
        f"**策略**: {strategy_name}",
        f"**标的**: {stock_code}",
        "",
        f"**总收益率**: {total_return:.2f}%",
        f"**年化收益**: {annual_return:.2f}%",
        f"**最大回撤**: {max_dd:.2f}%",
        f"**夏普比率**: {sharpe:.2f}",
        f"**胜率**: {win_rate:.2f}%",
        f"**交易次数**: {total_trades}",
    ]

    if trades:
        max_show = 10
        lines.append("")
        lines.append(f"**交易明细** (展示前 {min(len(trades), max_show)} 条):")
        for trade in trades[:max_show]:
            side = str(trade.get("side", "")).upper()
            emoji, _ = _SIGNAL_THEME.get(side, ("⚪", "grey"))
            lines.append(
                f"- {trade.get('date', '')} {emoji} {side} "
                f"@ {float(trade.get('price', 0)):.2f} × {trade.get('size', '')}"
            )
        if len(trades) > max_show:
            lines.append(f"- ... 共 {len(trades)} 条")

    title = f"📈 回测报告 - {strategy_name}"
    color = "green" if total_return >= 0 else "red"

    return _post_card(_build_card(title, color, "\n".join(lines), _now_str()))


__all__ = [
    "ENV_FEISHU_WEBHOOK",
    "ENV_FEISHU_SANDBOX",
    "get_webhook_url",
    "is_sandbox",
    "sandbox_record",
    "sandbox_messages",
    "sandbox_clear",
    "send_feishu_signal",
    "send_daily_summary",
    "send_multi_account_summary",
    "send_backtest_report",
]
