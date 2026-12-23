import { Task, useApi } from "../api";
import { Empty, Failure, Loading } from "../components/common";
import { TaskStatus } from "../components/RequestView";
import { Column, Table } from "../components/Table";
import { address } from "../navigation";
import { formatDateTime, formatMs, useText } from "../text";

export function Tasks({ live }: { live: boolean }) {
  const t = useText();
  const { data, error, reload } = useApi<Task[]>("tasks", live ? 5000 : null);
  if (!data) return error ? <Failure message={t.loadFailed} onRetry={reload} /> : <Loading />;
  if (!data.length) return <Empty title={t.noTasks} hint={t.noTasksHint} />;

  const columns: Column<Task>[] = [
    {
      name: t.columns.time,
      value: (task) => task.created_at,
      show: (task) => <time dateTime={task.created_at}>{formatDateTime(task.created_at)}</time>,
    },
    {
      name: t.columns.task,
      value: (task) => task.name,
      show: (task) => (
        <>
          <code>{task.name}</code> <span className="mute">{task.error}</span>
        </>
      ),
      wide: true,
    },
    {
      name: t.columns.status,
      value: (task) => task.status,
      show: (task) => <TaskStatus task={task} />,
    },
    {
      name: t.columns.duration,
      value: (task) => task.duration_ms,
      show: (task) => task.status !== "running" && formatMs(task.duration_ms),
    },
  ];
  return (
    <div className="page">
      <Table
        columns={columns}
        rows={data}
        sortBy={t.columns.time}
        rowKey={(task) => String(task.id)}
        link={(task) => (task.request_id ? address("requests", task.request_id) : undefined)}
      />
    </div>
  );
}
