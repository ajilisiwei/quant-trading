"use client";

import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useMutation } from "@tanstack/react-query";
import { Camera, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { Frame } from "@/components/domain/Frame";
import { PageHeader } from "@/components/domain/PageHeader";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { SectorRankTable } from "@/components/sectors/SectorRankTable";
import { SectorRotationPanel } from "@/components/sectors/SectorRotationPanel";
import { SectorLandscapeCard } from "@/components/sectors/SectorLandscapeCard";
import { SectorAnalysisHistoryList } from "@/components/sectors/SectorAnalysisHistoryList";
import { SectorBriefingTab } from "@/components/sectors/SectorBriefingTab";
import { SectorFlowDashboard } from "@/components/sectors/SectorFlowDashboard";
import type {
  SectorAnalysisHistoryDetail,
  SectorAnalysisHistoryItem,
  SectorKind,
  SectorLandscapeAnalysis,
  SectorWindow,
} from "@/lib/types";

type TabId = "rank" | "flow" | "rotation" | "ai" | "briefing";

/**
 * 板块资金流页面 —— 看「钱在去哪 / 撤哪」并推主线判断.
 *
 * 三个 Tab:
 * 1. 排行 —— 行业 / 概念 × 今日 / 5日 / 10日，点击展开单板块趋势线
 * 2. 轮动 —— 与 N 天前比，rank 上升 / 下降最猛的板块
 * 3. AI 主线 —— 左历史列表（含快照） + 右当前主线分析卡片
 */
export default function SectorFlowPage() {
  const qc = useQueryClient();
  const searchParams = useSearchParams();
  const [tab, setTab] = useState<TabId>("rank");
  const [kind, setKind] = useState<SectorKind>("industry");
  const [window, setWindow] = useState<SectorWindow>("today");

  // 深链：/sectors?tab=briefing&id=N（飞书卡片按钮点回来时携带）
  const initialBriefingId = useMemo(() => {
    const v = searchParams?.get("id");
    if (!v) return null;
    const n = parseInt(v, 10);
    return Number.isFinite(n) ? n : null;
  }, [searchParams]);

  useEffect(() => {
    const t = searchParams?.get("tab");
    if (
      t === "briefing" ||
      t === "rank" ||
      t === "flow" ||
      t === "rotation" ||
      t === "ai"
    ) {
      setTab(t as TabId);
    }
  }, [searchParams]);

  // AI 主线状态（历史快照 vs 实时）
  const [aiHistoryId, setAiHistoryId] = useState<number | null>(null);
  const [aiSnapshot, setAiSnapshot] = useState<SectorLandscapeAnalysis | null>(
    null,
  );
  const [aiHistoryCreatedAt, setAiHistoryCreatedAt] = useState<string | null>(
    null,
  );

  const openAiHistory = async (item: SectorAnalysisHistoryItem) => {
    setAiHistoryId(item.id);
    setAiSnapshot(null);
    setAiHistoryCreatedAt(item.created_at);
    try {
      const detail = await qc.fetchQuery({
        queryKey: ["llm", "sector-analyze-history", "detail", item.id],
        queryFn: () =>
          api<SectorAnalysisHistoryDetail>(
            `/api/llm/chat/analyze/sectors/history/${item.id}`,
          ),
        staleTime: 5 * 60_000,
      });
      setAiHistoryId((curr) => {
        if (curr === item.id) {
          setAiSnapshot(detail);
          setAiHistoryCreatedAt(detail.created_at);
        }
        return curr;
      });
    } catch {
      setAiHistoryId(null);
    }
  };

  const enterLiveMode = () => {
    setAiHistoryId(null);
    setAiSnapshot(null);
    setAiHistoryCreatedAt(null);
  };

  // 手动触发一次快照入库（cron 同义）
  const snapshotMut = useMutation({
    mutationFn: () =>
      api<{ snapshot_date: string; total_rows: number }>(
        "/api/market/sectors/snapshot",
        { method: "POST", body: {} },
      ),
    onSuccess: () => {
      // 历史折线和轮动雷达依赖快照库，跑完都需要刷新
      qc.invalidateQueries({ queryKey: ["sectors", "history"] });
      qc.invalidateQueries({ queryKey: ["sectors", "rotation"] });
    },
  });

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="板块资金流"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            AKShare · EM
          </span>
        }
        meta={
          <span className="flex items-center gap-2 flex-wrap">
            <span>行业 / 概念资金流向 · 轮动雷达 · AI 主线判断</span>
            <span className="text-ink-tertiary">·</span>
            <a
              href="/market?tab=brief"
              className="mono text-[11px] text-ink-tertiary hover:text-accent underline-offset-2 hover:underline"
            >
              想看大盘 + 持仓决策 → 市场速览
            </a>
          </span>
        }
        actions={
          <button
            type="button"
            onClick={() => snapshotMut.mutate()}
            disabled={snapshotMut.isPending}
            className={cn(
              "h-7 px-3 mono text-[11.5px] inline-flex items-center gap-1.5",
              "border border-line-subtle text-ink-secondary hover:border-accent hover:text-accent",
              snapshotMut.isPending && "opacity-60 cursor-wait",
            )}
            title="把当前 6 个组合（行业/概念 × 今日/5日/10日）的榜单存档到快照库"
          >
            {snapshotMut.isPending ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" strokeWidth={1.8} />
            ) : (
              <Camera className="w-3.5 h-3.5" strokeWidth={1.8} />
            )}
            {snapshotMut.isPending ? "写入中…" : "立即快照"}
          </button>
        }
      />

      {snapshotMut.data && (
        <div className="border border-up/40 bg-up/[0.06] px-3 py-2 mono text-[11px] text-up">
          已写入 {snapshotMut.data.total_rows} 条 ·
          snapshot_date={snapshotMut.data.snapshot_date}
        </div>
      )}
      {snapshotMut.error && (
        <div className="border border-down/40 bg-down/[0.06] px-3 py-2 mono text-[11px] text-down">
          快照失败：
          {snapshotMut.error instanceof Error
            ? snapshotMut.error.message
            : String(snapshotMut.error)}
        </div>
      )}

      <Tabs
        active={tab}
        onChange={(id) => setTab(id as TabId)}
        tabs={[
          { id: "rank", label: "排行" },
          { id: "flow", label: "资金流" },
          { id: "rotation", label: "轮动" },
          { id: "briefing", label: "📰 日报" },
          { id: "ai", label: "AI 主线" },
        ]}
      />

      <TabPanel active={tab === "rank"}>
        <div className="flex flex-col gap-3">
          <KindWindowBar
            kind={kind}
            window={window}
            onKindChange={setKind}
            onWindowChange={setWindow}
          />
          <SectorRankTable kind={kind} window={window} top={30} />
        </div>
      </TabPanel>

      <TabPanel active={tab === "flow"}>
        <SectorFlowDashboard />
      </TabPanel>

      <TabPanel active={tab === "rotation"}>
        <div className="flex flex-col gap-3">
          <KindWindowBar
            kind={kind}
            window={window}
            onKindChange={setKind}
            onWindowChange={setWindow}
          />
          <SectorRotationPanel kind={kind} window={window} />
        </div>
      </TabPanel>

      <TabPanel active={tab === "ai"}>
        <div className="grid grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)] gap-4 min-h-[500px]">
          <SectorAnalysisHistoryList
            activeId={aiHistoryId}
            onSelect={openAiHistory}
          />
          <Frame
            title="AI 资金主线"
            meta={
              aiHistoryId
                ? `历史 · ${aiSnapshot?.main_theme ?? "loading…"}`
                : "实时分析"
            }
          >
            <div className="p-2 space-y-2">
              {aiHistoryId && (
                <div className="flex items-center justify-between border border-accent/40 bg-accent/[0.06] px-2.5 py-1.5">
                  <span className="mono text-[10.5px] text-accent">
                    正在查看历史快照
                  </span>
                  <button
                    type="button"
                    onClick={enterLiveMode}
                    className="h-6 px-2 mono text-[10.5px] border border-line-subtle text-ink-tertiary hover:text-accent"
                  >
                    返回实时
                  </button>
                </div>
              )}
              <SectorLandscapeCard
                key={aiHistoryId ? `h${aiHistoryId}` : "live"}
                autoRun={!aiHistoryId}
                snapshot={aiSnapshot}
                snapshotCreatedAt={aiHistoryCreatedAt}
              />
            </div>
          </Frame>
        </div>
      </TabPanel>

      <TabPanel active={tab === "briefing"}>
        <SectorBriefingTab initialBriefingId={initialBriefingId} />
      </TabPanel>
    </div>
  );
}

