import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import tailwindcss from "@tailwindcss/vite";
import { readFileSync } from "node:fs";

// Convierte *.cer en un módulo ES que exporta un Uint8Array (base64 embebido).
function cerAsBytes() {
  return {
    name: "cer-as-bytes",
    enforce: "pre",
    load(id) {
      const file = id.split("?")[0];
      if (!file.endsWith(".cer")) return null;
      const b64 = readFileSync(file).toString("base64");
      return `const bin = atob("${b64}");
const bytes = new Uint8Array(bin.length);
for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
export default bytes;`;
    },
  };
}

// The strict CSP blocks Vite's inline dev styles and HMR socket, so the dev
// page renders unstyled. Keep it in production builds only.
function devWithoutCsp(command) {
  return {
    name: "dev-without-csp",
    transformIndexHtml(html) {
      if (command !== "serve") return html;
      return html.replace(/<meta http-equiv="Content-Security-Policy"[^>]*>\s*/, "");
    },
  };
}

export default defineConfig(({ command }) => {
  const codeKey = process.env.CODE_KEY ?? "";
  if (command === "build" && codeKey === "") {
    throw new Error("CODE_KEY is required");
  }
  return {
    base: "./",
    plugins: [vue(), tailwindcss(), cerAsBytes(), devWithoutCsp(command)],
    define: {
      __CODE_KEY__: JSON.stringify(codeKey),
    },
    build: {
      target: "es2022",
      outDir: "dist",
      assetsInlineLimit: 0,
    },
  };
});
