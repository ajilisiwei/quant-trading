"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Microscope, Play } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  FactorICReport,
  FactorICValue,
  ICCurrentResponse,
  ICStatus,
  Playbook,
  ResearchScanResult,
  ResearchScanRow,
  ResearchScore,
  ResearchSignal,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { Select } from "@/components/domain/Select";
import { Pagination } from "@/components/domain/Pagination";
import { usePagination } from "@/lib/usePagination";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { StockLink } from "@/components/domain/StockLink";

type TabId = "scan" | "stock" | "playbooks" | "ic";

// ─────────────────────────────────────────────────────────── //
const SIGNAL_TONE: Record<
  ResearchSignal,
  { label: string; cls: string }
> = {
  STRONG_BUY: { label: "STRONG_BUY", cls: "bg-up/20 text-up border-up/40" },
  BUY: { label: "BUY", cls: "bg-up/10 text-up border-up/30" },
  HOLD: { label: "HOLD", cls: "bg-elevated text-ink-secondary border-line-subtle" },
  WAIT: {
    label: "WAIT",
    cls: "bg-warn/10 text-warn border-warn/30",
  },
  SELL: { label: "SELL", cls: "bg-down/10 text-down border-down/30" },
  STRONG_SELL: {
    label: "STRONG_SELL",
    cls: "bg-down/20 text-down border-down/40",
  },
};

function SignalChip({ signal }: { signal: ResearchSignal }) {
  const t = SIGNAL_TONE[signal];
  return (
    <span
      className={cn(
        "mono text-[10px] font-medium px-1.5 h-4 inline-flex items-center tracking-wider border whitespace-nowrap",
        t.cls,
      )}
    >
      {t.label}
    </span>
  );
}

function ScoreBar({ value }: { value: number }) {
  const tone =
    value >= 65 ? "bg-up" : value >= 50 ? "bg-accent" : value >= 35 ? "bg-warn" : "bg-down";
  return (
    <div className="flex items-center gap-2">
      <span className="mono text-[12px] num-tight w-9 text-right">
        {value.toFixed(1)}
      </span>
      <div className="flex-1 h-1.5 bg-elevated relative overflow-hidden">
        <div
          className={cn("absolute inset-y-0 left-0", tone)}
          style={{ width: `${Math.max(0, Math.min(100, value))}%` }}
        />
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
export default function ResearchPage() {
  const [tab, setTab] = useState<TabId>("scan");

  return (
    <div>
      <PageHeader
        title="研究"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            RESEARCH · MULTI-FACTOR
          </span>
        }
        meta={
          <span>
            选股 · 多因子打分 · 11 套交易剧本
          </span>
        }
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "scan", label: "评分扫描" },
            { id: "stock", label: "单股研究" },
            { id: "playbooks", label: "策略手册" },
            { id: "ic", label: "IC 监控" },
          ]}
        />
      </div>

      <TabPanel active={tab === "scan"}><ScanTab /></TabPanel>
      <TabPanel active={tab === "stock"}><StockTab /></TabPanel>
      <TabPanel active={tab === "playbooks"}><PlaybooksTab /></TabPanel>
      <TabPanel active={tab === "ic"}><ICMonitorTab /></TabPanel>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Scan Tab
