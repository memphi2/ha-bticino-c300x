import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { readFile, readdir } from "node:fs/promises";
import { resolve, sep } from "node:path";

// Home Assistant loads two entry points: the picker metadata as an extra
// module and the card as a Lovelace resource (frontend.py). A module is one
// instance per URL, so every file must be requested under one URL only.
const PREFIX = "/bticino_c300x/frontend/";
const CARD = "c300x-doorbell-call-card.js";
const METADATA = "c300x-doorbell-call-card-metadata.js";

export async function checkModuleLoad(browser, frontend) {
  const metadataSource = await readFile(resolve(frontend, METADATA));
  // frontend.py: the metadata URL carries the file's hash, the resource URL
  // the version the metadata module imports the card with.
  const metadataUrl = `${PREFIX}${METADATA}?v=${createHash("sha256").update(metadataSource).digest("hex").slice(0, 16)}`;
  const imported = /["']\.\/c300x-doorbell-call-card\.js\?v=([0-9a-f]{16})["']/.exec(metadataSource.toString());
  assert.ok(imported, "metadata module imports the card with a bundle hash");
  const cardUrl = `${PREFIX}${CARD}?v=${imported[1]}`;
  const requests = [];
  const server = createServer(async (request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    if (url.pathname === "/") {
      response.setHeader("Content-Type", "text/html");
      response.end(`<!doctype html><script type="module" src="${metadataUrl}"></script>`
        + `<script type="module" src="${cardUrl}"></script>`);
      return;
    }
    const path = url.pathname.startsWith(PREFIX) ? resolve(frontend, url.pathname.slice(PREFIX.length)) : "";
    if (!path.startsWith(frontend + sep) || !path.endsWith(".js")) { response.writeHead(404).end(); return; }
    requests.push(url.pathname.slice(PREFIX.length) + url.search);
    try {
      response.setHeader("Content-Type", "text/javascript");
      // Each served module reports its own evaluation.
      const name = JSON.stringify(url.pathname.slice(PREFIX.length));
      response.end(`${await readFile(path)}\n;(globalThis.__evaluated ||= []).push(${name});\n`);
    } catch { response.writeHead(404).end(); }
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const page = await browser.newPage();
  try {
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/`, { waitUntil: "networkidle0" });
    await page.evaluate(() => customElements.whenDefined("c300x-doorbell-call-card"));
    const evaluated = await page.evaluate(() => globalThis.__evaluated);
    const picker = await page.evaluate(() => (window.customCards || []).map((card) => card.type));
    assert.deepEqual(errors, []);
    assert.deepEqual(picker, ["c300x-doorbell-call-card"], "the picker entry is registered once");
    const files = (await readdir(frontend)).filter((name) => name.endsWith(".js"));
    // The debug collector is imported on demand only.
    const eager = files.filter((name) => name !== "c300x-webrtc-debug.js").sort();
    assert.deepEqual([...requests].map((url) => url.split("?")[0]).sort(), eager,
      `every module is fetched exactly once: ${requests.join(", ")}`);
    assert.deepEqual([...evaluated].sort(), eager, "every module is evaluated exactly once");
    assert.equal(new Set(requests.map((url) => url.split("?")[1])).size, 2,
      "one bundle hash for all imports and the resource, the file hash for the metadata entry");
    return { requests: requests.length, files: eager.length };
  } finally {
    await page.close();
    await new Promise((done) => server.close(done));
  }
}
