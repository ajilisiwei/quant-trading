"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send, RefreshCw, AlertTriangle, X } from "lucide-react";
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
import { TabPanel } from "@/components/ui/TabPanel";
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
        title="设置"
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

      <TabPanel active={tab === "general"}><GeneralTab /></TabPanel>
      <TabPanel active={tab === "notifications"}><NotificationsTab /></TabPanel>
      <TabPanel active={tab === "system"}><SystemTab /></TabPanel>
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
          title="配置文件"
          meta={cfg.data?.path?.split("/").slice(-2).join("/") ?? ""}
        >
          {cfg.isLoading && <SectionSkeleton height={300} />}
          {cfg.error && <ErrorBanner error={cfg.error} />}
          {cfg.data && (
            <pre className="mx-3 mb-3 p-4 bg-base border border-line-subtle text-[11px] mono leading-relaxed overflow-x-auto overflow-y-auto whitespace-pre max-h-[calc(100vh-340px)] min-h-[260px]">
              {cfg.data.text || "(empty)"}
            </pre>
          )}
        </Frame>
      </div>

      <div className="lg:col-span-4 min-w-0">
        <Frame title="环境变量" meta={`${env.data?.total ?? 0} 个变量`}>
          {env.isLoading && <SectionSkeleton height={120} />}
          {env.error && <ErrorBanner error={env.error} />}
          {env.data && (
            <div className="px-3 pb-3 space-y-1 overflow-y-auto max-h-[calc(100vh-340px)] min-h-[260px]">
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
    <Frame title="飞书 Webhook" meta="机器人 · 卡片消息">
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
            <span className="text-ink-tertiary">脱敏 URL</span>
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
      <Frame title="系统健康" meta="每 30s 轮询">
        {sys.isLoading && <SectionSkeleton height={80} />}
        {sys.error && <ErrorBanner error={sys.error} />}
        {sys.data && (
          <StatusGrid
            cells={[
              {
                label: "数据",
                status: sys.data.data.status,
                meta: `${sys.data.data.cached_stocks} 只 / ${formatBytes(sys.data.data.cache_size_bytes)}`,
              },
              {
                label: "Broker",
                status: sys.data.broker.status,
                meta: `${formatBytes(sys.data.broker.db_size_bytes)} · ${sys.data.broker.trades_count} 成交 · ${sys.data.broker.positions_count} 持仓`,
              },
              {
                label: "飞书",
                status: sys.data.feishu.status,
                meta: sys.data.feishu.configured
                  ? "configured"
                  : "未配置",
              },
              {
                label: "任务",
                status: sys.data.tasks.status,
                meta: sys.data.tasks.last_run ?? "—",
              },
            ]}
          />
        )}
      </Frame>

      {sys.data && (
        <Frame title="详情" meta="">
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
            {sys.data.auth && (
              <>
                <Row
                  k="API Token Source"
                  v={
                    <span
                      className={
                        sys.data.auth.token_source === "env"
                          ? "text-up"
                          : sys.data.auth.token_source === "file"
                            ? "text-ink-primary"
                            : "text-warn"
                      }
                    >
                      {sys.data.auth.token_source}
                    </span>
                  }
                />
                <Row
                  k="Token File"
                  v={
                    sys.data.auth.token_file_exists
                      ? sys.data.auth.token_file_path
                      : "(不存在)"
                  }
                />
              </>
            )}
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

      <DangerZone />
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// DangerZone — 三个破坏性操作（broker reset / signals clear / cache clear）
// ─────────────────────────────────────────────────────────── //
interface DangerOp {
  kind: "broker_reset" | "signals_clear" | "cache_clear";
  label: string;
  description: string;
  endpoint: string;
}

const DANGER_OPS: DangerOp[] = [
  {
    kind: "broker_reset",
    label: "重置 Paper 账户",
    description:
      "清空所有 trades / positions / 净值快照，cash 回到 initial_cash。",
    endpoint: "/api/settings/broker/reset",
  },
  {
    kind: "signals_clear",
    label: "清空信号历史",
    description: "删除 data/signals.db 全部历史信号；扫描记录将从零开始。",
    endpoint: "/api/settings/signals/clear",
  },
  {
    kind: "cache_clear",
    label: "清空数据缓存",
    description: "删除 data/cache/ 下所有文件；下次取数会重新拉取并缓存。",
    endpoint: "/api/settings/cache/clear",
  },
];

function DangerZone() {
  const [activeOp, setActiveOp] = useState<DangerOp | null>(null);
  return (
    <Frame title="危险操作" meta="需二次确认">
      <div className="px-4 pb-4 space-y-2">
        <div className="flex items-center gap-2 text-down/80 mono text-[11px] mb-1">
          <AlertTriangle className="w-3.5 h-3.5" strokeWidth={1.5} />
          以下操作不可撤销
        </div>
        {DANGER_OPS.map((op) => (
          <div
            key={op.kind}
            className="flex items-center justify-between gap-3 py-2 border-b border-line-subtle last:border-b-0"
          >
            <div className="min-w-0">
              <div className="text-[12.5px] font-medium">{op.label}</div>
              <div className="text-[11px] text-ink-tertiary truncate">
                {op.description}
              </div>
            </div>
            <button
              type="button"
              onClick={() => setActiveOp(op)}
              className="h-7 px-3 border border-down/40 hover:border-down hover:bg-down/10 text-down text-[11.5px] mono flex-shrink-0"
            >
              执行…
            </button>
          </div>
        ))}
      </div>
      {activeOp && (
        <ConfirmDialog op={activeOp} onClose={() => setActiveOp(null)} />
      )}
    </Frame>
  );
}

function ConfirmDialog({
  op,
  onClose,
}: {
  op: DangerOp;
  onClose: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [resultLine, setResultLine] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const exec = useMutation({
    mutationFn: () =>
      api<Record<string, unknown>>(op.endpoint, {
        method: "POST",
        body: { confirm: op.kind },
      }),
    onSuccess: (data) => {
      setResultLine(formatResult(op.kind, data));
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["account"] });
      queryClient.invalidateQueries({ queryKey: ["signals"] });
      // 2.5s 后自动关闭
      setTimeout(onClose, 2500);
    },
  });

  const canExecute = typed === op.kind && !exec.isPending;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-[60] flex items-center justify-center px-4 bg-base/70 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-[460px] bg-elevated border border-down/40"
        style={{ boxShadow: "0 24px 64px rgba(0,0,0,0.6)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-line-subtle">
          <div className="flex items-center gap-2 text-down">
            <AlertTriangle className="w-3.5 h-3.5" strokeWidth={1.75} />
            <span className="text-[13px] font-medium">{op.label}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="text-ink-tertiary hover:text-ink-primary"
          >
            <X className="w-4 h-4" strokeWidth={1.5} />
          </button>
        </div>
        <div className="px-4 py-3 space-y-3">
          <p className="text-[12px] text-ink-secondary leading-relaxed">
            {op.description}
          </p>
          <p className="text-[11.5px] text-ink-tertiary">
            为确认本次操作，请在下面输入：{" "}
            <code className="mono text-down">{op.kind}</code>
          </p>
          <input
            type="text"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            placeholder={op.kind}
            autoFocus
            className="w-full h-9 px-3 mono text-[12px] bg-base border border-line text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-down"
          />
          {exec.error && <ErrorBanner error={exec.error} />}
          {resultLine && (
            <div className="mono text-[11.5px] text-up">✓ {resultLine}</div>
          )}
          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="h-8 px-3 border border-line-subtle hover:border-line text-[12px] text-ink-secondary"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => exec.mutate()}
              disabled={!canExecute}
              className={cn(
                "h-8 px-3 text-[12px] mono",
                canExecute
                  ? "bg-down/15 hover:bg-down/25 border border-down/40 text-down"
                  : "bg-elevated border border-line-subtle text-ink-tertiary cursor-not-allowed",
              )}
            >
              {exec.isPending ? "执行中…" : "执行"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function formatResult(
  kind: DangerOp["kind"],
  data: Record<string, unknown>,
): string {
  if (kind === "broker_reset") {
    const cash = data["cash"];
    return `已重置 · cash=${
      typeof cash === "number" ? cash.toLocaleString() : "?"
    }`;
  }
  if (kind === "signals_clear") {
    return `已删除 ${data["deleted"] ?? 0} 行历史`;
  }
  if (kind === "cache_clear") {
    return `已清理 ${data["files_removed"] ?? 0} 项 · ${
      typeof data["bytes_freed"] === "number"
        ? `${(Number(data["bytes_freed"]) / 1024).toFixed(1)} KB`
        : "?"
    }`;
  }
  return "完成";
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

function Row({ k, v }: { k: string; v: React.ReactNode }) {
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
