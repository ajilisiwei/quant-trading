"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Play, Plus, Trash2 } from "lucide-react";
import { api, subscribeSSE } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatAmount, formatPercent, changeColor, formatChangeArrow } from "@/lib/format";
import type {
  ListResult,
  PortfolioBacktestRequest,
  PortfolioBacktestResult,
  PortfolioStockInput,
  SingleBacktestResult,
  Strategy,
  SweepResult,
  WatchlistItem,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { Select } from "@/components/domain/Select";
import { Pagination } from "@/components/domain/Pagination";
import { usePagination } from "@/lib/usePagination";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import {
  ErrorBanner,
  SectionSkeleton,
  EmptyState,
} from "@/components/domain/States";
import { EquityChart } from "@/components/domain/EquityChart";
import { StockLink } from "@/components/domain/StockLink";
import { ExportCsvButton } from "@/components/ui/ExportCsvButton";
import { Button } from "@/components/ui/Button";
import { FormActions } from "@/components/ui/FormActions";
import MultiAccountReplayTab from "@/components/domain/MultiAccountReplayTab";

type TabId = "single" | "portfolio" | "optimize" | "sweep" | "multi-account";

export default function BacktestPage() {
  const [tab, setTab] = useState<TabId>("single");

  return (
    <div>
      <PageHeader
        title="策略评测"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            CEREBRO · 快速
          </span>
        }
        meta={
          <span>
            目标：<span className="text-ink-secondary">找好策略</span>。
            <span className="text-ink-tertiary"> 走 backtrader cerebro，简化撮合，不写真账户 / 不走风控 / 不发飞书。</span>
            <span className="mx-2 text-ink-muted">|</span>
            要验完整生产链路（账户/风控/飞书/snapshot）请去
            <span className="text-accent"> 实盘演练</span>
          </span>
        }
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "single", label: "单股评测" },
            { id: "portfolio", label: "组合评测" },
            { id: "optimize", label: "参数寻优" },
            { id: "sweep", label: "全表筛选" },
            { id: "multi-account", label: "多账户回放" },
          ]}
        />
      </div>

      <TabPanel active={tab === "single"}>
        <TabIntro>
          1 只 code × 1 个策略 × 时间段 → 收益曲线 + 指标。最快验证某策略是否值得。
        </TabIntro>
        <SingleTab />
      </TabPanel>
      <TabPanel active={tab === "portfolio"}>
        <TabIntro>
          N 只 code（带权重）× 各 code 单独配策略 → 组合曲线 vs 等权基准。验证组合策略.
        </TabIntro>
        <PortfolioTab />
      </TabPanel>
      <TabPanel active={tab === "optimize"}>
        <TabIntro>
          单股 × 1 策略 × 参数网格笛卡尔积 → 收益排名表。下方含 Walk-Forward（滚动 IS / OOS 验证防过拟合）.
        </TabIntro>
        <OptimizeTab />
      </TabPanel>
      <TabPanel active={tab === "sweep"}>
        <TabIntro>
          自选列表 × 同一策略同一参数 → 排名筛选「这个策略在哪只股票上最有效」.
        </TabIntro>
        <SweepTab />
      </TabPanel>
      <TabPanel active={tab === "multi-account"}>
        <TabIntro>
          多账户 + 各账户单独配策略 × N 日 → 走真 PaperBroker 撮合（fee/T+1/风控）。
          产物 = 净值曲线 + 各账户绩效。是评测中精度最高的档位（其它 tab 用 cerebro 简化撮合）.
        </TabIntro>
        <MultiAccountReplayTab />
      </TabPanel>
    </div>
  );
}

