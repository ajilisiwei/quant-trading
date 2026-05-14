"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ChevronRight,
  Eye,
  Flame,
  Loader2,
  RefreshCcw,
  Send,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  BriefingSectorItem,
  BriefingThemeEvolution,
  ListResult,
  SectorBriefing,
  SectorBriefingHistoryItem,
  SectorBrief,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import { StockLink } from "@/components/domain/StockLink";
import { Markdown } from "@/components/ui/Markdown";
import { Pagination, type PageSize } from "@/components/domain/Pagination";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { useConfirm } from "@/components/ui/ConfirmProvider";

/**
 * 板块每日简报 Tab —— /sectors 第 4 Tab.
 *
 * 布局（2 栏，沿用 ChatPage 个股分析的样式规范）：
 *
 *   ┌──────────┬──────────────────────────────────────┐
 *   │ 历史抽屉 │ 主区:                                │
 *   │ Frame    │  Hero (主题+置信度+演进 badge)       │
 *   │ Pagination│  EmergingStrip (🚀 新冒头, 红色高亮)│
 *   │ 滚动条   │  3-Group (持续/撤离/明日)            │
 *   │          │  Risk Alerts                         │
 *   │          │  Markdown 推理 (可折叠)              │
 *   └──────────┴──────────────────────────────────────┘
 *
 * 数据流：
 * - 默认拉 latest 简报（POST /briefings/sector/latest）首屏 0 等待
 * - 点击历史条目 → GET /briefings/sector/{id}
 * - "立即生成" 按钮 → POST /briefings/sector?slot=manual&push=true 现跑 + 推飞书
 * - 深链支持: /sectors?tab=briefing&id=N 启动时自动 load 该 id
 */

interface Props {
  /** 深链初始 briefing id（从 URL ?id=N 进入；可选） */
  initialBriefingId?: number | null;
}

export function SectorBriefingTab({ initialBriefingId = null }: Props) {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState<number | null>(
    initialBriefingId,
  );

  // 深链 URL 的 initialBriefingId 后续可能变化（用户在另一个 tab 切了 id）
  useEffect(() => {
    if (initialBriefingId != null) setSelectedId(initialBriefingId);
  }, [initialBriefingId]);

  // 当前展示的简报 detail；selectedId 决定走 detail 端点 / 走 latest 端点
  const detail = useQuery({
    queryKey: ["llm", "briefings", "sector", selectedId ?? "latest"],
    queryFn: () =>
      selectedId === null
        ? api<SectorBriefing | null>("/api/llm/briefings/sector/latest")
        : api<SectorBriefing>(
            `/api/llm/briefings/sector/${selectedId}`,
          ),
    staleTime: 60_000,
  });

  // 立即生成（manual，推飞书）
  const gen = useMutation({
    mutationFn: () =>
      api<SectorBriefing>(
        "/api/llm/briefings/sector?slot=manual&push=true",
        { method: "POST", body: {} },
      ),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["llm", "briefings", "sector"] });
      qc.invalidateQueries({
        queryKey: ["llm", "briefings", "sector", "history"],
      });
      // 切到刚生成的这条
      if (data?.id) setSelectedId(data.id);
    },
  });

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)] gap-4 min-h-[500px]">
      <BriefingHistoryList
        activeId={selectedId}
        onSelect={(id) => setSelectedId(id)}
        onClickLatest={() => setSelectedId(null)}
      />

      <Frame
        title="资金主线日报"
        meta={
          detail.data?.briefing_date
            ? `${detail.data.briefing_date} · ${slotLabel(
                detail.data.slot ?? "manual",
              )}`
            : "尚无简报"
        }
      >
        <div className="px-3 pb-3 space-y-3">
          {/* 顶部操作条 */}
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <div className="text-[10.5px] text-ink-tertiary mono">
              cron 工作日 15:55 + 08:00 自动生成 · 推送飞书 · 也可立即触发
            </div>
            <button
              type="button"
              onClick={() => gen.mutate()}
              disabled={gen.isPending}
              className={cn(
                "h-7 px-3 mono text-[11.5px] inline-flex items-center gap-1.5 border",
                "border-accent/60 text-accent hover:bg-accent/10",
                gen.isPending && "opacity-60 cursor-wait",
              )}
            >
              {gen.isPending ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" strokeWidth={1.8} />
              ) : (
                <Sparkles className="w-3.5 h-3.5" strokeWidth={1.8} />
              )}
              {gen.isPending ? "生成中…" : "立即生成 + 飞书"}
            </button>
          </div>

          {detail.isLoading && <SectionSkeleton height={200} />}
          {detail.error && <ErrorBanner error={detail.error as Error} />}
          {gen.error && <ErrorBanner error={gen.error as Error} />}
          {gen.data?.pushed === false && !gen.error && (
            <div className="mono text-[11px] text-warn px-2 py-1.5 border border-warn/40 bg-warn/[0.06]">
              生成成功但飞书推送失败（已落库，UI 可正常浏览）
            </div>
          )}

          {detail.data ? (
            <BriefingBody briefing={detail.data} />
          ) : !detail.isLoading ? (
            <EmptyState
              title="尚无简报"
              description="点击右上「立即生成 + 飞书」获取第一份；或等 cron 工作日 15:55 / 08:00 自动落库"
            />
          ) : null}
        </div>
      </Frame>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 主区正文：Hero + Emerging + Group + Watch + Risks + Markdown
