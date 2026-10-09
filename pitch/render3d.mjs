// Renders the 3D robot (robot3d.html, the square do'ppi design) into transparent PNGs in build/3d/ for the pitch deck.
//   node render3d.mjs            all views
//   node render3d.mjs hero side  some views

import puppeteer from "puppeteer-core";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, "build", "3d");
mkdirSync(out, { recursive: true });
const chrome = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
].find(existsSync);

const VIEWS = {
  hero: [1600, 1600], front: [1200, 1200], side: [1200, 1200], rear: [1200, 1200], top: [1200, 1200],
  exploded: [1400, 1800], variants: [2600, 900],
};
// Expression sprites for the concept video (node render3d.mjs --sprites): build/sprites/<name>.png
const SPRITES = {
  idle: "mouth=0", blink: "mouth=0&eyes=blink", talk1: "mouth=1", talk2: "mouth=2", talk3: "mouth=3",
  listen: "mouth=0&eyes=wide&ring=5aa9ff", think: "mouth=0&eyes=up&ring=ffb020", happy: "mouth=2&eyes=happy",
};
const sprites = process.argv[2] === "--sprites";
const want = sprites ? Object.keys(SPRITES) : process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(VIEWS);
const browser = await puppeteer.launch({
  executablePath: chrome, headless: true,
  args: ["--enable-unsafe-swiftshader", "--use-angle=swiftshader", "--ignore-gpu-blocklist"],
});
const anchors = {};
for (const view of want) {
  const [w, h] = sprites ? [1000, 1100] : VIEWS[view];
  const query = sprites ? `view=sprite&${SPRITES[view]}` : `view=${view}`;
  const dir = sprites ? join(here, "build", "sprites") : out;
  mkdirSync(dir, { recursive: true });
  const page = await browser.newPage();
  page.on("pageerror", (e) => console.error(view, e.message));
  await page.setViewport({ width: w, height: h, deviceScaleFactor: 1 });
  await page.goto(`${pathToFileURL(join(here, "robot3d.html")).href}?${query}&w=${w}&h=${h}`, { waitUntil: "networkidle0", timeout: 300000 });
  await page.waitForFunction("window.READY === true", { timeout: 300000 });
  await page.screenshot({ path: join(dir, `${view}.png`), omitBackground: true });
  anchors[view] = await page.evaluate(() => window.ANCHORS);
  console.log(view, `${w}x${h}`);
  await page.close();
}
if (!sprites) writeFileSync(join(out, "anchors.json"), JSON.stringify(anchors, null, 1));
await browser.close();
