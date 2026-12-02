/**
 * Browsers cap an element's height (Chrome near 33.5 million px, Firefox near 17.9
 * million). Five million rows at 24 px need 120 million, so past `max` the grid's
 * scroll area is capped and its scroll position is stretched to cover every row.
 */
export const MAX_SCROLL_HEIGHT = 8_000_000;

export type ScrollScale = {
  /** Height to give the scroll area. */
  height: number;
  /** Multiply the browser's scrollTop by this to get the offset into the rows. */
  factor: number;
};

export function scrollScale(
  rowsHeight: number,
  viewport: number,
  max = MAX_SCROLL_HEIGHT,
): ScrollScale {
  if (rowsHeight <= max) return { height: rowsHeight, factor: 1 };
  const reachable = Math.max(max - viewport, 1);
  return { height: max, factor: Math.max(rowsHeight - viewport, 0) / reachable };
}
