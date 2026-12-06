---
version: alpha
name: StackPilot Precision Control Plane
description: Architectural light/dark infrastructure control plane design system for managing self-hosted servers, Docker Compose stacks, and application lifecycles.
---

# StackPilot Design System

## Overview

StackPilot is a calm, high-density infrastructure control plane built for self-hosted engineers managing Linux servers, Docker Compose stacks, containers, backups, and application catalogs. Its aesthetic is **Precision Control Plane**: engineered clarity over ornament, architectural tonal separation over heavy shadows, and instant semantic legibility for operational telemetry.

The interface separates two intentional visual layers:
1. **Control Plane (Style A · Linear × OrbStack Precision)**: Obsidian Ink (`#080A0F` dark) and Mineral Alabaster (`#F6F7FA` light), hairline-joined telemetry decks with live SVG area sparklines, restrained Electric Cobalt primary actions (`#2563EB` / `#3B82F6`), neutral machined squircles hosting official full-color app brand icons, and optical `1.65px` Lucide icons.
2. **Standalone App Launchpad (`/portal`, Style B · CasaOS × VisionOS Desktop)**: Full-bleed frosted glass self-hosted app launcher with Spotlight search, live host status capsule, and one-click Web UI access cleanly decoupled from operator administration.

## Colors

The palette separates brand/interactive focus from runtime health semantics and replaces harsh monochrome black/white CTA bricks with machined Electric Cobalt.

- **Electric Cobalt (`primary` & `accent`):** Machined cobalt (`#2563EB` light / `#3B82F6` dark) with crisp white foreground (`#FFFFFF`) for the single primary CTA per screen, and subtle cobalt-tinted hairline buttons (`.btn-accent-soft`) for secondary/row launches.
- **Operational Emerald (`success`):** Genuine emerald green (`#059669` light / `#10B981` dark) paired with high-contrast text tones (`#047857` / `#34D399`) exclusively for active, running, and verified states — never for unused/unmounted resources.
- **Signal Amber (`warning`):** Warm amber (`#D97706` light / `#F59E0B` dark) for attention-needed states and partial runs.
- **Alert Rose (`danger`):** Crisp rose-crimson (`#E11D48` light / `#F43F5E` dark) for destructive confirmations and failed probes.
- **Obsidian Ink & Mineral Alabaster (`light` & `dark`):** `#F6F7FA` canvas + `#FFFFFF` surfaces + `#FBFBFD` sidebar in light mode; `#080A0F` canvas + `#0F131B` surfaces + `#0B0E14` sidebar with `1px` specular highlights in dark mode.

```yaml
colors:
  brand-cobalt: "#2563EB"
  brand-sky: "#38BDF8"
  light:
    bg: "#F6F7FA"
    surface: "#FFFFFF"
    surface-soft: "#F1F5F9"
    surface-raised: "#FFFFFF"
    sidebar: "#FBFBFD"
    icon-well: "#FFFFFF"
    line: "rgba(15, 23, 42, 0.085)"
    line-strong: "rgba(15, 23, 42, 0.15)"
    text: "#0F172A"
    text-secondary: "#334155"
    muted: "#64748B"
    weak: "#94A3B8"
    primary: "#2563EB"
    primary-strong: "#1D4ED8"
    on-primary: "#FFFFFF"
    accent: "#2563EB"
    accent-strong: "#1D4ED8"
    accent-soft: "rgba(37, 99, 235, 0.085)"
    success: "#059669"
    success-text: "#047857"
    success-soft: "rgba(16, 185, 129, 0.11)"
    warning: "#D97706"
    warning-text: "#B45309"
    warning-soft: "rgba(245, 158, 11, 0.12)"
    danger: "#E11D48"
    danger-text: "#BE123C"
    danger-soft: "rgba(225, 29, 72, 0.085)"
  dark:
    bg: "#080A0F"
    surface: "#0F131B"
    surface-soft: "#141923"
    surface-raised: "#171D29"
    sidebar: "#0B0E14"
    icon-well: "#171D29"
    line: "rgba(255, 255, 255, 0.078)"
    line-strong: "rgba(255, 255, 255, 0.14)"
    text: "#F1F5F9"
    text-secondary: "#CBD5E1"
    muted: "#8492A6"
    weak: "#64748B"
    primary: "#3B82F6"
    primary-strong: "#2563EB"
    on-primary: "#FFFFFF"
    accent: "#3B82F6"
    accent-strong: "#60A5FA"
    accent-soft: "rgba(59, 130, 246, 0.14)"
    success: "#10B981"
    success-text: "#34D399"
    success-soft: "rgba(16, 185, 129, 0.14)"
    warning: "#F59E0B"
    warning-text: "#FBBF24"
    warning-soft: "rgba(245, 158, 11, 0.14)"
    danger: "#F87171"
    danger-text: "#FCA5A5"
    danger-soft: "#301318"
```

