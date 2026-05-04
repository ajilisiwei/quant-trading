"""Sprint 16-B — JSONCache + 5 个消息面工具的单元测试.

AKShare 网络调用全部 mock 掉；只验证：
- JSONCache 的读写 / TTL / 错误状态不缓存
- fetcher 对 AKShare 返回结构的解析
- handler 入参校验 / 错误兜底 / 缓存层走通
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pandas as pd
import pytest

from data.cache import JSONCache
from data import news_fetcher


# ---------------------------------------------------------------------- #
# JSONCache
# ---------------------------------------------------------------------- #
class TestJSONCache:
    def test_get_miss_returns_none(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        assert c.get("k1") is None

    def test_set_then_get(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        c.set("k1", {"a": 1})
        assert c.get("k1") == {"a": 1}

    def test_ttl_expiry(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=1, root=tmp_path)
        c.set("k1", {"a": 1})
        # 直接改 mtime 模拟过期，避免真睡 1s
        path = c._path_for("k1")
        old = path.stat().st_mtime - 999
        # 不能直接改 _at 内容；TTL 是按 _at 字段判断的，所以改文件
        import json

        with path.open("r", encoding="utf-8") as fh:
            env = json.load(fh)
        env["_at"] = "2020-01-01T00:00:00"
        with path.open("w", encoding="utf-8") as fh:
            json.dump(env, fh)
        # 恢复 mtime（不影响逻辑，但保持文件健康）
        import os
        os.utime(path, (old, old))

        assert c.get("k1") is None

    def test_get_or_fetch_caches_success(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        calls = {"n": 0}

        def fetch() -> dict[str, Any]:
            calls["n"] += 1
            return {"data": "x"}

        first = c.get_or_fetch("k1", fetch)
        second = c.get_or_fetch("k1", fetch)
        assert first == {"data": "x"}
        assert second == {"data": "x"}
        assert calls["n"] == 1  # fetch 只调一次

    def test_get_or_fetch_does_not_cache_errors(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        calls = {"n": 0}

        def fetch() -> dict[str, Any]:
            calls["n"] += 1
            return {"error": "boom", "source": "x"}

        c.get_or_fetch("k1", fetch)
        c.get_or_fetch("k1", fetch)
        assert calls["n"] == 2  # 错误不缓存，每次都重新 fetch

    def test_invalidate(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        c.set("k1", {"a": 1})
        c.invalidate("k1")
        assert c.get("k1") is None

    def test_clear(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        c.set("k1", {"a": 1})
        c.set("k2", {"a": 2})
        n = c.clear()
        assert n == 2
        assert c.get("k1") is None

    def test_safe_filename_path_traversal(self, tmp_path: Path) -> None:
        c = JSONCache("ns", ttl_seconds=60, root=tmp_path)
        # ".." 应该被 sanitize
        c.set("../escape", {"a": 1})
        # 文件应落在 ns 目录下，不能逃出
        files = list((tmp_path / "ns").glob("*.json"))
        assert len(files) == 1
        assert "escape" in files[0].name

    def test_invalid_init_args(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            JSONCache("", ttl_seconds=60, root=tmp_path)
        with pytest.raises(ValueError):
            JSONCache("ns", ttl_seconds=0, root=tmp_path)


# ---------------------------------------------------------------------- #
# news_fetcher 私有 helper
# ---------------------------------------------------------------------- #
class TestHelpers:
    def test_truncate(self) -> None:
        assert news_fetcher._truncate(None) == ""
        assert news_fetcher._truncate("abc", n=10) == "abc"
        assert news_fetcher._truncate("a" * 200, n=10) == "a" * 9 + "…"

    def test_isofy_pandas_timestamp(self) -> None:
        t = pd.Timestamp("2026-05-04 14:35:21")
        assert news_fetcher._isofy(t).startswith("2026-05-04T14:35")

    def test_isofy_string(self) -> None:
        assert news_fetcher._isofy("2026-05-04 14:35:21").startswith(
            "2026-05-04T14:35"
        )

    def test_isofy_empty_or_nan(self) -> None:
        assert news_fetcher._isofy(None) == ""
        assert news_fetcher._isofy("") == ""
        assert news_fetcher._isofy(float("nan")) == ""

    def test_within_days_recent(self) -> None:
        now = pd.Timestamp.now()
        assert news_fetcher._within_days(now.isoformat(), days=7) is True

    def test_within_days_old(self) -> None:
        old = pd.Timestamp.now() - pd.Timedelta(days=30)
        assert news_fetcher._within_days(old.isoformat(), days=7) is False


# ---------------------------------------------------------------------- #
# fetch_company_financials
# ---------------------------------------------------------------------- #
def _fake_fin_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "指标": [
                "营业总收入",
                "归母净利润",
                "基本每股收益",
                "净资产收益率(ROE)",
                "销售毛利率",
                "营业总收入同比增长率",
                "归母净利润同比增长率",
            ],
            "20260331": [
                123.45e8,
                30.0e8,
                3.50,
                8.4,
                42.1,
                15.2,
                22.5,
            ],
            "20251231": [
                500.0e8,
                100.0e8,
                12.0,
                30.5,
                40.0,
                10.1,
                18.0,
            ],
            "20250930": [
                370.0e8,
                75.0e8,
                9.0,
                22.0,
                39.5,
                8.0,
                12.0,
            ],
            "20250630": [
                250.0e8,
                50.0e8,
                6.0,
                15.0,
                39.0,
                5.0,
                10.0,
            ],
            "20250331": [
                100.0e8,
                25.0e8,
                3.0,
                7.5,
                38.0,
                3.0,
                4.0,
            ],
        }
    )


class TestFetchFinancials:
    def test_parses_latest_4_periods(self) -> None:
        with patch("akshare.stock_financial_abstract", return_value=_fake_fin_df()):
            result = news_fetcher.fetch_company_financials("600519")
        assert result["code"] == "600519"
        assert result["latest_period"] == "2026-03-31"
        assert len(result["items"]) == 4
        assert result["items"][0]["eps"] == 3.50
        assert result["items"][0]["revenue_yoy_pct"] == 15.2
        # 营收 12345*e8 → 转亿后约 123.45
        assert result["items"][0]["revenue_yi"] == 123.45

    def test_handles_duplicate_indicator_rows(self) -> None:
        """真实 AKShare 同一指标名可能在多 ``选项`` 分组里重复 → 应去重."""
        df = _fake_fin_df()
        # 模拟 AKShare 的常用指标 + 财务比率 双分组场景
        dup = pd.concat([df, df.iloc[:3]], ignore_index=True)
        with patch("akshare.stock_financial_abstract", return_value=dup):
            result = news_fetcher.fetch_company_financials("600519")
        # 字段是单值，不是 Series 字符串
        for it in result["items"]:
            for k in ("revenue_yi", "net_profit_yi", "eps"):
                v = it[k]
                assert v is None or isinstance(v, (int, float)), (
                    f"{k}={v!r} 应该是数字而非 {type(v).__name__}"
                )

    def test_empty_df(self) -> None:
        with patch("akshare.stock_financial_abstract", return_value=pd.DataFrame()):
            result = news_fetcher.fetch_company_financials("600519")
        assert result["items"] == []


# ---------------------------------------------------------------------- #
# fetch_company_info
# ---------------------------------------------------------------------- #
def _fake_info_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "item": [
                "股票简称",
                "行业",
                "上市时间",
                "总市值",
                "总股本",
            ],
            "value": [
                "贵州茅台",
                "白酒",
                "20010827",
                21500e8,
                12.56e8,
            ],
        }
    )


class TestFetchCompanyInfo:
    def test_parses_basic_fields(self) -> None:
        with (
            patch("akshare.stock_individual_info_em", return_value=_fake_info_df()),
            # 跳过概念查询路径（耗时长且不是单元测试覆盖目标）
            patch.object(news_fetcher, "_resolve_concepts_for_code", return_value=["白酒概念"]),
        ):
            result = news_fetcher.fetch_company_info("600519")
        assert result["code"] == "600519"
        assert result["name"] == "贵州茅台"
        assert result["industry"] == "白酒"
        assert result["list_date"] == "2001-08-27"
        assert result["market_cap_yi"] == 21500.0
        assert result["concepts"] == ["白酒概念"]

    def test_handles_empty_info(self) -> None:
        with (
            patch("akshare.stock_individual_info_em", return_value=pd.DataFrame()),
            patch.object(news_fetcher, "_resolve_concepts_for_code", return_value=[]),
        ):
            result = news_fetcher.fetch_company_info("600519")
        assert result["code"] == "600519"
        assert result["name"] is None
        assert result["concepts"] == []


# ---------------------------------------------------------------------- #
# fetch_sector_news / fetch_macro_news
# ---------------------------------------------------------------------- #
def _fake_cx_df(today_titles: list[str]) -> pd.DataFrame:
    """模拟 AKShare ``stock_news_main_cx`` 当前返回结构.

    实际字段：``tag`` / ``summary`` / ``url``，没有 publish_time
    （``url`` 形如 ``https://database.caixin.com/2026-05-04/xxx.html``，
    fetcher 会从 url 解析日期）.
    """
    today = pd.Timestamp.now().strftime("%Y-%m-%d")
    rows = []
    for i, t in enumerate(today_titles):
        rows.append(
            {
                "tag": "周刊提前读",
                "summary": t,
                "url": f"https://database.caixin.com/{today}/test{i}.html",
            }
        )
    return pd.DataFrame(rows)


class TestFetchSectorNews:
    def test_filters_by_keyword_and_truncates(self) -> None:
        df = _fake_cx_df(["白酒板块强势反弹", "新能源车销量回暖", "白酒企业季报亮眼"])
        with (
            patch("akshare.stock_news_main_cx", return_value=df),
            patch("akshare.stock_news_em", return_value=pd.DataFrame()),
        ):
            r = news_fetcher.fetch_sector_news("白酒", days=7)
        titles = [it["title"] for it in r["items"]]
        assert all("白酒" in t for t in titles)
        assert len(r["items"]) == 2

    def test_handles_akshare_failure(self) -> None:
        with (
            patch("akshare.stock_news_main_cx", side_effect=RuntimeError("boom")),
            patch("akshare.stock_news_em", side_effect=RuntimeError("boom")),
        ):
            r = news_fetcher.fetch_sector_news("白酒", days=7)
        assert r["sector"] == "白酒"
        assert r["items"] == []  # 失败兜底为空


class TestFetchMacroNews:
    def test_policy_keyword_match(self) -> None:
        df = _fake_cx_df(
            ["央行宣布降准 0.5 个百分点", "茅台 Q1 业绩超预期", "证监会发布新规"]
        )
        with patch("akshare.stock_news_main_cx", return_value=df):
            r = news_fetcher.fetch_macro_news(category="policy", days=7)
        # 央行 + 证监会 命中 policy 关键词
        assert len(r["items"]) == 2
        assert all(it["category_match"] in ("央行", "证监会") for it in r["items"])

    def test_macro_keyword_match(self) -> None:
        df = _fake_cx_df(["3 月 CPI 同比 +1.2%", "央行降息 25bp", "PMI 重回扩张区间"])
        with patch("akshare.stock_news_main_cx", return_value=df):
            r = news_fetcher.fetch_macro_news(category="macro", days=7)
        assert len(r["items"]) == 2  # CPI + PMI


# ---------------------------------------------------------------------- #
# fetch_stock_news
# ---------------------------------------------------------------------- #
def _fake_stock_news_df() -> pd.DataFrame:
    now = pd.Timestamp.now()
    return pd.DataFrame(
        [
            {
                "新闻标题": "茅台 2025 年报 EPS 65.85 元",
                "新闻内容": "贵州茅台发布 2025 年报，归母净利润同比 +18%...",
                "发布时间": now.strftime("%Y-%m-%d %H:%M:%S"),
                "文章来源": "上证报",
                "新闻链接": "https://example.com/news/1",
            },
            {
                "新闻标题": "茅台董事会换届",
                "新闻内容": "公司公告...",
                "发布时间": (now - pd.Timedelta(days=2)).strftime("%Y-%m-%d %H:%M"),
                "文章来源": "证券时报",
                "新闻链接": "https://example.com/news/2",
            },
        ]
    )


class TestFetchStockNews:
    def test_parses_news(self) -> None:
        with (
            patch("akshare.stock_news_em", return_value=_fake_stock_news_df()),
            patch.object(news_fetcher, "_fetch_disclosure", return_value=[]),
            patch(
                "akshare.stock_individual_info_em",
                return_value=_fake_info_df(),
            ),
        ):
            r = news_fetcher.fetch_stock_news("600519", days=7)
        assert r["code"] == "600519"
        assert r["name"] == "贵州茅台"
        assert len(r["items"]) == 2
        assert all(it["type"] == "资讯" for it in r["items"])
        assert all(len(it["summary"]) <= 100 for it in r["items"])


# ---------------------------------------------------------------------- #
# handlers — 入口校验 + 缓存联通 + 错误兜底
# ---------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _isolate_handler_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每个测试给 handlers 用独立 cache 目录，避免污染."""
    from llm.tools import handlers as h

    fresh = lambda ns, ttl: JSONCache(ns, ttl_seconds=ttl, root=tmp_path)
    monkeypatch.setattr(h, "_FINANCIALS_CACHE", fresh("financials", 4 * 3600))
    monkeypatch.setattr(h, "_INFO_CACHE", fresh("company_info", 24 * 3600))
    monkeypatch.setattr(h, "_SECTOR_NEWS_CACHE", fresh("sector_news", 30 * 60))
    monkeypatch.setattr(h, "_MACRO_NEWS_CACHE", fresh("macro_news", 60 * 60))
    monkeypatch.setattr(h, "_STOCK_NEWS_CACHE", fresh("stock_news", 60 * 60))


