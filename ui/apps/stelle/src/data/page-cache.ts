import type { CellValue } from "@stelle/ui";
import type { Page } from "./arrow";

export const PAGE_SIZE = 2000;
export const MAX_PAGES = 3;

export type FetchPage = (offset: number, limit: number, signal: AbortSignal) => Promise<Page>;

/**
 * Pages of one result, fetched as the grid scrolls. Holds at most `maxPages` decoded
 * pages, dropping the least recently used, so memory stays flat however far you scroll.
 */
export class PageCache {
  readonly total: number;
  readonly pageSize: number;
  readonly maxPages: number;
  private readonly fetchPage: FetchPage;
  private readonly onChange: () => void;
  private readonly onError: (error: unknown) => void;
  private readonly pages = new Map<number, Page>();
  private readonly loading = new Map<number, AbortController>();
  private disposed = false;

  constructor(options: {
    total: number;
    fetchPage: FetchPage;
    onChange: () => void;
    onError?: (error: unknown) => void;
    pageSize?: number;
    maxPages?: number;
  }) {
    this.total = options.total;
    this.fetchPage = options.fetchPage;
    this.onChange = options.onChange;
    this.onError = options.onError ?? (() => {});
    this.pageSize = options.pageSize ?? PAGE_SIZE;
    this.maxPages = Math.max(options.maxPages ?? MAX_PAGES, 1);
  }

  /** The value, or `undefined` while its page is loading. */
  get(row: number, column: number): CellValue | undefined {
    const index = Math.floor(row / this.pageSize);
    const page = this.pages.get(index);
    if (!page) return undefined;
    return page.get(row - page.offset, column);
  }

  /** Load what rows `first` to `last` need, and stop loading pages nothing needs now. */
  ensure(first: number, last: number): void {
    if (this.disposed || this.total === 0) return;
    const from = Math.max(0, Math.floor(first / this.pageSize));
    const to = Math.min(
      Math.floor(Math.min(last, this.total - 1) / this.pageSize),
      from + this.maxPages - 1,
    );
    const needed = new Set<number>();
    for (let i = from; i <= to; i++) needed.add(i);

    for (const [index, controller] of this.loading) {
      if (!needed.has(index)) {
        controller.abort();
        this.loading.delete(index);
      }
    }
    for (const index of needed) {
      const page = this.pages.get(index);
      if (page) {
        // Most recently used goes last.
        this.pages.delete(index);
        this.pages.set(index, page);
      } else if (!this.loading.has(index)) {
        this.load(index, needed);
      }
    }
  }

  /** Page indexes in memory, oldest first. */
  loadedPages(): number[] {
    return [...this.pages.keys()];
  }

  dispose(): void {
    this.disposed = true;
    for (const controller of this.loading.values()) controller.abort();
    this.loading.clear();
    this.pages.clear();
  }

  private load(index: number, needed: ReadonlySet<number>): void {
    const controller = new AbortController();
    this.loading.set(index, controller);
    const offset = index * this.pageSize;
    const limit = Math.min(this.pageSize, this.total - offset);
    this.fetchPage(offset, limit, controller.signal).then(
      (page) => {
        if (this.disposed || controller.signal.aborted) return;
        this.loading.delete(index);
        this.store(index, page, needed);
        this.onChange();
      },
      (error: unknown) => {
        this.loading.delete(index);
        if (this.disposed || controller.signal.aborted) return;
        this.onError(error);
      },
    );
  }

  private store(index: number, page: Page, needed: ReadonlySet<number>): void {
    this.pages.set(index, page);
    while (this.pages.size > this.maxPages) {
      const victim =
        [...this.pages.keys()].find((i) => !needed.has(i) && i !== index) ??
        this.pages.keys().next().value;
      if (victim === undefined) break;
      this.pages.delete(victim);
    }
  }
}
