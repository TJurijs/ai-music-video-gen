import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        surface: {
          DEFAULT: "#101113",
          1: "#181a1d",
          2: "#202226",
          3: "#2a2d32",
        },
        accent: {
          DEFAULT: "#ffbd5b",
          hover: "#ffcd83",
          muted: "#ffbd5b33",
        },
        violet: { 100: "#ffeed7", 200: "#ffdfa7", 300: "#ffca7b", 400: "#ffbd5b", 500: "#efa845", 600: "#af7227", 700: "#80541f", 800: "#614322", 900: "#442f1c" },
        zinc: { 400: "#adb2bc", 500: "#959ca7", 600: "#858c98" },
        success: "#22c55e",
        warning: "#f59e0b",
        error: "#ef4444",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
