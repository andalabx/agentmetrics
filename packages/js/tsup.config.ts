import { defineConfig } from "tsup";

export default defineConfig({
  entry: ["src/index.ts"],
  format: ["cjs", "esm"],
  dts: true,
  clean: true,
  // The shared code bundled in is CommonJS and calls require() for Node's own modules, which a
  // native ES module does not have, so importing the SDK from ESM crashed on load.
  banner: ({ format }) =>
    format === "esm"
      ? {
          js: 'import { createRequire as __amCreateRequire } from "node:module"; const require = __amCreateRequire(import.meta.url);',
        }
      : {},
});
