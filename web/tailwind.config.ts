import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        // 与 docs/web/design-system.md 严格对齐
        base: "#08090A",
        surface: "#0E0F11",
        elevated: "#16181C",
        line: {
          DEFAULT: "#26292F",
          subtle: "#1A1D21",
          strong: "#3A3F47",
        },
        ink: {
          primary: "#ECEDEE",
          secondary: "#9CA3AF",
          tertiary: "#6B7280",
          muted: "#4B5563",
        },
        // 主题色：sky 浅蓝 —— 不与"涨/跌"红绿冲突，干净冷静
        accent: {
          DEFAULT: "#0EA5E9",
          hover: "#38BDF8",
        },
        // A 股惯例：红涨绿跌（与美股相反）
        up: "#EF4444",   // 涨 = 红
        down: "#22C55E", // 跌 = 绿
        warn: "#F59E0B",
        // 配置完成态（已注册/已配置/已启用）—— 与 up（市场涨红）解耦，
        // 避免红色既表示"涨"又表示"成功配置"造成视觉混淆
        ok: "#10B981",
        // 错误 / 危险操作 —— 与 down（A 股跌绿）解耦；红色保持"错误/告警"语义
        danger: "#EF4444",
      },
      fontFamily: {
        sans: ["Geist", "Inter", "system-ui", "sans-serif"],
        mono: [
          "Geist Mono",
          "JetBrains Mono",
          "SF Mono",
          "ui-monospace",
          "monospace",
        ],
      },
      letterSpacing: {
        tight2: "-0.02em",
        wide2: "0.06em",
      },
    },
  },
  plugins: [],
};

export default config;
