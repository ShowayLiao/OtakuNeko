"use client";

// GENUI-R3 rich content — comparison table leaf.
//
// Plain HTML table (no markdown inside cells), one highlighted recommendation
// row supported by the contract. Cell text is rendered as text nodes only, so
// model output can never inject markup.

import type { ComparisonTableNode, LeafComponentProps } from "../types";

export function ComparisonTableBlock({ node }: LeafComponentProps<ComparisonTableNode>) {
  if (node.columns.length === 0 || node.rows.length === 0) return null;

  return (
    <section className="rich-table-block" data-rich-type="ComparisonTable">
      <div className="rich-table-scroll" tabIndex={0} role="region" aria-label="对比表格">
        <table className="rich-table rich-table--comparison" data-testid="rich-comparison-table">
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
              <tr
                key={rowIndex}
                className={row.highlight ? "rich-table__row rich-table__row--highlight" : "rich-table__row"}
              >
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
