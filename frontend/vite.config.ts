import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    license: { fileName: "assets/third-party-licenses.md" },
    rolldownOptions: {
      output: {
        postBanner: "/* Bundled dependency notices: /assets/third-party-licenses.md */",
        codeSplitting: {
          groups: [
            {
              name: "react-runtime",
              test: /node_modules[\\/](react|react-dom|react-is|scheduler)[\\/]/,
              priority: 10,
            },
            { name: "recharts", test: /node_modules[\\/]recharts[\\/]/ },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8000",
      "/v1": "http://localhost:8000",
    },
  },
});
