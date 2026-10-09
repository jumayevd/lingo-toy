// Draws the app icon and launch screens from the Lingo character into assets/, for
// `capacitor-assets generate` (run via `npm run assets`).

import sharp from "sharp";
import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const out = join(root, "assets");
await mkdir(out, { recursive: true });

// The same character as the #lingo symbol in web/index.html.
const lingo = (x, y, size) => `
  <g transform="translate(${x} ${y}) scale(${size / 120})">
    <path d="M60 18c-2-9 4-15 13-15-1 9-6 14-13 15Z" fill="#33c27f"/>
    <path d="M60 19v6" stroke="#2a9d65" stroke-width="3" stroke-linecap="round"/>
    <ellipse cx="60" cy="68" rx="46" ry="44" fill="url(#body)"/>
    <ellipse cx="45" cy="47" rx="12" ry="6" fill="#fff" opacity=".25"/>
    <ellipse cx="44" cy="62" rx="10" ry="11" fill="#fff"/>
    <ellipse cx="76" cy="62" rx="10" ry="11" fill="#fff"/>
    <circle cx="46" cy="64" r="5.5" fill="#2d2118"/>
    <circle cx="78" cy="64" r="5.5" fill="#2d2118"/>
    <circle cx="48" cy="61.5" r="1.8" fill="#fff"/>
    <circle cx="80" cy="61.5" r="1.8" fill="#fff"/>
    <ellipse cx="32" cy="80" rx="7" ry="4.5" fill="#ff5d7a" opacity=".45"/>
    <ellipse cx="88" cy="80" rx="7" ry="4.5" fill="#ff5d7a" opacity=".45"/>
    <path d="M48 82c7 7 17 7 24 0" stroke="#2d2118" stroke-width="4" fill="none" stroke-linecap="round"/>
  </g>`;

const defs = `
  <defs>
    <radialGradient id="body" cx="35%" cy="30%" r="75%">
      <stop offset="0" stop-color="#ffb26b"/><stop offset="0.55" stop-color="#ff8a3d"/><stop offset="1" stop-color="#f0641f"/>
    </radialGradient>
    <radialGradient id="bg" cx="30%" cy="20%" r="90%">
      <stop offset="0" stop-color="#fff3e4"/><stop offset="1" stop-color="#ffd2a6"/>
    </radialGradient>
    <filter id="shadow" x="-20%" y="-20%" width="140%" height="140%">
      <feDropShadow dx="0" dy="18" stdDeviation="22" flood-color="#c2531a" flood-opacity="0.28"/>
    </filter>
  </defs>`;

const svg = (w, h, body) => Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${defs}${body}</svg>`);
const save = (name, w, h, body) => sharp(svg(w, h, body)).png().toFile(join(out, name));

// Adaptive icon: the launcher masks to a circle/squircle and keeps the middle 66% visible.
await save("icon-background.png", 1024, 1024, `<rect width="1024" height="1024" fill="url(#bg)"/>`);
await save("icon-foreground.png", 1024, 1024, `<g filter="url(#shadow)">${lingo(262, 250, 500)}</g>`);
// Legacy / round icon with the background baked in.
await save("icon-only.png", 1024, 1024, `<rect width="1024" height="1024" rx="230" fill="url(#bg)"/><g filter="url(#shadow)">${lingo(187, 160, 650)}</g>`);

// Launch screens: Lingo above the name, centred (the image is cropped to the screen's shape).
const splash = (bg, text) => `
  <rect width="2732" height="2732" fill="${bg}"/>
  <g filter="url(#shadow)">${lingo(1066, 920, 600)}</g>
  <text x="1366" y="1700" text-anchor="middle" font-family="Nunito, Segoe UI, Arial, sans-serif" font-size="150" font-weight="900" fill="${text}">Lingo</text>`;
await save("splash.png", 2732, 2732, splash("#fff7ef", "#2d2118"));
await save("splash-dark.png", 2732, 2732, splash("#16110d", "#f7ece2"));
console.log("assets/ ready");
