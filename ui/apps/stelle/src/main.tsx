import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";

const root = document.getElementById("root");
if (!root) {
  throw new Error("The page has no #root element. Check index.html.");
}

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
