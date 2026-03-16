import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { build } from "vite";

const root = resolve(".");
const distDir = resolve(root, "frontend/dist");
const pythonTarget = resolve(root, "src/tablescope/_frontend.py");

await build();

const distFiles = readdirSync(distDir);
const jsFile = distFiles.find((file) => file.endsWith(".js"));
const cssFile = distFiles.find((file) => file.endsWith(".css"));

if (!jsFile) {
  throw new Error("Vite build did not produce a JavaScript bundle.");
}

const js = readFileSync(join(distDir, jsFile), "utf8");
const css = cssFile ? readFileSync(join(distDir, cssFile), "utf8") : "";

const pythonModule = `JS = ${JSON.stringify(js)}\n\nCSS = ${JSON.stringify(css)}\n`;
writeFileSync(pythonTarget, pythonModule);
