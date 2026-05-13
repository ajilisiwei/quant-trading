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


# 进程级缓存：board 名 → 成分股 set（一次拉满，全部股票共享）
# AKShare stock_board_concept_cons_em(name) 单次只能查一个板块；不同股票
# 都遍历全表是 O(N_concepts × M_stocks)，应该把全表预加载成 inverse index.
_CONCEPT_INDEX_CACHE: dict[str, set[str]] | None = None
_CONCEPT_INDEX_BUILT_AT: float = 0.0
_CONCEPT_INDEX_TTL_SEC: float = 24 * 3600  # 24h
# 反查最多扫描的板块数（按热度排序的前 N 个，控制单次请求总耗时）
_CONCEPT_LOOKUP_MAX_BOARDS = 40
# 单个板块成分查询超时跳过（避免单板块卡死整轮）
_CONCEPT_PER_BOARD_TIMEOUT_SEC = 3.0


def _build_concept_index() -> dict[str, set[str]]:
    """预扫前 N 个概念板块，构建 ``board_name -> {code1, code2, ...}`` 索引.

    一次扫描的所有股票共享，且 24h 内复用。worst case 一次扫 40 板块 ~10s，
    比 N 只股票 × 80 板块（30s × N）快得多.
    """
    import time
    import akshare as ak

    index: dict[str, set[str]] = {}
    try:
        all_concepts = ak.stock_board_concept_name_em()
    except Exception:  # noqa: BLE001
        return index
    if all_concepts is None or all_concepts.empty:
        return index
    name_col = "板块名称" if "板块名称" in all_concepts.columns else all_concepts.columns[0]
    deadline_total = time.monotonic() + 30.0  # 总预算 30 秒，超时直接停
    for name in all_concepts[name_col].head(_CONCEPT_LOOKUP_MAX_BOARDS):
        if time.monotonic() > deadline_total:
            logger.warning("_build_concept_index 超时 30s，已扫 %d 个板块", len(index))
            break
        try:
            cons = ak.stock_board_concept_cons_em(symbol=str(name))
            if cons is None or cons.empty:
                continue
            code_col = "代码" if "代码" in cons.columns else cons.columns[0]
            index[str(name)] = set(cons[code_col].astype(str).tolist())
        except Exception:  # noqa: BLE001
            continue
    return index


def _resolve_concepts_for_code(code: str) -> list[str]:
    """O(1) 反查 ``code`` 所在的概念板块（基于全局倒排索引）.

    - 第一次调用预扫前 ``_CONCEPT_LOOKUP_MAX_BOARDS`` 个板块（~10s）
    - 此后 24h 内同进程所有股票共享同一个 index → 几乎零开销
    - 即使外层 JSONCache(company_info) 还没命中，也比之前的 N×80 调用快得多
    """
    global _CONCEPT_INDEX_CACHE, _CONCEPT_INDEX_BUILT_AT
    import time

    now = time.monotonic()
    if (
        _CONCEPT_INDEX_CACHE is None
        or now - _CONCEPT_INDEX_BUILT_AT > _CONCEPT_INDEX_TTL_SEC
    ):
        _CONCEPT_INDEX_CACHE = _build_concept_index()
        _CONCEPT_INDEX_BUILT_AT = now

    return [name for name, codes in _CONCEPT_INDEX_CACHE.items() if code in codes]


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


# ====================================================================== #
# Sprint 18 · 板块热点 / 业绩预告 / 公告分类 (AI 问股第二批工具)
# ====================================================================== #
HOT_SECTORS_DEFAULT_TOP = 10
ANNOUNCEMENT_MAX_ITEMS = 30


