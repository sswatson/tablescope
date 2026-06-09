import { For, Show, createEffect, createMemo, createResource, createSignal, onCleanup } from "solid-js";
import { render } from "solid-js/web";
import { createSolidTable, flexRender, getCoreRowModel } from "@tanstack/solid-table";
import { createVirtualizer } from "@tanstack/solid-virtual";

import "./styles.css";

type ColumnMeta = {
  name: string;
  dtype: string;
  is_numeric: boolean;
  is_temporal: boolean;
  is_nested: boolean;
};

type ColumnLayout = {
  name: string;
  hidden: boolean;
};

type SortItem = {
  column: string;
  descending: boolean;
};

type FilterOperator =
  | "contains"
  | "starts_with"
  | "ends_with"
  | "eq"
  | "neq"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "between";

type FilterSpec = {
  column: string;
  operator: FilterOperator;
  value: string;
  value_to?: string;
};

type RowPayload = {
  __tablescope_row_number__?: number;
  [key: string]: unknown;
};

type FetchRowsResponse = {
  offset: number;
  limit: number;
  total_rows: number;
  sort: Array<{ column: string; direction: "asc" | "desc" }>;
  rows: RowPayload[];
};

type DescribeColumnResponse = {
  column: string;
  dtype: string;
  is_numeric: boolean;
  is_temporal: boolean;
  stats: Record<string, unknown>;
};

type ValueCountsResponse = {
  column: string;
  limit: number;
  values: Array<Record<string, unknown>>;
};

type AnyModel = {
  get(key: string): any;
  on(event: string, callback: (message: any) => void): void;
  off?(event: string, callback: (message: any) => void): void;
  send(payload: unknown): void;
};

function createRpc(model: AnyModel) {
  let nextId = 0;
  const pending = new Map<number, { resolve: (value: unknown) => void; reject: (reason?: unknown) => void }>();

  const handleMessage = (message: any) => {
    if (message?.type !== "response") {
      return;
    }
    const requestId = message.request_id;
    const entry = pending.get(requestId);
    if (!entry) {
      return;
    }
    pending.delete(requestId);
    if (message.ok) {
      entry.resolve(message.payload);
    } else {
      entry.reject(new Error(message.error ?? "Unknown backend error"));
    }
  };

  model.on("msg:custom", handleMessage);

  const call = <T,>(type: string, payload: Record<string, unknown>) =>
    new Promise<T>((resolve, reject) => {
      const requestId = nextId++;
      pending.set(requestId, { resolve, reject });
      model.send({ type, request_id: requestId, payload });
    });

  const dispose = () => {
    model.off?.("msg:custom", handleMessage);
    for (const entry of pending.values()) {
      entry.reject(new Error("tablescope widget disposed"));
    }
    pending.clear();
  };

  return { call, dispose };
}

