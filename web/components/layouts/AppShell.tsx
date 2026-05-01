import type { ReactNode } from "react";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar />
      <main className="flex-1 overflow-y-auto bg-base">
        <TopBar />
        <div className="px-5 py-5 max-w-[1480px]">{children}</div>
      </main>
    </div>
  );
}
