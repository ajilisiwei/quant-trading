import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // 把 /api/* 转发到 FastAPI 后端，避免 CORS + 简化前端
  async rewrites() {
    const apiBase =
      process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";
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
