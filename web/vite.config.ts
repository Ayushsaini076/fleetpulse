import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development (`npm run dev`), API calls are proxied to the FastAPI service.
const API = process.env.API_URL ?? "http://localhost:8000";
const apiPaths = ["/devices", "/alerts", "/summary", "/stats", "/healthz", "/ingest"];

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: Object.fromEntries(apiPaths.map((p) => [p, { target: API, changeOrigin: true }])),
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 1000 },
});
