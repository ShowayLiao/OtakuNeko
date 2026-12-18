/**
 * Theme bridge for the lab.
 *
 * The product app derives its appearance from `data-appearance` on <html>
 * (LobeProvider). Reusing that provider directly would drag in localStorage
 * and matchMedia side effects, so the lab replicates the minimal part: an antd
 * ConfigProvider algorithm + the semantic CSS variables in app/lab.css, driven
 * by `data-theme` on <html> and on the lab shell. The mapping is documented in
 * README.md as one of the contract differences for the real integration.
 */

import { theme as antdTheme, type ThemeConfig } from "antd";
import type { Theme } from "../spec/schema";

export function buildThemeConfig(theme: Theme): ThemeConfig {
  return {
    algorithm: theme === "dark" ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
    token: {
      colorPrimary: "#ff6600",
      borderRadius: 10,
      fontFamily:
        'system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
    },
    components: {
      Button: { controlHeight: 34 },
      Modal: { borderRadiusLG: 16 },
    },
  };
}

/** Mirrors what the real app does to <html>; kept tiny and side-effect only. */
export function applyThemeToDocument(theme: Theme): void {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = theme;
  // Approximation of the product attribute so shared CSS variable recipes can
  // be compared side by side in this lab.
  document.documentElement.dataset.appearance = theme;
}
