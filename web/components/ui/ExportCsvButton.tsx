"use client";

import { Download } from "lucide-react";
import { downloadCsv, type CsvRow } from "@/lib/csv";
import { cn } from "@/lib/cn";

/**
 * 通用 CSV 导出按钮 —— 把 ``rows`` 一键下载为 ``<filename>.csv``.
 *
 * 用法：
 *
 *   <ExportCsvButton
 *     rows={equityCurve.map(p => ({ date: p.date, value: p.value }))}
 *     filename={`equity_${accountName}_${range}`}
 *   />
 */
export function ExportCsvButton({
  rows,
  filename,
  columns,
  label = "导出 CSV",
  size = "sm",
  className,
  disabled,
}: {
  rows: CsvRow[];
  filename: string;
  /** 显式列顺序；省略 = 用第一行的 keys */
  columns?: string[];
  label?: string;
  size?: "sm" | "md";
  className?: string;
  disabled?: boolean;
}) {
  const isDisabled = disabled || rows.length === 0;
  return (
    <button
      type="button"
      onClick={() => downloadCsv(rows, filename, columns)}
      disabled={isDisabled}
      title={isDisabled ? "无数据可导出" : `下载 ${rows.length} 行为 ${filename}.csv`}
      className={cn(
        "inline-flex items-center gap-1.5 mono border border-line-subtle text-ink-tertiary",
        "hover:border-line hover:text-ink-secondary transition-colors disabled:opacity-50",
        size === "sm" ? "h-6 px-2 text-[10.5px]" : "h-7 px-2.5 text-[11.5px]",
        className,
      )}
    >
      <Download
        className={cn(size === "sm" ? "w-3 h-3" : "w-3.5 h-3.5")}
        strokeWidth={1.5}
      />
      {label}
    </button>
  );
}
