/**
 * Run Inspector workbench.
 *
 * Layout contract: a top bar (identity/connection/health/export/share), a run
 * header, and a three-pane workbench (run list | current view | details) with
 * pointer+keyboard resizing, collapse/restore, narrow-screen drawers and a
 * fullscreen mode for the current view. All four views render the same frozen
 * prefix (`projectPlaybackTrace`) so freezing never changes one pane only.
 */
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createDefaultInspectorApi } from "./api/defaultApi";
import type { InspectorApi } from "./api/inspector";
import { createInspectorStore, persistStoreLocation, type RunListFilter } from "./stores/inspectorStore";
import {
  prefixContainsSelection,
  projectPlaybackTrace,
  type TraceState,
} from "./stores/traceReducer";
import { buildInspectorHref, parseInspectorLocation } from "./urlState";
import type { GraphDensity, InspectorView, PaneLayout, Selection } from "./types";
import { DEFAULT_PANE_LAYOUT, INSPECTOR_VIEWS } from "./types";
import { Toolbar } from "./components/Toolbar";
import { RunList } from "./components/RunList";
import { RunHeader } from "./components/RunHeader";
import { ReplayBar } from "./components/ReplayBar";
import { HealthPanel } from "./components/HealthPanel";
import { EvidencePanel } from "./components/EvidencePanel";
import { EventsView, type EventRound } from "./components/EventsView";
import { TraceWaterfall } from "./components/TraceWaterfall";
import { copyText } from "./lib/clipboard";
import { downloadJson } from "./lib/download";
import { findHealthJumpTargets, scrollSelectionIntoView } from "./lib/healthJump";
import { buildRounds, toEventRounds } from "./graph/rounds";
import type { HealthIssue } from "./api/contract";

const GraphView = lazy(async () => {
  const module = await import("./components/GraphView");
  return { default: module.GraphView };
});

const SequenceView = lazy(async () => {
  const module = await import("./components/SequenceView");
  return { default: module.SequenceView };
});

const PANE_STORAGE_KEY = "harness-inspector-panes-v2";
const DENSITY_STORAGE_KEY = "harness-inspector-graph-density";
const NARROW_QUERY = "(max-width: 1180px)";

function readPaneLayout(): PaneLayout {
  try {
    const raw = window.localStorage.getItem(PANE_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<PaneLayout>;
      return {
        leftWidth: clampWidth(parsed.leftWidth, DEFAULT_PANE_LAYOUT.leftWidth),
        rightWidth: clampWidth(parsed.rightWidth, DEFAULT_PANE_LAYOUT.rightWidth),
        leftCollapsed: parsed.leftCollapsed === true,
        rightCollapsed: parsed.rightCollapsed === true,
      };
    }
  } catch {
    /* localStorage may be unavailable in hardened contexts; defaults win. */
  }
  return DEFAULT_PANE_LAYOUT;
}

function clampWidth(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value)
    ? Math.max(200, Math.min(460, Math.round(value)))
    : fallback;
}

function readDensity(): GraphDensity {
  try {
    const raw = window.localStorage.getItem(DENSITY_STORAGE_KEY);
    if (raw === "compact" || raw === "standard" || raw === "detailed") return raw;
  } catch {
    /* ignore */
  }
  return "standard";
}

function narrowViewportQuery(): MediaQueryList | null {
  if (typeof window.matchMedia !== "function") return null;
  return window.matchMedia(NARROW_QUERY);
}

