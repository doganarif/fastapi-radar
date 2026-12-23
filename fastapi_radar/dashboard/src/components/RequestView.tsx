import { useState } from "react";
import {
  ApiError,
  Call,
  LIVE_MS,
  Log,
  RequestDetail,
  Task,
  callApi,
  isRejected,
  useApi,
} from "../api";
import { address, follow, goTo } from "../navigation";
import { formatDateTime, formatMs, formatTime, useText } from "../text";
import {
  Code,
  ConfirmButton,
  CopyButton,
  Failure,
  Loading,
  Status,
  readable,
} from "./common";

const MAX_STORED_CALLS = 1000;
const REDACTED = "***REDACTED***";
const SHOWN_GROUPS = 40;

/** Everything that happened in one request, and still happens in its background tasks. */
export function RequestView({ id, live }: { id: string; live: boolean }) {
  const t = useText();
  const path = `requests/${encodeURIComponent(id)}`;
  const { data: request, error, current, reload } = useApi<RequestDetail>(
    path,
    live ? LIVE_MS : null,
  );
  const [refused, setRefused] = useState<{ id: string; status?: number }>();

  if (error && !request) {
    const gone = isRejected(error);
    return <Failure message={gone ? t.gone : t.loadFailed} onRetry={gone ? undefined : reload} />;
  }
  if (!request) return <Loading />;

  const replay = () =>
    callApi<{ request_id: string }>(`${path}/replay`, "POST").then(
      (result) => goTo(address("requests", result.request_id)),
      (failure: Error) =>
        setRefused({ id, status: failure instanceof ApiError ? failure.status : undefined }),
    );
  const safe = request.method === "GET" || request.method === "HEAD";
  const hadLogin = ["authorization", "cookie"].some((name) => request.headers[name] === REDACTED);

  return (
    <article className="request" aria-busy={!current}>
      <h1>
        {request.method} {request.path}
      </h1>
      <p className="sub">
        <span>
          <Status code={request.status_code} /> {t.took(formatMs(request.duration_ms))}
        </span>
        <time dateTime={request.created_at}>{formatDateTime(request.created_at)}</time>
        <span>{t.from(request.client_ip)}</span>
        {request.trace_id && (
          <a href={address("requests", undefined, { filter: `trace:${request.trace_id}` })} onClick={follow}>
            {t.trace} {request.trace_id}
          </a>
        )}
      </p>
      <div className="actions" key={id}>
        <CopyButton
          className="button primary"
          label={t.copyForAgent}
          shortcut="c"
          text={() => callApi<{ text: string }>(`${path}/agent`).then((report) => report.text)}
        />
        <CopyButton
          label={t.copyCurl}
          text={() => callApi<{ curl: string }>(`${path}/curl`).then((command) => command.curl)}
        />
        <ConfirmButton
          label={t.replay}
          question={(hadLogin ? t.replayWithoutLogin : t.replayConfirm)(request.method)}
          busy={t.replaying}
          confirm={hadLogin || !safe}
          onConfirm={replay}
        />
      </div>
      {refused?.id === id && (
        <p className="bad" role="alert">
          {refused.status === 409
            ? t.notReplayable
            : refused.status === 504
              ? t.replayTimeout
              : t.replayFailed}
        </p>
      )}
      {request.exception && <Exception exception={request.exception} />}
      <Calls key={`calls-${request.request_id}`} request={request} />
      {request.logs.length > 0 && <Logs logs={request.logs} />}
      {request.tasks.length > 0 && <Tasks tasks={request.tasks} />}
      <Message
        title={t.request}
        summary={request.url}
        headers={request.headers}
        body={request.body}
      />
      {Object.keys(request.response_headers).length > 0 && (
        <Message title={t.response} headers={request.response_headers} body={request.response_body} />
      )}
    </article>
  );
}

function Exception({ exception }: { exception: NonNullable<RequestDetail["exception"]> }) {
  const t = useText();
  const failingLine = Number(exception.source?.split(":").at(-1));
  return (
    <section>
      <p className="exception">
        {exception.type}: {exception.message}
      </p>
      {exception.source && exception.function && (
        <p className="origin">{t.raisedIn(exception.source, exception.function)}</p>
      )}
      {exception.code.length > 0 && (
        <pre className="code snippet" tabIndex={0}>
          {exception.code.map(([line, text]) => (
            <code key={line} className={line === failingLine ? "hit" : undefined}>
              <b>{line}</b>
              {text || " "}
            </code>
          ))}
        </pre>
      )}
      <details>
        <summary>{t.traceback}</summary>
        <Code>{exception.traceback}</Code>
      </details>
    </section>
  );
}

/** Calls that were repeated become one row, all others keep their own. */
function groupCalls(request: RequestDetail): Call[][] {
  const groups: Call[][] = [];
  const repeated = new Map<string, Call[]>();
  for (const call of request.calls) {
    const known = repeated.get(call.signature);
    if (known) {
      known.push(call);
      continue;
    }
    const group = [call];
    groups.push(group);
    if (request.repeats[call.signature]) repeated.set(call.signature, group);
  }
  return groups;
}