class TestHandlers:
    def test_get_company_financials_invalid_code(self) -> None:
        from llm.tools.handlers import get_company_financials

        r = get_company_financials({"code": "abc"})
        assert "error" in r
        assert r["source"] == "get_company_financials"

    def test_get_company_financials_caches(self) -> None:
        from llm.tools.handlers import get_company_financials

        calls = {"n": 0}

        def fake_fetch(code: str) -> dict[str, Any]:
            calls["n"] += 1
            return {"code": code, "items": [{"period": "2026Q1"}], "source": "x"}

        with patch.object(news_fetcher, "fetch_company_financials", side_effect=fake_fetch):
            r1 = get_company_financials({"code": "600519"})
            r2 = get_company_financials({"code": "600519"})

        assert r1 == r2
        assert calls["n"] == 1  # 第二次走 cache

    def test_get_sector_news_requires_sector(self) -> None:
        from llm.tools.handlers import get_sector_news

        r = get_sector_news({"sector": ""})
        assert "error" in r

    def test_get_sector_news_passes_days(self) -> None:
        from llm.tools.handlers import get_sector_news

        captured: dict[str, Any] = {}

        def fake_fetch(sector: str, days: int = 7) -> dict[str, Any]:
            captured["sector"] = sector
            captured["days"] = days
            return {"sector": sector, "days": days, "items": [], "source": "x"}

        with patch.object(news_fetcher, "fetch_sector_news", side_effect=fake_fetch):
            get_sector_news({"sector": "白酒", "days": 14})

        assert captured == {"sector": "白酒", "days": 14}

    def test_get_macro_news_invalid_category(self) -> None:
        from llm.tools.handlers import get_macro_news

        r = get_macro_news({"category": "weather"})
        assert "error" in r

    def test_get_macro_news_default_category(self) -> None:
        from llm.tools.handlers import get_macro_news

        captured: dict[str, Any] = {}

        def fake_fetch(category: str = "policy", days: int = 7) -> dict[str, Any]:
            captured["category"] = category
            return {"category": category, "days": days, "items": [], "source": "x"}

        with patch.object(news_fetcher, "fetch_macro_news", side_effect=fake_fetch):
            get_macro_news({})

        assert captured["category"] == "policy"

    def test_get_stock_news_invalid_code(self) -> None:
        from llm.tools.handlers import get_stock_news

        r = get_stock_news({"code": "12345"})  # 非 6 位
        assert "error" in r

    def test_get_company_info_returns_error_on_akshare_failure(self) -> None:
        from llm.tools.handlers import get_company_info

        with patch.object(
            news_fetcher,
            "fetch_company_info",
            side_effect=RuntimeError("akshare timeout"),
        ):
            r = get_company_info({"code": "600519"})
        assert "error" in r
        assert "akshare" in r["error"].lower()


# ---------------------------------------------------------------------- #
# Registry — 5 个新工具应该被列入
# ---------------------------------------------------------------------- #
class TestRegistry:
    def test_new_tools_registered(self) -> None:
        from llm.tools.registry import ALL_TOOLS

        for name in [
            "get_company_financials",
            "get_company_info",
            "get_sector_news",
            "get_macro_news",
            "get_stock_news",
        ]:
            assert name in ALL_TOOLS, f"工具 {name} 未注册"

    def test_dispatcher_returns_error_for_invalid_args(self) -> None:
        from llm.provider.base import ToolCall
        from llm.tools.registry import execute_tool

        # 缺 code
        r = execute_tool(ToolCall(id="x", name="get_company_financials", arguments={}))
        assert "error" in r
