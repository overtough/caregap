# Design research pass

This pass was run against the existing CareGap Radar direction in `DESIGN.md`, with `impeccable` and `unslop` as the governing constraints. Sources were used for transferable structure and interaction patterns, never for copying a palette or an entire layout.

## Sources inspected

- **Canva — Healthcare Pitch Deck templates** (`https://www.canva.com/templates/?query=healthcare%20pitch%20deck`) and **Startup Pitch Deck templates** (`https://www.canva.com/templates/?query=startup%20pitch%20deck`). Examples surfaced in the public catalogue include *White and Blue Modern Healthcare Pitch Deck Presentation*.
- **21st.dev — Community UI Components** (`https://21st.dev/community/components`), including listed dashboards such as *Fernly*, *Kestrel — Marketing Analytics Dashboard*, *Troy Lorents Analytics Dashboard*, *Halden — CRM Dashboard*, *Ingot UI KPI Card*, *Money River — Sankey Money Flow Chart*, *Animated Bento Features*, and *Liquid Glass Expandable Sidebar*.
- **React Bits** (`https://www.reactbits.dev/`, `count-up`, `spotlight-card`), including Count Up, Spotlight Card, and the wider animated-text/card component family.
- **Mobbin** (`https://mobbin.com/`). The public catalogue is login-gated for individual screens; this pass used its public product framing and familiar search-first / inspector patterns rather than private screenshots.
- Existing project direction: `DESIGN.md`, `PRODUCT.md`, `.impeccable/design.json`, and the previous unslop audit.

## What was adopted

### Pitch deck

- A clear cover with product thesis and one strong figure.
- Big metric cards instead of text-heavy validation sections.
- A single data-rich validation visual: the 20-bin predicted-risk histogram with current tier thresholds.
- Readable cropped product evidence on the clinician-path slides rather than tiny full-page captures.
- Consistent footer and section rhythm.

Kept deliberately different from generic Canva healthcare decks: warm paper / ink / deep sage system, editorial serif, and no stock clinical photography or blue-gradient medical template skin.

### Dashboard

- **Command palette (`⌘K`)** — quick patient, view, and action navigation; search-first workflow with keyboard support.
- **Risk distribution histogram** — actual predicted probabilities across all 742 current patients, split by tier thresholds instead of only a single summary bar.
- **Restrained CountUp + ring draw** on patient change — motion communicates a state change and respects `prefers-reduced-motion`.
- **Modular cohort cards** with a clear hierarchy: KPI strip → tier/gap summaries → distribution → priority queue.

## What was rejected

- Liquid glass, glassmorphism, glowing cards, spotlight-pointer effects, orange/purple gradients, and liquid navigation from 21st.dev exploration: incompatible with the healthcare trust direction and unslop bans.
- Spotlight/tilt/click-spark effects from React Bits: decorative, not stateful; kept the quieter CountUp-style feedback only.
- Generic Canva medical blue-and-white template skin: kept the existing warm neutral + sage identity and used only structural discipline.
- No external component dependency was added; all interactions are implemented in the existing vanilla JS/SVG stack.
