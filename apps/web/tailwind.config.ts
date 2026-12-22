import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: ["class"],
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        navy: {
          950: "#060B18",
          900: "#0C1426",
          850: "#101A30",
          800: "#111C34",
          700: "#1A2847",
          600: "#24365C",
        },
        brand: {
          blue: "#3B82F6",
          electric: "#2563EB",
          glow: "#60A5FA",
          emerald: "#10B981",
          emeraldLight: "#34D399",
        },
        border: "#1D2C4D",
        background: "#060B18",
        foreground: "#F1F5F9",
        card: {
          DEFAULT: "#111C34",
          foreground: "#F1F5F9",
        },
        muted: {
          DEFAULT: "#17233D",
          foreground: "#94A3B8",
        },
        primary: {
          DEFAULT: "#3B82F6",
          foreground: "#FFFFFF",
        },
        secondary: {
          DEFAULT: "#1A2847",
          foreground: "#E2E8F0",
        },
        success: {
          DEFAULT: "#10B981",
          foreground: "#042F2E",
        },
        warning: {
          DEFAULT: "#F59E0B",
          foreground: "#1E1B0B",
        },
        destructive: {
          DEFAULT: "#F43F5E",
          foreground: "#FFFFFF",
        },
      },
      fontFamily: {
        sans: [
          "Inter",
          "Segoe UI",
          "Nirmala UI",
          "Noto Sans Devanagari",
          "Noto Sans Tamil",
          "system-ui",
          "-apple-system",
          "sans-serif",
        ],
      },
      boxShadow: {
        glowBlue: "0 0 0 1px rgba(59,130,246,0.35), 0 8px 30px rgba(37,99,235,0.18)",
        glowEmerald: "0 0 0 1px rgba(16,185,129,0.35), 0 8px 30px rgba(16,185,129,0.16)",
      },
    },
  },
  plugins: [],
};

export default config;