/** rank / rotation 共用的 [类别|窗口] 工具栏 (state 在顶层跨 tab 保留) */
function KindWindowBar({
  kind,
  window: win,
  onKindChange,
  onWindowChange,
}: {
  kind: SectorKind;
  window: SectorWindow;
  onKindChange: (v: SectorKind) => void;
  onWindowChange: (v: SectorWindow) => void;
}) {
  return (
    <div className="flex items-center gap-3 flex-wrap">
      <Segmented
        label="类别"
        value={kind}
        options={[
          { v: "industry", label: "行业" },
          { v: "concept", label: "概念" },
        ]}
        onChange={(v) => onKindChange(v as SectorKind)}
      />
      <Segmented
        label="窗口"
        value={win}
        options={[
          { v: "today", label: "今日" },
          { v: "5d", label: "5 日" },
          { v: "10d", label: "10 日" },
        ]}
        onChange={(v) => onWindowChange(v as SectorWindow)}
      />
    </div>
  );
}

function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { v: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="mono text-[10.5px] text-ink-tertiary tracking-wider">
        {label}
      </span>
      <div className="flex items-center border border-line-subtle">
        {options.map((o) => (
          <button
            key={o.v}
            type="button"
            onClick={() => onChange(o.v)}
            className={cn(
              "h-7 px-3 mono text-[11px] border-r border-line-subtle last:border-r-0",
              value === o.v
                ? "bg-accent/[0.08] text-accent"
                : "text-ink-secondary hover:text-ink-primary",
            )}
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}
