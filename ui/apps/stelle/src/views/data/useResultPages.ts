import type { CellValue } from "@stelle/ui";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { ApiError, getBytes } from "../../api/client";
import { decodePage } from "../../data/arrow";
import { PageCache } from "../../data/page-cache";

/** Arrow pages for one result, at most three in memory, fetched as the grid scrolls. */
export function useResultPages(resultId: string | null, total: number) {
  const [version, bump] = useReducer((n: number) => n + 1, 0);
  const [error, setError] = useState<ApiError | null>(null);
  const cacheRef = useRef<PageCache | null>(null);

  const cache = useMemo(() => {
    if (!resultId) return null;
    return new PageCache({
      total,
      fetchPage: async (offset, limit, signal) => {
        const { bytes } = await getBytes(
          `/api/data/results/${resultId}/pages?offset=${offset}&limit=${limit}`,
          signal,
        );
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
