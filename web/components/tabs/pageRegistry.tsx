"use client";

import dynamic from "next/dynamic";
import {
  LayoutDashboard,
  TrendingUp,
  Activity,
  Radio,
  Shield,
  Settings as SettingsIcon,
  Microscope,
  History,
  Briefcase,
  MessageSquare,
  Wand2,
  Waves,
  type LucideIcon,
} from "lucide-react";

/**
 * 应用内 tab 注册表 — 列出每个页面的 href / 中文标题 / 图标 / 是否 pinned。
 *
 * 通过 `next/dynamic` 懒加载，第一次打开 tab 时才下载该页面 chunk。
 * 一旦加载，组件在 :class:`TabsHost` 中持续 mount，靠 ``display:none`` 切换可见性
 * —— 这是「关闭/打开 tab 不重置页面」的关键。
 */

type PageComponent = React.ComponentType<Record<string, never>>;

interface PageMeta {
  href: string;
  title: string;
  icon: LucideIcon;
  pinned?: boolean;
  Component: PageComponent;
}

const PageLoading = () => (
  <div className="flex items-center justify-center h-32 text-ink-tertiary mono text-[12px]">
    加载中…
  </div>
);

const lazy = (loader: () => Promise<{ default: PageComponent }>): PageComponent =>
  dynamic(loader, { ssr: false, loading: PageLoading }) as PageComponent;

export const PAGE_REGISTRY: Record<string, PageMeta> = {
  "/dashboard": {
    href: "/dashboard",
    title: "控制台",
    icon: LayoutDashboard,
    pinned: true,
    Component: lazy(() => import("@/components/pages/DashboardPage")),
  },
  "/market": {
    href: "/market",
    title: "行情",
    icon: TrendingUp,
    Component: lazy(() => import("@/components/pages/MarketPage")),
  },
  "/sectors": {
    href: "/sectors",
    title: "板块资金",
    icon: Waves,
    Component: lazy(() => import("@/components/pages/SectorFlowPage")),
  },
  "/research": {
    href: "/research",
    title: "研究",
    icon: Microscope,
    Component: lazy(() => import("@/components/pages/ResearchPage")),
  },
  "/strategies": {
    href: "/strategies",
    title: "交易策略",
    icon: Wand2,
    Component: lazy(() => import("@/components/pages/StrategiesPage")),
  },
  "/chat": {
    href: "/chat",
    title: "AI 问股",
    icon: MessageSquare,
    Component: lazy(() => import("@/components/pages/ChatPage")),
  },
  "/backtest": {
    href: "/backtest",
    title: "策略评测",
    icon: Activity,
    Component: lazy(() => import("@/components/pages/BacktestPage")),
  },
  "/signals": {
    href: "/signals",
    title: "信号",
    icon: Radio,
    Component: lazy(() => import("@/components/pages/SignalsPage")),
  },
  // /market-brief 已并入 /market 的『市场速览』tab（参见 MarketPage）；
  // 老 URL 通过 app/market-brief/page.tsx 重定向到 /market?tab=brief
  "/replay": {
    href: "/replay",
    title: "实盘演练",
    icon: History,
    Component: lazy(() => import("@/components/pages/ReplayPage")),
  },
  "/accounts": {
    href: "/accounts",
    title: "账户管理",
    icon: Briefcase,
    Component: lazy(() => import("@/components/pages/AccountsPage")),
  },
  // "/account" 已移除：被多账户视图 "/accounts" 取代（Sprint 11）。
  // 路由 page.tsx 仍存在以兼容历史链接，但不会出现在 sidebar / 不会作为 tab 打开。
  "/risk": {
    href: "/risk",
    title: "风控",
    icon: Shield,
    Component: lazy(() => import("@/components/pages/RiskPage")),
  },
  "/settings": {
    href: "/settings",
    title: "设置",
    icon: SettingsIcon,
    Component: lazy(() => import("@/components/pages/SettingsPage")),
  },
};

export function getPageMeta(href: string): PageMeta | undefined {
  return PAGE_REGISTRY[href];
}

export type { PageMeta };
