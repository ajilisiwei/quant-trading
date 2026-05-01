/**
 * API 响应类型（与 api/routers/account.py 字段对齐）
 *
 * 后续 Sprint 1 会用 openapi-typescript 自动生成；当前手写对应。
 */

export interface AccountSummary {
  type: "paper";
  currency: string;
  cash: number;
  portfolio_value: number;
  positions_value: number;
  daily_pnl: number;
  daily_pnl_pct: number;
  positions_count: number;
  initial_cash: number;
}

export interface PositionItem {
  code: string;
  name: string;
  qty: number;
  cost: number;
  market_value: number;
  market: string;
  currency: string;
}

export interface TradeItem {
  id: number;
  code: string;
  name: string;
  side: "BUY" | "SELL";
  price: number;
  qty: number;
  commission: number;
  cash_delta: number;
  note: string;
  submitted_at: string;
  market: string;
  currency: string;
}

export interface SnapshotItem {
  date: string;
  portfolio_value: number;
  cash: number;
  positions_value: number;
  currency: string;
}

export interface ListResult<T> {
  items: T[];
  total: number;
}

export interface HealthData {
  status: "ok" | "degraded" | "error";
  service: string;
  version: string;
  ts: string;
}

export interface DashboardSummary {
  account: AccountSummary;
  trades_count: number;
  snapshots_count: number;
  last_snapshot: string | null;
  system_health: {
    data: { status: string; last_update: string | null };
    broker: { status: string; db_size_kb: number; trades_count: number };
    feishu: { status: string; configured: boolean };
    tasks: { status: string; last_run: string | null };
  };
  ts: string;
}

export interface ManualOrderRequest {
  code: string;
  name: string;
  side: "BUY" | "SELL";
  price: number;
  qty: number;
  note?: string;
  market?: string;
  currency?: string;
}
