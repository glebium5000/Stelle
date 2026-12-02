import { describe, expect, test, vi } from "vitest";
import type { Page } from "./arrow";
import { type FetchPage, PageCache } from "./page-cache";

function fakePage(offset: number, limit: number): Page {
  return {
    offset,
    rowCount: limit,
    bytes: limit * 8,
    get: (row, col) => (offset + row) * 10 + col,
  };
}

function setup(total: number, pageSize = 100, maxPages = 3) {
  const calls: { offset: number; limit: number; signal: AbortSignal }[] = [];
  const pending: (() => void)[] = [];
  const fetchPage: FetchPage = (offset, limit, signal) => {
    calls.push({ offset, limit, signal });
    return new Promise((resolve) => pending.push(() => resolve(fakePage(offset, limit))));
  };
  const onChange = vi.fn();
  const cache = new PageCache({ total, fetchPage, onChange, pageSize, maxPages });
  const flush = async () => {
    while (pending.length) pending.shift()?.();
    await Promise.resolve();
    await Promise.resolve();
  };
  return { cache, calls, onChange, flush };
}

describe("PageCache", () => {
  test("cells are undefined until their page arrives", async () => {
    const { cache, calls, onChange, flush } = setup(1000);
    expect(cache.get(5, 1)).toBeUndefined();
    cache.ensure(0, 40);
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ offset: 0, limit: 100 });
    await flush();
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(cache.get(5, 1)).toBe(51);
  });

  test("a visible range across a page edge loads both pages", async () => {
    const { cache, calls, flush } = setup(1000);
    cache.ensure(90, 130);
    expect(calls.map((c) => c.offset)).toEqual([0, 100]);
    await flush();
    expect(cache.get(130, 0)).toBe(1300);
  });

  test("never holds more than three pages, however far you scroll", async () => {
    const { cache, flush } = setup(100_000);
    for (let first = 0; first < 100_000; first += 750) {
      cache.ensure(first, first + 40);
      await flush();
      expect(cache.loadedPages().length).toBeLessThanOrEqual(3);
    }
    expect(cache.get(99_999, 0)).toBeUndefined();
    cache.ensure(99_960, 99_999);
    await flush();
    expect(cache.get(99_999, 0)).toBe(999_990);
    expect(cache.loadedPages().length).toBeLessThanOrEqual(3);
  });

  test("the least recently used page is dropped first", async () => {
    const { cache, flush } = setup(10_000);
    for (const first of [0, 200, 400, 600]) {
      cache.ensure(first, first + 10);
      await flush();
    }
    expect(cache.loadedPages()).toEqual([2, 4, 6]);
    cache.ensure(400, 410);
    cache.ensure(800, 810);
    await flush();
    // Page 4 was used again, so page 2 is the oldest and goes first.
    expect(cache.loadedPages()).toEqual([6, 4, 8]);
  });

  test("scrolling past a page stops loading it", () => {
    const { cache, calls } = setup(10_000);
    cache.ensure(0, 10);
    cache.ensure(5000, 5010);
    expect(calls[0]?.signal.aborted).toBe(true);
    expect(calls[1]?.signal.aborted).toBe(false);
  });

  test("the last page asks only for the rows that exist", () => {
    const { cache, calls } = setup(250);
    cache.ensure(240, 260);
    expect(calls).toEqual([expect.objectContaining({ offset: 200, limit: 50 })]);
  });

  test("dispose drops everything and ignores late pages", async () => {
    const { cache, onChange, flush } = setup(1000);
    cache.ensure(0, 10);
    cache.dispose();
    await flush();
    expect(onChange).not.toHaveBeenCalled();
    expect(cache.loadedPages()).toEqual([]);
  });

  test("errors reach onError", async () => {
    const onError = vi.fn();
    const cache = new PageCache({
      total: 10,
      fetchPage: () => Promise.reject(new Error("boom")),
      onChange: () => {},
      onError,
    });
    cache.ensure(0, 5);
    await Promise.resolve();
    await Promise.resolve();
    expect(onError).toHaveBeenCalled();
  });
});
