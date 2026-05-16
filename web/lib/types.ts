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
  /** 当前最新价（realtime 新浪 / intraday 5min / daily 三档优先级）；缺数据时回退到 cost */
  last_price?: number;
  /** 价格来源：realtime / intraday / daily / cost */
  price_source?: "realtime" | "intraday" | "daily" | "cost";
  /** 盈亏 = market_value - qty*cost（后端冗余字段，前端可自算）*/
  pnl?: number;
  pnl_pct?: number;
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

// ─────────────────────────────────────────────────────────── //
// Settings
// ─────────────────────────────────────────────────────────── //
export interface ConfigData {
  config: Record<string, unknown>;
  path: string;
  exists: boolean;
  size_bytes?: number;
}

export interface ConfigRawData {
  text: string;
  path: string;
}

export interface EnvVar {
  key: string;
  value: string;
  configured: boolean;
  sensitive: boolean;
}

export interface FeishuStatus {
  configured: boolean;
  masked_url: string;
  source: "QT_FEISHU_WEBHOOK" | "config.yaml" | "none";
}

export interface SystemHealthData {
  data: {
    status: string;
    cached_stocks: number;
    cache_size_bytes: number;
    last_snapshot: string | null;
  };
  broker: {
    status: string;
    db_path: string;
    db_size_bytes: number;
    trades_count: number;
    positions_count: number;
    snapshots_count: number;
  };
  feishu: { status: string; configured: boolean };
  tasks: { status: string; last_run: string | null };
  auth?: {
    /** "env" / "file" / "runtime" */
    token_source: string;
    token_file_path: string;
    token_file_exists: boolean;
  };
}

// ─────────────────────────────────────────────────────────── //
// Risk
// ─────────────────────────────────────────────────────────── //
export interface BlacklistEntry {
  code: string;
  reason: string;
}

export interface RiskRules {
  max_position_pct: number;
  daily_loss_limit_pct: number | null;
  max_sector_pct: number;
  max_daily_trades: number | null;
  blacklist: BlacklistEntry[];
  sectors: Record<string, string>;
}

// ─────────────────────────────────────────────────────────── //
// Market
// ─────────────────────────────────────────────────────────── //
export interface WatchlistItem {
  code: string;
  name: string;
  market: string;
  /** 所属板块/行业；后端会 lazy 从 AKShare 回填，可能为空 */
  sector?: string;
}

export interface TickerItem {
  code: string;
  name: string;
  market: string;
  last_close: number | null;
  change_pct: number | null;
  last_date: string;
}

export interface IndexQuote {
  code: string;
  label: string;        // "SH" / "SZ" / "CSI300"
  name: string;
  last: number | null;
  change_pct: number | null;
}

export interface CachedStock {
  code: string;
  /** 名称（来自 AKShare 名册或 watchlist 配置；都没有时为空字符串） */
  name: string;
  /** 所属板块/行业；后端按需从 AKShare 拉取，可能为空 */
  sector?: string;
  rows: number;
  last_close: number;
  last_date: string;
  size_bytes: number;
}

export interface DailyKLine {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
  change_pct: number;
}

export interface DailyData {
  code: string;
  rows: DailyKLine[];
  meta: {
    first_date: string;
    last_date: string;
    row_count: number;
    /** 全表总行数（用于分页器） */
    total?: number;
    offset?: number;
    limit?: number;
    order?: "asc" | "desc";
    /** 全表首尾日期（用于显示"区间"信息时不被分页限制） */
    full_first_date?: string;
    full_last_date?: string;
  };
}

// ─────────────────────────────────────────────────────────── //
// Strategies + Backtest
// ─────────────────────────────────────────────────────────── //
export interface StrategyParam {
  name: string;
  type: "int" | "float";
  default: number;
  min?: number;
  max?: number;
  step?: number;
  /** 中文短标签 */
  label?: string;
  /** 一句话作用解释（前端会以 hint 形式显示在输入框下方） */
  description?: string;
  /** 显示单位（"%" / "倍" / "天" / 元 …） */
  unit?: string;
  /** 是否归类到「高级参数」组（默认折叠） */
  advanced?: boolean;
}

export interface Strategy {
  id: string;
  name: string;
  description: string;
  params: StrategyParam[];
  /** "static" = 内置 backtrader 策略；"ai" = AI 生成 DSL（已 promote） */
  kind?: "static" | "ai";
  /** 该策略适用于哪些扫描类型 */
  scan_kinds?: ("eod" | "intraday")[];
  /** AI 策略：是否已 promote（始终 true，因为 list 仅返回 promoted） */
  promoted?: boolean;
  /** AI 策略：底层 nl_strategy 主键 */
  raw_id?: number;
  /** AI 策略：原始 name（不带 "AI · " 前缀和版本号） */
  raw_name?: string;
  /** AI 策略：版本号 */
  version?: number;
  /**
   * 适用标的白名单（仅 AI/DSL 策略）。
   * - `null` / `undefined` / 空数组 = 无限制（任何 code 都可订阅）
   * - 非空 = 订阅其它 code 时前端会发警告（软约束）
   */
  applicable_codes?: string[] | null;
}

