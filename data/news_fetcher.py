"""消息面 / 财报数据获取（Sprint 16-B）.

封装 AKShare 的财报、个股资料、新闻接口，做：

- 字段裁剪 / 归一化（pandas DataFrame → list[dict]）
- token 控制（摘要 ≤ 100 字 / 单次 ≤ 20 条）
- 时间过滤（按 days 限制返回近 N 天）
- 失败兜底（异常向上抛，由 JSONCache + handler 决定是否降级）

所有 fetcher 都是**纯函数**（无副作用、不读 cache），cache 在
:class:`data.cache.JSONCache` 一层管。

AKShare 接口可能随时变结构 —— fetcher 内部对每个字段做 ``getattr`` /
``.get`` 兜底，缺字段时填 ``None`` / 空串而非抛异常。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# 公共工具
# ---------------------------------------------------------------------- #
SUMMARY_MAX_CHARS = 100
NEWS_MAX_ITEMS = 20
FINANCIAL_MAX_PERIODS = 4


def _truncate(text: str | None, n: int = SUMMARY_MAX_CHARS) -> str:
    if not text:
        return ""
    s = str(text).strip()
    if len(s) <= n:
        return s
    return s[: n - 1].rstrip() + "…"


_CAIXIN_DATE_RE = re.compile(r"caixin\.com/(\d{4}-\d{2}-\d{2})")


def _extract_cx_publish(url: str) -> str:
    """财联社 URL 形如 ``database.caixin.com/2026-05-02/...``.

    没有 publish_time 字段时，从 URL 拿日期作为兜底.
    """
    if not url:
        return ""
    m = _CAIXIN_DATE_RE.search(str(url))
    return m.group(1) if m else ""


def _isofy(value: Any) -> str:
    """把 AKShare 千奇百怪的时间字段统一成 ISO 字符串.

    输入可能是 pandas Timestamp / str / None / nan, 输出空串或 ``YYYY-MM-DDTHH:MM``.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, pd.Timestamp):
        try:
            return value.isoformat(timespec="minutes")
        except Exception:  # noqa: BLE001
            return str(value)
    s = str(value).strip()
    if not s or s.lower() == "nan":
        return ""
    # "2026-05-04 14:35:21" → 2026-05-04T14:35
    try:
        dt = pd.to_datetime(s, errors="coerce")
        if pd.isna(dt):
            return s
        return dt.isoformat(timespec="minutes")
    except Exception:  # noqa: BLE001
        return s


def _within_days(iso_str: str, days: int) -> bool:
    """``iso_str`` 在最近 ``days`` 天内？空串 / 解析失败 → True (保留)."""
    if not iso_str:
        return True
    try:
        dt = pd.to_datetime(iso_str, errors="coerce")
        if pd.isna(dt):
            return True
        cutoff = datetime.now() - timedelta(days=days)
        return dt.to_pydatetime() >= cutoff
    except Exception:  # noqa: BLE001
        return True


