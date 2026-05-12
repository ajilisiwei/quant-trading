"use client";

import { useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

/**
 * 旧路由兼容：``/market-brief`` 已并入 ``/market`` 的『市场速览』tab。
 * 透传 ``?date=`` 等查询参数到新地址。
 */
export default function MarketBriefRedirect() {
  const router = useRouter();
  const sp = useSearchParams();

  useEffect(() => {
    const params = new URLSearchParams(sp?.toString() ?? "");
    params.set("tab", "brief");
    router.replace(`/market?${params.toString()}`);
  }, [router, sp]);

  return null;
}