function formatValue(value: unknown, dtype?: string) {
  if (value === null || value === undefined) {
    return "null";
  }
  if (typeof value === "number") {
    if (Number.isInteger(value)) {
      const text = new Intl.NumberFormat().format(value);
      // Whole values in float columns keep a decimal so the dtype stays
      // apparent (2.0 renders as "2.0", not "2").
      return dtype?.toLowerCase().includes("float") ? `${text}.0` : text;
    }
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(value);
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (Array.isArray(value) || typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

function formatPreviewValue(value: unknown) {
  if (value === null || value === undefined) {
    return "null";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "object") {
    return JSON.stringify(value, null, 2);
  }
  return String(value);
}

function detectTheme() {
  if (typeof window === "undefined") {
    return "light";
  }

  const root = document.documentElement;
  const body = document.body;
  const dark =
    root.dataset.theme === "dark" ||
    body?.dataset.theme === "dark" ||
    root.getAttribute("data-theme") === "dark" ||
    body?.getAttribute("data-theme") === "dark" ||
    root.classList.contains("dark") ||
    body?.classList.contains("dark") ||
    root.classList.contains("dark-mode") ||
    body?.classList.contains("dark-mode") ||
    window.matchMedia("(prefers-color-scheme: dark)").matches;

  return dark ? "dark" : "light";
}

function isBooleanColumn(column: ColumnMeta | undefined): boolean {
  return column?.dtype.toLowerCase() === "boolean";
}

function filterOperatorsForColumn(column: ColumnMeta | undefined): FilterOperator[] {
  if (!column) {
    return ["contains"];
  }
  if (isBooleanColumn(column)) {
    return ["eq", "neq"];
  }
  if (column.is_numeric || column.is_temporal) {
    return ["eq", "neq", "gt", "gte", "lt", "lte", "between"];
  }
  return ["contains", "starts_with", "ends_with", "eq", "neq"];
}

const OPERATOR_LABELS: Record<FilterOperator, string> = {
  contains: "contains",
  starts_with: "starts with",
  ends_with: "ends with",
  eq: "=",
  neq: "≠",
  gt: ">",
  gte: "≥",
  lt: "<",
  lte: "≤",
  between: "between",
};

const OPERATOR_LABELS_TEXT: Record<FilterOperator, string> = {
  contains: "contains",
  starts_with: "starts with",
  ends_with: "ends with",
  eq: "equals",
  neq: "not equal",
  gt: "greater than",
  gte: "greater or equal",
  lt: "less than",
  lte: "less or equal",
  between: "between",
};

function operatorLabel(operator: FilterOperator, column: ColumnMeta | undefined): string {
  if (column && (column.is_numeric || column.is_temporal)) {
    return OPERATOR_LABELS[operator];
  }
  return OPERATOR_LABELS_TEXT[operator];
}

function filterInputType(column: ColumnMeta | undefined): string {
  if (column?.is_numeric) {
    return "number";
  }
  return "text";
}

function filterPlaceholder(column: ColumnMeta | undefined, defaultText: string): string {
  if (isBooleanColumn(column)) {
    return "true / false";
  }
  if (!column?.is_temporal) {
    return defaultText;
  }
  return column.dtype.toLowerCase() === "date" ? "YYYY-MM-DD" : "YYYY-MM-DDTHH:MM";
}

function IconEye() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8">
      <path
        stroke-linecap="round"
        stroke-linejoin="round"
        d="M2.458 12C3.732 7.943 7.523 5 12 5s8.268 2.943 9.542 7c-1.274 4.057-5.065 7-9.542 7S3.732 16.057 2.458 12Z"
      />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

function IconFilter() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8">
      <path
        stroke-linecap="round"
        stroke-linejoin="round"
        d="M4 5h16l-6.5 7.2V18l-3 1v-6.8L4 5Z"
      />
    </svg>
  );
}

function App(props: { model: AnyModel }) {
  const initial = props.model.get("initial_payload") ?? {};
  const initialRows = initial.rows as FetchRowsResponse;
  const columns = (initial.columns ?? []) as ColumnMeta[];
  const pageSize = Number(props.model.get("page_size") ?? initial.page_size ?? 100);
  const initialTotalRows = Number(props.model.get("total_rows") ?? initial.total_rows ?? 0);
  const supportsRandomAccess = Boolean(
    props.model.get("supports_random_access") ?? initial.supports_random_access ?? true,
  );
  const version = String(props.model.get("package_version") ?? "0.0.0");
  const rpc = createRpc(props.model);

  const [sorting, setSorting] = createSignal<Array<{ id: string; desc: boolean }>>([]);
  const [columnLayout, setColumnLayout] = createSignal<ColumnLayout[]>(
    columns.map((column) => ({ name: column.name, hidden: false })),
  );
  const [selectedColumn, setSelectedColumn] = createSignal<string>(columns[0]?.name ?? "");
  const [activeRowIndex, setActiveRowIndex] = createSignal(initialRows?.offset ?? 0);
  const [previewOpen, setPreviewOpen] = createSignal(false);
  const [helpOpen, setHelpOpen] = createSignal(false);
  const [columnsOpen, setColumnsOpen] = createSignal(false);
  const [filterMenuColumn, setFilterMenuColumn] = createSignal("");
  const [shortcutScopeActive, setShortcutScopeActive] = createSignal(false);
  const [filters, setFilters] = createSignal<FilterSpec[]>([]);
  const [filterOperator, setFilterOperator] = createSignal<FilterOperator>("contains");
  const [filterValue, setFilterValue] = createSignal("");
  const [filterValueTo, setFilterValueTo] = createSignal("");
  const [rowsByIndex, setRowsByIndex] = createSignal<Map<number, RowPayload>>(new Map());
  const [loadedPages, setLoadedPages] = createSignal<Set<number>>(new Set());
  const [loadingPages, setLoadingPages] = createSignal<Set<number>>(new Set());
  const [error, setError] = createSignal<string>("");
  const [theme, setTheme] = createSignal<"light" | "dark">(detectTheme());
  const [totalRows, setTotalRows] = createSignal(initialTotalRows);

  let shellRef: HTMLDivElement | undefined;
  let scrollRef: HTMLDivElement | undefined;
  let filterValueRef: HTMLInputElement | undefined;

  const columnByName = createMemo(() => new Map(columns.map((column) => [column.name, column])));
  const orderedColumns = createMemo(() =>
    columnLayout()
      .map((state) => {
        const column = columnByName().get(state.name);
        return column ? { ...column, hidden: state.hidden } : null;
      })
      .filter(Boolean) as Array<ColumnMeta & { hidden: boolean }>,
  );
  const visibleColumns = createMemo(() => orderedColumns().filter((column) => !column.hidden));
  const visibleColumnNames = createMemo(() => visibleColumns().map((column) => column.name));
  const filterMenuColumnMeta = createMemo(
    () => columnByName().get(filterMenuColumn()) as ColumnMeta | undefined,
  );
  const filterMenuOperators = createMemo(() =>
    filterOperatorsForColumn(filterMenuColumnMeta()),
  );

  // Size the column window to the available width instead of a fixed count.
  const ROW_NUMBER_COLUMN_WIDTH = 64;
  const ESTIMATED_COLUMN_WIDTH = 150;
  const [containerWidth, setContainerWidth] = createSignal(0);
  const maxVisibleColumns = createMemo(() => {
    const width = containerWidth();
    if (!width) {
      return 8;
    }
    const fit = Math.floor((width - ROW_NUMBER_COLUMN_WIDTH) / ESTIMATED_COLUMN_WIDTH);
    return Math.max(3, Math.min(16, fit));
  });
  const [columnWindowStart, setColumnWindowStart] = createSignal(0);

  // Adjust window when selected column falls outside it.
  createEffect(() => {
    const all = visibleColumns();
    if (all.length <= maxVisibleColumns()) {
      setColumnWindowStart(0);
      return;
    }

    const selected = selectedColumn();
    const selectedIdx = all.findIndex((c) => c.name === selected);
    if (selectedIdx < 0) {
      return;
    }

    const start = columnWindowStart();
    const end = start + maxVisibleColumns();

    if (selectedIdx < start) {
      setColumnWindowStart(selectedIdx);
    } else if (selectedIdx >= end) {
      setColumnWindowStart(selectedIdx - maxVisibleColumns() + 1);
    }
  });

  const windowedColumns = createMemo(() => {
    const all = visibleColumns();
    if (all.length <= maxVisibleColumns()) {
      return all;
    }
    const start = Math.max(0, Math.min(columnWindowStart(), all.length - maxVisibleColumns()));
    return all.slice(start, start + maxVisibleColumns());
  });

  const columnWindowRange = createMemo(() => {
    const all = visibleColumns();
    const windowed = windowedColumns();
    if (windowed.length === 0 || all.length <= maxVisibleColumns()) {
      return { start: 0, end: all.length, total: all.length };
    }
    const start = Math.max(0, Math.min(columnWindowStart(), all.length - maxVisibleColumns()));
    return { start, end: start + windowed.length, total: all.length };
  });

  const columnDefs = createMemo(() => [
    {
      id: "__row__",
      header: "#",
      cell: (info: { row: { original: RowPayload } }) => {
        const value = info.row.original.__tablescope_row_number__;
        return typeof value === "number" ? value + 1 : "";
      },
    },
    ...windowedColumns().map((column) => ({
      id: column.name,
      accessorKey: column.name,
      header: column.name,
      cell: (info: { getValue: () => unknown }) => formatValue(info.getValue(), column.dtype),
      meta: column,
    })),
  ]);

  const table = createSolidTable({
    get data() {
      return [];
    },
    get columns() {
      return columnDefs();
    },
    state: {
      get sorting() {
        return sorting();
      },
    },
    manualSorting: true,
    getCoreRowModel: getCoreRowModel(),
  });

  const sortPayload = createMemo<SortItem[]>(() =>
    sorting().map((item) => ({
      column: item.id,
      descending: item.desc,
    })),
  );

  const sortKey = createMemo(() => JSON.stringify(sortPayload()));
  const filterPayload = createMemo(() => filters());
  const filterKey = createMemo(() => JSON.stringify(filterPayload()));
  const loadedRowCount = createMemo(() => rowsByIndex().size);

  const rowVirtualizer = createVirtualizer({
    get count() {
      return totalRows();
    },
    getScrollElement: () => scrollRef,
    estimateSize: () => 36,
    overscan: 18,
  });

  const activeRow = createMemo(() => rowsByIndex().get(activeRowIndex()));
  const previewFields = createMemo(() =>
    visibleColumns().map((column) => ({
      name: column.name,
      dtype: column.dtype,
      value: activeRow()?.[column.name],
    })),
  );

  const resetCache = (response: FetchRowsResponse) => {
    const nextRows = new Map<number, RowPayload>();
    for (const [index, row] of response.rows.entries()) {
      nextRows.set(response.offset + index, row);
    }
    setRowsByIndex(nextRows);
    setLoadedPages(new Set([response.offset]));
    setLoadingPages(new Set());
    setTotalRows(response.total_rows);
  };

  const mergeRows = (response: FetchRowsResponse) => {
    setRowsByIndex((current) => {
      const next = new Map(current);
      for (const [index, row] of response.rows.entries()) {
        next.set(response.offset + index, row);
      }
      return next;
    });
    setLoadedPages((current) => {
      const next = new Set(current);
      next.add(response.offset);
      return next;
    });
    setTotalRows(response.total_rows);
  };

  const loadPage = async (
    offset: number,
    replace = false,
    nextFilters?: FilterSpec[],
  ) => {
    if (offset < 0) {
      return;
    }
    if (loadedPages().has(offset) || loadingPages().has(offset)) {
      return;
    }

    setLoadingPages((current) => {
      const next = new Set(current);
      next.add(offset);
      return next;
    });

    try {
      const response = await rpc.call<FetchRowsResponse>("fetch_rows", {
        offset,
        limit: pageSize,
        sort: sortPayload(),
        filters: nextFilters ?? filterPayload(),
      });
      if (replace) {
        resetCache(response);
      } else {
        mergeRows(response);
      }
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      // Delete the *requested* offset: the backend clamps out-of-range
      // offsets, so the response offset may differ and would otherwise
      // leave this entry stuck in loadingPages forever.
      setLoadingPages((current) => {
        const next = new Set(current);
        next.delete(offset);
        return next;
      });
    }
  };

  const replaceSorting = async (nextSorting: Array<{ id: string; desc: boolean }>) => {
    setSorting(nextSorting);
    setRowsByIndex(new Map());
    setLoadedPages(new Set());
    setLoadingPages(new Set());
    setActiveRowIndex(0);
    rowVirtualizer.scrollToIndex(0, { align: "start" });
    await loadPage(0, true);
  };

  const toggleSort = async (columnId: string, descending: boolean, multi: boolean) => {
    const current = sorting();
    const existing = current.find((item) => item.id === columnId);

    if (existing && existing.desc === descending) {
      // Already sorted this way — remove it.
      await replaceSorting(current.filter((item) => item.id !== columnId));
      return;
    }

    const entry = { id: columnId, desc: descending };
    if (multi) {
      // Preserve other columns, add or update this one.
      await replaceSorting([
        ...current.filter((item) => item.id !== columnId),
        entry,
      ]);
    } else {
      await replaceSorting([entry]);
    }
  };

  const cycleSort = async (columnId: string, multi: boolean) => {
    const current = sorting();
    const existing = current.find((item) => item.id === columnId);

    if (!existing) {
      // Not sorted — sort ascending.
      if (multi) {
        await replaceSorting([...current, { id: columnId, desc: false }]);
      } else {
        await replaceSorting([{ id: columnId, desc: false }]);
      }
    } else if (!existing.desc) {
      // Ascending — flip to descending.
      await replaceSorting(
        current.map((item) => (item.id === columnId ? { ...item, desc: true } : item)),
      );
    } else {
      // Descending — remove.
      await replaceSorting(current.filter((item) => item.id !== columnId));
    }
  };

  const focusColumnByOffset = (offset: number) => {
    const names = visibleColumnNames();
    if (names.length === 0) {
      return;
    }

    const currentIndex = Math.max(0, names.indexOf(selectedColumn()));
    const nextIndex = Math.max(0, Math.min(names.length - 1, currentIndex + offset));
    setSelectedColumn(names[nextIndex] ?? names[0]);
  };

  const isSelectedColumn = (columnId: string) => selectedColumn() === columnId;
  const isColumnFiltered = (columnId: string) => filters().some((item) => item.column === columnId);

  const openFilterMenu = (column: string) => {
    focusWidget();
    setSelectedColumn(column);
    setColumnsOpen(false);
    setFilterMenuColumn(column);
  };

  const toggleColumnsPanel = () => {
    focusWidget();
    setFilterMenuColumn("");
    setColumnsOpen((value) => !value);
  };

  const inspectCurrentColumn = () => {
    const column = selectedColumn();
    if (!column) {
      return;
    }
    fetchProfile(column);
  };

  const reorderColumn = (fromIndex: number, toIndex: number) => {
    if (fromIndex === toIndex) {
      return;
    }
    setColumnLayout((current) => {
      const next = [...current];
      const [item] = next.splice(fromIndex, 1);
      next.splice(toIndex, 0, item);
      return next;
    });
  };

  const moveSelectedColumn = (direction: -1 | 1) => {
    const name = selectedColumn();
    if (!name) return;
    const all = orderedColumns();
    const fromIndex = all.findIndex((c) => c.name === name);
    if (fromIndex < 0) return;
    const toIndex = fromIndex + direction;
    if (toIndex < 0 || toIndex >= all.length) return;
    reorderColumn(fromIndex, toIndex);
  };

  const [dragSource, setDragSource] = createSignal<number | null>(null);
  const [dragOver, setDragOver] = createSignal<{index: number; edge: "before" | "after"} | null>(null);

  const toggleColumnVisibility = (name: string) => {
    setColumnLayout((current) => {
      const visibleCount = current.filter((column) => !column.hidden).length;
      return current.map((column) => {
        if (column.name !== name) {
          return column;
        }
        if (!column.hidden && visibleCount <= 1) {
          return column;
        }
        return {
          ...column,
          hidden: !column.hidden,
        };
      });
    });
  };

  const hideSelectedColumn = () => {
    const column = selectedColumn();
    if (!column) {
      return;
    }
    // Pick the next visible column to the right, falling back to the left.
    const names = visibleColumnNames();
    const idx = names.indexOf(column);
    const nextColumn = names[idx + 1] ?? names[idx - 1] ?? "";
    setSelectedColumn(nextColumn);
    toggleColumnVisibility(column);
    setColumnsOpen(true);
  };

  const focusWidget = () => {
    setShortcutScopeActive(true);
    shellRef?.focus({ preventScroll: true });
  };

  const isShortcutContextActive = () => {
    const activeElement = typeof document !== "undefined" ? document.activeElement : null;
    return shortcutScopeActive() || Boolean(activeElement && shellRef?.contains(activeElement));
  };

  const applyFiltersAndReload = async (nextFilters: FilterSpec[]) => {
    setFilters(nextFilters);
    setRowsByIndex(new Map());
    setLoadedPages(new Set());
    setLoadingPages(new Set());
    setActiveRowIndex(0);
    rowVirtualizer.scrollToIndex(0, { align: "start" });
    await loadPage(0, true, nextFilters);
  };

  const applyFilterForOpenColumn = async () => {
    const column = filterMenuColumn();
    if (!column || filterValue().trim() === "") {
      return;
    }
    // Mirror the Apply button's validation: Enter in the lower-bound input
    // must not submit a between filter with no upper bound.
    if (filterOperator() === "between" && filterValueTo().trim() === "") {
      return;
    }

    const nextFilter: FilterSpec = {
      column,
      operator: filterOperator(),
      value: filterValue(),
      value_to: filterOperator() === "between" ? filterValueTo() : undefined,
    };

    await applyFiltersAndReload([
      ...filters().filter((item) => item.column !== column),
      nextFilter,
    ]);
    setFilterMenuColumn("");
  };

  const clearFilter = async (column: string) => {
    setFilterValue("");
    setFilterValueTo("");
    await applyFiltersAndReload(filters().filter((item) => item.column !== column));
    if (filterMenuColumn() === column) {
      setFilterMenuColumn("");
    }
  };

  const ensureRangeLoaded = () => {
    const pages = new Set<number>();
    for (const item of rowVirtualizer.getVirtualItems()) {
      pages.add(Math.floor(item.index / pageSize) * pageSize);
    }
    for (const pageOffset of pages) {
      void loadPage(pageOffset);
    }
  };

  createEffect(() => {
    void sortKey();
    void filterKey();
    ensureRangeLoaded();
  });

  createEffect(() => {
    if (typeof window === "undefined") {
      return;
    }

    const syncTheme = () => {
      setTheme(detectTheme());
    };

    syncTheme();

    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const mediaHandler = () => syncTheme();
    media.addEventListener?.("change", mediaHandler);

    const observer = new MutationObserver(syncTheme);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-theme"],
    });
    if (document.body) {
      observer.observe(document.body, {
        attributes: true,
        attributeFilter: ["class", "data-theme"],
      });
    }

    onCleanup(() => {
      media.removeEventListener?.("change", mediaHandler);
      observer.disconnect();
    });
  });

  createEffect(() => {
    const element = scrollRef;
    if (!element || typeof ResizeObserver === "undefined") {
      return;
    }

    const observer = new ResizeObserver(() => {
      rowVirtualizer.measure();
      setContainerWidth(element.clientWidth);
    });
    observer.observe(element);
    setContainerWidth(element.clientWidth);

    onCleanup(() => {
      observer.disconnect();
    });
  });

  createEffect(() => {
    const active = activeRowIndex();
    if (active >= 0 && active < totalRows()) {
      const pageOffset = Math.floor(active / pageSize) * pageSize;
      void loadPage(pageOffset);
    }
  });

  createEffect(() => {
    const names = visibleColumnNames();
    if (names.length === 0) {
      setSelectedColumn("");
      return;
    }
    if (!names.includes(selectedColumn())) {
      setSelectedColumn(names[0]);
    }
  });

  createEffect(() => {
    const operators = filterMenuOperators();
    if (!operators.includes(filterOperator())) {
      setFilterOperator(operators[0] ?? "contains");
    }
  });

  createEffect(() => {
    const column = filterMenuColumn();
    if (!column) {
      return;
    }
    const existing = filters().find((item) => item.column === column);
    if (existing) {
      setFilterOperator(existing.operator);
      setFilterValue(existing.value);
      setFilterValueTo(existing.value_to ?? "");
      return;
    }

    setFilterValue("");
    setFilterValueTo("");
  });

  createEffect(() => {
    if (typeof window === "undefined") {
      return;
    }

    const onShellClick = (event: MouseEvent) => {
      const target = event.target;
      if (!(target instanceof Element)) {
        return;
      }

      if (!target.closest(".tscope-filter-popover") && !target.closest(".tscope-filter-button")) {
        setFilterMenuColumn("");
      }
      if (!target.closest(".tscope-columns-popover") && !target.closest(".tscope-columns-button")) {
        setColumnsOpen(false);
      }
    };

    const element = shellRef;
    if (element) {
      element.addEventListener("click", onShellClick);
      onCleanup(() => {
        element.removeEventListener("click", onShellClick);
      });
    }
  });

  const profileCacheKey = (column: string) => `${column}\0${filterKey()}`;
  const [describeCache, setDescribeCache] = createSignal<Map<string, DescribeColumnResponse>>(new Map());
  const [valueCountsCache, setValueCountsCache] = createSignal<Map<string, ValueCountsResponse>>(new Map());
  const [profileLoading, setProfileLoading] = createSignal(false);

  const selectedCacheKey = createMemo(() => {
    const column = selectedColumn();
    return column ? profileCacheKey(column) : "";
  });

  const fetchProfile = (column: string) => {
    const cacheKey = profileCacheKey(column);
    if (describeCache().has(cacheKey)) {
      return;
    }

    setProfileLoading(true);

    const filtersSnapshot = filterPayload();
    Promise.all([
      rpc.call<DescribeColumnResponse>("describe_column", {
        column,
        filters: filtersSnapshot,
      }),
      rpc.call<ValueCountsResponse>("value_counts", {
        column,
        limit: 12,
        filters: filtersSnapshot,
      }),
    ]).then(([describe, valueCounts]) => {
      setDescribeCache((prev) => {
        const next = new Map(prev);
        next.set(cacheKey, describe);
        return next;
      });
      setValueCountsCache((prev) => {
        const next = new Map(prev);
        next.set(cacheKey, valueCounts);
        return next;
      });
    }).catch((cause) => {
      setError(cause instanceof Error ? cause.message : String(cause));
    }).finally(() => {
      setProfileLoading(false);
    });
  };

  const describeResult = createMemo(() => {
    const key = selectedCacheKey();
    return key ? describeCache().get(key) ?? null : null;
  });

  const valueCountsResult = createMemo(() => {
    const key = selectedCacheKey();
    return key ? valueCountsCache().get(key) ?? null : null;
  });

  const visibleRows = createMemo(() =>
    rowVirtualizer.getVirtualItems().map((virtualRow) => ({
      index: virtualRow.index,
      start: virtualRow.start,
      size: virtualRow.size,
      row: rowsByIndex().get(virtualRow.index),
    })),
  );

  const handleShortcut = (event: KeyboardEvent) => {
    if (!isShortcutContextActive()) {
      return;
    }

    const target = event.target;
    if (
      target instanceof HTMLInputElement ||
      target instanceof HTMLTextAreaElement ||
      target instanceof HTMLSelectElement ||
      (target instanceof HTMLElement && target.isContentEditable)
    ) {
      return;
    }

    const moveTo = (nextIndex: number) => {
      const clamped = Math.max(0, Math.min(totalRows() - 1, nextIndex));
      setActiveRowIndex(clamped);
      rowVirtualizer.scrollToIndex(clamped, { align: "auto" });
    };

    if (event.key === "ArrowDown" || event.key === "j") {
      event.preventDefault();
      moveTo(activeRowIndex() + 1);
    } else if (event.key === "ArrowUp" || event.key === "k") {
      event.preventDefault();
      moveTo(activeRowIndex() - 1);
    } else if (event.key === "H" && event.shiftKey) {
      event.preventDefault();
      moveSelectedColumn(-1);
    } else if (event.key === "L" && event.shiftKey) {
      event.preventDefault();
      moveSelectedColumn(1);
    } else if (event.key === "ArrowLeft" || event.key === "h") {
      event.preventDefault();
      focusColumnByOffset(-1);
    } else if (event.key === "ArrowRight" || event.key === "l") {
      event.preventDefault();
      focusColumnByOffset(1);
    } else if (event.key === "PageDown") {
      event.preventDefault();
      moveTo(activeRowIndex() + Math.max(10, Math.floor((scrollRef?.clientHeight ?? 360) / 36)));
    } else if (event.key === "PageUp") {
      event.preventDefault();
      moveTo(activeRowIndex() - Math.max(10, Math.floor((scrollRef?.clientHeight ?? 360) / 36)));
    } else if (event.key === "Home" || event.key === "g") {
      event.preventDefault();
      moveTo(0);
    } else if (event.key === "End" || (event.key === "G" && event.shiftKey)) {
      event.preventDefault();
      moveTo(totalRows() - 1);
    } else if ((event.key === "]" || event.code === "BracketRight") && selectedColumn()) {
      event.preventDefault();
      void toggleSort(selectedColumn(), false, event.shiftKey);
    } else if ((event.key === "[" || event.code === "BracketLeft") && selectedColumn()) {
      event.preventDefault();
      void toggleSort(selectedColumn(), true, event.shiftKey);
    } else if (event.key === "i" && selectedColumn()) {
      event.preventDefault();
      inspectCurrentColumn();
    } else if (event.key === "d" && selectedColumn()) {
      event.preventDefault();
      hideSelectedColumn();
    } else if (event.key === "f" && selectedColumn()) {
      event.preventDefault();
      openFilterMenu(selectedColumn());
      // Focus the value input after Solid renders the popover.
      queueMicrotask(() => filterValueRef?.focus());
    } else if (event.key === "x" && selectedColumn()) {
      event.preventDefault();
      void clearFilter(selectedColumn());
    } else if (event.key === "v") {
      event.preventDefault();
      setPreviewOpen(true);
    } else if (event.key === "?") {
      event.preventDefault();
      setHelpOpen(true);
    } else if (event.key === "Escape") {
      if (filterMenuColumn()) {
        setFilterMenuColumn("");
      } else {
        setPreviewOpen(false);
        setHelpOpen(false);
      }
    }
  };

  if (initialRows) {
    resetCache(initialRows);
  }

  onCleanup(() => {
    rpc.dispose();
  });

  return (
    <div
      class="tscope-shell"
      data-theme={theme()}
      tabindex="0"
      ref={shellRef}
      onFocusIn={() => setShortcutScopeActive(true)}
      onKeyDown={handleShortcut}
      onMouseDown={focusWidget}
    >
      <div class="tscope-topbar">
        <div class="tscope-titleblock">
          <div class="tscope-eyebrow">tablescope {version}</div>
          <p>
            {new Intl.NumberFormat().format(totalRows())} rows, {visibleColumns().length}/{columns.length} columns visible
            <Show when={visibleColumns().length > maxVisibleColumns()}>
              {" "}(showing {columnWindowRange().start + 1}–{columnWindowRange().end} of {columnWindowRange().total}, use h/l to pan)
            </Show>
            , {new Intl.NumberFormat().format(loadedRowCount())} rows cached locally.
          </p>
        </div>
        <div class="tscope-topbar-actions">
          <div class="tscope-popover-wrap">
            <button
              type="button"
              class="tscope-button tscope-columns-button"
              on:mousedown={(event: MouseEvent) => {
                event.stopPropagation();
                focusWidget();
              }}
              on:click={(event: MouseEvent) => {
                event.stopPropagation();
                toggleColumnsPanel();
              }}
            >
              Columns
            </button>
            <Show when={columnsOpen()}>
              <div
                class="tscope-columns-popover"
                on:mousedown={(event: MouseEvent) => event.stopPropagation()}
              >
                <div class="tscope-popover-head">
                  <strong>Columns</strong>
                  <span>{visibleColumns().length}/{columns.length} visible</span>
                </div>
                <div class="tscope-column-list">
                  <For each={orderedColumns()}>
                    {(column, index) => (
                      <div
                        class="tscope-column-item"
                        classList={{
                          "is-hidden": column.hidden,
                          "is-drag-before": dragOver()?.index === index() && dragOver()?.edge === "before",
                          "is-drag-after": dragOver()?.index === index() && dragOver()?.edge === "after",
                        }}
                        draggable={true}
                        on:dragstart={(event: DragEvent) => {
                          setDragSource(index());
                          if (event.dataTransfer) {
                            event.dataTransfer.effectAllowed = "move";
                          }
                        }}
                        on:dragover={(event: DragEvent) => {
                          event.preventDefault();
                          if (event.dataTransfer) {
                            event.dataTransfer.dropEffect = "move";
                          }
                          const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
                          const edge = event.clientY < rect.top + rect.height / 2 ? "before" : "after";
                          setDragOver({index: index(), edge});
                        }}
                        on:dragleave={() => {
                          if (dragOver()?.index === index()) {
                            setDragOver(null);
                          }
                        }}
                        on:drop={(event: DragEvent) => {
                          event.preventDefault();
                          const from = dragSource();
                          const over = dragOver();
                          if (from !== null && over !== null) {
                            let to = over.edge === "after" ? over.index + 1 : over.index;
                            if (from < to) to -= 1;
                            if (from !== to) reorderColumn(from, to);
                          }
                          setDragSource(null);
                          setDragOver(null);
                        }}
                        on:dragend={() => {
                          setDragSource(null);
                          setDragOver(null);
                        }}
                      >
                        <span class="tscope-drag-handle">⠿</span>
                        <button
                          type="button"
                          class={`tscope-button tscope-button-ghost tscope-column-name ${selectedColumn() === column.name ? "is-active" : ""}`}
                          onClick={() => setSelectedColumn(column.name)}
                        >
                          {column.name}
                        </button>
                        <button
                          type="button"
                          class="tscope-button tscope-button-ghost"
                          onClick={() => toggleColumnVisibility(column.name)}
                        >
                          {column.hidden ? "Show" : "Hide"}
                        </button>
                      </div>
                    )}
                  </For>
                </div>
              </div>
            </Show>
          </div>
          <button
            type="button"
            class="tscope-help-button"
            title="Keyboard shortcuts"
            onClick={() => setHelpOpen(true)}
          >
            ?
          </button>
        </div>
      </div>

      <Show when={filters().length > 0}>
        <div class="tscope-filter-strip">
          <For each={filters()}>
            {(filter) => (
              <button
                type="button"
                class="tscope-filter-chip"
                onClick={() => void clearFilter(filter.column)}
              >
                {filter.column} {filter.operator} {filter.value}
                <Show when={filter.value_to}> {".."} {filter.value_to}</Show>
              </button>
            )}
          </For>
        </div>
      </Show>

      <Show when={!supportsRandomAccess}>
        <div class="tscope-banner">
          This backend can render the first page and sorted pages, but it does not expose native random-access slicing yet.
        </div>
      </Show>

      <Show when={error()}>
        <div class="tscope-banner tscope-banner-error">{error()}</div>
      </Show>

      <div class="tscope-layout">
        <section class="tscope-table-card">
          <div class="tscope-table-region" role="grid" aria-rowcount={totalRows() + 1}>
            <div class="tscope-table-header" role="row">
              <For each={table.getFlatHeaders()}>
                {(header) => {
                  const columnId = header.column.id;
                  const columnName = columnId === "__row__" ? "#" : columnId;
                  const sortItem = () => sorting().find((item) => item.id === columnId);
                  const sortIndex = () => sorting().findIndex((item) => item.id === columnId);
                  return (
                    <div
                      class="tscope-header-cell"
                      classList={{
                        "tscope-rownum": columnId === "__row__",
                        "is-selected": isSelectedColumn(columnId),
                        "is-sorted": Boolean(sortItem()),
                      }}
                      role="columnheader"
                      aria-sort={
                        sortItem() ? (sortItem()?.desc ? "descending" : "ascending") : "none"
                      }
                      data-column={columnId}
                      data-selected={isSelectedColumn(columnId) ? "true" : "false"}
                    >
                      <button
                        type="button"
                        class="tscope-header-main"
                        onMouseDown={focusWidget}
                        onClick={(event) => {
                          if (columnId === "__row__") {
                            return;
                          }
                          focusWidget();
                          if (selectedColumn() === columnId) {
                            void cycleSort(columnId, event.shiftKey);
                          } else {
                            setSelectedColumn(columnId);
                          }
                        }}
                        title={columnId === "__row__" ? "Row number" : `Select ${columnName}; click again to sort (shift-click for multi-sort)`}
                      >
                        <span class="tscope-header-label">
                          {flexRender(header.column.columnDef.header, header.getContext())}
                        </span>
                        <Show when={sortItem()}>
                          <span class="tscope-sort-indicator">
                            {sortItem()?.desc ? "↓" : "↑"}
                            <Show when={sorting().length > 1}>
                              <span class="tscope-sort-rank">{sortIndex() + 1}</span>
                            </Show>
                          </span>
                        </Show>
                      </button>
                      <Show when={columnId !== "__row__"}>
                        <button
                          type="button"
                          class="tscope-filter-button"
                          classList={{ "is-active": isColumnFiltered(columnId) }}
                          title={`Filter ${columnName}`}
                          on:mousedown={(event: MouseEvent) => {
                            event.stopPropagation();
                            focusWidget();
                          }}
                          on:click={(event: MouseEvent) => {
                            event.stopPropagation();
                            if (filterMenuColumn() === columnId) {
                              setFilterMenuColumn("");
                            } else {
                              openFilterMenu(columnId);
                            }
                          }}
                        >
                          <IconFilter />
                        </button>
                      </Show>
                      <Show when={filterMenuColumn() === columnId}>
                        <div
                          class="tscope-filter-popover"
                          on:mousedown={(event: MouseEvent) => event.stopPropagation()}
                        >
                          <div class="tscope-popover-head">
                            <strong>{columnName}</strong>
                            <button
                              type="button"
                              class="tscope-button tscope-button-ghost"
                              onClick={() => setFilterMenuColumn("")}
                            >
                              Close
                            </button>
                          </div>
                          <div class="tscope-filter-form">
                            <select
                              value={filterOperator()}
                              onInput={(event) =>
                                setFilterOperator(event.currentTarget.value as FilterOperator)
                              }
                            >
                              <For each={filterMenuOperators()}>
                                {(operator) => <option value={operator}>{operatorLabel(operator, filterMenuColumnMeta())}</option>}
                              </For>
                            </select>
                            <input
                              ref={(el: HTMLInputElement) => { filterValueRef = el; }}
                              type={filterInputType(filterMenuColumnMeta())}
                              value={filterValue()}
                              onInput={(event) => setFilterValue(event.currentTarget.value)}
                              onKeyDown={(event) => {
                                if (event.key === "Enter") {
                                  event.preventDefault();
                                  void applyFilterForOpenColumn();
                                  focusWidget();
                                } else if (event.key === "Escape") {
                                  event.preventDefault();
                                  setFilterMenuColumn("");
                                  focusWidget();
                                }
                              }}
                              placeholder={filterPlaceholder(filterMenuColumnMeta(), filterOperator() === "between" ? "lower" : "value")}
                            />
                            <Show when={filterOperator() === "between"}>
                              <input
                                type={filterInputType(filterMenuColumnMeta())}
                                value={filterValueTo()}
                                onInput={(event) => setFilterValueTo(event.currentTarget.value)}
                                onKeyDown={(event) => {
                                  if (event.key === "Enter") {
                                    event.preventDefault();
                                    void applyFilterForOpenColumn();
                                    focusWidget();
                                  } else if (event.key === "Escape") {
                                    event.preventDefault();
                                    setFilterMenuColumn("");
                                    focusWidget();
                                  }
                                }}
                                placeholder={filterPlaceholder(filterMenuColumnMeta(), "upper")}
                              />
                            </Show>
                            <div class="tscope-filter-actions">
                              <button
                                type="button"
                                class="tscope-button"
                                disabled={
                                  !filterMenuColumn() ||
                                  filterValue().trim() === "" ||
                                  (filterOperator() === "between" && filterValueTo().trim() === "")
                                }
                                onClick={() => void applyFilterForOpenColumn()}
                              >
                                Apply
                              </button>
                              <button
                                type="button"
                                class="tscope-button tscope-button-ghost"
                                disabled={!isColumnFiltered(columnId)}
                                onClick={() => void clearFilter(columnId)}
                              >
                                Clear
                              </button>
                            </div>
                          </div>
                        </div>
                      </Show>
                    </div>
                  );
                }}
              </For>
            </div>

            <div class="tscope-table-body-shell" role="presentation">
              <div class="tscope-table-body" ref={scrollRef} role="rowgroup">
                <div
                  role="presentation"
                  style={{ height: `${rowVirtualizer.getTotalSize()}px`, position: "relative" }}
                >
                  <For each={visibleRows()}>
                    {(entry) => (
                      <div
                        class={`tscope-row ${entry.index === activeRowIndex() ? "is-active" : ""}`}
                        role="row"
                        aria-rowindex={entry.index + 2}
                        style={{
                          transform: `translateY(${entry.start}px)`,
                          height: `${entry.size}px`,
                        }}
                        onMouseDown={focusWidget}
                        onClick={() => {
                          focusWidget();
                          setActiveRowIndex(entry.index);
                        }}
                      >
                        <For each={columnDefs()}>
                          {(columnDef) => {
                            const columnId = String(columnDef.id);
                            const dtype = (columnDef as { meta?: ColumnMeta }).meta?.dtype;
                            const rawValue =
                              columnId === "__row__"
                                ? entry.index + 1
                                : entry.row?.[columnId];
                            return (
                              <div
                                class="tscope-cell"
                                classList={{
                                  "tscope-rownum": columnId === "__row__",
                                  "is-selected": isSelectedColumn(columnId),
                                }}
                                role="gridcell"
                                data-column={columnId}
                                data-selected={isSelectedColumn(columnId) ? "true" : "false"}
                                title={entry.row ? formatValue(rawValue, dtype) : "Loading"}
                                onMouseDown={focusWidget}
                                onClick={() => {
                                  focusWidget();
                                  if (columnId !== "__row__") {
                                    setSelectedColumn(columnId);
                                  }
                                }}
                              >
                                <Show when={columnId === "__row__" && entry.row}>
                                  <button
                                    type="button"
                                    class="tscope-row-preview-button"
                                    title={`Preview row ${entry.index + 1}`}
                                    onMouseDown={(event) => {
                                      event.stopPropagation();
                                      focusWidget();
                                    }}
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      focusWidget();
                                      setActiveRowIndex(entry.index);
                                      setPreviewOpen(true);
                                    }}
                                  >
                                    <IconEye />
                                  </button>
                                </Show>
                                <Show
                                  when={entry.row}
                                  fallback={<span class="tscope-skeleton" />}
                                >
                                  {columnId === "__row__" ? (
                                    rawValue as string | number
                                  ) : (
                                    formatValue(rawValue, dtype)
                                  )}
                                </Show>
                              </div>
                            );
                          }}
                        </For>
                      </div>
                    )}
                  </For>
                </div>
              </div>
            </div>
          </div>
        </section>

        <aside class="tscope-sidebar">
          <div class="tscope-panel">
            <div class="tscope-panel-eyebrow">Column profile</div>
            <div class="tscope-panel-head">
              <div>
                <h2>{selectedColumn() || "No column selected"}</h2>
                <Show when={columnByName().get(selectedColumn())}>
                  {(meta) => (
                    <div class="tscope-muted">
                      <code>{meta().dtype}</code>
                    </div>
                  )}
                </Show>
              </div>
              <button
                type="button"
                class="tscope-button"
                disabled={!selectedColumn()}
                onClick={inspectCurrentColumn}
              >
                Inspect
              </button>
            </div>
            <Show when={describeResult()} fallback={<div class="tscope-muted">{profileLoading() ? "Loading profile…" : "Press i to load."}</div>}>
                {(profile) => (
                  <dl class="tscope-stats">
                    <For each={Object.entries(profile().stats)}>
                      {([key, value]) => (
                        <>
                          <dt>{key.replaceAll("_", " ")}</dt>
                          <dd>{formatValue(value)}</dd>
                        </>
                      )}
                    </For>
                  </dl>
                )}
              </Show>
          </div>

          <div class="tscope-panel">
            <div class="tscope-panel-eyebrow">Top values</div>
            <Show when={valueCountsResult()} fallback={<div class="tscope-muted">{profileLoading() ? "Loading frequencies…" : "Press i to load."}</div>}>
                {(response) => (
                  <div class="tscope-bars">
                    <For each={response().values}>
                      {(entry) => {
                        const value = entry[response().column];
                        const count = Number(entry.count ?? 0);
                        const maxCount = Math.max(
                          1,
                          ...response().values.map((item) => Number(item.count ?? 0)),
                        );
                        return (
                          <div class="tscope-bar-row">
                            <div class="tscope-bar-label">{formatValue(value)}</div>
                            <div class="tscope-bar-track">
                              <div
                                class="tscope-bar-fill"
                                style={{ width: `${(count / maxCount) * 100}%` }}
                              />
                            </div>
                            <div class="tscope-bar-value">{new Intl.NumberFormat().format(count)}</div>
                          </div>
                        );
                      }}
                    </For>
                  </div>
                )}
              </Show>
          </div>
        </aside>
      </div>

      <Show when={previewOpen()}>
        <div class="tscope-preview-overlay" onClick={() => setPreviewOpen(false)}>
          <div class="tscope-preview-panel" onClick={(event) => event.stopPropagation()}>
            <div class="tscope-panel-head">
              <div>
                <div class="tscope-panel-eyebrow">Row preview</div>
                <h2>Row {new Intl.NumberFormat().format(activeRowIndex() + 1)}</h2>
              </div>
              <button
                type="button"
                class="tscope-button"
                onClick={() => setPreviewOpen(false)}
              >
                Close
              </button>
            </div>
            <Show when={activeRow()} fallback={<div class="tscope-muted">Scroll or select a loaded row to preview it.</div>}>
              <div class="tscope-row-preview">
                <For each={previewFields()}>
                  {(field) => (
                    <div class="tscope-field-card">
                      <div class="tscope-field-header">
                        <strong>{field.name}</strong>
                        <span>{field.dtype}</span>
                      </div>
                      <div class="tscope-field-value">{formatPreviewValue(field.value)}</div>
                    </div>
                  )}
                </For>
              </div>
            </Show>
          </div>
        </div>
      </Show>

      <Show when={helpOpen()}>
        <div class="tscope-preview-overlay" onClick={() => setHelpOpen(false)}>
          <div class="tscope-help-panel" onClick={(event) => event.stopPropagation()}>
            <div class="tscope-panel-head">
              <div>
                <div class="tscope-panel-eyebrow">Shortcuts</div>
                <h2>Keyboard shortcuts</h2>
              </div>
              <button
                type="button"
                class="tscope-button"
                onClick={() => setHelpOpen(false)}
              >
                Close
              </button>
            </div>
            <dl class="tscope-shortcut-list">
              <dt>j / k</dt>
              <dd>Move active row</dd>
              <dt>h / l</dt>
              <dd>Move active column</dd>
              <dt>Shift + h / l</dt>
              <dd>Reorder active column left / right</dd>
              <dt>[ / ]</dt>
              <dd>Sort desc / asc (toggle off if already set)</dd>
              <dt>Shift + [ / ]</dt>
              <dd>Multi-sort: add column to existing sort</dd>
              <dt>d</dt>
              <dd>Hide active column</dd>
              <dt>i</dt>
              <dd>Load stats for active column</dd>
              <dt>v</dt>
              <dd>Open row preview</dd>
              <dt>f</dt>
              <dd>Open filter for active column</dd>
              <dt>x</dt>
              <dd>Clear filter on active column</dd>
              <dt>Enter</dt>
              <dd>Apply filter (when filter input focused)</dd>
              <dt>Escape</dt>
              <dd>Close filter / popover</dd>
              <dt>Home / End</dt>
              <dd>Jump to table bounds</dd>
              <dt>PgUp / PgDn</dt>
              <dd>Jump by viewport</dd>
            </dl>
          </div>
        </div>
      </Show>
    </div>
  );
}

export default {
  render({ model, el }: { model: AnyModel; el: HTMLElement }) {
    const dispose = render(() => <App model={model} />, el);
    return () => dispose();
  },
};