# 公告分类映射 —— 把东财 / 巨潮的细分类目折叠成 7 个交易员关心的大类
# 关键字按"类目从高到低优先级"排，第一个命中即归类（避免「股东大会决议」错判到股东变动）
_ANNOUNCE_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "财报",
        (
            "年度报告", "半年度报告", "季度报告", "业绩快报", "业绩预告",
            "财务报告", "披露报表", "审计报告", "财务报表",
        ),
    ),
    (
        "分红配股",
        (
            "利润分配", "分红", "权益分派", "送转", "送股", "配股", "增发",
            "可转债", "股权激励", "回购股份", "股份回购",
        ),
    ),
    (
        "股东变动",
        (
            "减持", "增持", "持股变动", "解禁", "限售", "股东户数",
            "股东减持", "股东增持", "权益变动",
        ),
    ),
    (
        "重大事项",
        (
            "停牌", "复牌", "ST", "退市", "重大资产", "收购", "重组",
            "控股权", "实际控制人", "诉讼", "仲裁", "破产", "处罚", "举报",
            "重大合同", "募投项目",
        ),
    ),
    (
        "人事变动",
        (
            "人事", "任免", "聘任", "辞职", "选举", "高管", "独立董事",
            "董事会", "监事会", "监事", "总经理", "董事长",
        ),
    ),
    (
        "调研活动",
        ("调研", "投资者关系", "路演", "业绩说明会"),
    ),
)


def _classify_announcement(notice_type: str, title: str) -> str:
    """把公告标题/类型归到 7 大类。无匹配 → '其他'."""
    hay = f"{notice_type or ''} {title or ''}"
    for category, kws in _ANNOUNCE_CATEGORY_RULES:
        if any(k in hay for k in kws):
            return category
    return "其他"


# ---------------------------------------------------------------------- #
# Tool 6: 全市场板块热点（行业 + 概念）
# ---------------------------------------------------------------------- #
def fetch_hot_sectors(kind: str = "both", top: int = HOT_SECTORS_DEFAULT_TOP) -> dict[str, Any]:
    """全市场板块涨跌排行 + 龙头股.

    :param kind: ``"industry"`` 行业板块 / ``"concept"`` 概念板块 / ``"both"``
    :param top: 每个板块取 top N 涨幅 + bottom N 跌幅
    :returns: ``{"industry": {top, bottom}, "concept": {top, bottom}, ...}``
    """
    import akshare as ak

    top = max(3, min(int(top or HOT_SECTORS_DEFAULT_TOP), 30))
    out: dict[str, Any] = {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source": "akshare/stock_board_*_em",
    }

    fetchers: list[tuple[str, str, Any]] = []
    if kind in ("industry", "both"):
        fetchers.append(("industry", "行业", ak.stock_board_industry_name_em))
    if kind in ("concept", "both"):
        fetchers.append(("concept", "概念", ak.stock_board_concept_name_em))

    for key, label, fn in fetchers:
        try:
            df = fn()
        except Exception as exc:  # noqa: BLE001
            logger.warning("板块拉取失败 kind=%s: %s", key, exc)
            out[key] = {"label": label, "error": str(exc)[:120], "top": [], "bottom": []}
            continue
        if df is None or df.empty:
            out[key] = {"label": label, "top": [], "bottom": []}
            continue
        # AKShare 字段：板块名称 / 涨跌幅 / 总市值 / 上涨家数 / 下跌家数 / 领涨股票 / 领涨股票-涨跌幅
        # 不同版本略有差异，做柔性映射
        cols = list(df.columns)

        def _col(*candidates: str) -> str | None:
            for c in candidates:
                if c in cols:
                    return c
            return None

        c_name = _col("板块名称", "名称")
        c_chg = _col("涨跌幅", "涨幅")
        c_leader = _col("领涨股票", "龙头股")
        c_leader_chg = _col("领涨股票-涨跌幅", "领涨股票涨跌幅")
        c_up_n = _col("上涨家数")
        c_down_n = _col("下跌家数")
        c_amount = _col("总市值", "成交额")
        if not c_name or not c_chg:
            out[key] = {"label": label, "raw_cols": cols[:8], "top": [], "bottom": []}
            continue

        def _row_to_item(r: pd.Series) -> dict[str, Any]:
            return {
                "name": str(r.get(c_name)),
                "change_pct": _safe_float(r.get(c_chg)),
                "leader_stock": str(r.get(c_leader) or "") if c_leader else None,
                "leader_change_pct": (
                    _safe_float(r.get(c_leader_chg)) if c_leader_chg else None
                ),
                "up_count": _safe_int(r.get(c_up_n)) if c_up_n else None,
                "down_count": _safe_int(r.get(c_down_n)) if c_down_n else None,
            }

        df = df.copy()
        df["_chg"] = df[c_chg].apply(_safe_float)
        df = df.dropna(subset=["_chg"])
        df_sorted = df.sort_values("_chg", ascending=False)
        out[key] = {
            "label": label,
            "total_count": int(len(df_sorted)),
            "top": [_row_to_item(r) for _, r in df_sorted.head(top).iterrows()],
            "bottom": [_row_to_item(r) for _, r in df_sorted.tail(top).iloc[::-1].iterrows()],
        }

    # 资金流补一份（best-effort，失败忽略）
    try:
        flow_df = ak.stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流")
        if flow_df is not None and not flow_df.empty:
            cols = list(flow_df.columns)
            c_name = "名称" if "名称" in cols else cols[1] if len(cols) > 1 else None
            c_in = next(
                (c for c in cols if "净流入" in c and ("额" in c or "亿" in c or "金额" in c)),
                None,
            )
            if c_name and c_in:
                flow_df = flow_df.copy()
                flow_df["_in"] = flow_df[c_in].apply(_safe_float)
                flow_df = flow_df.dropna(subset=["_in"]).sort_values("_in", ascending=False)
                out["money_flow_top"] = [
                    {
                        "name": str(r[c_name]),
                        "net_inflow": float(r["_in"]),
                        "field": c_in,
                    }
                    for _, r in flow_df.head(top).iterrows()
                ]
    except Exception as exc:  # noqa: BLE001
        logger.debug("板块资金流可选项跳过: %s", exc)

    return out


