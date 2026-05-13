"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send, Trash2, Plus, MessageSquare, AlertTriangle } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ChatSession,
  ChatStoredMessage,
  LLMUsage,
  ListResult,
  QAResponse,
  StockAnalysis,
  StockAnalysisHistoryDetail,
  StockAnalysisHistoryItem,
  ToolInvocation,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { ErrorBanner, EmptyState, SectionSkeleton } from "@/components/domain/States";
import { Markdown } from "@/components/ui/Markdown";
import { TabPanel } from "@/components/ui/TabPanel";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmProvider";
import { StockAnalysisCard } from "@/components/market/StockAnalysisCard";
import { StockNewsList } from "@/components/market/StockNewsList";
import { StockFinancialsTable } from "@/components/market/StockFinancialsTable";
import { AnalysisHistoryList } from "@/components/market/AnalysisHistoryList";
import { StockCodeInput } from "@/components/domain/StockCodeInput";

type TabId = "chat" | "analysis";

/**
 * 「AI 问股」双栏页面 (左：会话列表 / 右：对话区).
 *
 * 流程：
 * - 进入页面默认创建一条空对话
 * - 输入框发送 → POST /api/llm/chat/ask（同步多轮，可能调多个工具）
 * - 返回的 sources 渲染成 [N] 引用块，可展开看 args / result
 * - 顶部显示今日 token / 成本 / 预算条
 */
