"use client";

import { useEffect, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Loader2,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ErrorBanner } from "@/components/domain/States";
import type {
  HistoricalEvidence,
  StockAnalysis,
  StockOperation,
  StockSentimentLabel,
  StockTrend,
} from "@/lib/types";

// AI 个股结构化分析卡片（Tier 1 — 对齐老项目决策仪表盘）。
// 调 POST /api/llm/chat/analyze?code=xxx 一次出全部字段。

interface Props {
  code: string;
  /** 挂载或 code 变化时自动触发一次分析（默认 false：保持点击触发） */
  autoRun?: boolean;
  /** 历史快照：传入时直接展示，不发请求；点击"重新分析"才会现跑 */
  snapshot?: StockAnalysis | null;
  /** 快照创建时间（仅 ``snapshot`` 模式下显示） */
  snapshotCreatedAt?: string | null;
}

function sentimentRing(score: number): { color: string; bg: string; label: string } {
  if (score >= 80) return { color: "text-up", bg: "stroke-up", label: "极度贪婪" };
  if (score >= 60) return { color: "text-up", bg: "stroke-up", label: "贪婪" };
  if (score >= 40) return { color: "text-warn", bg: "stroke-warn", label: "中性" };
  if (score >= 20) return { color: "text-down", bg: "stroke-down", label: "恐惧" };
  return { color: "text-down", bg: "stroke-down", label: "极度恐惧" };
}

function operationTone(op: StockOperation): string {
  if (op === "买入" || op === "加仓") return "text-up bg-up/10 border-up/40";
  if (op === "持有" || op === "观望") return "text-ink-secondary bg-elevated border-line";
  return "text-down bg-down/10 border-down/40";
}

function trendTone(t: StockTrend): string {
  if (t === "看多" || t === "震荡偏多") return "text-up";
  if (t === "震荡") return "text-ink-secondary";
  return "text-down";
}

/** M3：操作建议下方的历史命中率小标签 */
function EvidenceLine({
  evidence,
  operation,
}: {
  evidence: HistoricalEvidence | null | undefined;
  operation: StockOperation;
}) {
  // 持有 / 观望：业务上无方向，不显示命中率
  const actionable =
    operation === "买入" ||
    operation === "加仓" ||
    operation === "减仓" ||
    operation === "卖出";
  if (!actionable) {
    return null;
  }
  if (!evidence) {
    return (
      <div className="mt-1.5 text-[10.5px] text-ink-tertiary leading-snug">
        历史样本不足 (&lt; 5)，仅供参考
      </div>
    );
  }
  const pct = Math.round(evidence.hit_rate * 100);
  const hits = Math.round(evidence.hit_rate * evidence.sample_count);
  const avg = evidence.avg_return_pct;
  const sign = avg >= 0 ? "+" : "";
  const tone = pct >= 60 ? "text-up" : pct >= 40 ? "text-warn" : "text-down";
  return (
    <div className="mt-1.5 text-[10.5px] text-ink-secondary leading-snug">
      历史同场景{" "}
      <span className={cn("mono", tone)}>{pct}%</span> 命中 ({hits}/
      {evidence.sample_count}) · 平均{" "}
      <span className={cn("mono", avg >= 0 ? "text-up" : "text-down")}>
        {sign}
        {avg.toFixed(1)}%
      </span>{" "}
      ({evidence.horizon_label})
    </div>
  );
}

function labelTone(l: StockSentimentLabel): string {
  if (l === "极度贪婪" || l === "贪婪") return "text-up";
  if (l === "中性") return "text-warn";
  return "text-down";
}

function SentimentDial({ score, label }: { score: number; label: StockSentimentLabel }) {
  // 简化的环形进度（SVG，不依赖额外库）
  const radius = 56;
  const circumference = 2 * Math.PI * radius;
  const progress = (Math.max(0, Math.min(100, score)) / 100) * circumference;
  const ring = sentimentRing(score);

  return (
    <div className="flex flex-col items-center justify-center gap-2 py-3">
      <div className="relative w-[140px] h-[140px]">
        <svg viewBox="0 0 140 140" className="w-full h-full -rotate-90">
          <circle
            cx="70" cy="70" r={radius}
            className="stroke-line-subtle fill-none"
            strokeWidth="8"
          />
          <circle
            cx="70" cy="70" r={radius}
            className={cn("fill-none transition-all duration-700", ring.bg)}
            strokeWidth="8"
            strokeDasharray={`${progress} ${circumference}`}
            strokeLinecap="round"
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className={cn("mono text-[36px] leading-none font-medium", ring.color)}>
            {score}
          </span>
          <span className={cn("mono text-[11px] mt-1", labelTone(label))}>{label}</span>
        </div>
      </div>
      <span className="mono text-[10px] text-ink-tertiary tracking-wider">情绪指数 0-100</span>
    </div>
  );
}

