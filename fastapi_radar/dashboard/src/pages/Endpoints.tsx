import { CallKind, Endpoint, useApi } from "../api";
import { Empty, Failure, Key, Loading, Strip } from "../components/common";
import { Column, Table } from "../components/Table";
import { address } from "../navigation";
import { formatMs, useText } from "../text";

const KINDS: CallKind[] = ["sql", "http", "llm"];

/** Average share of each kind of call. Calls that overlap can add up to more than the total. */
function spentStrip(endpoint: Endpoint): [CallKind, number, number][] {
  let start = 0;
  return KINDS.map((kind) => {
    const spent = endpoint.spent_ms[kind] ?? 0;
    start += spent;
    return [kind, start - spent, spent] as [CallKind, number, number];
  }).filter(([, , spent]) => spent > 0);
}

export function Endpoints({ live }: { live: boolean }) {
  const t = useText();
  const { data, error, reload } = useApi<Endpoint[]>("endpoints", live ? 5000 : null);
  if (!data) return error ? <Failure message={t.loadFailed} onRetry={reload} /> : <Loading />;
  if (!data.length) return <Empty title={t.noEndpoints} hint={t.noEndpointsHint} />;

  const columns: Column<Endpoint>[] = [
    { name: t.columns.method, value: (e) => e.method, show: (e) => <b>{e.method}</b> },
    {
      name: t.columns.route,
      value: (e) => e.route ?? "",
      show: (e) => (e.route ? <code>{e.route}</code> : <span className="mute">{t.noRoute}</span>),
      wide: true,
    },
    { name: t.columns.count, value: (e) => e.count },
    {
      name: t.columns.errors,
      value: (e) => e.errors,
      show: (e) => <span className={e.errors ? "bad" : "mute"}>{e.errors}</span>,
    },
    { name: t.columns.p50, value: (e) => e.p50_ms, show: (e) => formatMs(e.p50_ms) },
    { name: t.columns.p95, value: (e) => e.p95_ms, show: (e) => formatMs(e.p95_ms) },
    { name: t.columns.max, value: (e) => e.max_ms, show: (e) => formatMs(e.max_ms) },
    { name: t.columns.total, value: (e) => e.total_ms, show: (e) => formatMs(e.total_ms) },
    {
      name: t.columns.spent,
      show: (e) => {
        const strip = spentStrip(e);
        const covered = strip.reduce((sum, [, , spent]) => sum + spent, 0);
        return <Strip segments={strip} total={Math.max(e.total_ms, covered)} />;
      },
    },
  ];
  return (
    <div className="page">
      <div className="toolbar end">
        <Key />
      </div>
      <Table
        columns={columns}
        rows={data}
        sortBy={t.columns.total}
        rowKey={(e) => `${e.method} ${e.route}`}
        link={(e) =>
          address("requests", undefined, { filter: `method:${e.method} route:${e.route ?? "none"}` })
        }
      />
    </div>
  );
}