function Calls({ request }: { request: RequestDetail }) {
  const t = useText();
  const [showAll, setShowAll] = useState(false);
  const { calls, duration_ms: duration } = request;
  const groups = groupCalls(request);
  const end = Math.max(duration, ...calls.map((call) => call.start_ms + call.duration_ms));

  return (
    <section>
      <h2>
        {t.timeSpent} {calls.length > 0 && <span>{t.calls(calls.length)}</span>}
      </h2>
      {calls.length === 0 && <p className="mute">{t.noCalls}</p>}
      <div className="calls">
        {(showAll ? groups : groups.slice(0, SHOWN_GROUPS)).map((group, index) => (
          <CallRow key={index} group={group} end={end} answeredAt={duration} />
        ))}
      </div>
      {!showAll && groups.length > SHOWN_GROUPS && (
        <button className="button" onClick={() => setShowAll(true)}>
          {t.showAll(groups.length)}
        </button>
      )}
      {end > duration && calls.length > 0 && <p>{t.afterResponse(formatMs(duration))}</p>}
      {calls.length >= MAX_STORED_CALLS && <p>{t.callsCut(calls.length)}</p>}
      {groups
        .filter((group) => group.length > 1)
        .map((group) => {
          const sql = group[0]!.kind === "sql";
          return (
            <p key={group[0]!.signature}>
              <strong>{(sql ? t.repeatedSql : t.repeatedHttp)(group.length)}</strong>{" "}
              {sql ? t.repeatedSqlHint : t.repeatedHttpHint}
            </p>
          );
        })}
    </section>
  );
}

function CallRow({ group, end, answeredAt }: { group: Call[]; end: number; answeredAt: number }) {
  const t = useText();
  const call = group[0]!;
  const { detail } = call;
  const total = group.reduce((sum, one) => sum + one.duration_ms, 0);
  const failed = group.find((one) => one.error)?.error;
  const share = (ms: number) => `${(ms / end) * 100}%`;
  const tokens = [
    detail.tokens_in !== undefined && t.tokensIn(detail.tokens_in),
    detail.tokens_out !== undefined && t.tokensOut(detail.tokens_out),
  ].filter(Boolean);
  const perSecond = detail.tokens_out && Math.round(detail.tokens_out / (call.duration_ms / 1000));
  const parameters = detail.parameters && Object.entries(detail.parameters);

  return (
    <details className="call">
      <summary>
        <span className={failed ? "label bad" : "label"}>
          <code>
            {group.length > 1 && <b>{t.times(group.length)} </b>}
            {call.label}
          </code>
          {tokens.length > 0 && <span className="mute"> {tokens.join(", ")}</span>}
        </span>
        <span className="lane" aria-hidden="true">
          {end > answeredAt && <u style={{ left: share(answeredAt) }} />}
          {group.map((one, index) => (
            <i
              key={index}
              className={one.kind}
              style={{ left: share(one.start_ms), width: share(one.duration_ms) }}
            />
          ))}
        </span>
        <span className="number">{formatMs(total)}</span>
      </summary>
      <Code>{call.kind === "sql" ? call.label : (detail.url ?? call.label)}</Code>
      <dl>
        {call.source && (
          <>
            <dt>{t.calledFrom}</dt>
            <dd>
              <code>{call.source}</code>
            </dd>
          </>
        )}
        {parameters && parameters.length > 0 && (
          <>
            <dt>{t.parameters}</dt>
            <dd>
              <code>
                {parameters
                  .map(([name, value]) => (Array.isArray(detail.parameters) ? value : `${name}=${value}`))
                  .join(", ")}
              </code>
              {detail.parameter_sets && detail.parameter_sets > 1 && (
                <span className="mute"> {t.parameterSets(detail.parameter_sets)}</span>
              )}
            </dd>
          </>
        )}
      </dl>
      {(failed || detail.rows !== undefined || perSecond) && (
        <p>
          {failed && <span className="bad">{t.failedWith(failed)}</span>}
          {detail.rows !== undefined && t.rows(detail.rows)}
          {perSecond ? t.tokensPerSecond(perSecond) : null}
        </p>
      )}
      <a href={address("calls", call.signature, { kind: call.kind })} onClick={follow}>
        {t.ranElsewhere}
      </a>
    </details>
  );
}

function Logs({ logs }: { logs: Log[] }) {
  const t = useText();
  return (
    <section>
      <h2>{t.pages.logs}</h2>
      <ol className="logs">
        {logs.map((log) => (
          <li key={log.id}>
            <time dateTime={log.created_at}>{formatTime(log.created_at, true)}</time>
            <Level name={log.level} />
            <span>{log.message}</span>
            {log.traceback && <Code>{log.traceback}</Code>}
          </li>
        ))}
      </ol>
    </section>
  );
}

export function Level({ name }: { name: string }) {
  const style = name === "WARNING" ? "warn" : name === "ERROR" || name === "CRITICAL" ? "bad" : "mute";
  return <span className={style}>{name}</span>;
}

function Tasks({ tasks }: { tasks: Task[] }) {
  const t = useText();
  return (
    <section>
      <h2>{t.backgroundTasks}</h2>
      <ol className="logs">
        {tasks.map((task) => (
          <li key={task.id} className="task">
            <code>{task.name}</code>
            <TaskStatus task={task} />
            <span>{task.error}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function TaskStatus({ task }: { task: Task }) {
  const t = useText();
  return <span className={task.status === "failed" ? "bad" : "mute"}>{t.taskStatus[task.status]}</span>;
}

function Message({
  title,
  summary,
  headers,
  body,
}: {
  title: string;
  summary?: string;
  headers: Record<string, string>;
  body: string | null;
}) {
  const t = useText();
  const names = Object.keys(headers);
  return (
    <section>
      <h2>{title}</h2>
      {summary && (
        <p className="address">
          <code>{summary}</code>
        </p>
      )}
      {body ? <Code>{readable(body)}</Code> : <p className="mute">{t.noBody}</p>}
      {names.length > 0 && (
        <details>
          <summary>{t.headers(names.length)}</summary>
          <dl>
            {names.map((name) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>
                  <code>{headers[name]}</code>
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </section>
  );
}
