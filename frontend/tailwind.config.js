/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        display: ["'DM Serif Display'", "Georgia", "serif"],
        mono: ["'JetBrains Mono'", "monospace"],
        sans: ["'DM Sans'", "system-ui", "sans-serif"],
      },
      colors: {
        carbon: {
          950: "#0a0a0a",
          900: "#111111",
          800: "#1a1a1a",
          700: "#222222",
          600: "#2a2a2a",
          500: "#333333",
        },
        volt: {
          400: "#d4f547",
          500: "#c8f026",
          600: "#a8cc10",
        },
        ruby: { 400: "#f87171", 500: "#ef4444" },
        amber: { 400: "#fbbf24", 500: "#f59e0b" },
        emerald: { 400: "#34d399", 500: "#10b981" },
        azure: { 400: "#60a5fa", 500: "#3b82f6" },
      },
      animation: {
        "fade-up": "fadeUp 0.4s ease forwards",
        pulse2: "pulse2 2s ease-in-out infinite",
        "spin-slow": "spin 3s linear infinite",
      },
      keyframes: {
        fadeUp: {
          from: { opacity: 0, transform: "translateY(12px)" },
          to: { opacity: 1, transform: "translateY(0)" },
        },
        pulse2: {
          "0%, 100%": { opacity: 1 },
          "50%": { opacity: 0.4 },
        },
      },
    },
  },
  plugins: [],
};
