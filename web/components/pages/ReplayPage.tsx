"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { api } from "@/lib/api";
import { PageHeader } from "@/components/domain/PageHeader";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { Frame } from "@/components/domain/Frame";
import { IntradayReplayTab } from "@/components/domain/IntradayReplayTab";
import { Button } from "@/components/ui/Button";
import { FormActions } from "@/components/ui/FormActions";
import { ErrorBanner } from "@/components/domain/States";
import { cn } from "@/lib/cn";

// ─────────────────────────────────────────────────────────── //
// 实盘演练 — 专注信号触发链路验证（不再做 P&L 回测，那个去【策略评测】）
// 三档：
//   - 日级信号演练 (EOD × N 日 — 验证 daily_signal_scan 链路)
//   - 盘中演练     (5min × 1 日 — 验证 intraday_signal_scan 链路)
//   - 休市日联调   (EOD × 1 日 — 周末 / 节假日彩排)
// ─────────────────────────────────────────────────────────── //
type ReplayTabId = "daily-signal" | "intraday" | "live-day";

export default function ReplayPage() {
  const [tab, setTab] = useState<ReplayTabId>("daily-signal");

  return (
    <div className="space-y-5">
      <PageHeader
        title="实盘演练"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            REPLAY · 真链路
          </span>
        }
        meta={
          <span>
            目标：<span className="text-ink-secondary">验证信号触发链路</span>。
            <span className="text-ink-tertiary"> 真账户 / 真风控 / 真撮合 / 飞书强制沙盒 / 写 signals.db。</span>
            <span className="mx-2 text-ink-muted">|</span>
            要做策略 P&amp;L 回测请去
            <span className="text-accent"> 策略评测</span>
          </span>
        }
      />

      <Tabs
        active={tab}
        onChange={(id) => setTab(id as ReplayTabId)}
        tabs={[
          { id: "daily-signal", label: "日级信号演练" },
          { id: "intraday", label: "盘中演练" },
          { id: "live-day", label: "休市日联调" },
        ]}
      />

      <TabPanel active={tab === "daily-signal"}>
        <DailySignalReplayTab />
      </TabPanel>

      <TabPanel active={tab === "intraday"}>
        <div className="mb-3 px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
          单日 × 5min bar × N 个 (code, strategy) 订阅。VirtualClock 加速回放，触发
          intraday_signal_scan 完整链路（落 signals.db + 飞书沙盒）。
        </div>
        <IntradayReplayTab />
      </TabPanel>

      <TabPanel active={tab === "live-day"}>
        <LiveDayTab />
      </TabPanel>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 日级信号演练 (Phase 2 stub) — POST /api/replay/daily-signal
// ─────────────────────────────────────────────────────────── //
function DailySignalReplayTab() {
  return (
    <div className="space-y-4">
      <div className="px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
        EOD × N 日 — 在历史 N 天数据上循环跑 daily_signal_scan，看每日产生的
        BUY/SELL 信号 + 风控放行 / 拦截 + 飞书沙盒推送对账。和盘中演练对称的
        日线版本.
      </div>
      <Frame title="日级信号演练" meta="即将上线">
        <div className="px-4 pb-4 pt-2 mono text-[12px] text-ink-tertiary leading-relaxed">
          此 tab 待实现（Phase 2）。当前可以用以下两个 tab 替代：
          <ul className="list-disc pl-5 mt-2 space-y-1">
            <li>
              <span className="text-ink-secondary">休市日联调</span>：单日 EOD
              触发，跑一遍完整链路看效果
            </li>
            <li>
              <span className="text-ink-secondary">盘中演练</span>：单日 5min
              触发，但仅 AI/DSL 策略
            </li>
            <li>
              <span className="text-ink-secondary">策略评测 → 多账户回放</span>：
              多日多账户 P&amp;L 回测（之前的"日级演练"，已迁过去）
            </li>
          </ul>
        </div>
      </Frame>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 休市日联调
// ─────────────────────────────────────────────────────────── //
interface LiveDayResult {
  target_date: string;
  use_real_accounts?: boolean;
  eod?: {
    total_signals?: number;
    signals_passed?: number;
    signals_blocked?: number;
    accounts_processed?: number[] | string[];
    duration_ms?: number;
  };
  match?: {
    duration_ms?: number;
    [key: string]: unknown;
  } | null;
  sandbox?: {
    enabled?: boolean;
    captured_count?: number;
    messages?: unknown[];
  };
}

function LiveDayTab() {
  const [targetDate, setTargetDate] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - 1);
    return d.toISOString().slice(0, 10);
  });
  const [useRealAccounts, setUseRealAccounts] = useState(false);
  const [forceSandbox, setForceSandbox] = useState(true);
  const [result, setResult] = useState<LiveDayResult | null>(null);

  const run = useMutation({
    mutationFn: (body: object) =>
      api<LiveDayResult>("/api/replay/live-day", { method: "POST", body }),
    onSuccess: (data) => setResult(data),
  });

  const submit = () => {
    setResult(null);
    run.mutate({
      target_date: targetDate,
      use_real_accounts: useRealAccounts,
      force_sandbox_feishu: forceSandbox,
    });
  };

  return (
    <div className="space-y-4">
      <div className="px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
        把虚拟时钟设到 target_date，跑一次完整的 EOD pipeline + 撮合。
        默认临时账户克隆，只看流程不落库；勾选「真账户」会写真实 ``data/accounts.db``（生产联调用）。
      </div>

      <Frame title="联调配置" meta="POST /api/replay/live-day">
        <div className="px-4 pb-4 pt-2 space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
            <div className="md:col-span-3">
              <span className="label-caps">目标日期</span>
              <div className="mt-1">
                <input
                  type="date"
                  value={targetDate}
                  onChange={(e) => setTargetDate(e.target.value)}
                  className="w-full h-7 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </div>
            </div>
            <div className="md:col-span-9 flex items-end gap-4 flex-wrap text-[11.5px]">
              <Toggle
                checked={useRealAccounts}
                onChange={setUseRealAccounts}
                label="真账户（会落库 data/accounts.db）"
              />
              <Toggle
                checked={forceSandbox}
                onChange={setForceSandbox}
                label="强制飞书沙盒"
              />
            </div>
          </div>

          {useRealAccounts && (
            <div className="px-3 py-2 mono text-[11px] text-warn border border-warn/40 bg-warn/10">
              ⚠ 真账户模式：信号会真写入 data/accounts.db / pending.db，与生产 EOD
              同等效果。仅在「休市日联调」目的下使用。
            </div>
          )}

          {run.error && <ErrorBanner error={run.error} />}

          <FormActions align="between">
            <div className="text-[10.5px] mono text-ink-tertiary">
              {targetDate} ·{" "}
              {useRealAccounts ? "真账户" : "临时账户"} ·{" "}
              {forceSandbox ? "沙盒推送" : "真飞书"}
            </div>
            <Button
              variant="primary"
              leftIcon={<Play strokeWidth={2} fill="currentColor" />}
              onClick={submit}
              disabled={run.isPending}
            >
              {run.isPending ? "运行中…" : "开始联调"}
            </Button>
          </FormActions>
        </div>
      </Frame>

      {result && (
        <Frame title="联调结果" meta={result.target_date}>
          <div className="px-4 pb-4 pt-2 space-y-3">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mono text-[11.5px]">
              <Stat
                label="EOD 信号"
                value={`${result.eod?.signals_passed ?? 0} 放 / ${result.eod?.signals_blocked ?? 0} 拦`}
              />
              <Stat
                label="处理账户"
                value={result.eod?.accounts_processed?.length ?? 0}
              />
              <Stat
                label="EOD 耗时"
                value={
                  result.eod?.duration_ms != null
                    ? `${result.eod.duration_ms} ms`
                    : "—"
                }
              />
              <Stat
                label="沙盒新增"
                value={result.sandbox?.captured_count ?? 0}
                color="text-accent"
              />
            </div>
            <details className="mono text-[11px]">
              <summary className="cursor-pointer text-ink-tertiary hover:text-ink-secondary">
                展开完整 JSON
              </summary>
              <pre className="mt-2 px-3 py-2 bg-base border border-line-subtle text-[10.5px] overflow-x-auto max-h-[280px]">
                {JSON.stringify(result, null, 2)}
              </pre>
            </details>
          </div>
        </Frame>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// helpers
// ─────────────────────────────────────────────────────────── //
function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
}) {
  return (
    <label className="inline-flex items-center gap-1.5 cursor-pointer">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="w-3 h-3"
      />
      <span className="mono text-ink-secondary">{label}</span>
    </label>
  );
}

function Stat({
  label,
  value,
  color,
}: {
  label: string;
  value: number | string;
  color?: string;
}) {
  return (
    <div className="px-2.5 py-2 border border-line-subtle">
      <div className="text-[9.5px] tracking-wider text-ink-muted uppercase">
        {label}
      </div>
      <div className={cn("text-[14px] mt-0.5", color || "text-ink-primary")}>
        {value}
      </div>
    </div>
  );
}

// 占位避免 IDE 警告（保留 useEffect / useMemo 给后续 Phase 2）
void useEffect;
void useMemo;
