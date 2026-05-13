"use client";

import { useEffect, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Loader2, Sparkles, TrendingDown, TrendingUp, Zap } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { SectorBrief, SectorLandscapeAnalysis } from "@/lib/types";
import { ErrorBanner } from "@/components/domain/States";
import { Markdown } from "@/components/ui/Markdown";

interface Props {
  autoRun?: boolean;
  snapshot?: SectorLandscapeAnalysis | null;
  snapshotCreatedAt?: string | null;
}

/**
 * 板块主线 AI 分析卡片.
 *
 * 调 ``POST /api/llm/chat/analyze/sectors`` 拿结构化报告：
 * - 主线 main_theme + 置信度
 * - narrative_md (Markdown)
 * - 支撑 / 走弱 / 边际改善 三组板块
 * - 风险提示列表
 *
 * 模式：
 * - ``snapshot`` 传入时直接展示该历史快照，不发请求；点"重新分析"才现跑
 * - ``autoRun`` 且非 snapshot：挂载时自动跑一次（用 useRef 防 StrictMode 双发）
 */
export function SectorLandscapeCard({
  autoRun = false,
  snapshot = null,
  snapshotCreatedAt = null,
}: Props) {
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () =>
      api<SectorLandscapeAnalysis>("/api/llm/chat/analyze/sectors", {
        method: "POST",
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm", "sector-analyze-history"] });
    },
  });

  const { mutate } = m;
  const firedRef = useRef(false);
  useEffect(() => {
    if (snapshot) return;
    if (!autoRun) return;
    if (firedRef.current) return;
    firedRef.current = true;
    mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoRun, snapshot]);

  const data = m.data ?? snapshot ?? null;
  const isSnapshotView = !m.data && !!snapshot;

  return (
    <div className="border border-line-subtle bg-base">
      <div className="px-3 pt-2 pb-3 border-b border-line-subtle flex items-center justify-between flex-wrap gap-2">
        <div className="text-[11px] text-ink-tertiary">
          {data ? (
            <span>
              {isSnapshotView && snapshotCreatedAt && (
                <span className="text-accent mr-1">
                  历史 · {formatTime(snapshotCreatedAt)} ·
                </span>
              )}
              基于 {data.as_of} · {data.provider} ·{" "}
              {data.tokens_in + data.tokens_out} tokens · ¥
              {data.cost_yuan.toFixed(4)}
            </span>
          ) : (
            "点击右侧按钮生成『主线 / 支撑 / 撤离 / 风险』报告"
          )}
        </div>
        <button
          type="button"
          onClick={() => m.mutate()}
          disabled={m.isPending}
          className={cn(
            "h-7 px-3 mono text-[11.5px] inline-flex items-center gap-1.5 border",
            "border-accent/60 text-accent hover:bg-accent/10",
            m.isPending && "opacity-60 cursor-wait",
          )}
        >
          {m.isPending ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" strokeWidth={1.8} />
          ) : (
            <Sparkles className="w-3.5 h-3.5" strokeWidth={1.8} />
          )}
          {m.isPending ? "分析中…" : data ? "重新分析" : "生成主线分析"}
        </button>
      </div>

      {m.error && (
        <div className="px-3 py-3">
          <ErrorBanner error={m.error} />
        </div>
      )}

      {data && (
        <div className="px-3 py-4 space-y-4">
          {/* Headline: 主线 + 置信度 */}
          <div className="flex items-start gap-3 flex-wrap">
            <div className="border border-accent/40 bg-accent/[0.08] px-4 py-2.5 min-w-[140px]">
              <div className="text-[10px] text-ink-tertiary tracking-wider label-caps mb-1">
                MAIN THEME · 资金主线
              </div>
              <div className="mono text-[18px] text-accent font-medium tracking-wide">
                {data.main_theme}
              </div>
            </div>
            <div className="border border-line-subtle px-4 py-2.5">
              <div className="text-[10px] text-ink-tertiary tracking-wider label-caps mb-1">
                CONFIDENCE
              </div>
              <div
                className={cn(
                  "mono text-[18px] tabular-nums",
                  confidenceTone(data.confidence),
                )}
              >
                {data.confidence}
                <span className="text-[11px] text-ink-tertiary"> / 100</span>
              </div>
            </div>
          </div>

          {/* Narrative */}
          <div>
            <div className="text-[10px] text-ink-tertiary tracking-wider label-caps mb-1.5">
              NARRATIVE · 主线推理
            </div>
            <div className="px-3 py-2 border border-line-subtle/60 bg-elevated/30 prose-tight">
              <Markdown>{data.narrative_md}</Markdown>
            </div>
          </div>

          {/* 三组板块 */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
            <SectorBriefList
              title="支撑主线"
              tone="up"
              icon={<TrendingUp className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={data.supporting_sectors}
              empty="无明确支撑板块"
            />
            <SectorBriefList
              title="边际改善"
              tone="accent"
              icon={<Zap className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={data.rising_sectors}
              empty="无明显新冒头板块"
            />
            <SectorBriefList
              title="资金撤离"
              tone="down"
              icon={<TrendingDown className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={data.weakening_sectors}
              empty="无显著走弱板块"
            />
          </div>

          {/* 风险 */}
          {data.risk_alerts && data.risk_alerts.length > 0 && (
            <div className="border border-warn/40 bg-warn/[0.06] px-3 py-2.5">
              <div className="flex items-center gap-1.5 mb-1.5">
                <AlertTriangle
                  className="w-3.5 h-3.5 text-warn"
                  strokeWidth={1.8}
                />
                <span className="mono text-[11px] text-warn tracking-wider label-caps">
                  RISK · 主线可能被证伪
                </span>
              </div>
              <ul className="space-y-1 list-disc list-inside text-[12px] text-ink-secondary">
                {data.risk_alerts.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function SectorBriefList({
  title,
  tone,
  icon,
  items,
  empty,
}: {
  title: string;
  tone: "up" | "down" | "accent";
  icon: React.ReactNode;
  items: SectorBrief[];
  empty: string;
}) {
  const toneCls =
    tone === "up" ? "text-up border-up/40"
      : tone === "down" ? "text-down border-down/40"
        : "text-accent border-accent/40";
  return (
    <div className={cn("border bg-elevated/30", toneCls.replace(/text-\S+/, ""))}>
      <div
        className={cn(
          "px-2.5 py-1.5 border-b mono text-[10.5px] tracking-wider label-caps flex items-center gap-1.5",
          toneCls,
        )}
      >
        {icon}
        {title}
      </div>
      <ul className="px-3 py-2 space-y-2">
        {items.length === 0 && (
          <li className="mono text-[11px] text-ink-tertiary">{empty}</li>
        )}
        {items.map((it, i) => (
          <li key={`${it.name}-${i}`} className="text-[12px] text-ink-secondary">
            <span
              className={cn(
                "mono mr-1.5",
                tone === "up" ? "text-up" : tone === "down" ? "text-down" : "text-accent",
              )}
            >
              {it.name}
            </span>
            <span className="text-ink-tertiary">{it.reason}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function confidenceTone(c: number): string {
  if (c >= 70) return "text-up";
  if (c >= 40) return "text-warn";
  return "text-down";
}

function formatTime(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n: number) => n.toString().padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}
