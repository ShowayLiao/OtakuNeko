"use client";

// GENUI-R3 rich content — data table leaf.
// Tables stay inside their own horizontal scroll container so wide rows never
// widen the chat message; header stays visible while scrolling vertically.

import type { DataTableNode, LeafComponentProps } from "../types";

const NUMERIC_CELL_RE =
  /^[+-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|分|人|集|话|卷|章|部|次|天))?$|^[+-]?\d+(?:\.\d+)?(?:\s*(?:%|分|人|集|话|卷|章|部|次|天))?$/;

function isNumericColumn(rows: DataTableNode["rows"], columnIndex: number): boolean {
  let sawValue = false;
  for (const row of rows) {
    const value = (row.cells[columnIndex] ?? "").trim();
    if (!value) continue;
    sawValue = true;
    if (!NUMERIC_CELL_RE.test(value)) return false;
  }
  return sawValue;
}

export function DataTableBlock({ node }: LeafComponentProps<DataTableNode>) {
  if (node.columns.length === 0 || node.rows.length === 0) return null;
  const numericColumns = node.columns.map((_, index) => isNumericColumn(node.rows, index));

  return (
    <section className="rich-table-block" data-rich-type="DataTable">
      <div className="rich-table-scroll" tabIndex={0} role="region" aria-label="数据表格">
        <table className="rich-table rich-table--data" data-testid="rich-data-table">
          <thead>
            <tr>
              {node.columns.map((column, columnIndex) => {
                const isNumeric = numericColumns[columnIndex];
                return (
                  <th
                    key={column.key}
                    scope="col"
                    className={isNumeric ? "rich-table__cell--numeric" : undefined}
                    data-numeric={isNumeric ? "true" : undefined}
                  >
                    {column.label}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {node.rows.map((row, rowIndex) => (
              <tr key={rowIndex} className="rich-table__row">
                {node.columns.map((column, columnIndex) => {
                  const isNumeric = numericColumns[columnIndex];
                  return (
                    <td
                      key={column.key}
                      className={isNumeric ? "rich-table__cell--numeric" : undefined}
                      data-numeric={isNumeric ? "true" : undefined}
                    >
                      {row.cells[columnIndex] ?? ""}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
