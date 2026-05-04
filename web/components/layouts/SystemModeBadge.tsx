"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, FlaskConical } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { Button } from "@/components/ui/Button";

interface ClockState {
  mode: "wall" | "virtual";
  now: string;
  today: string;
  is_virtual: boolean;
  wallclock_now: string;
}

interface SandboxState {
  enabled: boolean;
  buffer_size: number;
  webhook_configured: boolean;
}

/**
 * TopBar 系统状态徽章 —— 同时显示 "全局时钟" 与 "飞书沙盒" 两种调试模式状态.
 *
 * - 墙钟 + 沙盒关闭 → 不显示（避免视觉噪音）
 * - 虚拟时钟 ON / 沙盒 ON → 醒目橙色徽章，点击弹出控制面板
 *
 * 控制面板：
 * - 时钟：选日期切换为虚拟，或一键还原墙钟
 * - 飞书沙盒：开关 toggle
 */
export function SystemModeBadge() {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const clock = useQuery({
    queryKey: ["system", "clock"],
    queryFn: () => api<ClockState>("/api/system/clock"),
    refetchInterval: 10_000,
    staleTime: 5_000,
  });
  const sandbox = useQuery({
    queryKey: ["system", "feishu", "sandbox"],
    queryFn: () =>
      api<SandboxState & { messages: unknown[] }>(
        "/api/system/feishu/sandbox?limit=1",
      ),
    refetchInterval: 15_000,
    staleTime: 5_000,
  });

  const setClock = useMutation({
    mutationFn: (body: {
      mode: "wall" | "virtual";
      date?: string;
      hour?: number;
    }) => api<ClockState>("/api/system/clock", { method: "PUT", body }),
    onSuccess: () =>
      qc.invalidateQueries({ queryKey: ["system", "clock"] }),
  });

  const setSandbox = useMutation({
    mutationFn: (enabled: boolean) =>
      api<SandboxState>("/api/system/feishu/sandbox", {
        method: "PUT",
        body: { enabled },
      }),
    onSuccess: () =>
      qc.invalidateQueries({ queryKey: ["system", "feishu", "sandbox"] }),
  });

  // 点外部关闭
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const isVirtual = clock.data?.is_virtual ?? false;
  const sandboxOn = sandbox.data?.enabled ?? false;
  const anyActive = isVirtual || sandboxOn;

  return (
    <div ref={wrapRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        title={anyActive ? "系统调试模式 · 已启用" : "系统调试模式（虚拟时钟 / 飞书沙盒）"}
        aria-label="系统调试模式"
        className={cn(
          "flex items-center gap-1.5 border text-[11px] mono transition-colors",
          anyActive
            ? "h-7 px-2 border-amber-500/50 bg-amber-500/10 text-amber-400 hover:bg-amber-500/20"
            : "w-7 h-7 justify-center border-line-subtle hover:border-line text-ink-tertiary hover:text-ink-secondary",
        )}
      >
        {anyActive ? (
          <>
            {isVirtual && (
              <span className="flex items-center gap-1">
                <Clock className="w-3 h-3" strokeWidth={2} />
                {clock.data?.today ?? "—"}
              </span>
            )}
            {sandboxOn && isVirtual && (
              <span className="text-amber-500/50">·</span>
            )}
            {sandboxOn && (
              <span className="flex items-center gap-1">
                <FlaskConical className="w-3 h-3" strokeWidth={2} />
                沙盒
              </span>
            )}
          </>
        ) : (
          <FlaskConical className="w-3 h-3" strokeWidth={1.75} />
        )}
      </button>

      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-[280px] bg-elevated border border-line shadow-[0_8px_24px_rgba(0,0,0,0.5)] p-3 space-y-3">
          {/* Clock */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="label-caps">虚拟时钟</span>
              <span
                className={cn(
                  "mono text-[10px] px-1.5 h-4 inline-flex items-center border tracking-wider",
                  isVirtual
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-400"
                    : "border-line-subtle text-ink-tertiary",
                )}
              >
                {isVirtual ? "ON" : "WALL"}
              </span>
            </div>
            <div className="mono text-[10.5px] text-ink-secondary">
              now: {clock.data?.now ?? "—"}
            </div>
            <div className="mono text-[10px] text-ink-tertiary">
              wall: {clock.data?.wallclock_now ?? "—"}
            </div>
            <div className="flex items-center gap-2 pt-1">
              <input
                type="date"
                defaultValue={clock.data?.today}
                onChange={(e) => {
                  const v = e.target.value;
                  if (v) setClock.mutate({ mode: "virtual", date: v });
                }}
                className="h-7 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent flex-1"
              />
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setClock.mutate({ mode: "wall" })}
                disabled={!isVirtual || setClock.isPending}
              >
                还原墙钟
              </Button>
            </div>
          </div>

          <div className="h-px bg-line-subtle" />

          {/* Feishu sandbox */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="label-caps">飞书沙盒</span>
              <span
                className={cn(
                  "mono text-[10px] px-1.5 h-4 inline-flex items-center border tracking-wider",
                  sandboxOn
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-400"
                    : "border-line-subtle text-ink-tertiary",
                )}
              >
                {sandboxOn ? "ON" : "OFF"}
              </span>
            </div>
            <p className="text-[10.5px] text-ink-tertiary leading-relaxed">
              ON 时所有飞书推送只入内存 ring buffer，不会调真实 webhook，便于
              休市日联调而不打扰订阅者。
            </p>
            <div className="flex items-center justify-between pt-1">
              <span className="mono text-[10px] text-ink-tertiary">
                buffer {sandbox.data?.buffer_size ?? 0} 条
              </span>
              <Button
                variant={sandboxOn ? "ghost" : "primary"}
                size="sm"
                onClick={() => setSandbox.mutate(!sandboxOn)}
                disabled={setSandbox.isPending}
              >
                {sandboxOn ? "关闭沙盒" : "开启沙盒"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
