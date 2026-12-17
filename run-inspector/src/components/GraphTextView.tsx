/**
 * Text alternative for the graph projection. Deterministic, ordered rows; every row that
 * the drawing shows (and every relation it cannot draw) is listed here in durable order.
 */
import type { GraphModel } from "../graph/graphProjection";
import { formatDurationMs, operationKindLabel, operationStateLabel, shortId } from "../lib/format";
import type { Selection } from "../types";

export interface GraphTextViewProps {
  model: GraphModel;
  selection: Selection | null;
  onSelect: (selection: Selection) => void;
}

function timingLabel(node: GraphModel["nodes"][number]): string {
  return `${node.startMs === null ? "?" : new Date(node.startMs).toISOString()} → ${
    node.endMs === null ? "open" : new Date(node.endMs).toISOString()
  } · ${formatDurationMs(node.durationMs)} · ${node.basis}`;
}

export function GraphTextView({ model, selection, onSelect }: GraphTextViewProps): React.JSX.Element {
  const operationIdByNodeId = new Map(
    model.nodes.map((node) => [node.id, node.operationId] as const),
  );
  return (
    <section className="graph-text" aria-label="Graph text alternative">
      <p className="graph-text-intro">
        Deterministic text projection: operations, Round membership, relations and derived edges in
        durable order. The text alternative is not renumbered; omitted rows are listed as warnings.
      </p>

      <h4>Operations ({model.stats.nodeCount})</h4>
      <table className="data-table" data-testid="graph-text-ops">
        <thead>
          <tr>
            <th>Operation</th>
            <th>Kind</th>
            <th>State</th>
            <th>Role</th>
            <th>Round</th>
            <th>Timing</th>
            <th>Evidence IDs</th>
          </tr>
        </thead>
        <tbody>
          {model.nodes.map((node) => (
            <tr key={node.id} className={selection?.kind === "operation" && selection.id === node.operationId ? "is-selected" : ""}>
              <td>
                <button
                  type="button"
                  className="link-button mono"
                  onClick={() =>
                    onSelect({
                      kind: "operation",
                      id: node.operationId,
                    })
                  }
                >
                  {node.operationId}
                </button>
              </td>
              <td>{operationKindLabel(node.kind)}</td>
              <td>{operationStateLabel(node.state)}</td>
              <td>{node.roleLabel ?? "—"}</td>
              <td className="mono">{node.roundId ? shortId(node.roundId, 30) : "—"}</td>
              <td className="mono">{timingLabel(node)}</td>
              <td className="mono">{node.evidenceIds.join(", ") || "none"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h4>Rounds ({model.rounds.length})</h4>
      <table className="data-table" data-testid="graph-text-rounds">
        <thead>
          <tr>
            <th>Round</th>
            <th>Basis</th>
            <th>Model call / Step</th>
            <th>Sequences</th>
            <th>State</th>
            <th>Members</th>
          </tr>
        </thead>
        <tbody>
          {model.rounds.map((round) => (
            <tr key={round.roundId} className={round.active ? "is-active" : ""}>
              <td className="mono">{round.roundId}</td>
              <td>{round.basis}</td>
              <td className="mono">{round.modelOperationId ?? round.stepId ?? "—"}</td>
              <td className="mono">
                {round.startSequence}–{round.endSequence ?? "open"}
              </td>
              <td>{round.state}</td>
              <td className="mono">{round.nodeIds.length}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h4>Relations ({model.edges.length})</h4>
      <table className="data-table" data-testid="graph-text-relations">
        <thead>
          <tr>
            <th>Relation</th>
            <th>Kind</th>
            <th>Category</th>
            <th>Basis</th>
            <th>From</th>
            <th>To</th>
            <th>Phase</th>
            <th>Drawn</th>
          </tr>
        </thead>
        <tbody>
          {model.edges.map((edge) => (
            <tr key={edge.id} className={selection?.kind === "relation" && selection.id === edge.relationId ? "is-selected" : ""}>
              <td>
                <button
                  type="button"
                  className="link-button mono"
                  onClick={() => onSelect({ kind: "relation", id: edge.relationId })}
                >
                  {edge.relationId}
                </button>
              </td>
              <td>{edge.kind}</td>
              <td>{edge.category}</td>
              <td>
                {edge.basis}
                {edge.derivedRule ? <span className="mono"> · {edge.derivedRule}</span> : null}
              </td>
              <td className="mono">
                {operationIdByNodeId.get(edge.source) ?? edge.source}
              </td>
              <td className="mono">
                {operationIdByNodeId.get(edge.target) ?? edge.target}
              </td>
              <td>{edge.messagePhase ?? "—"}</td>
              <td>{edge.drawable ? "yes" : "no (no evidence)"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {model.stats.danglingRelationCount > 0 ? (
        <p className="warning-text">
          {model.stats.danglingRelationCount} relation(s) reference operations outside this
          projection and are omitted from the drawing; the durable log is not renumbered.
        </p>
      ) : null}

      <h4>Interactions ({model.interactions.length})</h4>
      <ul className="graph-text-interactions">
        {model.interactions.map((interaction) => (
          <li key={interaction.id}>
            <button
              type="button"
              className="link-button mono"
              onClick={() => onSelect({ kind: "interaction", id: interaction.id })}
            >
              {interaction.id}
            </button>{" "}
            <span>
              model_call={interaction.modelCallId} request={interaction.requestSequence ?? "—"} terminal=
              {interaction.terminalSequence ?? "—"} basis={interaction.basis} evidence=
              {interaction.evidenceIds.join(",") || "none"}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
