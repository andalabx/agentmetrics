// Regenerates the favicon set in dashboard/public from the brand mark.
//   npm i --no-save puppeteer-core && CHROME_PATH=/path/to/chrome node scripts/favicons.mjs
// Produces a transparent adaptive tab icon (favicon.svg) and opaque tiles for places that need
// a square (iOS, Android, ICO). Never edit the generated files by hand.
import path from "node:path";
import { fileURLToPath } from "node:url";
import fs from "node:fs";
import puppeteer from "puppeteer-core";

const pub = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "public");
const chrome = process.env.CHROME_PATH;
if (!chrome) throw new Error("Set CHROME_PATH to a Chrome or Chromium executable");

const mark = (stroke, dot) => `
  <path d="M12 2.6 21.4 12 12 21.4 2.6 12Z" stroke="${stroke}" stroke-width="2.6" stroke-linejoin="round"/>
  <circle cx="12" cy="12" r="3.4" fill="${dot}"/>`;

// Tab icon: no tile, so it reads on both light and dark browser chrome.
const adaptive = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">
  <style>
    .m { stroke: #09090b; }
    .d { fill: #09090b; }
    @media (prefers-color-scheme: dark) { .m { stroke: #fafafa; } .d { fill: #fafafa; } }
  </style>
  <path class="m" d="M12 2.6 21.4 12 12 21.4 2.6 12Z" stroke-width="2.6" stroke-linejoin="round"/>
  <circle class="d" cx="12" cy="12" r="3.4"/>
</svg>
`;
fs.writeFileSync(`${pub}/favicon.svg`, adaptive);

// Opaque tile: mark scaled down inside a dark rounded square.
const tile = (size) => `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none">
  <rect width="24" height="24" rx="5.4" fill="#09090b"/>
  <g transform="translate(3.6 3.6) scale(0.7)">${mark("#fafafa", "#fafafa")}</g>
</svg>`;

const b = await puppeteer.launch({
  executablePath: chrome,
  headless: true,
  args: ["--no-sandbox"],
});
const page = await b.newPage();

async function png(size, file, svg) {
  await page.setViewport({ width: size, height: size, deviceScaleFactor: 1 });
  await page.setContent(`<body style="margin:0;background:transparent">${svg}</body>`);
  const buf = await page.screenshot({ omitBackground: true, clip: { x: 0, y: 0, width: size, height: size } });
  fs.writeFileSync(`${pub}/${file}`, buf);
  return buf;
}

// Apple and Android icons are full-bleed squares (the OS rounds them); no rounded corners baked in.
const square = (size) => tile(size).replace('rx="5.4"', 'rx="0"');
await png(180, "apple-touch-icon.png", square(180));
await png(192, "icon-192.png", square(192));
await png(512, "icon-512.png", square(512));
await png(32, "favicon-32.png", tile(32));

// ICO that embeds PNG frames (supported by every browser that still asks for /favicon.ico).
const frames = [];
for (const s of [16, 32, 48]) frames.push({ s, buf: await png(s, `.tmp-${s}.png`, tile(s)) });
const header = Buffer.alloc(6);
header.writeUInt16LE(1, 2);
header.writeUInt16LE(frames.length, 4);
let offset = 6 + 16 * frames.length;
const entries = frames.map(({ s, buf }) => {
  const e = Buffer.alloc(16);
  e.writeUInt8(s, 0);
  e.writeUInt8(s, 1);
  e.writeUInt16LE(1, 4);
  e.writeUInt16LE(32, 6);
  e.writeUInt32LE(buf.length, 8);
  e.writeUInt32LE(offset, 12);
  offset += buf.length;
  return e;
});
fs.writeFileSync(`${pub}/favicon.ico`, Buffer.concat([header, ...entries, ...frames.map((f) => f.buf)]));
for (const s of [16, 32, 48]) fs.unlinkSync(`${pub}/.tmp-${s}.png`);

await b.close();
console.log("done");
