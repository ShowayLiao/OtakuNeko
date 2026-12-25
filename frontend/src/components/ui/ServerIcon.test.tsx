import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ServerIcon } from "./ServerIcon";

describe("ServerIcon", () => {
  it("renders built-in cover art as a decorative image with consistent sizing", () => {
    const { container } = render(
      <ServerIcon
        server={{ icon: "/icons/tmdb-mcp.svg", origin: "builtin" }}
        size={20}
      />,
    );
    const image = screen.getByRole("presentation") as HTMLImageElement;
    expect(image.getAttribute("src")).toBe("/icons/tmdb-mcp.svg");
    expect(image.getAttribute("alt")).toBe("");
    expect(image.getAttribute("width")).toBe("20");
    expect(image.getAttribute("height")).toBe("20");
    expect(image.style.display).toBe("block");
    expect(image.style.objectFit).toBe("contain");
    expect(container.querySelector("svg")).toBeNull();
  });

  it("keeps neutral fallbacks for builtin and user-added servers", () => {
    const { container: builtin } = render(
      <ServerIcon server={{ icon: null, origin: "builtin" }} />,
    );
    expect(builtin.querySelector("svg[aria-hidden='true']")).toBeTruthy();
    const { container: external } = render(
      <ServerIcon server={{ icon: null, origin: "user_registered" }} />,
    );
    expect(external.querySelector("svg[aria-hidden='true']")).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
  });
});
