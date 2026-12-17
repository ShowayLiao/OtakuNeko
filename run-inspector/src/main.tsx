import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@xyflow/react/dist/style.css";
import { App } from "./App";
import "./styles.css";

const container = document.getElementById("root");
if (!container) throw new Error("run-inspector root element is missing");

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
