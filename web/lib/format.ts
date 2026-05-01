/**
 * 数字 / 货币 / 日期格式化
 *
 * 与后端 markets/currency.py 规则保持一致。所有 UI 使用这里的函数，
 * 禁止散落 .toFixed / new Intl.NumberFormat 调用。
 */

const CURRENCY_SYMBOLS: Record<string, string> = {
  RMB: "¥",
  CNY: "¥",
  HKD: "HK$",
  USD: "$",
  USDC: "$",
  USDT: "₮",
  BTC: "₿",
  ETH: "Ξ",
  EUR: "€",
  JPY: "¥",
  GBP: "£",
};

const PRICE_PRECISION: Record<string, number> = {
  RMB: 2,
  HKD: 2,
  USD: 2,
  USDC: 4,
  USDT: 4,
  BTC: 6,
  ETH: 6,
};

const QUANTITY_PRECISION: Record<string, number> = {
  ASHARE: 0,
  HK: 0,
  US: 4,
  BINANCE: 8,
  OKX: 8,
  COINBASE: 8,
};

export function currencySymbol(quote: string): string {
  return CURRENCY_SYMBOLS[quote.toUpperCase()] ?? quote.toUpperCase();
}

export function pricePrecision(quote: string): number {
  return PRICE_PRECISION[quote.toUpperCase()] ?? 2;
}

export function quantityPrecision(market: string): number {
  return QUANTITY_PRECISION[market.toUpperCase()] ?? 4;
}

export interface FormatAmountOptions {
  precision?: number;
  /** 是否带正负号（用于盈亏展示） */
  sign?: boolean;
}

export function formatAmount(
  value: number,
  quote = "RMB",
  options: FormatAmountOptions = {},
): string {
  const p = options.precision ?? pricePrecision(quote);
  const symbol = currencySymbol(quote);
  const v = Number(value);
  if (!Number.isFinite(v)) return "—";

  const formatted = v.toLocaleString("en-US", {
    minimumFractionDigits: p,
    maximumFractionDigits: p,
  });

  if (!options.sign || v === 0) {
    return `${symbol}${Math.abs(v).toLocaleString("en-US", {
      minimumFractionDigits: p,
      maximumFractionDigits: p,
    })}`.replace("NaN", "—") || `${symbol}${formatted}`;
  }

  const prefix = v > 0 ? "+" : "−";
  return `${prefix}${symbol}${Math.abs(v).toLocaleString("en-US", {
    minimumFractionDigits: p,
    maximumFractionDigits: p,
  })}`;
}

export function formatQuantity(qty: number, market = "ASHARE"): string {
  const p = quantityPrecision(market);
  if (!Number.isFinite(qty)) return "—";
  if (p === 0) {
    return Math.round(qty).toLocaleString("en-US");
  }
  // 完整精度后去尾零
  const formatted = qty.toLocaleString("en-US", {
    minimumFractionDigits: p,
    maximumFractionDigits: p,
  });
  return formatted.includes(".")
    ? formatted.replace(/\.?0+$/, "")
    : formatted;
}

export function formatPercent(
  value: number,
  options: { sign?: boolean; precision?: number } = {},
): string {
  const { sign = true, precision = 2 } = options;
  if (!Number.isFinite(value)) return "—";
  if (!sign) return `${value.toFixed(precision)}%`;
  if (value > 0) return `+${value.toFixed(precision)}%`;
  if (value < 0) return `−${Math.abs(value).toFixed(precision)}%`;
  return `±${value.toFixed(precision)}%`;
}

export function formatChangeArrow(value: number): string {
  if (value > 0) return "▲";
  if (value < 0) return "▼";
  return "±";
}

export function changeColor(value: number): string {
  if (value > 0) return "text-up";
  if (value < 0) return "text-down";
  return "text-ink-secondary";
}

/**
 * 把 ISO 时间戳格式化为紧凑形式
 */
export function formatTimestamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd} ${hh}:${mi}`;
}

export function formatRelativeTime(iso: string): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return iso;
  const diff = Math.floor((Date.now() - t) / 1000);
  if (diff < 0) return "刚刚";
  if (diff < 60) return `${diff} 秒前`;
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}