export interface PerfReport {
  total_return_pct: number;
  annual_return_pct: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  win_rate: number;
  total_trades: number;
  avg_holding_days: number;
  initial_cash: number;
  final_value: number;
}

export interface BacktestTrade {
  date: string;
  side: "BUY" | "SELL";
  price: number;
  size: number;
  commission: number;
}

export interface BacktestEquityPoint {
  date: string;
  value: number;
}

export interface SingleBacktestResult {
  code: string;
  strategy_id: string;
  params: Record<string, unknown>;
  report: PerfReport;
  trades: BacktestTrade[];
  trades_count: number;
  /** 逐日资金曲线，可能为空（缺数据时） */
  equity?: BacktestEquityPoint[];
  /** 同区间"买入并持有"的基准曲线 */
  baseline_equity?: BacktestEquityPoint[];
  baseline_return_pct?: number;
  /** 沪深 300（或自定义指数）大盘基准 */
  index_equity?: BacktestEquityPoint[];
  index_return_pct?: number | null;
  index_symbol?: string;
}

export interface PortfolioStockResult {
  code: string;
  name: string;
  weight: number;
  allocated_cash: number;
  final_value: number;
  return_pct: number;
  report: PerfReport;
  /** 该桶实际使用的策略 id（多策略组合时各桶可能不同） */
  strategy_id?: string;
}

export interface PortfolioSkippedStock {
  code: string;
  name: string;
  allocated_cash: number;
  min_required: number;
  reason: string;
}

export interface PortfolioBacktestResult {
  initial_cash: number;
  final_value: number;
  total_return_pct: number;
  /** 真组合层级指标（基于组合 daily 净值序列重算） */
  portfolio_max_drawdown_pct: number;
  portfolio_sharpe: number;
  portfolio_sortino: number;
  portfolio_volatility_pct: number;
  /** 旧字段别名（前端迁移期间双读，新代码用 portfolio_* 字段） */
  weighted_max_drawdown_pct: number;
  weighted_sharpe: number;
  total_trades: number;
  stocks: PortfolioStockResult[];
  /** 资金不足 1 手而被跳过的标的 */
  skipped: PortfolioSkippedStock[];
  /** 组合 daily equity 序列 */
  equity: BacktestEquityPoint[];
  /** 同区间组合 buy-and-hold 基准（按各股权重等额起始日全仓持有） */
  baseline_equity?: BacktestEquityPoint[];
  baseline_return_pct?: number;
  /** 沪深 300 大盘基准 */
  index_equity?: BacktestEquityPoint[];
  index_return_pct?: number | null;
  index_symbol?: string;
  rendered: string;
}

export interface PortfolioStockInput {
  code: string;
  name: string;
  start_date: string;
  end_date: string;
  weight: number;
  /** 多策略组合：单桶覆盖策略 id（缺省 = 沿用顶层 strategy_id） */
  strategy_id?: string;
}

export interface PortfolioBacktestRequest {
  strategy_id: string;
  params: Record<string, unknown>;
  stocks: PortfolioStockInput[];
  initial_cash: number;
  commission: number;
  /** 滑点百分比（0.001 = 10bps）。0/未传 = 关闭。 */
  slippage_pct?: number;
}

export interface SweepItem {
  code: string;
  name: string;
  ok: boolean;
  error?: string;
  report?: PerfReport;
  baseline_return_pct?: number;
  alpha_pct?: number;
}

export interface SweepResult {
  items: SweepItem[];
  total: number;
  strategy_id: string;
  start_date: string;
  end_date: string;
  note?: string;
}

// ─────────────────────────────────────────────────────────── //
// Signals
// ─────────────────────────────────────────────────────────── //
export interface SignalItem {
  type: "BUY" | "SELL" | "HOLD";
  code: string;
  name: string;
  price: number;
  date: string;
  strategy: string;
  reason: string;
  risk_rule?: string | null;
  risk_reason?: string | null;
  /** ATR 决策辅助（BUY 信号自动附带） */
  atr?: number | null;
  stop_loss?: number | null;
  take_profit?: number | null;
}

export interface ScanResult {
  scan_at?: string | null;
  passed: number;
  blocked: number;
  total: number;
  duration_ms: number;
  items: SignalItem[];
  blocked_items: SignalItem[];
  note?: string;
  error?: string;
}