function TabIntro({ children }: { children: React.ReactNode }) {
  return (
    <div className="mb-3 px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
      {children}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function SingleTab() {
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
  });

  const [code, setCode] = useState("");
  const [start, setStart] = useState("2025-01-01");
  const [end, setEnd] = useState("2025-12-31");
  const [strategyId, setStrategyId] = useState<string>("sma_cross");
  const [params, setParams] = useState<Record<string, number>>({});
  const [initialCash, setInitialCash] = useState<number>(100_000);

  const currentStrat = strategies.data?.items.find(
    (s) => s.id === strategyId,
  );

  // 切换策略时初始化参数为默认值
  useEffect(() => {
    if (!currentStrat) return;
    const init: Record<string, number> = {};
    for (const p of currentStrat.params) init[p.name] = p.default;
    setParams(init);
  }, [strategyId, currentStrat?.id]);

  const run = useMutation({
    mutationFn: (body: object) =>
      api<SingleBacktestResult>("/api/backtest/single", {
        method: "POST",
        body,
      }),
  });

  const submit = () => {
    if (!code.trim()) return;
    run.mutate({
      code: code.trim(),
      start_date: start,
      end_date: end,
      strategy_id: strategyId,
      params,
      initial_cash: initialCash,
      commission: 0.00025,
      slippage_pct: 0.001,
    });
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* 表单 */}
      <div className="lg:col-span-4 min-w-0">
        <Frame title="单股配置" meta="参数 + 区间">
          <div className="px-4 pb-4 space-y-3">
            <Field label="标的代码">
              <input
                type="text"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="000001"
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="起始日期">
                <input
                  type="date"
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
              <Field label="结束日期">
                <input
                  type="date"
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
            </div>

            <Field label="策略">
              {strategies.isLoading && (
                <div className="h-8 bg-elevated/30 animate-pulse" />
              )}
              {strategies.data && (
                <Select
                  value={strategyId}
                  onChange={setStrategyId}
                  wrapperClassName="w-full"
                  aria-label="策略"
                >
                  {strategies.data.items.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>

            {currentStrat?.description && (
              <p className="text-[11px] text-ink-tertiary">
                {currentStrat.description}
              </p>
            )}

            {currentStrat && (
              <div className="space-y-2 pt-2 border-t border-line-subtle">
                <div className="label-caps">参数</div>
                {currentStrat.params.map((p) => (
                  <div key={p.name} className="space-y-0.5">
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className="text-[11px] text-ink-secondary flex-1 truncate"
                        title={p.name}
                      >
                        {p.label ?? p.name}
                        {p.unit && (
                          <span className="ml-1 mono text-[10px] text-ink-muted">
                            ({p.unit})
                          </span>
                        )}
                      </span>
                      <input
                        type="number"
                        value={params[p.name] ?? p.default}
                        onChange={(e) =>
                          setParams({
                            ...params,
                            [p.name]: parseFloat(e.target.value),
                          })
                        }
                        step={p.step ?? 1}
                        min={p.min}
                        max={p.max}
                        className="h-7 w-24 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                      />
                    </div>
                    {p.description && (
                      <div className="text-[10.5px] text-ink-tertiary leading-snug pl-0.5">
                        {p.description}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            <Field label="初始资金">
              <input
                type="number"
                value={initialCash}
                onChange={(e) => setInitialCash(parseFloat(e.target.value) || 0)}
                step={10000}
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>

            <FormActions>
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={submit}
                disabled={run.isPending || !code.trim()}
              >
                {run.isPending ? "运行中…" : "运行回测"}
              </Button>
            </FormActions>
          </div>
        </Frame>
      </div>

      {/* 结果 */}
      <div className="lg:col-span-8 space-y-4 min-w-0">
        {!run.data && !run.isPending && !run.error && (
          <Frame title="结果" meta="">
            <EmptyState
              title="尚未运行回测"
              description="左侧填好参数后点 [运行回测]"
            />
          </Frame>
        )}
        {run.isPending && (
          <Frame title="结果" meta="计算中…">
            <SectionSkeleton height={300} />
          </Frame>
        )}
        {run.error && <ErrorBanner error={run.error} />}
        {run.data && <BacktestResultView data={run.data} />}
      </div>
    </div>
  );
}

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="label-caps">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function BacktestResultView({ data }: { data: SingleBacktestResult }) {
  const r = data.report;
  const tradesPager = usePagination(data.trades, {
    defaultPageSize: 20,
    resetKey: `${data.code}:${data.strategy_id}`,
  });
  return (
    <>
      <Frame
        title="绩效"
        meta={`${data.code} · ${data.strategy_id}`}
      >
        <div className="px-0 pb-0">
          <KPIStrip cols={4}>
            <KPI
              label="总收益"
              value={
                <span className={changeColor(r.total_return_pct)}>
                  {formatChangeArrow(r.total_return_pct)} {formatPercent(r.total_return_pct, { sign: false })}
                </span>
              }
              hint={`年化 ${formatPercent(r.annual_return_pct, { sign: false })}`}
            />
            <KPI
              label="最大回撤"
              value={
                <span className="text-down">
                  {formatPercent(r.max_drawdown_pct, { sign: false })}
                </span>
              }
              hint={`夏普 ${r.sharpe_ratio.toFixed(2)}`}
            />
            <KPI
              label="交易次数"
              value={String(r.total_trades)}
              hint={`胜率 ${r.win_rate.toFixed(1)}% · 持仓 ${r.avg_holding_days.toFixed(1)}天`}
            />
            <KPI
              label="期末净值"
              value={formatAmount(r.final_value, "RMB")}
              hint={`初始 ${formatAmount(r.initial_cash, "RMB")}`}
            />
          </KPIStrip>
        </div>
      </Frame>

      {data.equity && data.equity.length > 0 && (
        <Frame
          title="净值曲线"
          meta={
            data.baseline_return_pct !== undefined
              ? `${data.equity.length} bars · 基准 ${data.baseline_return_pct >= 0 ? "+" : ""}${data.baseline_return_pct.toFixed(2)}%`
              : `${data.equity.length} bars`
          }
        >
          <div className="px-3 pb-4 flex flex-col gap-2">
            <div className="flex justify-end">
              <ExportCsvButton
                rows={data.equity.map((p, i) => ({
                  date: p.date,
                  value: p.value.toFixed(2),
                  baseline: data.baseline_equity?.[i]?.value?.toFixed(2) ?? "",
                  index: data.index_equity?.[i]?.value?.toFixed(2) ?? "",
                }))}
                filename={`backtest_${data.code}_${data.equity[0].date}_${data.equity[data.equity.length - 1].date}_equity`}
                columns={["date", "value", "baseline", "index"]}
              />
            </div>
            <EquityChart
              data={data.equity.map((p) => ({
                date: p.date,
                portfolio_value: p.value,
              }))}
              baseline={r.initial_cash}
              baselineEquity={
                data.baseline_equity?.map((p) => ({
                  date: p.date,
                  portfolio_value: p.value,
                }))
              }
              baselineLabel={`持有 ${data.code}`}
              indexEquity={
                data.index_equity?.map((p) => ({
                  date: p.date,
                  portfolio_value: p.value,
                }))
              }
              indexLabel="沪深300"
              height={260}
            />
          </div>
        </Frame>
      )}

      <Frame
        title="成交流水"
        meta={`${data.trades_count} 笔成交`}
      >
        {data.trades.length === 0 ? (
          <EmptyState
            title="期间内无成交"
            description="尝试改参数 / 时间区间"
          />
        ) : (
          <div className="px-3 pb-3">
            <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-760px)] min-h-[300px]">
              <table className="w-full text-[12px]">
                <thead className="sticky top-0 z-[1] bg-surface">
                  <tr className="border-b border-line-subtle bg-base/80">
                    <th className="label-caps text-left py-2 pl-3 font-medium">日期</th>
                    <th className="label-caps text-left py-2 font-medium">方向</th>
                    <th className="label-caps text-right py-2 font-medium">价格</th>
                    <th className="label-caps text-right py-2 font-medium">数量</th>
                    <th className="label-caps text-right py-2 pr-3 font-medium">手续费</th>
                  </tr>
                </thead>
                <tbody>
                  {tradesPager.sliced.map((t, i) => (
                    <tr
                      key={`${t.date}-${i}`}
                      className="h-7 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                    >
                      <td className="mono text-ink-secondary pl-3">
                        <StockLink
                          code={data.code}
                          highlightDate={t.date}
                          highlightLabel={t.side}
                          className="text-ink-secondary"
                        >
                          {t.date}
                        </StockLink>
                      </td>
                      <td>
                        <span
                          className={cn(
                            "mono text-[10px] font-medium px-1.5 h-4 inline-flex items-center tracking-wider",
                            t.side === "BUY"
                              ? "bg-up/15 text-up"
                              : "bg-down/15 text-down",
                          )}
                        >
                          {t.side}
                        </span>
                      </td>
                      <td className="mono text-right">{t.price.toFixed(2)}</td>
                      <td className="mono text-right">{t.size}</td>
                      <td className="mono text-right pr-3 text-ink-tertiary">
                        {t.commission.toFixed(2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex items-center justify-between">
              <Pagination
                pageIndex={tradesPager.pageIndex}
                pageSize={tradesPager.pageSize}
                total={data.trades.length}
                totalPages={tradesPager.totalPages}
                onPageChange={tradesPager.setPageIndex}
                onPageSizeChange={tradesPager.setPageSize}
              />
              <ExportCsvButton
                rows={data.trades.map((t) => ({
                  date: t.date,
                  code: data.code,
                  side: t.side,
                  price: t.price.toFixed(4),
                  size: t.size,
                  commission: t.commission.toFixed(4),
                  notional: (t.price * t.size).toFixed(2),
                }))}
                filename={`backtest_${data.code}_trades`}
                columns={["date", "code", "side", "price", "size", "commission", "notional"]}
              />
            </div>
          </div>
        )}
      </Frame>
    </>
  );
}

// ─────────────────────────────────────────────────────────── //
// ─────────────────────────────────────────────────────────── //
// Portfolio Tab — 多只标的同策略组合回测
// ─────────────────────────────────────────────────────────── //
interface StockRow {
  /** 仅前端使用，添加 / 删除时定位 */
  uid: string;
  code: string;
  name: string;
  weight: number;
  /** 多策略组合：单桶可指定策略；空 = 沿用顶层 */
  strategy_id?: string;
}

let _rowSeq = 0;
const newRow = (init: Partial<StockRow> = {}): StockRow => ({
  uid: `row-${++_rowSeq}`,
  code: "",
  name: "",
  weight: 1,
  ...init,
});

function PortfolioTab() {
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
  });

  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });

  const [strategyId, setStrategyId] = useState<string>("sma_cross");
  const [params, setParams] = useState<Record<string, number>>({});
  const [initialCash, setInitialCash] = useState(300_000);
  const [start, setStart] = useState("2025-01-01");
  const [end, setEnd] = useState("2025-12-31");
  const [stocks, setStocks] = useState<StockRow[]>([
    newRow({ code: "000001", name: "平安银行" }),
    newRow({ code: "600519", name: "贵州茅台" }),
  ]);

  const currentStrat = strategies.data?.items.find((s) => s.id === strategyId);

  // 切换策略时：完全重置 params 为新策略默认值
  // 不能 merge 残留旧策略的 key（DSL 策略不接受未知 kwargs，会抛 TypeError）
  useEffect(() => {
    if (!currentStrat) return;
    const init: Record<string, number> = {};
    for (const p of currentStrat.params) init[p.name] = Number(p.default);
    setParams(init);
  }, [strategyId, currentStrat?.id]);

  const run = useMutation({
    mutationFn: (body: PortfolioBacktestRequest) =>
      api<PortfolioBacktestResult>("/api/backtest/portfolio", {
        method: "POST",
        body,
      }),
  });

  const submit = () => {
    // 所有股票共用同一区间（与单股 Tab 体验一致）
    const cleaned: PortfolioStockInput[] = stocks
      .map((s) => ({
        code: s.code.trim(),
        name: s.name.trim(),
        start_date: start,
        end_date: end,
        weight: s.weight,
        ...(s.strategy_id ? { strategy_id: s.strategy_id } : {}),
      }))
      .filter((s) => s.code);
    if (cleaned.length === 0) return;
    run.mutate({
      strategy_id: strategyId,
      params,
      stocks: cleaned,
      initial_cash: initialCash,
      commission: 0.00025,
      slippage_pct: 0.001,
    });
  };

  const addRow = () =>
    setStocks((rs) => [...rs, newRow()]);
  const removeRow = (uid: string) =>
    setStocks((rs) => rs.filter((r) => r.uid !== uid));
  const updateRow = (uid: string, patch: Partial<StockRow>) =>
    setStocks((rs) => rs.map((r) => (r.uid === uid ? { ...r, ...patch } : r)));
  const importWatchlist = () => {
    const items = watchlist.data?.items ?? [];
    if (items.length === 0) return;
    setStocks(
      items.map((w) =>
        newRow({ code: w.code, name: w.name }),
      ),
    );
  };
  const equalWeight = () => {
    setStocks((rs) => rs.map((r) => ({ ...r, weight: 1 })));
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-4 min-w-0">
        <Frame title="组合配置" meta="多标的 · 同策略">
          <div className="px-4 pb-4 space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <Field label="起始日期">
                <input
                  type="date"
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
              <Field label="结束日期">
                <input
                  type="date"
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
            </div>

            <Field label="策略">
              {strategies.isLoading && (
                <div className="h-8 bg-elevated/30 animate-pulse" />
              )}
              {strategies.data && (
                <Select
                  value={strategyId}
                  onChange={setStrategyId}
                  wrapperClassName="w-full"
                  aria-label="策略"
                >
                  {strategies.data.items.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>

            {currentStrat?.description && (
              <p className="text-[11px] text-ink-tertiary">
                {currentStrat.description}
              </p>
            )}

            {currentStrat && currentStrat.params.length > 0 && (
              <div className="space-y-2 pt-2 border-t border-line-subtle">
                <div className="label-caps">参数</div>
                {currentStrat.params.map((p) => (
                  <div
                    key={p.name}
                    className="flex items-center justify-between gap-2"
                  >
                    <span className="mono text-[11px] text-ink-secondary flex-1">
                      {p.label ?? p.name}
                    </span>
                    <input
                      type="number"
                      value={params[p.name] ?? p.default}
                      onChange={(e) =>
                        setParams({
                          ...params,
                          [p.name]: parseFloat(e.target.value),
                        })
                      }
                      step={p.step ?? 1}
                      min={p.min}
                      max={p.max}
                      className="h-7 w-24 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                    />
                  </div>
                ))}
              </div>
            )}

            <Field label="初始资金（按权重分配）">
              <input
                type="number"
                value={initialCash}
                onChange={(e) =>
                  setInitialCash(parseFloat(e.target.value) || 0)
                }
                step={10000}
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>

            <div className="pt-2 border-t border-line-subtle space-y-2">
              <div className="flex items-center justify-between">
                <span className="label-caps">股票池</span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={importWatchlist}
                    disabled={!watchlist.data?.items?.length}
                    className="h-6 px-2 mono text-[10.5px] border border-line-subtle hover:border-line text-ink-secondary disabled:opacity-50"
                    title="使用 自选列表 替换当前股票池"
                  >
                    导入自选
                  </button>
                  <button
                    type="button"
                    onClick={equalWeight}
                    className="h-6 px-2 mono text-[10.5px] border border-line-subtle hover:border-line text-ink-secondary"
                  >
                    等权
                  </button>
                </div>
              </div>

              <div className="space-y-1.5">
                <StockRowHeader />
                {stocks.map((s) => (
                  <StockRowEditor
                    key={s.uid}
                    row={s}
                    onChange={(patch) => updateRow(s.uid, patch)}
                    onRemove={() => removeRow(s.uid)}
                    canRemove={stocks.length > 1}
                    strategies={strategies.data?.items ?? []}
                    defaultStrategyId={strategyId}
                  />
                ))}
              </div>

              <button
                type="button"
                onClick={addRow}
                className="h-7 w-full mono text-[11px] border border-line-subtle hover:border-line text-ink-secondary flex items-center justify-center gap-1"
              >
                <Plus className="w-3 h-3" strokeWidth={1.75} />
                添加
              </button>
            </div>

            <FormActions>
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={submit}
                disabled={run.isPending || stocks.every((s) => !s.code.trim())}
              >
                {run.isPending ? "运行中…" : "运行组合回测"}
              </Button>
            </FormActions>
            {run.error && <ErrorBanner error={run.error} />}
          </div>
        </Frame>
      </div>

      <div className="lg:col-span-8 space-y-4 min-w-0">
        {!run.data && !run.isPending && !run.error && (
          <Frame title="组合回测" meta="">
            <EmptyState
              title="尚未运行组合回测"
              description="左侧设置股票池 + 权重 + 策略后点 [运行组合回测]"
            />
          </Frame>
        )}
        {run.isPending && (
          <Frame title="组合回测" meta="计算中…">
            <SectionSkeleton height={260} />
          </Frame>
        )}
        {run.data && <PortfolioResultView data={run.data} />}
      </div>
    </div>
  );
}

/** 股票池表头 + 行复用同一 grid 列模板，保证两者列严格对齐 */
const STOCK_ROW_GRID =
  "grid grid-cols-[80px_1fr_110px_56px_28px] gap-1.5 items-center";

function StockRowHeader() {
  return (
    <div className={cn(STOCK_ROW_GRID, "label-caps px-1")}>
      <span>code</span>
      <span>名称</span>
      <span>策略</span>
      <span className="text-right">权重</span>
      <span aria-hidden="true" />
    </div>
  );
}

function StockRowEditor({
  row,
  onChange,
  onRemove,
  canRemove,
  strategies,
  defaultStrategyId,
}: {
  row: StockRow;
  onChange: (patch: Partial<StockRow>) => void;
  onRemove: () => void;
  canRemove: boolean;
  strategies: Strategy[];
  defaultStrategyId: string;
}) {
  // "" = 沿用顶层；其他值 = 该桶覆盖
  const strategyOptions = [
    { value: "", label: "沿用默认" },
    ...strategies.map((s) => ({ value: s.id, label: s.name })),
  ];
  return (
    <div className={STOCK_ROW_GRID}>
      <input
        type="text"
        value={row.code}
        onChange={(e) => onChange({ code: e.target.value })}
        placeholder="代码"
        className="h-7 min-w-0 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
      />
      <input
        type="text"
        value={row.name}
        onChange={(e) => onChange({ name: e.target.value })}
        placeholder="名称"
        className="h-7 min-w-0 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent"
      />
      <Select
        value={row.strategy_id ?? ""}
        onChange={(v) =>
          onChange({ strategy_id: v ? String(v) : undefined })
        }
        options={strategyOptions}
        size="sm"
        aria-label={`${row.code || "新行"} 策略`}
      />
      <input
        type="number"
        step={0.5}
        min={0.1}
        value={row.weight}
        onChange={(e) =>
          onChange({ weight: parseFloat(e.target.value) || 0 })
        }
        aria-label="权重"
        title={`权重（默认策略 ${defaultStrategyId}）`}
        className="h-7 w-full px-1.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent text-right"
      />
      <button
        type="button"
        onClick={onRemove}
        disabled={!canRemove}
        aria-label={`移除 ${row.code || "新行"}`}
        className="h-7 w-7 inline-flex items-center justify-center border border-line-subtle text-ink-tertiary hover:text-down hover:border-line disabled:opacity-30 disabled:cursor-not-allowed"
      >
        <Trash2 className="w-3 h-3" strokeWidth={1.5} />
      </button>
    </div>
  );
}

function PortfolioResultView({ data }: { data: PortfolioBacktestResult }) {
  const totalWeight = data.stocks.reduce((s, x) => s + (x.weight || 0), 0) || 1;
  // 兼容老 API（极少触发）：portfolio_* 缺失时回退 weighted_*
  const dd =
    data.portfolio_max_drawdown_pct ?? data.weighted_max_drawdown_pct ?? 0;
  const sharpe = data.portfolio_sharpe ?? data.weighted_sharpe ?? 0;
  const sortino = data.portfolio_sortino ?? 0;
  const vol = data.portfolio_volatility_pct ?? 0;
  return (
    <>
      {data.skipped && data.skipped.length > 0 && (
        <div className="border border-warn/40 bg-warn/[0.06] px-3 py-2.5 mono text-[11.5px]">
          <div className="text-warn font-medium mb-1">
            ⚠ {data.skipped.length} 只标的因资金不足 1 手被跳过
          </div>
          <ul className="space-y-0.5 text-ink-secondary">
            {data.skipped.map((s) => (
              <li key={s.code}>
                <span className="text-ink-tertiary">{s.code}</span>{" "}
                <span className="text-ink-secondary">{s.name || "—"}</span>
                <span className="text-ink-muted"> · </span>
                {s.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      <Frame
        title="组合绩效"
        meta={`${data.stocks.length} 只 · 真组合指标`}
      >
        <div className="px-0 pb-0">
          <KPIStrip cols={5}>
            <KPI
              label="组合总收益"
              value={
                <span className={changeColor(data.total_return_pct)}>
                  {formatChangeArrow(data.total_return_pct)}{" "}
                  {formatPercent(data.total_return_pct, { sign: false })}
                </span>
              }
              hint={`期末 ${formatAmount(data.final_value, "RMB")}`}
            />
            <KPI
              label="最大回撤"
              value={
                <span className="text-down">
                  {formatPercent(dd, { sign: false })}
                </span>
              }
              hint="组合 daily 序列"
            />
            <KPI
              label="夏普 (年化)"
              value={sharpe.toFixed(2)}
              hint={`Sortino ${sortino.toFixed(2)}`}
            />
            <KPI
              label="波动 (年化)"
              value={formatPercent(vol, { sign: false })}
              hint="组合 daily std × √252"
            />
            <KPI
              label="总交易"
              value={String(data.total_trades)}
              hint={`初始 ${formatAmount(data.initial_cash, "RMB")}`}
            />
          </KPIStrip>
        </div>
      </Frame>

      {data.equity && data.equity.length > 1 && (
        <Frame
          title="组合净值"
          meta={
            data.baseline_return_pct !== undefined
              ? `${data.equity.length} bars · 基准 ${data.baseline_return_pct >= 0 ? "+" : ""}${data.baseline_return_pct.toFixed(2)}%`
              : `${data.equity.length} bars`
          }
        >
          <div className="px-3 pb-4 flex flex-col gap-2">
            <div className="flex justify-end">
              <ExportCsvButton
                rows={data.equity.map((p, i) => ({
                  date: p.date,
                  portfolio: p.value.toFixed(2),
                  baseline: data.baseline_equity?.[i]?.value?.toFixed(2) ?? "",
                  index: data.index_equity?.[i]?.value?.toFixed(2) ?? "",
                }))}
                filename={`backtest_portfolio_${data.equity[0].date}_${data.equity[data.equity.length - 1].date}_equity`}
                columns={["date", "portfolio", "baseline", "index"]}
              />
            </div>
            <EquityChart
              data={data.equity.map((p) => ({
                date: p.date,
                portfolio_value: p.value,
              }))}
              baseline={data.initial_cash}
              baselineEquity={
                data.baseline_equity?.map((p) => ({
                  date: p.date,
                  portfolio_value: p.value,
                }))
              }
              baselineLabel="组合 Buy & Hold"
              indexEquity={
                data.index_equity?.map((p) => ({
                  date: p.date,
                  portfolio_value: p.value,
                }))
              }
              indexLabel="沪深300"
              height={260}
            />
          </div>
        </Frame>
      )}

      <Frame title="分标的" meta={`${data.stocks.length} 只`}>
        <div className="px-3 pb-3">
          <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-720px)] min-h-[260px]">
            <table className="w-full text-[12px] min-w-[760px]">
              <thead className="sticky top-0 z-[1] bg-surface">
                <tr className="border-b border-line-subtle bg-base/40">
                  <th className="label-caps text-left py-2 pl-3 font-medium">
                    代码
                  </th>
                  <th className="label-caps text-left py-2 font-medium">
                    名称
                  </th>
                  <th className="label-caps text-left py-2 font-medium">
                    策略
                  </th>
                  <th className="label-caps text-right py-2 font-medium">
                    权重
                  </th>
                  <th className="label-caps text-right py-2 font-medium">
                    占比
                  </th>
                  <th className="label-caps text-right py-2 font-medium">
                    分配
                  </th>
                  <th className="label-caps text-right py-2 font-medium">
                    期末
                  </th>
                  <th className="label-caps text-right py-2 font-medium">
                    收益%
                  </th>
                  <th className="label-caps text-right py-2 font-medium">
                    Sharpe
                  </th>
                  <th className="label-caps text-right py-2 pr-3 font-medium">
                    回撤%
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.stocks.map((s) => {
                  const pct = (s.weight / totalWeight) * 100;
                  return (
                    <tr
                      key={s.code}
                      className="h-8 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                    >
                      <td className="mono text-ink-primary pl-3">
                        <StockLink code={s.code} />
                      </td>
                      <td className="truncate max-w-[140px]">
                        {s.name ? (
                          <StockLink code={s.code} name={s.name} show="name" />
                        ) : (
                          <span className="text-ink-tertiary">—</span>
                        )}
                      </td>
                      <td className="mono text-ink-tertiary truncate max-w-[110px]">
                        {s.strategy_id ?? "—"}
                      </td>
                      <td className="mono text-right text-ink-secondary">
                        {s.weight.toFixed(2)}
                      </td>
                      <td className="mono text-right text-ink-tertiary">
                        {pct.toFixed(1)}%
                      </td>
                      <td className="mono text-right">
                        {formatAmount(s.allocated_cash, "RMB", {
                          precision: 0,
                        })}
                      </td>
                      <td className="mono text-right">
                        {formatAmount(s.final_value, "RMB", {
                          precision: 0,
                        })}
                      </td>
                      <td
                        className={cn(
                          "mono text-right",
                          changeColor(s.return_pct),
                        )}
                      >
                        {formatPercent(s.return_pct, { sign: false })}
                      </td>
                      <td className="mono text-right text-ink-secondary">
                        {s.report.sharpe_ratio.toFixed(2)}
                      </td>
                      <td className="mono text-right pr-3 text-down">
                        {formatPercent(s.report.max_drawdown_pct, {
                          sign: false,
                        })}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      </Frame>
    </>
  );
}

// ─────────────────────────────────────────────────────────── //
// Optimize Tab —— 网格搜索（异步 + SSE）
// ─────────────────────────────────────────────────────────── //
interface OptimizeTrial {
  params: Record<string, unknown>;
  report: {
    sharpe_ratio: number;
    total_return_pct: number;
    annual_return_pct: number;
    max_drawdown_pct: number;
    total_trades: number;
    win_rate: number;
    avg_holding_days: number;
    initial_cash: number;
    final_value: number;
  };
}

interface OptimizeProgress {
  current: number;
  total: number;
  phase: string;
  params?: Record<string, unknown>;
  trial?: OptimizeTrial;
}

interface OptimizeResultPayload {
  metric: string;
  stock_code: string;
  start_date: string;
  end_date: string;
  best: OptimizeTrial;
  trials: OptimizeTrial[];
}

function OptimizeTab() {
  const [code, setCode] = useState("");
  const [start, setStart] = useState("2025-01-01");
  const [end, setEnd] = useState("2025-12-31");
  const [strategyId, setStrategyId] = useState("sma_cross");
  // 网格输入：以 csv 字符串呈现给用户
  const [fastList, setFastList] = useState("3,5,8");
  const [slowList, setSlowList] = useState("15,20,30");
  const [metric, setMetric] = useState("sharpe_ratio");

  const [progress, setProgress] = useState<OptimizeProgress | null>(null);
  const [trials, setTrials] = useState<OptimizeTrial[]>([]);
  const [result, setResult] = useState<OptimizeResultPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeRef = useRef<(() => void) | null>(null);
  useEffect(() => () => closeRef.current?.(), []);

  const isRunning = progress !== null;

  const start_run = async () => {
    if (isRunning) return;
    setError(null);
    setTrials([]);
    setResult(null);

    const param_grid: Record<string, number[]> = {};
    const fast = parseCsvNums(fastList);
    const slow = parseCsvNums(slowList);
    if (fast.length === 0 || slow.length === 0) {
      setError("fast / slow 至少各填一个值");
      return;
    }
    param_grid["fast"] = fast;
    param_grid["slow"] = slow;

    try {
      const { task_id, total } = await api<{
        task_id: string;
        total: number;
      }>("/api/backtest/optimize", {
        method: "POST",
        body: {
          code,
          start_date: start,
          end_date: end,
          strategy_id: strategyId,
          param_grid,
          metric,
          slippage_pct: 0.001,
        },
      });
      setProgress({ current: 0, total, phase: "starting" });
      closeRef.current?.();
      closeRef.current = subscribeSSE(
        `/api/backtest/optimize/${task_id}/events`,
        {
          onEvent: (ev) => {
            if (ev.type === "progress") {
              const p = ev.data as unknown as OptimizeProgress;
              setProgress(p);
              if (p.trial) {
                setTrials((prev) => [...prev, p.trial!]);
              }
            } else if (ev.type === "done") {
              setProgress(null);
              setResult(ev.data?.result as OptimizeResultPayload);
            } else if (ev.type === "error") {
              setProgress(null);
              setError(String(ev.data?.error ?? "网格搜索失败"));
            }
          },
        },
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const cancel = () => {
    closeRef.current?.();
    closeRef.current = null;
    setProgress(null);
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-4 min-w-0">
        <Frame title="网格搜索配置" meta="参数网格 + 指标">
          <div className="px-4 pb-4 space-y-3">
            <Field label="标的代码">
              <input
                type="text"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="000001"
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="起始日期">
                <input
                  type="date"
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
              <Field label="结束日期">
                <input
                  type="date"
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
            </div>
            <Field label="策略">
              <Select
                value={strategyId}
                onChange={setStrategyId}
                wrapperClassName="w-full"
                aria-label="策略"
              >
                <option value="sma_cross">sma_cross</option>
                <option value="mean_reversion">mean_reversion</option>
              </Select>
            </Field>
            <Field label="fast 列表（逗号分隔）">
              <input
                type="text"
                value={fastList}
                onChange={(e) => setFastList(e.target.value)}
                placeholder="3,5,8"
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <Field label="slow 列表（逗号分隔）">
              <input
                type="text"
                value={slowList}
                onChange={(e) => setSlowList(e.target.value)}
                placeholder="15,20,30"
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <Field label="排序指标">
              <Select
                value={metric}
                onChange={setMetric}
                wrapperClassName="w-full"
                aria-label="排序指标"
              >
                <option value="sharpe_ratio">sharpe_ratio</option>
                <option value="total_return_pct">total_return_pct</option>
                <option value="annual_return_pct">annual_return_pct</option>
              </Select>
            </Field>
            <FormActions align={isRunning ? "between" : "right"}>
              {isRunning && (
                <Button variant="ghost" onClick={cancel}>
                  断开
                </Button>
              )}
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={start_run}
                disabled={isRunning || !code.trim()}
              >
                {isRunning ? "运行中…" : "运行网格"}
              </Button>
            </FormActions>
            <p className="mono text-[10px] text-ink-tertiary">
              组合数 = fast.length × slow.length（≤ 500）
            </p>
          </div>
        </Frame>
      </div>

      <div className="lg:col-span-8 space-y-4 min-w-0">
        {progress && <OptimizeProgressBar progress={progress} />}
        {error && (
          <div className="px-3 py-2 bg-down/5 border border-down/30 mono text-[11.5px] text-down">
            ⚠ {error}
          </div>
        )}
        {!progress && !result && trials.length === 0 && !error && (
          <Frame title="网格搜索" meta="左侧填好参数后运行">
            <EmptyState
              title="尚未运行"
              description="组合数受限 ≤ 500；进度通过 SSE 实时推送"
            />
          </Frame>
        )}
        {(trials.length > 0 || result) && (
          <>
            <Frame title="散点图" meta="sharpe × return%">
              <div className="px-3 pb-3">
                <ScatterPlot
                  trials={result?.trials ?? trials}
                  best={result?.best}
                />
              </div>
            </Frame>
            <Frame
              title="网格结果"
              meta={`${(result?.trials ?? trials).length} 组 · sorted by ${metric}`}
            >
              <TrialsTable
                trials={result?.trials ?? trials}
                metric={metric}
                best={result?.best}
              />
            </Frame>
          </>
        )}
      </div>
    </div>
  );
}

function OptimizeProgressBar({ progress }: { progress: OptimizeProgress }) {
  const pct =
    progress.total > 0
      ? Math.min(100, Math.round((progress.current / progress.total) * 100))
      : 0;
  return (
    <div className="border border-line-subtle bg-surface px-3 py-2.5">
      <div className="flex items-center justify-between mono text-[11px] mb-1.5">
        <span className="text-ink-secondary">
          <span className="text-accent">●</span>{" "}
          {progress.phase === "running"
            ? `测试组合：${formatParams(progress.params)}`
            : progress.phase === "init"
              ? "初始化…"
              : progress.phase}
        </span>
        <span className="text-ink-tertiary">
          {progress.current} / {progress.total} · {pct}%
        </span>
      </div>
      <div className="h-1.5 bg-line-subtle">
        <div
          className="h-full bg-accent transition-all duration-200 ease-out"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

function ScatterPlot({
  trials,
  best,
  height = 240,
}: {
  trials: OptimizeTrial[];
  best?: OptimizeTrial;
  height?: number;
}) {
  if (trials.length < 2) {
    return (
      <div
        className="flex items-center justify-center text-[12px] text-ink-tertiary"
        style={{ height }}
      >
        至少 2 组结果才能绘制散点
      </div>
    );
  }

  const W = 1000;
  const padL = 48;
  const padR = 16;
  const padT = 12;
  const padB = 28;
  const usableW = W - padL - padR;
  const usableH = height - padT - padB;

  const xs = trials.map((t) => t.report.sharpe_ratio);
  const ys = trials.map((t) => t.report.total_return_pct);
  const sizes = trials.map((t) => t.report.total_trades);

  const xMin = Math.min(...xs);
  const xMax = Math.max(...xs);
  const yMin = Math.min(...ys);
  const yMax = Math.max(...ys);
  const sMax = Math.max(...sizes, 1);
  const xRange = xMax - xMin || 1;
  const yRange = yMax - yMin || 1;
  // padding 4%
  const xPadding = xRange * 0.05;
  const yPadding = yRange * 0.05;
  const xLo = xMin - xPadding;
  const xHi = xMax + xPadding;
  const yLo = yMin - yPadding;
  const yHi = yMax + yPadding;

  const sx = (v: number) => padL + ((v - xLo) / (xHi - xLo)) * usableW;
  const sy = (v: number) =>
    padT + (1 - (v - yLo) / (yHi - yLo)) * usableH;
  const sr = (v: number) => 3 + (v / sMax) * 6; // 3..9 px

  const bestKey = best ? JSON.stringify(best.params) : null;

  // 4 条 y 网格
  const yTicks: number[] = [];
  for (let i = 0; i <= 4; i++) yTicks.push(yLo + ((yHi - yLo) * i) / 4);
  const xTicks: number[] = [];
  for (let i = 0; i <= 4; i++) xTicks.push(xLo + ((xHi - xLo) * i) / 4);

  return (
    <svg
      viewBox={`0 0 ${W} ${height}`}
      preserveAspectRatio="none"
      className="w-full"
      style={{ height }}
    >
      {/* 网格 */}
      {yTicks.map((tv, i) => (
        <g key={`y${i}`}>
          <line
            x1={padL}
            x2={W - padR}
            y1={sy(tv)}
            y2={sy(tv)}
            stroke="#1A1D21"
            strokeDasharray="2 3"
          />
          <text
            x={padL - 6}
            y={sy(tv) + 3}
            fontSize={10}
            fill="#6B7280"
            textAnchor="end"
            fontFamily="Geist Mono, monospace"
          >
            {tv.toFixed(1)}%
          </text>
        </g>
      ))}
      {xTicks.map((tv, i) => (
        <g key={`x${i}`}>
          <line
            x1={sx(tv)}
            x2={sx(tv)}
            y1={padT}
            y2={padT + usableH}
            stroke="#1A1D21"
            strokeDasharray="2 3"
          />
          <text
            x={sx(tv)}
            y={padT + usableH + 14}
            fontSize={10}
            fill="#6B7280"
            textAnchor="middle"
            fontFamily="Geist Mono, monospace"
          >
            {tv.toFixed(2)}
          </text>
        </g>
      ))}

      {/* 0% 参考线（return） */}
      {yLo < 0 && yHi > 0 && (
        <line
          x1={padL}
          x2={W - padR}
          y1={sy(0)}
          y2={sy(0)}
          stroke="#3A3F47"
          strokeDasharray="4 3"
        />
      )}

      {/* 数据点 */}
      {trials.map((t, i) => {
        const isBest =
          bestKey !== null && JSON.stringify(t.params) === bestKey;
        const cx = sx(t.report.sharpe_ratio);
        const cy = sy(t.report.total_return_pct);
        const r = sr(t.report.total_trades);
        const fill =
          t.report.total_return_pct > 0
            ? "rgba(34,197,94,0.5)"
            : t.report.total_return_pct < 0
              ? "rgba(239,68,68,0.5)"
              : "rgba(156,163,175,0.4)";
        return (
          <g key={i}>
            <circle
              cx={cx}
              cy={cy}
              r={r}
              fill={fill}
              stroke={isBest ? "#10B981" : "transparent"}
              strokeWidth={isBest ? 2 : 0}
            >
              <title>
                {`params=${formatParams(t.params)} · sharpe=${t.report.sharpe_ratio.toFixed(2)} · return%=${t.report.total_return_pct.toFixed(2)} · trades=${t.report.total_trades}`}
              </title>
            </circle>
            {isBest && (
              <text
                x={cx}
                y={cy - r - 4}
                fontSize={9}
                fill="#10B981"
                textAnchor="middle"
                fontFamily="Geist Mono, monospace"
              >
                BEST
              </text>
            )}
          </g>
        );
      })}

      {/* 轴标签 */}
      <text
        x={padL}
        y={padT - 2}
        fontSize={10}
        fill="#6B7280"
        fontFamily="Geist Mono, monospace"
        textAnchor="start"
      >
        return %
      </text>
      <text
        x={W - padR}
        y={height - 4}
        fontSize={10}
        fill="#6B7280"
        fontFamily="Geist Mono, monospace"
        textAnchor="end"
      >
        sharpe →
      </text>
    </svg>
  );
}

function TrialsTable({
  trials,
  metric,
  best,
}: {
  trials: OptimizeTrial[];
  metric: string;
  best?: OptimizeTrial;
}) {
  const pager = usePagination(trials, {
    defaultPageSize: 20,
    resetKey: trials.length,
  });
  // 找出排序键的最值，用于颜色
  const metricVals = trials.map(
    (t) => (t.report as Record<string, number>)[metric] ?? 0,
  );
  const maxVal = Math.max(...metricVals);
  return (
    <div className="px-3 pb-3">
      <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-760px)] min-h-[300px]">
      <table className="w-full text-[11.5px] min-w-[760px]">
        <thead className="sticky top-0 z-[1] bg-surface">
          <tr className="border-b border-line-subtle bg-base/40">
            <th className="label-caps text-left py-2 pl-3 font-medium">参数</th>
            <th className="label-caps text-right py-2 font-medium">{metric}</th>
            <th className="label-caps text-right py-2 font-medium">收益%</th>
            <th className="label-caps text-right py-2 font-medium">回撤%</th>
            <th className="label-caps text-right py-2 font-medium">成交数</th>
            <th className="label-caps text-right py-2 pr-3 font-medium">胜率%</th>
          </tr>
        </thead>
        <tbody>
          {pager.sliced.map((t, i) => {
            const m = (t.report as Record<string, number>)[metric] ?? 0;
            const isBest =
              best !== undefined && JSON.stringify(t.params) === JSON.stringify(best.params);
            return (
              <tr
                key={pager.pageIndex * pager.pageSize + i}
                className={cn(
                  "h-7 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30",
                  isBest && "bg-accent/[0.06]",
                )}
              >
                <td className="mono pl-3">
                  {isBest && (
                    <span className="mono text-[9.5px] px-1 mr-1.5 inline-flex items-center bg-accent/15 text-accent tracking-wider">
                      BEST
                    </span>
                  )}
                  {formatParams(t.params)}
                </td>
                <td
                  className={cn(
                    "mono text-right",
                    m === maxVal ? "text-accent" : "text-ink-primary",
                  )}
                >
                  {m.toFixed(3)}
                </td>
                <td
                  className={cn(
                    "mono text-right",
                    t.report.total_return_pct > 0 && "text-up",
                    t.report.total_return_pct < 0 && "text-down",
                  )}
                >
                  {t.report.total_return_pct.toFixed(2)}
                </td>
                <td className="mono text-right text-down">
                  {t.report.max_drawdown_pct.toFixed(2)}
                </td>
                <td className="mono text-right text-ink-secondary">
                  {t.report.total_trades}
                </td>
                <td className="mono text-right pr-3 text-ink-secondary">
                  {t.report.win_rate.toFixed(1)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      <Pagination
        pageIndex={pager.pageIndex}
        pageSize={pager.pageSize}
        total={trials.length}
        totalPages={pager.totalPages}
        onPageChange={pager.setPageIndex}
        onPageSizeChange={pager.setPageSize}
      />
    </div>
  );
}

function parseCsvNums(s: string): number[] {
  return s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean)
    .map((x) => Number(x))
    .filter((x) => Number.isFinite(x));
}

function formatParams(p?: Record<string, unknown>): string {
  if (!p) return "—";
  return Object.entries(p)
    .map(([k, v]) => `${k}=${v}`)
    .join(" ");
}

// ─────────────────────────────────────────────────────────── //
// 自选列表 Sweep Tab — 自选 × 单策略一键 + 排序对比
// ─────────────────────────────────────────────────────────── //
type SortKey = "alpha" | "return" | "sharpe" | "dd";

const SORT_LABELS: Record<SortKey, string> = {
  alpha: "超额",
  return: "收益",
  sharpe: "夏普",
  dd: "回撤",
};

function SweepTab() {
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
  });
  const [strategyId, setStrategyId] = useState("sma_cross");
  const [params, setParams] = useState<Record<string, number>>({});
  const [start, setStart] = useState("2024-01-01");
  const [end, setEnd] = useState("2025-12-31");
  const [initialCash, setInitialCash] = useState(100_000);
  const [sortBy, setSortBy] = useState<SortKey>("alpha");

  const currentStrat = strategies.data?.items.find((s) => s.id === strategyId);
  useEffect(() => {
    if (!currentStrat) return;
    // 切策略 = 完全重置 params 为新策略默认值
    // 之前 merge 残留旧策略的 key（如 sma_cross 的 fast/slow），传给 DSL 策略时
    // 会触发 ``compile_dsl.<locals>.__init__() got an unexpected keyword argument 'fast'``
    const init: Record<string, number> = {};
    for (const p of currentStrat.params) init[p.name] = Number(p.default);
    setParams(init);
  }, [strategyId, currentStrat?.id]);

  const run = useMutation({
    mutationFn: (body: object) =>
      api<SweepResult>("/api/backtest/sweep", { method: "POST", body }),
  });

  const submit = () =>
    run.mutate({
      start_date: start,
      end_date: end,
      strategy_id: strategyId,
      params,
      initial_cash: initialCash,
      commission: 0.00025,
      slippage_pct: 0.001,
    });

  const sortedItems = useMemo(() => {
    if (!run.data?.items) return [];
    const items = [...run.data.items];
    items.sort((a, b) => {
      if (!a.ok && !b.ok) return 0;
      if (!a.ok) return 1;
      if (!b.ok) return -1;
      const va =
        sortBy === "alpha" ? (a.alpha_pct ?? 0)
        : sortBy === "return" ? (a.report?.total_return_pct ?? 0)
        : sortBy === "sharpe" ? (a.report?.sharpe_ratio ?? 0)
        : -(a.report?.max_drawdown_pct ?? 0);  // dd 正值 → 倒序（低回撤排前）
      const vb =
        sortBy === "alpha" ? (b.alpha_pct ?? 0)
        : sortBy === "return" ? (b.report?.total_return_pct ?? 0)
        : sortBy === "sharpe" ? (b.report?.sharpe_ratio ?? 0)
        : -(b.report?.max_drawdown_pct ?? 0);
      return vb - va;
    });
    return items;
  }, [run.data, sortBy]);

  const sweepPager = usePagination(sortedItems, {
    defaultPageSize: 20,
    resetKey: `${run.data?.items.length ?? 0}-${sortBy}`,
  });

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-4 min-w-0">
        <Frame title="全表配置" meta="快速排名 · 不模拟交易；要看真实账户结果请用「回放」">
          <div className="px-4 pb-4 space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <Field label="起始日期">
                <input
                  type="date"
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
              <Field label="结束日期">
                <input
                  type="date"
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                  className="w-full h-8 px-2.5 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </Field>
            </div>
            <Field label="策略">
              {strategies.data && (
                <Select
                  value={strategyId}
                  onChange={setStrategyId}
                  wrapperClassName="w-full"
                  aria-label="策略"
                >
                  {strategies.data.items.map((s) => (
                    <option key={s.id} value={s.id}>{s.name}</option>
                  ))}
                </Select>
              )}
            </Field>
            {currentStrat && currentStrat.params.length > 0 && (
              <div className="space-y-2 pt-2 border-t border-line-subtle">
                <div className="label-caps">参数</div>
                {currentStrat.params.map((p) => (
                  <div key={p.name} className="flex items-center justify-between gap-2">
                    <span className="mono text-[11px] text-ink-secondary flex-1">
                      {p.label ?? p.name}
                    </span>
                    <input
                      type="number"
                      value={params[p.name] ?? p.default}
                      onChange={(e) =>
                        setParams({ ...params, [p.name]: parseFloat(e.target.value) })
                      }
                      step={p.step ?? 1}
                      className="h-7 w-24 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                    />
                  </div>
                ))}
              </div>
            )}
            <Field label="每只初始资金">
              <input
                type="number"
                value={initialCash}
                onChange={(e) => setInitialCash(parseFloat(e.target.value) || 0)}
                step={10000}
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <FormActions>
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={submit}
                disabled={run.isPending}
              >
                {run.isPending ? "运行中…" : "扫描自选列表"}
              </Button>
            </FormActions>
            {run.error && <ErrorBanner error={run.error} />}
            <p className="mono text-[10px] text-ink-tertiary">
              对当前自选列表全量逐只跑同一策略，对比筛选最适合的标的。
            </p>
          </div>
        </Frame>
      </div>

      <div className="lg:col-span-8 space-y-4 min-w-0">
        {!run.data && !run.isPending && !run.error && (
          <Frame title="自选列表扫描" meta="">
            <EmptyState
              title="尚未运行"
              description="左侧选策略 + 区间，一键自选列表 sweep"
            />
          </Frame>
        )}
        {run.isPending && (
          <Frame title="自选列表扫描" meta="计算中…">
            <SectionSkeleton height={260} />
          </Frame>
        )}
        {run.data && (
          <Frame
            title="自选列表扫描"
            meta={`${run.data.items.length} 只 · 按 ${SORT_LABELS[sortBy]} 排序`}
          >
            <div className="px-3 pb-3">
              <div className="mb-2 flex items-center gap-2 mono text-[11px] text-ink-tertiary">
                排序：
                {(["alpha", "return", "sharpe", "dd"] as SortKey[]).map((k) => (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setSortBy(k)}
                    className={cn(
                      "h-6 px-2 border tracking-wider",
                      sortBy === k
                        ? "border-accent text-accent bg-accent/[0.08]"
                        : "border-line-subtle text-ink-tertiary hover:text-ink-secondary",
                    )}
                  >
                    {SORT_LABELS[k]}
                  </button>
                ))}
              </div>
              <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-540px)] min-h-[300px]">
                <table className="w-full text-[11.5px] min-w-[760px]">
                  <thead className="sticky top-0 z-[1] bg-surface">
                    <tr className="border-b border-line-subtle bg-base/40">
                      <th className="label-caps text-left py-2 pl-3 font-medium">代码</th>
                      <th className="label-caps text-left py-2 font-medium">名称</th>
                      <th className="label-caps text-right py-2 font-medium">收益%</th>
                      <th
                        className="label-caps text-right py-2 font-medium"
                        title="Buy & Hold 基准：同期持有不动的收益率"
                      >
                        基准%
                      </th>
                      <th
                        className="label-caps text-right py-2 font-medium"
                        title="α (Alpha) = 策略收益 − 基准收益"
                      >
                        超额%
                      </th>
                      <th className="label-caps text-right py-2 font-medium">夏普</th>
                      <th className="label-caps text-right py-2 font-medium">回撤%</th>
                      <th className="label-caps text-right py-2 pr-3 font-medium">成交数</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sweepPager.sliced.map((it) => (
                      <tr
                        key={it.code}
                        className={cn(
                          "h-7 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30",
                          !it.ok && "opacity-50",
                        )}
                      >
                        <td className="mono text-ink-primary pl-3">
                          <StockLink code={it.code} />
                        </td>
                        <td className="truncate max-w-[120px]">
                          {it.name ? (
                            <StockLink code={it.code} name={it.name} show="name" />
                          ) : (
                            "—"
                          )}
                        </td>
                        {it.ok && it.report ? (
                          <>
                            <td className={cn("mono text-right", changeColor(it.report.total_return_pct))}>
                              {formatPercent(it.report.total_return_pct, { sign: false })}
                            </td>
                            <td className="mono text-right text-ink-tertiary">
                              {it.baseline_return_pct !== undefined
                                ? formatPercent(it.baseline_return_pct, { sign: false })
                                : "—"}
                            </td>
                            <td className={cn("mono text-right", changeColor(it.alpha_pct ?? 0))}>
                              {it.alpha_pct !== undefined
                                ? formatPercent(it.alpha_pct)
                                : "—"}
                            </td>
                            <td className="mono text-right">
                              {it.report.sharpe_ratio.toFixed(2)}
                            </td>
                            <td className="mono text-right text-down">
                              {formatPercent(it.report.max_drawdown_pct, { sign: false })}
                            </td>
                            <td className="mono text-right pr-3 text-ink-secondary">
                              {it.report.total_trades}
                            </td>
                          </>
                        ) : (
                          <td colSpan={6} className="text-ink-tertiary text-[10.5px] pr-3">
                            {it.error ?? "—"}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination
                pageIndex={sweepPager.pageIndex}
                pageSize={sweepPager.pageSize}
                total={sortedItems.length}
                totalPages={sweepPager.totalPages}
                onPageChange={sweepPager.setPageIndex}
                onPageSizeChange={sweepPager.setPageSize}
              />
            </div>
          </Frame>
        )}
      </div>
    </div>
  );
}
