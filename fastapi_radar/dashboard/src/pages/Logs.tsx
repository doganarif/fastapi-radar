import { useMemo } from "react";
import { Log, useFeed } from "../api";
import { Code, Empty, Failure, Loading, Search } from "../components/common";
import { Level } from "../components/RequestView";
import { Place, address, follow, goTo, useTyped } from "../navigation";
import { formatTime, useText } from "../text";

const LEVELS = ["INFO", "WARNING", "ERROR"];

/** Logs are stored when their request ends, so those of parallel requests arrive mixed up. */
const byTime = (logs: Log[]) =>
  logs.toSorted((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));

export function Logs({ place, live }: { place: Place; live: boolean }) {
  const t = useText();
  const level = place.params.get("level") ?? "";
  const search = place.params.get("search") ?? "";
  const [draft, setDraft] = useTyped(search, (text) =>
    address("logs", undefined, { level, search: text }),
  );
  const { items, error, seenId, hasMore, loadOlder, reload, onPointerMove } = useFeed<Log>(
    "logs",
    useMemo(() => ({ level, search }), [level, search]),
    live,
  );
  return (
    <div className="page">
      <div className="toolbar">
        <Search
          value={draft}
          onChange={setDraft}
          label={t.searchLogs}
          placeholder={t.searchLogs}
        />
        <select
          aria-label={t.logLevel}
          value={level}
          onChange={(event) => goTo(address("logs", undefined, { level: event.target.value, search }))}
        >
          <option value="">{t.allLevels}</option>
          {LEVELS.map((name) => (
            <option key={name} value={name}>
              {t.andAbove(name)}
            </option>
          ))}
        </select>
      </div>
      {error && items && (
        <p className="notice" role="alert">
          {t.offline}
        </p>
      )}
      {!items ? (
        error ? (
          <Failure message={t.loadFailed} onRetry={reload} />
        ) : (
          <Loading rows={14} />
        )
      ) : items.length === 0 ? (
        level || search ? (
          <Empty title={t.noLogsMatch} />
        ) : (
          <Empty title={t.noLogs} hint={t.noLogsHint} />
        )
      ) : (
        <div className="scroll">
          <ol className="records" onPointerMove={onPointerMove}>
            {byTime(items).map((log) => (
              <li key={log.id} className={log.id > seenId ? "new" : undefined}>
                <time dateTime={log.created_at}>{formatTime(log.created_at, true)}</time>
                <Level name={log.level} />
                <div>
                  <p>{log.message}</p>
                  {log.traceback && (
                    <details>
                      <summary>{t.traceback}</summary>
                      <Code>{log.traceback}</Code>
                    </details>
                  )}
                </div>
                <span className="origin">{log.source ?? log.logger}</span>
                {log.request_id && (
                  <a href={address("requests", log.request_id)} onClick={follow}>
                    {t.openRequest}
                  </a>
                )}
              </li>
            ))}
          </ol>
          {hasMore && (
            <button className="button more" onClick={loadOlder}>
              {t.loadOlder}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
