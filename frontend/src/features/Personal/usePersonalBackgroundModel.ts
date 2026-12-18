"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import {
  authorizeBackgroundModel,
  getModelReasoningCapabilities,
  revokeBackgroundModelAuthorization,
} from "@/services/agent/modelCheck";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { MODEL_LIST } from "@/store/models";
import { useApiStore, type ProviderKey } from "@/store/useApiStore";
import type { ReasoningSelection } from "@/store/useChatModelStore";

import {
  BACKGROUND_MODEL_SELECTION_KEY,
  BACKGROUND_REASONING_KEY,
  TOOL_CALLING_PROVIDERS,
  describeError,
  readLocalSetting,
  targetForBackgroundModel,
  type Feedback,
} from "./personalSettingsSupport";
import type { usePersonalLearningSettings } from "./usePersonalLearningSettings";

type SetBackgroundRuntime = ReturnType<
  typeof usePersonalLearningSettings
>["setBackgroundRuntime"];

/**
 * 后台模型选择 / 思考强度 / 授权状态（F4 Personal hook 拆分）。
 * `background_runtime` 由 usePersonalLearningSettings 持有，授权成功时通过注入的
 * setter 回写 model_authorized。
 */
export function usePersonalBackgroundModel(
  setBackgroundRuntime: SetBackgroundRuntime,
) {
  const identityGeneration = useRef(0);
  const providerConfigs = useApiStore((state) => state.config);
  const configuredBackgroundModels = MODEL_LIST.filter((model) => {
    if (!TOOL_CALLING_PROVIDERS.has(model.provider as ProviderKey)) return false;
    const config = providerConfigs[model.provider as ProviderKey];
    return Boolean(
      config?.enabled &&
        config.endpoint?.trim() &&
        (model.provider === "ollama" || config.apiKey.trim()),
    );
  });
  const firstBackgroundModel = configuredBackgroundModels[0];
  const [backgroundModelKey, setBackgroundModelKey] = useState(() =>
    readLocalSetting(BACKGROUND_MODEL_SELECTION_KEY, ""),
  );
  const storedBackgroundModelAvailable = configuredBackgroundModels.some(
    (model) => `${model.provider}:${model.id}` === backgroundModelKey,
  );
  const selectedBackgroundModelKey =
    (storedBackgroundModelAvailable ? backgroundModelKey : "") ||
    (firstBackgroundModel
      ? `${firstBackgroundModel.provider}:${firstBackgroundModel.id}`
      : "");
  const selectedBackgroundModel = configuredBackgroundModels.find(
    (model) => `${model.provider}:${model.id}` === selectedBackgroundModelKey,
  );
  const selectedBackgroundProvider = selectedBackgroundModel?.provider as
    | ProviderKey
    | undefined;
  const selectedBackgroundConfig = selectedBackgroundProvider
    ? providerConfigs[selectedBackgroundProvider]
    : undefined;
  const selectedBackgroundTarget = useMemo(
    () =>
      selectedBackgroundModel &&
      selectedBackgroundProvider &&
      selectedBackgroundConfig
        ? targetForBackgroundModel(
            selectedBackgroundProvider,
            selectedBackgroundModel.id,
            selectedBackgroundConfig,
          )
        : null,
    [
      selectedBackgroundModel,
      selectedBackgroundProvider,
      selectedBackgroundConfig,
    ],
  );
  const [backgroundReasoning, setBackgroundReasoning] =
    useState<ReasoningSelection>(
      () =>
        readLocalSetting(
          BACKGROUND_REASONING_KEY,
          "auto",
        ) as ReasoningSelection,
    );
  const [backgroundReasoningOptions, setBackgroundReasoningOptions] = useState<
    ReasoningSelection[]
  >(["auto"]);
  const [backgroundReasoningError, setBackgroundReasoningError] = useState<
    string | null
  >(null);
  const [backgroundModelAction, setBackgroundModelAction] = useState<
    "authorize" | "revoke" | null
  >(null);
  const [backgroundModelFeedback, setBackgroundModelFeedback] =
    useState<Feedback | null>(null);

  useEffect(() => {
    if (selectedBackgroundModelKey) {
      window.localStorage.setItem(
        BACKGROUND_MODEL_SELECTION_KEY,
        selectedBackgroundModelKey,
      );
    }
  }, [selectedBackgroundModelKey]);

  useEffect(() => {
    window.localStorage.setItem(BACKGROUND_REASONING_KEY, backgroundReasoning);
  }, [backgroundReasoning]);

  useEffect(() => {
    if (!selectedBackgroundTarget) {
      setBackgroundReasoningOptions(["auto"]);
      setBackgroundReasoningError(null);
      return;
    }
    const controller = new AbortController();
    setBackgroundReasoningError(null);
    void getModelReasoningCapabilities(
      selectedBackgroundTarget,
      controller.signal,
    )
      .then((capabilities) => {
        setBackgroundReasoningOptions(capabilities.selections);
        setBackgroundReasoning((current) =>
          capabilities.selections.includes(current)
            ? current
            : capabilities.default,
        );
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setBackgroundReasoningOptions(["auto"]);
          setBackgroundReasoning("auto");
          setBackgroundReasoningError(
            "无法读取该模型的思考强度，暂时使用自动。请确认模型地址已获服务端允许。",
          );
        }
      });
    return () => controller.abort();
  }, [selectedBackgroundTarget]);

  useEffect(() => {
    const handleIdentityChange = () => {
      identityGeneration.current += 1;
      setBackgroundModelAction(null);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
    return () =>
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
  }, []);

  const handleAuthorizeBackgroundModel = async () => {
    if (
      !selectedBackgroundModel ||
      !selectedBackgroundProvider ||
      !selectedBackgroundConfig ||
      !selectedBackgroundTarget ||
      backgroundModelAction !== null
    ) {
      return;
    }
    const generation = identityGeneration.current;
    const credential =
      selectedBackgroundProvider === "ollama"
        ? selectedBackgroundConfig.apiKey.trim() || "ollama"
        : selectedBackgroundConfig.apiKey.trim();
    setBackgroundModelAction("authorize");
    setBackgroundModelFeedback(null);
    try {
      await authorizeBackgroundModel(
        selectedBackgroundTarget,
        credential,
        backgroundReasoning,
      );
      if (generation !== identityGeneration.current) return;
      setBackgroundRuntime((current) =>
        current ? { ...current, model_authorized: true } : current,
      );
      setBackgroundModelFeedback({
        kind: "success",
        text: "已授权后台使用此模型。凭据仅保存在当前后端进程内，后端重启后需要重新授权。",
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setBackgroundModelFeedback({ kind: "error", text: describeError(error) });
    } finally {
      if (generation === identityGeneration.current)
        setBackgroundModelAction(null);
    }
  };

  const handleRevokeBackgroundModel = async () => {
    if (backgroundModelAction !== null) return;
    const generation = identityGeneration.current;
    setBackgroundModelAction("revoke");
    setBackgroundModelFeedback(null);
    try {
      await revokeBackgroundModelAuthorization();
      if (generation !== identityGeneration.current) return;
      setBackgroundRuntime((current) =>
        current ? { ...current, model_authorized: false } : current,
      );
      setBackgroundModelFeedback({
        kind: "success",
        text: "后台模型授权已撤销。",
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setBackgroundModelFeedback({ kind: "error", text: describeError(error) });
    } finally {
      if (generation === identityGeneration.current)
        setBackgroundModelAction(null);
    }
  };

  return {
    providerConfigs,
    configuredBackgroundModels,
    backgroundModelKey,
    setBackgroundModelKey,
    selectedBackgroundModelKey,
    selectedBackgroundModel,
    selectedBackgroundProvider,
    selectedBackgroundConfig,
    selectedBackgroundTarget,
    backgroundReasoning,
    setBackgroundReasoning,
    backgroundReasoningOptions,
    backgroundReasoningError,
    backgroundModelAction,
    backgroundModelFeedback,
    setBackgroundModelFeedback,
    handleAuthorizeBackgroundModel,
    handleRevokeBackgroundModel,
  };
}