// ─────────────────────────────────────────────────────────── //
function ScanTab() {
  const [minScore, setMinScore] = useState<string>("");
  const [signalFilter, setSignalFilter] = useState<string>("");
  const [lookbackDays, setLookbackDays] = useState<number>(120);

  const scan = useMutation({
    mutationFn: (body: {
      min_score?: number;
      only_signals?: string[];
      lookback_days: number;
    }) =>
      api<ResearchScanResult>("/api/research/scan", {
        method: "POST",
        body,
      }),
  });

  const submit = () => {
    const body: {
      min_score?: number;
      only_signals?: string[];
      lookback_days: number;
    } = { lookback_days: lookbackDays };
    if (minScore) body.min_score = Number(minScore);
    if (signalFilter) body.only_signals = [signalFilter];
    scan.mutate(body);
  };

  const okItems = useMemo(
    () => scan.data?.items.filter((it) => it.ok) ?? [],
    [scan.data],
  );
  const failedItems = useMemo(
    () => scan.data?.items.filter((it) => !it.ok) ?? [],
    [scan.data],
  );
  const pagination = usePagination(okItems);

  return (
    <div className="space-y-4">
      <Frame title="扫描配置" meta="watchlist 全量评分扫描">
        <div className="px-4 pb-4 grid grid-cols-1 md:grid-cols-[160px_160px_180px_1fr] gap-3 items-end">
          <Field label="回看天数">
            <Select
              size="sm"
              value={String(lookbackDays)}
              onChange={(v) => setLookbackDays(parseInt(String(v), 10))}
              options={[
                { value: "60", label: "60 天" },
                { value: "90", label: "90 天" },
                { value: "120", label: "120 天" },
                { value: "180", label: "180 天" },
                { value: "365", label: "365 天" },
              ]}
            />
          </Field>
          <Field label="最低分数">
            <input
              type="number"
              min={0}
              max={100}
              step={5}
              value={minScore}
              onChange={(e) => setMinScore(e.target.value)}
              placeholder="不限"
              className="h-7 w-full px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent"
            />
          </Field>
          <Field label="信号过滤">
            <Select
              size="sm"
              value={signalFilter}
              onChange={(v) => setSignalFilter(String(v))}
              options={[
                { value: "", label: "全部" },
                { value: "STRONG_BUY", label: "STRONG_BUY 强买" },
                { value: "BUY", label: "BUY 买入" },
                { value: "HOLD", label: "HOLD 持有" },
                { value: "WAIT", label: "WAIT 观望" },
                { value: "SELL", label: "SELL 卖出" },
                { value: "STRONG_SELL", label: "STRONG_SELL 强卖" },
              ]}
            />
          </Field>
          <button
            type="button"
            onClick={submit}
            disabled={scan.isPending}
            className="h-8 px-4 bg-accent hover:bg-accent-hover text-base text-[12.5px] font-medium disabled:opacity-60 flex items-center justify-center gap-1.5 self-end"
          >
            <Play className="w-3.5 h-3.5" strokeWidth={2} fill="currentColor" />
            {scan.isPending ? "扫描中…" : "运行扫描"}
          </button>
        </div>
      </Frame>

      {scan.error && <ErrorBanner error={scan.error} />}
      {!scan.data && !scan.isPending && (
        <Frame title="扫描结果" meta="">
          <EmptyState
            title="尚未运行扫描"
            description="选择参数后点 [运行扫描]，扫描会基于 watchlist 全量评分并按分数降序排列"
          />
        </Frame>
      )}
      {scan.isPending && (
        <Frame title="扫描结果" meta="计算中…">
          <SectionSkeleton height={260} />
        </Frame>
      )}

      {scan.data && (
        <Frame
          title="扫描结果"
          meta={`${scan.data.total} 只 · 成功 ${scan.data.ok} · 失败 ${scan.data.failed}`}
        >
          {okItems.length === 0 && (
            <EmptyState
              title={
                scan.data.note
                  ? scan.data.note
                  : "无满足条件的标的"
              }
              description="放宽 min_score / only_signals 或扩展 watchlist"
            />
          )}
          {okItems.length > 0 && (
            <>
              <ScanResultTable rows={pagination.sliced} />
              <Pagination
                pageIndex={pagination.pageIndex}
                pageSize={pagination.pageSize}
                total={okItems.length}
                totalPages={pagination.totalPages}
                isFetching={false}
                onPageChange={pagination.setPageIndex}
                onPageSizeChange={pagination.setPageSize}
              />
            </>
          )}
          {failedItems.length > 0 && (
            <div className="px-3 pb-3">
              <details>
                <summary className="cursor-pointer label-caps text-ink-tertiary py-1.5">
                  失败 {failedItems.length} 只 · 点击展开
                </summary>
                <div className="mt-1 space-y-0.5">
                  {failedItems.map((it) => (
                    <div
                      key={it.code}
                      className="mono text-[10.5px] text-down px-3"
                    >
                      {it.code} {it.name && `(${it.name})`} —{" "}
                      <span className="text-ink-tertiary">{it.error}</span>
                    </div>
                  ))}
                </div>
              </details>
            </div>
          )}
        </Frame>
      )}
    </div>
  );
}

