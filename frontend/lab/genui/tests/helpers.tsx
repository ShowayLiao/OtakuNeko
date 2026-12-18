import { fireEvent, render, screen } from "@testing-library/react";
import { LabApp, type LabAppProps } from "../src/components/LabApp";
import { sessionStorageKey } from "../src/storage/persistence";

export const renderLab = (props: LabAppProps = {}) => render(<LabApp autoPlay={false} {...props} />);

export interface StreamProgress {
  done: number;
  total: number;
}

export const streamProgress = (): StreamProgress => {
  const text = screen.getByTestId("stream-progress").textContent ?? "";
  const match = text.match(/(\d+)\s*\/\s*(\d+)/);
  return { done: Number(match?.[1] ?? 0), total: Number(match?.[2] ?? 0) };
};

const stepButton = (): HTMLButtonElement =>
  screen.getByRole("button", { name: "单步" }) as HTMLButtonElement;

/** Determinstic replacement for the real stream: click 「单步」 n times. */
export const stepEvents = (times = 1): void => {
  for (let index = 0; index < times; index += 1) {
    const progress = streamProgress();
    if (progress.done >= progress.total) {
      throw new Error(`事件流已投递完（${progress.done}/${progress.total}），无法继续单步`);
    }
    const button = stepButton();
    if (button.disabled) throw new Error("单步按钮被禁用，但事件流尚未完成");
    fireEvent.click(button);
  }
};

export const stepAll = (): void => {
  for (let guard = 0; guard < 500; guard += 1) {
    const progress = streamProgress();
    if (progress.done >= progress.total) return;
    stepEvents(1);
  }
  throw new Error("stepAll 超过安全上限");
};

export const clickButton = (name: string | RegExp): void => {
  fireEvent.click(screen.getByRole("button", { name }));
};

export const clickOption = (name: string | RegExp, index = 0): void => {
  const options = screen.getAllByRole("checkbox", { name });
  const option = options[index];
  if (!option) throw new Error(`没有匹配的选项：${String(name)}`);
  fireEvent.click(option);
};

export const clickSingleOption = (name: string | RegExp): void => {
  fireEvent.click(screen.getByRole("radio", { name }));
};

export const optionChecked = (name: string | RegExp, index = 0): boolean => {
  const option = screen.getAllByRole("checkbox", { name })[index];
  return option?.getAttribute("aria-checked") === "true";
};

export const card = (blockId: string): HTMLElement => screen.getByLabelText(`声明式组件块 ${blockId}`);

export const cardStatus = (blockId: string): string | null =>
  card(blockId).getAttribute("data-status");

export const userMessages = (): HTMLElement[] => screen.queryAllByLabelText("本地模拟用户消息");

export const draftChips = (): HTMLElement => screen.getByTestId("draft-chips");

export const storagePayload = (sessionId: string, scenarioId = "comparison"): unknown => {
  const raw = window.sessionStorage.getItem(sessionStorageKey(sessionId, scenarioId));
  return raw ? (JSON.parse(raw) as unknown) : null;
};

export const storageKeys = (): string[] => {
  const keys: string[] = [];
  for (let index = 0; index < window.sessionStorage.length; index += 1) {
    const key = window.sessionStorage.key(index);
    if (key) keys.push(key);
  }
  return keys.sort();
};