function SniperBlock({
  title, price, note, tone,
}: {
  title: string; price: number; note: string;
  tone: "buy" | "secondary" | "stop" | "take";
}) {
  const colorMap = {
    buy: "text-up border-up/30",
    secondary: "text-accent border-accent/30",
    stop: "text-down border-down/30",
    take: "text-warn border-warn/30",
  } as const;
  return (
    <div className={cn("border bg-elevated/30 px-3 py-2.5", colorMap[tone])}>
      <div className="text-[10.5px] text-ink-tertiary tracking-wider label-caps mb-1">
        {title}
      </div>
      <div className="mono text-[20px] leading-tight font-medium">
        {price.toFixed(2)}
      </div>
      {note && (
        <div className="text-[10.5px] text-ink-tertiary mt-1 truncate" title={note}>
          {note}
        </div>
      )}
    </div>
  );
}

export function StockAnalysisCard({
  code,
  autoRun = false,
  snapshot = null,
  snapshotCreatedAt = null,
}: Props) {
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: (c: string) =>
      api<StockAnalysis>(`/api/llm/chat/analyze?code=${c}`, { method: "POST" }),
    onSuccess: () => {
      // 新落库的记录会出现在左侧历史列表，立刻让列表刷一次
      qc.invalidateQueries({ queryKey: ["llm", "analyze-history"] });
    },
  });

  const { mutate } = m;
  // React 18 StrictMode 在 dev 会把 effect 跑两次以暴露副作用；这里用 ref
  // 记录最后一次触发的 code，确保同一 code 在 autoRun 模式下只 mutate 一次，
  // 避免同一标的被分析两次（DB 落两条历史记录）。
  const lastFiredCodeRef = useRef<string | null>(null);
  useEffect(() => {
    if (snapshot) return; // 快照模式不自动触发请求
    if (!autoRun) return;
    if (!/^\d{6}$/.test(code)) return;
    if (lastFiredCodeRef.current === code) return;
    lastFiredCodeRef.current = code;
    mutate(code);
    // 仅在 code / autoRun / snapshot 切换时重跑；mutate 是 react-query 稳定引用。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, autoRun, snapshot]);

  // 实时请求结果优先于快照（点了"重新分析"后展示最新）
  const data = m.data ?? snapshot ?? null;
  const isSnapshotView = !m.data && !!snapshot;

  return (
    <div className="border border-line-subtle bg-base">
      {/* 顶部：触发按钮 + 状态 */}
      <div className="px-3 pt-2 pb-3 border-b border-line-subtle flex items-center justify-between">
        <div className="text-[11px] text-ink-tertiary">
          {data ? (
            <span>
              {isSnapshotView && snapshotCreatedAt && (
                <span className="text-accent mr-1">
                  历史 · {formatHistoryTime(snapshotCreatedAt)} ·
                </span>
              )}
              基于 {data.as_of} 数据 · {data.provider} ·{" "}
              {data.tokens_in + data.tokens_out} tokens · ¥
              {data.cost_yuan.toFixed(4)}
            </span>
          ) : (
            "点击右侧按钮生成结构化分析（情绪指数 / 操作建议 / 狙击点位 / 风险提示）"
          )}
        </div>
        <button
          type="button"
          onClick={() => m.mutate(code)}
          disabled={m.isPending}
          className={cn(
            "h-7 px-3 mono text-[11.5px] inline-flex items-center gap-1.5",
            "border border-accent/60 text-accent hover:bg-accent/10",
            m.isPending && "opacity-60 cursor-wait",
          )}
        >
          {m.isPending ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" strokeWidth={1.8} />
          ) : (
            <Sparkles className="w-3.5 h-3.5" strokeWidth={1.8} />
          )}
          {m.isPending ? "分析中…" : data ? "重新分析" : "生成 AI 分析"}
        </button>
      </div>

      {m.error && (
        <div className="px-3 py-3">
          <ErrorBanner error={m.error} />
        </div>
      )}

      {data && (
        <div className="px-3 py-4 space-y-5">
          {/* —— Headline 行：情绪环 + KEY INSIGHT + 操作 + 趋势 —— */}
          <div className="grid grid-cols-1 md:grid-cols-[180px_1fr] gap-4 items-stretch">
            <div className="border border-line-subtle bg-elevated/30">
              <SentimentDial score={data.sentiment_score} label={data.sentiment_label} />
            </div>
            <div className="flex flex-col gap-3">
              <div>
                <div className="text-[10px] text-ink-tertiary label-caps tracking-wider mb-1.5">
                  KEY INSIGHT · 核心结论
                </div>
                <div className="text-[14px] text-ink-primary leading-relaxed">
                  {data.key_insight}
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3 mt-auto">
                <div className="border border-line-subtle px-3 py-2.5">
                  <div className="text-[10px] text-ink-tertiary label-caps mb-1">操作建议</div>
                  <div
                    className={cn(
                      "mono text-[16px] inline-flex items-center px-1.5 h-6 border",
                      operationTone(data.operation),
                    )}
                  >
                    {data.operation}
                  </div>
                  <EvidenceLine
                    evidence={data.historical_evidence}
                    operation={data.operation}
                  />
                </div>
                <div className="border border-line-subtle px-3 py-2.5">
                  <div className="text-[10px] text-ink-tertiary label-caps mb-1">趋势预测</div>
                  <div className={cn("mono text-[16px] inline-flex items-center gap-1", trendTone(data.trend))}>
                    {data.trend.includes("多") ? (
                      <TrendingUp className="w-4 h-4" strokeWidth={1.8} />
                    ) : data.trend.includes("空") ? (
                      <TrendingDown className="w-4 h-4" strokeWidth={1.8} />
                    ) : null}
                    {data.trend}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* —— 狙击点位 —— */}
          <div>
            <div className="text-[10px] text-ink-tertiary label-caps tracking-wider mb-2 flex items-center gap-1">
              <Target className="w-3 h-3" strokeWidth={1.8} />
              STRATEGY POINTS · 狙击点位
            </div>
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
              <SniperBlock
                title="理想买入"
                price={data.sniper_points.ideal_buy}
                note={data.sniper_points.ideal_buy_note}
                tone="buy"
              />
              <SniperBlock
                title="二次买入"
                price={data.sniper_points.secondary_buy}
                note={data.sniper_points.secondary_buy_note}
                tone="secondary"
              />
              <SniperBlock
                title="止损价位"
                price={data.sniper_points.stop_loss}
                note={data.sniper_points.stop_loss_note}
                tone="stop"
              />
              <SniperBlock
                title="止盈目标"
                price={data.sniper_points.take_profit}
                note={data.sniper_points.take_profit_note}
                tone="take"
              />
            </div>
          </div>

          {/* —— 风险 / 利好双栏 —— */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="border border-down/30 bg-down/[0.04] px-3 py-3">
              <div className="text-[10.5px] text-down label-caps tracking-wider mb-2 flex items-center gap-1">
                <AlertTriangle className="w-3 h-3" strokeWidth={1.8} />
                风险提示 ({data.risk_alerts.length})
              </div>
              {data.risk_alerts.length === 0 ? (
                <div className="text-[12px] text-ink-tertiary">未识别明显风险</div>
              ) : (
                <ul className="space-y-1.5">
                  {data.risk_alerts.map((r, i) => (
                    <li
                      key={`risk-${i}-${String(r).slice(0, 24)}`}
                      className="text-[12px] text-ink-primary leading-relaxed flex gap-2"
                    >
                      <span className="text-down mt-0.5">•</span>
                      <span>{r}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="border border-up/30 bg-up/[0.04] px-3 py-3">
              <div className="text-[10.5px] text-up label-caps tracking-wider mb-2 flex items-center gap-1">
                <TrendingUp className="w-3 h-3" strokeWidth={1.8} />
                利好催化 ({data.positive_catalysts.length})
              </div>
              {data.positive_catalysts.length === 0 ? (
                <div className="text-[12px] text-ink-tertiary">暂无明显利好</div>
              ) : (
                <ul className="space-y-1.5">
                  {data.positive_catalysts.map((p, i) => (
                    <li
                      key={`catalyst-${i}-${String(p).slice(0, 24)}`}
                      className="text-[12px] text-ink-primary leading-relaxed flex gap-2"
                    >
                      <span className="text-up mt-0.5">•</span>
                      <span>{p}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* —— 技术 / 筹码 —— */}
          <div className="space-y-3">
            <div>
              <div className="text-[10.5px] text-ink-tertiary label-caps tracking-wider mb-1.5">
                技术面
              </div>
              <div className="text-[12.5px] text-ink-primary leading-relaxed">
                {data.technical_summary}
              </div>
            </div>
            {data.chips_health && (
              <div>
                <div className="text-[10.5px] text-ink-tertiary label-caps tracking-wider mb-1.5">
                  筹码结构
                </div>
                <div className="text-[12.5px] text-ink-secondary leading-relaxed">
                  {data.chips_health}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function formatHistoryTime(iso: string): string {
  // 后端 ISO with timezone → 本地 YYYY-MM-DD HH:mm
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n: number) => n.toString().padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}
