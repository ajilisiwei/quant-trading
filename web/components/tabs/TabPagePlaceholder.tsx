/**
 * 路由占位组件 —— 每个 ``app/<route>/page.tsx`` 默认导出此组件。
 *
 * 真正的页面内容由 :class:`TabsHost` 根据 :data:`PAGE_REGISTRY`
 * 渲染并通过 ``display:none`` 持久挂载。这里返回 ``null`` 是为了：
 *   1. 让 Next.js App Router 接住每条 URL；
 *   2. 让 TabsContext 的 pathname 监听把对应 tab 加入列表 / 激活。
 */
export default function TabPagePlaceholder() {
  return null;
}
