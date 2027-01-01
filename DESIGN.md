# CareGap Radar — Design Direction & System

## Direction

**Product.** A pre-visit risk brief for primary-care clinicians managing chronic disease under time pressure.

**Character.** Calm, exact, quietly editorial.

**World.** A paper chart and ink on a clinic desk in daylight — warm neutral paper, ink primary text, a deep sage accent used only where it means something.

**Moments.** The risk ring and the primary longitudinal trend chart. The trend area is one large evidence-bearing chart with source-linked points; other measurements are a quiet switchable list, not four competing mini charts.

**Signature.** Numbered evidence ticks on every clinical claim; clicking a tick opens the exact source CSV row, timestamp, and record value. The snapshot lock line (`Decision snapshot … data locked at cutoff`) carries the same promise.

## Palette

| Role | Value |
|---|---|
| Page background | `#f7f4ee` |
| Card | `#fdfbf7` |
| Warm surface | `#f5f1e8` |
| Raised | `#efe9df` |
| Primary text | `#1f1b16` |
| Secondary text | `#4e463d` |
| Muted text | `#7b7266` |
| Sidebar / darkest | `#12110f` |
| Sidebar raised | `#262421` |
| Accent | `#1f5c47` |
| Accent soft | `#e2ebe4` |
| High risk | `#b23b38` / soft `#f1dfdc` |
| Medium risk | `#9a640c` / soft `#f2e6cf` |
| Low / positive | `#2f6b50` / soft `#e0ece4` |

Rules: one neutral warm ramp; accents and semantic risk colors are the only chroma. No hue gradients, glows, blurred blobs, glass, noise textures, or colored left-border callouts.

## Type

- Display / brief prose: `"Iowan Old Style", "Palatino Linotype", "Book Antiqua", Palatino, "New York", Georgia, serif` — weights 400–500.
- Interface: `"Avenir Next", "Segoe UI", "Helvetica Neue", Arial, sans-serif`.
- Data / source metadata: `"SFMono-Regular", "SF Mono", Menlo, Consolas, monospace`, tabular figures.
- No uppercase tracked labels. Labels are sentence case at 12–13px; hierarchy comes from size and muted color.

## Spacing & Shape

- 4px rhythm; page padding 32px desktop / 20px mobile; cards 24px; compact panels 16px.
- Sidebar 288px; content capped at 1440px.
- Cards 16px radius; controls 8–10px; evidence chips 5px; nested surfaces step down by padding.

## Components

- **Risk ring** — semantic arc over a hairline track; tier text and threshold explanation beside it.
- **Command palette** — topbar trigger plus `⌘K`; searches patients, views, and actions with keyboard navigation. Overlay uses the same card surface, hairline and type roles.
- **Risk distribution histogram** — 20-bin predicted-probability histogram with current tier threshold lines (12% and 23.5% at this build) and semantic tier colors.
- **30-second brief** — serif clinical prose on calm paper, section labels sentence case, citation chips inline.
- **Driver bars** — single semantic fill (not gradients); positive/negative values with quiet evidence links.
- **Gap cards** — warm surface, hairline border, severity dot in the meta line, no colored side bar.
- **Trend chart** — one large SVG chart (760×300 viewBox); muted mono axes, dashed goal line, accent line, direct evidence points; side list switches charts.
- **Evidence drawer** — fixed slide-over with table, source file/line, timestamp, record ID, value.

## Motion

One easing curve: `cubic-bezier(0.22, 1, 0.36, 1)`. Hover/focus/toggle 120–220ms; drawer 240ms; risk ring draw and CountUp run once on patient change (≈640–720ms) and respect `prefers-reduced-motion`. No looping animation, no hover scale, no page-wide entrance sequences. State is communicated by surface steps and color.

## Accessibility

- Visible focus ring via the accent; keyboard `/` focuses search, Escape closes the evidence drawer, Enter opens a queue row.
- Body text contrast on warm surfaces; muted text reserved for meta and captions.
- Charts have `role="img"` and aria labels; every chart point has a native SVG title and opens the same evidence drawer as citations.
- Evidence chips have accessible names with record title.

## Workflow credit

Design system pass informed by **unslop** by Damir Sokolovsky (CC BY 4.0, https://github.com/heydamir/unslop) and the **impeccable** design skill workflow. See `README.md` for the audit, direction, and pass notes.
