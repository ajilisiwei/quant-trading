"""analytics.market_brief 各 section 的 East Money → Sina fallback 单测."""

from __future__ import annotations

from http.client import RemoteDisconnected
from unittest.mock import patch

import pandas as pd
import pytest

from analytics import market_brief as mb


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# _build_indices_section
# ---------------------------------------------------------------------- #
class TestBuildIndicesSectionFallback:
    def _east_df(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"代码": "000001", "名称": "上证指数", "最新价": 4135.0,
             "涨跌幅": 0.5, "成交额": 5e12, "量比": 1.2},
            {"代码": "399001", "名称": "深证成指", "最新价": 13000.0,
             "涨跌幅": -0.2, "成交额": 4e12, "量比": 0.9},
        ])

    def _sina_df(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"代码": "sh000001", "名称": "上证指数", "最新价": 4135.0,
             "涨跌幅": 0.5, "成交额": 5e12},
            {"代码": "sz399001", "名称": "深证成指", "最新价": 13000.0,
             "涨跌幅": -0.2, "成交额": 4e12},
            {"代码": "sz399006", "名称": "创业板指", "最新价": 2800.0,
             "涨跌幅": 0.8, "成交额": 3e11},
        ])

    def test_east_ok_marks_status_ok(self) -> None:
        status: dict[str, str] = {}
        with patch("akshare.stock_zh_index_spot_em", return_value=self._east_df()):
            out = mb._build_indices_section(status)
        assert status["indices"] == "ok"
        assert {ix.code for ix in out} >= {"000001", "399001"}

    def test_east_connection_error_falls_back_to_sina(self) -> None:
        status: dict[str, str] = {}

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 closed")

        with patch("akshare.stock_zh_index_spot_em", side_effect=_raise):
            with patch("akshare.stock_zh_index_spot_sina", return_value=self._sina_df()) as sina:
                out = mb._build_indices_section(status)

        sina.assert_called_once()
        assert status["indices"] == "ok(sina)"
        # sina 的 "sh000001" 被剥前缀后能匹配到目标
        codes = {ix.code for ix in out}
        assert "000001" in codes
        assert "399001" in codes
        assert "399006" in codes


# ---------------------------------------------------------------------- #
# _build_board_section
# ---------------------------------------------------------------------- #
class TestBuildBoardSectionFallback:
    def _east_df(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"板块名称": "白酒", "涨跌幅": 2.3, "领涨股票": "贵州茅台",
             "领涨股票-涨跌幅": 3.5, "上涨家数": 18, "下跌家数": 2},
            {"板块名称": "煤炭", "涨跌幅": -1.5, "领涨股票": "中国神华",
             "领涨股票-涨跌幅": -0.8, "上涨家数": 3, "下跌家数": 20},
        ])

    def _sina_df(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"label": "new_jc", "板块": "白酒", "公司家数": 20, "平均价格": 50.0,
             "涨跌额": 1.0, "涨跌幅": 2.3, "总成交量": 1e9, "总成交额": 3e10,
             "股票代码": "600519", "个股-涨跌幅": 3.5, "个股-当前价": 1800.0,
             "个股-涨跌额": 60.0, "股票名称": "贵州茅台"},
            {"label": "new_mt", "板块": "煤炭", "公司家数": 30, "平均价格": 10.0,
             "涨跌额": -0.2, "涨跌幅": -1.5, "总成交量": 2e8, "总成交额": 5e9,
             "股票代码": "601088", "个股-涨跌幅": -0.8, "个股-当前价": 35.0,
             "个股-涨跌额": -0.3, "股票名称": "中国神华"},
        ])

    def test_east_ok_marks_status_ok(self) -> None:
        status: dict[str, str] = {}
        with patch(
            "akshare.stock_board_industry_name_em", return_value=self._east_df(),
        ):
            gains, losses, raw = mb._build_board_section(
                "stock_board_industry_name_em", "industry_board", status, top_n=5,
            )
        assert status["industry_board"] == "ok"
        assert gains and gains[0].name == "白酒"
        assert losses and losses[0].name == "煤炭"

    def test_industry_connection_error_falls_back_to_sina(self) -> None:
        status: dict[str, str] = {}

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 closed")

        with patch("akshare.stock_board_industry_name_em", side_effect=_raise):
            with patch("akshare.stock_sector_spot", return_value=self._sina_df()) as sina:
                gains, losses, raw = mb._build_board_section(
                    "stock_board_industry_name_em",
                    "industry_board",
                    status,
                    top_n=5,
                )

        sina.assert_called_once_with(indicator="新浪行业")
        assert status["industry_board"] == "ok(sina)"
        assert {b.name for b in gains} >= {"白酒"}
        assert {b.name for b in losses} >= {"煤炭"}

    def test_concept_fallback_uses_concept_indicator(self) -> None:
        status: dict[str, str] = {}

        def _raise(*a, **kw):  # noqa: ANN002, ANN003, ARG001
            raise RemoteDisconnected("push2 closed")

        with patch("akshare.stock_board_concept_name_em", side_effect=_raise):
            with patch("akshare.stock_sector_spot", return_value=self._sina_df()) as sina:
                mb._build_board_section(
                    "stock_board_concept_name_em",
                    "concept_board",
                    status,
                    top_n=5,
                )

        sina.assert_called_once_with(indicator="概念")
        assert status["concept_board"] == "ok(sina)"
