import type { ReactNode } from "react";

/**
 * 子 tab 面板包装器 —— 与 :class:`TabsHost` 同样的"持续挂载，靠 ``hidden``
 * 切换显隐"模式，但作用在页面内部的 sub-tab 上（如「研究」里的评分扫描 /
 * 单股研究 / 策略手册 / IC 监控）。
 *
 * 用法：
 *   <TabPanel active={tab === "scan"}><ScanTab /></TabPanel>
 *   <TabPanel active={tab === "stock"}><StockTab /></TabPanel>
 *
 * 对比传统 ``{tab === "scan" && <ScanTab />}``：后者切走时整棵子树会卸载，
 * 用户的 form 输入 / 滚动位置 / 局部 useState 全部丢失。这里靠 CSS 隐藏，
 * 子组件持续 mount，状态完全保留。
 */
export function TabPanel({
  active,
  children,
}: {
  active: boolean;
  children: ReactNode;
}) {
  return (
    <div
      hidden={!active}
      aria-hidden={!active}
      inert={!active}
      className={active ? "block" : "hidden"}
    >
      {children}
    </div>
  );
}