/** 历史信号一行（来自 /api/signals/history，对应 signals.db.signals 表） */
export interface SignalHistoryRow {
  id: number;
  run_id: string;
  run_at: string;
  type: "BUY" | "SELL" | "HOLD";
  code: string;
  name?: string | null;
  price?: number | null;
  date?: string | null;
  strategy?: string | null;
  reason?: string | null;
  risk_rule?: string | null;
  risk_reason?: string | null;
  blocked: boolean;
  /** ATR 决策辅助 */
  stop_loss?: number | null;
  take_profit?: number | null;
  suggested_qty?: number | null;
  /** 事后表现追踪 (cron 回填) */
  forward_return_5d?: number | null;
  forward_return_10d?: number | null;
  forward_return_20d?: number | null;
  /** Sprint 18 — 已读管理（read_at IS NULL = 未读） */
  read_at?: string | null;
  decision?: "approve" | "reject" | null;
  decided_at?: string | null;
  decision_note?: string | null;
}

export interface ScanRunSummary {
  run_id: string;
  run_at: string;
  total: number;
  passed: number;
  blocked: number;
}

// ─────────────────────────────────────────────────────────── //
// Research / 选股
// ─────────────────────────────────────────────────────────── //
export type ResearchSignal =
  | "STRONG_BUY"
  | "BUY"
  | "HOLD"
  | "WAIT"
  | "SELL"
  | "STRONG_SELL";

export type MaAlignmentLabel =
  | "STRONG_BULL"
  | "BULL"
  | "WEAK_BULL"
  | "CONSOLIDATION"
  | "WEAK_BEAR"
  | "BEAR"
  | "STRONG_BEAR";

export interface ResearchIndicators {
  ma: {
    label: MaAlignmentLabel;
    ma5: number;
    ma10: number;
    ma20: number;
    ma60: number | null;
    strength: number;
  };
  bias: {
    bias_ma5_pct: number;
    bias_ma10_pct: number;
    bias_ma20_pct: number;
    label: "EXTREME_HIGH" | "HIGH" | "NEUTRAL" | "LOW" | "EXTREME_LOW";
    chasing: boolean;
  };
  volume: {
    last: number;
    avg_5d: number;
    ratio: number;
    label: "HEAVY_VOLUME" | "NORMAL" | "SHRINK" | "EXTREME_SHRINK";
  };
  macd: {
    dif: number;
    dea: number;
    bar: number;
    cross: "GOLDEN_CROSS" | "DEATH_CROSS" | "NONE";
    above_zero: boolean;
  };
  rsi: {
    rsi6: number;
    rsi14: number;
    label: "OVERSOLD" | "WEAK" | "NEUTRAL" | "STRONG" | "OVERBOUGHT";
  };
  support_resistance: {
    support: number;
    resistance: number;
    distance_to_support_pct: number;
    distance_to_resistance_pct: number;
  };
}

export interface ResearchScore {
  code: string;
  name: string;
  last_date: string;
  last_close: number;
  score: number;
  signal: ResearchSignal;
  sub_scores: Record<string, number>;
  reasons: string[];
  risks: string[];
  indicators: ResearchIndicators;
}

export interface ResearchScanRow extends Partial<ResearchScore> {
  code: string;
  name: string;
  ok: boolean;
  error?: string | null;
}

export interface ResearchScanResult {
  items: ResearchScanRow[];
  total: number;
  ok: number;
  failed: number;
  lookback_days?: number;
  note?: string;
}

export interface Playbook {
  id: string;
  name: string;
  regime: string;
  summary: string;
  entry_signals: string[];
  exit_signals: string[];
  position_sizing: string;
  risks: string[];
  backtest_id: string;
}

