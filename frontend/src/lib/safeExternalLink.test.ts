import { describe, expect, it } from "vitest";
import {
  MAX_SAFE_EXTERNAL_URL_LENGTH,
  safeExternalHost,
  toSafeExternalHref,
} from "./safeExternalLink";

describe("toSafeExternalHref", () => {
  it("accepts absolute http and https URLs unchanged", () => {
    expect(toSafeExternalHref("https://example.com/guide")).toBe(
      "https://example.com/guide",
    );
    expect(toSafeExternalHref("http://example.com")).toBe(
      "http://example.com",
    );
  });

  it("trims surrounding whitespace", () => {
    expect(toSafeExternalHref("  https://example.com/guide  ")).toBe(
      "https://example.com/guide",
    );
  });

  it("rejects non-http protocols", () => {
    expect(toSafeExternalHref("javascript:alert(1)")).toBeNull();
    expect(toSafeExternalHref("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(toSafeExternalHref("file:///C:/Windows/win.ini")).toBeNull();
    expect(toSafeExternalHref("ftp://example.com/file")).toBeNull();
    expect(toSafeExternalHref("mailto:someone@example.com")).toBeNull();
  });

  it("rejects relative, empty and non-string values", () => {
    expect(toSafeExternalHref("/guide")).toBeNull();
    expect(toSafeExternalHref("#anchor")).toBeNull();
    expect(toSafeExternalHref("")).toBeNull();
    expect(toSafeExternalHref("   ")).toBeNull();
    expect(toSafeExternalHref(null)).toBeNull();
    expect(toSafeExternalHref(undefined)).toBeNull();
  });

  it("strips embedded credentials instead of revealing them", () => {
    expect(
      toSafeExternalHref("https://user:secret@example.com/guide"),
    ).toBe("https://example.com/guide");
  });

  it("removes credential-like query parameters", () => {
    expect(
      toSafeExternalHref(
        "https://example.com/guide?token=abc&access_token=def&q=keep&api_key=ghi",
      ),
    ).toBe("https://example.com/guide?q=keep");
    expect(
      toSafeExternalHref("https://example.com/guide?session_id=abc"),
    ).toBe("https://example.com/guide");
  });

  it("enforces the URL length limit", () => {
    const prefix = "https://example.com/";
    const atLimit =
      prefix + "a".repeat(MAX_SAFE_EXTERNAL_URL_LENGTH - prefix.length);
    expect(atLimit.length).toBe(MAX_SAFE_EXTERNAL_URL_LENGTH);
    expect(toSafeExternalHref(atLimit)).toBe(atLimit);
    expect(toSafeExternalHref(atLimit + "a")).toBeNull();
  });
});

describe("safeExternalHost", () => {
  it("returns the display host for safe URLs only", () => {
    expect(safeExternalHost("https://news.example.org/story")).toBe(
      "news.example.org",
    );
    expect(safeExternalHost("javascript:alert(1)")).toBeNull();
    expect(safeExternalHost("https://user:pass@example.com/x")).toBe(
      "example.com",
    );
  });
});