# ---------------------------------------------------------------------- #
# Tool 1: 财报核心指标
# ---------------------------------------------------------------------- #
def fetch_company_financials(code: str) -> dict[str, Any]:
    """获取最近 4 期财报核心指标. AKShare ``stock_financial_abstract``."""
    import akshare as ak

    df = ak.stock_financial_abstract(symbol=code)
    if df is None or df.empty:
        return {
            "code": code,
            "items": [],
            "source": "akshare/stock_financial_abstract",
        }

    # AKShare 返回的列名是中文，且是「指标 × 日期」的横向表
    # 需要纵向化：每行=一个 period（按日期列），列=指标
    # 不同版本 AKShare 列名略不同，这里做兼容处理
    df = df.copy()
    # 找指标列
    indicator_col = None
    for cand in ("指标", "选项"):
        if cand in df.columns:
            indicator_col = cand
            break
    if indicator_col is None:
        # 不识别就返回原始数据前几条作为兜底
        return {
            "code": code,
            "items": [df.head(4).to_dict(orient="records")],
            "source": "akshare/stock_financial_abstract (raw)",
            "note": "未识别指标列，返回原始结构",
        }

    # 日期列：除指标列外，按列名解析为日期，取最近 4 个
    date_cols = [c for c in df.columns if c != indicator_col]
    parsed: list[tuple[str, Any]] = []
    for c in date_cols:
        ts = pd.to_datetime(str(c), errors="coerce")
        if not pd.isna(ts):
            parsed.append((str(c), ts))
    parsed.sort(key=lambda x: x[1], reverse=True)
    selected = [name for name, _ in parsed[:FINANCIAL_MAX_PERIODS]]

    # 同一指标名可能在 AKShare 表里出现多次（不同"选项"分组） → 去重保留首条
    df = df.drop_duplicates(subset=[indicator_col], keep="first")

    # 把指标列设为 index，按 selected 抽列
    indexed = df.set_index(indicator_col)
    items: list[dict[str, Any]] = []
    for col in selected:
        ts = pd.to_datetime(str(col), errors="coerce")
        period = ts.strftime("%Y-%m-%d") if not pd.isna(ts) else str(col)
        row = indexed[col]

        def _pick(*names: str) -> Any:
            for n in names:
                if n not in row.index:
                    continue
                v = row[n]
                # 极端情况下仍可能是 Series（多个同名 index）→ 取首个
                if isinstance(v, pd.Series):
                    v = v.iloc[0] if len(v) else None
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    continue
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return str(v)
            return None

        # 财务数据按"亿元"展示更友好，后端转换避免 LLM 自己除 1e8
        def _to_yi(x: Any) -> Any:
            if isinstance(x, (int, float)):
                return round(x / 1e8, 2)
            return x

        items.append(
            {
                "period": period,
                "revenue_yi": _to_yi(_pick("营业总收入", "营业收入")),
                "net_profit_yi": _to_yi(_pick("归母净利润", "净利润")),
                "eps": _pick("基本每股收益", "摊薄每股收益"),
                "roe_pct": _pick(
                    "净资产收益率(ROE)", "净资产收益率", "加权净资产收益率", "ROE"
                ),
                "gross_margin_pct": _pick(
                    "销售毛利率", "毛利率", "销售毛利率(%)"
                ),
                "net_margin_pct": _pick(
                    "销售净利率", "净利率", "销售净利率(%)"
                ),
                "revenue_yoy_pct": _pick(
                    "营业总收入增长率",
                    "营业收入增长率",
                    "营业总收入同比增长率",
                    "营业收入同比增长率",
                    "营业总收入同比",
                ),
                "net_profit_yoy_pct": _pick(
                    "归属母公司净利润增长率",
                    "归母净利润增长率",
                    "净利润增长率",
                    "归母净利润同比增长率",
                    "净利润同比增长率",
                ),
            }
        )

    return {
        "code": code,
        "latest_period": items[0]["period"] if items else None,
        "items": items,
        "source": "akshare/stock_financial_abstract",
    }


