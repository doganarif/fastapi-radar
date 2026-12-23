import { ReactNode, useEffect, useId, useRef, useState } from "react";
import { CallKind } from "../api";
import { useText } from "../text";

export function Status({ code }: { code: number | null }) {
  const t = useText();
  if (code === null) return <span className="bad">{t.noAnswer}</span>;
  return <span className={code >= 500 ? "bad" : code >= 400 ? "warn" : undefined}>{code}</span>;
}

export function Key() {
  const t = useText();
  return (
    <div className="key">
      {(["sql", "http", "llm", "app"] as const).map((kind) => (
        <span key={kind}>
          <i className={kind} />
          {t.kinds[kind]}
        </span>
      ))}
    </div>
  );
}

/** Where the time of a request went, in one line. What no call covers is the app's own code. */
export function Strip({
  segments,
  total,
}: {
  segments: [kind: CallKind, start: number, duration: number][];
  total: number;
}) {
  const share = (ms: number) => `${total ? Math.min(100, (ms / total) * 100) : 0}%`;
  return (
    <span className="strip" aria-hidden="true">
      {segments.map(([kind, start, duration], index) => (
        <i key={index} className={kind} style={{ left: share(start), width: share(duration) }} />
      ))}
    </span>
  );
}

export function Empty({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty">
      <p>{title}</p>
      {hint && <p>{hint}</p>}
    </div>
  );
}

export function Failure({ message, onRetry }: { message: string; onRetry?: () => void }) {
  const t = useText();
  return (
    <div className="empty" role="alert">
      <p>{message}</p>
      {onRetry && (
        <button className="button" onClick={onRetry}>
          {t.tryAgain}
        </button>
      )}
    </div>
  );
}

/** Appears only when loading takes long enough to notice. */
export function Loading({ rows = 8 }: { rows?: number }) {
  const t = useText();
  return (
    <div className="loading" role="status" aria-label={t.loading}>
      {Array.from({ length: rows }, (_, index) => (
        <i key={index} />
      ))}
    </div>
  );
}

/** Code or data, with JSON laid out for reading. */
export function Code({ children }: { children: string }) {
  return (
    <pre className="code" tabIndex={0}>
      <code>{children}</code>
    </pre>
  );
}

export function readable(body: string): string {
  try {
    return JSON.stringify(JSON.parse(body), null, 2);
  } catch {
    return body;
  }
}

async function copyText(text: Promise<string>): Promise<void> {
  if (navigator.clipboard && "ClipboardItem" in window) {
    // Safari only allows copying during the click, so the text is handed over as a promise.
    const blob = text.then((value) => new Blob([value], { type: "text/plain" }));
    return navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
  }
  // Without HTTPS or localhost there is no clipboard API.
  const area = document.createElement("textarea");
  area.value = await text;
  document.body.append(area);
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  if (!copied) throw new Error("copy was refused");
}

export function CopyButton({
  text,
  label,
  className = "button",
  shortcut,
}: {
  text: () => Promise<string>;
  label: string;
  className?: string;
  shortcut?: string;
}) {
  const t = useText();
  const [result, setResult] = useState<"copied" | "failed">();
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!result) return;
    const timer = setTimeout(() => setResult(undefined), 1600);
    return () => clearTimeout(timer);
  }, [result]);
  useShortcut(shortcut, () => button.current?.click());

  const copy = () =>
    copyText(text()).then(
      () => setResult("copied"),
      () => setResult("failed"),
    );
  const shown = result === "copied" ? t.copied : result === "failed" ? t.copyFailed : label;
  return (
    <button ref={button} className={className} onClick={copy}>
      <Swap shown={shown} texts={[label, t.copied, t.copyFailed]} />
    </button>
  );
}

/** One of several labels, in a space that fits all of them, so nothing around it moves. */
export function Swap({ shown, texts }: { shown: string; texts: string[] }) {
  return (
    <span className="swap" aria-live="polite">
      {texts.map((text) => (
        <span key={text} aria-hidden={text !== shown}>
          {text}
        </span>
      ))}
    </span>
  );
}

/** Ask once more before doing something that cannot be undone. */
export function ConfirmButton({
  label,
  question,
  busy,
  confirm = true,
  onConfirm,
}: {
  label: string;
  question: string;
  busy?: string;
  confirm?: boolean;
  onConfirm: () => Promise<void>;
}) {
  const [state, setState] = useState<"idle" | "asking" | "busy">("idle");

  useEffect(() => {
    if (state !== "asking") return;
    const timer = setTimeout(() => setState("idle"), 4000);
    return () => clearTimeout(timer);
  }, [state]);

  const press = () => {
    if (confirm && state === "idle") return setState("asking");
    setState("busy");
    void onConfirm().finally(() => setState("idle"));
  };
  const shown = state === "asking" ? question : state === "busy" && busy ? busy : label;
  return (
    <button
      className={state === "asking" ? "button asking" : "button"}
      disabled={state === "busy"}
      onClick={press}
    >
      <span aria-live="polite">{shown}</span>
    </button>
  );
}

/** Run something when a key is pressed, unless someone is typing or a dialog is open. */
export function useShortcut(key: string | string[] | undefined, run: (key: string) => void): void {
  const latest = useRef(run);
  latest.current = run;
  const keys = [key ?? []].flat().join(" ");
  useEffect(() => {
    if (!keys) return;
    const onKey = (event: KeyboardEvent) => {
      const typing = event.target instanceof Element && event.target.closest("input, select, textarea");
      if (typing || event.metaKey || event.ctrlKey || event.altKey) return;
      if (document.querySelector("dialog[open], :popover-open")) return;
      if (!keys.split(" ").includes(event.key)) return;
      event.preventDefault();
      latest.current(event.key);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [keys]);
}

/** A few options, all visible, of which one is chosen. */
export function Choice<Value extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: Record<Value, string>;
  value: Value;
  onChange: (value: Value) => void;
}) {
  const name = useId();
  return (
    <div className="choice" role="radiogroup" aria-label={label}>
      {(Object.keys(options) as Value[]).map((option) => (
        <label key={option}>
          <input
            type="radio"
            name={name}
            checked={option === value}
            onChange={() => onChange(option)}
          />
          <span>{options[option]}</span>
        </label>
      ))}
    </div>
  );
}

export function Search({
  value,
  onChange,
  label,
  placeholder,
  invalid,
  children,
}: {
  value: string;
  onChange: (value: string) => void;
  label: string;
  placeholder: string;
  invalid?: boolean;
  children?: ReactNode;
}) {
  const t = useText();
  const input = useRef<HTMLInputElement>(null);
  useShortcut("/", () => input.current?.focus());
  return (
    <div className="search">
      <input
        ref={input}
        value={value}
        aria-label={label}
        aria-invalid={invalid}
        placeholder={placeholder}
        spellCheck={false}
        autoComplete="off"
        autoCapitalize="off"
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => event.key === "Escape" && event.currentTarget.blur()}
      />
      {value && (
        <button aria-label={t.clearFilter} onClick={() => onChange("")}>
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="m4.5 4.5 7 7m0-7-7 7" />
          </svg>
        </button>
      )}
      {children}
    </div>
  );
}

/** Two panes: a list, and the item that is selected in it. Narrow screens show one at a time. */
export function Split({
  list,
  detail,
  open,
}: {
  list: ReactNode;
  detail: ReactNode;
  open: boolean;
}) {
  return (
    <div className={open ? "split open" : "split"}>
      <div className="pane">{list}</div>
      <div className="pane detail">{detail}</div>
    </div>
  );
}

