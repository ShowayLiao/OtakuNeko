import { describe, expect, it } from "vitest";
import {
  THEME_COLORS,
  contrastRatio,
  deriveNekoPalette,
  ensureNekoTileColor,
} from "./themeColors";

describe("NekoMeow mascot palette", () => {
  it("guarantees white-cat contrast >= 3.1:1 across all preset colors", () => {
    for (const option of THEME_COLORS) {
      const tile = ensureNekoTileColor(option.hex);
      expect(
        contrastRatio(tile, "#ffffff"),
        `${option.name} (${option.hex}) -> ${tile}`,
      ).toBeGreaterThanOrEqual(3.1);
    }
  });

  it("keeps already-accessible preset colors unchanged", () => {
    expect(ensureNekoTileColor("#0072F5")).toBe("#0072F5");
    expect(ensureNekoTileColor("#BD54C6")).toBe("#BD54C6");
    expect(ensureNekoTileColor("#F4416C")).toBe("#F4416C");
    expect(ensureNekoTileColor("#2C70FF")).toBe("#2C70FF");
  });

  it("darkens light/warm presets while keeping star and wordmark readable", () => {
    const lightPresets = ["#ffc0cb", "#F1AD63", "#EAB85E", "#78B885"];
    for (const hex of lightPresets) {
      for (const isDarkMode of [false, true]) {
        const palette = deriveNekoPalette(hex, isDarkMode);
        expect(palette.primary.toLowerCase()).not.toBe(hex.toLowerCase());
        expect(contrastRatio(palette.primary, "#ffffff")).toBeGreaterThanOrEqual(3.1);
        expect(contrastRatio(palette.star, palette.primary)).toBeGreaterThanOrEqual(1.9);
        expect(
          contrastRatio(palette.word, isDarkMode ? "#141720" : "#ffffff"),
        ).toBeGreaterThanOrEqual(3.6);
        expect(palette.ink).toBe(isDarkMode ? "#F7F8FF" : "#20212B");
      }
    }
  });

  it("handles extreme custom colors safely", () => {
    expect(contrastRatio(deriveNekoPalette("#ffffff", false).primary, "#ffffff")).toBeGreaterThanOrEqual(3.1);
    expect(deriveNekoPalette("#000000", true).ink).toBe("#F7F8FF");
    expect(contrastRatio(deriveNekoPalette("#f0c", false).primary, "#ffffff")).toBeGreaterThanOrEqual(3.1);
  });
});
