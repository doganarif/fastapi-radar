import { CallDetail, CallGroup, CallKind, isRejected, query, useApi } from "../api";
import { Choice, Code, Empty, Failure, Loading, Split } from "../components/common";
import { RequestList } from "../components/RequestList";
import { Column, Table } from "../components/Table";
import { Place, address, follow, goTo } from "../navigation";
import { formatMs, useText } from "../text";
import { Back } from "./Requests";

const KINDS: CallKind[] = ["sql", "http", "llm"];

export function Calls({ place, live }: { place: Place; live: boolean }) {
  const t = useText();
  const kind = KINDS.find((name) => name === place.params.get("kind")) ?? "sql";
  const { data, error, current, reload } = useApi<CallGroup[]>(
    query("calls", { kind }),
    live ? 5000 : null,
  );
  const groups = current ? data : undefined;
  const selected = place.id ?? groups?.[0]?.signature;

  const columns: Column<CallGroup>[] = [
    {
      name: { sql: t.columns.query, http: t.columns.address, llm: t.columns.model }[kind],
      value: (group) => group.label,
      show: (group) => <code>{group.label}</code>,
      wide: true,
    },
    { name: t.columns.count, value: (group) => group.count },
    ...(groups?.some((group) => group.repeats)
      ? [
          {
            name: t.columns.perRequest,
            value: (group: CallGroup) => group.repeats,
            show: ({ repeats }: CallGroup) =>
              repeats > 0 && <span className="warn">{t.times(repeats)}</span>,
          },
        ]
      : []),
    ...(groups?.some((group) => group.errors)
      ? [
          {
            name: t.columns.errors,
            value: (group: CallGroup) => group.errors,
            show: ({ errors }: CallGroup) => errors > 0 && <span className="bad">{errors}</span>,
          },
        ]
      : []),
    ...(kind === "llm"
      ? [
          {
            name: t.columns.tokensIn,
            value: (group: CallGroup) => group.tokens_in ?? 0,
            show: (group: CallGroup) => group.tokens_in?.toLocaleString("en"),
          },
          {
            name: t.columns.tokensOut,
            value: (group: CallGroup) => group.tokens_out ?? 0,
            show: (group: CallGroup) => group.tokens_out?.toLocaleString("en"),
          },
        ]
      : []),
    {
      name: t.columns.max,
      value: (group) => group.max_ms,
      show: (group) => (
        <span className={group.slow ? "warn" : undefined}>{formatMs(group.max_ms)}</span>
      ),
    },
    {
      name: t.columns.total,
      value: (group) => group.total_ms,
      show: (group) => formatMs(group.total_ms),
    },
  ];

  return (
    <Split
      open={Boolean(place.id)}
      list={
        <>
          <div className="toolbar">
            <Choice
              label={t.kindLabel}
              options={{ sql: t.kinds.sql, http: t.kinds.http, llm: t.kinds.llm }}
              value={kind}
              onChange={(choice) => goTo(address("calls", undefined, { kind: choice }))}
            />
          </div>
          {!groups ? (
            error ? (
              <Failure message={t.loadFailed} onRetry={reload} />
            ) : (
              <Loading />
            )
          ) : groups.length ? (
            <Table
              key={kind}
              columns={columns}
              rows={groups}
              sortBy={t.columns.total}
              rowKey={(group) => group.signature}
              link={(group) => address("calls", group.signature, { kind })}
              selected={selected}
            />
          ) : (
            <Empty title={t.noCallGroups[kind]} hint={t.noCallGroupsHint[kind]} />
          )}
        </>
      }
      detail={
        selected && (
          <>
            <Back href={address("calls", undefined, { kind })} />
            <CallView signature={selected} live={live} />
          </>
        )
      }
    />
  );
}

function CallView({ signature, live }: { signature: string; live: boolean }) {
  const t = useText();
  const path = `calls/${encodeURIComponent(signature)}`;
  const { data: call, error, current, reload } = useApi<CallDetail>(path, live ? 5000 : null);
  if (error && !call) {
    const gone = isRejected(error);
    return <Failure message={gone ? t.gone : t.loadFailed} onRetry={gone ? undefined : reload} />;
  }
  if (!call) return <Loading />;
  return (
    <article className="request" aria-busy={!current}>
      <Code>{call.label}</Code>
      <dl className="figures">
        {[
          [t.columns.count, call.count.toLocaleString("en")],
          [t.columns.p50, formatMs(call.p50_ms)],
          [t.columns.p95, formatMs(call.p95_ms)],
          [t.columns.max, formatMs(call.max_ms)],
        ].map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {call.sources.length > 0 && (
        <section>
          <h2>{t.ranFrom}</h2>
          <ul className="sources">
            {call.sources.map(({ source, count }) => (
              <li key={source}>
                <code>{source}</code>
                <span className="number">{t.times(count)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section>
        <h2>
          {t.examples}
          <a href={address("requests", undefined, { filter: `call:${signature}` })} onClick={follow}>
            {t.showRequests}
          </a>
        </h2>
        <RequestList requests={call.requests} />
      </section>
    </article>
  );
}
