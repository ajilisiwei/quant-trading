"use client";

import Link from "next/link";
import { cn } from "@/lib/cn";

interface Props {
  code: string;
  name?: string | null;
  /** "code" = 仅展示代码（mono），"name" = 仅展示名称，"both" = 同行两列 */
  show?: "code" | "name" | "both";
  /** 跳转后停留的 tab，默认 "detail"（K 线） */
  tab?: "watchlist" | "cached" | "detail";
  className?: string;
  /** 自定义文本（如带 padding 的表格单元格） */
  children?: React.ReactNode;
  /** 关闭点击行为，纯展示（用于「自己已是股票详情页」时避免循环） */
  disabled?: boolean;
  /** K 线高亮日期 ``YYYY-MM-DD``（从信号 / 成交流水跳过来时标注触发日） */
  highlightDate?: string | null;
  /** highlight marker 的标签（如 ``BUY`` / ``SELL``） */
  highlightLabel?: string;
}

/**
 * 股票代码 / 名称统一跳转到 K 线详情。
 * 目标 URL: ``/market?code=600519&tab=detail``。
 *
 * Market 页会读取 ``?code=`` 与 ``?tab=`` 参数同步内部状态，从而把页面
 * 直接打开在该股票的 K 线 tab。
 */
export function StockLink({
  code,
  name,
  show = "code",
  tab = "detail",
  className,
  children,
  disabled = false,
  highlightDate,
  highlightLabel,
}: Props) {
  const text =
    children ??
    (show === "name" ? (name || code) : show === "both" ? code : code);

  if (disabled || !code) {
    return <span className={className}>{text}</span>;
  }

  const params = new URLSearchParams({ code, tab });
  if (highlightDate) {
    params.set("highlight", highlightDate);
    if (highlightLabel) params.set("hl_label", highlightLabel);
  }

  return (
    <Link
      href={`/market?${params.toString()}`}
      prefetch={false}
      className={cn(
        "hover:text-accent hover:underline underline-offset-2 decoration-dotted decoration-line-strong transition-colors",
        className,
      )}
      aria-label={`查看 ${code} ${name || ""} K 线${highlightDate ? `（${highlightDate}）` : ""}`}
    >
      {text}
    </Link>
  );
}
