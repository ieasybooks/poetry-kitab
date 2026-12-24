#!/usr/bin/env node
/** Assemble static Cloudflare Workers assets directory (`build/`) from `web/`, `dist/`, and `base/`. */
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const outDir = join(root, "build");

rmSync(outDir, { recursive: true, force: true });
mkdirSync(join(outDir, "fonts"), { recursive: true });

// Copy static web files
for (const file of ["index.html", "style.css", "app.js", "_headers"]) {
  cpSync(join(root, "web", file), join(outDir, file));
}
if (existsSync(join(root, "web", "demo-poster.png"))) {
  cpSync(join(root, "web", "demo-poster.png"), join(outDir, "demo-poster.png"));
}
for (const fontFile of [
  "IBMPlexSansArabic-Regular.woff2",
  "IBMPlexSansArabic-Medium.woff2",
  "IBMPlexSansArabic-SemiBold.woff2",
  "IBMPlexMono-Regular.woff2",
  "IBMPlexMono-Medium.woff2",
]) {
  cpSync(join(root, "web", "fonts", fontFile), join(outDir, "fonts", fontFile));
}
cpSync(join(root, "base", "Kitab-Regular.woff2"), join(outDir, "fonts", "Kitab-Regular.woff2"));

// Copy compiled font binaries, benchmark JSON, and demo video to clean root URLs
cpSync(join(root, "dist", "PoetryKitab.ttf"), join(outDir, "PoetryKitab.ttf"));
cpSync(join(root, "dist", "PoetryKitab.woff2"), join(outDir, "PoetryKitab.woff2"));
cpSync(join(root, "dist", "benchmark_results.json"), join(outDir, "benchmark.json"));
if (existsSync(join(root, "dist", "PoetryKitab-demo.mp4"))) {
  cpSync(join(root, "dist", "PoetryKitab-demo.mp4"), join(outDir, "demo.mp4"));
}

// Integrity & strict-CSP verification
const required = [
  "index.html",
  "style.css",
  "app.js",
  "_headers",
  "PoetryKitab.ttf",
  "PoetryKitab.woff2",
  "benchmark.json",
  "fonts/Kitab-Regular.woff2",
  "fonts/IBMPlexSansArabic-Regular.woff2",
  "fonts/IBMPlexSansArabic-Medium.woff2",
  "fonts/IBMPlexSansArabic-SemiBold.woff2",
  "fonts/IBMPlexMono-Regular.woff2",
  "fonts/IBMPlexMono-Medium.woff2",
];

if (process.env.REQUIRE_VIDEO === "1" || existsSync(join(root, "dist", "PoetryKitab-demo.mp4"))) {
  required.push("demo.mp4", "demo-poster.png");
}

let totalBytes = 0;
for (const rel of required) {
  const full = join(outDir, rel);
  if (!existsSync(full)) {
    throw new Error(`Missing built asset: ${rel}`);
  }
  const sz = statSync(full).size;
  if (sz === 0) {
    throw new Error(`Empty built asset: ${rel}`);
  }
  totalBytes += sz;
}

const html = readFileSync(join(outDir, "index.html"), "utf8");
if (/<style[\s>]/i.test(html) || /\sstyle=/i.test(html)) {
  throw new Error("Inline <style> or style= attribute violates strict CSP");
}
if (/<script(?![^>]*\bsrc=)/i.test(html)) {
  throw new Error("Inline <script> violates strict CSP");
}

console.log(`Built ${required.length} assets into build/ (${(totalBytes / 1024 / 1024).toFixed(2)} MB total)`);
