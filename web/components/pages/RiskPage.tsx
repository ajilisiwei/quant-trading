"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatPercent } from "@/lib/format";
import type { ListResult, RiskRules, BlacklistEntry } from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { Pagination, type PageSize } from "@/components/domain/Pagination";
import { ErrorBanner, SectionSkeleton, EmptyState } from "@/components/domain/States";

type TabId = "rules" | "blacklist" | "blocked";

export default function RiskPage() {
  const [tab, setTab] = useState<TabId>("rules");

  return (
    <div>
      <PageHeader
        title="风控"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            RULES
          </span>
        }
        meta={<span>黑名单 + 单股仓位 + 日亏损熔断</span>}
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "rules", label: "规则" },
            { id: "blacklist", label: "黑名单" },
            { id: "blocked", label: "拦截记录" },
          ]}
        />
      </div>

      <TabPanel active={tab === "rules"}><RulesTab /></TabPanel>
      <TabPanel active={tab === "blacklist"}><BlacklistTab /></TabPanel>
      <TabPanel active={tab === "blocked"}><BlockedTab /></TabPanel>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function RulesTab() {
  const queryClient = useQueryClient();
  const rules = useQuery({
    queryKey: ["risk", "rules"],
    queryFn: () => api<RiskRules>("/api/risk/rules"),
  });

  const [posPct, setPosPct] = useState<number>(0.3);
  const [lossEnabled, setLossEnabled] = useState<boolean>(true);
  const [lossPct, setLossPct] = useState<number>(-3);
  const [sectorPct, setSectorPct] = useState<number>(0.4);
  const [tradeCapEnabled, setTradeCapEnabled] = useState<boolean>(false);
  const [tradeCap, setTradeCap] = useState<number>(10);

  // 读到数据后初始化本地编辑值
  useEffect(() => {
    if (!rules.data) return;
    setPosPct(rules.data.max_position_pct);
    setLossEnabled(rules.data.daily_loss_limit_pct !== null);
    setLossPct(rules.data.daily_loss_limit_pct ?? -3);
    setSectorPct(rules.data.max_sector_pct ?? 1);
    setTradeCapEnabled(rules.data.max_daily_trades !== null);
    setTradeCap(rules.data.max_daily_trades ?? 10);
  }, [rules.data]);

  const patch = useMutation({
    mutationFn: (body: {
      max_position_pct: number;
      daily_loss_limit_pct: number | null;
      max_sector_pct: number;
      max_daily_trades: number;
    }) => api<RiskRules>("/api/risk/rules", { method: "PATCH", body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["risk"] });
    },
  });

  if (rules.isLoading) return <SectionSkeleton height={300} />;
  if (rules.error) return <ErrorBanner error={rules.error} />;
  if (!rules.data) return null;

  const dirty =
    posPct !== rules.data.max_position_pct ||
    lossEnabled !== (rules.data.daily_loss_limit_pct !== null) ||
    (lossEnabled && lossPct !== rules.data.daily_loss_limit_pct) ||
    sectorPct !== (rules.data.max_sector_pct ?? 1) ||
    tradeCapEnabled !== (rules.data.max_daily_trades !== null) ||
    (tradeCapEnabled && tradeCap !== (rules.data.max_daily_trades ?? 10));

  const save = () =>
    patch.mutate({
      max_position_pct: posPct,
      daily_loss_limit_pct: lossEnabled ? lossPct : null,
      max_sector_pct: sectorPct,
      // 0 = 关闭该规则
      max_daily_trades: tradeCapEnabled ? tradeCap : 0,
    });

  const sectorEntries = Object.entries(rules.data.sectors ?? {});
  const sectorSummary: Array<[string, number]> = Object.entries(
    sectorEntries.reduce<Record<string, number>>((acc, [, sector]) => {
      acc[sector] = (acc[sector] ?? 0) + 1;
      return acc;
    }, {}),
  ).sort((a, b) => b[1] - a[1]);

  return (
    <div className="space-y-4">
      <Frame title="仓位上限" meta="单股最大仓位占比">
        <div className="px-4 pb-4 space-y-3">
          <p className="text-[11.5px] text-ink-tertiary">
            限制单只股票占组合净值的最大比例。仅对 BUY 信号生效。
          </p>
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="label-caps">阈值</span>
              <span className="mono text-[18px] num-tight">
                {(posPct * 100).toFixed(0)}%
              </span>
            </div>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={posPct}
              onChange={(e) => setPosPct(parseFloat(e.target.value))}
              className="w-full accent-emerald-500"
            />
            <div className="flex justify-between mono text-[10px] text-ink-tertiary">
              <span>0%</span>
              <span>50%</span>
              <span>100%</span>
            </div>
          </div>
        </div>
      </Frame>

      <Frame title="日亏损熔断" meta="日亏损熔断">
        <div className="px-4 pb-4 space-y-3">
          <p className="text-[11.5px] text-ink-tertiary">
            组合当日亏损达到阈值后，拦截所有 BUY 信号；SELL 信号（止损/平仓）总是放行。
          </p>
          <label className="flex items-center gap-2 text-[12px]">
            <input
              type="checkbox"
              checked={!lossEnabled}
              onChange={(e) => setLossEnabled(!e.target.checked)}
              className="accent-emerald-500"
            />
            <span>不启用此规则</span>
          </label>
          <div
            className={cn(
              "space-y-2 transition-opacity",
              !lossEnabled && "opacity-40 pointer-events-none",
            )}
          >
            <div className="flex items-center justify-between">
              <span className="label-caps">阈值</span>
              <span className="mono text-[18px] num-tight text-down">
                {formatPercent(lossPct, { sign: false })}
              </span>
            </div>
            <input
              type="range"
              min={-10}
              max={0}
              step={0.5}
              value={lossPct}
              onChange={(e) => setLossPct(parseFloat(e.target.value))}
              className="w-full accent-emerald-500"
              disabled={!lossEnabled}
            />
            <div className="flex justify-between mono text-[10px] text-ink-tertiary">
              <span>-10%</span>
              <span>-5%</span>
              <span>0%</span>
            </div>
          </div>
        </div>
      </Frame>

      <Frame title="行业集中度" meta="单行业最大集中度">
        <div className="px-4 pb-4 space-y-3">
          <p className="text-[11.5px] text-ink-tertiary">
            限制同一行业（按 watchlist 中的 sector 字段聚合）总持仓占组合净值的最大比例。
            仅对 BUY 信号生效；100% = 不限制。
          </p>
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="label-caps">阈值</span>
              <span className="mono text-[18px] num-tight">
                {(sectorPct * 100).toFixed(0)}%
              </span>
            </div>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={sectorPct}
              onChange={(e) => setSectorPct(parseFloat(e.target.value))}
              className="w-full accent-emerald-500"
            />
            <div className="flex justify-between mono text-[10px] text-ink-tertiary">
              <span>0%</span>
              <span>50%</span>
              <span>100%</span>
            </div>
          </div>
          {sectorSummary.length > 0 && (
            <div className="pt-2 border-t border-line-subtle">
              <div className="label-caps mb-1.5">行业映射</div>
              <div className="flex flex-wrap gap-1.5">
                {sectorSummary.map(([sector, count]) => (
                  <span
                    key={sector}
                    className="mono text-[10.5px] px-1.5 h-5 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary"
                  >
                    {sector}
                    <span className="text-ink-tertiary ml-1">×{count}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      </Frame>

      <Frame title="日成交上限" meta="单日最大成交笔数">
        <div className="px-4 pb-4 space-y-3">
          <p className="text-[11.5px] text-ink-tertiary">
            达到当日成交笔数上限后，所有 BUY 信号被拦截；SELL 信号（止损/平仓）继续放行。
            主要用于防止策略过度交易或日内过度交易。
          </p>
          <label className="flex items-center gap-2 text-[12px]">
            <input
              type="checkbox"
              checked={!tradeCapEnabled}
              onChange={(e) => setTradeCapEnabled(!e.target.checked)}
              className="accent-emerald-500"
            />
            <span>不启用此规则</span>
          </label>
          <div
            className={cn(
              "space-y-2 transition-opacity",
              !tradeCapEnabled && "opacity-40 pointer-events-none",
            )}
          >
            <div className="flex items-center justify-between">
              <span className="label-caps">阈值</span>
              <span className="mono text-[18px] num-tight">{tradeCap} 笔</span>
            </div>
            <input
              type="range"
              min={1}
              max={50}
              step={1}
              value={tradeCap}
              onChange={(e) => setTradeCap(parseInt(e.target.value, 10))}
              className="w-full accent-emerald-500"
              disabled={!tradeCapEnabled}
            />
            <div className="flex justify-between mono text-[10px] text-ink-tertiary">
              <span>1</span>
              <span>25</span>
              <span>50</span>
            </div>
          </div>
        </div>
      </Frame>

      <div className="flex items-center gap-3 mt-2">
        <button
          type="button"
          disabled={!dirty || patch.isPending}
          onClick={save}
          className={cn(
            "h-8 px-4 mono text-[12px] font-medium",
            dirty
              ? "bg-accent hover:bg-accent-hover text-base"
              : "bg-elevated text-ink-tertiary cursor-not-allowed",
          )}
        >
          {patch.isPending ? "保存中…" : "保存"}
        </button>
        {!dirty && (
          <span className="text-[11px] text-ink-tertiary">无修改</span>
        )}
        {patch.error && <ErrorBanner error={patch.error} />}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function BlacklistTab() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);
  const list = useQuery({
    queryKey: ["risk", "blacklist", page, size],
    queryFn: () =>
      api<ListResult<BlacklistEntry>>(
        `/api/risk/blacklist?limit=${size}&offset=${page * size}`,
      ),
    placeholderData: (prev) => prev,
  });

  const [code, setCode] = useState("");
  const [reason, setReason] = useState("");

  const add = useMutation({
    mutationFn: (body: { code: string; reason: string }) =>
      api("/api/risk/blacklist", { method: "POST", body }),
    onSuccess: () => {
      setCode("");
      setReason("");
      queryClient.invalidateQueries({ queryKey: ["risk"] });
    },
  });

  const remove = useMutation({
    mutationFn: (c: string) =>
      api(`/api/risk/blacklist/${c}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["risk"] }),
  });

  return (
    <Frame title="黑名单" meta={`${list.data?.total ?? 0} 条`}>
      {list.isLoading && <SectionSkeleton height={200} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <div className="px-3 pb-4">
          <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-420px)] min-h-[300px]">
          <table className="w-full text-[12px]">
            <thead className="sticky top-0 z-[1] bg-surface">
              <tr className="border-b border-line-subtle bg-base/40">
                <th className="label-caps text-left py-2 pl-3 font-medium">
                  code
                </th>
                <th className="label-caps text-left py-2 font-medium">
                  原因
                </th>
                <th className="label-caps text-right py-2 pr-3 font-medium">
                  操作
                </th>
              </tr>
            </thead>
            <tbody>
              {list.data.items.length === 0 && (
                <tr>
                  <td colSpan={3}>
                    <EmptyState
                      title="黑名单为空"
                      description="添加代码后，扫描结果中该代码的所有信号都会被拦截"
                    />
                  </td>
                </tr>
              )}
              {list.data.items.map((b) => (
                <tr
                  key={b.code}
                  className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                >
                  <td className="mono text-ink-primary pl-3">{b.code}</td>
                  <td className="text-ink-secondary">
                    {b.reason || (
                      <span className="text-ink-muted">—</span>
                    )}
                  </td>
                  <td className="text-right pr-3">
                    <button
                      type="button"
                      onClick={() => remove.mutate(b.code)}
                      disabled={remove.isPending}
                      className="text-ink-tertiary hover:text-down disabled:opacity-50"
                      aria-label={`删除 ${b.code}`}
                    >
                      <Trash2 className="w-3.5 h-3.5" strokeWidth={1.5} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          {list.data.items.length > 0 && (
            <Pagination
              pageIndex={page}
              pageSize={size}
              total={list.data.total}
              totalPages={Math.max(1, Math.ceil(list.data.total / size))}
              isFetching={list.isFetching}
              onPageChange={setPage}
              onPageSizeChange={(s) => {
                setSize(s);
                setPage(0);
              }}
            />
          )}

          {/* 添加表单 */}
          <div className="mt-4 pt-4 border-t border-line-subtle flex items-center gap-2">
            <input
              type="text"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="代码 (如 688999)"
              className="h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent w-40"
            />
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="原因 (可选)"
              className="h-8 px-2.5 text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent flex-1"
            />
            <button
              type="button"
              onClick={() => code.trim() && add.mutate({ code: code.trim(), reason: reason.trim() })}
              disabled={!code.trim() || add.isPending}
              className="h-8 px-3 bg-accent hover:bg-accent-hover text-base text-[12px] font-medium disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" strokeWidth={2} />
              添加
            </button>
          </div>

          {add.error && (
            <div className="mt-2">
              <ErrorBanner error={add.error} />
            </div>
          )}
        </div>
      )}
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function BlockedTab() {
  const list = useQuery({
    queryKey: ["risk", "blocked"],
    queryFn: () => api<ListResult<unknown> & { note?: string }>("/api/risk/blocked"),
  });

  return (
    <Frame title="拦截记录" meta="拦截记录">
      {list.isLoading && <SectionSkeleton height={120} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <EmptyState
          title="尚未持久化拦截记录"
          description={
            list.data.note ?? "扫描时实时返回拦截信息；Sprint 2 升级为 SQLite 落库"
          }
        />
      )}
    </Frame>
  );
}
