# Design

This page sets the look of Stelle's web UI. The tokens live in `ui/packages/ui/src/tokens.css` and every tool uses them through `ui/packages/ui`.

## Who it's for

Analysts, compliance and fraud investigators, and developers who work with real data for hours at a time. They read numbers more than they read prose, they use the keyboard, and they keep the app open all day.

So the UI is dense and quiet, and numbers line up so you can compare them down a column.

## Grid banding

The results grid is banded like green-bar computer paper: three rows plain, three rows tinted, repeated. Wide rows are hard to follow across a screen, and the bands give the eye somewhere to hold on. It's the only bold choice in the design. The tint is a pale green in the light theme and a dark green-grey in the dark one.

Everything else stays plain: flat panels split by 1px lines, no cards, no gradients, no shadows except under menus and dialogs.

## Colour

Cool greys with a trace of green, one accent and four status colours.

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `canvas` | `#f4f6f5` | `#191e1c` | Behind everything |
| `surface` | `#ffffff` | `#1f2522` | Editor and grid |
| `raised` | `#fbfcfb` | `#252c29` | Toolbars, side panels, menus |
| `band` | `#e9f2eb` | `#27322c` | Grid banding |
| `line` | `#d6dcd9` | `#333c38` | Borders between panels |
| `fg` | `#1b2420` | `#e2e8e4` | Text |
| `muted` | `#56635c` | `#a2ada7` | Secondary text |
| `faint` | `#7d8983` | `#7c8782` | Types, row numbers, hints |
| `accent` | `#1f56b3` | `#7ea6f2` | Selection, focus, the main button |
| `danger` | `#b3261e` | `#f08a80` | Errors and negative numbers |
| `warning` | `#8a5a00` | `#e2b35a` | Cancelled, needs approval |
| `success` | `#1e6b3c` | `#7fc79a` | Done |

The accent is a ballpoint blue, the colour of notes written on a printout. It marks what you're working on and the one action that matters on a screen, usually Run. Red is for errors and for negative numbers in numeric columns.

The theme follows the system setting. The button at the bottom of the left rail switches between system, light and dark, and the choice is kept in the browser.

## Type

System fonts: Segoe UI on Windows, San Francisco on macOS, the desktop's sans on Linux, and the platform's monospace in the editor. They need no download and all of them have tabular figures. Web fonts were the other option; the good ones are under the SIL Open Font Licence, which isn't on the project's licence list.

The body size is 13px. The scale steps by about 1.15: 11, 12, 13, 14, 16 and 20px. Headings are rare, and the largest text in the Data view is 14px.

Numbers use tabular, lining figures (the `tabular` utility), so digits line up in columns. Numeric columns are right-aligned, text columns left-aligned. Nulls show as a faint italic `null`, so they never look like empty text.

Column types show in lower case under each header (`decimal(12,2)`, `timestamp`). Labels are sentence case. Nothing is set in capitals for decoration.

## Space and shape

- A 4px grid. Grid rows are 24px, toolbars 32px.
- Radius follows hierarchy: 2px on badges and checkboxes, 3px on buttons and inputs, 5px on menus, 8px on dialogs.
- One shadow, `shadow-overlay`, used only by things that float: menus, popovers, dialogs, toasts.
- Panels are separated by a 1px line, which is also the resize handle. It turns blue on hover and focus.

## Focus and keyboard

Keyboard focus always shows a 2px accent outline; mouse clicks don't. Every main action is in the command palette (Ctrl+K, or ⌘K on a Mac) with its shortcut. The grid, the tree and the tabs all work from the keyboard: arrow keys move, Enter opens, Ctrl+C copies the active cell.

Motion is limited to things you caused: a menu opening, a chevron turning. With reduced motion set, transitions are off.

## Layout

```
┌────┬───────────────┬──────────────────────────────────────────────┐
│Data│ Sources│History│ Query 1 │ Query 2 │ +                 Run ⌘↵ │
│    │ ▾ transactions│ SELECT ...                                   │
│    │     amount    │                                              │
│    │     country   ├──────────────────────────────────────────────┤
│    │ ▸ game_events │ 50,000 rows in 0.21 s      Filter Columns Export
│    │               │ ┌─┬──────────┬────────┐                      │
│ ✓  │               │ │1│ ...      │        │  green-bar banding   │
│ ◐  │               │ └─┴──────────┴────────┘                      │
└────┴───────────────┴──────────────────────────────────────────────┘
```

A 48px rail on the left holds the tools (only Data so far), the approvals count and the theme switch. Everything is left-aligned. The panels resize and the UI works from 1280px wide up.

## Writing in the UI

UI text follows `docs/voice.md`. Buttons say what they do ("Add source", "Attach database", "Export"). Empty states say what to do next. Errors show the server's message, which already says what went wrong and how to fix it, with the error code under it.
