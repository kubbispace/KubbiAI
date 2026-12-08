// Test harness: the real App with its providers over a mocked platform API (fetch), in memory routing.
import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { vi } from "vitest";
import { App } from "../App";
import { TooltipProvider } from "../components/ui/tooltip";
import { SessionProvider } from "../context/session";
import { ShellProvider } from "../context/shell";
import { ToastProvider } from "../context/toast";
import { applyLocale, setLocale } from "../i18n";
import { queryClient } from "../lib/queries";

export interface Call {
  method: string;
  path: string;
  body: unknown;
}

type Route = unknown | ((call: Call, query: URLSearchParams) => unknown);
/** "GET /me" → JSON body (or a function of the call). A `{status, body}` value sets the status. */
export type Routes = Record<string, Route>;

export const TEAM = { id: 3, name: "SecOps", product_id: 1, description: "", members: [{ team_id: 3, subject: "ana", display_name: "Ana Ribeiro", role: "tech_lead", status: "ativo" }] };

export const STAGES = [
  { id: "refinamento", name: "AI Refinement", kind: "ai", gate: "" },
  { id: "revisao", name: "Team Review", kind: "human", gate: "" },
  { id: "execucao", name: "AI Execution", kind: "ai", gate: "" },
  { id: "concluido", name: "Done", kind: "done", gate: "" },
];

const BASE: Routes = {
  "GET /me": { subject: "ana", name: "Ana Ribeiro", display_name: "Ana Ribeiro", admin: true, memberships: [{ team_id: 3, team: "SecOps", product_id: 1, product: "SOC", role: "tech_lead" }], onboarding: { completed: true } },
  "GET /pipeline": { stages: STAGES },
  "GET /teams": { data: [TEAM] },
  "GET /products": { data: [] },
  "GET /stats": { by_stage: {}, my_pending: 0, unread: 0, heartbeats: { ok: 0, warn: 0, crit: 0, error: 0 } },
  "GET /notifications": { data: [], unread: 0 },
  "GET /cards": { data: [] },
  "GET /agents": { data: [] },
  "GET /connectors": { data: [] },
};

/** Replaces fetch: answers from the routes (unknown paths → 404 not_found) and records every call. */
export function mockApi(routes: Routes = {}) {
  const all = { ...BASE, ...routes };
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.pathname.replace(/^\/kubbi\/platform\/api/, "");
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    const call = { method, path, body };
    calls.push(call);
    const route = all[`${method} ${path}`];
    const value = typeof route === "function" ? (route as (c: Call, q: URLSearchParams) => unknown)(call, url.searchParams) : route;
    if (value === undefined) return new Response(JSON.stringify({ detail: "not_found" }), { status: 404, headers: { "Content-Type": "application/json" } });
    const withStatus = value && typeof value === "object" && "status" in value && "body" in value ? (value as { status: number; body: unknown }) : { status: 200, body: value };
    return new Response(JSON.stringify(withStatus.body), { status: withStatus.status, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

function Where() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname + location.search}</output>;
}

/** Renders the whole App at `path` (or `ui` inside the providers). */
export function renderApp(path: string, ui?: ReactNode) {
  setLocale("en");
  applyLocale("en");
  queryClient.clear();
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider delayDuration={400}>
          <ToastProvider>
            <SessionProvider>
              <ShellProvider>
                {ui ?? <App />}
                <Where />
              </ShellProvider>
            </SessionProvider>
          </ToastProvider>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