// ─────────────────────────────────────────────────────────── //
function BriefingBody({ briefing }: { briefing: SectorBriefing }) {
  const [showReasoning, setShowReasoning] = useState(false);
  return (
    <div className="space-y-4">
      {briefing.degraded && <DegradedBanner />}
      <BriefingHero briefing={briefing} />

      {briefing.emerging_sectors.length > 0 && (
        <EmergingStrip items={briefing.emerging_sectors} />
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <SectorBriefList
          title="持续主线"
          tone="up"
          icon={<TrendingUp className="w-3.5 h-3.5" strokeWidth={1.8} />}
          items={briefing.continuation_sectors}
          empty="无稳定持续板块"
        />
        <SectorBriefList
          title="资金撤离"
          tone="down"
          icon={<TrendingDown className="w-3.5 h-3.5" strokeWidth={1.8} />}
          items={briefing.fading_sectors}
          empty="无明显撤离板块"
        />
      </div>

      {briefing.tomorrow_watch.length > 0 && (
        <TomorrowWatch items={briefing.tomorrow_watch} />
      )}

      {briefing.risk_alerts && briefing.risk_alerts.length > 0 && (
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
            {briefing.risk_alerts.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Markdown 推理（折叠） */}
      <details
        open={showReasoning}
        onToggle={(e) =>
          setShowReasoning((e.target as HTMLDetailsElement).open)
        }
        className="border border-line-subtle/60 bg-elevated/30"
      >
        <summary className="px-3 py-2 cursor-pointer mono text-[11px] text-ink-secondary tracking-wider label-caps flex items-center justify-between">
          <span>NARRATIVE · 主线推理</span>
          <ChevronRight
            className={cn(
              "w-3.5 h-3.5 text-ink-tertiary transition-transform",
              showReasoning && "rotate-90",
            )}
            strokeWidth={1.6}
          />
        </summary>
        <div className="px-3 py-2 prose-tight">
          <Markdown>{briefing.narrative_md}</Markdown>
        </div>
      </details>

      <div className="mono text-[10px] text-ink-muted">
        基于 {briefing.as_of} · {briefing.provider || "?"} ·{" "}
        {briefing.tokens_in + briefing.tokens_out} tokens · ¥
        {briefing.cost_yuan.toFixed(4)}
        {briefing.pushed_at ? ` · 已推飞书 ${briefing.pushed_at}` : ""}
      </div>
    </div>
  );
}

/** 降级提示横条；底层走了 Sina fallback 时显示 */
function DegradedBanner() {
  return (
    <div className="border border-warn/40 bg-warn/[0.06] px-3 py-2 flex items-start gap-2">
      <AlertTriangle
        className="w-4 h-4 text-warn mt-0.5 flex-shrink-0"
        strokeWidth={1.8}
      />
      <div className="mono text-[11.5px] text-warn leading-relaxed">
        <div className="font-medium mb-0.5">数据降级 · 仅供参考</div>
        <div className="text-[11px] text-ink-secondary">
          push2.eastmoney.com 不可用，已切换 Sina 兜底源。已知限制：
          <span className="text-warn">5日 / 10日 历史缺失</span>，
          <span className="text-warn">净流入用『成交额』近似</span>。
          AI 已自动降低 confidence 至 ≤ 40，emerging_sectors 趋保守。
        </div>
      </div>
    </div>
  );
}

function BriefingHero({ briefing }: { briefing: SectorBriefing }) {
  const evo = briefing.theme_evolution as BriefingThemeEvolution;
  return (
    <div className="grid grid-cols-1 md:grid-cols-[2fr_1fr_1fr] gap-3">
      <div className="border border-accent/40 bg-accent/[0.08] px-4 py-3">
        <div className="text-[10px] text-ink-tertiary tracking-wider label-caps mb-1.5">
          🎯 MAIN THEME · 资金主线
        </div>
        <div className="mono text-[22px] text-accent font-medium tracking-wide leading-tight">
          {briefing.main_theme}
        </div>
      </div>
      <div className="border border-line-subtle px-4 py-3">
        <div className="text-[10px] text-ink-tertiary tracking-wider label-caps mb-1.5">
          CONFIDENCE
        </div>
        <div
          className={cn(
            "mono text-[22px] tabular-nums",
            confidenceTone(briefing.confidence),
          )}
        >
          {briefing.confidence}
          <span className="text-[11px] text-ink-tertiary">/100</span>
        </div>
      </div>
      <div className="border border-line-subtle px-4 py-3">
        <div className="text-[10px] text-ink-tertiary tracking-wider label-caps mb-1.5">
          演进 · vs 5d
        </div>
        <div className={cn("mono text-[15px]", evolutionTone(evo))}>
          {evolutionBadge(evo)}
        </div>
      </div>
    </div>
  );
}

// 🚀 新冒头：核心 catch-the-trend 区，红色边框 + Flame icon + cards 横向
function EmergingStrip({ items }: { items: BriefingSectorItem[] }) {
  return (
    <div className="border-2 border-up/60 bg-up/[0.05] px-3 py-3">
      <div className="flex items-center gap-1.5 mb-2.5">
        <Flame className="w-4 h-4 text-up animate-pulse" strokeWidth={1.8} />
        <span className="mono text-[12px] text-up tracking-wider label-caps font-medium">
          EMERGING · 新冒头板块
        </span>
        <span className="mono text-[10.5px] text-ink-tertiary ml-auto">
          rank 上升 + 净流入正向 · 重点关注
        </span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2">
        {items.map((it, i) => (
          <EmergingCard key={`${it.name}-${i}`} item={it} />
        ))}
      </div>
    </div>
  );
}

function EmergingCard({ item }: { item: BriefingSectorItem }) {
  const delta = item.rank_delta;
  const inflow = item.net_inflow_yi;
  return (
    <div className="border border-up/40 bg-base px-3 py-2.5 flex flex-col gap-1">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] text-ink-primary font-medium truncate">
          {item.name}
        </span>
        {delta != null && (
          <span
            className={cn(
              "mono text-[11px] tabular-nums inline-flex items-center gap-0.5",
              delta < 0 ? "text-up" : "text-down",
            )}
          >
            {delta < 0 ? (
              <ArrowUp className="w-3 h-3" strokeWidth={2} />
            ) : (
              <ArrowDown className="w-3 h-3" strokeWidth={2} />
            )}
            {Math.abs(delta)}名
          </span>
        )}
      </div>
      {inflow != null && (
        <div className="mono text-[11px] tabular-nums text-up">
          {inflow > 0 ? "+" : ""}
          {inflow.toFixed(2)} 亿
        </div>
      )}
      <div className="text-[11.5px] text-ink-tertiary leading-snug line-clamp-2">
        {item.reason}
      </div>
    </div>
  );
}

// 持续 / 撤离 列
function SectorBriefList({
  title,
  tone,
  icon,
  items,
  empty,
}: {
  title: string;
  tone: "up" | "down";
  icon: React.ReactNode;
  items: (BriefingSectorItem | SectorBrief)[];
  empty: string;
}) {
  const toneText = tone === "up" ? "text-up" : "text-down";
  const toneBorder = tone === "up" ? "border-up/40" : "border-down/40";
  return (
    <div className={cn("border bg-elevated/30", toneBorder)}>
      <div
        className={cn(
          "px-2.5 py-1.5 border-b mono text-[10.5px] tracking-wider label-caps flex items-center gap-1.5",
          toneText,
          toneBorder,
        )}
      >
        {icon}
        {title}
      </div>
      <ul className="px-3 py-2 space-y-1.5">
        {items.length === 0 && (
          <li className="mono text-[11px] text-ink-tertiary">{empty}</li>
        )}
        {items.map((it, i) => {
          const briefingItem = it as Partial<BriefingSectorItem>;
          return (
            <li
              key={`${it.name}-${i}`}
              className="text-[12px] text-ink-secondary flex items-center gap-2 flex-wrap"
            >
              <span className={cn("mono font-medium", toneText)}>{it.name}</span>
              {briefingItem.rank_delta != null && briefingItem.rank_delta !== 0 && (
                <span
                  className={cn(
                    "mono text-[10px] tabular-nums",
                    briefingItem.rank_delta < 0 ? "text-up" : "text-down",
                  )}
                >
                  {briefingItem.rank_delta < 0
                    ? `↑${Math.abs(briefingItem.rank_delta)}名`
                    : `↓${briefingItem.rank_delta}名`}
                </span>
              )}
              {briefingItem.net_inflow_yi != null && (
                <span
                  className={cn(
                    "mono text-[10px] tabular-nums",
                    briefingItem.net_inflow_yi > 0 ? "text-up" : "text-down",
                  )}
                >
                  {briefingItem.net_inflow_yi > 0 ? "+" : ""}
                  {briefingItem.net_inflow_yi.toFixed(1)}亿
                </span>
              )}
              <span className="text-ink-tertiary">· {it.reason}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// 📋 明日关注：带 code 的 StockLink，一键跳 K 线
function TomorrowWatch({
  items,
}: {
  items: { code: string; name: string; reason: string }[];
}) {
  return (
    <div className="border border-accent/40 bg-accent/[0.05]">
      <div className="px-2.5 py-1.5 border-b border-accent/40 mono text-[10.5px] text-accent tracking-wider label-caps flex items-center gap-1.5">
        <Eye className="w-3.5 h-3.5" strokeWidth={1.8} />
        TOMORROW · 明日关注（点击跳 K 线）
      </div>
      <ul className="px-3 py-2 space-y-1.5">
        {items.map((it, i) => (
          <li
            key={`${it.code}-${i}`}
            className="text-[12px] text-ink-secondary flex items-center gap-2"
          >
            <span className="mono text-[11px] text-ink-tertiary tabular-nums w-14">
              {it.code}
            </span>
            <StockLink code={it.code} name={it.name} show="name" />
            <Zap
              className="w-3 h-3 text-accent/60 flex-shrink-0"
              strokeWidth={1.8}
            />
            <span className="text-ink-tertiary truncate flex-1">
              {it.reason}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 左侧 历史列表（沿用 AnalysisHistoryList 样式规范）
// ─────────────────────────────────────────────────────────── //
function BriefingHistoryList({
  activeId,
  onSelect,
  onClickLatest,
}: {
  activeId: number | null;
  onSelect: (id: number) => void;
  onClickLatest: () => void;
}) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);

  const q = useQuery({
    queryKey: ["llm", "briefings", "sector", "history", page, size],
    queryFn: () =>
      api<ListResult<SectorBriefingHistoryItem>>(
        `/api/llm/briefings/sector/history?limit=${size}&offset=${page * size}`,
      ),
    refetchInterval: 60_000,
  });

  const del = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/briefings/sector/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm", "briefings", "sector"] });
    },
  });

  const items = q.data?.items ?? [];
  const total = q.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / size));

  return (
    <Frame title="历史简报" meta={total ? `${total} 份` : undefined}>
      <div className="px-2 pb-3 flex flex-col gap-2">
        <button
          type="button"
          onClick={onClickLatest}
          className={cn(
            "h-7 mono text-[11px] border flex items-center justify-center gap-1.5",
            activeId === null
              ? "border-accent text-accent bg-accent/[0.06]"
              : "border-dashed border-line-subtle text-ink-tertiary hover:border-accent hover:text-accent",
          )}
        >
          📰 最新简报
        </button>

        {q.isLoading && <SectionSkeleton height={120} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {!q.isLoading && items.length === 0 && (
          <EmptyState
            title="暂无历史"
            description="cron 工作日跑后自动入库"
          />
        )}

        <ul className="space-y-px overflow-y-auto max-h-[calc(100vh-380px)] min-h-[260px]">
          {items.map((item) => (
            <li
              key={item.id}
              className={cn(
                "group flex items-stretch border-l-2 cursor-pointer",
                item.id === activeId
                  ? "bg-accent/[0.06] border-l-accent"
                  : "border-l-transparent hover:bg-elevated",
              )}
              onClick={() => onSelect(item.id)}
            >
              <div className="flex-1 min-w-0 px-2.5 py-1.5">
                <div className="flex items-center gap-1.5 mb-0.5">
                  <span className="text-[12px] text-accent font-medium truncate flex-1">
                    {item.main_theme || "（无主线）"}
                  </span>
                </div>
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="mono text-[10px] text-ink-tertiary">
                    {item.briefing_date}
                  </span>
                  <span
                    className={cn(
                      "mono text-[9.5px] px-1 h-3.5 inline-flex items-center border",
                      item.slot === "evening"
                        ? "border-accent/40 text-accent"
                        : "border-line-subtle text-ink-tertiary",
                    )}
                  >
                    {slotLabel(item.slot)}
                  </span>
                  {item.confidence != null && (
                    <span
                      className={cn(
                        "mono text-[10px] tabular-nums",
                        confidenceTone(item.confidence),
                      )}
                    >
                      {item.confidence}
                    </span>
                  )}
                  {item.pushed_at && (
                    <Send
                      className="w-2.5 h-2.5 text-ink-muted ml-auto"
                      strokeWidth={1.8}
                      aria-label="已推飞书"
                    />
                  )}
                </div>
              </div>
              <button
                type="button"
                aria-label="删除"
                onClick={async (e) => {
                  e.stopPropagation();
                  const ok = await confirm({
                    title: "删除简报",
                    description: `${item.briefing_date} ${slotLabel(item.slot)} 「${item.main_theme || "—"}」将被永久删除。`,
                    confirmLabel: "删除",
                    tone: "danger",
                  });
                  if (ok) del.mutate(item.id);
                }}
                className="opacity-0 group-hover:opacity-100 text-ink-tertiary hover:text-down px-2 flex items-center"
              >
                <RefreshCcw
                  className="w-3 h-3 rotate-90"
                  strokeWidth={1.5}
                />
              </button>
            </li>
          ))}
        </ul>
      </div>
      {total > 0 && (
        <div className="px-2 pb-2">
          <Pagination
            pageIndex={page}
            pageSize={size}
            total={total}
            totalPages={totalPages}
            isFetching={q.isFetching}
            onPageChange={setPage}
            onPageSizeChange={(s) => {
              setSize(s);
              setPage(0);
            }}
            pageSizeOptions={[20, 50]}
          />
        </div>
      )}
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
// helpers
// ─────────────────────────────────────────────────────────── //
function slotLabel(s: string): string {
  return s === "evening" ? "盘后" : s === "morning" ? "早盘前" : "手动";
}

function confidenceTone(c: number): string {
  if (c >= 70) return "text-up";
  if (c >= 40) return "text-warn";
  return "text-down";
}

function evolutionBadge(evo: BriefingThemeEvolution | string): string {
  switch (evo) {
    case "新主线":
      return "↗ 新主线";
    case "切换":
      return "⇄ 切换";
    case "震荡":
      return "～ 震荡";
    case "持续":
      return "→ 持续";
    default:
      return evo;
  }
}

function evolutionTone(evo: BriefingThemeEvolution | string): string {
  if (evo === "新主线") return "text-up";
  if (evo === "切换") return "text-warn";
  if (evo === "震荡") return "text-ink-secondary";
  return "text-accent";
}

