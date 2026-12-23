import { useCallback, useEffect, useRef, useState } from "react";
import { settings } from "./settings";

export type CallKind = "sql" | "http" | "llm";

export interface RequestSummary {
  id: number;
  request_id: string;
  method: string;
  path: string;
  route: string | null;
  status_code: number | null;
  duration_ms: number;
  created_at: string;
}

export interface RequestRow extends RequestSummary {
  exception: string | null;
  calls: number;
  repeats: number;
  strip: [kind: CallKind, startMs: number, durationMs: number][];
}

export interface Call {
  kind: CallKind;
  label: string;
  signature: string;
  start_ms: number;
  duration_ms: number;
  source: string | null;
  error: string | null;
  detail: {
    parameters?: string[] | Record<string, string>;
    parameter_sets?: number;
    rows?: number;
    url?: string;
    status?: number;
    model?: string;
    host?: string;
    tokens_in?: number;
    tokens_out?: number;
  };
}

export interface Log {
  id: number;
  request_id: string | null;
  level: string;
  logger: string;
  message: string;
  source: string | null;
  traceback: string | null;
  created_at: string;
}

export interface Task {
  id: number;
  request_id: string | null;
  name: string;
  status: "running" | "completed" | "failed";
  duration_ms: number;
  error: string | null;
  created_at: string;
}

export interface RequestDetail extends RequestSummary {
  trace_id: string | null;
  url: string;
  client_ip: string;
  query_params: Record<string, string> | null;
  headers: Record<string, string>;
  body: string | null;
  response_headers: Record<string, string>;
  response_body: string | null;
  exception: {
    type: string;
    message: string;
    source: string | null;
    function: string | null;
    code: [line: number, text: string][];
    traceback: string;
  } | null;
  calls: Call[];
  repeats: Record<string, number>;
  logs: Log[];
  tasks: Task[];
}

export interface Issue {
  id: string;
  kind: "exception" | "repeated_call" | "slow_query";
  title: string;
  message: string | null;
  source: string | null;
  signature: string | null;
  count: number;
  worst: number;
  last_seen: string;
  endpoints: string[];
  requests: RequestSummary[];
}

export interface Endpoint {
  method: string;
  route: string | null;
  count: number;
  errors: number;
  p50_ms: number;
  p95_ms: number;
  max_ms: number;
  total_ms: number;
  spent_ms: Partial<Record<CallKind, number>>;
  last_seen: string;
}

export interface CallGroup {
  signature: string;
  label: string;
  source: string | null;
  count: number;
  requests: number;
  errors: number;
  total_ms: number;
  avg_ms: number;
  max_ms: number;
  repeats: number;
  slow: boolean;
  tokens_in?: number;
  tokens_out?: number;
}

export interface CallDetail {
  signature: string;
  kind: CallKind;
  label: string;
  count: number;
  p50_ms: number;
  p95_ms: number;
  max_ms: number;
  sources: { source: string; count: number }[];
  requests: RequestSummary[];
}

export interface Overview {
  requests: number;
  issues: number;
  tasks: number;
}

