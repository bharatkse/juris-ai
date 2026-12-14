# Juris·AI brand

Source of truth for the Juris·AI logo, wordmark and app icons. The web client
implements this spec in `clients/web/src/components/brand/` (`logo-mark.tsx`,
`logo.tsx`) with colors from `clients/web/src/config/theme.ts`
(`BRAND_COLORS`, `--brand-*` tokens). Only two themes exist: light (pure white
background) and dark.

## Files

| File | What it is |
|---|---|
| `logo-mark.svg` | 64×64 mark, full variant, light theme |
| `logo-mark-dark.svg` | 64×64 mark, full variant, dark theme (the root README's logo on dark backgrounds) |
| `icon-static.svg` | 32×32 simplified icon, light theme |
| `favicon.svg` | 32×32 icon that swaps colors on `prefers-color-scheme` (served as `clients/web/src/app/icon.svg`) |
| `favicon.ico` | 16, 32 and 48 px, rendered from `favicon.svg` (light) (served from `clients/web/src/app/`) |
| `apple-touch-icon.png` | 180×180 (served as `clients/web/src/app/apple-icon.png`) |
| `icon-192.png`, `icon-512.png` | PWA / store icons |

## Colors

| Name | Hex | Use |
|---|---|---|
| Ink | `#151826` | Mark tile (light), wordmark text (light) |
| Brass | `#D4A24C` | Mark strokes (light), mark tile (dark), "·AI" (dark) |
| Brass-text | `#B07D25` | Brass for large text on white (3.6:1, AA large only) |
| Wordmark accent | `#976B20` | "·AI" on light backgrounds: 4.73:1 on white, 4.53:1 on `#F9FAFB`, so AA at every lockup size |
| Dark text | `#F4F4F6` | Wordmark "Juris" in dark theme |

## Wordmark

`Juris·AI` in Space Grotesk 700, letter-spacing -0.03em (-0.02em at 24 px and
below). "Juris" takes the text color, "·AI" the accent (wordmark accent on
light, brass on dark).

## Mark

64×64 viewBox, `rx=15` tile, scales drawn as an agent graph:

- pillar 32,18→32,47; base 23,47→41,47; beam 15,23→49,23 (stroke-width 3.5,
  round caps)
- hangers 15,23→15,31 and 49,23→49,31 (stroke-width 2.5)
- pans: circles cx 15 / 49, cy 36, r 5.5, outline stroke 3
- orchestrator node: circle 32,14, r 4.5, filled

| Part | Light | Dark |
|---|---|---|
| Tile | `#151826` | `#D4A24C` |
| Strokes (pillar, base, beam, hangers) | `#D4A24C` | `#151826` |
| Pans and top node | `#FFFFFF` | `#151826` |

### Compact variant (32 px and below: sidebar, header)

Stroke-width 4, no hangers, pans become filled circles r 6 at cy 35, top node
r 5.

## Lockup sizes

| Size | Mark | Text | Gap |
|---|---|---|---|
| `sm` | 24 px | 18 px | 8 px |
| `md` | 32 px | 24 px | 10 px |
| `lg` | 88 px | 64 px | 20 px |
