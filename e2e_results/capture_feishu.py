"""捕获所有飞书推送的实际 payload —— 不真实发送，仅落地 JSON 供 review."""
import json as jsonm
import os
import sys
from datetime import date as ddate, datetime
from pathlib import Path
from unittest.mock import patch

# 确保能 import 项目模块
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

ROOT = Path(__file__).parent / "feishu_payloads"
ROOT.mkdir(exist_ok=True)

CAPTURED: list[dict] = []


def fake_post(url, json=None, timeout=None, **kwargs):
    """假装发送 -- 把 payload 落地到一个有序文件."""
    idx = len(CAPTURED)
    CAPTURED.append(
        {
            "idx": idx,
            "url": url,
            "payload": json,
            "ts": datetime.now().isoformat(),
        }
    )
    msg_type = (json or {}).get("msg_type", "unknown")
    fname = f"{idx:03d}_{msg_type}.json"
    (ROOT / fname).write_text(
        jsonm.dumps({"url": url, "payload": json}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    class FakeResp:
        status_code = 200
        text = '{"code":0,"msg":"success"}'

        def json(self):
            return {"code": 0, "msg": "success"}

    return FakeResp()


# Force webhook to be set so _post_card doesn't early-return
os.environ["QT_FEISHU_WEBHOOK"] = "https://open.feishu.cn/open-apis/bot/v2/hook/test-fake"


with patch("signals.feishu.requests.post", side_effect=fake_post):
    # === 1. 单条 BUY 信号（含止损止盈） ===
    from signals.feishu import send_feishu_signal

    send_feishu_signal(
        signal_type="BUY",
        stock_code="600519",
        stock_name="贵州茅台",
        price=1384.79,
        reason="MACD 金叉 + 跌破布林带下轨",
        strategy="MeanReversion",
        stop_loss=1350.00,
        take_profit=1450.00,
    )

    # === 2. 单条 SELL 信号 ===
    send_feishu_signal(
        signal_type="SELL",
        stock_code="000001",
        stock_name="平安银行",
        price=11.50,
        reason="MA5 跌破 MA20 死叉",
        strategy="SmaCross",
    )

    # === 2b. 单条 HOLD 信号（无 strategy） ===
    send_feishu_signal(
        signal_type="HOLD",
        stock_code="002594",
        stock_name="比亚迪",
        price=102.98,
        reason="震荡区间，等待突破",
    )

    # === 3. 每日简报 (含信号 + 持仓 + 盈亏) ===
    from signals.feishu import send_daily_summary

    send_daily_summary(
        date="2025-04-30",
        stats={
            "net_value": 105_320.45,
            "daily_pnl": 432.10,
            "daily_pnl_pct": 0.41,
            "positions": 3,
            "positions_detail": [
                {
                    "code": "600519",
                    "name": "贵州茅台",
                    "qty": "100 股 @ 成本 1380.00 → 现 1384.79",
                    "cost": 1380.00,
                },
                {
                    "code": "002594",
                    "name": "比亚迪",
                    "qty": "200 股 @ 成本 100.50 → 现 102.98",
                    "cost": 100.50,
                },
                {
                    "code": "000001",
                    "name": "平安银行",
                    "qty": "1000 股 @ 成本 11.20 → 现 11.50",
                    "cost": 11.20,
                },
            ],
        },
        signals_today=[
            {"type": "BUY", "code": "600519", "name": "贵州茅台", "price": 1384.79},
            {
                "type": "BLOCKED-BUY",
                "code": "002594",
                "name": "比亚迪",
                "price": 102.98,
                "reason": "position_limit",
            },
        ],
    )

    # === 3b. 每日简报（亏损 → 红色） ===
    send_daily_summary(
        date="2025-05-01",
        stats={
            "net_value": 98_500.00,
            "daily_pnl": -1250.50,
            "daily_pnl_pct": -1.25,
            "positions": 2,
            "positions_detail": [
                {"code": "600519", "name": "贵州茅台", "qty": "100", "cost": 1400.00},
            ],
        },
        signals_today=[],
    )

    # === 4. 回测报告 ===
    from signals.feishu import send_backtest_report

    send_backtest_report(
        report_data={
            "total_return_pct": 12.34,
            "annual_return_pct": 8.21,
            "max_drawdown_pct": 4.56,
            "sharpe_ratio": 1.45,
            "win_rate": 58.3,
            "total_trades": 24,
        },
        trades=[
            {"date": "2025-01-15", "side": "BUY", "price": 100.50, "size": 100},
            {"date": "2025-02-20", "side": "SELL", "price": 105.30, "size": 100},
            {"date": "2025-03-10", "side": "BUY", "price": 98.20, "size": 100},
        ],
        strategy_name="SmaCross 双均线",
        stock_code="600519",
    )

    # === 4b. 回测报告（亏损 + 大量 trades 触发截断） ===
    send_backtest_report(
        report_data={
            "total_return_pct": -5.67,
            "annual_return_pct": -3.21,
            "max_drawdown_pct": 12.34,
            "sharpe_ratio": -0.42,
            "win_rate": 35.0,
            "total_trades": 15,
        },
        trades=[
            {
                "date": f"2025-0{(i % 9) + 1}-15",
                "side": "BUY" if i % 2 == 0 else "SELL",
                "price": 100.0 + i,
                "size": 100,
            }
            for i in range(15)
        ],
        strategy_name="MeanReversion",
        stock_code="000001",
    )

    # === 5. 周报 / 月报 / 年报 ===
    try:
        from scripts.period_report import (
            AccountPeriodSummary,
            PeriodResult,
            push_to_feishu,
            render_markdown,
        )

        result = PeriodResult(
            period="week",
            period_label="2025-W18",
            start_date=ddate(2025, 4, 28),
            end_date=ddate(2025, 5, 4),
            accounts_summary={
                1: AccountPeriodSummary(
                    account_id=1,
                    name="保守-银行",
                    strategy_id="sma_cross",
                    start_value=100_000,
                    end_value=102_500,
                    total_return_pct=2.5,
                    max_drawdown_pct=1.2,
                    sharpe_ratio=1.4,
                    total_trades=5,
                    win_rate=60.0,
                    realized_pnl=2_500,
                ),
                2: AccountPeriodSummary(
                    account_id=2,
                    name="激进-成长",
                    strategy_id="momentum",
                    start_value=100_000,
                    end_value=98_700,
                    total_return_pct=-1.3,
                    max_drawdown_pct=3.4,
                    sharpe_ratio=-0.5,
                    total_trades=8,
                    win_rate=37.5,
                    realized_pnl=-1_300,
                ),
            },
            benchmark_summary=AccountPeriodSummary(
                account_id=4,
                name="HS300",
                strategy_id="benchmark_hs300",
                start_value=100_000,
                end_value=100_700,
                total_return_pct=0.7,
                max_drawdown_pct=0.5,
                sharpe_ratio=0.9,
                total_trades=0,
                win_rate=0,
                realized_pnl=700,
            ),
            risk_events={"position_limit": 1, "blacklist": 0},
            top_winning_trades=[
                {
                    "date": "2025-04-30",
                    "account_id": 1,
                    "account_name": "保守-银行",
                    "code": "600519",
                    "name": "贵州茅台",
                    "side": "SELL",
                    "qty": 100,
                    "sell_price": 1399.79,
                    "realized_pnl": 1500.0,
                }
            ],
            top_losing_trades=[
                {
                    "date": "2025-05-02",
                    "account_id": 2,
                    "account_name": "激进-成长",
                    "code": "002594",
                    "name": "比亚迪",
                    "side": "SELL",
                    "qty": 100,
                    "sell_price": 95.0,
                    "realized_pnl": -800.0,
                }
            ],
            md_path=Path("/tmp/test_week.md"),
            json_path=Path("/tmp/test_week.json"),
            push_success=False,
        )
        md = render_markdown(result)
        push_to_feishu(result, md)

        # 月报
        result_month = PeriodResult(
            period="month",
            period_label="2025-04",
            start_date=ddate(2025, 4, 1),
            end_date=ddate(2025, 4, 30),
            accounts_summary=result.accounts_summary,
            benchmark_summary=result.benchmark_summary,
            risk_events=result.risk_events,
            top_winning_trades=result.top_winning_trades,
            top_losing_trades=result.top_losing_trades,
            md_path=Path("/tmp/test_month.md"),
            json_path=Path("/tmp/test_month.json"),
            push_success=False,
        )
        push_to_feishu(result_month, render_markdown(result_month))

        # 年报
        result_year = PeriodResult(
            period="year",
            period_label="2024",
            start_date=ddate(2024, 1, 1),
            end_date=ddate(2024, 12, 31),
            accounts_summary=result.accounts_summary,
            benchmark_summary=result.benchmark_summary,
            risk_events={"position_limit": 12, "blacklist": 3},
            top_winning_trades=result.top_winning_trades,
            top_losing_trades=result.top_losing_trades,
            md_path=Path("/tmp/test_year.md"),
            json_path=Path("/tmp/test_year.json"),
            push_success=False,
        )
        push_to_feishu(result_year, render_markdown(result_year))
    except Exception as exc:
        print(f"period_report 推送失败: {exc!r}", file=sys.stderr)
        import traceback

        traceback.print_exc()


# 保存索引
(Path(__file__).parent / "feishu_payloads_index.json").write_text(
    jsonm.dumps(CAPTURED, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

print(f"\n=== 飞书 payload 捕获完成 ===")
print(f"共 {len(CAPTURED)} 条 payload，落到 e2e_results/feishu_payloads/")
for c in CAPTURED:
    payload = c["payload"] or {}
    title = (
        (payload.get("card", {}).get("header", {}).get("title", {}) or {}).get(
            "content", "?"
        )
    )
    color = payload.get("card", {}).get("header", {}).get("template", "?")
    print(
        f"  [{c['idx']:03d}] msg_type={payload.get('msg_type')} "
        f"color={color:>6} · {title}"
    )
