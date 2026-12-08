import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// A wrong API address would ship a dashboard that calls the wrong place (or sends its key there),
// so the build stops instead. Empty is fine: the dashboard then calls the server it came from.
function checkApiUrl(value) {
  if (!value) return;
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`VITE_API_URL is not an address: ${value}`);
  }
  const plainOrigin = url.pathname === "/" && !url.search && !url.hash && !value.endsWith("/");
  if (!["http:", "https:"].includes(url.protocol) || !plainOrigin) {
    throw new Error(
      `VITE_API_URL must be an http(s) address with no path, such as https://metrics.example.com (got ${value})`
    );
  }
}

export default defineConfig(({ mode }) => {
  checkApiUrl(loadEnv(mode, process.cwd(), "VITE_").VITE_API_URL);
  return {
    plugins: [react()],
    server: {
      port: 3099,
      proxy: {
        "/v1": { target: "http://localhost:8099", changeOrigin: true },
        "/health": { target: "http://localhost:8099", changeOrigin: true },
      },
    },
    preview: {
      port: 3099,
    },
    build: {
      outDir: "dist",
      sourcemap: false,
    },
  };
});