# ---------------------------------------------------------------------- #
# Tool 2: 公司基本资料 + 所属板块
# ---------------------------------------------------------------------- #
def fetch_company_info(code: str) -> dict[str, Any]:
    """基本面 + 行业 + 概念板块. 三个 AKShare 接口拼起来."""
    import akshare as ak

    out: dict[str, Any] = {
        "code": code,
        "name": None,
        "industry": None,
        "concepts": [],
        "market_cap_yi": None,
        "pe_ttm": None,
        "pb": None,
        "list_date": None,
        "total_shares_yi": None,
        "source": "akshare/stock_individual_info_em + concept",
    }

    # 1. 基本资料 (stock_individual_info_em 返回 item-value 双列)
    try:
        info_df = ak.stock_individual_info_em(symbol=code)
        if info_df is not None and not info_df.empty:
            info_dict: dict[str, Any] = {}
            # 统一两列：item / value
            cols = list(info_df.columns)
            if "item" in cols and "value" in cols:
                kv = info_df[["item", "value"]]
            else:
                kv = info_df.iloc[:, :2]
                kv.columns = ["item", "value"]
            for _, r in kv.iterrows():
                info_dict[str(r["item"])] = r["value"]

            def _g(key: str) -> Any:
                v = info_dict.get(key)
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    return None
                return v

            def _f(key: str) -> float | None:
                v = _g(key)
                if v is None:
                    return None
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None

            out["name"] = _g("股票简称") or _g("名称")
            out["industry"] = _g("行业") or _g("所属行业")
            list_date = _g("上市时间")
            if list_date is not None:
                ts = pd.to_datetime(str(list_date), errors="coerce")
                out["list_date"] = (
                    ts.strftime("%Y-%m-%d") if not pd.isna(ts) else str(list_date)
                )
            cap = _f("总市值")
            if cap is not None:
                out["market_cap_yi"] = round(cap / 1e8, 2)
            shares = _f("总股本")
            if shares is not None:
                out["total_shares_yi"] = round(shares / 1e8, 4)
    except Exception as exc:  # noqa: BLE001
        logger.warning("个股基本面失败 %s: %s", code, exc)

    # 2. 概念板块（按概念名称表里包含该 code 的反向匹配；
    #    AKShare 直接给 code → concepts 的接口不稳定，这里走 best-effort）
    try:
        concepts = _resolve_concepts_for_code(code)
        if concepts:
            out["concepts"] = concepts[:10]
    except Exception as exc:  # noqa: BLE001
        logger.warning("概念板块失败 %s: %s", code, exc)

    return out


def _resolve_concepts_for_code(code: str) -> list[str]:
    """通过 ``stock_board_concept_cons_em`` 反查 code 所在概念.

    完整全表 cost 略高，但每天只跑一次（24h 缓存兜在外层 JSONCache）.
    """
    import akshare as ak

    concepts: list[str] = []
    try:
        all_concepts = ak.stock_board_concept_name_em()
    except Exception:  # noqa: BLE001
        return concepts
    if all_concepts is None or all_concepts.empty:
        return concepts
    name_col = "板块名称" if "板块名称" in all_concepts.columns else all_concepts.columns[0]
    for name in all_concepts[name_col].head(80):  # 只查前 80 个最热概念，避免 N+1 时间爆炸
        try:
            cons = ak.stock_board_concept_cons_em(symbol=str(name))
            if cons is None or cons.empty:
                continue
            code_col = "代码" if "代码" in cons.columns else cons.columns[0]
            if code in cons[code_col].astype(str).values:
                concepts.append(str(name))
        except Exception:  # noqa: BLE001
            continue
    return concepts


# ---------------------------------------------------------------------- #
# Tool 3: 板块新闻
# ---------------------------------------------------------------------- #
def _iter_cx_rows() -> list[dict[str, Any]]:
    """统一适配 ``ak.stock_news_main_cx`` 不同版本的字段差异.

    AKShare 当前实际返回 ``tag`` (分类) / ``summary`` (正文) / ``url`` (含日期)，
    无 publish_time 字段 → 从 URL 兜底解析日期.

    若失败返回 [].
    """
    import akshare as ak

    try:
        df = ak.stock_news_main_cx()
    except Exception as exc:  # noqa: BLE001
        logger.warning("财联社接口失败: %s", exc)
        return []
    if df is None or df.empty:
        return []

    out: list[dict[str, Any]] = []
    for _, r in df.iterrows():
        # 字段名跨版本兜底
        tag = str(r.get("tag") or r.get("标签") or "")
        summary_text = str(
            r.get("summary") or r.get("content") or r.get("摘要") or ""
        )
        url = str(r.get("url") or r.get("链接") or "")
        # 时间字段：优先用接口字段；没有则从 URL 解析
        pub = _isofy(
            r.get("pub_time")
            or r.get("publish_time")
            or r.get("发布时间")
            or r.get("时间")
        )
        if not pub:
            pub = _extract_cx_publish(url)
        # title：tag 通常是"周刊提前读"等分类标签 → 用 summary 首句
        title_src = summary_text or tag
        out.append(
            {
                "tag": tag,
                "title_src": title_src,
                "summary": summary_text or tag,
                "url": url,
                "publish_at": pub,
            }
        )
    return out


