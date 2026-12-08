import "@fontsource/nunito-sans/latin-400.css";
import "@fontsource/nunito-sans/latin-600.css";
import "@fontsource/nunito-sans/latin-700.css";
import "@fontsource/nunito-sans/latin-800.css";
import "@fontsource/nunito-sans/latin-900.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "./index.css";

import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import { TooltipProvider } from "./components/ui/tooltip";
import { SessionProvider } from "./context/session";
import { ShellProvider } from "./context/shell";
import { applyTheme, initialTheme } from "./context/theme";
import { ToastProvider } from "./context/toast";
import { applyLocale, getLocale } from "./i18n";
import { queryClient } from "./lib/queries";

applyTheme(initialTheme());
applyLocale(getLocale());

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter basename="/kubbi/app">
        <TooltipProvider delayDuration={400}>
          <ToastProvider>
            <SessionProvider>
              <ShellProvider>
                <App />
              </ShellProvider>
            </SessionProvider>
          </ToastProvider>
        </TooltipProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
