import { create } from 'zustand';
import { persist, type PersistStorage, type StorageValue } from 'zustand/middleware';
import {
  getCloudCredentialScope,
  isCloudIdentityMode,
  setCloudCredentialScope,
} from '@/services/agent/identity';

// --- 1. 定义配置结构 ---

export interface ProviderConfig {
  enabled: boolean;
  apiKey: string;
  endpoint?: string;      // 大多数兼容 OpenAI 协议的服务商都需要这个
  proxyUrl?: string;      // 专门为 OpenAI 设计的代理地址
  deploymentName?: string;// 专门为 Azure 设计的模型部署名
  apiVersion?: string;    // 专门为 Azure 设计的 API 版本
  contextWindow?: number; // 该服务商模型的真实上下文窗口（token），留空由后端配置决定
  maxOutputTokens?: number; // 该服务商模型的单次最大输出（token），留空由后端按窗口比例决定
}

export type ProviderConfigValue = ProviderConfig[keyof ProviderConfig];

export interface ApiStoreState {
  // 存储所有服务商的配置
  config: {
    // === 国际主流 ===
    openai: ProviderConfig;
    azure: ProviderConfig;
    google: ProviderConfig;    // Gemini
    anthropic: ProviderConfig; // Claude
    
    // === 国产模型 (全部支持 OpenAI 兼容协议) ===
    deepseek: ProviderConfig;  // 深度求索
    moonshot: ProviderConfig;  // Kimi / 月之暗面
    qwen: ProviderConfig;      // 通义千问 (阿里云 DashScope)
    zhipu: ProviderConfig;     // 智谱 GLM (BigModel)
    minimax: ProviderConfig;   // 海螺 (MiniMax)
    yi: ProviderConfig;        // 零一万物 (01.AI)
    stepfun: ProviderConfig;   // 阶跃星辰
    
    // === 其他 & 本地 ===
    ollama: ProviderConfig;    // 本地模型
    groq: ProviderConfig;      // 极速推理
    perplexity: ProviderConfig;// 联网搜索模型
    mistral: ProviderConfig;   // 法国开源之光
  };

  // 动作
  setProviderConfig: (provider: keyof ApiStoreState['config'], field: keyof ProviderConfig, value: ProviderConfigValue) => void;
  getProviderConfig: (provider: keyof ApiStoreState['config']) => ProviderConfig;
  clearAllKeys: () => void;
}

/** 服务商标识（与持久化配置的顶层 key 一致）。 */
export type ProviderKey = keyof ApiStoreState['config'];

// --- 2. 默认配置 (包含官方 Endpoints) ---

export const DEFAULT_PROVIDER_CONFIG: ApiStoreState['config'] = {
  // === 国际 ===
  openai: { 
    enabled: true, 
    apiKey: '', 
    endpoint: 'https://api.openai.com/v1',
    proxyUrl: ''
  },
  azure: { 
    enabled: false, 
    apiKey: '', 
    endpoint: '', // 格式通常为 https://{resource-name}.openai.azure.com
    deploymentName: '', 
    apiVersion: '2024-02-15-preview' 
  },
  google: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://generativelanguage.googleapis.com/v1beta/openai/' // Gemini 的 OpenAI 兼容地址
  },
  anthropic: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.anthropic.com' 
  },

  // === 国产 (Endpoint 均为官方兼容接口) ===
  deepseek: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.deepseek.com' 
  },
  moonshot: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.moonshot.cn/v1' 
  },
  qwen: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://dashscope.aliyuncs.com/compatible-mode/v1' 
  },
  zhipu: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://open.bigmodel.cn/api/paas/v4' 
  },
  minimax: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.minimax.chat/v1' 
  },
  yi: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.lingyiwanwu.com/v1' 
  },
  stepfun: {
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.stepfun.com/v1' 
  },

  // === 其他 ===
  ollama: { 
    enabled: false, 
    apiKey: 'ollama', // Ollama 通常不需要 Key，但某些客户端库可能需要非空值
    endpoint: 'http://localhost:11434/v1' // 注意：加上 /v1 以适配 OpenAI SDK
  },
  groq: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.groq.com/openai/v1' 
  },
  perplexity: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.perplexity.ai' 
  },
  mistral: { 
    enabled: false, 
    apiKey: '', 
    endpoint: 'https://api.mistral.ai/v1' 
  },
};

// --- 3. 创建 Store ---

/** Local mode keeps the legacy shared localStorage bucket. */
export const API_KEYS_STORAGE_KEY = 'lobe-api-keys-storage';

function freshDefaultProviderConfig(): ApiStoreState['config'] {
  return JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)) as ApiStoreState['config'];
}

/**
 * Local mode persists provider credentials in localStorage exactly as before.
 * Cloud mode uses tab-scoped sessionStorage keyed by the signed-in user_id so
 * another account (or another tab's account) never shares BYOK credentials.
 */
