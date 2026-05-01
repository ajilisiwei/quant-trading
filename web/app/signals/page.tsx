"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatAmount, formatRelativeTime } from "@/lib/format";
import type { ScanResult, SignalItem } from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";

type TabId = "today" | "history";

export default function SignalsPage() {
  const [tab, setTab] = useState<TabId>("today");
  const queryClient = useQueryClient();

  const today = useQuery({
    queryKey: ["signals", "today"],
    queryFn: () => api<ScanResult>("/api/signals/today"),
  });

  const scan = useMutation({
    mutationFn: () =>
      api<ScanResult>("/api/signals/scan", { method: "POST", body: {} }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["signals"] }),
  });

  return (
    <div>
      <PageHeader
        title="Signals"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            SCAN
          </span>
        }
        meta={
          <span>
            {today.data?.scan_at
              ? `上次扫描 ${formatRelativeTime(today.data.scan_at)} (${today.data.duration_ms}ms)`
              : "尚未运行扫描"}
          </span>
        }
        actions={
          <button
            type="button"
            onClick={() => scan.mutate()}
            disabled={scan.isPending}
            className="h-8 px-3.5 bg-accent hover:bg-accent-hover text-base text-[12.5px] font-medium flex items-center gap-1.5 disabled:opacity-60"
          >
            <Play className="w-3.5 h-3.5" strokeWidth={2} fill="currentColor" />
            {scan.isPending ? "扫描中…" : "立即扫描"}
          </button>
        }
      />

      {/* KPI Strip */}
      {today.data && (
        <KPIStrip cols={4}>
          <KPI
            label="今日信号"
            value={String(
              today.data.total ??
                (today.data.passed ?? 0) + (today.data.blocked ?? 0),
            )}
            hint={`耗时 ${today.data.duration_ms}ms`}
          />
          <KPI
            label="放行"
            value={<span className="text-up">{today.data.passed}</span>}
            hint={`已写入 broker 流水`}
          />
          <KPI
            label="拦截"
            value={<span className="text-down">{today.data.blocked}</span>}
            hint="风控规则命中"
          />
          <KPI
            label="上次扫描"
            value={
              today.data.scan_at
                ? formatRelativeTime(today.data.scan_at)
                : "—"
            }
            hint={
              today.data.scan_at
                ? today.data.scan_at.split("T")[1]?.slice(0, 8)
                : "运行 [立即扫描]"
            }
          />
        </KPIStrip>
      )}

      <div className="my-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            {
              id: "today",
              label: "今日",
              badge:
                today.data?.total ??
                (today.data?.passed ?? 0) + (today.data?.blocked ?? 0),
            },
            { id: "history", label: "历史" },
          ]}
        />
      </div>

      {tab === "today" && (
        <div className="space-y-4">
          <Frame
            title="passed_signals"
            meta={`${today.data?.passed ?? 0} 条 · 已成交`}
          >
            {today.isLoading && <SectionSkeleton height={120} />}
            {today.error && <ErrorBanner error={today.error} />}
            {today.data && today.data.items.length === 0 && (
              <EmptyState
                title="无放行信号"
                description={
                  today.data.scan_at
                    ? "上次扫描未触发任何放行信号"
                    : "运行 [立即扫描]"
                }
              />
            )}
            {today.data && today.data.items.length > 0 && (
              <SignalGrid items={today.data.items} />
            )}
          </Frame>

          <Frame
            title="blocked_signals"
            meta={`${today.data?.blocked ?? 0} 条 · 风控拦截`}
          >
            {today.data && today.data.blocked_items.length === 0 && (
              <EmptyState
                title="无拦截"
                description="风控规则未拦截任何信号"
              />
            )}
            {today.data && today.data.blocked_items.length > 0 && (
              <SignalGrid items={today.data.blocked_items} blocked />
            )}
          </Frame>
        </div>
      )}

      {tab === "history" && <HistoryTab />}
    </div>
  );
}

function HistoryTab() {
  const list = useQuery({
    queryKey: ["signals", "history"],
    queryFn: () =>
      api<{ items: SignalItem[]; total: number; note?: string }>(
        "/api/signals/history",
      ),
  });
  return (
    <Frame title="signal_history" meta="未持久化">
      {list.isLoading && <SectionSkeleton height={120} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <EmptyState
          title="历史信号尚未持久化"
          description={list.data.note ?? "Sprint 2 升级为 SQLite 落库"}
        />
      )}
    </Frame>
  );
}

function SignalGrid({
  items,
  blocked = false,
}: {
  items: SignalItem[];
  blocked?: boolean;
}) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-px bg-line-subtle border-t border-line-subtle">
      {items.map((sig, i) => (
        <SignalCard key={`${sig.code}-${i}`} sig={sig} blocked={blocked} />
      ))}
    </div>
  );
}

function SignalCard({
  sig,
  blocked,
}: {
  sig: SignalItem;
  blocked: boolean;
}) {
  const sideTone =
    sig.type === "BUY"
      ? "bg-up/15 text-up"
      : sig.type === "SELL"
        ? "bg-down/15 text-down"
        : "bg-elevated text-ink-secondary";
  const accentColor =
    sig.type === "BUY" ? "bg-up" : sig.type === "SELL" ? "bg-down" : "bg-line";

  return (
    <div className="relative bg-base px-4 py-3">
      <span
        className={cn(
          "absolute left-0 top-0 bottom-0 w-0.5",
          blocked ? "bg-down" : accentColor,
        )}
      />
      <div className="flex items-start justify-between gap-2 mb-1">
        <div className="flex items-center gap-2 min-w-0">
          <span
            className={cn(
              "mono text-[10px] font-medium px-1.5 h-4 inline-flex items-center tracking-wider",
              blocked
                ? "border border-down/40 text-down"
                : sideTone,
            )}
          >
            {blocked ? `BLK·${sig.type}` : sig.type}
          </span>
          <span className="text-[12.5px] truncate">{sig.name}</span>
          <span className="mono text-[10.5px] text-ink-tertiary">
            {sig.code}
          </span>
        </div>
        <span className="mono text-[10px] text-ink-tertiary">
          {sig.date}
        </span>
      </div>
      <div className="flex items-baseline gap-2 mb-1">
        <span className="mono text-[15px] num-tight">
          {formatAmount(sig.price, "RMB")}
        </span>
        <span className="mono text-[10.5px] text-ink-tertiary">
          {sig.strategy}
        </span>
      </div>
      <div className="text-[11px] text-ink-secondary truncate">
        {sig.reason}
      </div>
      {blocked && sig.risk_reason && (
        <div className="mt-1.5 mono text-[10.5px] text-down">
          ⚠ {sig.risk_rule} · {sig.risk_reason}
        </div>
      )}
    </div>
  );
}
