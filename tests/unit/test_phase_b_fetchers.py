"""Sprint 18 Phase B M1 · 三件 fetcher + 席位白名单 单元测试.

每个 fetcher 至少 3 个 case：成功 / akshare 异常 / 字段缺失。
另加：席位白名单 fuzzy 匹配 / 衍生指标（连板梯队 / 炸板率 / 板块分布）/
parquet 落地与读取。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from data.fund_flow_fetcher import (
    fetch_individual_flow,
    fetch_north_flow_today,
    fetch_sector_flow,
    main_money_flow_bottom,
    main_money_flow_top,
    save_individual_flow,
    save_north_flow,
    save_sector_flow,
    sector_money_flow_top,
)
from data.lhb_fetcher import (
    LHBSeat,
    fetch_lhb_day,
    institution_net_position,
    load_seats,
    match_seat,
    reset_seats_cache,
    save_lhb_day,
    load_lhb_day,
    top_net_buy,
)
from data.zt_pool_fetcher import (
    fetch_dt_pool,
    fetch_strong_pool,
    fetch_zb_pool,
    fetch_zt_pool,
    industry_distribution,
    lianban_ladder,
    load_zt_pool_day,
    save_zt_pool_day,
    zb_rate,
)


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 涨跌停 fetcher
# ---------------------------------------------------------------------- #
class TestZTPoolFetcher:
    def _zt_df(self) -> pd.DataFrame:
        return pd.DataFrame([
            {
                "序号": 1, "代码": "600506", "名称": "统一股份",
                "涨跌幅": 10.0, "最新价": 17.79, "成交额": 1e8,
                "流通市值": 5e9, "总市值": 5e9, "换手率": 2.0,
                "封板资金": 5e7, "首次封板时间": "093000",
                "最后封板时间": "100000", "炸板次数": 0, "涨停统计": "1/1",
                "连板数": 1, "所属行业": "化工",
            },
            {
                "序号": 2, "代码": "002245", "名称": "蔚蓝锂芯",
                "涨跌幅": 10.0, "最新价": 22.26, "成交额": 5e8,
                "封板资金": 1e8, "首次封板时间": "094500",
                "最后封板时间": "094500", "炸板次数": 0, "涨停统计": "3/3",
                "连板数": 3, "所属行业": "电池",
            },
        ])

    def test_zt_pool_success(self) -> None:
        with patch("akshare.stock_zt_pool_em", return_value=self._zt_df()):
            r = fetch_zt_pool("2026-04-30")
        assert r.kind == "zt"
        assert r.date == "2026-04-30"
        assert len(r.items) == 2
        assert r.items[0]["代码"] == "600506"
        assert r.error is None

    def test_zt_pool_handles_akshare_failure(self) -> None:
        with patch(
            "akshare.stock_zt_pool_em",
            side_effect=RuntimeError("network down"),
        ):
            r = fetch_zt_pool("2026-04-30")
        assert r.error is not None
        assert "network down" in r.error
        assert r.items == []

    def test_zt_pool_handles_empty(self) -> None:
        with patch("akshare.stock_zt_pool_em", return_value=pd.DataFrame()):
            r = fetch_zt_pool("2026-04-30")
        assert r.items == []
        assert r.error is None

    def test_lianban_ladder_groups_correctly(self) -> None:
        from data.zt_pool_fetcher import ZTPoolDay

        zt = ZTPoolDay(
            date="2026-04-30", kind="zt",
            items=[
                {"代码": "A", "连板数": 1},
                {"代码": "B", "连板数": 2},
                {"代码": "C", "连板数": 3},
                {"代码": "D", "连板数": 5},
                {"代码": "E", "连板数": None},  # null → 1 板
            ],
        )
        ladder = lianban_ladder(zt)
        assert len(ladder["1板"]) == 2
        assert len(ladder["2板"]) == 1
        assert len(ladder["3板"]) == 1
        assert len(ladder["4板+"]) == 1

    def test_zb_rate(self) -> None:
        from data.zt_pool_fetcher import ZTPoolDay

        zt = ZTPoolDay(date="x", kind="zt", items=[{}, {}, {}, {}])  # 4
        zb = ZTPoolDay(date="x", kind="zb", items=[{}])               # 1
        assert zb_rate(zt, zb) == pytest.approx(0.2)
        # 全空
        assert zb_rate(
            ZTPoolDay(date="x", kind="zt"),
            ZTPoolDay(date="x", kind="zb"),
        ) is None

    def test_industry_distribution(self) -> None:
        from data.zt_pool_fetcher import ZTPoolDay

        zt = ZTPoolDay(date="x", kind="zt", items=[
            {"代码": "1", "名称": "A", "所属行业": "化工", "连板数": 2, "封板资金": 1e8},
            {"代码": "2", "名称": "B", "所属行业": "化工", "连板数": 1, "封板资金": 5e7},
            {"代码": "3", "名称": "C", "所属行业": "电池", "连板数": 3, "封板资金": 1e8},
        ])
        out = industry_distribution(zt)
        assert out[0]["industry"] == "化工"
        assert out[0]["count"] == 2
        # 龙头按连板数排序，A(2板) 在前
        assert out[0]["leaders"][0]["code"] == "1"

    def test_save_load_roundtrip(self, tmp_path: Path, monkeypatch) -> None:
        import data.zt_pool_fetcher as mod

        monkeypatch.setattr(mod, "ZT_POOL_DIR", tmp_path)
        from data.zt_pool_fetcher import ZTPoolDay

        zt = ZTPoolDay(
            date="2026-04-30", kind="zt",
            items=[{"代码": "600506", "名称": "统一股份", "连板数": 1}],
        )
        empty = ZTPoolDay(date="2026-04-30", kind="dt")
        save_zt_pool_day(zt, empty, empty, empty)

        loaded = load_zt_pool_day("2026-04-30")
        assert "zt" in loaded
        assert len(loaded["zt"].items) == 1
        assert loaded["zt"].items[0]["代码"] == "600506"


# ---------------------------------------------------------------------- #
# 龙虎榜 + 席位白名单
# ---------------------------------------------------------------------- #
class TestLHBSeatsAndFetcher:
    def test_load_seats_yaml(self, tmp_path: Path) -> None:
        yaml_path = tmp_path / "seats.yaml"
        yaml_path.write_text(
            "knowledge_money:\n"
            "  - name: '中信证券股份有限公司北京金融大街证券营业部'\n"
            "    alias: '章盟主'\n"
            "    type: '游资'\n"
            "    style: '题材龙头'\n"
            "    risk: 'mid'\n"
            "institutions:\n"
            "  - name: '机构专用'\n"
            "    alias: '机构'\n"
            "    type: '机构'\n",
            encoding="utf-8",
        )
        reset_seats_cache()
        seats = load_seats(yaml_path)
        assert len(seats) == 2

    def test_match_seat_fuzzy(self, tmp_path: Path) -> None:
        yaml_path = tmp_path / "seats.yaml"
        yaml_path.write_text(
            "knowledge_money:\n"
            "  - name: '中信证券股份有限公司北京金融大街证券营业部'\n"
            "    alias: '章盟主'\n"
            "    type: '游资'\n",
            encoding="utf-8",
        )
        reset_seats_cache()
        seats = load_seats(yaml_path)
        # 文本里只是包含席位名，不是 exact match
        text = "上榜原因：日涨幅偏离值达到 7%；买入营业部 中信证券股份有限公司北京金融大街证券营业部 净买入 1.2 亿"
        seat = match_seat(text, seats)
        assert seat is not None
        assert seat.alias == "章盟主"

    def test_match_seat_no_hit(self, tmp_path: Path) -> None:
        yaml_path = tmp_path / "seats.yaml"
        yaml_path.write_text(
            "knowledge_money:\n"
            "  - name: '某不存在的席位营业部'\n"
            "    alias: 'X'\n"
            "    type: '游资'\n",
            encoding="utf-8",
        )
        reset_seats_cache()
        seats = load_seats(yaml_path)
        assert match_seat("上榜原因 别的营业部", seats) is None

    def test_fetch_lhb_day_success_and_famous_seat_count(
        self, tmp_path: Path, monkeypatch,
    ) -> None:
        # 只放一个席位，且 mock 返回里恰好包含
        yaml_path = tmp_path / "seats.yaml"
        yaml_path.write_text(
            "knowledge_money:\n"
            "  - name: '中信北京金融大街'\n"
            "    alias: '章盟主'\n"
            "    type: '游资'\n",
            encoding="utf-8",
        )
        reset_seats_cache()
        import data.lhb_fetcher as lhb_mod

        monkeypatch.setattr(lhb_mod, "LHB_SEATS_YAML", yaml_path)

        df = pd.DataFrame([
            {
                "代码": "600506", "名称": "统一股份",
                "上榜日": "2026-04-30", "解读": "中信北京金融大街 净买 8000 万",
                "收盘价": 17.79, "涨跌幅": 9.99,
                "龙虎榜净买额": 8e7, "龙虎榜买入额": 1e8,
                "龙虎榜卖出额": 2e7, "龙虎榜成交额": 1.2e8,
                "市场总成交额": 5e9, "净买额占总成交比": 1.6,
                "成交额占总成交比": 2.4, "换手率": 5.0, "流通市值": 1e10,
                "上榜原因": "日涨幅偏离值达到 7%",
            },
            {
                "代码": "002245", "名称": "蔚蓝锂芯",
                "上榜日": "2026-04-30", "解读": "其他营业部",
                "龙虎榜净买额": -3e7,
            },
        ])
        with patch("akshare.stock_lhb_detail_em", return_value=df):
            r = fetch_lhb_day("2026-04-30")
        assert r.error is None
        assert len(r.items) == 2
        # 第一条匹配到章盟主
        assert r.items[0]["famous_seat"] is not None
        assert r.items[0]["famous_seat"]["alias"] == "章盟主"
        # 第二条无知名席位
        assert r.items[1]["famous_seat"] is None
        assert r.famous_seat_count == 1

    def test_fetch_lhb_day_handles_failure(self) -> None:
        with patch(
            "akshare.stock_lhb_detail_em",
            side_effect=RuntimeError("network"),
        ):
            r = fetch_lhb_day("2026-04-30")
        assert r.error is not None
        assert r.items == []

    def test_top_net_buy(self) -> None:
        from data.lhb_fetcher import LHBDay

        lhb = LHBDay(
            date="x",
            items=[
                {"代码": "1", "龙虎榜净买额": 3e8},
                {"代码": "2", "龙虎榜净买额": -1e8},  # 净卖出，不入榜
                {"代码": "3", "龙虎榜净买额": 1e8},
                {"代码": "4", "龙虎榜净买额": 5e8},
            ],
        )
        top = top_net_buy(lhb, n=2)
        assert [it["代码"] for it in top] == ["4", "1"]

    def test_institution_net_position(self) -> None:
        from data.lhb_fetcher import LHBDay

        lhb = LHBDay(
            date="x",
            items=[
                {"代码": "1", "龙虎榜净买额": 1e8,
                 "famous_seat": {"type": "机构", "alias": "机构 A"}},
                {"代码": "2", "龙虎榜净买额": -5e7,
                 "famous_seat": {"type": "机构", "alias": "机构 B"}},
                {"代码": "3", "龙虎榜净买额": 3e8,
                 "famous_seat": {"type": "游资", "alias": "章盟主"}},  # 不计
                {"代码": "4", "龙虎榜净买额": 2e8,
                 "famous_seat": {"type": "外资", "alias": "QFII"}},
            ],
        )
        out = institution_net_position(lhb)
        # 机构买 1e8 + 外资买 2e8 = 3e8；机构卖 5e7
        assert out["institution_net_buy"] == pytest.approx(3e8)
        assert out["institution_net_sell"] == pytest.approx(5e7)
        assert out["institution_net_total"] == pytest.approx(2.5e8)

    def test_save_load_lhb_roundtrip(self, tmp_path: Path, monkeypatch) -> None:
        import data.lhb_fetcher as mod

        monkeypatch.setattr(mod, "LHB_DIR", tmp_path)
        from data.lhb_fetcher import LHBDay

        lhb = LHBDay(
            date="2026-04-30",
            items=[{
                "代码": "600506", "名称": "统一股份",
                "龙虎榜净买额": 1e8, "涨跌幅": 9.99,
                "famous_seat": {
                    "alias": "章盟主", "type": "游资", "risk": "mid",
                },
            }],
            famous_seat_count=1,
        )
        save_lhb_day(lhb)
        loaded = load_lhb_day("2026-04-30")
        assert len(loaded.items) == 1
        assert loaded.items[0]["famous_seat"]["alias"] == "章盟主"
        assert loaded.famous_seat_count == 1


# ---------------------------------------------------------------------- #
# 资金流向
# ---------------------------------------------------------------------- #
class TestFundFlowFetcher:
    def _summary_df(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"交易日": "2026-05-07", "类型": "沪港通", "板块": "沪股通",
             "资金方向": "北向", "成交净买额": 12.5},
            {"交易日": "2026-05-07", "类型": "沪港通", "板块": "港股通(沪)",
             "资金方向": "南向", "成交净买额": -20.0},
            {"交易日": "2026-05-07", "类型": "深港通", "板块": "深股通",
             "资金方向": "北向", "成交净买额": 22.7},
        ])

    def _hist_df(self) -> pd.DataFrame:
        return pd.DataFrame({
            "日期": ["2026-05-01", "2026-05-02", "2026-05-05", "2026-05-06", "2026-05-07"],
            "当日资金流入": [10.0, -5.0, 8.0, 15.0, 35.2],
        })

    def test_north_flow_success(self) -> None:
        with patch("akshare.stock_hsgt_fund_flow_summary_em",
                   return_value=self._summary_df()):
            with patch("akshare.stock_hsgt_hist_em",
                       return_value=self._hist_df()):
                r = fetch_north_flow_today("2026-05-07")
        assert r.error is None
        assert r.sh_net_inflow_yi == pytest.approx(12.5)
        assert r.sz_net_inflow_yi == pytest.approx(22.7)
        assert r.today_net_inflow_yi == pytest.approx(35.2)
        # 5 日累计 = 10-5+8+15+35.2 = 63.2
        assert r.last_5d_net_inflow_yi == pytest.approx(63.2)
        # 4 个正天 → 持续加仓
        assert r.trend == "持续加仓"

    def test_north_flow_summary_failure(self) -> None:
        with patch(
            "akshare.stock_hsgt_fund_flow_summary_em",
            side_effect=RuntimeError("network"),
        ):
            with patch("akshare.stock_hsgt_hist_em",
                       return_value=self._hist_df()):
                r = fetch_north_flow_today("2026-05-07")
        # summary 失败但 hist 成功 → today 字段为 None，trend 仍能算
        assert r.today_net_inflow_yi is None
        assert r.error is not None
        assert "network" in r.error

    def test_north_flow_partial_data(self) -> None:
        """只有沪股通 / 没有深股通 → today = sh."""
        df = pd.DataFrame([
            {"板块": "沪股通", "资金方向": "北向", "成交净买额": 10.0},
        ])
        with patch("akshare.stock_hsgt_fund_flow_summary_em", return_value=df):
            with patch("akshare.stock_hsgt_hist_em",
                       return_value=pd.DataFrame()):
                r = fetch_north_flow_today("2026-05-07")
        assert r.today_net_inflow_yi == pytest.approx(10.0)
        assert r.sz_net_inflow_yi is None

    def test_individual_flow_success(self) -> None:
        df = pd.DataFrame([
            {"代码": "300502", "名称": "新易盛", "今日涨跌幅": 7.85,
             "今日主力净流入-净额": 2.55e9, "今日主力净流入-净占比": 8.84},
        ])
        with patch(
            "akshare.stock_individual_fund_flow_rank", return_value=df,
        ):
            r = fetch_individual_flow("2026-05-07")
        assert len(r.items) == 1
        assert r.items[0]["代码"] == "300502"

    def test_main_money_flow_top_bottom(self) -> None:
        from data.fund_flow_fetcher import IndividualFlowDay

        flow = IndividualFlowDay(date="x", items=[
            {"代码": "A", "今日主力净流入-净额": 5e8},
            {"代码": "B", "今日主力净流入-净额": -3e8},
            {"代码": "C", "今日主力净流入-净额": 1e9},
            {"代码": "D", "今日主力净流入-净额": -1e9},
            {"代码": "E", "今日主力净流入-净额": None},  # 跳过
        ])
        top = main_money_flow_top(flow, 2)
        assert [t["代码"] for t in top] == ["C", "A"]
        bot = main_money_flow_bottom(flow, 2)
        assert [t["代码"] for t in bot] == ["D", "B"]

    def test_sector_flow_success(self) -> None:
        df = pd.DataFrame([
            {"名称": "半导体", "今日主力净流入-净额": 5e9},
            {"名称": "新能源", "今日主力净流入-净额": -2e9},
        ])
        with patch("akshare.stock_sector_fund_flow_rank", return_value=df):
            r = fetch_sector_flow("2026-05-07", sector_type="行业资金流")
        top = sector_money_flow_top(r, 2)
        assert top[0]["名称"] == "半导体"
        bot = sector_money_flow_top(r, 2, ascending=True)
        assert bot[0]["名称"] == "新能源"

    def test_save_north_flow(self, tmp_path: Path, monkeypatch) -> None:
        import data.fund_flow_fetcher as mod

        monkeypatch.setattr(mod, "FUND_FLOW_DIR", tmp_path)
        from data.fund_flow_fetcher import NorthFlowDay

        nf = NorthFlowDay(
            date="2026-05-07", today_net_inflow_yi=35.2, trend="持续加仓",
        )
        path = save_north_flow(nf)
        assert path.exists()
        import json
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["today_net_inflow_yi"] == 35.2
        assert data["trend"] == "持续加仓"

    def test_save_individual_flow(self, tmp_path: Path, monkeypatch) -> None:
        import data.fund_flow_fetcher as mod

        monkeypatch.setattr(mod, "FUND_FLOW_DIR", tmp_path)
        from data.fund_flow_fetcher import IndividualFlowDay

        flow = IndividualFlowDay(
            date="2026-05-07",
            items=[{"代码": "300502", "今日涨跌幅": 7.85}],
        )
        path = save_individual_flow(flow)
        assert path.exists()
        df = pd.read_parquet(path)
        assert len(df) == 1


# ---------------------------------------------------------------------- #
# East Money → Sina 业务层 fallback (sector_flow / individual_flow)
# ---------------------------------------------------------------------- #
class TestFundFlowSinaFallback:
    """覆盖 east 网络异常时 sina 兜底路径."""

    def test_sector_flow_connection_error_falls_back_to_sina(self) -> None:
        from http.client import RemoteDisconnected

        sina_df = pd.DataFrame([
            {"label": "x", "板块": "白酒", "涨跌幅": 1.5, "总成交额": 3.21e10,
             "股票名称": "贵州茅台"},
            {"label": "y", "板块": "煤炭", "涨跌幅": -0.8, "总成交额": 1.2e10,
             "股票名称": "中国神华"},
        ])

        def _raise_east(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        # fallback 顺序为 east → ths → sina；同时 mock ths 失败让链路走到 sina
        with patch("akshare.stock_sector_fund_flow_rank", side_effect=_raise_east):
            with patch("akshare.stock_fund_flow_industry", side_effect=_raise_east):
                with patch("akshare.stock_sector_spot", return_value=sina_df) as sina_mock:
                    r = fetch_sector_flow("2026-05-07", sector_type="行业资金流")

        sina_mock.assert_called_once()
        assert "sina/stock_sector_spot" in r.source
        # 两行都被 Sina 转换并保留
        assert len(r.items) == 2
        names = {it["名称"] for it in r.items}
        assert names == {"白酒", "煤炭"}
        # Sina 没主力净流入额 → None
        assert all(it["今日主力净流入-净额"] is None for it in r.items)
        # 但有成交额(亿) 兜底
        assert any(it.get("成交额(亿)") is not None for it in r.items)

    def test_sector_flow_sina_and_ths_skipped_for_non_today_window(self) -> None:
        """Sina 和 THS 都没有 5日/10日 窗口 → fallback chain 跑完返回最后一个空标记."""
        from http.client import RemoteDisconnected

        def _raise_east(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        with patch("akshare.stock_sector_fund_flow_rank", side_effect=_raise_east):
            r = fetch_sector_flow(
                "2026-05-07", indicator="5日", sector_type="行业资金流",
            )

        assert r.items == []
        # chain 跑到最后：sina/no_window 也跳过，落到 ths/no_window
        assert "no_window" in r.source
        # 关键：不应有 stock_sector_spot 假数据
        assert "stock_sector_spot" not in r.source or "no_window" in r.source

    def test_individual_flow_all_sources_down_marks_degraded(
        self, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """东财 + 同花顺都不可达 → 标 degraded source + error，不抛."""
        from http.client import RemoteDisconnected

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        with patch("akshare.stock_individual_fund_flow_rank", side_effect=_raise):
            with patch("akshare.stock_fund_flow_individual", side_effect=_raise):
                with caplog.at_level("INFO"):
                    r = fetch_individual_flow("2026-05-07")

        assert r.items == []
        assert r.error is not None
        assert "RemoteDisconnected" in r.error
        assert "no_sina_equiv" in r.source
        assert "unreachable" in r.source


# ---------------------------------------------------------------------- #
# 同花顺 (THS) 三档 fallback（east → sina → ths）
# ---------------------------------------------------------------------- #
class TestFundFlowTHSFallback:
    """覆盖 east 网络异常 + sina 兜底数据缺失时 ths 兜底路径."""

    @staticmethod
    def _ths_individual_df() -> pd.DataFrame:
        return pd.DataFrame([
            {"序号": 1, "股票代码": 1393, "股票简称": "维通利",
             "最新价": 120.67, "涨跌幅": "297.20%", "换手率": "75.45%",
             "流入资金": "23.26亿", "流出资金": "23.87亿",
             "净额": "-6043.55万", "成交额": "47.13亿"},
            {"序号": 2, "股票代码": 688549, "股票简称": "中巨芯",
             "最新价": 16.79, "涨跌幅": "20.01%", "换手率": "12.13%",
             "流入资金": "1.97亿", "流出资金": "10.00亿",
             "净额": "-8.03亿", "成交额": "11.96亿"},
            {"序号": 3, "股票代码": "300750", "股票简称": "宁德时代",
             "最新价": 250.00, "涨跌幅": "5.00%", "换手率": "2.0%",
             "流入资金": "12.5亿", "流出资金": "5.0亿",
             "净额": "7.5亿", "成交额": "17.5亿"},
        ])

    @staticmethod
    def _ths_industry_df() -> pd.DataFrame:
        return pd.DataFrame([
            {"序号": 1, "行业": "电机", "行业指数": 4105.09,
             "行业-涨跌幅": 4.77, "流入资金": 54.63, "流出资金": 43.03,
             "净额": 11.6, "公司家数": 26, "领涨股": "三协电机",
             "领涨股-涨跌幅": 17.02, "当前价": 66.91},
            {"序号": 2, "行业": "煤炭", "行业指数": 1234.5,
             "行业-涨跌幅": -1.2, "流入资金": 10.0, "流出资金": 22.0,
             "净额": -12.0, "公司家数": 30, "领涨股": "中国神华",
             "领涨股-涨跌幅": 0.5, "当前价": 35.0},
        ])

    def test_individual_flow_falls_back_to_ths_when_east_down(self) -> None:
        """东财断 → 同花顺兜底；字段映射 + 单位换算正确."""
        from http.client import RemoteDisconnected

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        ths_df = self._ths_individual_df()
        with patch("akshare.stock_individual_fund_flow_rank", side_effect=_raise):
            with patch("akshare.stock_fund_flow_individual",
                       return_value=ths_df) as ths_mock:
                r = fetch_individual_flow("2026-05-07")

        ths_mock.assert_called_once_with(symbol="即时")
        assert r.error is None
        assert "ths/stock_fund_flow_individual" in r.source
        assert len(r.items) == 3
        # 字段映射核对
        first = r.items[0]
        assert first["代码"] == "001393"  # int → zfill(6)
        assert first["名称"] == "维通利"
        assert first["今日涨跌幅"] == pytest.approx(297.20)
        # 净额 '-6043.55万' = -0.604355 亿；存元（× 1e8）让上游 _yi() 通用
        assert first["今日主力净流入-净额"] == pytest.approx(-0.604355 * 1e8, rel=1e-4)
        # 流入资金 '23.26亿' → 23.26（辅助字段保留亿）
        assert first["_ths_inflow_yi"] == pytest.approx(23.26)
        assert first["_degraded_ths"] is True
        # 第 3 行 '300750' 已是 6 位字符串；净额 '7.5亿' 存为 7.5e8 元
        assert r.items[2]["代码"] == "300750"
        assert r.items[2]["今日主力净流入-净额"] == pytest.approx(7.5 * 1e8)

    def test_individual_flow_ths_skipped_for_non_today_window(self) -> None:
        """THS 仅 indicator='今日' 可用；其它窗口直接 degraded."""
        from http.client import RemoteDisconnected

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        with patch("akshare.stock_individual_fund_flow_rank", side_effect=_raise):
            with patch("akshare.stock_fund_flow_individual") as ths_mock:
                r = fetch_individual_flow("2026-05-07", indicator="5日")

        # THS 不应被调用（被 indicator='5日' 短路）
        ths_mock.assert_not_called()
        assert r.items == []
        # source 标 degraded（含 unreachable 或 no_window）
        src = r.source or ""
        assert "unreachable" in src or "no_window" in src
        # 一定不要假装拿到数据
        assert "stock_fund_flow_individual" not in src or "no_window" in src

    def test_sector_flow_falls_back_to_ths_when_east_and_sina_down(self) -> None:
        """东财 + 新浪都断 → 同花顺兜底；行业资金流字段映射正确."""
        from http.client import RemoteDisconnected

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        ths_df = self._ths_industry_df()
        with patch("akshare.stock_sector_fund_flow_rank", side_effect=_raise):
            with patch("akshare.stock_sector_spot", side_effect=_raise):
                with patch("akshare.stock_fund_flow_industry",
                           return_value=ths_df) as ths_mock:
                    r = fetch_sector_flow("2026-05-07", sector_type="行业资金流")

        ths_mock.assert_called_once_with(symbol="即时")
        assert r.error is None
        assert "ths/stock_fund_flow_industry" in r.source
        assert len(r.items) == 2
        # 字段映射
        first = r.items[0]
        assert first["名称"] == "电机"
        assert first["今日涨跌幅"] == pytest.approx(4.77)
        # 11.6 亿 → 存元 11.6e8（上游 _yi 还原）
        assert first["今日主力净流入-净额"] == pytest.approx(11.6 * 1e8)
        assert first["_degraded_ths"] is True

    def test_sector_flow_concept_uses_concept_ths_api(self) -> None:
        """sector_type=概念资金流 → 调 stock_fund_flow_concept."""
        from http.client import RemoteDisconnected

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        ths_df = self._ths_industry_df()  # 字段结构相同
        with patch("akshare.stock_sector_fund_flow_rank", side_effect=_raise):
            with patch("akshare.stock_sector_spot", side_effect=_raise):
                with patch("akshare.stock_fund_flow_concept",
                           return_value=ths_df) as concept_mock:
                    with patch("akshare.stock_fund_flow_industry") as industry_mock:
                        r = fetch_sector_flow(
                            "2026-05-07", sector_type="概念资金流",
                        )

        concept_mock.assert_called_once_with(symbol="即时")
        industry_mock.assert_not_called()
        assert "ths/stock_fund_flow_concept" in r.source
        assert len(r.items) == 2

    def test_sector_flow_skip_empty_sina_falls_through_to_ths(self) -> None:
        """新浪源返回空 DataFrame → 跳过空结果，尝试 THS（skip_empty=True）."""
        from http.client import RemoteDisconnected

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 down")

        # Sina 返回空 DataFrame
        empty_df = pd.DataFrame()
        ths_df = self._ths_industry_df()
        with patch("akshare.stock_sector_fund_flow_rank", side_effect=_raise):
            with patch("akshare.stock_sector_spot", return_value=empty_df):
                with patch("akshare.stock_fund_flow_industry",
                           return_value=ths_df) as ths_mock:
                    r = fetch_sector_flow("2026-05-07", sector_type="行业资金流")

        ths_mock.assert_called_once()
        assert "ths/stock_fund_flow_industry" in r.source
        assert len(r.items) == 2


# ---------------------------------------------------------------------- #
# _parse_money_to_yi 单位换算
# ---------------------------------------------------------------------- #
class TestParseMoneyToYi:
    @pytest.mark.parametrize("inp,expected", [
        ("23.26亿", 23.26),
        ("-6043.55万", -0.604355),
        ("8.03亿", 8.03),
        ("-8.03亿", -8.03),
        ("12.3", 12.3 / 1e8),     # 无后缀（字符串路径）→ 元，需 /1e8 转亿
        ("3877.00", 3877.0 / 1e8),  # 同花顺小额行实际示例
        ("0.5万", 0.00005),
        ("100万", 0.01),
        ("0", 0.0),
        ("0亿", 0.0),
    ])
    def test_basic_conversions(self, inp: str, expected: float) -> None:
        from data.fund_flow_fetcher import _parse_money_to_yi

        assert _parse_money_to_yi(inp) == pytest.approx(expected, rel=1e-6)

    @pytest.mark.parametrize("inp", [None, "", "--", "nan", "None"])
    def test_empty_returns_zero(self, inp: object) -> None:
        from data.fund_flow_fetcher import _parse_money_to_yi

        assert _parse_money_to_yi(inp) == 0.0

    def test_invalid_string_returns_zero(self) -> None:
        from data.fund_flow_fetcher import _parse_money_to_yi

        assert _parse_money_to_yi("abc亿") == 0.0
        assert _parse_money_to_yi("xyz") == 0.0

    @pytest.mark.parametrize("inp,expected", [
        (12.3, 12.3),
        (-5, -5.0),
        (0, 0.0),
    ])
    def test_numeric_passthrough(self, inp: float, expected: float) -> None:
        from data.fund_flow_fetcher import _parse_money_to_yi

        assert _parse_money_to_yi(inp) == pytest.approx(expected)

    def test_nan_float_returns_zero(self) -> None:
        from data.fund_flow_fetcher import _parse_money_to_yi

        assert _parse_money_to_yi(float("nan")) == 0.0


# ---------------------------------------------------------------------- #
# with_fallback_chain（多档源 fallback）
# ---------------------------------------------------------------------- #
class TestWithFallbackChain:
    def test_first_source_success(self) -> None:
        from data.fallback import with_fallback_chain

        out = with_fallback_chain(
            sources=[
                ("east", lambda: "east_data"),
                ("sina", lambda: "sina_data"),
            ],
            label="t",
        )
        assert out == "east_data"

    def test_first_fails_second_succeeds(self) -> None:
        from data.fallback import with_fallback_chain

        def boom() -> str:
            raise ConnectionError("down")

        out = with_fallback_chain(
            sources=[
                ("east", boom),
                ("sina", lambda: "sina_data"),
            ],
            label="t",
        )
        assert out == "sina_data"

    def test_all_fail_raises_last(self) -> None:
        from data.fallback import with_fallback_chain

        def boom1() -> None:
            raise ConnectionError("east down")

        def boom2() -> None:
            raise ValueError("sina dead")

        with pytest.raises(ValueError, match="sina dead"):
            with_fallback_chain(
                sources=[("east", boom1), ("sina", boom2)], label="t",
            )

    def test_skip_empty_falls_through(self) -> None:
        """skip_empty=True：源返回 (empty_list, src) 也跳过."""
        from data.fallback import with_fallback_chain

        out = with_fallback_chain(
            sources=[
                ("east", lambda: ([], "east_src")),
                ("ths", lambda: ([{"x": 1}], "ths_src")),
            ],
            label="t",
            skip_empty=True,
        )
        assert out == ([{"x": 1}], "ths_src")

    def test_skip_empty_returns_last_empty_if_all_empty(self) -> None:
        """所有源都返回空 → 返回最后一个空结果（不 raise）."""
        from data.fallback import with_fallback_chain

        out = with_fallback_chain(
            sources=[
                ("east", lambda: ([], "east_src")),
                ("sina", lambda: ([], "sina_src")),
            ],
            label="t",
            skip_empty=True,
        )
        assert out == ([], "sina_src")

    def test_empty_sources_raises(self) -> None:
        from data.fallback import with_fallback_chain

        with pytest.raises(ValueError, match="sources 不能为空"):
            with_fallback_chain(sources=[], label="t")


# ---------------------------------------------------------------------- #
# 真实 yaml 文件加载（验证打入仓库的 ~28 条 lhb_seats.yaml 可解析）
# ---------------------------------------------------------------------- #
class TestRealSeatsYAML:
    def test_real_yaml_loads(self) -> None:
        from data.lhb_fetcher import LHB_SEATS_YAML

        reset_seats_cache()
        if not LHB_SEATS_YAML.exists():
            pytest.skip("config/lhb_seats.yaml 不存在")
        seats = load_seats(LHB_SEATS_YAML)
        # 至少 ~20 条
        assert len(seats) >= 20
        # 必有的『章盟主』
        zhang = next(
            (s for s in seats.values() if s.alias == "章盟主"),
            None,
        )
        assert zhang is not None
        assert zhang.type == "游资"


# ---------------------------------------------------------------------- #
# Fix 3 · fetch_lhb_day fallback_to_last_trading
# ---------------------------------------------------------------------- #
class TestLHBFallback:
    def test_fallback_disabled_returns_empty_on_weekend(self) -> None:
        """周末 + fallback 关闭 → 空结果，data_as_of == 请求日."""
        with patch("akshare.stock_lhb_detail_em", return_value=None):
            r = fetch_lhb_day("2026-05-16")  # Saturday
        assert r.items == []
        assert r.error is None
        assert r.data_as_of == "2026-05-16"

    def test_fallback_enabled_walks_back_to_friday(self) -> None:
        """周六请求 + fallback 启用 → 回退到周五（最近一交易日）."""
        df_fri = pd.DataFrame([
            {
                "代码": "600506", "名称": "统一股份",
                "上榜日": "2026-05-15", "解读": "—",
                "龙虎榜净买额": 1.5e8, "上榜原因": "日涨幅偏离值达 7%",
            },
        ])

        def _stub_em(start_date: str, end_date: str) -> pd.DataFrame | None:
            # 周六（20260516）空；周五（20260515）有数据
            if start_date == "20260515":
                return df_fri
            return None

        with patch("akshare.stock_lhb_detail_em", side_effect=_stub_em):
            r = fetch_lhb_day(
                "2026-05-16",
                fallback_to_last_trading=True,
                fallback_max_days=5,
            )
        # date 保留原请求日；data_as_of 标实际数据日期
        assert r.date == "2026-05-16"
        assert r.data_as_of == "2026-05-15"
        assert len(r.items) == 1
        assert r.items[0]["代码"] == "600506"

    def test_fallback_max_days_exhausted_returns_empty(self) -> None:
        """所有 fallback 天都空 → 返回空结果，date_as_of == 请求日."""
        with patch("akshare.stock_lhb_detail_em", return_value=None):
            r = fetch_lhb_day(
                "2026-05-16",
                fallback_to_last_trading=True,
                fallback_max_days=3,
            )
        assert r.items == []
        assert r.data_as_of == "2026-05-16"

    def test_fallback_skips_holidays(self) -> None:
        """fallback 跳过法定假日 / 周末，只挑交易日."""
        df_thu = pd.DataFrame([
            {"代码": "600519", "名称": "贵州茅台", "龙虎榜净买额": 5e8,
             "上榜原因": "—", "解读": "—"},
        ])

        def _stub_em(start_date: str, end_date: str) -> pd.DataFrame | None:
            # 仅周四（20260514）有数据；周五（20260515）空
            if start_date == "20260514":
                return df_thu
            return None

        with patch("akshare.stock_lhb_detail_em", side_effect=_stub_em):
            r = fetch_lhb_day(
                "2026-05-17",  # Sunday
                fallback_to_last_trading=True,
                fallback_max_days=5,
            )
        # 应该回退跳过周日/周六/空周五 → 命中周四
        assert r.data_as_of == "2026-05-14"
        assert len(r.items) == 1
