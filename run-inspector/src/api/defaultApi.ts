import type { InspectorApi } from "./inspector";
import { createHttpInspectorApi } from "./inspector";
import { createFixtureInspectorApi } from "./fixtures";

/**
 * Selects the data source once, at the edge of the app. Everything below consumes the
 * `InspectorApi` port, so switching to the real backend only replaces this factory.
 */
export function createDefaultInspectorApi(): InspectorApi {
  if (import.meta.env.VITE_INSPECTOR_API === "http") {
    return createHttpInspectorApi();
  }
  return createFixtureInspectorApi();
}
