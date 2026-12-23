import { RequestSummary } from "../api";
import { address, follow } from "../navigation";
import { formatMs, formatTime } from "../text";
import { Status } from "./common";

/** A short list of requests that serve as examples. */
export function RequestList({
  requests,
  selected,
  onSelect,
}: {
  requests: RequestSummary[];
  selected?: string;
  onSelect?: (id: string) => void;
}) {
  return (
    <ol className="examples">
      {requests.map((request) => (
        <li key={request.id}>
          <a
            href={address("requests", request.request_id)}
            aria-current={request.request_id === selected || undefined}
            onClick={(event) => {
              if (!onSelect) return follow(event);
              if (event.metaKey || event.ctrlKey || event.shiftKey) return;
              event.preventDefault();
              onSelect(request.request_id);
            }}
          >
            <time dateTime={request.created_at}>{formatTime(request.created_at)}</time>
            <span className="path">
              {request.method} {request.path}
            </span>
            <span className="number">
              <Status code={request.status_code} />
            </span>
            <span className="number">{formatMs(request.duration_ms)}</span>
          </a>
        </li>
      ))}
    </ol>
  );
}
