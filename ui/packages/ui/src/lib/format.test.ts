import { describe, expect, test } from "vitest";
import {
  formatBytes,
  formatCell,
  formatCount,
  formatDuration,
  isNegative,
  isNumericType,
  shortType,
} from "./format";

describe("formatCell", () => {
  test("keeps nulls apart from empty text", () => {
    expect(formatCell(null)).toBeNull();
    expect(formatCell(undefined)).toBeNull();
    expect(formatCell("")).toBe("");
  });

  test("prints numbers without exponent form or float noise", () => {
    expect(formatCell(42)).toBe("42");
    expect(formatCell(-2.5)).toBe("-2.5");
    expect(formatCell(0.1 + 0.2)).toBe("0.3");
    expect(formatCell(1.23e-9)).toBe("1.230000e-9");
    expect(formatCell(9007199254740993n)).toBe("9007199254740993");
    expect(formatCell(true)).toBe("true");
  });
});

test("numeric types are recognised whatever their parameters", () => {
  expect(isNumericType("DECIMAL(12,2)")).toBe(true);
  expect(isNumericType("BIGINT")).toBe(true);
  expect(isNumericType("double")).toBe(true);
  expect(isNumericType("VARCHAR")).toBe(false);
  expect(isNumericType("INTERVAL")).toBe(false);
  expect(isNumericType("TIMESTAMP")).toBe(false);
});

test("type labels are short and lower case", () => {
  expect(shortType("DECIMAL(12,2)")).toBe("decimal(12,2)");
  expect(shortType("TIMESTAMP WITH TIME ZONE")).toBe("timestamptz");
  expect(shortType(`STRUCT(${"a INTEGER, ".repeat(5)})`)).toHaveLength(24);
});

test("negative values", () => {
  expect(isNegative(-1)).toBe(true);
  expect(isNegative(-1n)).toBe(true);
  expect(isNegative("-3.50")).toBe(true);
  expect(isNegative(0)).toBe(false);
  expect(isNegative("a-b")).toBe(false);
});

test("counts, durations and sizes", () => {
  expect(formatCount(5_000_000)).toBe("5,000,000");
  expect(formatDuration(0.214)).toBe("0.21 s");
  expect(formatDuration(12.44)).toBe("12.4 s");
  expect(formatDuration(185)).toBe("3 min 05 s");
  expect(formatBytes(812)).toBe("812 B");
  expect(formatBytes(4.2 * 1024 * 1024)).toBe("4.2 MB");
});
