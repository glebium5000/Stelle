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

IBM Plex Sans for the interface and IBM Plex Mono for SQL, JSON and hashes. They're one superfamily, self-hosted through Fontsource (`@fontsource-variable/ibm-plex-sans` and `@fontsource/ibm-plex-mono`, OFL-1.1), so the UI looks the same on Windows, macOS and Linux.

Why Plex:

- Every digit in Plex Sans is the same width (600 units) by default, so numbers line up in a column without turning on a font feature. The `tabular` utility still sets `tnum` for the system fallback.
- It holds up at 13px: a tall x-height, open shapes, and `1`, `l` and `I` that don't look alike.
- It comes from IBM, whose line printers produced the green-bar paper the grid copies.

The sans is the variable version, so weights 400, 500 and 600 come from one file per script. The mono has 400, 400 italic and 500. Each script is its own file, and the browser only downloads the ones a page uses. System faces are the fallback while the fonts load.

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

A 48px rail on the left holds the tools (only Data so far), then Approvals with its count, the audit log and the theme switch. Everything is left-aligned. The panels resize and the UI works from 1280px wide up.

## Profile and explain

A panel on the right of the Data view holds a table's profile or the breakdown of a statement. It opens from the chart button next to a table in Sources, from Profile above a result, from Explain (Ctrl+Shift+E, or ⌘⇧E) or by itself after an import.

Each column in a profile is a block: name and type, a 20-bar histogram, then null rate, distinct count, min and max, and any flags in amber with their reasons. The busiest bar is ink blue and the rest grey, so a spike like a burst week stands out. Top values open under the column, each with a pale bar for its share of rows.

Explain lists the statement in reading order: CTEs, tables, joins, filters, grouping, order and limit, outputs. Parts of a CTE or a subquery are indented under it. Pointing at a part lights up its text in the editor in the selection blue with an underline; clicking selects it. Warnings get an amber wavy underline in the editor, parse errors a red one. Once the SQL changes, the panel says so and stops highlighting until you explain again.

## Approvals and audit

Approvals lists pending requests first, newest at the top, on white so they stand out from decided ones on the canvas grey. Each shows the action class, the tool, who asked and when, the summary, and the arguments as stored. Approve is the blue button; Reject is plain. Session allowances sit above the list as two switches, Write and Network.

The audit log is a table banded like the results grid, newest first, with the chosen entry's arguments, approval, result, file hashes and chain hashes in a panel on the right. Verify chain sits at the top right and answers in one line.

## Writing in the UI

UI text follows `docs/voice.md`. Buttons say what they do ("Add source", "Attach database", "Export"). Empty states say what to do next. Errors show the server's message, which already says what went wrong and how to fix it, with the error code under it.
