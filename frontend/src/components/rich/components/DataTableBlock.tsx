"use client";

// GENUI-R3 rich content — data table leaf.
// Tables stay inside their own horizontal scroll container so wide rows never
// widen the chat message; header stays visible while scrolling vertically.

import type { DataTableNode, LeafComponentProps } from "../types";

export function DataTableBlock({ node }: LeafComponentProps<DataTableNode>) {
  if (node.columns.length === 0 || node.rows.length === 0) return null;

  return (
    <section className="rich-table-block" data-rich-type="DataTable">
      <div className="rich-table-scroll" tabIndex={0} role="region" aria-label="数据表格">
        <table className="rich-table rich-table--data" data-testid="rich-data-table">
          <thead>
            <tr>
              {node.columns.map((column) => (
                <th key={column.key} scope="col">
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {node.rows.map((row, rowIndex) => (
              <tr key={rowIndex} className="rich-table__row">
                {node.columns.map((column, columnIndex) => (
                  <td key={column.key}>
                    {row.cells[columnIndex] ?? ""}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
