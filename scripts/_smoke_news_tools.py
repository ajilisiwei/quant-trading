"""Sprint 16-B 端到端冒烟脚本：真打 AKShare，把 5 个工具走一遍.

不进单测套件 (依赖网络 + AKShare 服务可用性). 手动跑::

    .venv/bin/python -m scripts._smoke_news_tools

输出每个工具的关键字段 + 长度 + 缓存命中验证.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("smoke")


def _hr(title: str) -> None:
    print(f"\n{'=' * 70}\n{title}\n{'=' * 70}")


def _show(label: str, payload: dict, keys: list[str] | None = None) -> None:
    print(f"\n[{label}]")
    if "error" in payload:
        print(f"  ❌ ERROR: {payload['error']} (source={payload.get('source')})")
        return
    if keys:
        for k in keys:
            v = payload.get(k)
            if isinstance(v, list):
                print(f"  {k}: [{len(v)} items]")
                for it in v[:3]:
                    print(f"    - {json.dumps(it, ensure_ascii=False)[:160]}")
                if len(v) > 3:
                    print(f"    … +{len(v) - 3} more")
            else:
                print(f"  {k}: {v}")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:1000])


def main() -> int:
    # 用一个独立的 cache 目录避免污染本地真实 cache
    tmp = Path("/tmp") / f"qt_smoke_{int(time.time())}"
    tmp.mkdir(parents=True, exist_ok=True)
    print(f"使用临时缓存目录: {tmp}")

    from data.cache import JSONCache
    from llm.tools import handlers as h

    h._FINANCIALS_CACHE = JSONCache("financials", ttl_seconds=4 * 3600, root=tmp)
    h._INFO_CACHE = JSONCache("company_info", ttl_seconds=24 * 3600, root=tmp)
    h._SECTOR_NEWS_CACHE = JSONCache("sector_news", ttl_seconds=30 * 60, root=tmp)
    h._MACRO_NEWS_CACHE = JSONCache("macro_news", ttl_seconds=60 * 60, root=tmp)
    h._STOCK_NEWS_CACHE = JSONCache("stock_news", ttl_seconds=60 * 60, root=tmp)

    failures: list[str] = []

    # 1. financials
    _hr("Tool 1: get_company_financials(600519 茅台)")
    t0 = time.perf_counter()
    r = h.get_company_financials({"code": "600519"})
    elapsed = time.perf_counter() - t0
    print(f"  耗时: {elapsed:.2f}s")
    _show("financials", r, keys=["code", "latest_period", "items", "source"])
    if "error" in r or not r.get("items"):
        failures.append("financials 没拿到数据")

    # 缓存命中验证
    t0 = time.perf_counter()
    h.get_company_financials({"code": "600519"})
    cached_elapsed = time.perf_counter() - t0
    print(f"  二次调用 (应走缓存): {cached_elapsed:.4f}s")
    if cached_elapsed > 0.05:
        failures.append(f"financials 二次调用未走缓存 ({cached_elapsed:.3f}s)")

    # 2. company_info（注意：概念查询要遍历前 80 个板块，可能 30+s）
    _hr("Tool 2: get_company_info(002245 蔚蓝锂芯) — 注意：概念查询较慢")
    t0 = time.perf_counter()
    r = h.get_company_info({"code": "002245"})
    elapsed = time.perf_counter() - t0
    print(f"  耗时: {elapsed:.2f}s")
    _show("info", r, keys=["code", "name", "industry", "concepts",
                           "market_cap_yi", "list_date", "source"])
    if "error" in r:
        failures.append("info ERROR")
    elif not r.get("name"):
        failures.append("info 未拿到 name")

    # 3. sector_news
    _hr("Tool 3: get_sector_news(白酒, 7)")
    t0 = time.perf_counter()
    r = h.get_sector_news({"sector": "白酒", "days": 7})
    print(f"  耗时: {time.perf_counter() - t0:.2f}s")
    _show("sector_news", r, keys=["sector", "days", "items", "source"])
    if "error" in r:
        failures.append("sector_news ERROR")

    # 4. macro_news
    _hr("Tool 4: get_macro_news(policy, 7)")
    t0 = time.perf_counter()
    r = h.get_macro_news({"category": "policy", "days": 7})
    print(f"  耗时: {time.perf_counter() - t0:.2f}s")
    _show("macro_news", r, keys=["category", "days", "items", "source"])
    if "error" in r:
        failures.append("macro_news ERROR")

    # 5. stock_news
    _hr("Tool 5: get_stock_news(600519, 7)")
    t0 = time.perf_counter()
    r = h.get_stock_news({"code": "600519", "days": 7})
    print(f"  耗时: {time.perf_counter() - t0:.2f}s")
    _show("stock_news", r, keys=["code", "name", "items", "source"])
    if "error" in r:
        failures.append("stock_news ERROR")

    # 6. dispatcher 校验
    _hr("Dispatcher: 通过 execute_tool 走一遍参数校验")
    from llm.provider.base import ToolCall
    from llm.tools.registry import execute_tool, ALL_TOOLS

    print(f"  注册工具数: {len(ALL_TOOLS)} (期望 20)")
    if len(ALL_TOOLS) != 20:
        failures.append(f"工具总数 {len(ALL_TOOLS)} != 20")

    cases = [
        # 非法 code 应被 schema 校验拦截
        (ToolCall(id="x", name="get_company_financials", arguments={"code": "abc"}), True),
        (ToolCall(id="x", name="get_company_financials", arguments={}), True),
        # 非法 category
        (ToolCall(id="x", name="get_macro_news", arguments={"category": "weather"}),
         True),
        # 缺 sector
        (ToolCall(id="x", name="get_sector_news", arguments={}), True),
    ]
    for call, expect_err in cases:
        result = execute_tool(call)
        got_err = "error" in result
        ok = got_err == expect_err
        status = "✅" if ok else "❌"
        print(f"  {status} {call.name}({call.arguments}) → "
              f"{'error' if got_err else 'ok'}")
        if not ok:
            failures.append(f"dispatcher case {call.name} {call.arguments}")

    _hr("结果汇总")
    if failures:
        print("❌ 失败项:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("✅ 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
