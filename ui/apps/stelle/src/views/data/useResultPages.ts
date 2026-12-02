import type { CellValue } from "@stelle/ui";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { ApiError, getBytes } from "../../api/client";
import { decodePage } from "../../data/arrow";
import { PageCache } from "../../data/page-cache";

const resultPages = (resultId: string) => (offset: number, limit: number) =>
  `/api/data/results/${resultId}/pages?offset=${offset}&limit=${limit}`;

/**
 * Arrow pages for one result, at most three in memory, fetched as the grid scrolls.
 * `urlFor` says where a page is read from, for results that aren't query results.
 */
export function useResultPages(
  resultId: string | null,
  total: number,
  urlFor?: (offset: number, limit: number) => string,
) {
  const [version, bump] = useReducer((n: number) => n + 1, 0);
  const [error, setError] = useState<ApiError | null>(null);
  const cacheRef = useRef<PageCache | null>(null);
  // Read when the cache is made. A new result id makes a new cache.
  const urlRef = useRef(urlFor);
  urlRef.current = urlFor;

  const cache = useMemo(() => {
    if (!resultId) return null;
    const url = urlRef.current ?? resultPages(resultId);
    return new PageCache({
      total,
      fetchPage: async (offset, limit, signal) => {
        const { bytes } = await getBytes(url(offset, limit), signal);
        return decodePage(bytes, offset);
      },
      onChange: bump,
      onError: (e) =>
        setError(
          e instanceof ApiError
            ? e
            : new ApiError("page_failed", "Couldn't read rows of this result. Run it again.", 0),
        ),
    });
  }, [resultId, total]);

  useEffect(() => {
    cacheRef.current = cache;
    setError(null);
    return () => cache?.dispose();
  }, [cache]);

  // `version` makes a new function when pages arrive, so the grid redraws.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above
  const getCell = useCallback(
    (row: number, column: number): CellValue | undefined => cache?.get(row, column),
    [cache, version],
  );

  const onRangeChange = useCallback(
    (first: number, last: number) => cache?.ensure(first, last),
    [cache],
  );

  return {
    getCell,
    onRangeChange,
    version,
    error,
    pagesInMemory: cache ? cache.loadedPages().length : 0,
  };
}
