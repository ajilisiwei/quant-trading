import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Docker 部署用 standalone 输出 —— 镜像里只保留 server.js + 必要 node_modules
  output: "standalone",
  // 把 /api/* 转发到 FastAPI 后端，避免 CORS + 简化前端
  async rewrites() {
    // 默认 :8765（独特端口，避免与系统其它 uvicorn / docker 服务冲突）
    // 在 web/.env.local 设置 NEXT_PUBLIC_API_BASE=http://localhost:<port> 覆盖
    const apiBase =
      process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8765";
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
