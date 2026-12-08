import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",
    // Loading the OpenTelemetry packages the first time can take several seconds on a slow disk.
    testTimeout: 30_000,
    hookTimeout: 60_000,
    include: ["src/**/*.test.ts", "bin/**/*.test.js"],
    typecheck: { tsconfig: "./tsconfig.test.json" },
  },
});
