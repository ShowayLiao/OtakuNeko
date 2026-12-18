import { describe, expect, it } from "vitest";

import { projectGraph, graphTextAlternative, runBounds } from "./graphProjection";
import { layoutGraph, layoutInputFingerprint } from "./layout";
import { applyEventsPage, createTrace } from "../stores/traceReducer";
import { makeEvent, makeOperation, makeRelation, RUN_ID, SESSION_ID } from "../test/factories";
import { createFixtureInspectorApi, DEMO_LARGE_RUN_ID, DEMO_SESSION_ID } from "../api/fixtures";

function traceWithOperations() {
  return applyEventsPage(
    createTrace(SESSION_ID, RUN_ID, 0),
    {
      events: [makeEvent(1)],
      operation_upserts: [
        makeOperation("op_run", { kind: "run" }),
        makeOperation("op_model_1"),
        makeOperation("op_model_2"),
        makeOperation("op_tool_1", { kind: "tool" }),
      ],
      relation_upserts: [
        makeRelation("rel_c1", "op_run", "op_model_1", { kind: "contains" }),
        makeRelation("rel_m2", "op_model_1", "op_model_2", {
          kind: "exchange",
          message_phase: "response_terminal",
        }),
        makeRelation("rel_c2", "op_run", "op_tool_1", { kind: "contains" }),
      ],
      through_sequence: 1,
    },
    1000,
  );
}

describe("projectGraph", () => {
  it("is deterministic for the same facts", () => {
    const trace = traceWithOperations();
    const first = projectGraph([trace]);
    const second = projectGraph([trace]);
    expect(second).toEqual(first);
    expect(first.nodes.map((node) => node.id)).toEqual([
      `${RUN_ID}::op_model_1`,
      `${RUN_ID}::op_model_2`,
      `${RUN_ID}::op_run`,
      `${RUN_ID}::op_tool_1`,
    ]);
  });

  it("deduplicates repeated operation and relation IDs", () => {
    const trace = traceWithOperations();
    const duplicated = {
      ...trace,
      operations: [...trace.operations, trace.operations[0]],
      relations: [...trace.relations, trace.relations[0]],
    };
    const model = projectGraph([duplicated]);
    expect(model.nodes).toHaveLength(4);
    expect(model.edges).toHaveLength(3);
  });

  it("keeps run-qualified node IDs in a global projection", () => {
    const one = traceWithOperations();
    const two = {
      ...traceWithOperations(),
      runId: "run_other",
      operations: traceWithOperations().operations.map((operation) => ({
        ...operation,
        run_id: "run_other",
      })),
      relations: traceWithOperations().relations.map((relation) => ({
        ...relation,
        run_id: "run_other",
      })),
    };
    const model = projectGraph([one, two], "global");
    expect(model.nodes).toHaveLength(8);
    expect(new Set(model.nodes.map((node) => node.id)).size).toBe(8);
    expect(model.runIds).toEqual([RUN_ID, "run_other"].sort());
    expect(model.scope).toBe("global");
  });

  it("counts dangling relations instead of inventing edges", () => {
    const trace = traceWithOperations();
    const withDangling = {
      ...trace,
      relations: [
        ...trace.relations,
        makeRelation("rel_dangling", "op_missing", "op_model_1"),
      ],
    };
    const model = projectGraph([withDangling]);
    expect(model.edges).toHaveLength(3);
    expect(model.stats.danglingRelationCount).toBe(1);
    expect(model.textRows.some((row) => row.text.includes("rel_dangling"))).toBe(false);
  });

  it("covers every node and edge in the text alternative", () => {
    const trace = traceWithOperations();
    const model = projectGraph([trace]);
    const text = graphTextAlternative(model);
    for (const node of model.nodes) expect(text).toContain(`operation ${node.operationId}`);
    for (const edge of model.edges) expect(text).toContain(`relation ${edge.relationId}`);
    expect(text).toContain("phase=响应终止");
  });
});

describe("layoutGraph", () => {
  it("produces stable positions for identical input", async () => {
    const model = projectGraph([traceWithOperations()]);
    const first = await layoutGraph(model, { timeoutMs: 8000 });
    const second = await layoutGraph(model, { timeoutMs: 8000 });
    expect(first.ok).toBe(true);
    expect(second.ok).toBe(true);
    expect(layoutInputFingerprint(model)).toBe(layoutInputFingerprint(projectGraph([traceWithOperations()])));
    expect(second.nodes).toEqual(first.nodes);
    expect(first.nodes.map((node) => node.id)).toEqual(model.nodes.map((node) => node.id));
    for (const node of first.nodes) {
      expect(Number.isFinite(node.x)).toBe(true);
      expect(Number.isFinite(node.y)).toBe(true);
    }
    expect(first.groups).toHaveLength(1);
  });

  it("degrades to ok:false with timedOut on a hung layout engine", async () => {
    const model = projectGraph([traceWithOperations()]);
    const result = await layoutGraph(model, {
      timeoutMs: 20,
      engine: { layout: () => new Promise(() => undefined) },
    });
    expect(result.ok).toBe(false);
    expect(result.timedOut).toBe(true);
    expect(result.reason).toContain("timed out");
    expect(result.nodes).toEqual([]);
  });

  it("lays out the 240-node fixture without crashing or overlapping runs", async () => {
    const api = createFixtureInspectorApi();
    const snapshot = await api.fetchSnapshot(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID, null);
    const { applySnapshot } = await import("../stores/traceReducer");
    const trace = applySnapshot(createTrace(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID, 0), snapshot, 0);
    const model = projectGraph([trace]);
    expect(model.nodes).toHaveLength(240);
    const result = await layoutGraph(model, { timeoutMs: 20000 });
    expect(result.ok).toBe(true);
    expect(result.nodes).toHaveLength(240);
    const bounds = runBounds(result.nodes, DEMO_LARGE_RUN_ID);
    expect(bounds).not.toBeNull();
    expect(bounds?.left).toBeGreaterThanOrEqual(0);
  }, 30000);
});
