"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatAmount, formatPercent, changeColor, formatChangeArrow } from "@/lib/format";
import type { ListResult, SingleBacktestResult, Strategy } from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import {
  ErrorBanner,
  SectionSkeleton,
  EmptyState,
} from "@/components/domain/States";
import { EquityChart } from "@/components/domain/EquityChart";

type TabId = "single" | "portfolio" | "optimize";

export default function BacktestPage() {
  const [tab, setTab] = useState<TabId>("single");

  return (
    <div>
      <PageHeader
        title="Backtest"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            SYNC
          </span>
        }
        meta={
          <span>
            单股 / 组合 同步运行；网格搜索（异步）Sprint 2 落地
          </span>
        }
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "single", label: "单股" },
            { id: "portfolio", label: "组合" },
            { id: "optimize", label: "网格搜索" },
          ]}
        />
      </div>

      {tab === "single" && <SingleTab />}
      {tab === "portfolio" && <PortfolioTab />}
      {tab === "optimize" && <OptimizeTab />}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function SingleTab() {
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
  });

  const [code, setCode] = useState("000001");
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
    run.mutate({
      code: code.trim(),
      start_date: start,
      end_date: end,
      strategy_id: strategyId,
      params,
      initial_cash: initialCash,
      commission: 0.00025,
    });
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* 表单 */}
      <div className="lg:col-span-4 min-w-0">
        <Frame title="single_form" meta="参数 + 区间">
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
                <select
                  value={strategyId}
                  onChange={(e) => setStrategyId(e.target.value)}
                  className="w-full h-8 px-2.5 text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                >
                  {strategies.data.items.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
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

            <Field label="初始资金">
              <input
                type="number"
                value={initialCash}
                onChange={(e) => setInitialCash(parseFloat(e.target.value) || 0)}
                step={10000}
                className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>

            <button
              type="button"
              onClick={submit}
              disabled={run.isPending}
              className="w-full h-8 mt-2 bg-accent hover:bg-accent-hover text-base text-[12.5px] font-medium disabled:opacity-60 flex items-center justify-center gap-1.5"
            >
              <Play className="w-3.5 h-3.5" strokeWidth={2} fill="currentColor" />
              {run.isPending ? "运行中…" : "运行回测"}
            </button>
          </div>
        </Frame>
      </div>

      {/* 结果 */}
      <div className="lg:col-span-8 space-y-4 min-w-0">
        {!run.data && !run.isPending && !run.error && (
          <Frame title="result" meta="">
            <EmptyState
              title="尚未运行回测"
              description="左侧填好参数后点 [运行回测]"
            />
          </Frame>
        )}
        {run.isPending && (
          <Frame title="result" meta="计算中…">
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
  return (
    <>
      <Frame
        title="performance"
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
        <Frame title="equity_curve" meta={`${data.equity.length} bars`}>
          <div className="px-3 pb-4">
            <EquityChart
              data={data.equity.map((p) => ({
                date: p.date,
                portfolio_value: p.value,
              }))}
              baseline={r.initial_cash}
              height={260}
            />
          </div>
        </Frame>
      )}

      <Frame
        title="trades"
        meta={`${data.trades_count} fills`}
      >
        <div className="px-0 pb-0 max-h-[400px] overflow-y-auto">
          {data.trades.length === 0 ? (
            <EmptyState
              title="期间内无成交"
              description="尝试改参数 / 时间区间"
            />
          ) : (
            <table className="w-full text-[12px]">
              <thead className="sticky top-0">
                <tr className="border-b border-line-subtle bg-base/80">
                  <th className="label-caps text-left py-2 pl-3 font-medium">date</th>
                  <th className="label-caps text-left py-2 font-medium">side</th>
                  <th className="label-caps text-right py-2 font-medium">price</th>
                  <th className="label-caps text-right py-2 font-medium">size</th>
                  <th className="label-caps text-right py-2 pr-3 font-medium">fee</th>
                </tr>
              </thead>
              <tbody>
                {data.trades.map((t, i) => (
                  <tr
                    key={i}
                    className="h-7 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                  >
                    <td className="mono text-ink-secondary pl-3">
                      {t.date}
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
          )}
        </div>
      </Frame>
    </>
  );
}

// ─────────────────────────────────────────────────────────── //
function PortfolioTab() {
  return (
    <Frame title="portfolio_backtest" meta="多只 watchlist 等权">
      <EmptyState
        title="组合回测"
        description="POST /api/backtest/portfolio 已就绪；UI 落地待 Sprint 2"
      />
    </Frame>
  );
}

function OptimizeTab() {
  return (
    <Frame title="grid_search" meta="异步任务 + SSE 进度">
      <EmptyState
        title="网格搜索（Sprint 2）"
        description="后端 backtest.optimizer 已就绪；异步任务系统需要先落地"
      />
    </Frame>
  );
}
