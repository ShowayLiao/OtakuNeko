"use client";

// GENUI-R3 display preferences (front-end only).
//
// Model/agent capability configuration stays in the existing model settings,
// and external media provider credentials stay in the existing provider/integration
// settings. This store only controls how rich content is *displayed*.
//
// Persisted in localStorage under GENUI_PREF_STORAGE_KEY; settings centre UI and
// rich renderer both subscribe through `subscribeGenuiPreferences`.

import { useSyncExternalStore } from "react";

export const GENUI_PREF_STORAGE_KEY = "nkn:genui:prefs:v1";

export type GenuiDisplayMode = "auto" | "text";
export type GenuiDensity = "compact" | "standard" | "cozy";
export type GenuiImages = "on" | "off";
export type GenuiDefaultLayout = "grid" | "carousel" | "list";

export interface GenuiPreferences {
  /** Master switch: off renders every rich message as plain text. */
  enabled: boolean;
  /** auto = model decides; text = always plain text for v1 and v2 cards. */
  displayMode: GenuiDisplayMode;
  density: GenuiDensity;
  /** on = show allowlisted remote images; off = text placeholders only. */
  images: GenuiImages;
  animations: boolean;
  defaultLayout: GenuiDefaultLayout;
}

export const GENUI_PREF_DEFAULTS: GenuiPreferences = {
  enabled: true,
  displayMode: "auto",
  density: "standard",
  images: "on",
  animations: true,
  defaultLayout: "grid",
};

let current: GenuiPreferences = GENUI_PREF_DEFAULTS;
let snapshot = "";
let hydrated = false;

const listeners = new Set<() => void>();

/** Parse persisted preferences, normalizing legacy aliases (#rich → auto, auto → on). */
export function parseGenuiPreferences(raw: string | null): GenuiPreferences | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<Record<string, unknown>> | null;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    // Legacy keys: "rich" was an alias of "auto"; images "auto" meant "on".
    const rawDisplayMode = parsed.displayMode;
    const displayMode: GenuiDisplayMode =
      rawDisplayMode === "text"
        ? "text"
        : rawDisplayMode === "auto" || rawDisplayMode === "rich"
          ? "auto"
          : GENUI_PREF_DEFAULTS.displayMode;
    const rawImages = parsed.images;
    const images: GenuiImages =
      rawImages === "off"
        ? "off"
        : rawImages === "on" || rawImages === "auto"
          ? "on"
          : GENUI_PREF_DEFAULTS.images;
    return {
      enabled: typeof parsed.enabled === "boolean" ? parsed.enabled : GENUI_PREF_DEFAULTS.enabled,
      displayMode,
      density:
        parsed.density === "compact" || parsed.density === "standard" || parsed.density === "cozy"
          ? parsed.density
          : GENUI_PREF_DEFAULTS.density,
      images,
      animations:
        typeof parsed.animations === "boolean" ? parsed.animations : GENUI_PREF_DEFAULTS.animations,
      defaultLayout:
        parsed.defaultLayout === "grid" ||
        parsed.defaultLayout === "carousel" ||
        parsed.defaultLayout === "list"
          ? parsed.defaultLayout
          : GENUI_PREF_DEFAULTS.defaultLayout,
    };
  } catch {
    return null;
  }
}

function persist(next: GenuiPreferences): void {
  try {
    window.localStorage.setItem(GENUI_PREF_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // localStorage may be unavailable (private mode / quota); display still works.
  }
}

function publish(next: GenuiPreferences): void {
  current = next;
  snapshot = JSON.stringify(next);
  applyToDocument(next);
  listeners.forEach((listener) => listener());
}

function ensureHydrated(): void {
  if (hydrated || typeof window === "undefined") return;
  hydrated = true;
  const stored = parseGenuiPreferences(window.localStorage.getItem(GENUI_PREF_STORAGE_KEY));
  if (stored) {
    current = stored;
    snapshot = JSON.stringify(stored);
  }
  applyToDocument(current);
}

/** Applies CSS hooks so global styles can react without a provider tree. */
export function applyToDocument(prefs: GenuiPreferences): void {
  if (typeof document === "undefined") return;
  const { documentElement } = document;
  documentElement.dataset.genuiEnabled = prefs.enabled ? "1" : "0";
  documentElement.dataset.genuiImages = prefs.images;
  documentElement.dataset.genuiAnimations = prefs.animations ? "on" : "off";
  documentElement.dataset.genuiDensity = prefs.density;
  documentElement.dataset.genuiLayout = prefs.defaultLayout;
}

export function getGenuiPreferences(): GenuiPreferences {
  ensureHydrated();
  return current;
}

export function setGenuiPreferences(patch: Partial<GenuiPreferences>): GenuiPreferences {
  ensureHydrated();
  const next: GenuiPreferences = { ...current, ...patch };
  if (snapshot === JSON.stringify(next)) return current;
  persist(next);
  publish(next);
  return current;
}

export function resetGenuiPreferences(): GenuiPreferences {
  return setGenuiPreferences(GENUI_PREF_DEFAULTS);
}

export function subscribeGenuiPreferences(listener: () => void): () => void {
  ensureHydrated();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getGenuiPreferencesSnapshot(): string {
  ensureHydrated();
  return snapshot || JSON.stringify(current);
}

/** True when the message body should be rendered as plain text. */
export function shouldRenderRichContent(prefs: GenuiPreferences = getGenuiPreferences()): boolean {
  return prefs.enabled && prefs.displayMode !== "text";
}

/** Resolves the effective collection layout: explicit model layout wins; preference is the fallback. */
export function resolveCollectionLayout(
  requested: GenuiPreferences["defaultLayout"] | "grid" | "carousel" | "list" | undefined,
  prefs: GenuiPreferences = getGenuiPreferences(),
): GenuiPreferences["defaultLayout"] {
  if (requested === "grid" || requested === "carousel" || requested === "list") return requested;
  return prefs.defaultLayout;
}

export function useGenuiPreferences(): GenuiPreferences {
  const raw = useSyncExternalStore(
    subscribeGenuiPreferences,
    getGenuiPreferencesSnapshot,
    () => snapshot || JSON.stringify(GENUI_PREF_DEFAULTS),
  );
  return raw ? (JSON.parse(raw) as GenuiPreferences) : GENUI_PREF_DEFAULTS;
}
