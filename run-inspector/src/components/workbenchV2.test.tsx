import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { App } from "../App";
import type { InspectorApi, EventsPage, HealthReport, PayloadResponse, TraceExportResponse } from "../api/inspector";
import { DEFAULT_PANE_LAYOUT } from "../types";
import {
  RUN_ID,
  SESSION_ID,
  iso,
  makeEvent,
  makeHealth,
  makeRun,
  makeSnapshot,
} from "../test/factories";

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
  window.localStorage.clear();
});

function stubApi(): InspectorApi {
  return {
    mode: "fixture",
    fetchRuns: async () => ({
      schema_version: "1",
      runs: [makeRun({ execution_state: "completed", last_durable_sequence: 2 })],
      next_cursor: null,
    }),
    fetchSnapshot: async () =>
      makeSnapshot({
        through_sequence: 2,
        run: makeRun({ execution_state: "completed", last_durable_sequence: 2 }),
        events: [makeEvent(1), makeEvent(2)],
        health: makeHealth({ through_sequence: 2, checked_at: iso(2000) }),
      }),
    fetchEvents: async (): Promise<EventsPage> => {
      throw new Error("terminal run must not catch up");
    },
    subscribeEvents: vi.fn(),
    fetchPayload: async (): Promise<PayloadResponse> => {
      throw new Error("not used");
    },
    fetchHealth: async (): Promise<HealthReport> => ({
      schema_version: "1",
      health: makeHealth({ through_sequence: 2 }),
    }),
    exportTrace: async (): Promise<TraceExportResponse> => {
      throw new Error("not used");
    },
  };
}

function openRun(search: string): InspectorApi {
  window.history.replaceState({}, "", `/?session_id=${SESSION_ID}&run_id=${RUN_ID}${search}`);
  const api = stubApi();
  render(<App api={api} />);
  return api;
}

describe("V2-4 workbench shell", () => {
  it("defaults to the Graph workspace when the URL names no view", async () => {
    openRun("");
    expect(await screen.findByTestId("graph-view")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Graph" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Events" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("keeps an explicit deep-linked view instead of the Graph default", async () => {
    openRun("&view=events");
    expect(await screen.findByTestId("events-page-status")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Events" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByTestId("graph-view")).toBeNull();
  });

  it("collapses and restores the side panes from the toolbar", async () => {
    openRun("");
    await screen.findByTestId("graph-view");
    const paneCount = (): number => document.querySelectorAll("aside.workbench-pane").length;
    const centerColumn = document.querySelector("main.app-workbench > .center-column");
    expect(centerColumn).toBeTruthy();
    expect(paneCount()).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: "Runs" }));
    expect(paneCount()).toBe(1);
    expect(screen.getByRole("button", { name: "Runs" }).getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(paneCount()).toBe(0);
    // Collapsed panes drop out of the grid entirely instead of leaving placeholder
    // items that push the center column into a 6px splitter track (blank page bug).
    expect(document.querySelectorAll("main.app-workbench > .pane-splitter").length).toBe(0);
    expect(document.querySelector("main.app-workbench > .center-column")).toBe(centerColumn);
    fireEvent.click(screen.getByRole("button", { name: "Runs" }));
    expect(paneCount()).toBe(1);
  });

  it("keeps the view in the center column when a collapsed pane layout was persisted", async () => {
    window.localStorage.setItem(
      "harness-inspector-panes-v2",
      JSON.stringify({ leftWidth: 240, rightWidth: 360, leftCollapsed: true, rightCollapsed: false }),
    );
    openRun("");
    expect(await screen.findByTestId("graph-view")).toBeTruthy();
    const workbench = document.querySelector("main.app-workbench") as HTMLElement;
    expect(workbench.style.getPropertyValue("--pane-left")).toBe("0px");
    expect(workbench.style.getPropertyValue("--pane-left-splitter")).toBe("0px");
    expect(workbench.style.getPropertyValue("--pane-right")).toBe(`${DEFAULT_PANE_LAYOUT.rightWidth}px`);
    expect(workbench.querySelector(".pane-splitter.is-hidden")).toBeNull();
    expect(document.querySelectorAll("aside.workbench-pane").length).toBe(1);
    const center = workbench.querySelector(".center-column");
    expect(center?.parentElement).toBe(workbench);
    expect(center?.previousElementSibling).toBeNull();
    expect(screen.getByRole("button", { name: "Graph" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("resizes the run list pane with the keyboard separator", async () => {
    openRun("");
    await screen.findByTestId("graph-view");
    const workbench = document.querySelector("main.app-workbench") as HTMLElement;
    expect(workbench.style.getPropertyValue("--pane-left")).toBe(`${DEFAULT_PANE_LAYOUT.leftWidth}px`);
    const splitter = screen.getByRole("separator", { name: "Resize run list pane" });
    splitter.focus();
    fireEvent.keyDown(splitter, { key: "ArrowRight" });
    expect(workbench.style.getPropertyValue("--pane-left")).toBe(
      `${DEFAULT_PANE_LAYOUT.leftWidth + 16}px`,
    );
    fireEvent.keyDown(splitter, { key: "ArrowLeft" });
    expect(workbench.style.getPropertyValue("--pane-left")).toBe(`${DEFAULT_PANE_LAYOUT.leftWidth}px`);
  });

  it("enters fullscreen and leaves it with Escape", async () => {
    openRun("");
    await screen.findByTestId("graph-view");
    const fullscreen = screen.getByRole("button", { name: "Fullscreen" });
    fireEvent.click(fullscreen);
    const surface = document.querySelector(".view-surface") as HTMLElement;
    expect(surface.classList.contains("is-fullscreen")).toBe(true);
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(surface.classList.contains("is-fullscreen")).toBe(false));
  });
});
