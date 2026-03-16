import { defineConfig } from "vite";
import solid from "vite-plugin-solid";
import { resolve } from "node:path";

export default defineConfig({
  plugins: [solid()],
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
  },
  build: {
    emptyOutDir: true,
    outDir: "frontend/dist",
    cssCodeSplit: false,
    lib: {
      entry: resolve(__dirname, "frontend/src/index.tsx"),
      formats: ["es"],
      fileName: () => "tablescope-widget.js",
    },
  },
});
