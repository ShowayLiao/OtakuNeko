import type { Page } from "@playwright/test";

/**
 * Synthetic browser model key. It must never appear in page text or URLs; it is
 * only expected inside the provider settings entry it was seeded into and in
 * the `X-Model-Credential` header of model commands.
 */
export const MODEL_CREDENTIAL = "SYNTHETIC_MODEL_CREDENTIAL_CANARY";

/** Seeded provider used by the browser BYOK chat flow. */
export const SEEDED_CHAT_MODEL = {
  name: "deepseek-flash",
  endpoint: "https://api.deepseek.com",
} as const;

export const PROVIDER_KEY_STORAGE = "lobe-api-keys-storage";

const disabled = (endpoint: string) => ({ enabled: false, apiKey: "", endpoint });

/**
 * Zustand `persist` payload for `useApiStore`. DeepSeek is the only enabled
 * provider with a key so the chat page deterministically auto-selects
 * `deepseek-flash` while every other provider stays at its built-in default.
 */
export const seededProviderConfig = {
  openai: { ...disabled("https://api.openai.com/v1"), proxyUrl: "" },
  azure: {
    ...disabled(""),
    deploymentName: "",
    apiVersion: "2024-02-15-preview",
  },
  google: disabled("https://generativelanguage.googleapis.com/v1beta/openai/"),
  anthropic: disabled("https://api.anthropic.com"),
  deepseek: {
    enabled: true,
    apiKey: MODEL_CREDENTIAL,
    endpoint: SEEDED_CHAT_MODEL.endpoint,
  },
  moonshot: disabled("https://api.moonshot.cn/v1"),
  qwen: disabled("https://dashscope.aliyuncs.com/compatible-mode/v1"),
  zhipu: disabled("https://open.bigmodel.cn/api/paas/v4"),
  minimax: disabled("https://api.minimax.chat/v1"),
  yi: disabled("https://api.lingyiwanwu.com/v1"),
  stepfun: disabled("https://api.stepfun.com/v1"),
  ollama: { enabled: false, apiKey: "ollama", endpoint: "http://localhost:11434/v1" },
  groq: disabled("https://api.groq.com/openai/v1"),
  perplexity: disabled("https://api.perplexity.ai"),
  mistral: disabled("https://api.mistral.ai/v1"),
};

/**
 * Seeds the persisted provider settings before the app boots. Call this before
 * `page.goto()`; the persisted store hydrates on the next document load.
 */
export async function seedChatModel(page: Page) {
  await page.addInitScript(
    (seed) => {
      // Playwright also injects init scripts in child frames. The model
      // configuration belongs only to the top-level app, never to a work.
      if (window !== window.top || !/^https?:$/.test(window.location.protocol)) return;
      window.localStorage.setItem(
        seed.storageKey,
        JSON.stringify({ state: { config: seed.config }, version: 1 }),
      );
    },
    { storageKey: PROVIDER_KEY_STORAGE, config: seededProviderConfig },
  );
}

/**
 * Isolates fake-backend browser cases from sessions left by earlier tests in
 * the shared scripted backend. Call after local authentication is established
 * and before reloading the chat page.
 */
export async function clearFakeAgentSessions(page: Page): Promise<void> {
  await page.evaluate(async () => {
    // Chat scenarios start with a returning synthetic owner, before the page reload.
    const settings = await fetch("/api/v2/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({
        settings: { onboarding: { dismissed: true, chat_disclosure_ack_version: "v1" } },
      }),
    });
    if (!settings.ok) throw new Error("fake owner settings failed: " + settings.status);
    const list = await fetch("/api/v2/agent/sessions?limit=50", {
      credentials: "same-origin",
    });
    if (!list.ok) {
      throw new Error(`fake session reset failed: list ${list.status}`);
    }
    const body = (await list.json()) as {
      items?: Array<{ session_id: string }>;
    };
    for (const item of body.items ?? []) {
      const removed = await fetch(
        `/api/v2/agent/sessions/${encodeURIComponent(item.session_id)}`,
        { method: "DELETE", credentials: "same-origin" },
      );
      if (removed.status !== 204 && removed.status !== 404) {
        throw new Error(`fake session reset failed: delete ${removed.status}`);
      }
    }
  });
  await page.evaluate(() =>
    window.dispatchEvent(new Event("agent:identity-changed")),
  );
}