def fetch_sector_news(sector: str, days: int = 7) -> dict[str, Any]:
    """板块咨询 = 财联社主流头条按关键字过滤 + 板块成分龙头新闻拼合."""
    items: list[dict[str, Any]] = []

    # 1. 财联社主流（按 sector 关键词过滤）
    for r in _iter_cx_rows():
        hay = f"{r['tag']} {r['summary']}"
        if sector and sector not in hay:
            continue
        if r["publish_at"] and not _within_days(r["publish_at"], days):
            continue
        items.append(
            {
                "title": _truncate(r["title_src"], 80),
                "publish_at": r["publish_at"],
                "source": "财联社",
                "summary": _truncate(r["summary"], SUMMARY_MAX_CHARS),
                "url": r["url"],
            }
        )
        if len(items) >= NEWS_MAX_ITEMS:
            break

    # 2. 东方财富板块 / 概念新闻
    if len(items) < NEWS_MAX_ITEMS and sector:
        try:
            import akshare as ak

            df = ak.stock_news_em(symbol=sector)
            if df is not None and not df.empty:
                for _, r in df.iterrows():
                    title = str(r.get("新闻标题") or r.get("title") or "")
                    pub = _isofy(r.get("发布时间") or r.get("publish_time"))
                    if pub and not _within_days(pub, days):
                        continue
                    items.append(
                        {
                            "title": _truncate(title, 80),
                            "publish_at": pub,
                            "source": str(r.get("文章来源") or "东方财富"),
                            "summary": _truncate(
                                str(r.get("新闻内容") or title),
                                SUMMARY_MAX_CHARS,
                            ),
                            "url": str(r.get("新闻链接") or ""),
                        }
                    )
                    if len(items) >= NEWS_MAX_ITEMS:
                        break
        except Exception as exc:  # noqa: BLE001
            logger.warning("stock_news_em(%s) 失败: %s", sector, exc)

    return {
        "sector": sector,
        "days": days,
        "items": items[:NEWS_MAX_ITEMS],
        "source": "akshare news_main_cx + news_em",
    }


# ---------------------------------------------------------------------- #
# Tool 4: 宏观 / 政策新闻
# ---------------------------------------------------------------------- #
_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "policy": ("政策", "央行", "财政部", "证监会", "国常会", "国务院", "降准", "降息", "新规"),
    "macro": ("GDP", "CPI", "PPI", "PMI", "就业", "失业", "工业增加值", "社融", "M2"),
    "industry": ("行业", "板块", "产业", "白皮书", "规划", "目录", "标准"),
}


def fetch_macro_news(category: str = "policy", days: int = 7) -> dict[str, Any]:
    """宏观/政策新闻 = 财联社头条按 category 关键词过滤."""
    keywords = _CATEGORY_KEYWORDS.get(category) or _CATEGORY_KEYWORDS["policy"]
    items: list[dict[str, Any]] = []

    for r in _iter_cx_rows():
        if r["publish_at"] and not _within_days(r["publish_at"], days):
            continue
        hay = f"{r['tag']} {r['summary']}"
        matched = next((k for k in keywords if k in hay), None)
        if not matched:
            continue
        items.append(
            {
                "title": _truncate(r["title_src"], 80),
                "publish_at": r["publish_at"],
                "category_match": matched,
                "source": "财联社",
                "summary": _truncate(r["summary"], SUMMARY_MAX_CHARS),
                "url": r["url"],
            }
        )
        if len(items) >= NEWS_MAX_ITEMS:
            break

    return {
        "category": category,
        "days": days,
        "items": items[:NEWS_MAX_ITEMS],
        "source": "akshare news_main_cx",
    }


