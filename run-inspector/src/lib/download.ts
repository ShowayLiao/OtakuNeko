/**
 * Client-side JSON download for the authorized export projection.
 *
 * The export route is read-only; the browser builds a transient object URL for a
 * Blob and revokes it right after the click. No download URL is persisted
 * anywhere (the address bar stays a locator only).
 */
export function exportFileName(runId: string, at: Date = new Date()): string {
  const stamp = at.toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const safeRun = runId.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 120) || "run";
  return `run-inspector-${safeRun}-${stamp}.json`;
}

export function downloadJson(filename: string, data: unknown): void {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
  }
  // Let the browser start the download before the transient URL disappears.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
