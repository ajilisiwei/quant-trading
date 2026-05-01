import type { ReactNode } from "react";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar />
      <main className="flex-1 overflow-y-auto bg-base">
        <TopBar />
        {/*
          自适应宽度：
          - <= 1920：填满，左对齐（宽屏不浪费像素）
          - >  1920：max-w-[1920px] 居中（4K/超宽屏避免行长过宽影响阅读）
          内边距随屏幕递进：5/6/8/10
        */}
        <div className="px-5 sm:px-6 xl:px-8 2xl:px-10 py-5 max-w-[1920px] mx-auto">
          {children}
        </div>
      </main>
    </div>
  );
}