export default function ChatPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [tab, setTab] = useState<TabId>("chat");
  const [activeId, setActiveId] = useState<number | null>(null);
  const [input, setInput] = useState("");
  const [pendingError, setPendingError] = useState<string | null>(null);
  // 仅在「首次加载」自动选中最近会话；后续用户主动 setActiveId(null)
  // （如点击"新会话"）不应被这个 effect 反弹回去。
  const didAutoSelectRef = useRef(false);

  const sessions = useQuery({
    queryKey: ["llm", "sessions", "qa"],
    queryFn: () =>
      api<ListResult<ChatSession>>("/api/llm/chat/sessions?kind=qa&limit=50"),
    refetchInterval: 30_000,
  });

  const usage = useQuery({
    queryKey: ["llm", "usage"],
    queryFn: () => api<LLMUsage>("/api/llm/usage/today"),
    refetchInterval: 60_000,
  });

  const detail = useQuery({
    queryKey: ["llm", "session", activeId],
    queryFn: () =>
      api<{ session: ChatSession; messages: ChatStoredMessage[] }>(
        `/api/llm/chat/sessions/${activeId}`,
      ),
    enabled: activeId !== null,
  });

  // 自动选中第一条会话（仅首次加载）
  useEffect(() => {
    if (didAutoSelectRef.current) return;
    if (!sessions.data) return; // 还没拉到，等下一轮
    if (activeId == null && sessions.data.items.length > 0) {
      setActiveId(sessions.data.items[0].id);
    }
    // 不论选中或会话列表为空，都把"已尝试自动选"状态固化，
    // 避免用户点"新会话"清空 activeId 后被反弹回最近会话.
    didAutoSelectRef.current = true;
  }, [sessions.data, activeId]);

  const ask = useMutation({
    mutationFn: (body: { question: string; session_id: number | null }) =>
      api<QAResponse>("/api/llm/chat/ask", {
        method: "POST",
        body,
      }),
    onSuccess: (data) => {
      setPendingError(null);
      setActiveId(data.session_id);
      qc.invalidateQueries({ queryKey: ["llm", "session", data.session_id] });
      qc.invalidateQueries({ queryKey: ["llm", "sessions", "qa"] });
      qc.invalidateQueries({ queryKey: ["llm", "usage"] });
    },
    onError: (err) => {
      setPendingError(err instanceof Error ? err.message : String(err));
    },
  });

  const archiveMut = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/chat/sessions/${id}/archive`, { method: "POST", body: {} }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm", "sessions", "qa"] });
    },
  });

  const deleteMut = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/chat/sessions/${id}`, { method: "DELETE" }),
    onSuccess: (_d, id) => {
      qc.invalidateQueries({ queryKey: ["llm", "sessions", "qa"] });
      if (activeId === id) setActiveId(null);
    },
  });

  const submit = () => {
    const q = input.trim();
    if (!q || ask.isPending) return;
    setInput("");
    ask.mutate({ question: q, session_id: activeId });
  };

  const messages = detail.data?.messages ?? [];
  const visibleMessages = useMemo(
    () => messages.filter((m) => m.role !== "system"),
    [messages],
  );

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="AI 问股"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            LLM · TOOLS
          </span>
        }
        meta={
          <span>
            AI 问股 · 数据来自工具调用 · 数字必带 [来源] 引用
          </span>
        }
        actions={
          usage.data && (
            <UsageBadge usage={usage.data} />
          )
        }
      />

      <Tabs
        active={tab}
        onChange={(id) => setTab(id as TabId)}
        tabs={[
          { id: "chat", label: "AI 问股" },
          { id: "analysis", label: "个股分析" },
        ]}
      />

      <TabPanel active={tab === "chat"}>
        <div className="grid grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)] gap-4 min-h-[500px]">
          {/* 左：会话列表 */}
          <SessionList
            items={sessions.data?.items ?? []}
            loading={sessions.isLoading}
            activeId={activeId}
            onSelect={setActiveId}
            onCreate={() => {
              setActiveId(null);
              setInput("");
            }}
            onArchive={(id) => archiveMut.mutate(id)}
            onDelete={async (id, title) => {
              const ok = await confirm({
                title: "删除会话",
                description: `会话「${title}」及全部消息将被永久删除，不可恢复。`,
                confirmLabel: "删除",
                tone: "danger",
              });
              if (ok) deleteMut.mutate(id);
            }}
          />

          {/* 右：对话区 */}
          <Frame
            title={detail.data?.session.title ?? "新会话"}
            meta={
              activeId
                ? `id=${activeId} · ${visibleMessages.length} 条`
                : "未选中"
            }
          >
            <div className="px-3 pb-3 flex flex-col gap-3">
              {/* 消息流 */}
              <div className="overflow-y-auto max-h-[calc(100vh-360px)] min-h-[300px] flex flex-col gap-3 pt-1">
                {detail.isLoading && activeId !== null && <SectionSkeleton height={120} />}
                {(!activeId || visibleMessages.length === 0) && !ask.isPending && (
                  <EmptyHint onPick={(q) => setInput(q)} />
                )}
                {visibleMessages.map((m) => (
                  <MessageRow key={m.id} message={m} />
                ))}
                {ask.isPending && <PendingRow />}
                {pendingError && <ErrorBanner error={new Error(pendingError)} />}
              </div>

              {/* 输入栏 */}
              <div className="flex items-end gap-2 border-t border-line-subtle pt-3">
                <textarea
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  rows={3}
                  placeholder="问点什么 · 比如「600519 现在怎么样？」"
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                      e.preventDefault();
                      submit();
                    }
                  }}
                  className="flex-1 resize-y px-3 py-2 mono text-[12.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-tertiary"
                />
                <Button
                  variant="primary"
                  leftIcon={<Send strokeWidth={2} />}
                  onClick={submit}
                  disabled={!input.trim() || ask.isPending}
                  className="self-end"
                >
                  {ask.isPending ? "推理中…" : "发送"}
                </Button>
              </div>
              <div className="mono text-[10.5px] text-ink-muted">
                ⌘+Enter 发送
              </div>
            </div>
          </Frame>
        </div>
      </TabPanel>

      <TabPanel active={tab === "analysis"}>
        {/* 结构化分析（同步多轮工具 + 强约束 JSON output）*/}
        <AnalyzeStockSection />
      </TabPanel>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function UsageBadge({ usage }: { usage: LLMUsage }) {
  const used = usage.cost_yuan;
  const limit = usage.budget_yuan;
  const pct = limit > 0 ? Math.min(100, (used / limit) * 100) : 0;
  const danger = pct > 80;
  return (
    <div className="flex items-center gap-2 mono text-[10.5px] text-ink-secondary">
      <span>
        今日 ¥{used.toFixed(3)} / ¥{limit.toFixed(2)}
      </span>
      <div className="w-24 h-1.5 bg-line-subtle relative overflow-hidden">
        <div
          className={cn("absolute inset-y-0 left-0", danger ? "bg-down" : "bg-accent")}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-ink-tertiary">
        {usage.tokens_in + usage.tokens_out} tok
      </span>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function SessionList({
  items,
  loading,
  activeId,
  onSelect,
  onCreate,
  onArchive: _onArchive,
  onDelete,
}: {
  items: ChatSession[];
  loading: boolean;
  activeId: number | null;
  onSelect: (id: number) => void;
  onCreate: () => void;
  onArchive: (id: number) => void;
  onDelete: (id: number, title: string) => void;
}) {
  const isComposingNew = activeId === null;
  return (
    <Frame title="历史会话" meta={`${items.length}`}>
      <div className="px-2 pb-3 flex flex-col gap-2">
        <button
          type="button"
          onClick={onCreate}
          aria-pressed={isComposingNew}
          className={cn(
            "h-8 border text-[12px] flex items-center justify-center gap-1.5 transition-colors",
            isComposingNew
              ? "border-accent text-accent bg-accent/[0.06]"
              : "border-dashed border-line-subtle text-ink-tertiary hover:border-accent hover:text-accent",
          )}
        >
          <Plus className="w-3.5 h-3.5" strokeWidth={1.5} />
          {isComposingNew ? "新会话（待输入）" : "新会话"}
        </button>
        {loading && <SectionSkeleton height={120} />}
        {!loading && items.length === 0 && (
          <div className="text-[11.5px] text-ink-tertiary py-4 text-center">
            暂无会话
          </div>
        )}
        <ul className="space-y-px overflow-y-auto max-h-[calc(100vh-340px)] min-h-[260px]">
          {items.map((s) => (
            <li
              key={s.id}
              className={cn(
                "group flex items-center gap-2 px-2.5 py-1.5 border-l-2 cursor-pointer",
                s.id === activeId
                  ? "bg-accent/[0.06] border-l-accent"
                  : "border-l-transparent hover:bg-elevated",
              )}
              onClick={() => onSelect(s.id)}
            >
              <MessageSquare className="w-3 h-3 text-ink-tertiary" strokeWidth={1.5} />
              <span className="flex-1 text-[12px] text-ink-secondary truncate">
                {s.title}
              </span>
              <button
                type="button"
                aria-label="删除"
                onClick={(e) => {
                  e.stopPropagation();
                  onDelete(s.id, s.title);
                }}
                className="opacity-0 group-hover:opacity-100 text-ink-tertiary hover:text-down"
              >
                <Trash2 className="w-3 h-3" strokeWidth={1.5} />
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function MessageRow({ message }: { message: ChatStoredMessage }) {
  if (message.role === "user") {
    return (
      <div className="flex flex-col gap-1">
        <div className="mono text-[10.5px] text-ink-tertiary">用户</div>
        <div className="px-3 py-2 bg-elevated/50 border border-line-subtle text-[13px] whitespace-pre-wrap">
          {message.content}
        </div>
      </div>
    );
  }
  if (message.role === "tool") {
    return <ToolResultRow message={message} />;
  }
  if (message.role === "assistant") {
    return (
      <div className="flex flex-col gap-1">
        <div className="mono text-[10.5px] text-accent">AI</div>
        {message.tool_calls.length > 0 && (
          <div className="border border-line-subtle bg-base/40 px-3 py-2 mono text-[11px] text-ink-tertiary">
            🔧 调用工具：
            {message.tool_calls.map((c) => c.name).join(", ")}
          </div>
        )}
        {message.content && (
          <div className="px-3 py-2 border border-line-subtle">
            <Markdown>{message.content}</Markdown>
          </div>
        )}
        {message.cost_yuan != null && (
          <div className="mono text-[9.5px] text-ink-muted">
            {message.tokens_in ?? 0} → {message.tokens_out ?? 0} tok · ¥{(message.cost_yuan ?? 0).toFixed(4)}
          </div>
        )}
      </div>
    );
  }
  return null;
}

function ToolResultRow({ message }: { message: ChatStoredMessage }) {
  const [open, setOpen] = useState(false);
  let preview = message.content.slice(0, 120);
  try {
    const parsed = JSON.parse(message.content);
    preview = JSON.stringify(parsed.source ?? parsed, null, 0).slice(0, 120);
  } catch {
    /* ignore */
  }
  return (
    <details
      className="border border-line-subtle bg-base/40 px-3 py-1.5"
      open={open}
      onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}
    >
      <summary className="cursor-pointer mono text-[11px] text-ink-tertiary flex items-center gap-2">
        <span className="text-accent">⤷</span>
        {message.tool_name ?? "tool"}
        <span className="text-ink-muted truncate max-w-[60%]">
          {preview}
        </span>
      </summary>
      <pre className="mt-2 max-h-64 overflow-auto text-[10.5px] mono text-ink-secondary whitespace-pre-wrap">
        {prettyJson(message.content)}
      </pre>
    </details>
  );
}

function prettyJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

// ─────────────────────────────────────────────────────────── //
function PendingRow() {
  return (
    <div className="flex flex-col gap-1">
      <div className="mono text-[10.5px] text-accent pulse-soft">AI 推理中…</div>
      <div className="px-3 py-2 border border-line-subtle text-[12px] text-ink-tertiary">
        正在调用工具拉取最新数据…
      </div>
    </div>
  );
}

const EXAMPLE_PROMPTS: { label: string; prompt: string }[] = [
  { label: "价量", prompt: "600519 现在怎么样？" },
  { label: "信号", prompt: "今天有什么 BUY 信号？" },
  { label: "账户", prompt: "保守账户表现如何？" },
  { label: "财报", prompt: "茅台最近一份财报怎么样？" },
  { label: "板块", prompt: "白酒板块最近有什么消息和走势？" },
  { label: "概念", prompt: "002245 蔚蓝锂芯 所属概念有哪些？" },
  { label: "政策", prompt: "最近有什么宏观政策？" },
  { label: "公告", prompt: "600519 最近有什么公告？" },
];

function EmptyHint({ onPick }: { onPick: (q: string) => void }) {
  return (
    <div className="flex flex-col items-center justify-center min-h-[280px] py-6 px-4 gap-4">
      <EmptyState
        title="发起一段对话"
        description="点下方任意快捷问句，或直接键入。"
      />
      <div className="flex flex-wrap gap-1.5 max-w-[680px] justify-center">
        {EXAMPLE_PROMPTS.map((ex) => (
          <button
            key={ex.prompt}
            type="button"
            onClick={() => onPick(ex.prompt)}
            className="group flex items-center gap-1.5 h-7 px-2.5 mono text-[11px] border border-line-subtle hover:border-accent text-ink-secondary hover:text-accent transition-colors"
            title={ex.prompt}
          >
            <span className="text-[9.5px] tracking-wider text-ink-muted group-hover:text-accent">
              {ex.label.toUpperCase()}
            </span>
            <span className="truncate max-w-[260px]">{ex.prompt}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// 防止 ToolInvocation 类型未使用警告 —— 留作引用
export type { ToolInvocation };

// ─────────────────────────────────────────────────────────── //
// 结构化分析 section —— 双栏：左历史列表 / 右搜索 + 结果
// ─────────────────────────────────────────────────────────── //
function AnalyzeStockSection() {
  const qc = useQueryClient();
  const [query, setQuery] = useState("");
  const [activeCode, setActiveCode] = useState<string | null>(null);
  const [activeName, setActiveName] = useState<string | null>(null);
  // 历史快照模式：传入 snapshot 后卡片直接展示该记录，不发请求
  const [historyId, setHistoryId] = useState<number | null>(null);
  const [historySnapshot, setHistorySnapshot] = useState<StockAnalysis | null>(
    null,
  );
  const [historyCreatedAt, setHistoryCreatedAt] = useState<string | null>(null);

  // 用户主动发起一只标的分析（搜索选中 / 回车）：清空历史快照，进入实时模式
  const openLive = (code: string, name?: string) => {
    setActiveCode(code);
    setActiveName(name ?? null);
    setHistoryId(null);
    setHistorySnapshot(null);
    setHistoryCreatedAt(null);
    setQuery(code);
  };

  // 点击历史条目：先用列表里的轻量信息占位，再异步拉完整 payload
  const openHistory = async (item: StockAnalysisHistoryItem) => {
    setActiveCode(item.code);
    setActiveName(item.name);
    setHistoryId(item.id);
    setQuery(item.code);
    setHistorySnapshot(null);
    setHistoryCreatedAt(item.created_at);
    try {
      const detail = await qc.fetchQuery({
        queryKey: ["llm", "analyze-history", "detail", item.id],
        queryFn: () =>
          api<StockAnalysisHistoryDetail>(
            `/api/llm/chat/analyze/history/${item.id}`,
          ),
        staleTime: 5 * 60_000,
      });
      // 用户可能在拉详情的间隙又切走了，做一次防抖：仅当当前还停在这条 id 上才赋值
      setHistoryId((curr) => {
        if (curr === item.id) {
          setHistorySnapshot(detail);
          setHistoryCreatedAt(detail.created_at);
        }
        return curr;
      });
    } catch (e) {
      // 拉详情失败：降级为实时模式（用 code 重新跑分析）
      setHistoryId(null);
    }
  };

  // 用户手输 6 位代码不点建议项时，按 Enter 直接进入实时模式
  const onKeyDownFallback = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Enter") return;
    const c = query.trim();
    if (/^\d{6}$/.test(c) && (c !== activeCode || historyId !== null)) {
      e.preventDefault();
      openLive(c);
    }
  };

  const titleMeta = activeCode
    ? activeName
      ? `${activeCode} · ${activeName}${historyId ? " · 历史" : ""}`
      : `${activeCode}${historyId ? " · 历史" : ""}`
    : "输入代码或名称自动生成报告";

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)] gap-4 min-h-[500px]">
      {/* 左：历史分析列表 */}
      <AnalysisHistoryList activeId={historyId} onSelect={openHistory} />

      {/* 右：搜索 + 结果 */}
      <Frame title="AI 个股分析" meta={titleMeta}>
        <div
          className="px-3 pt-3 pb-3 flex flex-wrap items-center gap-2 border-b border-line-subtle"
          onKeyDown={onKeyDownFallback}
        >
          <StockCodeInput
            value={query}
            onChange={setQuery}
            onSelect={(s) => openLive(s.code, s.name)}
            placeholder="代码或名称 · 例 600506 / 茅台"
            className="w-56 relative"
            inputClassName="w-full h-7 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-tertiary"
          />
          <span className="mono text-[10.5px] text-ink-tertiary ml-2">
            ↑/↓ 选中 · 回车确认 · 选中后自动生成 · 左侧可回看历史
          </span>
        </div>

        <div className="p-2 space-y-3">
          {activeCode ? (
            <>
              <StockAnalysisCard
                key={historyId ? `h${historyId}` : `live-${activeCode}`}
                code={activeCode}
                autoRun={!historyId}
                snapshot={historySnapshot}
                snapshotCreatedAt={historyCreatedAt}
              />
              <StockNewsList code={activeCode} />
              <StockFinancialsTable code={activeCode} />
            </>
          ) : (
            <div className="px-3 py-6 mono text-[11.5px] text-ink-tertiary">
              输入股票代码或名称（如 600519 / 茅台），自动基于 K 线 + 多因子评分
              + 7 日新闻生成『情绪指数 / 操作建议 / 趋势预测 / 4 个狙击点位
              / 风险提示 / 利好催化』，并附最新资讯公告与近 4 期财报核心指标。
              已分析过的标的会出现在左侧历史列表，可快速回看。
            </div>
          )}
        </div>
      </Frame>
    </div>
  );
}