// ─────────────────────────────────────────────────────────── //
// Accounts (multi-account hub) — /api/accounts
// 与 api/routers/accounts.py 字段对齐
// ─────────────────────────────────────────────────────────── //
export interface AccountSpec {
  id: number;
  name: string;
  initial_cash: number;
  commission: number;
  strategy_id: string;
  description: string;
  archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface AccountSnapshot {
  cash: number;
  portfolio_value: number;
  daily_pnl_pct: number;
  positions_count: number;
}

export interface AccountMetrics {
  total_return_pct: number;
  max_drawdown_pct: number;
}

export interface AccountDetail {
  spec: AccountSpec;
  snapshot: AccountSnapshot;
  positions: PositionItem[];
  metrics: AccountMetrics;
}

/**
 * /api/accounts/{id}/snapshots 单条
 * （注意：与上面的 SnapshotItem 同字段，但路由不同 → 没有 currency）
 */
export interface AccountSnapshotItem {
  date: string;
  portfolio_value: number;
  cash: number;
  positions_value: number;
}

export interface AccountSnapshotsResponse {
  items: AccountSnapshotItem[];
  total: number;
}

// ─────────────────────────────────────────────────────────── //
// Replay (Sprint 11/12) — /api/replay
// 与 api/routers/replay.py 字段对齐
// ─────────────────────────────────────────────────────────── //
export interface ReplayAccountConfig {
  name: string;
  initial_cash: number;
  strategy_id: string;
  description?: string;
}

export interface ReplayConfig {
  start_date: string;
  end_date: string;
  accounts: ReplayAccountConfig[];
  watchlist?: string[] | null;
  push_to_feishu: boolean;
  use_temporary_dir: boolean;
  skip_weekends?: boolean;
  liquidity_pct?: number;
}

export interface ReplayProgress {
  current_date: string;
  total_days: number;
  days_processed: number;
  elapsed_seconds: number;
  last_event: string;
}

/** Replay 单日的每账户快照（与后端 _serialize_day 字段对齐） */
export interface ReplayDayAccountSnapshot {
  account_id: number;
  name: string;
  portfolio_value: number;
  cash: number;
  positions_value: number;
}

export interface ReplayDayResult {
  date: string;
  pipeline_signals: number;
  matched: number;
  cancelled: number;
  partial: number;
  /** key 为 account_id 字符串（后端 JSON 化时 dict key 转 str） */
  account_snapshots: Record<string, ReplayDayAccountSnapshot>;
  error?: string | null;
}

export interface ReplayPerAccountMetrics {
  total_return_pct: number;
  annual_return_pct: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
}

export interface ReplayReport {
  config: ReplayConfig;
  days: ReplayDayResult[];
  accounts_final: Record<number, AccountSpec>;
  metrics: Record<number, ReplayPerAccountMetrics>;
  elapsed_seconds: number;
  artifacts_path?: string | null;
  /** 后端 _serialize_report 仅返回这两个汇总字段 */
  days_count?: number;
}

export interface ReplayStartResponse {
  task_id: string;
  kind: string;
  total_days: number;
}

export interface ReplayStatus {
  status: "pending" | "running" | "succeeded" | "failed" | "cancelled" | "not_found";
  error?: string | null;
  ready?: boolean;
  result?: unknown;
  progress?: ReplayProgress;
}

export interface ReplayHistoryItem {
  task_id?: string;
  config?: Partial<ReplayConfig>;
  metrics?: Record<string, ReplayPerAccountMetrics>;
  accounts_final?: Record<string, AccountSpec>;
  elapsed_seconds?: number;
  days_count?: number;
  artifacts_path?: string | null;
  mtime?: number;
  [key: string]: unknown;
}

// ─────────────────────────────────────────────────────────── //
// Pending orders / EOD result
// ─────────────────────────────────────────────────────────── //
export interface PendingOrder {
  id: number;
  account_id: number;
  code: string;
  name: string;
  side: "BUY" | "SELL";
  qty: number;
  target_price: number;
  match_date: string;
  state: string;
  cancelled_reason?: string | null;
}

export interface EODResult {
  target_date: string;
  accounts_processed: number[];
  signals_total: number;
  signals_passed: number;
  signals_blocked: number;
  signals_halted: number;
  pending_enqueued: number;
  push_success: boolean;
  elapsed_seconds: number;
  accounts_breakdown: Record<number, Record<string, unknown>>;
  log_path?: string;
}

// ─────────────────────────────────────────────────────────── //
// Factor IC monitor — /api/research/ic/*
// 与 research/ic_monitor.py 字段对齐
// ─────────────────────────────────────────────────────────── //
export type ICStatus = "healthy" | "warning" | "failing";

export interface FactorICValue {
  factor_name: string;
  period: string;
  ic_value: number;
  sample_size: number;
  is_significant: boolean;
}

export interface FactorICReport {
  factor_name: string;
  ic_30d: FactorICValue | null;
  ic_60d: FactorICValue | null;
  ic_90d: FactorICValue | null;
  status: ICStatus;
  consecutive_failing_months: number;
  current_weight: number;
  proposed_weight: number | null;
}

export interface ICCurrentResponse {
  period_label: string | null;
  period_end?: string | null;
  reports: Record<string, FactorICReport>;
  failing_factors: string[];
  proposed_weight_adjustments: Record<string, number> | null;
  summary_md?: string;
}

export interface ICHistoryEntry {
  period_label: string;
  period_end?: string;
  reports: Record<string, FactorICReport>;
  failing_factors: string[];
  proposed_weight_adjustments: Record<string, number> | null;
}

export interface ICHistoryResponse {
  items: ICHistoryEntry[];
  total: number;
}


// ─────────────────────────────────────────────────────────── //
// Sprint 12 — LLM
// ─────────────────────────────────────────────────────────── //
export interface ChatSession {
  id: number;
  title: string;
  kind: "qa" | "strategy_build" | string;
  related_id: number | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface ChatStoredMessage {
  id: number;
  session_id: number;
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  tool_calls: { id: string; name: string; arguments: Record<string, unknown> }[];
  tool_call_id: string | null;
  tool_name: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_yuan: number | null;
  created_at: string;
}

export interface ToolInvocation {
  name: string;
  args: Record<string, unknown>;
  result: Record<string, unknown>;
  source: string | null;
}

export interface QAResponse {
  session_id: number;
  answer: string;
  sources: ToolInvocation[];
  warnings: string[];
  tokens_in: number;
  tokens_out: number;
  cost_yuan: number;
  finish_reason: string;
}

export interface LLMUsage {
  tokens_in: number;
  tokens_out: number;
  cost_yuan: number;
  calls: number;
  budget_yuan: number;
  budget_remaining_yuan: number;
}

export interface NLStrategyDryRun {
  sample_code: string;
  sample_name: string;
  start_date: string;
  end_date: string;
  total_trades: number;
  win_rate: number | null;
  avg_holding_days: number | null;
  total_return_pct: number | null;
  max_drawdown_pct: number | null;
  trades_per_day: number | null;
  trading_days: number;
  error: string | null;
  warnings: string[];
}

export interface NLStrategy {
  id: number;
  name: string;
  description: string;
  version: number;
  parent_id: number | null;
  dsl: Record<string, unknown>;
  explanation: string | null;
  llm_session_id: number | null;
  promoted: boolean;
  archived: boolean;
  created_at: string;
  strategy_id: string; // 形如 "dsl_{id}"
  warnings?: string[];
  /** Sprint 13 —— promote 之前的快速健康检查 */
  dry_run?: NLStrategyDryRun | null;
}

export interface NLStrategyReplay {
  id: number;
  strategy_id: number;
  start_date: string;
  end_date: string;
  annual_return: number | null;
  max_drawdown: number | null;
  sharpe: number | null;
  total_trades: number | null;
  win_rate: number | null;
  artifacts_path: string | null;
  created_at: string;
}

export interface LLMTool {
  id: string;
  description: string;
  schema: Record<string, unknown>;
}

// ─────────────────────────────────────────────────────────── //
// Sprint 16 — Intraday (minute-level)
// ─────────────────────────────────────────────────────────── //
export type IntradayPeriod = "5min" | "15min" | "30min" | "60min";
/** 行情图粒度（含日线 + 分钟级）—— 用于 CandleChart 切换 */
export type ChartGranularity = "daily" | IntradayPeriod;

/** 单根分钟 K（与 /api/market/stocks/{code}/intraday 返回的 item 对齐） */
export interface IntradayBar {
  /** ISO datetime 字符串，含时分（如 "2026-04-30T14:00:00"） */
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
  change_pct: number;
}

export interface IntradayData {
  code: string;
  period: IntradayPeriod;
  days: number;
  total: number;
  items: IntradayBar[];
  source: string;
}

/** 盘中信号一行（/api/signals/intraday/today.items）—— SignalHistoryRow + intraday 标记 */
export interface IntradaySignalRow extends SignalHistoryRow {
  kind: "intraday";
  granularity: IntradayPeriod;
}

export interface IntradayScanResult {
  items: IntradaySignalRow[];
  total: number;
  scan_at?: string | null;
  source?: string;
}

// ─────────────────────────────────────────────────────────── //
// Sprint 17 — 信号订阅 (标的 × 策略)
// ─────────────────────────────────────────────────────────── //
export type SubscriptionKind = "eod" | "intraday" | "both";

export interface SignalSubscription {
  id: number;
  code: string;
  strategy_id: string;
  kind: SubscriptionKind;
  enabled: boolean;
  note: string;
  created_at: string;
  updated_at: string;
}

export interface SubscriptionListResult {
  items: SignalSubscription[];
  total: number;
  mode: "subscription" | "fallback";
}

/**
 * 矩阵单元: cells[code][strategy_id].kinds[kind] = { id, enabled }.
 * `kind` 可能是 "eod" | "intraday" | "both"，三个互不冲突可同时存在.
 */
export interface SubscriptionCell {
  kinds: Partial<
    Record<SubscriptionKind, { id: number; enabled: boolean }>
  >;
}

export interface SubscriptionMatrix {
  cells: Record<string, Record<string, SubscriptionCell>>;
  total: number;
}

// ─────────────────────────────────────────────────────────── //
// Sprint 18 Phase B M2 — Market Brief
// 镜像 analytics/market_brief_schema.py 的 18 个模型；字段一一对应。
// 修改字段必须同步 Pydantic schema。
// ─────────────────────────────────────────────────────────── //

/** 单个指数实时快照（上证 / 深成 / 创业板） */
export interface IndexSpot {
  code: string;
  name: string;
  close: number | null;
  change_pct: number | null;
  /** 成交额（亿元） */
  volume_yi: number | null;
  /** 量比 vs 5 日均量 */
  amount_change_pct: number | null;
}

/** 市场宽度 */
export interface MarketBreadth {
  advance: number;
  decline: number;
  flat: number;
  zt_count: number;
  dt_count: number;
  zb_count: number;
  /** 炸板率（%） */
  zb_rate_pct: number | null;
}

/** 涨停股摘要（连板梯队 / 涨停池表格） */
export interface ZTStock {
  code: string;
  name: string;
  change_pct: number | null;
  last_price: number | null;
  /** 封板资金（亿） */
  seal_amount_yi: number | null;
  first_seal_time: string | null;
  last_seal_time: string | null;
  zb_count: number;
  /** 连板数 */
  lianban: number;
  industry: string | null;
}

/** 连板梯队单层（"1板" / "2板" / "3板" / "4板+"） */
export interface LianbanLadderItem {
  level: string;
  count: number;
  leaders: ZTStock[];
}

/** 涨停板行业分布 */
export interface IndustryHotItem {
  industry: string;
  count: number;
  /** [{ code, name, lianban }] */
  leaders: { code: string; name: string; lianban?: number }[];
}

export interface ZTPoolView {
  total: number;
  items: ZTStock[];
  ladder: LianbanLadderItem[];
  industry_distribution: IndustryHotItem[];
}

export interface DTStock {
  code: string;
  name: string;
  change_pct: number | null;
  last_price: number | null;
  consecutive_dt: number;
  industry: string | null;
}

/** 单个板块（行业 / 概念）涨跌摘要 */
export interface BoardItem {
  name: string;
  change_pct: number | null;
  leader_stock: string | null;
  /** 领涨股 6 位代码（用于跳 K 线）；AKShare 不直接给，后端反查 stock_names */
  leader_code: string | null;
  leader_change_pct: number | null;
  up_count: number | null;
  down_count: number | null;
}

/** 板块资金净流入排名项 */
export interface SectorMoneyFlowItem {
  name: string;
  /** 净流入（亿元） */
  net_flow_yi: number;
  change_pct: number | null;
}

/** 北向资金 */
export interface NorthFlowView {
  today_net_inflow_yi: number | null;
  sh_net_inflow_yi: number | null;
  sz_net_inflow_yi: number | null;
  last_5d_net_inflow_yi: number | null;
  /** 持续加仓 / 倾向加仓 / 震荡 / 倾向减仓 / 持续减仓 / unknown */
  trend: string;
}

/** 个股资金流向（用于 Top 流入 / 流出 / 自选股观察） */
export interface StockMoneyFlowItem {
  code: string;
  name: string;
  change_pct: number | null;
  last_price: number | null;
  main_net_inflow_yi: number | null;
  /** 主力净占比（%） */
  main_net_inflow_pct: number | null;
}

/** 知名席位元信息 */
export interface FamousSeat {
  alias: string;
  /** 游资 / 机构 / 量化 / 外资 */
  type: string;
  risk: string;
}

/** 龙虎榜上榜股 */
export interface LHBStockItem {
  code: string;
  name: string;
  change_pct: number | null;
  net_buy_yi: number | null;
  reason: string | null;
  famous_seat: FamousSeat | null;
}

export interface LHBView {
  total: number;
  famous_seat_count: number;
  institution_net_buy_yi: number;
  institution_net_sell_yi: number;
  top_net_buy: LHBStockItem[];
  famous_seat_active: LHBStockItem[];
  /** 实际命中的数据日期；非交易日 fallback 时含 "来自上一交易日" 后缀 */
  data_as_of: string | null;
}

/** 自选 / 持仓股当日观察 */
export interface WatchObservationItem {
  code: string;
  name: string;
  change_pct: number | null;
  last_price: number | null;
  main_net_inflow_yi: number | null;
  is_zt: boolean;
  is_dt: boolean;
  on_lhb: boolean;
  risk_warnings: string[];
}

export interface NewsItem {
  title: string;
  publish_at: string | null;
  summary: string | null;
  source: string;
  url: string | null;
}

/** 市场情绪一句话 + 操作倾向 */
export interface SentimentLabel {
  /** 0-100 */
  score: number;
  label: "进攻" | "平衡" | "防御";
  rationale: string;
}

/** 市场速览全量快照（一日一份） */
export interface MarketBriefSnapshot {
  /** ``YYYY-MM-DD`` */
  date: string;
  /** ISO datetime */
  captured_at: string;

