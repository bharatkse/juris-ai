import type { Config } from "tailwindcss";

import tokens from "./docs/design/tokens.json";

const hsl = (token: string) => `hsl(var(--${token}) / <alpha-value>)`;

type TypeToken = {
  $value: { fontSize: string; lineHeight: string; letterSpacing: string };
};

// `text-<token>` sets size and line height (and letter spacing when the token
// has one). Weight and family stay separate utilities so children keep
// inheriting them.
const fontSize = Object.fromEntries(
  Object.entries(tokens.type as Record<string, TypeToken>).map(
    ([name, { $value }]) => [
      name,
      [
        $value.fontSize,
        $value.letterSpacing === "0em"
          ? { lineHeight: $value.lineHeight }
          : {
              lineHeight: $value.lineHeight,
              letterSpacing: $value.letterSpacing,
            },
      ],
    ],
  ),
) as NonNullable<Config["theme"]>["fontSize"];

const config: Config = {
  darkMode: "class",
  content: [
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    // Replaces Tailwind's scale: only the token sizes exist.
    fontSize,
    extend: {
      colors: {
        background: hsl("background"),
        foreground: hsl("foreground"),
        surface: {
          DEFAULT: hsl("surface"),
          elevated: hsl("surface-elevated"),
        },
        hover: hsl("hover"),
        border: hsl("border"),
        muted: {
          DEFAULT: hsl("muted"),
          foreground: hsl("muted-foreground"),
        },
        primary: {
          DEFAULT: hsl("primary"),
          foreground: hsl("primary-foreground"),
        },
        accent: {
          DEFAULT: hsl("accent"),
          foreground: hsl("accent-foreground"),
        },
        ring: hsl("ring"),
        success: {
          DEFAULT: hsl("success"),
          foreground: hsl("success-foreground"),
        },
        warning: {
          DEFAULT: hsl("warning"),
          foreground: hsl("warning-foreground"),
        },
        danger: {
          DEFAULT: hsl("danger"),
          foreground: hsl("danger-foreground"),
        },
        info: {
          DEFAULT: hsl("info"),
          foreground: hsl("info-foreground"),
        },
        chat: {
          user: hsl("chat-user"),
          "user-foreground": hsl("chat-user-foreground"),
          assistant: hsl("chat-assistant"),
          "assistant-foreground": hsl("chat-assistant-foreground"),
        },
        code: {
          DEFAULT: hsl("code"),
          foreground: hsl("code-foreground"),
        },
        citation: {
          DEFAULT: hsl("citation"),
          foreground: hsl("citation-foreground"),
        },
        sidebar: {
          DEFAULT: hsl("sidebar"),
          foreground: hsl("sidebar-foreground"),
          muted: hsl("sidebar-muted"),
          border: hsl("sidebar-border"),
          active: hsl("sidebar-active"),
        },
        selection: hsl("selection"),
        skeleton: hsl("skeleton"),
        brand: {
          ink: hsl("brand-ink"),
          brass: hsl("brand-brass"),
          brassText: hsl("brand-brass-text"),
          tile: hsl("brand-tile"),
          stroke: hsl("brand-stroke"),
          node: hsl("brand-node"),
          wordmark: hsl("brand-wordmark"),
          "wordmark-accent": hsl("brand-wordmark-accent"),
        },
      },
      fontFamily: {
        sans: [
          "var(--font-sans)",
          "Inter",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          '"Segoe UI"',
          "sans-serif",
        ],
        display: [
          "var(--font-display)",
          '"Space Grotesk"',
          "ui-sans-serif",
          "system-ui",
          "sans-serif",
        ],
        serif: [
          "var(--font-serif)",
          '"Source Serif 4"',
          "Georgia",
          "Cambria",
          "serif",
        ],
      },
      borderRadius: {
        sm: "var(--radius-sm)",
        md: "var(--radius-md)",
        lg: "var(--radius-lg)",
        xl: "var(--radius-xl)",
      },
      width: {
        sidebar: "16.25rem",
        "sidebar-rail": "3.5rem",
      },
      size: {
        "nav-icon": "1.125rem",
      },
      maxWidth: {
        chat: "var(--chat-column)",
      },
      transitionDuration: {
        fast: "150ms",
      },
      keyframes: {
        "fade-in": {
          from: { opacity: "0", transform: "translateY(6px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        shimmer: {
          "0%": { backgroundPosition: "200% 0" },
          "100%": { backgroundPosition: "-200% 0" },
        },
      },
      animation: {
        "fade-in": "fade-in 420ms ease-out both",
        shimmer: "shimmer 1.8s linear infinite",
      },
    },
  },
  plugins: [],
};

export default config;
