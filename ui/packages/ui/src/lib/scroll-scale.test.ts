import { expect, test } from "vitest";
import { MAX_SCROLL_HEIGHT, scrollScale } from "./scroll-scale";

test("small results scroll one to one", () => {
  expect(scrollScale(50_000 * 24, 600)).toEqual({ height: 1_200_000, factor: 1 });
});

test("five million rows fit under the browser's height limit and still reach the end", () => {
  const rows = 5_000_000 * 24;
  const viewport = 600;
  const { height, factor } = scrollScale(rows, viewport);
  expect(height).toBe(MAX_SCROLL_HEIGHT);
  // Scrolled to the bottom, the offset into the rows shows exactly the last screenful.
  const maxScrollTop = height - viewport;
  expect(maxScrollTop * factor).toBeCloseTo(rows - viewport, 3);
  expect(0 * factor).toBe(0);
});
