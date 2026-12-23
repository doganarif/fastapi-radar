import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig(({ command }) => ({
  // Relative, because Radar can be mounted at any path.
  base: command === "build" ? "./" : "/__radar/",
  plugins: [react()],
  server: {
    proxy: { "/__radar/api": "http://localhost:8000" },
  },
}));