# ---------------------------------------------------------------------- #
# Tool 5: 个股新闻 + 公告
# ---------------------------------------------------------------------- #
def fetch_stock_news(code: str, days: int = 7) -> dict[str, Any]:
    """个股资讯 + 公告（合并 stock_news_em）."""
    import akshare as ak

    items: list[dict[str, Any]] = []
    name: str | None = None

    try:
        df = ak.stock_news_em(symbol=code)
        if df is not None and not df.empty:
            for _, r in df.iterrows():
                title = str(r.get("新闻标题") or r.get("title") or "")
                pub = _isofy(r.get("发布时间") or r.get("publish_time"))
                if pub and not _within_days(pub, days):
                    continue
                summary = str(r.get("新闻内容") or title)
                items.append(
                    {
                        "title": _truncate(title, 80),
                        "publish_at": pub,
                        "type": "资讯",
                        "source": str(r.get("文章来源") or "东方财富"),
                        "summary": _truncate(summary, SUMMARY_MAX_CHARS),
                        "url": str(r.get("新闻链接") or ""),
                    }
                )
                if len(items) >= NEWS_MAX_ITEMS:
                    break
    except Exception as exc:  # noqa: BLE001
        logger.warning("stock_news_em(%s) 失败: %s", code, exc)

    # 公告：用巨潮网 stock_zh_a_disclosure_report_cninfo 作补充
    if len(items) < NEWS_MAX_ITEMS:
        try:
            disc = _fetch_disclosure(code, days)
            for d in disc:
                items.append(d)
                if len(items) >= NEWS_MAX_ITEMS:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning("公告查询失败 %s: %s", code, exc)

    # 试图反查名称
    try:
        info = ak.stock_individual_info_em(symbol=code)
        if info is not None and not info.empty:
            cols = list(info.columns)
            if "item" in cols and "value" in cols:
                m = dict(zip(info["item"].astype(str), info["value"]))
            else:
                m = dict(zip(info.iloc[:, 0].astype(str), info.iloc[:, 1]))
            v = m.get("股票简称") or m.get("名称")
            if v is not None and not (isinstance(v, float) and pd.isna(v)):
                name = str(v)
    except Exception:  # noqa: BLE001
        pass

    return {
        "code": code,
        "name": name,
        "items": items[:NEWS_MAX_ITEMS],
        "source": "akshare stock_news_em + disclosure_cninfo",
    }


def _fetch_disclosure(code: str, days: int) -> list[dict[str, Any]]:
    """巨潮网近 ``days`` 天公告. 失败返回空列表."""
    import akshare as ak

    today = datetime.now().date()
    start = today - timedelta(days=days)
    market = "沪深京"
    try:
        df = ak.stock_zh_a_disclosure_report_cninfo(
            symbol=code,
            market=market,
            start_date=start.strftime("%Y%m%d"),
            end_date=today.strftime("%Y%m%d"),
        )
    except TypeError:
        # AKShare 旧版本签名差异
        df = ak.stock_zh_a_disclosure_report_cninfo(symbol=code, market=market)
    if df is None or df.empty:
        return []

    out: list[dict[str, Any]] = []
    for _, r in df.iterrows():
        title = str(r.get("公告标题") or r.get("title") or "")
        pub = _isofy(r.get("公告时间") or r.get("公告日期"))
        if pub and not _within_days(pub, days):
            continue
        out.append(
            {
                "title": _truncate(title, 80),
                "publish_at": pub,
                "type": "公告",
                "source": "巨潮资讯",
                "summary": _truncate(title, SUMMARY_MAX_CHARS),
                "url": str(r.get("公告链接") or ""),
            }
        )
    return out


__all__ = [
    "fetch_company_financials",
    "fetch_company_info",
    "fetch_sector_news",
    "fetch_macro_news",
    "fetch_stock_news",
    "SUMMARY_MAX_CHARS",
    "NEWS_MAX_ITEMS",
    "FINANCIAL_MAX_PERIODS",
]
