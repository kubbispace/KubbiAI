import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Behaviour tests of the SPA in jsdom (no CSS, no gateway): `npm --prefix web test`.
export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    restoreMocks: true,
  },
});