  // 1. 大盘
  indices: IndexSpot[];
  market_breadth: MarketBreadth;

  // 2. 涨跌停
  zt_pool: ZTPoolView;
  dt_pool: DTStock[];

  // 3. 题材板块
  industry_top_gain: BoardItem[];
  industry_top_loss: BoardItem[];
  concept_top_gain: BoardItem[];
  concept_top_loss: BoardItem[];
  sector_money_flow_top: SectorMoneyFlowItem[];
  sector_money_flow_bottom: SectorMoneyFlowItem[];

  // 4. 资金流向
  north_flow: NorthFlowView;
  main_money_flow_top: StockMoneyFlowItem[];
  main_money_flow_bottom: StockMoneyFlowItem[];

  // 5. 龙虎榜
  lhb: LHBView;

  // 6. 自选 / 持仓观察
  watchlist_observation: WatchObservationItem[];
  holding_observation: WatchObservationItem[];

  // 7. 综合
  sentiment: SentimentLabel;
  risk_warnings: string[];
  headline_news: NewsItem[];

  // 8. AI 分析（M4）
  ai_summary_md: string;

  // 9. 数据健康度（每个数据源是否成功）
  /** e.g. {"zt_pool": "ok", "lhb": "ok", "north_flow": "stale"} */
  sources_status: Record<string, string>;
}


// ====================================================================== //
// AI 个股结构化分析（POST /api/llm/chat/analyze?code=...）
// ====================================================================== //

export interface SniperPoints {
  ideal_buy: number;
  ideal_buy_note: string;
  secondary_buy: number;
  secondary_buy_note: string;
  stop_loss: number;
  stop_loss_note: string;
  take_profit: number;
  take_profit_note: string;
}

export type StockOperation =
  | "买入" | "加仓" | "持有" | "观望" | "减仓" | "卖出";

export type StockTrend =
  | "看多" | "震荡偏多" | "震荡" | "震荡偏空" | "看空";

export type StockSentimentLabel =
  | "极度恐惧" | "恐惧" | "中性" | "贪婪" | "极度贪婪";

/** M3 历史同场景命中率（操作方向的概率校准） */
export interface HistoricalEvidence {
  operation: StockOperation;
  /** 历史匹配样本数（同 fingerprint 的日期个数） */
  sample_count: number;
  /** 命中率 0-1（操作方向对的比例） */
  hit_rate: number;
  /** T+N 平均收益率（百分比，4.2 表示 +4.2%） */
  avg_return_pct: number;
  median_return_pct: number;
  n_days: number;
  /** 人类可读 horizon 标签，如 "T+5" */
  horizon_label: string;
}

export interface StockAnalysis {
  code: string;
  name: string;
  as_of: string;
  last_close: number;
  key_insight: string;
  sentiment_score: number;       // 0-100
  sentiment_label: StockSentimentLabel;
  operation: StockOperation;
  trend: StockTrend;
  sniper_points: SniperPoints;
  risk_alerts: string[];
  positive_catalysts: string[];
  technical_summary: string;
  chips_health: string;
  /** M3：历史同场景命中率（样本不足 / 持有观望 / 数据缺失 时为 null） */
  historical_evidence: HistoricalEvidence | null;
  provider: string;
  tokens_in: number;
  tokens_out: number;
  cost_yuan: number;
}


// ====================================================================== //
// 个股资讯 / 公告 / 财报（GET /api/market/stocks/{code}/news + /financials）
// ====================================================================== //

export interface StockNewsItem {
  title: string;
  publish_at: string | null;
  /** "资讯" | "公告" */
  type: string;
  source: string;
  summary: string | null;
  url: string | null;
}

export interface StockNewsResponse {
  code: string;
  name: string | null;
  items: StockNewsItem[];
  source: string;
}

export interface StockFinancialPeriod {
  period: string;
  revenue_yi: number | null;
  net_profit_yi: number | null;
  eps: number | null;
  roe_pct: number | null;
  gross_margin_pct: number | null;
  net_margin_pct: number | null;
  revenue_yoy_pct: number | null;
  net_profit_yoy_pct: number | null;
}

export interface StockFinancials {
  code: string;
  latest_period: string | null;
  items: StockFinancialPeriod[];
  source: string;
}


// ====================================================================== //
// AI 个股分析历史（GET /api/llm/chat/analyze/history）
// ====================================================================== //

/** 列表项（不含完整 payload，只保留首屏需要的字段） */
export interface StockAnalysisHistoryItem {
  id: number;
  code: string;
  name: string | null;
  as_of: string;
  sentiment_score: number | null;
  sentiment_label: StockSentimentLabel | null;
  operation: StockOperation | null;
  trend: StockTrend | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_yuan: number | null;
  /** ISO datetime (UTC) */
  created_at: string;
}

/** 详情：完整 StockAnalysis + 历史元数据 */
export interface StockAnalysisHistoryDetail extends StockAnalysis {
  id: number;
  created_at: string;
}


// ====================================================================== //
// 板块资金流（GET /api/market/sectors/*）
// ====================================================================== //

export type SectorKind = "industry" | "concept";
export type SectorWindow = "today" | "5d" | "10d";

export interface SectorFlowItem {
  name: string;
  change_pct: number | null;
  /** 东财: 主力净流入(亿)；Sina 降级时为 null */
  net_inflow_yi: number | null;
  /** 东财: 主力净流入占比%；Sina 降级时为 null */
  main_inflow_pct: number | null;
  /** Sina 降级时: 总成交额(亿)；东财此接口无 → null */
  turnover_yi: number | null;
  leader_inflow_stock: string | null;
  /** 后端用 stock_names 反查得到的 6 位代码；找不到时 null（前端展示纯文本） */
  leader_inflow_code: string | null;
}

export interface SectorFlowResponse {
  as_of: string;
  kind: SectorKind;
  window: SectorWindow;
  /** "east_money" | "sina" */
  source: string;
  /** true: 数据有缺失（无主力净流入 + 仅 today 窗口），UI 需提示 */
  degraded: boolean;
  total_count: number;
  items: SectorFlowItem[];
  error?: string;
  raw_cols?: string[];
}

export interface SectorHistoryPoint {
  snapshot_date: string;
  rank: number | null;
  change_pct: number | null;
  net_inflow_yi: number | null;
  main_inflow_pct: number | null;
  turnover_yi: number | null;
  leader_inflow_stock: string | null;
  source: string;
  as_of: string;
}

export interface SectorHistoryResponse {
  name: string;
  kind: SectorKind;
  window: SectorWindow;
  items: SectorHistoryPoint[];
  total: number;
}

export interface SectorRotationItem {
  name: string;
  rank_now: number;
  rank_prev: number;
  /** 负值 = 排名上升 */
  rank_delta: number;
  change_pct: number | null;
  net_inflow_yi: number | null;
}

export interface SectorRotationResponse {
  kind: SectorKind;
  window: SectorWindow;
  latest_date: string | null;
  baseline_date: string | null;
  rising: SectorRotationItem[];
  falling: SectorRotationItem[];
}

export interface SectorBrief {
  name: string;
  reason: string;
}

export interface SectorLandscapeAnalysis {
  as_of: string;
  main_theme: string;
  narrative_md: string;
  supporting_sectors: SectorBrief[];
  weakening_sectors: SectorBrief[];
  rising_sectors: SectorBrief[];
  risk_alerts: string[];
  confidence: number;
  provider: string;
  tokens_in: number;
  tokens_out: number;
  cost_yuan: number;
  /** 落历史库后回填 */
  id?: number;
}

export interface SectorAnalysisHistoryItem {
  id: number;
  as_of: string;
  main_theme: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_yuan: number | null;
  created_at: string;
}

export interface SectorAnalysisHistoryDetail extends SectorLandscapeAnalysis {
  id: number;
  created_at: string;
}


// ====================================================================== //
// 板块每日简报（cron 早晚各跑一次 → 飞书 + UI）
// ====================================================================== //

/** 简报里的板块项：比 SectorBrief 多 rank_delta + net_inflow_yi（趋势数字） */
export interface BriefingSectorItem {
  name: string;
  reason: string;
  /** 今日 rank - 5d 前 rank；负值=排名上升；可能为 null */
  rank_delta: number | null;
  net_inflow_yi: number | null;
}

export interface BriefingTomorrowWatch {
  code: string;
  name: string;
  reason: string;
}

export type BriefingSlot = "morning" | "evening" | "manual";
export type BriefingThemeEvolution = "新主线" | "持续" | "切换" | "震荡";

/** 完整简报 payload（POST /briefings/sector 或 GET /briefings/sector/{id} 返回） */
export interface SectorBriefing {
  id?: number;
  as_of: string;
  briefing_date?: string;
  slot?: BriefingSlot;
  /** ISO; null = 未推 */
  pushed_at?: string | null;

  main_theme: string;
  theme_evolution: BriefingThemeEvolution | string;
  narrative_md: string;

  emerging_sectors: BriefingSectorItem[];
  continuation_sectors: BriefingSectorItem[];
  fading_sectors: BriefingSectorItem[];

  risk_alerts: string[];
  tomorrow_watch: BriefingTomorrowWatch[];

  confidence: number;
  provider: string;
  tokens_in: number;
  tokens_out: number;
  cost_yuan: number;

  /** 数据源降级：底层 fetch_sector_flow_rank 走了 Sina fallback */
  degraded?: boolean;

  /** POST 时附带的标记 */
  pushed?: boolean;
  created_at?: string;
}

/** 历史列表项（轻量；不含 narrative_md / 数组字段） */
export interface SectorBriefingHistoryItem {
  id: number;
  as_of: string;
  briefing_date: string;
  slot: BriefingSlot;
  main_theme: string | null;
  confidence: number | null;
  pushed_at: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_yuan: number | null;
  created_at: string;
}
