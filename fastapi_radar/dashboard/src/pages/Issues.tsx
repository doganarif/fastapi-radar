import { useState } from "react";
import { Issue, useApi } from "../api";
import { Code, Empty, Failure, Loading, Split } from "../components/common";
import { RequestList } from "../components/RequestList";
import { RequestView } from "../components/RequestView";
import { Place, address, follow } from "../navigation";
import { formatMs, formatTime, useText } from "../text";
import { Back } from "./Requests";

export function Issues({ place, live }: { place: Place; live: boolean }) {
  const t = useText();
  const { data: issues, error, reload } = useApi<Issue[]>("issues", live ? 5000 : null);

  if (!issues) {
    return error ? <Failure message={t.loadFailed} onRetry={reload} /> : <Loading />;
  }
  if (!issues.length) return <Empty title={t.noIssues} hint={t.noIssuesHint} />;

  const selected = issues.find((issue) => issue.id === place.id) ?? issues[0]!;
  return (
    <Split
      open={Boolean(place.id)}
      list={
        <div className="scroll">
          {error && (
            <p className="notice" role="alert">
              {t.offline}
            </p>
          )}
          <ol className="issues">
            {issues.map((issue) => (
              <li key={issue.id}>
                <a
                  href={address("issues", issue.id)}
                  aria-current={issue === selected || undefined}
                  onClick={follow}
                >
                  <span className={issue.kind === "exception" ? "kind bad" : "kind warn"}>
                    {t.issueKinds[issue.kind]}
                  </span>
                  {issue.kind === "exception" ? (
                    <span className="title">
                      {issue.title}: {issue.message}
                    </span>
                  ) : (
                    <code className="title">{issue.title}</code>
                  )}
                  <span className="number">{t.issueCount[issue.kind](issue.count)}</span>
                  <span className="where">{issue.endpoints.join(", ")}</span>
                  <time dateTime={issue.last_seen}>{formatTime(issue.last_seen)}</time>
                </a>
              </li>
            ))}
          </ol>
        </div>
      }
      detail={<IssueView key={selected.id} issue={selected} live={live} />}
    />
  );
}

function IssueView({ issue, live }: { issue: Issue; live: boolean }) {
  const t = useText();
  const [chosen, setChosen] = useState<string>();
  const example = chosen ?? issue.requests[0]?.request_id;
  const worst =
    issue.kind === "repeated_call"
      ? t.issueWorst.repeated_call(String(issue.worst))
      : issue.kind === "slow_query"
        ? t.issueWorst.slow_query(formatMs(issue.worst))
        : undefined;
  return (
    <>
      <Back href={address("issues")} />
      <div className="issue">
        <h2>
          {t.issueKinds[issue.kind]}
          <span>
            {[
              t.issueCount[issue.kind](issue.count),
              worst,
              `${t.lastSeen} ${formatTime(issue.last_seen)}`,
            ]
              .filter(Boolean)
              .join(", ")}
          </span>
        </h2>
        {issue.kind !== "exception" && ( // the request below shows its exception
          <>
            <Code>{issue.title}</Code>
            {issue.source && <p className="origin">{issue.source}</p>}
          </>
        )}
        {issue.requests.length > 1 && (
          <>
            <h2>{t.examples}</h2>
            <RequestList requests={issue.requests} selected={example} onSelect={setChosen} />
          </>
        )}
      </div>
      {example && <RequestView id={example} live={live} />}
    </>
  );
}
