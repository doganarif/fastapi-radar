import { ReactNode, useState } from "react";
import { follow } from "../navigation";

export interface Column<Row> {
  name: string;
  /** What to sort by. Columns without it cannot be sorted. */
  value?: (row: Row) => number | string;
  show?: (row: Row) => ReactNode;
  /** Takes the space that is left. */
  wide?: boolean;
}

/** A table to compare rows. The first column that is a number or later is right-aligned. */
export function Table<Row>({
  columns,
  rows,
  sortBy,
  rowKey,
  link,
  selected,
}: {
  columns: Column<Row>[];
  rows: Row[];
  sortBy: string;
  rowKey: (row: Row) => string;
  link?: (row: Row) => string | undefined;
  selected?: string;
}) {
  const [sort, setSort] = useState({ name: sortBy, descending: true });
  const sorted = columns.find((column) => column.name === sort.name)?.value;
  const ordered = sorted
    ? rows.toSorted((a, b) => {
        const [x, y] = [sorted(a), sorted(b)];
        const order =
          typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
        return sort.descending ? -order : order;
      })
    : rows;
  const isNumber = (column: Column<Row>) => typeof column.value?.(rows[0]!) === "number";

  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {columns.map((column) => {
              const active = column.name === sort.name;
              const order = sort.descending ? "descending" : "ascending";
              return (
                <th
                  key={column.name}
                  className={[isNumber(column) && "number", column.wide && "wide"]
                    .filter(Boolean)
                    .join(" ")}
                  aria-sort={active ? order : undefined}
                >
                  {column.value ? (
                    <button
                      onClick={() =>
                        setSort({
                          name: column.name,
                          descending: active ? !sort.descending : isNumber(column),
                        })
                      }
                    >
                      {column.name}
                      <svg viewBox="0 0 8 8" aria-hidden="true">
                        <path d="m1.5 2.75 2.5 2.5 2.5-2.5" />
                      </svg>
                    </button>
                  ) : (
                    column.name
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {ordered.map((row) => {
            const href = link?.(row);
            return (
              <tr key={rowKey(row)} aria-current={rowKey(row) === selected || undefined}>
                {columns.map((column) => {
                  const content = column.show ? column.show(row) : column.value?.(row);
                  return (
                    <td
                      key={column.name}
                      className={[isNumber(column) && "number", column.wide && "wide"]
                        .filter(Boolean)
                        .join(" ")}
                    >
                      {column.wide && href ? (
                        <a href={href} onClick={follow}>
                          {content}
                        </a>
                      ) : (
                        content
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
