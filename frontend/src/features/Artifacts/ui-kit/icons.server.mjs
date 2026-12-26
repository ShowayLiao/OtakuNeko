import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import * as lucide from "lucide-react";
import { icons } from "./manifest.mjs";

export const symbols = icons
  .map((name) => {
    const component =
      lucide[
        name.replace(/(^|-)(\w)/g, (_, dash, letter) => letter.toUpperCase())
      ];
    if (!component) throw new Error("Unknown Lucide icon " + name);
    return (
      '<symbol viewBox="0 0 24 24" id="nk-' +
      name +
      '">' +
      renderToStaticMarkup(
        createElement(component, { width: 24, height: 24, strokeWidth: 1.8 }),
      ) +
      "</symbol>"
    );
  })
  .join("");