## Typography

StackPilot uses zero blocking external webfont requests so intranet deployments render instantaneously. It pairs a crisp native geometric/CJK sans stack with a monospace family exclusively for container names, paths, ports, YAML, and logs. Every numeric KPI, ratio, percentage, and timestamp enforces `font-variant-numeric: tabular-nums`.

- **Page Title:** Tight-tracked semibold headline establishing immediate page orientation.
- **Metric Display:** Crisp `28px` tabular numeral that anchors KPI strips without oversized marketing display text.
- **Body & Navigation:** `13px–14px` regular/medium copy for sustained scanning comfort; sentence-case labels without tracked-out uppercase noise.
- **Technical Mono:** Dedicated monospace treatment for file paths, container identifiers, tags, and port bindings.

```yaml
typography:
  page-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif"
    fontSize: 22px
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: -0.025em
  section-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: -0.015em
  metric-value:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: -0.03em
    fontFeature: "'tnum' 1"
  body-md:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.55
  body-sm:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.5
  label-sm:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 1.35
  code-sm:
    fontFamily: "'JetBrains Mono', 'SFMono-Regular', ui-monospace, Menlo, Consolas, monospace"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 1.5
```

## Layout

StackPilot uses a docked left navigation rail (`236px`) paired with a fluid main workspace (`max-width: 1440px`) and a compact `56px` sticky context topbar hosting breadcrumb context, global target scope selector, and quick theme switch.

Spacing follows a strict `4px` base grid (`8px`, `12px`, `16px`, `20px`, `24px`). Related information is grouped with `1px` hairlines, whitespace, and subtle surface shifts rather than nesting bordered cards inside cards. Below `860px`, the rail collapses into a compact sticky brand header with clean touch-friendly navigation and full-width stacked controls.

```yaml
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 20px
  xxl: 24px
  sidebar-width: 236px
  topbar-height: 56px
  page-max-width: 1440px
```

## Elevation & Depth

Hierarchy is communicated primarily through **Tonal Surfaces + 1px Crisp Hairlines**, not heavy drop shadows.

- **Level 0 (Canvas):** `--bg` hosts top-level grids and page headers.
- **Level 1 (Panel / Card):** `--surface` with `1px solid var(--line)` and subtle hairline shadow (`0 1px 2px`).
- **Level 2 (Interactive / Hover):** Subtle border darkening (`--line-strong`) or delicate cobalt tint without jarring layout shifts.
- **Level 3 (Popovers, Action Menus, Modals, Drawers):** `--surface-raised` with translucent backdrop blur and deliberate depth shadow.
- **Forced Colors Mode:** All containers, active nav indicators, and badges degrade cleanly to system `Border` / `Highlight` / `CanvasText` outlines under `@media (forced-colors: active)`.

## Shapes

StackPilot uses **Engineered Precision Radii**: subtle enough to feel modern and approachable, crisp enough to communicate technical rigor.

```yaml
rounded:
  xs: 6px
  sm: 8px
  md: 12px
  lg: 16px
  full: 9999px
```

