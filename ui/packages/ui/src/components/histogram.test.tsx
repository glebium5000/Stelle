import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { Histogram } from "./histogram";

const bar = (count: number) => ({ count, label: `${count} rows` });

test("the busiest bar is drawn in the accent colour", () => {
  render(<Histogram label="Distribution" bars={[bar(2), bar(9), bar(4)]} />);
  const rects = screen.getByRole("img", { name: "Distribution" }).querySelectorAll("rect");
  expect([...rects].map((r) => r.getAttribute("class"))).toEqual([
    "fill-line-strong",
    "fill-accent",
    "fill-line-strong",
  ]);
  expect(rects[1]?.querySelector("title")?.textContent).toBe("9 rows");
});

test("a flat distribution has no busiest bar", () => {
  render(<Histogram label="Flat" bars={[bar(5), bar(5)]} />);
  const rects = screen.getByRole("img", { name: "Flat" }).querySelectorAll("rect");
  expect([...rects].every((r) => r.getAttribute("class") === "fill-line-strong")).toBe(true);
});

test("an empty bin has no height and a small one stays visible", () => {
  render(<Histogram label="Sparse" bars={[bar(0), bar(1), bar(1000)]} height={24} />);
  const rects = screen.getByRole("img", { name: "Sparse" }).querySelectorAll("rect");
  expect(Number(rects[0]?.getAttribute("height"))).toBe(0);
  expect(Number(rects[1]?.getAttribute("height"))).toBeGreaterThanOrEqual(1);
});
