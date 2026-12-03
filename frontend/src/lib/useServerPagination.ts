import { useCallback, useEffect, useState } from "react";
import { DEFAULT_PAGE_SIZE } from "../components/TablePagination";

export interface UseServerPaginationOptions {
  defaultPageSize?: number;
  debounceMs?: number;
  scopeKey?: string;
  resetKey?: string;
  total?: number;
}

export interface ServerPaginationResult {
  pageSize: number;
  offset: number;
  searchInput: string;
  debouncedSearch: string;
  setPageSize: (nextSize: number) => void;
  setOffset: (nextOffset: number) => void;
  setSearchInput: (value: string) => void;
  onPageSizeChange: (nextSize: number) => void;
  resetSearch: () => void;
}

/**
 * Shared state manager for server-paginated tables and feeds.
 * Handles page size, offset, debounced search, scope resets, and out-of-range offset clamping.
 */
export function useServerPagination({
  defaultPageSize = DEFAULT_PAGE_SIZE,
  debounceMs = 250,
  scopeKey,
  resetKey,
  total,
}: UseServerPaginationOptions = {}): ServerPaginationResult {
  const [pageSize, setPageSize] = useState(defaultPageSize);
  const [offset, setOffsetState] = useState(0);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [prevScopeKey, setPrevScopeKey] = useState(scopeKey);
  const [prevResetKey, setPrevResetKey] = useState(resetKey);

  if (resetKey !== prevResetKey) {
    setPrevResetKey(resetKey);
    setPrevScopeKey(scopeKey);
    setOffsetState(0);
    setSearchInput("");
    setDebouncedSearch("");
  } else if (scopeKey !== prevScopeKey) {
    setPrevScopeKey(scopeKey);
    setOffsetState(0);
  }

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === debouncedSearch) return;
    const timer = window.setTimeout(() => {
      setDebouncedSearch(trimmed);
      setOffsetState(0);
    }, debounceMs);
    return () => window.clearTimeout(timer);
  }, [searchInput, debouncedSearch, debounceMs]);

  useEffect(() => {
    if (total !== undefined && total > 0 && offset >= total) {
      const safeSize = Math.max(1, pageSize);
      const lastValidOffset = Math.floor((total - 1) / safeSize) * safeSize;
      setOffsetState(lastValidOffset);
    }
  }, [total, offset, pageSize]);

  const setOffset = useCallback((nextOffset: number) => {
    setOffsetState(Math.max(0, nextOffset));
  }, []);

  const onPageSizeChange = useCallback((nextSize: number) => {
    setPageSize(Math.max(1, nextSize));
    setOffsetState(0);
  }, []);

  const resetSearch = useCallback(() => {
    setSearchInput("");
    setDebouncedSearch("");
    setOffsetState(0);
  }, []);

  return {
    pageSize,
    offset,
    searchInput,
    debouncedSearch,
    setPageSize,
    setOffset,
    setSearchInput,
    onPageSizeChange,
    resetSearch,
  };
}