def _safe_float(v: Any) -> float | None:
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _safe_int(v: Any) -> int | None:
    f = _safe_float(v)
    return int(f) if f is not None else None


# ---------------------------------------------------------------------- #
# Tool 7: 业绩预告 + 业绩快报（重大事件，财报中最敏感）
# ---------------------------------------------------------------------- #
_QUARTER_END_DATES_BY_MONTH = {
    1: "1231", 2: "1231", 3: "1231", 4: "0331",
    5: "0331", 6: "0331", 7: "0630", 8: "0630",
    9: "0630", 10: "0930", 11: "0930", 12: "0930",
}


def _latest_disclosed_period() -> str:
    """返回当下"已经能拉到预告/快报"的最近一个季度末，格式 YYYYMMDD.

    A 股一季报最迟 4/30 披露，半年报 8/31，三季报 10/31，年报次年 4/30；
    用 _QUARTER_END_DATES_BY_MONTH 的近似映射避免拉空表。
    """
    now = datetime.now()
    md = _QUARTER_END_DATES_BY_MONTH[now.month]
    year = now.year if md != "1231" or now.month == 1 else now.year - 1
    if md == "1231" and now.month == 1:
        year = now.year - 1
    return f"{year}{md}"


def fetch_earnings_forecast(
    code: str | None = None,
    period: str | None = None,
) -> dict[str, Any]:
    """拉取最近一期的 业绩预告 + 业绩快报.

    :param code: 6 位股票代码（可选）；不传 = 全市场
    :param period: ``YYYYMMDD`` 季度末（可选）；不传 = 自动推断最近一期
    :returns: ``{"period", "forecasts": [...], "flash_reports": [...], ...}``
    """
    import akshare as ak

    period = period or _latest_disclosed_period()
    out: dict[str, Any] = {
        "period": period,
        "code": code,
        "forecasts": [],
        "flash_reports": [],
        "source": "akshare/stock_yjyg_em + stock_yjkb_em",
    }

    # 业绩预告 stock_yjyg_em(date='YYYYMMDD')
    try:
        df = ak.stock_yjyg_em(date=period)
        if df is not None and not df.empty:
            if code:
                df = df[df.get("股票代码", pd.Series(dtype=str)).astype(str) == code]
            for _, r in df.head(40 if not code else 10).iterrows():
                out["forecasts"].append(
                    {
                        "code": str(r.get("股票代码") or ""),
                        "name": str(r.get("股票简称") or ""),
                        "indicator": str(r.get("预测指标") or ""),
                        "type": str(r.get("预告类型") or ""),  # 略增/预增/预减/扭亏/首亏/续亏
                        "change_pct": _safe_float(r.get("业绩变动幅度")),
                        "change_text": _truncate(str(r.get("业绩变动") or ""), 80),
                        "reason": _truncate(str(r.get("业绩变动原因") or ""), 200),
                        "publish_at": _isofy(r.get("公告日期")),
                    }
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("业绩预告拉取失败 period=%s: %s", period, exc)
        out["forecasts_error"] = str(exc)[:120]

    # 业绩快报 stock_yjkb_em(date='YYYYMMDD')
    try:
        df = ak.stock_yjkb_em(date=period)
        if df is not None and not df.empty:
            if code:
                df = df[df.get("股票代码", pd.Series(dtype=str)).astype(str) == code]
            for _, r in df.head(40 if not code else 10).iterrows():
                out["flash_reports"].append(
                    {
                        "code": str(r.get("股票代码") or ""),
                        "name": str(r.get("股票简称") or ""),
                        "revenue_yi": _safe_float(r.get("营业收入-营业收入") or r.get("营业收入")),
                        "revenue_yoy_pct": _safe_float(
                            r.get("营业收入-去年同期") or r.get("营业收入-同比增长")
                        ),
                        "net_profit_yi": _safe_float(
                            r.get("净利润-净利润") or r.get("净利润")
                        ),
                        "net_profit_yoy_pct": _safe_float(
                            r.get("净利润-同比增长") or r.get("净利润-去年同期")
                        ),
                        "publish_at": _isofy(r.get("公告日期") or r.get("最新公告日期")),
                    }
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("业绩快报拉取失败 period=%s: %s", period, exc)
        out["flash_reports_error"] = str(exc)[:120]

    return out


# ---------------------------------------------------------------------- #
# Tool 8: 个股重大公告（按 7 大类分类）
# ---------------------------------------------------------------------- #
def fetch_stock_announcements(
    code: str,
    days: int = 30,
    category: str | None = None,
) -> dict[str, Any]:
    """近 N 天个股公告，按类别分桶 + 高亮重大事项.

    数据源优先级：
        1. 巨潮 ``stock_zh_a_disclosure_report_cninfo``（带"公告时间"，最权威）
        2. 东财 ``stock_notice_report``（每日全市场，反向过滤 code，作为补充）

    :param code: 6 位股票代码
    :param days: 回溯天数（1-180，默认 30）
    :param category: 仅返回某一类（财报/分红配股/股东变动/重大事项/人事变动/调研活动/其他）
    """
    import akshare as ak

    days = max(1, min(int(days or 30), 180))
    today = datetime.now().date()
    start = today - timedelta(days=days)

    items: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    # 1. 巨潮 cninfo —— per-stock 接口，1 次调用即完整覆盖近 N 天，是首选
    try:
        try:
            df = ak.stock_zh_a_disclosure_report_cninfo(
                symbol=code,
                market="沪深京",
                start_date=start.strftime("%Y%m%d"),
                end_date=today.strftime("%Y%m%d"),
            )
        except TypeError:
            df = ak.stock_zh_a_disclosure_report_cninfo(symbol=code, market="沪深京")
        if df is not None and not df.empty:
            for _, r in df.iterrows():
                title = str(r.get("公告标题") or r.get("title") or "").strip()
                if not title or title in seen_titles:
                    continue
                pub = _isofy(r.get("公告时间") or r.get("公告日期"))
                if pub and not _within_days(pub, days):
                    continue
                ntype = str(r.get("公告类型") or r.get("分类") or "").strip()
                cat = _classify_announcement(ntype, title)
                items.append(
                    {
                        "title": _truncate(title, 100),
                        "publish_at": pub,
                        "notice_type_raw": ntype or None,
                        "category": cat,
                        "source": "巨潮资讯",
                        "url": str(r.get("公告链接") or ""),
                    }
                )
                seen_titles.add(title)
    except Exception as exc:  # noqa: BLE001
        logger.warning("巨潮公告失败 %s: %s", code, exc)

    # 2. 东财 stock_notice_report —— 全市场按日期，单次返回 ~400 行，14 天循环
    #    + 全市场过滤到单股 → 极慢（30-60s）。仅在 cninfo 完全没数据时作兜底，
    #    且只回溯最近 3 天避免拖死 LLM 工具调用 / uvicorn 连接.
    if not items:
        try:
            for d in range(0, min(days, 3)):
                day = (today - timedelta(days=d)).strftime("%Y%m%d")
                try:
                    df = ak.stock_notice_report(symbol="全部", date=day)
                except Exception:  # noqa: BLE001
                    continue
                if df is None or df.empty:
                    continue
                code_col = "代码" if "代码" in df.columns else df.columns[0]
                df = df[df[code_col].astype(str) == code]
                if df.empty:
                    continue
                for _, r in df.iterrows():
                    title = str(r.get("公告标题") or "").strip()
                    if not title or title in seen_titles:
                        continue
                    pub = _isofy(r.get("公告日期"))
                    ntype = str(r.get("公告类型") or "").strip()
                    cat = _classify_announcement(ntype, title)
                    items.append(
                        {
                            "title": _truncate(title, 100),
                            "publish_at": pub,
                            "notice_type_raw": ntype or None,
                            "category": cat,
                            "source": "东方财富",
                            "url": str(r.get("网址") or ""),
                        }
                    )
                    seen_titles.add(title)
                    if len(items) >= ANNOUNCEMENT_MAX_ITEMS:
                        break
                if len(items) >= ANNOUNCEMENT_MAX_ITEMS:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning("东财公告兜底失败 %s: %s", code, exc)

    # 排序 + 类别筛选
    items.sort(key=lambda x: x.get("publish_at") or "", reverse=True)
    if category:
        items = [it for it in items if it["category"] == category]

    # 按类别聚合，便于 LLM / 前端区分
    by_category: dict[str, int] = {}
    for it in items:
        by_category[it["category"]] = by_category.get(it["category"], 0) + 1

    return {
        "code": code,
        "days": days,
        "category_filter": category,
        "items": items[:ANNOUNCEMENT_MAX_ITEMS],
        "by_category": by_category,
        "source": "akshare disclosure_cninfo + notice_report",
    }


# ---------------------------------------------------------------------- #
# 板块多窗口资金流（行业 / 概念 × 今日 / 5日 / 10日）
# ---------------------------------------------------------------------- #
SECTOR_FLOW_MAX_ITEMS = 50

# UI 上 window 文案 → AKShare indicator 入参
_WINDOW_MAP: dict[str, str] = {
    "today": "今日",
    "5d": "5日",
    "10d": "10日",
}
# UI kind → AKShare sector_type 入参
_KIND_MAP: dict[str, str] = {
    "industry": "行业资金流",
    "concept": "概念资金流",
}


# ---------------------------------------------------------------------- #
# 两源统一返回 schema
# ---------------------------------------------------------------------- #
# 顶层字段：
#   as_of / kind / window / total_count / items / source / degraded
#   - source:   "east_money" | "sina"
#   - degraded: True 表示数据有缺失（仅 today、净流入字段为 None 等），
#               下游须据此跳过快照入库 / 显示降级提示 / 缩短缓存 TTL
# items 行字段：
#   name / change_pct / net_inflow_yi / main_inflow_pct / turnover_yi
#   / leader_inflow_stock
#   - net_inflow_yi:   东财提供，Sina 没有 → None
#   - main_inflow_pct: 同上
#   - turnover_yi:     Sina 提供（总成交额，单位亿）；东财此接口无此字段
#                      → None
#
# 两源因为输入语义不同，排序基准也不同：
#   - 东财：按 net_inflow_yi DESC（资金视角）
#   - Sina：按 change_pct DESC（涨跌视角；Sina 没净流入）
# ---------------------------------------------------------------------- #


# name → code 反查（用 data.stock_names 全 A 名册），24h cache 命中即取
# Sector 接口返回的龙头股只有名称，前端要跳 K 线需要 6 位 code。
_NAME_TO_CODE_CACHE: dict[str, str] | None = None


def _name_to_code(name: str | None) -> str | None:
    """O(1) 反查股票代码；失败返回 None（前端会退化为纯文本展示）."""
    global _NAME_TO_CODE_CACHE
    if not name:
        return None
    name = name.strip()
    if not name:
        return None
    if _NAME_TO_CODE_CACHE is None:
        try:
            from data.stock_names import get_name_map

            forward = get_name_map() or {}
            _NAME_TO_CODE_CACHE = {
                str(n).strip(): str(c) for c, n in forward.items() if n
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("build name→code map failed: %s", exc)
            _NAME_TO_CODE_CACHE = {}
    return _NAME_TO_CODE_CACHE.get(name)


def _empty_sector_response(
    kind: str,
    window: str,
    *,
    source: str,
    degraded: bool,
    error: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """统一空响应构造器，保证两源 schema 一致."""
    out: dict[str, Any] = {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "kind": kind,
        "window": window,
        "total_count": 0,
        "items": [],
        "source": source,
        "degraded": degraded,
    }
    if error:
        out["error"] = error
    out.update(extra)
    return out


def _fetch_sector_flow_fallback_sina(
    kind: str,
    window: str,
    top: int,
) -> dict[str, Any]:
    """东财不可用时的 Sina 兜底方案。

    限制：

    1. ``ak.stock_sector_spot`` 只有实时快照（无 5d/10d）。
       → ``window != "today"`` 直接返回空 + error，**不假装拿到 5d/10d**.
    2. 无主力净流入字段。
       → 行内 ``net_inflow_yi=None / main_inflow_pct=None``，
       把成交额放进新增的 ``turnover_yi``，让 UI 自己决定如何显示。

    所有响应 ``degraded=True``，下游可据此跳过快照入库。
    """
    if window != "today":
        return _empty_sector_response(
            kind, window,
            source="sina",
            degraded=True,
            error=f"新浪源不支持 {window} 窗口（仅 today 可用）",
        )

    import akshare as ak

    indicator = {"industry": "新浪行业", "concept": "概念"}.get(kind, "新浪行业")
    try:
        df = ak.stock_sector_spot(indicator=indicator)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Sina fallback also failed kind=%s: %s", kind, exc)
        return _empty_sector_response(
            kind, window,
            source="sina", degraded=True,
            error=f"Sina 调用失败: {exc!s}",
        )

    if df is None or df.empty:
        return _empty_sector_response(
            kind, window,
            source="sina", degraded=True,
            error="Sina 返回空数据集",
        )

    cols = list(df.columns)
    c_name, c_chg, c_volume, c_leader = "板块", "涨跌幅", "总成交额", "股票名称"
    if c_name not in cols or c_chg not in cols:
        return _empty_sector_response(
            kind, window,
            source="sina", degraded=True,
            error="Sina 列结构异常",
            raw_cols=cols[:12],
        )

    df = df.copy()
    df["_chg"] = df[c_chg].apply(_safe_float)
    # Sina 没净流入，排序基准退化为涨跌幅
    df = df.dropna(subset=["_chg"]).sort_values("_chg", ascending=False).head(top)

    items: list[dict[str, Any]] = []
    for _, r in df.iterrows():
        turnover = _safe_float(r.get(c_volume))
        leader_name = str(r.get(c_leader, "")) or None
        items.append({
            "name": str(r.get(c_name, "")),
            "change_pct": _safe_float(r.get(c_chg)),
            "net_inflow_yi": None,
            "main_inflow_pct": None,
            "turnover_yi": (
                round(turnover / 1e8, 2) if turnover is not None else None
            ),
            "leader_inflow_stock": leader_name,
            "leader_inflow_code": _name_to_code(leader_name),
        })

    return {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "kind": kind,
        "window": window,
        "total_count": int(len(df)),
        "items": items,
        "source": "sina",
        "degraded": True,
    }


def fetch_sector_flow_rank(
    kind: str = "industry",
    window: str = "today",
    top: int = SECTOR_FLOW_MAX_ITEMS,
) -> dict[str, Any]:
    """板块资金流排名（行业 / 概念 × 今日 / 5日 / 10日）.

    主源：东财 ``ak.stock_sector_fund_flow_rank``（主力净流入维度，含历史窗口）.
    兜底：东财 push2 ConnectionError 时降级到 Sina ``stock_sector_spot``.

    两源统一返回 shape（见模块顶部注释），通过 ``source`` / ``degraded``
    顶层字段 + ``turnover_yi`` 行字段消化语义差异：

    .. code-block:: python

       {
         "as_of": "2026-05-13 11:00",
         "kind": "industry", "window": "today",
         "source": "east_money" | "sina",
         "degraded": False | True,        # True 表示数据有缺失
         "total_count": 86,
         "items": [
           {
             "name": "白酒",
             "change_pct": 2.3,
             "net_inflow_yi": 15.6,       # 东财: 主力净流入(亿)；Sina: None
             "main_inflow_pct": 1.2,      # 东财: 主力占比%；Sina: None
             "turnover_yi": None,         # 东财: None；Sina: 成交额(亿)
             "leader_inflow_stock": "贵州茅台",
           }
         ]
       }
    """  # noqa: E501
    if kind not in _KIND_MAP:
        raise ValueError(f"非法 kind: {kind!r}（仅 industry / concept）")
    if window not in _WINDOW_MAP:
        raise ValueError(f"非法 window: {window!r}（仅 today / 5d / 10d）")

    import akshare as ak
    import requests as _requests

    top = max(5, min(int(top or SECTOR_FLOW_MAX_ITEMS), 100))
    indicator = _WINDOW_MAP[window]
    sector_type = _KIND_MAP[kind]

    try:
        df = ak.stock_sector_fund_flow_rank(indicator=indicator, sector_type=sector_type)
    except _requests.exceptions.ConnectionError:
        logger.warning(
            "East Money push2 unreachable kind=%s window=%s → Sina fallback",
            kind, window,
        )
        return _fetch_sector_flow_fallback_sina(kind=kind, window=window, top=top)

    if df is None or df.empty:
        return _empty_sector_response(
            kind, window, source="east_money", degraded=False,
        )

    cols = list(df.columns)
    win_label = indicator  # "今日" / "5日" / "10日"

    def _col(*candidates: str) -> str | None:
        for c in candidates:
            if c in cols:
                return c
        return None

    c_name = _col("名称", "板块名称")
    c_chg = _col(f"{win_label}涨跌幅", "涨跌幅")
    c_in = _col(
        f"{win_label}主力净流入-净额",
        "主力净流入-净额",
        f"{win_label}主力净流入净额",
    )
    c_in_pct = _col(
        f"{win_label}主力净流入-净占比",
        "主力净流入-净占比",
        f"{win_label}主力净流入净占比",
    )
    c_leader = _col(
        f"{win_label}主力净流入最大股",
        "主力净流入最大股",
        f"{win_label}领涨股票",
        "领涨股票",
    )

    if not c_name or not c_in:
        return _empty_sector_response(
            kind, window,
            source="east_money", degraded=False,
            error="未识别 AKShare 列结构（名称 / 主力净流入-净额）",
            raw_cols=cols[:12],
        )

    df = df.copy()
    df["_in"] = df[c_in].apply(_safe_float)
    # 东财按主力净流入额 DESC 排序（资金视角）
    df = df.dropna(subset=["_in"]).sort_values("_in", ascending=False).head(top)

    items: list[dict[str, Any]] = []
    for _, r in df.iterrows():
        in_yuan = _safe_float(r.get(c_in))
        in_yi = round(in_yuan / 1e8, 2) if in_yuan is not None else None
        leader_name = (
            (str(r.get(c_leader)).strip() or None) if c_leader else None
        )
        items.append({
            "name": str(r.get(c_name)),
            "change_pct": _safe_float(r.get(c_chg)) if c_chg else None,
            "net_inflow_yi": in_yi,
            "main_inflow_pct": _safe_float(r.get(c_in_pct)) if c_in_pct else None,
            "turnover_yi": None,
            "leader_inflow_stock": leader_name,
            "leader_inflow_code": _name_to_code(leader_name),
        })

    return {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "kind": kind,
        "window": window,
        "total_count": int(len(df)),
        "items": items,
        "source": "east_money",
        "degraded": False,
    }


__all__ = [
    "fetch_company_financials",
    "fetch_company_info",
    "fetch_sector_news",
    "fetch_macro_news",
    "fetch_stock_news",
    "fetch_hot_sectors",
    "fetch_sector_flow_rank",
    "fetch_earnings_forecast",
    "fetch_stock_announcements",
    "SUMMARY_MAX_CHARS",
    "NEWS_MAX_ITEMS",
    "FINANCIAL_MAX_PERIODS",
    "ANNOUNCEMENT_MAX_ITEMS",
    "SECTOR_FLOW_MAX_ITEMS",
]
