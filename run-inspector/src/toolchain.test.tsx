import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

function Probe() {
  return <div>probe-ok</div>;
}

describe("toolchain probe", () => {
  it("renders JSX inside jsdom", () => {
    render(<Probe />);
    expect(screen.getByText("probe-ok")).toBeTruthy();
  });
});
