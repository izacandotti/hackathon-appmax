---
name: "Raio-X 360 — Editorial Commercial Intelligence"
description: "Calm, minimalist, editorial design system for Appmax's Raio-X 360 Streamlit web app, using warm cream surfaces, solid pastel squad cards, and high-contrast ink typography."
---

## Overview

Raio-X 360 is an internal commercial intelligence tool for **Appmax**, designed to be implemented natively in **Streamlit (Python)**. The aesthetic is calm, minimalist, and editorial: generous whitespace, low density per screen, and visual hierarchy driven by large regular-weight display headings and flat pastel color blocks rather than borders, drop shadows, or metric-card clutter.

- **Audience:** Appmax commercial analysts, SDRs, and BDRs evaluating Brazilian e-commerce stores.
- **Layout Constraint:** Every pattern maps directly to Streamlit primitives (sidebar, columns, tabs/pills, card grids, data tables, file uploader, text inputs, buttons, progress bars). No complex animations, drag-and-drop reordering, or floating menus.

## Colors

Warm cream ground (`#F6F2EB`) and crisp off-white surfaces (`#FFFDF9`) anchor the canvas, contrasted by a floating obsidian sidebar (`#141216`) with a lilac active indicator (`#A98BF0`). Squad assignments use flat, borderless pastel fills so analysts can scan commercial routing at a glance. Risk is always communicated with **both** a colored status dot and explicit text.

```yaml
colors:
  cream-ground: "#F6F2EB"
  surface: "#FFFDF9"
  on-surface: "#141216"
  surface-muted: "#ECE5DA"
  on-surface-muted: "#141216"
  border-subtle: "#F0EAE0"
  ink-primary: "#141216"
  ink-secondary: "#3B3640"
  ink-muted: "#6E6873"
  ink-subtle: "#8D8792"
  primary: "#141216"
  on-primary: "#F6F2EB"
  sidebar: "#141216"
  on-sidebar: "#FFFDF9"
  sidebar-active: "#26222B"
  on-sidebar-active: "#FFFDF9"
  lilac-accent: "#A98BF0"
  lilac-tint: "#F3EEFD"
  squad-enterprise: "#D8CCF6"
  on-squad-enterprise: "#141216"
  squad-growth: "#F4C9DF"
  on-squad-growth: "#141216"
  squad-digital: "#F4DE9C"
  on-squad-digital: "#141216"
  squad-longtail: "#C6D9F2"
  on-squad-longtail: "#141216"
  squad-unanalyzable: "#ECE5DA"
  on-squad-unanalyzable: "#141216"
  risk-low: "#3E9B67"
  risk-review: "#D08A1E"
  risk-blocked: "#C8402F"
  risk-unknown: "#CFC6B8"
```

## Typography

Headings use **DM Sans** in regular weight (`400`) at large scale (`52px`) with slightly negative letter spacing for a calm editorial voice. Functional UI copy, tables, badges, and dense metadata use **Inter** with `tabular-nums` for scores, queue ranks, and counts.

```yaml
typography:
  display-lg:
    fontFamily: "DM Sans"
    fontSize: 52px
    fontWeight: 400
    lineHeight: 58px
    letterSpacing: -1.5px
  display-lg-mobile:
    fontFamily: "DM Sans"
    fontSize: 32px
    fontWeight: 400
    lineHeight: 38px
    letterSpacing: -0.75px
  headline-lg:
    fontFamily: "DM Sans"
    fontSize: 32px
    fontWeight: 400
    lineHeight: 38px
    letterSpacing: -0.75px
  headline-md:
    fontFamily: "DM Sans"
    fontSize: 26px
    fontWeight: 400
    lineHeight: 32px
    letterSpacing: -0.5px
  headline-sm:
    fontFamily: "DM Sans"
    fontSize: 20px
    fontWeight: 500
    lineHeight: 26px
    letterSpacing: -0.25px
  title-md:
    fontFamily: "Inter"
    fontSize: 16px
    fontWeight: 500
    lineHeight: 22px
    letterSpacing: -0.1px
  body-md:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 21px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Inter"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 19px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Inter"
    fontSize: 14px
    fontWeight: 500
    lineHeight: 20px
    letterSpacing: 0px
  label-md:
    fontFamily: "Inter"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  label-sm:
    fontFamily: "Inter"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

Desktop-first (`1440px`) layout with a fixed `220px` floating black sidebar on the left (`24px` outer margin and `24px` separation from the main content area). Main views use a `16px`–`24px` grid rhythm. When the right-hand control column is active (Cards view), it sits at `340px` width; in Table view it collapses so the data table expands to full width.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 40px
  page-margin: 24px
```

## Elevation & Depth

Zero drop shadows. Hierarchy relies entirely on flat tonal contrast (`#F6F2EB` ground → `#FFFDF9` panels or pastel squad blocks → `#ECE5DA` muted tracks) and `1px` hairline dividers (`#F0EAE0`) inside data tables and summary lists.

## Shapes

Soft, generous corner radii soften the editorial typography: `28px` on the floating sidebar, `26px` on squad cards and white side panels, and `9999px` (pill) on search fields, filters, toggles, action buttons, and status badges.

```yaml
rounded:
  sm: 8px
  DEFAULT: 16px
  md: 20px
  lg: 26px
  xl: 28px
  full: 9999px
```

## Motion & Micro-interaction

Transitions are instant and restrained to match Streamlit's rerun model. Only opacity and background-color transitions (`150ms ease-out`) are used on hover states for buttons, filter pills, and queue rows.

```yaml
motion:
  state-change:
    duration: 150ms
    delay: 0ms
    timingFunction: ease-out
```

## Voice & Content Strategy

- **Language:** Brazilian Portuguese (`pt-BR`), direct and operational.
- **Tone:** Calm, factual, and transparent about data coverage and limitations (e.g., `Fato`, `Hipótese`, `Reputação desconhecida`).
- **Numbers:** Always use `tabular-nums`. Include explicit units or context (`84 potencial`, `#1 na fila`, `Risco 12 · baixo`).
- **Disclaimer:** Every screen includes `Dados fictícios, apenas para referência visual.` in the footer.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Chip** → `@components/chip.html` — `chip-action`, `chip-input`, `chip-with-icon`
- **List** → `@components/list.html` — `list-single`, `list-two-line`, `list-leading-icon`, `list-trailing-action`, `list-interactive`, `list-interactive-2`
- **Table** → `@components/table.html` — `table-standard`, `table-interactive`, `table-selectable`
