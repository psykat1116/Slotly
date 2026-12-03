import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the browser talks only to Vite (localhost:5173). Vite
// forwards /api and /auth to the FastAPI backend, so the app, the API and
// the session cookie all share one origin: no CORS setup needed.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The Google redirect URI includes this port, so never silently move.
    strictPort: true,
    proxy: {
      "/api": "http://localhost:8000",
      "/auth": "http://localhost:8000",
    },
  },
});
