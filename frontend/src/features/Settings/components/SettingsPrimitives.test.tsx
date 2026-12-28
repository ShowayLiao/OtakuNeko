import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { NEKO_ACTIONS } from "@/components/brand";
import { SettingsPawsCat, stripPawsTileMarkup } from "./SettingsPawsCat";
import {
  SettingsHelpButton,
  SettingsPageTitle,
  type SettingsControlProps,
} from "./SettingsPrimitives";

function StandaloneSampleControl({
  value,
  savedValue,
  readOnly,
  validationErrors,
  onChange,
  onRequestAiEdit,
  onConfirmApply,
  onCancel,
}: SettingsControlProps<{ theme: string }>) {
  return (
    <div>
      <input
        aria-label="示例主题"
        value={value.theme}
        readOnly={readOnly}
        onChange={(event) => onChange({ theme: event.target.value })}
      />
      {savedValue && value.theme !== savedValue.theme && <span>有未保存草稿</span>}
      {validationErrors?.theme && <span>{validationErrors.theme}</span>}
      {onRequestAiEdit && (
        <button type="button" onClick={() => onRequestAiEdit(["theme"])}>
          让 AI 帮我调整
        </button>
      )}
      {onConfirmApply && (
        <button type="button" onClick={() => void onConfirmApply()}>
          确认应用
        </button>
      )}
      {onCancel && (
        <button type="button" onClick={onCancel}>
          取消
        </button>
      )}
    </div>
  );
}

describe("SettingsPageTitle", () => {
  it("renders a two-tone semantic heading with a decorative star", () => {
    const { container } = render(
      <SettingsPageTitle lead="模型" accent="管理" />,
    );
    const heading = screen.getByRole("heading", { level: 1, name: "模型管理" });
    expect(heading.textContent).toBe("模型管理");
    const star = container.querySelector("svg");
    expect(star?.getAttribute("aria-hidden")).toBe("true");
  });

  it("omits the star when star=false and supports custom element tag", () => {
    const { container } = render(
      <SettingsPageTitle lead="外" accent="观" star={false} as="h2" />,
    );
    expect(screen.getByRole("heading", { level: 2, name: "外观" })).toBeTruthy();
    expect(container.querySelector("svg")).toBeNull();
  });
});

describe("SettingsHelpButton", () => {
  const originalResizeObserver = globalThis.ResizeObserver;

  beforeAll(() => {
    if (typeof globalThis.ResizeObserver === "undefined") {
      globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
      } as typeof ResizeObserver;
    }
  });

  afterAll(() => {
    globalThis.ResizeObserver = originalResizeObserver;
  });

  it("opens on click, stops row click propagation, and returns focus on Escape", () => {
    const rowClick = vi.fn();
    render(
      <div onClick={rowClick}>
        <SettingsHelpButton
          topicId="help.web_retrieval"
          title="共享额度说明"
          content="按当前账号配额计量，单次上限受服务端约束。"
          ariaLabel="查看共享额度说明"
        />
      </div>,
    );

    const trigger = screen.getByRole("button", { name: "查看共享额度说明" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(trigger);
    expect(rowClick).not.toHaveBeenCalled();
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("共享额度说明")).toBeTruthy();
    expect(screen.getByText("按当前账号配额计量，单次上限受服务端约束。")).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger);
  });
});

