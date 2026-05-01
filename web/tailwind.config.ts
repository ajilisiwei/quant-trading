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
        accent: {
          DEFAULT: "#10B981",
          hover: "#34D399",
        },
        up: "#22C55E",
        down: "#EF4444",
        warn: "#F59E0B",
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
