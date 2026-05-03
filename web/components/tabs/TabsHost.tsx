"use client";

import { useTabs } from "@/components/tabs/TabsContext";
import { getPageMeta } from "@/components/tabs/pageRegistry";

/**
 * 同时挂载已打开的所有 tab 的页面组件，靠 ``display:none`` 切换显隐。
 *
 * 这是「关闭 / 切换 tab 不重置页面」的关键：
 * - 一旦 tab 打开，对应组件持续 mount —— 用户的 useState / useQuery 缓存 / 滚动位置全部保留
 * - 切到另一个 tab 不卸载当前页面，仅 ``hidden=true`` 隐藏
 * - inert + aria-hidden 让屏幕阅读器和键盘 tab 不会进入隐藏页面
 */
export function TabsHost() {
  const { tabs, activeTabId } = useTabs();

  if (tabs.length === 0) return null;

  return (
    <>
      {tabs.map((tab) => {
        const meta = getPageMeta(tab.href);
        if (!meta) return null;
        const Component = meta.Component;
        const isActive = tab.id === activeTabId;
        return (
          <div
            key={tab.id}
            hidden={!isActive}
            aria-hidden={!isActive}
            inert={!isActive}
            className={isActive ? "block" : "hidden"}
          >
            <Component />
          </div>
        );
      })}
    </>
  );
}
