"use client";

import { useQuery } from "@tanstack/react-query";
import { BarChart3, RefreshCcw } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { StockFinancialPeriod, StockFinancials } from "@/lib/types";
import { ErrorBanner, EmptyState, SectionSkeleton } from "@/components/domain/States";

/**
 * 最近 4 期核心财报指标表格（GET /api/market/stocks/{code}/financials）.
 *
 * 指标：营业收入(亿) / 归母净利润(亿) / 营收同比 / 利润同比 / EPS / ROE /
 *       销售毛利率 / 销售净利率
 * 同比指标使用红绿配色（>0 绿 / <0 红 / null 灰）.
 */
interface Props {
  code: string;
}

interface Row {
  key: keyof StockFinancialPeriod;
  label: string;
  /** 是否为同比指标（着色） */
  yoy?: boolean;
  /** 后缀（% 等） */
  suffix?: string;
  /** 显示小数位数 */
  digits?: number;
}

const ROWS: Row[] = [
  { key: "revenue_yi", label: "营业收入", suffix: "亿", digits: 2 },
  { key: "revenue_yoy_pct", label: "营收同比", yoy: true, suffix: "%", digits: 2 },
  { key: "net_profit_yi", label: "归母净利润", suffix: "亿", digits: 2 },
  { key: "net_profit_yoy_pct", label: "净利润同比", yoy: true, suffix: "%", digits: 2 },
  { key: "eps", label: "EPS", suffix: "", digits: 4 },
  { key: "roe_pct", label: "ROE", suffix: "%", digits: 2 },
  { key: "gross_margin_pct", label: "毛利率", suffix: "%", digits: 2 },
  { key: "net_margin_pct", label: "净利率", suffix: "%", digits: 2 },
];

export function StockFinancialsTable({ code }: Props) {
  const q = useQuery({
    queryKey: ["market", "stock", code, "financials"],
    queryFn: () => api<StockFinancials>(`/api/market/stocks/${code}/financials`),
    enabled: /^\d{6}$/.test(code),
    staleTime: 5 * 60_000,
  });

  return (
    <div className="border border-line-subtle bg-base">
      <div className="px-3 py-2 border-b border-line-subtle flex items-center justify-between">
        <div className="flex items-center gap-2">
          <BarChart3 className="w-3.5 h-3.5 text-ink-tertiary" strokeWidth={1.8} />
          <span className="mono text-[11.5px] text-ink-secondary tracking-wider">
            财报核心指标
          </span>
          {q.data?.latest_period && (
            <span className="mono text-[10.5px] text-ink-tertiary">
              · 最新 {q.data.latest_period}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => q.refetch()}
          disabled={q.isFetching}
          className="h-6 px-2 mono text-[10.5px] border border-line-subtle text-ink-tertiary hover:text-accent inline-flex items-center gap-1 disabled:opacity-50"
        >
          <RefreshCcw
            className={cn("w-3 h-3", q.isFetching && "animate-spin")}
            strokeWidth={1.8}
          />
          刷新
        </button>
      </div>

      <div className="p-2">
        {q.isLoading && <SectionSkeleton height={140} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {q.data && q.data.items.length === 0 && (
          <EmptyState title="暂无财报数据" description="可能尚未披露或代码非主板股票" />
        )}
        {q.data && q.data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full mono text-[11.5px] border-collapse">
              <thead>
                <tr className="text-ink-tertiary">
                  <th className="text-left font-normal py-1.5 px-2 border-b border-line-subtle">
                    指标
                  </th>
                  {q.data.items.map((p) => (
                    <th
                      key={p.period}
                      className="text-right font-normal py-1.5 px-2 border-b border-line-subtle whitespace-nowrap"
                    >
                      {p.period}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ROWS.map((row) => (
                  <tr key={row.key}>
                    <td className="py-1.5 px-2 text-ink-secondary border-b border-line-subtle/60">
                      {row.label}
                    </td>
                    {q.data!.items.map((p) => {
                      const raw = p[row.key];
                      const value = typeof raw === "number" ? raw : null;
                      return (
                        <td
                          key={p.period}
                          className={cn(
                            "text-right py-1.5 px-2 tabular-nums border-b border-line-subtle/60",
                            row.yoy ? yoyTone(value) : "text-ink-primary",
                          )}
                        >
                          {formatCell(value, row.digits ?? 2, row.suffix ?? "")}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function yoyTone(v: number | null): string {
  if (v == null) return "text-ink-tertiary";
  if (v > 0) return "text-up";
  if (v < 0) return "text-down";
  return "text-ink-secondary";
}

function formatCell(
  value: number | null,
  digits: number,
  suffix: string,
): string {
  if (value == null) return "—";
  return `${value.toFixed(digits)}${suffix}`;
}
