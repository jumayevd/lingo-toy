// Renders lingo-video.html frame by frame in headless Chrome and pipes the frames to encode.py,
// which writes Lingo-concept.mp4 with the soundtrack (build/audio.wav, from make_audio.py).
//
//   node capture.mjs                 the full video
//   node capture.mjs --stills 3,20   PNGs of single moments into build/stills/ (for checking)
//   node capture.mjs --app           a fresh screenshot of the live web app into build/app.png

import puppeteer from "puppeteer-core";
import { spawn } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const chrome = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
].find(existsSync);
const args = process.argv.slice(2);
const browser = await puppeteer.launch({ executablePath: chrome, headless: true, args: ["--hide-scrollbars", "--force-color-profile=srgb"] });
const page = await browser.newPage();

if (args[0] === "--app") {
  await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: "light" }]);
  await page.goto("https://lingo-toy.vercel.app/", { waitUntil: "networkidle0" });
  await page.evaluate(() => document.fonts.ready);
  await new Promise((r) => setTimeout(r, 1200));
  // First visit asks for the access code; close that dialog so the home screen shows.
  await page.evaluate(() => {
    const cancel = [...document.querySelectorAll("button")].find((b) => /Bekor/.test(b.textContent) && b.offsetParent);
    cancel?.click();
    scrollTo(0, 0);
  });
  await new Promise((r) => setTimeout(r, 800));
  await page.screenshot({ path: join(here, "build", "app.png") });
  console.log("build/app.png");
  await browser.close();
  process.exit(0);
}

await page.setViewport({ width: 1920, height: 1080, deviceScaleFactor: 1 });
await page.goto(pathToFileURL(join(here, "lingo-video.html")).href + "?capture", { waitUntil: "networkidle0" });
await page.evaluate(() => document.fonts.ready);
const { fps, duration } = await page.evaluate(() => ({ fps: window.TL.fps, duration: window.TL.duration }));
const shot = async (t) => {
  await page.evaluate((t) => window.renderAt(t), t);
  return page.screenshot({ type: "png", optimizeForSpeed: true, clip: { x: 0, y: 0, width: 1920, height: 1080 } });
};

if (args[0] === "--stills") {
  const dir = join(here, "build", "stills");
  mkdirSync(dir, { recursive: true });
  for (const t of args[1].split(",").map(Number)) {
    const png = await shot(t);
    const { writeFileSync } = await import("node:fs");
    writeFileSync(join(dir, `t${t.toFixed(3).padStart(7, "0")}.png`), png);
  }
  console.log(`stills in ${dir}`);
  await browser.close();
  process.exit(0);
}

const py = process.platform === "win32" ? join(here, "..", ".venv", "Scripts", "python.exe") : join(here, "..", ".venv", "bin", "python");
const enc = spawn(py, [join(here, "encode.py"), String(fps)], { stdio: ["pipe", "inherit", "inherit"] });
const total = Math.round(duration * fps);
const started = Date.now();
for (let i = 0; i < total; i++) {
  const png = await shot(i / fps);
  const head = Buffer.alloc(4);
  head.writeUInt32LE(png.length);
  if (!enc.stdin.write(Buffer.concat([head, png]))) await new Promise((r) => enc.stdin.once("drain", r));
  if (i % (fps * 5) === 0) console.log(`frame ${i}/${total}  ${((Date.now() - started) / 1000).toFixed(0)}s`);
}
enc.stdin.end();
await browser.close();
await new Promise((r) => enc.on("close", r));