function useNarrowViewport(): boolean {
  const [narrow, setNarrow] = useState(() => narrowViewportQuery()?.matches ?? false);
  useEffect(() => {
    const query = narrowViewportQuery();
    if (!query) return;
    const onChange = (event: MediaQueryListEvent): void => setNarrow(event.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return narrow;
}

export interface AppProps {
  /** Optional API injection for tests and embedded fixtures; production uses the
   *  same-origin HTTP API by default. */
  api?: InspectorApi;
}

export function App({ api: injectedApi }: AppProps = {}): React.JSX.Element {
  const [api] = useState<InspectorApi>(() => injectedApi ?? createDefaultInspectorApi());
  const [store] = useState(() => createInspectorStore({ api }));
  const [snapshot, setSnapshot] = useState(() => store.getState());
  const narrow = useNarrowViewport();
  const [paneLayout, setPaneLayout] = useState<PaneLayout>(readPaneLayout);
  const [density, setDensity] = useState<GraphDensity>(readDensity);
  const [healthOpen, setHealthOpen] = useState(false);
  const [drawer, setDrawer] = useState<"left" | "right" | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [copyStatus, setCopyStatus] = useState<string | null>(null);
  const dragRef = useRef<{ side: "left" | "right"; startX: number; startWidth: number } | null>(
    null,
  );

  useEffect(() => store.subscribe(() => setSnapshot(store.getState())), [store]);

  // Initial load + URL routing + browser history.
  useEffect(() => {
    void store.getState().loadRuns();
    const apply = (): void => {
      store.getState().route(parseInspectorLocation(window.location.search));
    };
    apply();
    window.addEventListener("popstate", apply);
    return () => window.removeEventListener("popstate", apply);
  }, [store]);

  // Persist the current inspector location (view/selection) without reloading.
  useEffect(() => {
    persistStoreLocation(store);
  }, [store, snapshot.location, snapshot.selection, snapshot.view]);

  // Revalidate staleness every 5s while a run is open.
  useEffect(() => {
    const timer = window.setInterval(() => store.getState().checkStale(), 5_000);
    return () => window.clearInterval(timer);
  }, [store]);

  // Keep the selected projection visible in the current view.
  useEffect(() => {
    if (snapshot.selection) scrollSelectionIntoView();
  }, [snapshot.selection]);

  useEffect(() => {
    try {
      window.localStorage.setItem(PANE_STORAGE_KEY, JSON.stringify(paneLayout));
    } catch {
      /* ignore */
    }
  }, [paneLayout]);

  useEffect(() => {
    try {
      window.localStorage.setItem(DENSITY_STORAGE_KEY, density);
    } catch {
      /* ignore */
    }
  }, [density]);

  // Escape leaves fullscreen; it never closes the details pane implicitly.
  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreen]);

  // Pointer resizing of the left/right panes.
  useEffect(() => {
    const onMove = (event: PointerEvent): void => {
      const drag = dragRef.current;
      if (!drag) return;
      const delta = event.clientX - drag.startX;
      setPaneLayout((current) => ({
        ...current,
        ...(drag.side === "left"
          ? { leftWidth: clampWidth(drag.startWidth + delta, drag.startWidth) }
          : { rightWidth: clampWidth(drag.startWidth - delta, drag.startWidth) }),
      }));
    };
    const onUp = (): void => {
      dragRef.current = null;
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, []);

  const activeTrace: TraceState | null = snapshot.activeKey
    ? (snapshot.traces[snapshot.activeKey] ?? null)
    : null;
  const visibleTrace = useMemo(
    () => (activeTrace ? projectPlaybackTrace(activeTrace) : null),
    [activeTrace],
  );
  const frozen = activeTrace !== null && activeTrace.playbackThrough !== null;
  const visibleThrough = activeTrace
    ? (activeTrace.playbackThrough ?? activeTrace.throughSequence)
    : 0;
  const selectionOutsidePrefix =
    frozen && visibleTrace && snapshot.selection
      ? !prefixContainsSelection(activeTrace!, snapshot.selection)
      : false;
  const loadedRange = useMemo(() => {
    const dates = snapshot.runs
      .map((run) => run.updated_at)
      .filter((value): value is string => typeof value === "string")
      .sort();
    return dates.length > 0
      ? { from: dates[0] ?? null, to: dates[dates.length - 1] ?? null }
      : null;
  }, [snapshot.runs]);

  const handleSelect = useCallback(
    (selection: Selection): void => {
      store.getState().select(selection);
      store.getState().setViewportFollow(false);
    },
    [store],
  );

  const handleLocate = useCallback(
    (selection: Selection): void => {
      store.getState().select(selection);
      store.getState().setViewportFollow(false);
    },
    [store],
  );

  const handleViewportInteract = useCallback((): void => {
    if (store.getState().viewportFollow) store.getState().setViewportFollow(false);
  }, [store]);

  const handleHealthJump = useCallback(
    (issue: HealthIssue): void => {
      if (!visibleTrace) return;
      const { targets } = findHealthJumpTargets(visibleTrace, issue);
      const currentView = store.getState().view;
      const target = targets.find((candidate) => candidate.view === currentView) ?? targets[0];
      if (!target) return;
      if (target.view && target.view !== currentView) store.getState().setView(target.view);
      store.getState().select(target.selection);
      store.getState().setViewportFollow(false);
    },
    [store, visibleTrace],
  );

  const handleExport = useCallback(async (): Promise<void> => {
    if (!activeTrace) return;
    setExportError(null);
    try {
      const response = await api.exportTrace(activeTrace.sessionId, activeTrace.runId, {
        through: frozen ? visibleThrough : undefined,
      });
      const stamp = new Date().toISOString().replace(/[:.]/g, "-");
      downloadJson(`run-inspector-${activeTrace.runId}-${stamp}.json`, response);
    } catch (error) {
      setExportError(error instanceof Error ? error.message : String(error));
    }
  }, [activeTrace, api, frozen, visibleThrough]);

  const handleCopyLink = useCallback(async (): Promise<void> => {
    const href = buildInspectorHref(window.location.href, snapshot.location);
    const ok = await copyText(href);
    setCopyStatus(ok ? "Link copied" : "Copy failed");
    window.setTimeout(() => setCopyStatus(null), 1_800);
  }, [snapshot.location]);

  const toggleLeft = useCallback((): void => {
    if (narrow) {
      setDrawer((current) => (current === "left" ? null : "left"));
      return;
    }
    setPaneLayout((current) => ({ ...current, leftCollapsed: !current.leftCollapsed }));
  }, [narrow]);

  const toggleRight = useCallback((): void => {
    if (narrow) {
      setDrawer((current) => (current === "right" ? null : "right"));
      return;
    }
    setPaneLayout((current) => ({ ...current, rightCollapsed: !current.rightCollapsed }));
  }, [narrow]);

  const startResize = (side: "left" | "right", event: React.PointerEvent): void => {
    event.preventDefault();
    dragRef.current = {
      side,
      startX: event.clientX,
      startWidth: side === "left" ? paneLayout.leftWidth : paneLayout.rightWidth,
    };
  };

  const resizeByKeyboard = (side: "left" | "right", delta: number): void => {
    setPaneLayout((current) => ({
      ...current,
      ...(side === "left"
        ? { leftWidth: clampWidth(current.leftWidth + delta, current.leftWidth) }
        : { rightWidth: clampWidth(current.rightWidth - delta, current.rightWidth) }),
    }));
  };

  const eventRounds = useMemo<readonly EventRound[]>(() => {
    if (!visibleTrace) return [];
    return toEventRounds(buildRounds(visibleTrace)).map((round) => ({
      id: round.roundId,
      label: round.label,
      fromSequence: round.startSequence,
      throughSequence: round.endSequence ?? visibleTrace.throughSequence,
    }));
  }, [visibleTrace]);

  const renderView = (): React.JSX.Element | null => {
    if (!visibleTrace) {
      return (
        <div className="empty-state">
          <h2>No run selected</h2>
          <p className="muted">
            Pick a run in the list or open an authorized deep link
            (<code>?session_id=…&amp;run_id=…&amp;view=graph</code>).
          </p>
        </div>
      );
    }
    const common = {
      trace: visibleTrace,
      selection: snapshot.selection,
      onSelect: handleSelect,
    };
    switch (snapshot.view) {
      case "events":
        return (
          <EventsView
            {...common}
            api={api}
            visibleThrough={visibleThrough}
            followLive={snapshot.followLive}
            onFollowLiveChange={(followLive) => store.getState().setFollowLive(followLive)}
            onLocate={handleLocate}
            rounds={eventRounds}
          />
        );
      case "graph":
        return (
          <Suspense fallback={<p className="muted">Loading graph…</p>}>
            <GraphView
              {...common}
              density={density}
              onDensityChange={setDensity}
              onViewportInteract={handleViewportInteract}
            />
          </Suspense>
        );
      case "sequence":
        return (
          <Suspense fallback={<p className="muted">Loading sequence…</p>}>
            <SequenceView
              {...common}
              followLive={snapshot.followLive}
              onLocate={handleLocate}
              onViewportInteract={handleViewportInteract}
            />
          </Suspense>
        );
      case "trace":
        return <TraceWaterfall {...common} />;
      default:
        return null;
    }
  };

  const leftPane = (
    <div className="pane-column left-column">
      <RunList
        runs={snapshot.runs}
        activeRunId={activeTrace?.runId ?? null}
        loading={snapshot.runsLoading}
        error={snapshot.runsError}
        nextCursor={snapshot.runsNextCursor}
        filter={snapshot.runsFilter}
        loadedRange={loadedRange}
        onFilterChange={(filter) =>
          store.getState().setRunsFilter({ ...snapshot.runsFilter, ...filter } as RunListFilter)
        }
        onSelect={(sessionId, runId) => {
          store.getState().openRun(sessionId, runId);
          if (narrow) setDrawer(null);
        }}
        onReload={() => void store.getState().loadRuns(true)}
        onLoadMore={() => void store.getState().loadMoreRuns()}
      />
    </div>
  );

  const rightPane = (
    <div className="pane-column right-column">
      <EvidencePanel
        trace={visibleTrace}
        selection={snapshot.selection}
        api={api}
        visibleThrough={visibleThrough}
        onSelect={handleSelect}
        onLocate={handleLocate}
      />
    </div>
  );

  const centerPane = (
    <section className="center-column" aria-label="Inspector view">
      <Toolbar
        view={snapshot.view}
        onView={(view: InspectorView) => store.getState().setView(view)}
        phase={activeTrace?.phase ?? "loading"}
        conflict={activeTrace?.conflict === true}
        followLive={snapshot.followLive}
        onFollowLive={(followLive) => store.getState().setFollowLive(followLive)}
        viewportFollow={snapshot.viewportFollow}
        onViewportFollow={(viewportFollow) => store.getState().setViewportFollow(viewportFollow)}
        onReload={() => void store.getState().reload()}
        runId={activeTrace?.runId ?? null}
        throughSequence={activeTrace?.throughSequence ?? 0}
        confirmedThrough={activeTrace?.confirmedThrough ?? 0}
        playbackThrough={activeTrace?.playbackThrough ?? null}
        onToggleFullscreen={() => setFullscreen((value) => !value)}
        fullscreen={fullscreen}
        onToggleLeft={toggleLeft}
        onToggleRight={toggleRight}
        leftCollapsed={paneLayout.leftCollapsed}
        rightCollapsed={paneLayout.rightCollapsed}
      />
      {activeTrace && activeTrace.phase === "unobservable" ? (
        <p className="notice-banner warning-text" role="status">
          Observation unavailable: this run does not exist or the current identity is not
          authorized. Nothing is fabricated from the URL; the page never grants access.
        </p>
      ) : null}
      {activeTrace && activeTrace.phase === "stale" ? (
        <p className="notice-banner warning-text" role="status">
          Observation is stale: the connection stopped confirming new durable facts. The last
          confirmed prefix stays readable; reconnect resumes from it.
        </p>
      ) : null}
      {selectionOutsidePrefix ? (
        <div className="notice-banner warning-text" role="status" data-testid="outside-prefix-notice">
          Selection is outside the frozen prefix (visible through seq {visibleThrough}).
          <button
            type="button"
            className="link-button"
            onClick={() => void store.getState().exitPlayback()}
          >
            Return to latest
          </button>
        </div>
      ) : null}
      {activeTrace ? (
        <ReplayBar
          trace={visibleTrace ?? activeTrace}
          onFreeze={() => store.getState().freezePlayback()}
          onExit={() => void store.getState().exitPlayback()}
          onSeek={(through) => store.getState().setPlaybackThrough(through)}
          onStep={(direction) => store.getState().stepPlayback(direction)}
          onJump={(edge) => store.getState().jumpPlayback(edge)}
          exiting={activeTrace.phase === "catching_up"}
        />
      ) : null}
      {activeTrace && activeTrace.nextCursor ? (
        <div className="pagination-row">
          <span className="muted small">
            Snapshot pages are partial: {visibleTrace?.events.length ?? 0} events loaded.
          </span>
          <button
            type="button"
            className="ghost-button"
            onClick={() => void store.getState().loadNextSnapshotPage()}
          >
            Load more events
          </button>
        </div>
      ) : null}
      {exportError ? (
        <p className="error-text" role="alert">
          Export failed: {exportError}
        </p>
      ) : null}
      <div className={`view-surface ${fullscreen ? "is-fullscreen" : ""}`}>{renderView()}</div>
    </section>
  );

  return (
    <div className={`app-shell ${narrow ? "is-narrow" : ""} ${fullscreen ? "has-fullscreen" : ""}`}>
      <header className="app-topbar">
        <div className="topbar-brand">
          <h1>Harness Run Inspector</h1>
          <span className="muted small">V2 workbench</span>
        </div>
        <div className="topbar-status">
          <span className={`connection-badge api-${snapshot.apiMode}`} title="Read-only data source">
            {snapshot.apiMode === "http" ? "live API" : "fixture"} ·{" "}
            {activeTrace?.phase ?? "idle"}
          </span>
          {activeTrace ? (
            <span className="muted small" title="Durable prefix shown by all views">
              visible through seq {visibleThrough}
            </span>
          ) : null}
          <button
            type="button"
            className={`button button-sm ${healthOpen ? "is-primary" : ""}`}
            aria-pressed={healthOpen}
            onClick={() => setHealthOpen((open) => !open)}
            disabled={!activeTrace}
          >
            Health
          </button>
          <button
            type="button"
            className="button button-sm"
            onClick={() => void handleExport()}
            disabled={!activeTrace}
          >
            Export JSON
          </button>
          <button type="button" className="button button-sm" onClick={() => void handleCopyLink()}>
            Copy link
          </button>
          {copyStatus ? (
            <span className="muted small" role="status">
              {copyStatus}
            </span>
          ) : null}
        </div>
      </header>

      {visibleTrace ? (
        <RunHeader trace={visibleTrace} visibleThrough={visibleThrough} frozen={frozen} />
      ) : null}

      <main
        className={`app-workbench ${narrow ? "is-narrow" : ""}`}
        style={
          {
            "--pane-left": `${paneLayout.leftCollapsed && !narrow ? 0 : paneLayout.leftWidth}px`,
            "--pane-left-splitter": `${paneLayout.leftCollapsed && !narrow ? 0 : 6}px`,
            "--pane-right-splitter": `${paneLayout.rightCollapsed && !narrow ? 0 : 6}px`,
            "--pane-right": `${paneLayout.rightCollapsed && !narrow ? 0 : paneLayout.rightWidth}px`,
          } as React.CSSProperties
        }
      >
        {narrow ? (
          centerPane
        ) : (
          <>
            {!paneLayout.leftCollapsed ? (
              <aside className="workbench-pane pane-left">{leftPane}</aside>
            ) : null}
            {!paneLayout.leftCollapsed ? (
              <div
                className="pane-splitter pane-splitter-left"
                role="separator"
                aria-orientation="vertical"
                aria-label="Resize run list pane"
                tabIndex={0}
                onPointerDown={(event) => startResize("left", event)}
                onKeyDown={(event) => {
                  if (event.key === "ArrowLeft") resizeByKeyboard("left", -16);
                  if (event.key === "ArrowRight") resizeByKeyboard("left", 16);
                }}
              />
            ) : null}
            {centerPane}
            {!paneLayout.rightCollapsed ? (
              <div
                className="pane-splitter pane-splitter-right"
                role="separator"
                aria-orientation="vertical"
                aria-label="Resize details pane"
                tabIndex={0}
                onPointerDown={(event) => startResize("right", event)}
                onKeyDown={(event) => {
                  if (event.key === "ArrowLeft") resizeByKeyboard("right", 16);
                  if (event.key === "ArrowRight") resizeByKeyboard("right", -16);
                }}
              />
            ) : null}
            {!paneLayout.rightCollapsed ? (
              <aside className="workbench-pane pane-right">{rightPane}</aside>
            ) : null}
          </>
        )}
      </main>

      {narrow && drawer ? (
        <div className="drawer-backdrop" role="presentation" onClick={() => setDrawer(null)}>
          <aside
            className={`workbench-drawer drawer-${drawer}`}
            role="dialog"
            aria-label={drawer === "left" ? "Runs" : "Details"}
            onClick={(event) => event.stopPropagation()}
          >
            <header className="pane-header">
              <h2>{drawer === "left" ? "Runs" : "Details"}</h2>
              <button type="button" className="link-button" onClick={() => setDrawer(null)}>
                Close
              </button>
            </header>
            <div className="drawer-body">{drawer === "left" ? leftPane : rightPane}</div>
          </aside>
        </div>
      ) : null}

      <HealthPanel
        trace={visibleTrace}
        open={healthOpen}
        onClose={() => setHealthOpen(false)}
        onJump={handleHealthJump}
        onRefresh={() => void store.getState().refreshHealth()}
      />
      <nav className="view-shortcuts" aria-label="View shortcuts">
        {INSPECTOR_VIEWS.map((view) => (
          <button
            key={view}
            type="button"
            className="link-button"
            onClick={() => store.getState().setView(view)}
          >
            {view}
          </button>
        ))}
      </nav>
    </div>
  );
}