function currentApiKeyStorage(): Storage | null {
  if (typeof window === 'undefined') return null;
  try {
    return isCloudIdentityMode() ? window.sessionStorage : window.localStorage;
  } catch {
    return null;
  }
}

function currentApiKeyStorageKey(name: string): string | null {
  if (!isCloudIdentityMode()) return name;
  const scope = getCloudCredentialScope();
  return scope ? `${name}:${scope}` : null;
}

function removeLocalApiKeys(name: string = API_KEYS_STORAGE_KEY): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(name);
  } catch {
    // Storage may be unavailable (private mode); memory is still cleared.
  }
}

function removePersistedApiKeys(name: string = API_KEYS_STORAGE_KEY): void {
  if (typeof window === 'undefined') return;
  removeLocalApiKeys(name);
  try {
    const session = window.sessionStorage;
    session.removeItem(name);
    for (let index = session.length - 1; index >= 0; index -= 1) {
      const key = session.key(index);
      if (key?.startsWith(`${name}:`)) session.removeItem(key);
    }
  } catch {
    // Ignore unavailable sessionStorage.
  }
}

const persistedApiStorage: PersistStorage<ApiStoreState> = {
  getItem: (name) => {
    const storage = currentApiKeyStorage();
    const key = currentApiKeyStorageKey(name);
    if (!storage || !key) return null;
    try {
      const raw = storage.getItem(key);
      return raw === null ? null : (JSON.parse(raw) as StorageValue<ApiStoreState>);
    } catch {
      return null;
    }
  },
  setItem: (name, value) => {
    const storage = currentApiKeyStorage();
    const key = currentApiKeyStorageKey(name);
    // No confirmed Cloud identity yet: never spill credentials into shared storage.
    if (!storage || !key) return;
    try {
      storage.setItem(key, JSON.stringify(value));
    } catch {
      // Quota/privacy failures keep the in-memory configuration only.
    }
  },
  removeItem: (name) => removePersistedApiKeys(name),
};

/**
 * Cloud mode just became known: remove any legacy/shared credential store and
 * reset memory. The signed-in user's tab-scoped bucket is adopted after `/me`.
 */
export function enterCloudModelCredentialMode(): void {
  setCloudCredentialScope(null);
  useApiStore.setState({ config: freshDefaultProviderConfig() });
  // Only the shared local bucket is dropped here; tab-scoped Cloud buckets
  // stay for the confirmed user adoption (other users are pruned there).
  removeLocalApiKeys();
}

/**
 * Bind cloud BYOK persistence to the confirmed user_id. Switching scope drops
 * every other Cloud user's tab-scoped bucket before restoring this user's own
 * still-open-tab settings.
 */
export async function activateCloudModelCredentials(userId: string): Promise<void> {
  if (!isCloudIdentityMode()) return;
  if (getCloudCredentialScope() === userId) return;
  setCloudCredentialScope(null);
  useApiStore.setState({ config: freshDefaultProviderConfig() });
  if (typeof window !== 'undefined') {
    try {
      const session = window.sessionStorage;
      const ownKey = `${API_KEYS_STORAGE_KEY}:${userId}`;
      for (let index = session.length - 1; index >= 0; index -= 1) {
        const key = session.key(index);
        if (
          key !== null &&
          (key === API_KEYS_STORAGE_KEY || key.startsWith(`${API_KEYS_STORAGE_KEY}:`)) &&
          key !== ownKey
        ) {
          session.removeItem(key);
        }
      }
    } catch {
      // Ignore unavailable sessionStorage.
    }
  }
  setCloudCredentialScope(userId);
  await Promise.resolve(useApiStore.persist.rehydrate());
}

/**
 * Explicit logout, auth expiry and Cloud identity changes must make BYOK
 * credentials unreachable for the next account, even if logout networking fails.
 */
export function clearCloudModelCredentials(): void {
  setCloudCredentialScope(null);
  useApiStore.setState({ config: freshDefaultProviderConfig() });
  removePersistedApiKeys();
}

export const useApiStore = create<ApiStoreState>()(
  persist(
    (set, get) => ({
      config: DEFAULT_PROVIDER_CONFIG,

      setProviderConfig: (provider, field, value) =>
        set((state) => ({
          config: {
            ...state.config,
            [provider]: {
              ...state.config[provider],
              [field]: value,
            },
          },
        })),

      getProviderConfig: (provider) => {
        return get().config[provider];
      },

      clearAllKeys: () => {
        set({ config: freshDefaultProviderConfig() });
      }
    }),
    {
      name: API_KEYS_STORAGE_KEY,
      storage: persistedApiStorage,
      version: 1, // 版本控制，方便后续迁移数据
    }
  )
);
