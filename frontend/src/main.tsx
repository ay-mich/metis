import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import "./i18n";
import App from "./App";
import { applyColorScheme, getStoredColorScheme } from "./lib/theme";
import { initTooltipRuntime } from "./lib/tooltipRuntime";

applyColorScheme(getStoredColorScheme());
initTooltipRuntime();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
