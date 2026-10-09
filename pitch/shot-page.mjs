// Full-page screenshots of a page at desktop and phone widths: node shot-page.mjs <url> <out-prefix>
import puppeteer from "puppeteer-core";
const [url, out] = process.argv.slice(2);
const browser = await puppeteer.launch({ executablePath: "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });
for (const [name, w, h, m] of [["desktop", 1366, 900, false], ["phone", 390, 844, true]]) {
  const page = await browser.newPage();
  await page.setViewport({ width: w, height: h, deviceScaleFactor: 1, isMobile: m, hasTouch: m });
  await page.goto(url, { waitUntil: "networkidle0", timeout: 120000 });
  await page.evaluate(() => document.fonts.ready);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.screenshot({ path: `${out}-${name}.png`, fullPage: true });
  console.log(name, "horizontal overflow px:", overflow);
}
await browser.close();
