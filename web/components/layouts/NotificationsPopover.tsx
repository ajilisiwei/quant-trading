"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Bell, X, AlertTriangle, Activity, Wallet } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatRelativeTime } from "@/lib/format";
import type { LLMUsage, ScanResult } from "@/lib/types";

/**
 * 顶栏通知中心 —— 拉两类「需要用户注意」的事件：
 *
 * 1. 今日扫描信号（passed / blocked）—— 点击跳 /signals
 * 2. LLM 预算告警（>80% 提醒，>= 100% 红色）—— 点击跳 /chat
 *
 * 故意做轻量：不引第三方 popover 库，原生 div + click-outside 关闭.
 */
export function NotificationsPopover() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  // ① 今日扫描信号
  const today = useQuery({
    queryKey: ["signals", "today"],
    queryFn: () => api<ScanResult>("/api/signals/today"),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });

  // ② LLM 预算
  const usage = useQuery({
    queryKey: ["llm", "usage"],
    queryFn: () => api<LLMUsage>("/api/llm/usage/today"),
    refetchInterval: 120_000,
    staleTime: 60_000,
  });

  // 点外部关闭
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  const passed = today.data?.passed ?? 0;
  const blocked = today.data?.blocked ?? 0;
  const totalSignals = passed + blocked;
  const cost = usage.data?.cost_yuan ?? 0;
  const limit = usage.data?.budget_yuan ?? 0;
  const budgetPct = limit > 0 ? (cost / limit) * 100 : 0;
  const budgetWarn = budgetPct >= 80;
  const budgetCritical = budgetPct >= 100;

  // 红点出现条件：有信号 OR 预算告警
  const hasUnread = totalSignals > 0 || budgetWarn;
  const totalUnread = totalSignals + (budgetWarn ? 1 : 0);

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        aria-label={hasUnread ? `通知 (${totalUnread})` : "通知"}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "w-7 h-7 hover:bg-elevated flex items-center justify-center transition-colors relative",
          open
            ? "bg-elevated text-ink-primary"
            : "text-ink-tertiary hover:text-ink-primary",
        )}
      >
        <Bell className="w-3.5 h-3.5" strokeWidth={1.5} />
        {hasUnread && (
          <span
            className={cn(
              "absolute top-1.5 right-1.5 min-w-[7px] h-[7px] rounded-full",
              budgetCritical ? "bg-down" : budgetWarn ? "bg-warn" : "bg-accent",
            )}
          />
        )}
      </button>

      {open && (
        <div
          role="dialog"
          className="absolute right-0 top-full mt-1.5 w-[340px] z-30 bg-elevated border border-line"
          style={{ boxShadow: "0 16px 32px rgba(0,0,0,0.6)" }}
        >
          <div className="flex items-center justify-between px-3 py-2 border-b border-line-subtle">
            <span className="mono text-[10.5px] tracking-wider uppercase text-ink-tertiary">
              通知 · {totalUnread > 0 ? `${totalUnread} 条` : "无"}
            </span>
            <button
              type="button"
              aria-label="关闭"
              onClick={() => setOpen(false)}
              className="w-5 h-5 flex items-center justify-center text-ink-tertiary hover:text-ink-primary"
            >
              <X className="w-3 h-3" strokeWidth={1.5} />
            </button>
          </div>

          <div className="max-h-[60vh] overflow-y-auto">
            {/* 今日信号 */}
            {totalSignals > 0 && (
              <NotifRow
                icon={<Activity className="w-3.5 h-3.5 text-accent" strokeWidth={1.5} />}
                title="今日扫描信号"
                detail={
                  <>
                    <span className="text-up">{passed}</span> 放行 ·{" "}
                    <span className="text-down">{blocked}</span> 拦截
                    {today.data?.scan_at && (
                      <>
                        {" · "}
                        {formatRelativeTime(today.data.scan_at)}
                      </>
                    )}
                  </>
                }
                onClick={() => {
                  setOpen(false);
                  router.push("/signals");
                }}
              />
            )}

            {/* LLM 预算 */}
            {budgetWarn && (
              <NotifRow
                icon={
                  <AlertTriangle
                    className={cn(
                      "w-3.5 h-3.5",
                      budgetCritical ? "text-down" : "text-warn",
                    )}
                    strokeWidth={1.5}
                  />
                }
                title={budgetCritical ? "LLM 预算已耗尽" : "LLM 预算 ≥ 80%"}
                detail={
                  <>
                    今日 ¥{cost.toFixed(3)} / ¥{limit.toFixed(2)} · 已用{" "}
                    {budgetPct.toFixed(0)}%
                  </>
                }
                onClick={() => {
                  setOpen(false);
                  router.push("/chat");
                }}
              />
            )}

            {totalUnread === 0 && (
              <div className="px-3 py-8 flex flex-col items-center gap-2 text-ink-tertiary">
                <Wallet className="w-5 h-5 opacity-40" strokeWidth={1.25} />
                <span className="text-[12px]">今日无待处理通知</span>
                <span className="mono text-[10px] text-ink-muted">
                  扫描完成 / 预算告警会出现在这里
                </span>
              </div>
            )}
          </div>

          <div className="px-3 py-1.5 border-t border-line-subtle flex items-center justify-between mono text-[10px] text-ink-tertiary">
            <span>每分钟自动刷新</span>
            <button
              type="button"
              onClick={() => {
                today.refetch();
                usage.refetch();
              }}
              className="hover:text-ink-secondary"
            >
              立即刷新 ↻
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function NotifRow({
  icon,
  title,
  detail,
  onClick,
}: {
  icon: React.ReactNode;
  title: string;
  detail: React.ReactNode;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="w-full text-left px-3 py-2.5 border-b border-line-subtle last:border-b-0 hover:bg-elevated/60 flex items-start gap-2.5"
    >
      <div className="mt-0.5">{icon}</div>
      <div className="flex-1 min-w-0">
        <div className="text-[12.5px] text-ink-primary">{title}</div>
        <div className="mt-0.5 text-[11px] text-ink-tertiary">{detail}</div>
      </div>
    </button>
  );
}
