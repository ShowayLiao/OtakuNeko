"use client";

import { useParams } from "next/navigation";
import { McpDetailPage } from "@/features/Integrations/McpDetailPage";

/**
 * Generic MCP service detail route: any server registered in the backend
 * runtime directory renders through the same manifest-driven page.
 */
export default function McpServerDetailRoutePage() {
  const params = useParams<{ id: string | string[] }>();
  const raw = params?.id;
  const serverId = Array.isArray(raw) ? (raw[0] ?? "") : (raw ?? "");
  return <McpDetailPage serverId={serverId} />;
}
