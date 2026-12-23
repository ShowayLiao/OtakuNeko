import { NekoWordmark } from "@/components/brand";

export default function Loading() {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="页面加载中"
      className="flex min-h-[60dvh] w-full flex-col items-center justify-center gap-3 px-6"
      style={{ background: "var(--ds-surface-main)" }}
    >
      <NekoWordmark height={28} variant="wave" play="loop" label="NekoMeow" />
      <span className="text-xs text-[var(--ds-text-tertiary)]">正在加载...</span>
    </div>
  );
}