function ScanResultTable({ rows }: { rows: ResearchScanRow[] }) {
  return (
    <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-460px)] min-h-[300px]">
      <table className="w-full text-[12px] min-w-[920px]">
        <thead className="sticky top-0 z-[1] bg-surface">
          <tr className="border-b border-line-subtle bg-base/40">
            <th className="label-caps text-left py-2 pl-3 font-medium">
              code
            </th>
            <th className="label-caps text-left py-2 font-medium">名称</th>
            <th className="label-caps text-right py-2 font-medium">价格</th>
            <th className="label-caps text-right py-2 font-medium pr-2">
              MA
            </th>
            <th className="label-caps text-right py-2 font-medium">乖离</th>
            <th className="label-caps text-right py-2 font-medium">RSI14</th>
            <th className="label-caps text-right py-2 font-medium">量比</th>
            <th className="label-caps text-left py-2 font-medium">信号</th>
            <th className="label-caps text-left py-2 pr-3 font-medium w-[260px]">
              综合分
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={r.code}
              className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
            >
              <td className="mono text-ink-primary pl-3">
                <StockLink code={r.code} />
              </td>
              <td className="truncate max-w-[120px]">
                {r.name ? (
                  <StockLink code={r.code} name={r.name} show="name" />
                ) : (
                  "—"
                )}
              </td>
              <td className="mono text-right">
                {r.last_close != null ? r.last_close.toFixed(2) : "—"}
              </td>
              <td className="mono text-[10.5px] text-right pr-2">
                {r.indicators?.ma.label.replace("_", " ") ?? "—"}
              </td>
              <td className="mono text-right text-[11px]">
                {r.indicators ? (
                  <span
                    className={cn(
                      r.indicators.bias.chasing
                        ? "text-warn"
                        : "text-ink-secondary",
                    )}
                  >
                    {r.indicators.bias.bias_ma5_pct >= 0 ? "+" : ""}
                    {r.indicators.bias.bias_ma5_pct.toFixed(1)}%
                  </span>
                ) : (
                  "—"
                )}
              </td>
              <td className="mono text-right text-[11px]">
                {r.indicators?.rsi.rsi14.toFixed(1) ?? "—"}
              </td>
              <td className="mono text-right text-[11px]">
                {r.indicators?.volume.ratio.toFixed(2) ?? "—"}
              </td>
              <td>
                {r.signal && <SignalChip signal={r.signal} />}
              </td>
              <td className="pr-3">
                {r.score != null ? <ScoreBar value={r.score} /> : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Stock Tab
// ─────────────────────────────────────────────────────────── //
function StockTab() {
  const [code, setCode] = useState("");
  const [submitted, setSubmitted] = useState<string>("");

  const score = useQuery({
    enabled: submitted.length > 0,
    queryKey: ["research", "score", submitted],
    queryFn: () =>
      api<ResearchScore>(`/api/research/score/${encodeURIComponent(submitted)}`),
  });

  return (
    <div className="space-y-4">
      <Frame title="单股查询" meta="单只标的多因子研究">
        <div className="px-4 pb-4 flex items-end gap-3">
          <Field label="代码">
            <input
              type="text"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") setSubmitted(code.trim());
              }}
              placeholder="600519"
              className="h-7 w-32 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent"
            />
          </Field>
          <button
            type="button"
            onClick={() => setSubmitted(code.trim())}
            disabled={score.isFetching || !code.trim()}
            className="h-8 px-4 bg-accent hover:bg-accent-hover text-base text-[12.5px] font-medium disabled:opacity-60 flex items-center justify-center gap-1.5"
          >
            <Microscope className="w-3.5 h-3.5" strokeWidth={2} />
            {score.isFetching ? "计算中…" : "运行研究"}
          </button>
        </div>
      </Frame>

      {score.error && <ErrorBanner error={score.error} />}
      {score.isLoading && <SectionSkeleton height={300} />}
      {score.data && <StockDetail data={score.data} />}
      {!submitted && !score.isLoading && (
        <Frame title="单股评分" meta="">
          <EmptyState
            title="请输入股票代码"
            description="输入 6 位 A 股代码（如 600519）后回车或点 [运行研究]，可从 watchlist 或 K 线页面直接跳转"
          />
        </Frame>
      )}
    </div>
  );
}