interface Page<Item> {
  items: Item[];
  has_more: boolean;
  newest_id: number;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The server understood the question and will not answer it differently next time. */
export function isRejected(error?: Error): boolean {
  return error instanceof ApiError && error.status >= 400 && error.status < 500;
}

export async function callApi<Result>(path: string, method = "GET"): Promise<Result> {
  const response = await fetch(`${settings.basePath}api/${path}`, { method });
  if (!response.ok) {
    const answer = await response.json().catch(() => null);
    throw new ApiError(response.status, String(answer?.detail ?? response.statusText));
  }
  return response.json();
}

export function query(path: string, params: Record<string, string | number | undefined>): string {
  const given = Object.entries(params).filter(([, value]) => value !== undefined && value !== "");
  return given.length
    ? `${path}?${new URLSearchParams(given.map(([name, value]) => [name, String(value)]))}`
    : path;
}

/** Run `load` every so often, one at a time, not while the page is hidden or `ms` is null. */
function usePolling(load: () => Promise<void>, ms: number | null): void {
  const latest = useRef(load);
  latest.current = load;
  const waiting = useRef(false);
  useEffect(() => {
    if (ms === null) return;
    const timer = setInterval(async () => {
      if (document.hidden || waiting.current) return;
      waiting.current = true;
      await latest.current();
      waiting.current = false;
    }, ms);
    return () => clearInterval(timer);
  }, [ms]);
}

export interface Loaded<Data> {
  data?: Data;
  error?: Error;
  /** False while `data` still belongs to the previous path. */
  current: boolean;
  reload: () => void;
}

/** Load a resource, and load it again every `refreshMs`. */
export function useApi<Data>(path: string, refreshMs: number | null = null): Loaded<Data> {
  const [state, setState] = useState<{ path?: string; data?: Data; error?: Error }>({});
  const wanted = useRef(path);
  wanted.current = path;

  const load = useCallback(async () => {
    try {
      const data = await callApi<Data>(path);
      if (wanted.current === path) setState({ path, data });
    } catch (error) {
      if (wanted.current !== path) return;
      setState((old) => ({
        path,
        data: old.path === path ? old.data : undefined,
        error: error as Error,
      }));
    }
  }, [path]);
  const reload = useCallback(() => void load(), [load]);

  useEffect(reload, [reload]);
  usePolling(load, isRejected(state.error) ? null : refreshMs);
  return { data: state.data, error: state.error, current: state.path === path, reload };
}

export const LIVE_MS = 1500;

const PAGE_SIZE = 100;
const MAX_ITEMS = 1000;
/** So many items are read again, as background tasks add to a request after its response. */
const UNSETTLED_ITEMS = 20;

export interface Feed<Item> {
  items?: Item[];
  error?: Error;
  hasMore: boolean;
  /** IDs up to this one were there before the feed went live. */
  seenId: number;
  loadOlder: () => void;
  reload: () => void;
  /** Call it when the pointer moves over the list. */
  onPointerMove: () => void;
}

const AIMING_MS = 800;

/** A list, newest first, that new items join while `live`. */
export function useFeed<Item extends { id: number }>(
  path: string,
  params: Record<string, string>,
  live: boolean,
): Feed<Item> {
  const url = query(path, { ...params, limit: PAGE_SIZE });
  const [state, setState] = useState<{
    url?: string;
    items?: Item[];
    error?: Error;
    hasMore: boolean;
    seenId: number;
  }>({ hasMore: false, seenId: 0 });
  const wanted = useRef(url);
  wanted.current = url;
  const pointerMoved = useRef(0);

  const load = useCallback(
    async (extra: string, apply: (page: Page<Item>) => void) => {
      try {
        const page = await callApi<Page<Item>>(url + extra);
        if (wanted.current === url) apply(page);
      } catch (error) {
        if (wanted.current === url) setState((old) => ({ ...old, url, error: error as Error }));
      }
    },
    [url],
  );

  const reload = useCallback(() => {
    void load("", (page) =>
      setState({
        url,
        items: page.items,
        hasMore: page.has_more,
        seenId: page.items[0]?.id ?? 0,
      }),
    );
  }, [load, url]);

  useEffect(reload, [reload]);

  const newest = state.items?.[0]?.id ?? 0;
  const settled = state.items?.[UNSETTLED_ITEMS]?.id ?? 0;
  usePolling(
    async () => {
      if (!state.items) return reload();
      // New items would move the one that someone is about to click.
      if (Date.now() - pointerMoved.current < AIMING_MS) return;
      await load(`&after_id=${settled}`, (page) => {
        // The data was cleared, the app restarted, or too much happened to catch up on.
        if (page.newest_id < newest || page.has_more) return reload();
        setState((old) => {
          const known = old.items ?? [];
          const unsettled = known.filter((item) => item.id > settled);
          if (!old.error && JSON.stringify(unsettled) === JSON.stringify(page.items)) return old;
          const items = [...page.items, ...known.slice(unsettled.length)];
          return {
            ...old,
            error: undefined,
            items: items.slice(0, MAX_ITEMS),
            hasMore: old.hasMore || items.length > MAX_ITEMS,
          };
        });
      });
    },
    // A filter that is wrong stays wrong until it is changed.
    live && state.url === url && !isRejected(state.error) ? LIVE_MS : null,
  );

  const loadOlder = () => {
    const oldest = state.items?.at(-1);
    if (!oldest) return;
    void load(`&before_id=${oldest.id}`, (page) =>
      setState((old) => ({
        ...old,
        items: [...(old.items ?? []), ...page.items.filter((item) => item.id < oldest.id)],
        hasMore: page.has_more,
      })),
    );
  };

  const onPointerMove = useCallback(() => {
    pointerMoved.current = Date.now();
  }, []);

  return { ...state, loadOlder, reload, onPointerMove };
}
