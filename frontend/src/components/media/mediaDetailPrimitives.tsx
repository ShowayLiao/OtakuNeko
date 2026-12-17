import type { ReactNode } from "react";

export type DetailTab = "overview" | "details";

export const MEDIA_DETAIL_TABS: ReadonlyArray<{ id: DetailTab; label: string }> = [
  { id: "overview", label: "概览" },
  { id: "details", label: "详细资料" },
];

export function SectionTitle({ children }: { children: ReactNode }) {
  return <h4 className="media-detail__section-title">{children}</h4>;
}
