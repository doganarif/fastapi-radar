import { useMemo, useRef, useState } from "react";
import { RequestRow, isRejected, useFeed } from "../api";
import {
  Empty,
  Failure,
  Key,
  Loading,
  Search,
  Split,
  Status,
  Strip,
  useShortcut,
} from "../components/common";
import { RequestView } from "../components/RequestView";
import { Place, address, follow, goTo, useTyped } from "../navigation";
import { formatMs, formatTime, useText } from "../text";

export function Requests({ place, live }: { place: Place; live: boolean }) {
  const t = useText();
  const filter = place.params.get("filter") ?? "";
  const [draft, setDraft] = useTyped(filter, (text) =>
    address("requests", place.id, { filter: text }),
  );
  const list = useRef<HTMLOListElement>(null);

  const feed = useFeed<RequestRow>("requests", useMemo(() => ({ filter }), [filter]), live);
  const { items } = feed;

  // Without a choice in the address, open the last failure, or else the newest request.
  const [opened, setOpened] = useState<string>();
  if (!place.id && !opened && items?.length) {
    setOpened((items.find((item) => item.exception) ?? items[0]!).request_id);
  }
  const selected = place.id ?? opened;

  const open = (id: string) => goTo(address("requests", id, { filter }));
  useShortcut(["j", "k", "ArrowDown", "ArrowUp"], (key) => {
    if (!items?.length) return;
    const step = key === "j" || key === "ArrowDown" ? 1 : -1;
    const index = items.findIndex((item) => item.request_id === selected);
    const next = items[Math.min(items.length - 1, Math.max(0, index + step))]!;
    open(next.request_id);
    list.current
      ?.querySelector(`[data-id="${CSS.escape(next.request_id)}"]`)
      ?.scrollIntoView({ block: "nearest" });
  });

  const wrongFilter = isRejected(feed.error);
  return (
    <Split
      open={Boolean(place.id)}
      list={
        <>
          <div className="toolbar">
            <Search
              value={draft}
              onChange={setDraft}
              label={t.filterLabel}
              placeholder={t.filterPlaceholder}
              invalid={wrongFilter}
            >
              <button aria-label={t.filterHelp} popoverTarget="filter-help">
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M6 6.2a2 2 0 1 1 2.6 1.9c-.4.2-.6.5-.6 1v.3M8 11.8v.1" />
                </svg>
              </button>
              <div id="filter-help" popover="auto" className="popover">
                <dl>
                  {t.filterExamples.map(([example, meaning]) => (
                    <div key={example}>
                      <dt>
                        <code>{example}</code>
                      </dt>
                      <dd>{meaning}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            </Search>
            <Key />
          </div>
          {feed.error && (
            <p className="notice" role="alert">
              {wrongFilter ? t.wrongFilter(feed.error.message) : t.offline}
            </p>
          )}
          {!items ? (
            feed.error && !wrongFilter ? (
              <Failure message={t.loadFailed} onRetry={feed.reload} />
            ) : (
              !feed.error && <Loading rows={14} />
            )
          ) : items.length === 0 ? (
            <Empty
              title={filter ? t.noMatch : t.noRequests}
              hint={filter ? undefined : t.noRequestsHint}
            />
          ) : (
            <div className="scroll">
              <ol className="rows" ref={list} onPointerMove={feed.onPointerMove}>
                {items.map((item) => (
                  <li key={item.id} className={item.id > feed.seenId ? "new" : undefined}>
                    <Row item={item} selected={item.request_id === selected} filter={filter} />
                  </li>
                ))}
              </ol>
              {feed.hasMore && (
                <button className="button more" onClick={feed.loadOlder}>
                  {t.loadOlder}
                </button>
              )}
            </div>
          )}
        </>
      }
      detail={
        selected ? (
          <>
            <Back href={address("requests", undefined, { filter })} />
            <RequestView id={selected} live={live} />
          </>
        ) : (
          items && items.length > 0 && <Empty title={t.selectRequest} />
        )
      }
    />
  );
}

function Row({ item, selected, filter }: { item: RequestRow; selected: boolean; filter: string }) {
  return (
    <a
      className="row"
      data-id={item.request_id}
      href={address("requests", item.request_id, { filter })}
      aria-current={selected || undefined}
      onClick={follow}
    >
      <time dateTime={item.created_at}>{formatTime(item.created_at)}</time>
      <span className="method">{item.method}</span>
      <span className="path" title={item.path}>
        <code>{item.path}</code> {item.exception && <span className="bad">{item.exception}</span>}
      </span>
      <Strip segments={item.strip} total={item.duration_ms} />
      <span className="number">
        <Status code={item.status_code} />
      </span>
      <span className="number">{formatMs(item.duration_ms)}</span>
    </a>
  );
}

/** Narrow screens show the detail alone; this leads back to the list. */
export function Back({ href }: { href: string }) {
  const t = useText();
  return (
    <a className="back" href={href} onClick={follow}>
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M9.5 3.5 5 8l4.5 4.5" />
      </svg>
      {t.back}
    </a>
  );
}
