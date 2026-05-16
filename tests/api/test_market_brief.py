"""tests/api/test_market_brief.py — Sprint 18 Phase B M2 集成测试.

覆盖：

- ``TestAggregator``：``build_market_snapshot`` mock 全部 fetcher 时返回完整
  snapshot；单源失败时 ``sources_status`` 标 error
- ``TestAPI``：5 个 endpoint（today / recent / {date} / {date}/report /
  regenerate）+ 404 边界
- ``TestSlim``：``MarketBriefSnapshot.slim()`` 删除 raw 数据但保留 KPI

mock 策略：``monkeypatch.setattr`` 替换 fetcher / akshare 调用；fixture
``isolated_market_brief_dir`` 把落盘路径重定向到 ``tmp_path``。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from analytics import market_brief as mb
from analytics.market_brief_schema import (
    MarketBreadth,
    MarketBriefSnapshot,
    NorthFlowView,
    SentimentLabel,
    ZTPoolView,
    ZTStock,
)
from data.fund_flow_fetcher import (
    IndividualFlowDay,
    NorthFlowDay,
    SectorFlowDay,
)
from data.lhb_fetcher import LHBDay
from data.zt_pool_fetcher import ZTPoolDay


pytestmark = pytest.mark.integration


# ====================================================================== #
# Fixtures
# ====================================================================== #
@pytest.fixture
def isolated_market_brief_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """把 MARKET_BRIEF_DIR 重定向到 tmp_path，避免污染生产路径."""
    target = tmp_path / "market_brief"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mb, "MARKET_BRIEF_DIR", target)
    return target


@pytest.fixture
def stub_zt_pool(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """打桩 zt_pool 4 个 fetcher + 缓存 loader → 返回 1 只涨停 + 1 只跌停."""
    state: dict[str, Any] = {"calls": []}

    def _fake_zt(d: Any) -> ZTPoolDay:
        state["calls"].append(("zt", d))
        return ZTPoolDay(
            date=str(d), kind="zt",
            items=[{
                "代码": "600506", "名称": "测试股A", "涨跌幅": 10.0,
                "最新价": 12.34, "封板资金": 1.5e8,
                "首次封板时间": "09:30:00", "最后封板时间": "09:35:00",
                "炸板次数": 0, "连板数": 2, "所属行业": "半导体",
            }],
        )

    def _fake_dt(d: Any) -> ZTPoolDay:
        return ZTPoolDay(
            date=str(d), kind="dt",
            items=[{
                "代码": "300999", "名称": "测试股B", "涨跌幅": -10.0,
                "最新价": 8.88, "连续跌停": 1, "所属行业": "教育",
            }],
        )

    def _fake_zb(d: Any) -> ZTPoolDay:
        return ZTPoolDay(date=str(d), kind="zb", items=[])

    def _fake_strong(d: Any) -> ZTPoolDay:
        return ZTPoolDay(date=str(d), kind="strong", items=[])

    monkeypatch.setattr(mb, "fetch_zt_pool", _fake_zt)
    monkeypatch.setattr(mb, "fetch_dt_pool", _fake_dt)
    monkeypatch.setattr(mb, "fetch_zb_pool", _fake_zb)
    monkeypatch.setattr(mb, "fetch_strong_pool", _fake_strong)
    # 永远 cache miss → 走 fetch
    monkeypatch.setattr(mb, "load_zt_pool_day", lambda d: {})
    return state


@pytest.fixture
def stub_lhb(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"calls": []}

    def _fake_fetch(
        d: Any, *, enrich_top_n: int = 0, **_: Any,
    ) -> LHBDay:
        state["calls"].append((d, enrich_top_n))
        return LHBDay(
            date=str(d),
            items=[{
                "代码": "600519", "名称": "贵州茅台", "涨跌幅": 3.5,
                "龙虎榜净买额": 5e8, "上榜原因": "日涨幅偏离值达 7%",
                "famous_seat": {"alias": "章盟主", "type": "游资", "risk": "high"},
            }],
            famous_seat_count=1,
        )

    monkeypatch.setattr(mb, "fetch_lhb_day", _fake_fetch)
    monkeypatch.setattr(mb, "load_lhb_day", lambda d: LHBDay(date=str(d), items=[]))
    return state


@pytest.fixture
def stub_fund_flow(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {}

    def _fake_north(d: Any) -> NorthFlowDay:
        return NorthFlowDay(
            date=str(d),
            today_net_inflow_yi=35.2,
            sh_net_inflow_yi=20.0,
            sz_net_inflow_yi=15.2,
            last_5d_net_inflow_yi=120.0,
            trend="持续加仓",
        )

    def _fake_individual(d: Any, indicator: str = "今日") -> IndividualFlowDay:
        return IndividualFlowDay(
            date=str(d),
            items=[
                {"代码": "600519", "名称": "贵州茅台", "今日涨跌幅": 3.5,
                 "最新价": 1800.0, "今日主力净流入-净额": 1.2e8,
                 "今日主力净流入-净占比": 5.5},
                {"代码": "002594", "名称": "比亚迪", "今日涨跌幅": -1.2,
                 "最新价": 220.0, "今日主力净流入-净额": -8e7,
                 "今日主力净流入-净占比": -3.2},
            ],
        )

    def _fake_sector(d: Any, sector_type: str = "行业资金流") -> SectorFlowDay:
        return SectorFlowDay(
            date=str(d),
            items=[
                {"名称": "半导体", "今日主力净流入-净额": 8e8, "今日涨跌幅": 3.8},
                {"名称": "煤炭", "今日主力净流入-净额": -5e8, "今日涨跌幅": -2.1},
            ],
        )

    monkeypatch.setattr(mb, "fetch_north_flow_today", _fake_north)
    monkeypatch.setattr(mb, "fetch_individual_flow", _fake_individual)
    monkeypatch.setattr(mb, "fetch_sector_flow", _fake_sector)
    # 永远 cache miss → 走 fetch
    monkeypatch.setattr(mb, "_load_individual_flow_cached", lambda d: None)
    monkeypatch.setattr(mb, "_load_sector_flow_cached", lambda d, t: None)
    monkeypatch.setattr(mb, "_load_north_flow_cached", lambda d: None)
    return state


@pytest.fixture
def stub_akshare_realtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """打桩 akshare 实时调用：indices / 行业 / 概念 / 财联社头条."""
    import akshare as ak

    def _fake_indices(*args: Any, **kwargs: Any) -> pd.DataFrame:
        return pd.DataFrame([
            {"代码": "000001", "名称": "上证指数", "最新价": 3245.12,
             "涨跌幅": 0.85, "成交额": 4.2e11, "量比": 1.18},
            {"代码": "399001", "名称": "深证成指", "最新价": 10421.5,
             "涨跌幅": 1.02, "成交额": 5.1e11, "量比": 1.21},
            {"代码": "399006", "名称": "创业板指", "最新价": 2143.8,
             "涨跌幅": 1.35, "成交额": 1.8e11, "量比": 1.32},
        ])

    def _fake_industry() -> pd.DataFrame:
        return pd.DataFrame([
            {"板块名称": "半导体", "涨跌幅": 3.8, "领涨股票": "中芯国际",
             "领涨股票-涨跌幅": 5.2, "上涨家数": 35, "下跌家数": 5},
            {"板块名称": "煤炭", "涨跌幅": -2.1, "领涨股票": "中煤能源",
             "领涨股票-涨跌幅": -0.5, "上涨家数": 5, "下跌家数": 30},
        ])

    def _fake_concept() -> pd.DataFrame:
        return pd.DataFrame([
            {"板块名称": "数字经济", "涨跌幅": 2.5, "领涨股票": "东方财富",
             "领涨股票-涨跌幅": 4.1, "上涨家数": 28, "下跌家数": 2},
            {"板块名称": "AI 大模型", "涨跌幅": 1.9, "领涨股票": "科大讯飞",
             "领涨股票-涨跌幅": 3.5, "上涨家数": 30, "下跌家数": 3},
        ])

    monkeypatch.setattr(ak, "stock_zh_index_spot_em", _fake_indices, raising=False)
    monkeypatch.setattr(ak, "stock_board_industry_name_em", _fake_industry, raising=False)
    monkeypatch.setattr(ak, "stock_board_concept_name_em", _fake_concept, raising=False)

    # 财联社头条
    from data import news_fetcher
    monkeypatch.setattr(
        news_fetcher,
        "fetch_macro_news",
        lambda category="policy", days=7: {
            "category": category,
            "items": [
                {"title": "央行降准 0.25 个百分点", "publish_at": "2026-05-02 09:00:00",
                 "summary": "释放长期资金约 5000 亿元", "source": "财联社",
                 "url": "https://example.com/1"},
                {"title": "证监会发布新规", "publish_at": "2026-05-02 10:00:00",
                 "summary": "支持科技创新企业上市", "source": "财联社",
                 "url": "https://example.com/2"},
            ],
        },
    )


# ====================================================================== #
# TestAggregator
# ====================================================================== #
class TestAggregator:
    def test_build_full_snapshot(
        self,
        stub_zt_pool: dict[str, Any],
        stub_lhb: dict[str, Any],
        stub_fund_flow: dict[str, Any],
        stub_akshare_realtime: None,
    ) -> None:
        """所有 fetcher 都 mock 时，snapshot 应该包含完整 KPI."""
        snap = mb.build_market_snapshot(date(2026, 5, 2), enrich_top_n=0)

        assert isinstance(snap, MarketBriefSnapshot)
        assert snap.date == date(2026, 5, 2)
        # 涨跌停
        assert snap.zt_pool.total == 1
        assert snap.zt_pool.items[0].code == "600506"
        assert snap.zt_pool.items[0].name == "测试股A"
        assert snap.zt_pool.items[0].industry == "半导体"
        assert snap.zt_pool.items[0].seal_amount_yi == pytest.approx(1.5)
        # 连板梯队顺序：4板+ → 1板
        assert [it.level for it in snap.zt_pool.ladder] == ["4板+", "3板", "2板", "1板"]
        # 行业分布
        assert snap.zt_pool.industry_distribution[0].industry == "半导体"
        # 跌停
        assert len(snap.dt_pool) == 1
        assert snap.dt_pool[0].code == "300999"
        # 龙虎榜
        assert snap.lhb.total == 1
        assert snap.lhb.famous_seat_count == 1
        assert snap.lhb.top_net_buy[0].code == "600519"
        assert snap.lhb.top_net_buy[0].net_buy_yi == pytest.approx(5.0)
        assert snap.lhb.famous_seat_active[0].famous_seat is not None
        assert snap.lhb.famous_seat_active[0].famous_seat.alias == "章盟主"
        # 北向
        assert snap.north_flow.today_net_inflow_yi == pytest.approx(35.2)
        assert snap.north_flow.trend == "持续加仓"
        # 主力 Top（按净流入降序：茅台 > 比亚迪）
        assert len(snap.main_money_flow_top) == 2
        assert snap.main_money_flow_top[0].code == "600519"
        assert snap.main_money_flow_top[0].main_net_inflow_yi == pytest.approx(1.2)
        # Bottom（升序：比亚迪流出最多在前）
        assert len(snap.main_money_flow_bottom) == 2
        assert snap.main_money_flow_bottom[0].code == "002594"
        # 板块资金流
        assert len(snap.sector_money_flow_top) >= 2
        # 行业 / 概念
        assert snap.industry_top_gain[0].name == "半导体"
        assert snap.industry_top_loss[0].name == "煤炭"
        assert snap.concept_top_gain[0].name == "数字经济"
        # 大盘指数
        assert len(snap.indices) == 3
        assert snap.indices[0].code == "000001"
        assert snap.indices[0].close == pytest.approx(3245.12)
        # 市场宽度
        assert snap.market_breadth.zt_count == 1
        assert snap.market_breadth.dt_count == 1
        assert snap.market_breadth.advance == 35 + 5  # 半导体 + 煤炭 上涨家数
        # 头条
        assert len(snap.headline_news) == 2
        assert snap.headline_news[0].title == "央行降准 0.25 个百分点"
        # M4 字段留空（LLM 在 post_pipeline 填）
        assert snap.ai_summary_md == ""
        # M5：watchlist / holding 在 conftest 隔离了 store → 默认为空
        assert isinstance(snap.watchlist_observation, list)
        assert isinstance(snap.holding_observation, list)
        # sources_status：每个源都有 entry，全部 ok
        assert snap.sources_status["zt_pool"] in ("ok", "cached")
        assert snap.sources_status["lhb"] in ("ok", "cached")
        assert snap.sources_status["north_flow"] in ("ok", "cached")
        assert snap.sources_status["indices"] == "ok"

    def test_zt_fetch_failure_marks_sources_status(
        self,
        stub_lhb: dict[str, Any],
        stub_fund_flow: dict[str, Any],
        stub_akshare_realtime: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """zt fetcher 抛异常 → sources_status['zt_pool'] 含 error；其它源仍正常."""
        def _boom(*a: Any, **kw: Any) -> ZTPoolDay:
            raise RuntimeError("akshare 限流")

        monkeypatch.setattr(mb, "fetch_zt_pool", _boom)
        monkeypatch.setattr(mb, "fetch_dt_pool", lambda d: ZTPoolDay(date=str(d), kind="dt"))
        monkeypatch.setattr(mb, "fetch_zb_pool", lambda d: ZTPoolDay(date=str(d), kind="zb"))
        monkeypatch.setattr(mb, "fetch_strong_pool", lambda d: ZTPoolDay(date=str(d), kind="strong"))
        monkeypatch.setattr(mb, "load_zt_pool_day", lambda d: {})

        snap = mb.build_market_snapshot(date(2026, 5, 2))
        assert "error" in snap.sources_status["zt_pool"]
        # 其它源不受影响
        assert snap.lhb.total == 1
        assert snap.north_flow.today_net_inflow_yi == pytest.approx(35.2)
        assert snap.indices  # 大盘正常返回

    def test_save_and_load_round_trip(
        self,
        isolated_market_brief_dir: Path,
        stub_zt_pool: dict[str, Any],
        stub_lhb: dict[str, Any],
        stub_fund_flow: dict[str, Any],
        stub_akshare_realtime: None,
    ) -> None:
        snap = mb.build_market_snapshot(date(2026, 5, 2))
        path = mb.save_snapshot(snap)
        assert path.exists()
        assert path.parent == isolated_market_brief_dir

        loaded = mb.load_snapshot(date(2026, 5, 2))
        assert loaded is not None
        assert loaded.date == snap.date
        assert loaded.zt_pool.total == snap.zt_pool.total
        assert loaded.lhb.famous_seat_count == 1

    def test_load_snapshot_missing_returns_none(
        self, isolated_market_brief_dir: Path,
    ) -> None:
        assert mb.load_snapshot(date(2099, 1, 1)) is None

    def test_list_recent_returns_sorted(
        self, isolated_market_brief_dir: Path,
    ) -> None:
        # 写 3 份 fixture
        for d in (date(2026, 5, 1), date(2026, 5, 2), date(2026, 5, 3)):
            snap = MarketBriefSnapshot(
                date=d, captured_at=datetime.now(),
                market_breadth=MarketBreadth(zt_count=10),
            )
            mb.save_snapshot(snap)
        out = mb.list_recent_snapshots(days=2)
        assert [s.date for s in out] == [date(2026, 5, 2), date(2026, 5, 3)]


# ====================================================================== #
# TestSlim
# ====================================================================== #
class TestSlim:
    def test_slim_keeps_kpi_drops_raw(self) -> None:
        snap = MarketBriefSnapshot(
            date=date(2026, 5, 2),
            captured_at=datetime.now(),
            market_breadth=MarketBreadth(zt_count=42, dt_count=8, advance=3000),
            zt_pool=ZTPoolView(
                total=42,
                items=[ZTStock(code="600506", name="测试")],
            ),
            north_flow=NorthFlowView(today_net_inflow_yi=12.3),
            sentiment=SentimentLabel(score=68, label="进攻", rationale="多头"),
            ai_summary_md="# 详细分析\n...",
        )
        slim = snap.slim()
        # 删 raw
        assert slim.zt_pool.items == []
        assert slim.ai_summary_md == ""
        assert slim.headline_news == []
        # 保留 KPI
        assert slim.zt_pool.total == 42
        assert slim.market_breadth.zt_count == 42
        assert slim.north_flow.today_net_inflow_yi == pytest.approx(12.3)
        assert slim.sentiment.score == 68


# ====================================================================== #
# TestAPI
# ====================================================================== #
@pytest.fixture
def isolated_api_market_brief_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """同时 patch analytics.market_brief 和 api.routers.market_brief 的 MARKET_BRIEF_DIR."""
    target = tmp_path / "market_brief"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mb, "MARKET_BRIEF_DIR", target)
    return target


def _write_fixture_snapshot(
    target_dir: Path, d: date, *, ai_md: str = "", zt_count: int = 5,
) -> Path:
    snap = MarketBriefSnapshot(
        date=d, captured_at=datetime.now(),
        market_breadth=MarketBreadth(zt_count=zt_count),
        ai_summary_md=ai_md,
    )
    path = target_dir / f"{d.isoformat()}.json"
    path.write_text(snap.model_dump_json(indent=2), encoding="utf-8")
    return path


class TestAPI:
    def test_get_today_cached(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        """today 命中缓存：直接读 JSON，不调聚合."""
        today = date.today()
        _write_fixture_snapshot(isolated_api_market_brief_dir, today, zt_count=42)

        resp = client.get("/api/market-brief/today", headers=auth_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["data"]["market_breadth"]["zt_count"] == 42

    def test_get_today_miss_triggers_build(
        self,
        client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """today 不命中 → 实时 build。打桩 build 函数避免真调 akshare."""
        called: dict[str, Any] = {"hit": False}

        def _fake_build(target_date: Any, **kwargs: Any) -> MarketBriefSnapshot:
            called["hit"] = True
            return MarketBriefSnapshot(
                date=date.today(),
                captured_at=datetime.now(),
                market_breadth=MarketBreadth(zt_count=99),
            )

        from api.routers import market_brief as api_mod
        monkeypatch.setattr(api_mod.mb, "build_market_snapshot", _fake_build)

        resp = client.get("/api/market-brief/today", headers=auth_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert called["hit"] is True
        assert body["data"]["market_breadth"]["zt_count"] == 99
        # 落盘后下次再访问应该走缓存
        next_resp = client.get("/api/market-brief/today", headers=auth_headers)
        assert next_resp.status_code == 200

    def test_get_by_date_ok(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        d = date(2026, 4, 30)
        _write_fixture_snapshot(isolated_api_market_brief_dir, d, zt_count=21)
        resp = client.get(f"/api/market-brief/{d.isoformat()}", headers=auth_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["date"] == "2026-04-30"
        assert body["data"]["market_breadth"]["zt_count"] == 21

    def test_get_by_date_404(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.get("/api/market-brief/2030-01-01", headers=auth_headers)
        assert resp.status_code == 404
        body = resp.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "NOT_FOUND"

    def test_get_by_date_bad_format(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.get("/api/market-brief/2026_05_02", headers=auth_headers)
        assert resp.status_code == 400
        body = resp.json()
        assert body["error"]["code"] == "BAD_REQUEST"

    def test_get_recent(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        for d, n in (
            (date(2026, 4, 28), 10),
            (date(2026, 4, 29), 12),
            (date(2026, 4, 30), 15),
        ):
            _write_fixture_snapshot(isolated_api_market_brief_dir, d, zt_count=n)
        resp = client.get("/api/market-brief/recent?days=2", headers=auth_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["count"] == 2
        # 升序：最近 2 个 = 4-29 / 4-30
        dates = [it["date"] for it in body["data"]["items"]]
        assert dates == ["2026-04-29", "2026-04-30"]
        # slim 应该删 items
        assert body["data"]["items"][0]["zt_pool"]["items"] == []
        # KPI 保留
        assert body["data"]["items"][1]["market_breadth"]["zt_count"] == 15

    def test_get_recent_default_days(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.get("/api/market-brief/recent", headers=auth_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["days"] == 7
        assert body["data"]["count"] == 0

    def test_get_report_markdown(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        d = date(2026, 4, 30)
        md = "## 一句话定调\n分化加剧的诱多反弹"
        _write_fixture_snapshot(isolated_api_market_brief_dir, d, ai_md=md)
        resp = client.get(
            f"/api/market-brief/{d.isoformat()}/report", headers=auth_headers,
        )
        assert resp.status_code == 200
        assert "text/markdown" in resp.headers["content-type"]
        assert resp.text == md

    def test_get_report_404(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.get(
            "/api/market-brief/2030-01-01/report", headers=auth_headers,
        )
        assert resp.status_code == 404

    def test_get_today_report_ok(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        """``/today/report`` 命中今日 fixture → 200 + markdown."""
        today = date.today()
        md = "## 今日定调\n小幅震荡，关注半导体方向"
        _write_fixture_snapshot(isolated_api_market_brief_dir, today, ai_md=md)
        resp = client.get(
            "/api/market-brief/today/report", headers=auth_headers,
        )
        assert resp.status_code == 200
        assert "text/markdown" in resp.headers["content-type"]
        assert resp.text == md

    def test_get_today_report_404_when_missing(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        """今日尚无 snapshot → 404 而非 400."""
        resp = client.get(
            "/api/market-brief/today/report", headers=auth_headers,
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    def test_regenerate(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        called: dict[str, Any] = {"force": None}

        def _fake_build(
            target_date: Any, *, enrich_top_n: int = 0, force_refresh: bool = False,
        ) -> MarketBriefSnapshot:
            called["force"] = force_refresh
            called["enrich"] = enrich_top_n
            return MarketBriefSnapshot(
                date=date(2026, 4, 30),
                captured_at=datetime.now(),
                market_breadth=MarketBreadth(zt_count=77),
            )

        from api.routers import market_brief as api_mod
        monkeypatch.setattr(api_mod.mb, "build_market_snapshot", _fake_build)

        resp = client.post(
            "/api/market-brief/regenerate?date=2026-04-30&enrich_top_n=5",
            headers=auth_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["data"]["market_breadth"]["zt_count"] == 77
        assert called["force"] is True
        assert called["enrich"] == 5
        # 落盘验证
        assert (isolated_api_market_brief_dir / "2026-04-30.json").exists()

    def test_regenerate_bad_date(
        self, client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.post(
            "/api/market-brief/regenerate?date=not-a-date", headers=auth_headers,
        )
        assert resp.status_code == 400

    def test_unauthorized(
        self, client: TestClient, isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.get("/api/market-brief/today")
        assert resp.status_code == 401

    # ------------------------------------------------------------------ #
    # 新增 · include_ai 同步生成 AI summary（Fix 1）
    # ------------------------------------------------------------------ #
    def test_get_today_with_include_ai_triggers_llm(
        self,
        client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``GET /today?include_ai=true`` 命中现有 snapshot → 调 LLM 填 ai_summary_md."""
        today = date.today()
        _write_fixture_snapshot(isolated_api_market_brief_dir, today, zt_count=10)

        from api.routers import market_brief as api_mod

        monkeypatch.setattr(
            api_mod, "_enrich_ai_summary",
            lambda snap: snap.model_copy(update={"ai_summary_md": "## 由 AI 生成"}),
        )

        resp = client.get(
            "/api/market-brief/today?include_ai=true", headers=auth_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["ai_summary_md"] == "## 由 AI 生成"

    def test_regenerate_include_ai(
        self,
        client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``POST /regenerate?include_ai=true`` 同步生成 AI 段."""
        def _fake_build(target_date: Any, **kw: Any) -> MarketBriefSnapshot:
            return MarketBriefSnapshot(
                date=date(2026, 4, 30),
                captured_at=datetime.now(),
                market_breadth=MarketBreadth(zt_count=12),
            )

        from api.routers import market_brief as api_mod

        monkeypatch.setattr(api_mod.mb, "build_market_snapshot", _fake_build)
        monkeypatch.setattr(
            api_mod, "_enrich_ai_summary",
            lambda snap: snap.model_copy(update={"ai_summary_md": "AI OK"}),
        )

        resp = client.post(
            "/api/market-brief/regenerate?date=2026-04-30&include_ai=true",
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["ai_summary_md"] == "AI OK"

    def test_post_today_ai_summary_endpoint(
        self,
        client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``POST /today/ai-summary`` 单独跑 AI 段（不重跑数据）."""
        today = date.today()
        _write_fixture_snapshot(isolated_api_market_brief_dir, today, zt_count=8)

        from api.routers import market_brief as api_mod
        monkeypatch.setattr(
            api_mod, "_enrich_ai_summary",
            lambda snap: snap.model_copy(update={"ai_summary_md": "今日 AI"}),
        )

        resp = client.post(
            "/api/market-brief/today/ai-summary", headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["ai_summary_md"] == "今日 AI"

    def test_post_dated_ai_summary_404_when_missing(
        self,
        client: TestClient, auth_headers: dict[str, str],
        isolated_api_market_brief_dir: Path,
    ) -> None:
        resp = client.post(
            "/api/market-brief/2030-01-01/ai-summary", headers=auth_headers,
        )
        assert resp.status_code == 404

    # ------------------------------------------------------------------ #
    # 新增 · BoardItem.leader_code（Fix 2）
    # ------------------------------------------------------------------ #
    def test_build_snapshot_includes_leader_code(
        self,
        stub_zt_pool: dict[str, Any],
        stub_lhb: dict[str, Any],
        stub_fund_flow: dict[str, Any],
        stub_akshare_realtime: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """行业 / 概念榜 leader_code 字段应该被反查填上."""
        # 打桩 name→code 反向 map
        from data import stock_names

        monkeypatch.setattr(
            stock_names, "get_name_map",
            lambda: {
                "688981": "中芯国际",
                "300059": "东方财富",
            },
        )
        # 同时 patch analytics 命名空间里的引用（如果有 from import）
        snap = mb.build_market_snapshot(date(2026, 5, 2), enrich_top_n=0)
        assert snap.industry_top_gain[0].name == "半导体"
        assert snap.industry_top_gain[0].leader_stock == "中芯国际"
        assert snap.industry_top_gain[0].leader_code == "688981"
        # concept_top_gain 同理
        assert snap.concept_top_gain[0].leader_code == "300059"


# ====================================================================== #
# M5 · 自选 / 持仓股 join + 风险提示
# ====================================================================== #
class TestObservationJoin:
    """_build_observation_for_codes 是纯函数 in-memory join，方便单测."""

    def test_join_marks_zt_dt_lhb_and_warnings(self) -> None:
        from data.fund_flow_fetcher import IndividualFlowDay
        from analytics.market_brief import _build_observation_for_codes
        from analytics.market_brief_schema import (
            FamousSeat, LHBStockItem, LHBView,
        )
        from data.zt_pool_fetcher import ZTPoolDay

        flow = IndividualFlowDay(
            date="2026-05-07",
            items=[
                {
                    "代码": "600519", "名称": "贵州茅台",
                    "今日涨跌幅": 9.99, "最新价": 1500.0,
                    "今日主力净流入-净额": -50_000_000.0,  # -0.5 亿（净流出）
                },
                {
                    "代码": "000999", "名称": "正常股",
                    "今日涨跌幅": 1.5, "最新价": 20.0,
                    "今日主力净流入-净额": 10_000_000.0,
                },
                {
                    "代码": "300999", "名称": "跌停股",
                    "今日涨跌幅": -10.0, "最新价": 8.0,
                    "今日主力净流入-净额": -200_000_000.0,
                },
            ],
        )
        pools = {
            "zt": ZTPoolDay(date="2026-05-07", kind="zt",
                            items=[{"代码": "600519"}]),
            "dt": ZTPoolDay(date="2026-05-07", kind="dt",
                            items=[{"代码": "300999"}]),
        }
        lhb_view = LHBView(
            top_net_buy=[
                LHBStockItem(code="600519", name="贵州茅台", net_buy_yi=2.0),
            ],
            famous_seat_active=[],
        )

        codes = [
            ("600519", "贵州茅台"),
            ("000999", "正常股"),
            ("300999", "跌停股"),
            ("888888", "未在榜单"),  # flow 里没有 → 全 None
        ]
        obs = _build_observation_for_codes(codes, flow, pools, lhb_view)

        # 排序：按涨幅降序 → 茅台 9.99 / 正常 1.5 / 跌停 -10 / 未在榜 None(末位)
        assert [o.code for o in obs] == ["600519", "000999", "300999", "888888"]

        # 茅台：涨停 + 上龙虎榜 + 主力净流出 0.5 亿 → 命中『涨停诱多』
        m = obs[0]
        assert m.is_zt is True
        assert m.is_dt is False
        assert m.on_lhb is True
        assert m.main_net_inflow_yi == pytest.approx(-0.5, abs=1e-3)
        assert any("涨停诱多" in w for w in m.risk_warnings)
        assert any("主力净流出" in w for w in m.risk_warnings)

        # 跌停股：跌停 + 大幅净流出
        d = obs[2]
        assert d.is_dt is True
        assert any("当日跌停" in w for w in d.risk_warnings)
        assert any("大幅下跌" in w for w in d.risk_warnings)

        # 正常股：无 risk_warnings
        n = obs[1]
        assert n.risk_warnings == []
        assert n.is_zt is False
        assert n.is_dt is False
        assert n.on_lhb is False

        # 不在 flow 里的股票：字段 None，但仍出现（末位）
        nf = obs[3]
        assert nf.code == "888888"
        assert nf.change_pct is None
        assert nf.last_price is None
        assert nf.main_net_inflow_yi is None

    def test_empty_codes_returns_empty(self) -> None:
        from analytics.market_brief import _build_observation_for_codes
        from analytics.market_brief_schema import LHBView

        assert _build_observation_for_codes([], None, {}, LHBView()) == []

    def test_handles_none_individual_flow(self) -> None:
        from analytics.market_brief import _build_observation_for_codes
        from analytics.market_brief_schema import LHBView

        # individual_flow=None 时不 crash，全 None 字段
        obs = _build_observation_for_codes(
            [("600519", "贵州茅台")], None, {}, LHBView(),
        )
        assert len(obs) == 1
        assert obs[0].change_pct is None
        assert obs[0].main_net_inflow_yi is None
        assert obs[0].risk_warnings == []
