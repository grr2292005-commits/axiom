/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: ["class"],
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#09090b",
        surface: "#0f0f12",
        elevated: "#16161b",
        border: "#22222a",
        muted: "#71717a",
        accent: {
          DEFAULT: "#6366f1",
          soft: "rgba(99, 102, 241, 0.14)",
        },
      },
      fontFamily: {
        sans: ["var(--font-inter)", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};
