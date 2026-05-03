"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";
// TickerTape 暂时隐藏（产品决定 — 让顶部更安静）；保留 import 防止后续重启用
// import { TickerTape } from "@/components/domain/TickerTape";
import { CommandPalette } from "@/components/CommandPalette";
import { TabsProvider } from "@/components/tabs/TabsContext";
import { TabsBar } from "@/components/tabs/TabsBar";
import { TabsHost } from "@/components/tabs/TabsHost";

export function AppShell({ children: _children }: { children: ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);

  // 全局 ⌘K / Ctrl+K 切换命令面板
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // 布局：sidebar | content-column（TopBar / TabsBar / main 滚动区）。
  // 应用内 tab 系统：Next.js 路由的页面组件返回 null（占位），实际内容
  // 由 <TabsHost> 渲染——所有打开过的页面始终挂载（靠 display:none 切换），
  // 让用户来回切 tab 时表单 / 滚动 / 查询缓存全部保留。
  return (
    <TabsProvider>
      <div className="flex h-screen overflow-hidden">
        <Sidebar
          mobileOpen={mobileOpen}
          onMobileClose={() => setMobileOpen(false)}
        />
        <div className="flex-1 flex flex-col min-w-0 bg-base">
          <TopBar
            onMenuClick={() => setMobileOpen(true)}
            onCommandClick={() => setPaletteOpen(true)}
          />
          <TabsBar />
          <main className="flex-1 overflow-y-auto min-w-0">
            <div className="px-4 sm:px-5 md:px-6 xl:px-8 2xl:px-10 py-4 sm:py-5 max-w-[1920px] mx-auto">
              <TabsHost />
            </div>
          </main>
        </div>
        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
        />
      </div>
    </TabsProvider>
  );
}
