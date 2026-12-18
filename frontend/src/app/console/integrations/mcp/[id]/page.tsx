"use client";

import { Suspense } from "react";

import { ExternalMcpDetailPage } from "@/features/Integrations/ExternalMcpDetailPage";

export default function ExternalMcpRoutePage() {
  // useSearchParams 要求 Suspense 边界；否则静态优化/构建时会报错。
  return (
    <Suspense fallback={null}>
      <ExternalMcpDetailPage />
    </Suspense>
  );
}
