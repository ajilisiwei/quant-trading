"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ConfigRawData,
  EnvVar,
  FeishuStatus,
  ListResult,
  SystemHealthData,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { StatusGrid } from "@/components/domain/StatusGrid";
import {
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";

type TabId = "general" | "notifications" | "system";

export default function SettingsPage() {
  const [tab, setTab] = useState<TabId>("general");

  return (
    <div>
      <PageHeader
        title="Settings"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            CONFIG
          </span>
        }
        meta={<span>config/config.yaml + 环境变量 + 系统健康</span>}
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "general", label: "通用配置" },
            { id: "notifications", label: "通知" },
            { id: "system", label: "系统健康" },
          ]}
        />
      </div>

      {tab === "general" && <GeneralTab />}
      {tab === "notifications" && <NotificationsTab />}
      {tab === "system" && <SystemTab />}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function GeneralTab() {
  const cfg = useQuery({
    queryKey: ["settings", "config-raw"],
    queryFn: () => api<ConfigRawData>("/api/settings/config/raw"),
  });

  const env = useQuery({
    queryKey: ["settings", "env"],
    queryFn: () => api<ListResult<EnvVar>>("/api/settings/env"),
  });

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-8 min-w-0">
        <Frame
          title="config_yaml"
          meta={cfg.data?.path?.split("/").slice(-2).join("/") ?? ""}
        >
          {cfg.isLoading && <SectionSkeleton height={300} />}
          {cfg.error && <ErrorBanner error={cfg.error} />}
          {cfg.data && (
            <pre className="mx-3 mb-3 p-4 bg-base border border-line-subtle text-[11px] mono leading-relaxed overflow-x-auto whitespace-pre">
              {cfg.data.text || "(empty)"}
            </pre>
          )}
        </Frame>
      </div>

      <div className="lg:col-span-4 min-w-0">
        <Frame title="qt_environment" meta={`${env.data?.total ?? 0} vars`}>
          {env.isLoading && <SectionSkeleton height={120} />}
          {env.error && <ErrorBanner error={env.error} />}
          {env.data && (
            <div className="px-3 pb-3 space-y-1">
              {env.data.items.length === 0 && (
                <div className="text-[11px] text-ink-tertiary py-2">
                  无 QT_* 环境变量
                </div>
              )}
              {env.data.items.map((v) => (
                <div
                  key={v.key}
                  className="flex items-center justify-between text-[11px] mono py-1.5 border-b border-line-subtle last:border-b-0"
                >
                  <span className="text-ink-secondary truncate flex-1">
                    {v.key}
                  </span>
                  <span
                    className={cn(
                      "ml-2 truncate text-right max-w-[160px]",
                      v.sensitive && v.configured && "text-up",
                      !v.configured && "text-ink-tertiary",
                    )}
                  >
                    {v.sensitive
                      ? v.configured
                        ? "✓ 已配置"
                        : "未配置"
                      : v.value || "(empty)"}
                  </span>
                </div>
              ))}
            </div>
          )}
        </Frame>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function NotificationsTab() {
  const queryClient = useQueryClient();
  const status = useQuery({
    queryKey: ["settings", "feishu"],
    queryFn: () => api<FeishuStatus>("/api/settings/feishu"),
  });

  const [lastResult, setLastResult] = useState<
    { sent: boolean; reason: string; at: number } | null
  >(null);

  const test = useMutation({
    mutationFn: () =>
      api<{ sent: boolean; reason: string }>("/api/settings/feishu/test", {
        method: "POST",
        body: { message: "Web 测试推送 · Sprint 2 验证" },
      }),
    onSuccess: (data) =>
      setLastResult({ ...data, at: Date.now() }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  // 测试结果 6 秒自动消散
  useEffect(() => {
    if (!lastResult) return;
    const t = setTimeout(() => setLastResult(null), 6000);
    return () => clearTimeout(t);
  }, [lastResult]);

  return (
    <Frame title="feishu_webhook" meta="bot · interactive card">
      {status.isLoading && <SectionSkeleton height={80} />}
      {status.error && <ErrorBanner error={status.error} />}
      {status.data && (
        <div className="px-4 pb-4 space-y-3">
          <div className="flex items-center gap-3 mb-2 mt-1">
            <StatusBadge ok={status.data.configured} />
            <span className="text-[12.5px]">
              {status.data.configured ? "已配置" : "未配置"}
            </span>
            <span className="mono text-[10.5px] text-ink-tertiary">
              来源 {status.data.source}
            </span>
          </div>

          <div className="flex justify-between items-center text-[11.5px] py-1 border-b border-line-subtle">
            <span className="text-ink-tertiary">Masked URL</span>
            <span className="mono text-ink-secondary truncate max-w-[60%]">
              {status.data.masked_url || "—"}
            </span>
          </div>

          {!status.data.configured && (
            <div className="border border-line-subtle bg-elevated/40 px-3 py-2.5 mono text-[10.5px] text-ink-secondary leading-relaxed">
              <div className="text-ink-primary font-medium mb-1">
                如何配置 Webhook
              </div>
              <div className="text-ink-tertiary">1. 在飞书群里"添加机器人 → 自定义机器人"，复制 webhook URL</div>
              <div className="text-ink-tertiary">2. 在项目根 <code className="text-ink-secondary">.env</code> 中添加：</div>
              <pre className="mt-1.5 mb-1 p-2 bg-base border border-line-subtle text-ink-primary overflow-x-auto">QT_FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"</pre>
              <div className="text-ink-tertiary">3. 重启 uvicorn，按下方"测试推送"验证</div>
            </div>
          )}

          <div className="pt-3 flex items-center gap-3 flex-wrap">
            <button
              type="button"
              disabled={!status.data.configured || test.isPending}
              onClick={() => {
                setLastResult(null);
                test.mutate();
              }}
              className={cn(
                "h-8 px-3 text-[12px] font-medium flex items-center gap-1.5 transition-colors",
                status.data.configured
                  ? "bg-accent hover:bg-accent-hover text-base"
                  : "bg-elevated text-ink-tertiary cursor-not-allowed border border-line-subtle",
                test.isPending && "opacity-60",
              )}
            >
              <Send className="w-3.5 h-3.5" strokeWidth={1.5} />
              {test.isPending ? "推送中…" : "测试推送"}
            </button>

            {lastResult && (
              <span
                className={cn(
                  "mono text-[11px] inline-flex items-center gap-1.5 px-2 py-0.5 border",
                  lastResult.sent
                    ? "border-up/40 bg-up/10 text-up"
                    : "border-down/40 bg-down/10 text-down",
                )}
              >
                {lastResult.sent
                  ? "✓ 已推送 · 6s 后消散"
                  : `✗ ${lastResult.reason}`}
              </span>
            )}
            {test.error && <ErrorBanner error={test.error} />}
          </div>
        </div>
      )}
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function SystemTab() {
  const queryClient = useQueryClient();
  const sys = useQuery({
    queryKey: ["settings", "system"],
    queryFn: () => api<SystemHealthData>("/api/settings/system"),
    refetchInterval: 30_000,
  });

  return (
    <div className="space-y-4">
      <Frame title="health" meta="poll 30s">
        {sys.isLoading && <SectionSkeleton height={80} />}
        {sys.error && <ErrorBanner error={sys.error} />}
        {sys.data && (
          <StatusGrid
            cells={[
              {
                label: "DATA",
                status: sys.data.data.status,
                meta: `${sys.data.data.cached_stocks} 只 / ${formatBytes(sys.data.data.cache_size_bytes)}`,
              },
              {
                label: "BROKER",
                status: sys.data.broker.status,
                meta: `${formatBytes(sys.data.broker.db_size_bytes)} · ${sys.data.broker.trades_count} 成交 · ${sys.data.broker.positions_count} 持仓`,
              },
              {
                label: "FEISHU",
                status: sys.data.feishu.status,
                meta: sys.data.feishu.configured
                  ? "configured"
                  : "未配置",
              },
              {
                label: "TASKS",
                status: sys.data.tasks.status,
                meta: sys.data.tasks.last_run ?? "—",
              },
            ]}
          />
        )}
      </Frame>

      {sys.data && (
        <Frame title="details" meta="">
          <dl className="px-4 pb-3 grid grid-cols-2 gap-x-8 gap-y-1 text-[11.5px]">
            <Row k="DB Path" v={sys.data.broker.db_path} />
            <Row k="DB Size" v={formatBytes(sys.data.broker.db_size_bytes)} />
            <Row k="Trades" v={String(sys.data.broker.trades_count)} />
            <Row k="Positions" v={String(sys.data.broker.positions_count)} />
            <Row k="Snapshots" v={String(sys.data.broker.snapshots_count)} />
            <Row
              k="Last Snapshot"
              v={sys.data.data.last_snapshot ?? "—"}
            />
            <Row
              k="Cached Stocks"
              v={String(sys.data.data.cached_stocks)}
            />
            <Row
              k="Cache Size"
              v={formatBytes(sys.data.data.cache_size_bytes)}
            />
          </dl>
        </Frame>
      )}

      <div>
        <button
          type="button"
          onClick={() =>
            queryClient.invalidateQueries({ queryKey: ["settings"] })
          }
          className="h-7 px-3 mono text-[11.5px] border border-line-subtle hover:border-line text-ink-secondary flex items-center gap-1.5"
        >
          <RefreshCw className="w-3 h-3" strokeWidth={1.5} />
          手动刷新
        </button>
      </div>
    </div>
  );
}

function StatusBadge({ ok }: { ok: boolean }) {
  return (
    <span
      className="status-dot"
      style={{
        width: 8,
        height: 8,
        background: ok ? "#22C55E" : "#F59E0B",
        boxShadow: `0 0 0 3px ${
          ok ? "rgba(34,197,94,0.12)" : "rgba(245,158,11,0.12)"
        }`,
      }}
    />
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex justify-between gap-3 py-1 border-b border-line-subtle">
      <dt className="text-ink-tertiary mono">{k}</dt>
      <dd className="mono text-ink-primary truncate max-w-[60%]">{v}</dd>
    </div>
  );
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}
