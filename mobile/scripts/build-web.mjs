// Packages ../web into www/ for the Android app:
//  - copies the web app (screens, curriculum, Lingo's vocals); leaves out the toy-only song files
//  - bundles src/native.js (Capacitor plugins) into www/native.js and loads it before app.js

import { build } from "esbuild";
import { cp, readFile, rm, writeFile } from "node:fs/promises";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const web = join(root, "..", "web");
const www = join(root, "www");

await rm(www, { recursive: true, force: true });
await cp(web, www, {
  recursive: true,
  // songs/<unit>.mp3 are the toy's renders; the app plays songs/<unit>-vocal.mp3 with its own band.
  filter: (src) => !(src.includes(`${"songs"}`) && src.endsWith(".mp3") && !basename(src).endsWith("-vocal.mp3")),
});

await build({
  entryPoints: [join(root, "src", "native.js")],
  outfile: join(www, "native.js"),
  bundle: true,
  format: "iife",
  minify: true,
  target: "chrome100",
  logLevel: "warning",
});

const indexPath = join(www, "index.html");
const html = await readFile(indexPath, "utf8");
const tag = '<script src="app.js" type="module"></script>';
if (!html.includes(tag)) throw new Error("index.html: app.js script tag not found");
await writeFile(indexPath, html.replace(tag, `<script src="native.js"></script>\n  ${tag}`));
console.log("www/ ready");
