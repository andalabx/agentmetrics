/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        bg:       "var(--bg)",
        surface:  "var(--surface)",
        surface2: "var(--surface-2)",

        accent:        "var(--accent)",
        "accent-dim":  "var(--accent-dim)",
        "accent-txt":  "var(--accent-txt)",
        "accent-bg":   "var(--accent-bg)",

        live: "var(--live)",

        t1: "var(--text-1)",
        t2: "var(--text-2)",
        t3: "var(--text-3)",

        cost:    "var(--warn)",   // amber — warnings only
        savings: "var(--accent)",   // improvements use the accent; green is not part of the palette
        danger:  "var(--danger)",   // red — errors, failures
      },

      borderColor: {
        DEFAULT: "var(--border)",
        muted:   "var(--border-muted)",
        strong:  "var(--border-strong)",
        focus:   "var(--border-focus)",
      },

      boxShadow: {
        card: "var(--shadow)",
      },

      fontFamily: {
        sans:    ["Inter", "system-ui", "sans-serif"],
        display: ["Inter", "system-ui", "sans-serif"],
        mono:    ["Geist Mono", "ui-monospace", "Cascadia Code", "monospace"],
      },

      // Tighter scale than Tailwind's default: cards are 10px, controls 6-8px.
      borderRadius: {
        sm: "4px",
        md: "6px",
        lg: "8px",
        xl: "10px",
        "2xl": "10px",
        "3xl": "12px",
        card:  "10px",
        card2: "12px",
      },
    },
  },
  plugins: [],
};