function StockDetail({ data }: { data: ResearchScore }) {
  const ind = data.indicators;
  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* 综合分 + 信号 */}
      <div className="lg:col-span-5 space-y-4">
        <Frame title="综合" meta={data.last_date}>
          <div className="px-4 pb-4 space-y-3">
            <div className="flex items-baseline gap-3">
              <span className="mono text-[24px] num-tight">
                {data.code}
              </span>
              <span className="text-[14px]">{data.name || "—"}</span>
            </div>
            <div className="flex items-baseline gap-3 mt-1">
              <span className="mono text-[36px] num-tight">
                {data.last_close.toFixed(2)}
              </span>
              <SignalChip signal={data.signal} />
            </div>
            <div className="pt-2">
              <div className="label-caps mb-1.5">综合研究分</div>
              <ScoreBar value={data.score} />
            </div>
            <div className="pt-2 grid grid-cols-2 gap-2">
              {Object.entries(data.sub_scores).map(([k, v]) => (
                <div key={k} className="space-y-1">
                  <div className="flex items-center justify-between mono text-[10.5px]">
                    <span className="text-ink-tertiary uppercase tracking-wider">
                      {k}
                    </span>
                    <span className="num-tight">{v.toFixed(1)}</span>
                  </div>
                  <div className="h-1 bg-elevated relative overflow-hidden">
                    <div
                      className={cn(
                        "absolute inset-y-0 left-0",
                        v >= 65
                          ? "bg-up"
                          : v >= 50
                            ? "bg-accent"
                            : v >= 35
                              ? "bg-warn"
                              : "bg-down",
                      )}
                      style={{ width: `${Math.min(100, v)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </Frame>

        <Frame title="利弊分析" meta={`${data.reasons.length}+ / ${data.risks.length}-`}>
          <div className="px-4 pb-4 space-y-3">
            {data.reasons.length > 0 && (
              <div>
                <div className="label-caps mb-1.5 text-up">利好理由</div>
                <ul className="space-y-1">
                  {data.reasons.map((r, i) => (
                    <li
                      key={i}
                      className="text-[12px] text-ink-secondary leading-snug"
                    >
                      <span className="text-up mr-1.5">▲</span>
                      {r}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {data.risks.length > 0 && (
              <div>
                <div className="label-caps mb-1.5 text-down">风险提示</div>
                <ul className="space-y-1">
                  {data.risks.map((r, i) => (
                    <li
                      key={i}
                      className="text-[12px] text-ink-secondary leading-snug"
                    >
                      <span className="text-down mr-1.5">▼</span>
                      {r}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {data.reasons.length === 0 && data.risks.length === 0 && (
              <div className="text-[11.5px] text-ink-tertiary">
                无突出利好或风险
              </div>
            )}
          </div>
        </Frame>
      </div>

      {/* 因子明细 */}
      <div className="lg:col-span-7 space-y-4">
        <Frame title="因子明细" meta="因子明细">
          <div className="px-4 pb-4 grid grid-cols-2 gap-x-6 gap-y-3 text-[11.5px]">
            <Stat label="MA 排列" value={ind.ma.label} />
            <Stat
              label="趋势强度"
              value={`${ind.ma.strength.toFixed(0)} / 100`}
            />
            <Stat
              label="MA5"
              value={ind.ma.ma5.toFixed(2)}
            />
            <Stat
              label="MA10"
              value={ind.ma.ma10.toFixed(2)}
            />
            <Stat
              label="MA20"
              value={ind.ma.ma20.toFixed(2)}
            />
            <Stat
              label="MA60"
              value={ind.ma.ma60 != null ? ind.ma.ma60.toFixed(2) : "—"}
            />

            <Stat
              label="MA5 乖离"
              value={`${ind.bias.bias_ma5_pct >= 0 ? "+" : ""}${ind.bias.bias_ma5_pct.toFixed(2)}%`}
              tone={ind.bias.chasing ? "warn" : "neutral"}
            />
            <Stat
              label="乖离判定"
              value={ind.bias.label}
            />

            <Stat
              label="MACD DIF"
              value={ind.macd.dif.toFixed(3)}
            />
            <Stat
              label="MACD DEA"
              value={ind.macd.dea.toFixed(3)}
            />
            <Stat
              label="MACD BAR"
              value={ind.macd.bar.toFixed(3)}
              tone={ind.macd.bar > 0 ? "up" : "down"}
            />
            <Stat
              label="MACD 状态"
              value={
                ind.macd.cross === "GOLDEN_CROSS"
                  ? "金叉"
                  : ind.macd.cross === "DEATH_CROSS"
                    ? "死叉"
                    : ind.macd.above_zero
                      ? "零轴上方"
                      : "零轴下方"
              }
              tone={
                ind.macd.cross === "GOLDEN_CROSS"
                  ? "up"
                  : ind.macd.cross === "DEATH_CROSS"
                    ? "down"
                    : "neutral"
              }
            />

            <Stat label="RSI(6)" value={ind.rsi.rsi6.toFixed(2)} />
            <Stat
              label="RSI(14)"
              value={ind.rsi.rsi14.toFixed(2)}
              tone={
                ind.rsi.label === "OVERBOUGHT"
                  ? "warn"
                  : ind.rsi.label === "OVERSOLD"
                    ? "down"
                    : "neutral"
              }
            />

            <Stat
              label="量比 (5d)"
              value={ind.volume.ratio.toFixed(2)}
            />
            <Stat
              label="量价状态"
              value={ind.volume.label}
            />

            <Stat
              label="近 20 日支撑"
              value={ind.support_resistance.support.toFixed(2)}
            />
            <Stat
              label="近 20 日阻力"
              value={ind.support_resistance.resistance.toFixed(2)}
            />
            <Stat
              label="距支撑"
              value={`${ind.support_resistance.distance_to_support_pct.toFixed(2)}%`}
            />
            <Stat
              label="距阻力"
              value={`${ind.support_resistance.distance_to_resistance_pct.toFixed(2)}%`}
              tone={
                ind.support_resistance.distance_to_resistance_pct <= 1.5
                  ? "warn"
                  : "neutral"
              }
            />
          </div>
        </Frame>
      </div>
    </div>
  );
}

function Stat({
  label,
  value,
  tone = "neutral",
}: {
  label: string;
  value: string;
  tone?: "up" | "down" | "warn" | "neutral";
}) {
  return (
    <div>
      <div className="label-caps mb-0.5">{label}</div>
      <div
        className={cn(
          "mono num-tight text-[13px]",
          tone === "up" && "text-up",
          tone === "down" && "text-down",
          tone === "warn" && "text-warn",
          tone === "neutral" && "text-ink-primary",
        )}
      >
        {value}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Playbooks Tab
// ─────────────────────────────────────────────────────────── //
function PlaybooksTab() {
  const list = useQuery({
    queryKey: ["research", "playbooks"],
    queryFn: () =>
      api<{ items: Playbook[]; total: number }>("/api/research/playbooks"),
  });

  const [activeId, setActiveId] = useState<string | null>(null);
  useEffect(() => {
    if (!activeId && list.data?.items?.length) {
      setActiveId(list.data.items[0].id);
    }
  }, [list.data, activeId]);

  if (list.isLoading) return <SectionSkeleton height={300} />;
  if (list.error) return <ErrorBanner error={list.error} />;
  if (!list.data) return null;

  const active = list.data.items.find((p) => p.id === activeId) ?? null;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-4">
        <Frame title="策略目录" meta={`${list.data.total} 套`}>
          <div className="border-t border-line-subtle">
            {list.data.items.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setActiveId(p.id)}
                className={cn(
                  "w-full text-left px-4 py-2.5 border-b border-line-subtle hover:bg-elevated/30 last:border-b-0",
                  activeId === p.id && "bg-accent/[0.06]",
                )}
              >
                <div className="flex items-center justify-between gap-2 mb-0.5">
                  <span className="mono text-[11px] text-ink-tertiary">
                    {p.id}
                  </span>
                  {p.backtest_id && (
                    <span className="mono text-[9.5px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-tertiary">
                      可回测
                    </span>
                  )}
                </div>
                <div className="text-[12.5px] text-ink-primary">
                  {p.name}
                </div>
                <div className="text-[10.5px] text-ink-tertiary truncate">
                  {p.regime}
                </div>
              </button>
            ))}
          </div>
        </Frame>
      </div>

      <div className="lg:col-span-8">
        {active && <PlaybookDetail playbook={active} />}
      </div>
    </div>
  );
}

function PlaybookDetail({ playbook }: { playbook: Playbook }) {
  return (
    <div className="space-y-4">
      <Frame
        title={playbook.id}
        meta={playbook.regime}
      >
        <div className="px-4 pb-4 space-y-4">
          <div>
            <div className="text-[18px] font-medium mb-1.5">
              {playbook.name}
            </div>
            <div className="text-[12.5px] text-ink-secondary leading-relaxed">
              {playbook.summary}
            </div>
          </div>

          <div>
            <div className="label-caps mb-1.5 text-up">入场信号</div>
            <ul className="space-y-1">
              {playbook.entry_signals.map((s, i) => (
                <li
                  key={i}
                  className="text-[12px] text-ink-secondary leading-snug pl-4 relative"
                >
                  <span className="text-up absolute left-0">▲</span>
                  {s}
                </li>
              ))}
            </ul>
          </div>

          <div>
            <div className="label-caps mb-1.5 text-down">离场信号</div>
            <ul className="space-y-1">
              {playbook.exit_signals.map((s, i) => (
                <li
                  key={i}
                  className="text-[12px] text-ink-secondary leading-snug pl-4 relative"
                >
                  <span className="text-down absolute left-0">▼</span>
                  {s}
                </li>
              ))}
            </ul>
          </div>

          <div>
            <div className="label-caps mb-1.5">仓位规则</div>
            <div className="text-[12px] text-ink-secondary leading-relaxed">
              {playbook.position_sizing}
            </div>
          </div>

          <div>
            <div className="label-caps mb-1.5 text-warn">风险点</div>
            <ul className="space-y-1">
              {playbook.risks.map((s, i) => (
                <li
                  key={i}
                  className="text-[12px] text-ink-secondary leading-snug pl-4 relative"
                >
                  <span className="text-warn absolute left-0">!</span>
                  {s}
                </li>
              ))}
            </ul>
          </div>

          {playbook.backtest_id && (
            <div className="pt-2 border-t border-line-subtle">
              <div className="mono text-[10.5px] text-ink-tertiary">
                可在「回测」页面用 strategy_id ={" "}
                <span className="text-accent">
                  {playbook.backtest_id}
                </span>{" "}
                做参数搜索
              </div>
            </div>
          )}
        </div>
      </Frame>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// IC 监控 Tab
// ─────────────────────────────────────────────────────────── //
const IC_STATUS_TONE: Record<
  ICStatus,
  { label: string; cls: string }
> = {
  healthy: {
    label: "HEALTHY",
    cls: "bg-up/10 text-up border-up/30",
  },
  warning: {
    label: "WARNING",
    cls: "bg-warn/10 text-warn border-warn/30",
  },
  failing: {
    label: "FAILING",
    cls: "bg-down/10 text-down border-down/30",
  },
};

function ICStatusBadge({ status }: { status: ICStatus }) {
  const t = IC_STATUS_TONE[status] ?? IC_STATUS_TONE.warning;
  return (
    <span
      className={cn(
        "mono text-[10px] px-1.5 h-4 inline-flex items-center border tracking-wider",
        t.cls,
      )}
    >
      {t.label}
    </span>
  );
}

function _formatIC(ic: FactorICValue | null): string {
  if (!ic) return "n/a";
  const sign = ic.ic_value >= 0 ? "+" : "";
  return `${sign}${ic.ic_value.toFixed(4)} (n=${ic.sample_size})`;
}

function ICMonitorTab() {
  const current = useQuery({
    queryKey: ["ic-current"],
    queryFn: () => api<ICCurrentResponse>("/api/research/ic/current"),
  });

  if (current.isPending) {
    return (
      <Frame title="IC 当期" meta="">
        <SectionSkeleton height={260} />
      </Frame>
    );
  }
  if (current.error) {
    return <ErrorBanner error={current.error} />;
  }
  const data = current.data;
  if (!data || !data.period_label) {
    return (
      <Frame title="IC 当期" meta="">
        <EmptyState
          title="尚无 IC 报告"
          description="每月 1 号 02:00 由 cron 自动生成。手动触发：python -m scripts.ic_monthly"
        />
      </Frame>
    );
  }

  const reports = Object.values(data.reports ?? {});
  const failing = data.failing_factors ?? [];
  const proposed = data.proposed_weight_adjustments;

  return (
    <div className="space-y-4">
      {failing.length > 0 && (
        <div className="px-4 py-3 bg-down/10 border border-down/30 text-down text-[12.5px]">
          <span className="font-medium">⚠ 失效因子告警：</span>
          <span className="mono ml-2">
            {failing.join(", ")}
          </span>
          <span className="ml-2 text-ink-secondary">
            （连续 3 个月 |IC| &lt; 0.02，建议人工 review 后剔除或反向）
          </span>
        </div>
      )}

      <Frame
        title="IC 因子表"
        meta={`${data.period_label} · ${reports.length} 因子`}
      >
        <div className="overflow-x-auto overflow-y-auto max-h-[calc(100vh-460px)] min-h-[260px]">
          <table className="w-full text-[12.5px] mono">
            <thead className="sticky top-0 z-[1] bg-surface text-ink-muted border-b border-line-subtle">
              <tr>
                <th className="text-left px-3 py-2">因子</th>
                <th className="text-right px-3 py-2">IC 30d</th>
                <th className="text-right px-3 py-2">IC 60d</th>
                <th className="text-right px-3 py-2">IC 90d</th>
                <th className="text-center px-3 py-2">连续失效</th>
                <th className="text-center px-3 py-2">状态</th>
                <th className="text-right px-3 py-2">当前权重</th>
                <th className="text-right px-3 py-2">提议权重</th>
              </tr>
            </thead>
            <tbody>
              {reports.map((rep: FactorICReport) => (
                <tr
                  key={rep.factor_name}
                  className="border-b border-line-subtle/50 hover:bg-elevated/40"
                >
                  <td className="px-3 py-2 font-medium">{rep.factor_name}</td>
                  <td className="px-3 py-2 text-right">
                    {_formatIC(rep.ic_30d)}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {_formatIC(rep.ic_60d)}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {_formatIC(rep.ic_90d)}
                  </td>
                  <td className="px-3 py-2 text-center">
                    {rep.consecutive_failing_months > 0
                      ? `${rep.consecutive_failing_months} 月`
                      : "—"}
                  </td>
                  <td className="px-3 py-2 text-center">
                    <ICStatusBadge status={rep.status} />
                  </td>
                  <td className="px-3 py-2 text-right">
                    {rep.current_weight.toFixed(2)}
                  </td>
                  <td
                    className={cn(
                      "px-3 py-2 text-right",
                      rep.proposed_weight !== null &&
                        rep.proposed_weight !== rep.current_weight
                        ? rep.proposed_weight > rep.current_weight
                          ? "text-up"
                          : "text-down"
                        : "text-ink-muted",
                    )}
                  >
                    {rep.proposed_weight !== null
                      ? rep.proposed_weight.toFixed(2)
                      : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Frame>

      {proposed && Object.keys(proposed).length > 0 && (
        <Frame
          title="权重调整建议"
          meta="当前 vs 提议（仅展示，需走人工审核 approve 后才生效）"
        >
          <div className="px-4 pb-4 space-y-2">
            {Object.entries(proposed).map(([name, weight]) => {
              const current = data.reports?.[name]?.current_weight ?? 0;
              const delta = weight - current;
              const max = Math.max(
                ...Object.values(proposed).map((v) => Number(v)),
                ...Object.values(data.reports ?? {}).map(
                  (r) => r.current_weight,
                ),
              );
              const widthCurrent = max > 0 ? (current / max) * 100 : 0;
              const widthProposed = max > 0 ? (weight / max) * 100 : 0;
              return (
                <div key={name} className="text-[12px]">
                  <div className="flex items-center justify-between mb-1">
                    <span className="mono">{name}</span>
                    <span className="mono text-ink-secondary">
                      {current.toFixed(2)} →{" "}
                      <span
                        className={
                          delta > 0
                            ? "text-up"
                            : delta < 0
                              ? "text-down"
                              : ""
                        }
                      >
                        {weight.toFixed(2)}
                      </span>
                    </span>
                  </div>
                  <div className="space-y-1">
                    <div className="h-1.5 bg-elevated relative">
                      <div
                        className="absolute inset-y-0 left-0 bg-ink-muted"
                        style={{ width: `${widthCurrent}%` }}
                      />
                    </div>
                    <div className="h-1.5 bg-elevated relative">
                      <div
                        className={cn(
                          "absolute inset-y-0 left-0",
                          delta >= 0 ? "bg-up" : "bg-down",
                        )}
                        style={{ width: `${widthProposed}%` }}
                      />
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </Frame>
      )}

      {data.summary_md && (
        <Frame title="IC 摘要原文" meta="飞书推送原文">
          <pre className="px-4 pb-4 mono text-[11.5px] whitespace-pre-wrap text-ink-secondary">
            {data.summary_md}
          </pre>
        </Frame>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Helpers
// ─────────────────────────────────────────────────────────── //
function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="label-caps mb-1 block">{label}</span>
      {children}
    </label>
  );
}
