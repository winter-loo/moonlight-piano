import { cp, mkdir } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { buildBrowserSoundEngine } from "./build-browser-sound-engine.mjs";

const root = process.cwd();
const result = spawnSync("cargo", [
  "build", "--message-format=json-render-diagnostics",
  "--release",
  "-p", "moonlight-wasm",
  "--target", "wasm32-unknown-unknown",
], { cwd: root, encoding: "utf8", stdio: ["inherit", "pipe", "inherit"] });

if (result.error) throw result.error;
if (result.status !== 0) process.exit(result.status ?? 1);

const messages = result.stdout.trim().split(/\r?\n/).map(line => JSON.parse(line));
const source = messages.find(message =>
  message.reason === "compiler-artifact" && message.target.name === "moonlight_wasm"
)?.filenames.find(file => file.endsWith(".wasm"));
if (!source) throw new Error("Cargo did not report the moonlight_wasm WebAssembly artifact");
const outputDir = path.join(root, "public/audio");
await mkdir(outputDir, { recursive: true });
await cp(source, path.join(outputDir, "moonlight_wasm.wasm"));
const simdResult = spawnSync("cargo", [
  "build", "--message-format=json-render-diagnostics",
  "--release",
  "-p", "moonlight-wasm",
  "--target", "wasm32-unknown-unknown",
  "--target-dir", path.join(root, "target/wasm-simd"),
], {
  cwd: root,
  encoding: "utf8",
  env: { ...process.env, RUSTFLAGS: "-C target-feature=+simd128" },
  stdio: ["inherit", "pipe", "inherit"],
});
if (simdResult.error) throw simdResult.error;
if (simdResult.status !== 0) process.exit(simdResult.status ?? 1);
const simdMessages = simdResult.stdout.trim().split(/\r?\n/).map(line => JSON.parse(line));
const simdSource = simdMessages.find(message =>
  message.reason === "compiler-artifact" && message.target.name === "moonlight_wasm"
)?.filenames.find(file => file.endsWith(".wasm"));
if (!simdSource) throw new Error("Cargo did not report the moonlight_wasm SIMD128 artifact");
await cp(simdSource, path.join(outputDir, "moonlight_wasm_simd.wasm"));
await buildBrowserSoundEngine(outputDir);
console.log("Wrote public/audio/moonlight_wasm.wasm and moonlight_wasm_simd.wasm");
