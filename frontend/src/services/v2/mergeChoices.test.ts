import { describe, expect, it } from "vitest";
import type { MergeChoiceValue, MergePreviewField } from "./types";
import { selectionKey, updateMergeChoice } from "./mergeChoices";

function field(name: string, permitted: MergeChoiceValue[]): MergePreviewField {
  return {
    item_id: "snapshot-item-1",
    snapshot_item_id: "snapshot-item-1",
    external_id: "42",
    media_id: "media-1",
    field: name,
    local_record_type: null,
    local_record_id: null,
    local_revision: 0,
    local_value: null,
    remote_value: null,
    baseline_value: null,
    override_value: null,
    classification: "remote_only",
    permitted_choices: permitted,
  };
}

describe("updateMergeChoice", () => {
  it("selects the Library item when adopting remote Library or progress fields", () => {
    const libraryItem = field("__library_item__", ["use_remote", "skip"]);
    const status = field("status", ["use_remote", "skip"]);
    const fields = [libraryItem, status];
    const next = updateMergeChoice(fields, {
      [selectionKey(libraryItem)]: "skip",
      [selectionKey(status)]: "skip",
    }, status, "use_remote");

    expect(next[selectionKey(status)]).toBe("use_remote");
    expect(next[selectionKey(libraryItem)]).toBe("use_remote");
  });

  it("moves adopted data back to a permitted safe choice when Library creation is disabled", () => {
    const libraryItem = field("__library_item__", ["use_remote", "skip"]);
    const status = field("status", ["keep_local", "use_remote"]);
    const fields = [libraryItem, status];
    const next = updateMergeChoice(fields, {
      [selectionKey(libraryItem)]: "use_remote",
      [selectionKey(status)]: "use_remote",
    }, libraryItem, "skip");

    expect(next[selectionKey(libraryItem)]).toBe("skip");
    expect(next[selectionKey(status)]).toBe("keep_local");
  });
});