describe("SettingsPawsCat", () => {
  it("strips the tile background, spark, ledge bar, and outer frame from 03-Paws", () => {
    const { container } = render(<SettingsPawsCat playing={false} />);
    const host = screen.getByTestId("settings-active-paws");
    expect(host.getAttribute("aria-hidden")).toBe("true");
    expect(host.getAttribute("data-neko-action")).toBe("03");
    expect(host.getAttribute("data-playing")).toBe("false");
    expect(host.style.pointerEvents).toBe("none");

    const html = container.innerHTML;
    expect(html).not.toContain('fill="#2C70FF"');
    expect(html).not.toContain('fill="#FFE28C"');
    expect(html).not.toContain('fill="#B7D8FF"');
    expect(html).toContain('viewBox="14 48 228 190"');
    expect(html).toContain("var(--nm-edge");
  });

  it("plays at most once when playing=true and stays static under reduced motion", () => {
    const { rerender } = render(<SettingsPawsCat playing playKey={1} />);
    const active = screen.getByTestId("settings-active-paws");
    expect(active.getAttribute("data-playing")).toBe("true");
    expect(active.style.getPropertyValue("--nm-repeat")).toBe("1");
    expect(active.style.getPropertyValue("--nm-state")).toBe("running");

    rerender(<SettingsPawsCat playing playKey={2} reducedMotion />);
    const reduced = screen.getByTestId("settings-active-paws");
    expect(reduced.getAttribute("data-playing")).toBe("false");
    expect(reduced.style.getPropertyValue("--nm-state")).toBe("paused");
  });

  it("preserves paw elements in stripped markup helper", () => {
    const stripped = stripPawsTileMarkup(
      '<svg viewBox="0 0 256 256"><defs><clipPath id="nm03-tile"><path d="M0 0"/></clipPath></defs><path fill="#2C70FF" d="M0 0"/><g class="nm03-art" clip-path="url(#nm03-tile)"><g class="nm03-spark"><path/></g><g class="nm03-head"><g transform="translate(128 148) rotate(0) scale(0.81)"><path fill="#FFFFFF" d="M-125 240Z"/></g></g><path fill="#B7D8FF" d="M-10 209H265V276H-10Z"/><g class="nm03-tap-left"><rect/></g><path fill="none" stroke="#20212B" stroke-width="5" opacity=".10" d="M0 0"/></g></svg>',
    );
    expect(stripped).toContain("nm03-head-clip");
    expect(stripped).toContain("nm03-tap-left");
    expect(stripped).not.toContain("#2C70FF");
    expect(stripped).not.toContain("#B7D8FF");
  });

  it("thickens both face and paw theme-colored outer strokes in animated and static 03-Paws markup", () => {
    const edgeStyle = "stroke:var(--nm-edge,var(--ds-accent-text,#1B4EC2))";
    for (const mode of ["animated", "static"] as const) {
      const stripped = stripPawsTileMarkup(NEKO_ACTIONS["03"][mode]);
      expect(stripped, `${mode} face outline`).toContain(
        `<path fill="#FFFFFF" stroke="#1B4EC2" style="${edgeStyle}" stroke-width="22" stroke-linejoin="round" paint-order="stroke" d="M-125 240`,
      );
      const pawMatches = stripped.match(
        /<rect\b[^>]*fill="#FFFFFF"[^>]*stroke="#1B4EC2"[^>]*\/>/g,
      );
      expect(pawMatches, `${mode} paw count`).toHaveLength(2);
      for (const paw of pawMatches ?? []) {
        expect(paw, `${mode} paw style`).toContain(`style="${edgeStyle}"`);
        expect(paw, `${mode} paw width`).toContain('stroke-width="18"');
        expect(paw, `${mode} paw paint-order`).toContain('paint-order="stroke"');
      }
      expect(stripped, `${mode} no ledge bar`).not.toContain('fill="#B7D8FF"');
    }
  });
});

describe("SettingsControlProps standalone mount", () => {
  it("supports controlled draft, validation error, AI request, confirm, and cancel without shell", () => {
    const onRequestAiEdit = vi.fn();
    const onConfirmApply = vi.fn();
    const onCancel = vi.fn();

    function Harness() {
      const [draft, setDraft] = useState({ theme: "light" });
      return (
        <StandaloneSampleControl
          value={draft}
          savedValue={{ theme: "light" }}
          onChange={setDraft}
          validationErrors={{ theme: "示例错误" }}
          onRequestAiEdit={onRequestAiEdit}
          onConfirmApply={onConfirmApply}
          onCancel={onCancel}
        />
      );
    }

    render(<Harness />);
    fireEvent.change(screen.getByLabelText("示例主题"), {
      target: { value: "dark" },
    });
    expect(screen.getByText("有未保存草稿")).toBeTruthy();
    expect(screen.getByText("示例错误")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "让 AI 帮我调整" }));
    expect(onRequestAiEdit).toHaveBeenCalledWith(["theme"]);
    fireEvent.click(screen.getByRole("button", { name: "确认应用" }));
    expect(onConfirmApply).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
