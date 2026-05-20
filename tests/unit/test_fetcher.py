"""data.fetcher 单元测试 (全部 mock 外部依赖)."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd
import pytest

from data import fetcher

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------- #
# 市场前缀解析
# ---------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "code, expected",
    [
        ("600519", "sh"),
        ("688981", "sh"),
        ("000001", "sz"),
        ("300750", "sz"),
        ("430047", "bj"),
        ("832000", "bj"),
    ],
)
def test_get_market_prefix(code: str, expected: str) -> None:
    assert fetcher._get_market_prefix(code) == expected


@pytest.mark.parametrize(
    "code, expected",
    [
        ("600519", "sh600519"),
        ("000001", "sz000001"),
    ],
)
def test_sina_symbol(code: str, expected: str) -> None:
    assert fetcher._sina_symbol(code) == expected


# ---------------------------------------------------------------------- #
# fetch_daily 输入校验
# ---------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "bad",
    ["", "60051", "6005199", "abc123", "60051a", "6005-9"],
)
def test_fetch_daily_rejects_invalid_codes(
    bad: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 把重试次数压到 1，避免装饰器多次重试拉长测试时间
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    monkeypatch.setenv("QT_AKSHARE_RETRY_BACKOFF", "0")
    with pytest.raises(ValueError, match="非法的 A 股代码"):
        fetcher.fetch_daily(bad, "20250101", "20250131")


# ---------------------------------------------------------------------- #
# fetch_daily 正常路径（mock akshare）
# ---------------------------------------------------------------------- #
def _fake_sina_raw() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2025-01-02", "2025-01-03", "2025-01-06"]
            ),
            "open": [10.0, 10.5, 10.4],
            "high": [10.6, 10.7, 10.55],
            "low": [9.8, 10.2, 10.1],
            "close": [10.5, 10.4, 10.5],
            "volume": [1_000_000, 900_000, 1_100_000],
            "amount": [10_500_000.0, 9_360_000.0, 11_550_000.0],
            "outstanding_share": [1e9, 1e9, 1e9],
            "turnover": [0.1, 0.09, 0.11],
        }
    )


def test_fetch_daily_normalizes_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    raw = _fake_sina_raw()
    with patch.object(fetcher.ak, "stock_zh_a_daily", return_value=raw) as mocked:
        df = fetcher.fetch_daily("600519", "20250101", "20250131")

    mocked.assert_called_once()
    kwargs = mocked.call_args.kwargs
    assert kwargs["symbol"] == "sh600519"
    assert kwargs["adjust"] == "qfq"

    assert list(df.columns) == [
        "date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
        "change_pct",
    ]
    assert len(df) == 3
    # 首行 change_pct 应被填 0
    assert df.iloc[0]["change_pct"] == 0.0
    # 第二行：(10.4 - 10.5) / 10.5 * 100 ≈ -0.95
    assert df.iloc[1]["change_pct"] == pytest.approx(-0.95, abs=0.01)
    assert df["date"].is_monotonic_increasing


def test_fetch_daily_empty_returns_skeleton(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    with patch.object(fetcher.ak, "stock_zh_a_daily", return_value=pd.DataFrame()):
        df = fetcher.fetch_daily("000001", "20250101", "20250131")
    assert df.empty
    assert list(df.columns) == [
        "date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
        "change_pct",
    ]


# ---------------------------------------------------------------------- #
# 重试装饰器
# ---------------------------------------------------------------------- #
def test_retry_decorator_eventually_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "3")
    monkeypatch.setenv("QT_AKSHARE_RETRY_BACKOFF", "0")
    monkeypatch.setattr(fetcher.time, "sleep", lambda _x: None)

    calls = {"n": 0}

    @fetcher._retry
    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    assert flaky() == "ok"
    assert calls["n"] == 3


def test_retry_decorator_raises_after_exhausting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "2")
    monkeypatch.setenv("QT_AKSHARE_RETRY_BACKOFF", "0")
    monkeypatch.setattr(fetcher.time, "sleep", lambda _x: None)

    @fetcher._retry
    def always_fail() -> None:
        raise ValueError("nope")

    with pytest.raises(ValueError, match="nope"):
        always_fail()


# ---------------------------------------------------------------------- #
# fetch_stock_list
# ---------------------------------------------------------------------- #
def test_fetch_stock_list_without_industry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    raw = pd.DataFrame({"代码": ["600519", "000001"], "名称": ["贵州茅台", "平安银行"]})
    with patch.object(fetcher.ak, "stock_info_a_code_name", return_value=raw):
        df = fetcher.fetch_stock_list(with_industry=False)
    assert list(df.columns) == ["code", "name", "industry", "list_date"]
    assert len(df) == 2
    assert df["industry"].isna().all()


def test_fetch_stock_list_with_industry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    raw_codes = pd.DataFrame({"代码": ["600519", "000001"], "名称": ["贵州茅台", "平安银行"]})
    raw_industries = pd.DataFrame({"板块名称": ["白酒", "银行"]})

    def fake_cons(symbol: str) -> pd.DataFrame:
        if symbol == "白酒":
            return pd.DataFrame({"代码": ["600519"]})
        return pd.DataFrame({"代码": ["000001"]})

    with (
        patch.object(fetcher.ak, "stock_info_a_code_name", return_value=raw_codes),
        patch.object(
            fetcher.ak, "stock_board_industry_name_em", return_value=raw_industries
        ),
        patch.object(
            fetcher.ak, "stock_board_industry_cons_em", side_effect=fake_cons
        ),
    ):
        df = fetcher.fetch_stock_list(with_industry=True)

    industry_map = dict(zip(df["code"], df["industry"]))
    assert industry_map == {"600519": "白酒", "000001": "银行"}


def test_fetch_stock_list_industry_failure_returns_empty_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    monkeypatch.setenv("QT_AKSHARE_RETRY_BACKOFF", "0")
    monkeypatch.setattr(fetcher.time, "sleep", lambda _x: None)
    raw = pd.DataFrame({"代码": ["600519"], "名称": ["贵州茅台"]})

    with (
        patch.object(fetcher.ak, "stock_info_a_code_name", return_value=raw),
        patch.object(
            fetcher.ak,
            "stock_board_industry_name_em",
            side_effect=RuntimeError("blocked"),
        ),
    ):
        df = fetcher.fetch_stock_list(with_industry=True)

    # 行业接口失败时不应抛异常，industry 列应为空
    assert df["industry"].isna().all()


def test_fetch_code_name_rejects_unexpected_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_AKSHARE_MAX_RETRIES", "1")
    monkeypatch.setenv("QT_AKSHARE_RETRY_BACKOFF", "0")
    monkeypatch.setattr(fetcher.time, "sleep", lambda _x: None)
    bogus = pd.DataFrame({"foo": [1], "bar": [2]})
    with patch.object(fetcher.ak, "stock_info_a_code_name", return_value=bogus):
        with pytest.raises(RuntimeError, match="不符合预期"):
            fetcher._fetch_code_name()


# ---------------------------------------------------------------------- #
# fetch_stock_industry — 个股『所属行业』+ TTL 缓存
# ---------------------------------------------------------------------- #
class TestFetchStockIndustry:
    @pytest.fixture(autouse=True)
    def _clear_cache(self) -> None:
        fetcher.reset_industry_cache()
        yield
        fetcher.reset_industry_cache()

    @staticmethod
    def _info_df(industry: str = "酿酒行业") -> pd.DataFrame:
        return pd.DataFrame(
            {
                "item": ["股票简称", "行业", "总市值"],
                "value": ["贵州茅台", industry, 1.2e13],
            }
        )

    def test_extracts_industry_from_item_value(self) -> None:
        with patch.object(
            fetcher.ak,
            "stock_individual_info_em",
            return_value=self._info_df("酿酒行业"),
        ):
            assert fetcher.fetch_stock_industry("600519") == "酿酒行业"

    def test_uses_alt_key_suo_shu(self) -> None:
        df = pd.DataFrame(
            {"item": ["所属行业"], "value": ["银行"]}
        )
        with patch.object(
            fetcher.ak, "stock_individual_info_em", return_value=df
        ):
            assert fetcher.fetch_stock_industry("000001") == "银行"

    def test_invalid_code_returns_empty_no_call(self) -> None:
        with patch.object(
            fetcher.ak,
            "stock_individual_info_em",
            side_effect=AssertionError("不应被调用"),
        ):
            assert fetcher.fetch_stock_industry("abc") == ""
            assert fetcher.fetch_stock_industry("12345") == ""
            assert fetcher.fetch_stock_industry("") == ""

    def test_akshare_failure_returns_empty(self) -> None:
        with patch.object(
            fetcher.ak,
            "stock_individual_info_em",
            side_effect=RuntimeError("blocked"),
        ):
            assert fetcher.fetch_stock_industry("600519") == ""

    def test_ttl_cache_hits_on_second_call(self) -> None:
        calls: list[str] = []

        def _spy(symbol: str) -> pd.DataFrame:
            calls.append(symbol)
            return self._info_df("酿酒行业")

        with patch.object(
            fetcher.ak, "stock_individual_info_em", side_effect=_spy
        ):
            assert fetcher.fetch_stock_industry("600519") == "酿酒行业"
            assert fetcher.fetch_stock_industry("600519") == "酿酒行业"
        assert calls == ["600519"]  # 第二次走缓存，不再调 AKShare

    def test_empty_dataframe_caches_empty(self) -> None:
        calls: list[str] = []

        def _spy(symbol: str) -> pd.DataFrame:
            calls.append(symbol)
            return pd.DataFrame()

        with patch.object(
            fetcher.ak, "stock_individual_info_em", side_effect=_spy
        ):
            assert fetcher.fetch_stock_industry("600519") == ""
            assert fetcher.fetch_stock_industry("600519") == ""
        # 空结果也要缓存，避免对坏码反复请求
        assert calls == ["600519"]


# ---------------------------------------------------------------------- #
# Bug H4 回归：fetch_realtime_close 必须过滤 NaN / 0 / 负数
# ---------------------------------------------------------------------- #
class TestFetchRealtimeCloseFiltersInvalid:
    """新浪 1min 偶发返回 NaN / 0；不过滤就会被 30s 缓存污染估值。"""

    def setup_method(self) -> None:
        fetcher.reset_realtime_cache()

    def teardown_method(self) -> None:
        fetcher.reset_realtime_cache()

    @pytest.mark.parametrize(
        "raw_close",
        [float("nan"), 0.0, -1.5, float("inf"), float("-inf")],
    )
    def test_fetch_realtime_close_filters_nan(self, raw_close: float) -> None:
        # 主源返回 None 强制走 akshare fallback；fallback 拿到坏价应被过滤
        df = pd.DataFrame({"close": [10.0, 11.0, raw_close]})
        with patch.object(fetcher, "_fetch_realtime_hq_sina", return_value=None), \
             patch.object(fetcher.ak, "stock_zh_a_minute", return_value=df):
            assert fetcher.fetch_realtime_close("600519") is None
        # 确认坏价被缓存为 None，而不是被强转后的 nan
        cached = fetcher._REALTIME_CACHE.get("600519")
        assert cached is not None
        assert cached[0] is None

    def test_fetch_realtime_close_returns_valid_price(self) -> None:
        # 验 fallback 路径返回合法价
        df = pd.DataFrame({"close": [10.0, 11.0, 12.34]})
        with patch.object(fetcher, "_fetch_realtime_hq_sina", return_value=None), \
             patch.object(fetcher.ak, "stock_zh_a_minute", return_value=df):
            assert fetcher.fetch_realtime_close("600519") == pytest.approx(12.34)

    def test_fetch_realtime_close_uses_hq_sinajs_primary(self) -> None:
        """主源 hq.sinajs.cn 命中时不调用 akshare fallback."""
        with patch.object(fetcher, "_fetch_realtime_hq_sina", return_value=20.21), \
             patch.object(
                 fetcher.ak, "stock_zh_a_minute",
                 side_effect=AssertionError("不该调 akshare"),
             ):
            assert fetcher.fetch_realtime_close("600506") == pytest.approx(20.21)
