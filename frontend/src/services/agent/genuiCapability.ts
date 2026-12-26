/**
 * GENUI 客户端能力协商（spec v1 / v2）。
 *
 * 能力端点复用现有的 `POST /api/v2/agent/models/capabilities`（与
 * `modelCheck.ts` 的模型能力探测同一路径与请求体）。后端在该响应顶层新增
 * 可选字段 `{"genui": {"spec_versions": [1, 2]}}`；客户端在自身支持的版本
 * （`RICH_SUPPORTED_SPEC_VERSIONS`）与服务端列表的交集中选最高版本，只有协商
 * 成功后才在 Run 请求体里发送顶层 `genui`。
 *
 * 这段逻辑保持无 UI、可单测：成功结果按“模型（endpoint + name）”缓存，
 * 避免切换模型后串用旧能力；失败退避一段时间再试，失败期间一律按“不支持”
 * 处理（`otaku-ui` 行会以降级文本显示），绝不猜测。
 */
import {
  isManagedTrialModelTarget,
  type AgentModelTarget,
} from "@/services/agent/modelCheck";
import { HTML_ARTIFACT } from "./htmlArtifact";
import { request } from "@/services/v2/http";
import {
  negotiateRichSpecVersion,
  type RichSpecVersion,
} from "@/components/rich/schema";

export interface GenuiSupport {
  supported: boolean;
  specVersions: readonly number[];
  /** Highest version supported by both sides; null when unsupported. */
  specVersion: RichSpecVersion | null;
  /** Forward only from clients with an isolated HTML consumer. */
  htmlArtifact?: typeof HTML_ARTIFACT;
}

export const UNAVAILABLE_GENUI_SUPPORT: GenuiSupport = {
  supported: false,
  specVersions: [],
  specVersion: null,
};

const REQUEST_TIMEOUT_MS = 2000;
const RETRY_AFTER_FAILURE_MS = 30_000;

const cachedByModel = new Map<string, GenuiSupport>();
const inflightByModel = new Map<string, Promise<GenuiSupport>>();
const failedAtByModel = new Map<string, number>();

function modelKey(model: AgentModelTarget): string {
  if (isManagedTrialModelTarget(model)) return "managed_trial";
  return `${model.endpoint}\n${model.name}`;
}

function parseSupport(body: unknown): GenuiSupport {
  const genui = (body as { genui?: { spec_versions?: unknown } } | null | undefined)?.genui;
  const rawVersions = Array.isArray(genui?.spec_versions) ? genui.spec_versions : [];
  const specVersions = rawVersions.filter(
    (value): value is number => typeof value === "number" && Number.isInteger(value),
  );
  const specVersion = negotiateRichSpecVersion(specVersions);
  const html = (body as {
    html_artifact?: { spec_versions?: unknown; kit_version?: unknown };
  } | null)?.html_artifact;
  const supportsHtml =
    specVersion === 2 &&
    html?.kit_version === HTML_ARTIFACT.kit_version &&
    Array.isArray(html.spec_versions) &&
    html.spec_versions.includes(HTML_ARTIFACT.spec_version);
  return {
    supported: specVersion !== null,
    specVersions,
    specVersion,
    ...(supportsHtml ? { htmlArtifact: HTML_ARTIFACT } : {}),
  };
}

/** 测试与“切换后端/模型”场景重置进程内缓存。 */
export function resetGenuiSupport(): void {
  cachedByModel.clear();
  inflightByModel.clear();
  failedAtByModel.clear();
}

/** Drop cached capability for one model (or all) so the next resolve re-fetches. */
export function invalidateGenuiSupport(model?: AgentModelTarget): void {
  if (!model) {
    cachedByModel.clear();
    inflightByModel.clear();
    failedAtByModel.clear();
    return;
  }
  const key = modelKey(model);
  cachedByModel.delete(key);
  inflightByModel.delete(key);
  failedAtByModel.delete(key);
}

export interface ResolveGenuiSupportOptions {
  /** Bypass cached success and failure backoff to revalidate current server state. */
  force?: boolean;
}

/**
 * Errors that prove the server-side GenUI deployment changed (for example the
 * operator switched OTAKUNEKO_GENUI_ENABLED off while this tab stayed open).
 * Callers invalidate the process cache and refresh their rendered capability
 * state; no extra capability probe is needed on every send.
 */
export function isGenuiCapabilityChangeError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const code = (error as { code?: unknown }).code;
  if (code === "genui_unavailable") return true;
  // ``reference_type_unavailable`` alone is the attachment error and must not
  // invalidate GenUI capability; only the explicit reference_invalid reason
  // below (missing GenUI negotiation) is a capability signal.
  if (code !== "reference_invalid") return false;
  const details = (error as { details?: unknown }).details;
  if (!details || typeof details !== "object") return false;
  return (details as { reason?: unknown }).reason === "reference_type_unavailable";
}

/**
 * 解析一次能力协商结果。缓存命中直接返回；失败按“不支持”收敛并在
 * `RETRY_AFTER_FAILURE_MS` 内不再重试，避免每条消息都多一次失败请求。
 */
export function resolveGenuiSupport(
  model: AgentModelTarget,
  options: ResolveGenuiSupportOptions = {},
): Promise<GenuiSupport> {
  const key = modelKey(model);
  if (!options.force) {
    const cached = cachedByModel.get(key);
    if (cached) return Promise.resolve(cached);
  }
  const inflight = inflightByModel.get(key);
  if (inflight) return inflight;
  if (!options.force) {
    const failedAt = failedAtByModel.get(key) ?? 0;
    if (failedAt !== 0 && Date.now() - failedAt < RETRY_AFTER_FAILURE_MS) {
      return Promise.resolve(UNAVAILABLE_GENUI_SUPPORT);
    }
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  const pending = request<unknown>("/agent/models/capabilities", {
    method: "POST",
    body: { schema_version: "1.0", model },
    redirect: "error",
    signal: controller.signal,
  })
    .then((body) => {
      const support = parseSupport(body);
      cachedByModel.set(key, support);
      failedAtByModel.delete(key);
      return support;
    })
    .catch(() => {
      // A failed forced revalidation must not leave an old "supported" answer
      // cached: the deployment may have just switched GenUI off.
      if (options.force) cachedByModel.delete(key);
      failedAtByModel.set(key, Date.now());
      return UNAVAILABLE_GENUI_SUPPORT;
    })
    .finally(() => {
      clearTimeout(timer);
      inflightByModel.delete(key);
    });
  inflightByModel.set(key, pending);
  return pending;
}
