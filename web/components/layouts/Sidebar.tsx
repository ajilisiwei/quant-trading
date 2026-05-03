"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  LayoutDashboard,
  TrendingUp,
  Activity,
  Radio,
  Briefcase,
  Shield,
  Settings,
  Microscope,
  History,
  ChevronsUpDown,
  MessageSquare,
  Wand2,
  X,
} from "lucide-react";
import { cn } from "@/lib/cn";
import { api } from "@/lib/api";
import type { ScanResult } from "@/lib/types";

interface NavItem {
  label: string;
  href: string;
  icon: typeof LayoutDashboard;
}

const NAV: NavItem[] = [
  { label: "控制台", href: "/dashboard", icon: LayoutDashboard },
  { label: "行情", href: "/market", icon: TrendingUp },
  { label: "研究", href: "/research", icon: Microscope },
  { label: "AI 策略", href: "/strategies", icon: Wand2 },
  { label: "AI 问股", href: "/chat", icon: MessageSquare },
  { label: "回测", href: "/backtest", icon: Activity },
  { label: "回放", href: "/replay", icon: History },
  { label: "信号", href: "/signals", icon: Radio },
  { label: "账户", href: "/accounts", icon: Briefcase },
  { label: "风控", href: "/risk", icon: Shield },
  { label: "设置", href: "/settings", icon: Settings },
];

interface SidebarProps {
  /** 移动端 drawer 是否打开（lg 以上忽略，默认显示） */
  mobileOpen?: boolean;
  /** drawer 关闭回调（点导航 / 点遮罩 / 点关闭按钮） */
  onMobileClose?: () => void;
}

export function Sidebar({ mobileOpen = false, onMobileClose }: SidebarProps) {
  const pathname = usePathname() ?? "/";

  // 接最近一次扫描数据，用于 Signals 菜单徽章（passed/blocked）
  const todaySignals = useQuery({
    queryKey: ["signals", "today"],
    queryFn: () => api<ScanResult>("/api/signals/today"),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
  const passed = todaySignals.data?.passed ?? 0;
  const blocked = todaySignals.data?.blocked ?? 0;

  return (
    <>
      {/* 移动端遮罩层 */}
      {mobileOpen && (
        <button
          type="button"
          aria-label="关闭菜单"
          onClick={onMobileClose}
          className="lg:hidden fixed inset-0 z-40 bg-base/70 backdrop-blur-sm"
        />
      )}

      <aside
        className={cn(
          "w-[208px] flex-shrink-0 border-r border-line-subtle bg-base flex flex-col",
          // lg 以上：参与 flex 布局
          "lg:static lg:translate-x-0",
          // 小屏：fixed drawer，根据 mobileOpen 滑入滑出
          "fixed inset-y-0 left-0 z-50 transform transition-transform duration-200 ease-out lg:transition-none",
          mobileOpen ? "translate-x-0" : "-translate-x-full lg:translate-x-0",
        )}
      >
        {/* Brand */}
        <div className="h-12 flex items-center px-4 border-b border-line-subtle">
          <div className="w-6 h-6 border border-line-strong flex items-center justify-center mr-2.5">
            <span className="mono text-[9px] font-medium">QT</span>
          </div>
          <div className="flex-1 min-w-0">
            <div className="text-[12px] font-medium leading-tight">
              Quant Terminal
            </div>
            <div className="text-[9.5px] mono text-ink-tertiary leading-tight">
              v0.1.0 · LOCAL
            </div>
          </div>
          {/* 移动端关闭按钮 */}
          <button
            type="button"
            aria-label="关闭菜单"
            onClick={onMobileClose}
            className="lg:hidden w-7 h-7 -mr-1.5 flex items-center justify-center text-ink-tertiary hover:text-ink-primary"
          >
            <X className="w-4 h-4" strokeWidth={1.5} />
          </button>
        </div>

        {/* Workspace */}
        <div className="px-3 pt-3 pb-1">
          <span className="label-caps">工作区</span>
        </div>
        <nav className="px-1.5 space-y-px">
          {NAV.map((item) => {
            const active =
              pathname === item.href || pathname.startsWith(`${item.href}/`);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={onMobileClose}
                className={cn(
                  "flex items-center gap-2.5 px-2.5 py-1.5 rounded-none text-[12.5px] border-l-2 border-transparent transition-colors",
                  active
                    ? "bg-accent/[0.06] text-ink-primary border-l-accent"
                    : "text-ink-secondary hover:bg-elevated hover:text-ink-primary",
                )}
              >
                <Icon className="w-3.5 h-3.5" strokeWidth={1.5} />
                <span className="flex-1">{item.label}</span>
                {item.href === "/signals" && (passed > 0 || blocked > 0) && (
                  <span className="flex items-center gap-1">
                    {passed > 0 && (
                      <span className="mono text-[9.5px] px-1 h-3.5 inline-flex items-center bg-up/15 text-up">
                        {passed}
                      </span>
                    )}
                    {blocked > 0 && (
                      <span className="mono text-[9.5px] px-1 h-3.5 inline-flex items-center bg-down/15 text-down">
                        {blocked}
                      </span>
                    )}
                  </span>
                )}
              </Link>
            );
          })}
        </nav>

        {/* Status rail */}
        <div className="flex-1" />
        <div className="border-t border-line-subtle px-3 py-2 space-y-1">
          <StatusRow label="DATA" tone="g" />
          <StatusRow label="BROKER" tone="g" />
          <StatusRow label="FEISHU" tone="g" />
          <StatusRow label="CRON" tone="g" />
        </div>

        {/* Account selector */}
        <div className="border-t border-line-subtle px-3 py-2 flex items-center gap-2.5">
          <div className="w-6 h-6 bg-elevated border border-line flex items-center justify-center mono text-[10px]">
            P
          </div>
          <div className="flex-1 min-w-0 leading-tight">
            <div className="text-[11.5px] font-medium">PAPER · single user</div>
            <div className="mono text-[10px] text-ink-tertiary">paper local</div>
          </div>
          <ChevronsUpDown className="w-3.5 h-3.5 text-ink-tertiary" strokeWidth={1.5} />
        </div>
      </aside>
    </>
  );
}

function StatusRow({ label, tone }: { label: string; tone: "g" | "a" | "r" }) {
  return (
    <div className="flex items-center justify-between text-[10.5px] mono">
      <span className="text-ink-tertiary">{label}</span>
      <div className="flex items-center gap-1.5">
        <span
          className={cn(
            "status-dot",
            tone === "a" && "amber",
            tone === "r" && "red",
          )}
          style={{ width: 6, height: 6 }}
        />
        <span className="text-ink-secondary">ok</span>
      </div>
    </div>
  );
}
