/** CSV 导出工具 —— 用于净值曲线 / 成交流水等表格数据下载.
 *
 * 不引第三方库；浏览器原生 Blob + URL.createObjectURL，IE 不支持但项目不打算兼容.
 */

/** 单行数据：字段名 → 字段值 */
export type CsvRow = Record<string, string | number | boolean | null | undefined>;

/** 把 cell 值转 CSV 安全字符串（处理逗号 / 引号 / 换行）. */
function escapeCell(v: string | number | boolean | null | undefined): string {
  if (v == null) return "";
  const s = typeof v === "string" ? v : String(v);
  if (/[",\n\r]/.test(s)) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

/** 把 ``rows`` 转成 CSV 字符串（首行为列名，按第一行 keys 取顺序）. */
export function toCsv(rows: CsvRow[], columns?: string[]): string {
  if (rows.length === 0) return "";
  const cols = columns ?? Object.keys(rows[0]);
  const header = cols.join(",");
  const lines = rows.map((r) => cols.map((c) => escapeCell(r[c])).join(","));
  return [header, ...lines].join("\n");
}

/** 直接触发浏览器下载 ``filename.csv``。filename 不需要带 .csv 后缀. */
export function downloadCsv(
  rows: CsvRow[],
  filename: string,
  columns?: string[],
): void {
  const csv = toCsv(rows, columns);
  // 加 UTF-8 BOM 让 Excel 正确识别中文
  const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename.endsWith(".csv") ? filename : `${filename}.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
