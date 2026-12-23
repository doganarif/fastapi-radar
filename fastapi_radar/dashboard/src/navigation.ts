import { MouseEvent, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { settings } from "./settings";

export const PAGES = ["requests", "issues", "endpoints", "calls", "logs", "tasks"] as const;
export type Page = (typeof PAGES)[number];

export interface Place {
  page: Page;
  id?: string;
  params: URLSearchParams;
}

const listeners = new Set<() => void>();
const notify = () => listeners.forEach((listener) => listener());
window.addEventListener("popstate", notify);

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The address of a place, below wherever Radar is mounted. */
export function address(page: Page, id?: string, params: Record<string, string> = {}): string {
  const given = Object.entries(params).filter(([, value]) => value);
  const search = given.length ? `?${new URLSearchParams(given)}` : "";
  return `${settings.basePath}${page}${id ? `/${encodeURIComponent(id)}` : ""}${search}`;
}

export function goTo(url: string, { replace = false } = {}): void {
  history[replace ? "replaceState" : "pushState"](null, "", url);
  notify();
}

/** Follow a link inside the page, and leave "open in a new tab" to the browser. */
export function follow(event: MouseEvent<HTMLAnchorElement>): void {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button) return;
  event.preventDefault();
  goTo(event.currentTarget.href);
}

export function usePlace(): Place {
  const url = useSyncExternalStore(subscribe, () => location.pathname + location.search);
  const { pathname, search } = new URL(url, location.origin);
  const [page = "", id] = pathname.slice(settings.basePath.length).split("/");
  return {
    page: PAGES.find((name) => name === page) ?? "requests",
    id: id ? decodeURIComponent(id) : undefined,
    params: new URLSearchParams(search),
  };
}

/** A text field whose value lives in the address, so it can be linked to and survives a reload. */
export function useTyped(value: string, urlFor: (text: string) => string) {
  const [draft, setDraft] = useState(value);
  const last = useRef(value);
  const latestUrlFor = useRef(urlFor);
  latestUrlFor.current = urlFor;

  useEffect(() => {
    if (value === last.current) return;
    last.current = value;
    setDraft(value);
  }, [value]);
  useEffect(() => {
    const text = draft.trim();
    if (text === last.current) return;
    const timer = setTimeout(() => {
      last.current = text;
      goTo(latestUrlFor.current(text), { replace: true });
    }, 200);
    return () => clearTimeout(timer);
  }, [draft]);
  return [draft, setDraft] as const;
}
