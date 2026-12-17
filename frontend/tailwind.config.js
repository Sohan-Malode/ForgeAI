/**
 * Tokens follow the taste skill's "true-black-flat" style: one cool near-black ground,
 * elevation by lightness steps (no card borders/shadows), 1px rules between shell parts.
 * Colour lives in the logo; the single data hue (ember) is only used on data marks.
 */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ground: "#0c0d0f",
        surface: "#131519",
        raised: "#1b1e23",
        rule: "#1c1f25",
        ink: "#f2f2f2",
        soft: "#b4b8c0",
        mute: "#8b93a3",
        accent: "#ff7a1a",
        ok: "#34c58a",
        warn: "#f0b43c",
        bad: "#f0626a",
      },
      fontFamily: {
        sans: ['"Segoe UI Variable Text"', '"Segoe UI"', "system-ui", "sans-serif"],
        display: ['"Segoe UI Variable Display"', '"Segoe UI Variable Text"', '"Segoe UI"', "system-ui", "sans-serif"],
        mono: ['"Cascadia Code"', "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
