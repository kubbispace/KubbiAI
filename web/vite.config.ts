import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The gateway publishes the SPA under /kubbi/app and serves the Platform API under /kubbi/platform/api.
const BACKEND = "http://127.0.0.1:8081";
// Same host as the gateway so the session cookie (host-only, any port) reaches the dev server.
const DEV_HOST = "127.0.0.1";
const DEV_PORT = 5173;
const DEV_ORIGINS = new Set([`http://${DEV_HOST}:${DEV_PORT}`, `http://localhost:${DEV_PORT}`]);

export default defineConfig({
  base: "/kubbi/app/",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../src/kubbiai/static/app",
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    host: DEV_HOST,
    port: DEV_PORT,
    strictPort: true,
    proxy: {
      // Everything under /kubbi except the SPA itself goes to the gateway (API, login, dashboards).
      "^/kubbi/(?!app(?:/|$))": {
        target: BACKEND,
        configure(proxy) {
          // The gateway compares Origin with its public origin. Only requests that the dev page
          // itself made are re-labelled, so cross-site requests keep failing the check.
          proxy.on("proxyReq", (proxyReq, req) => {
            const origin = req.headers.origin;
            if (typeof origin === "string" && DEV_ORIGINS.has(origin)) proxyReq.setHeader("origin", BACKEND);
          });
        },
      },
    },
  },
  preview: { host: DEV_HOST, port: 4173, strictPort: true },
});