## Motion & Micro-interaction

Motion is brisk, intentional, and strictly limited to explicit CSS properties (`background-color`, `border-color`, `color`, `opacity`, `transform`, `box-shadow`). Never use `transition: all`, never animate `scrollbar-color`, and collapse non-essential motion under `@media (prefers-reduced-motion: reduce)`.

```yaml
motion:
  state-change:
    duration: 150ms
    delay: 0ms
    timingFunction: cubic-bezier(0.22, 1, 0.36, 1)
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.22, 1, 0.36, 1)
  surface-exit:
    duration: 140ms
    delay: 0ms
    timingFunction: cubic-bezier(0.4, 0, 1, 1)
```

## Voice & Content Strategy

- **Tone of voice:** Calm, direct, operationally precise. No marketing hyperbole, no exclamation marks in status copy, no redundant banners repeating chrome already visible in the topbar.
- **Terminology:** Consistent Chinese infrastructure vocabulary: `应用实例`, `Compose 项目`, `容器`, `服务器资产`, `目标范围`, `运行中`, `需关注`.
- **Action labels:** Concrete verb-object labels (`安装 Compose 应用`, `关联已有资源`, `项目详情`, `打开日志`); at most one primary filled button per header or card.
- **Data presentation:** Always extract real image versions and exposed ports from container metadata where available; use `tabular-nums` for every figure and `—` only when genuinely absent.

## Components

Core component contracts across both themes:

- **BrandMark:** Bespoke geometric SVG combining three stacked infrastructure planes with an upward pilot chevron inside a rounded cobalt-to-cyan emblem; crisp from `16px` favicon to `48px` auth canvas.
- **StatusBadge:** Semantic pill pairing shape-differentiated leading indicators (solid dot for running/success, hollow dot for info/muted, rotated diamond for warning, rounded square for danger) with explicit text labels (WCAG 1.4.1 compliant).
- **MetricCard:** Clean flat-framed KPI block with subtle icon well, `12px` label, `28px` tabular numeral, and single-line operational note.
- **Navigation Rail:** Harmonized light/dark rail using `[aria-current="page"]` with left accent indicator, elevated surface fill, and ≥3:1 non-text contrast.
- **Theme Switcher:** Compact two-state toggle in the topbar (System default vs opposite override, removing override on revert) paired with a full three-state selector (`跟随系统` / `浅色` / `深色`) in Settings.

```yaml
components:
  button-primary:
    backgroundColor: "{colors.light.primary}"
    textColor: "{colors.light.on-primary}"
    rounded: "{rounded.sm}"
    padding: 8px
  panel:
    backgroundColor: "{colors.light.surface}"
    textColor: "{colors.light.text}"
    rounded: "{rounded.md}"
    padding: 16px
  status-running:
    backgroundColor: "{colors.light.success-soft}"
    textColor: "{colors.light.success-text}"
    rounded: "{rounded.full}"
    padding: 4px
```

## Do's and Don'ts

- **Do** reserve emerald green (`success`) strictly for running, healthy, online, or completed states.
- **Do** pair every color-coded status or current-page state with a non-color indicator (distinct shape, weight, bar, or label).
- **Do** use `color-mix(in oklab, ...)` or `color-mix(in srgb, ...)` for dynamic tints; **don't** use `color-mix(in oklch, ...)` with low-chroma neutrals.
- **Do** use `light-dark()` with `:root { color-scheme: light dark; }` and `prefers-color-scheme` fallbacks so native controls and scrollbars harmonize without FOUC.
- **Don't** nest bordered cards inside bordered cards; use hairlines, whitespace, or subtle tonal shifts to separate inner regions.
- **Don't** stack 4+ equal buttons in a page header; promote one primary CTA and group secondary creation/association actions inside an `ActionMenu`.
- **Don't** place decorative status pills on navigation shortcuts or flood project cards with redundant grey capsule chips.
- **Don't** block initial page paint on external CDN stylesheets (`fonts.googleapis.com`).
