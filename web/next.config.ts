import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Docker 部署用 standalone 输出 —— 镜像里只保留 server.js + 必要 node_modules
  output: "standalone",
  // 把 /api/* 转发到 FastAPI 后端，避免 CORS + 简化前端
  async rewrites() {
    // 默认 :3040（与 docker compose / 容器内 EXPOSE 保持一致）
    // 在 web/.env.local 设置 NEXT_PUBLIC_API_BASE=http://localhost:<port> 覆盖
    const apiBase =
      process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:3040";
    return [
      {
        source: "/api/:path*",
        destination: `${apiBase}/api/:path*`,
      },
    ];
  },
  async redirects() {
    return [
      { source: "/", destination: "/dashboard", permanent: false },
    ];
  },
};

export default nextConfig;
