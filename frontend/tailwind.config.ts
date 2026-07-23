import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        ink: {
          950: "#0b0f14",
          900: "#111821",
          800: "#1a2330",
          700: "#243041",
          600: "#334155",
          400: "#94a3b8",
          300: "#cbd5e1",
          100: "#e2e8f0",
        },
        accent: {
          DEFAULT: "#2dd4bf",
          dim: "#14b8a6",
          muted: "#0f766e",
        },
        warn: {
          DEFAULT: "#f59e0b",
        },
      },
      fontFamily: {
        sans: ["var(--font-plex-sans)", "ui-sans-serif", "sans-serif"],
        mono: ["var(--font-plex-mono)", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
