// Screenshots of the UI at an iPhone viewport, saved to docs/.
// The WebSocket is mocked, so nothing reaches the PC. Needs the `playwright`
// package: run it from a directory whose node_modules has it, for example
//   PCR_URL=http://<lan-ip>:8765 PCR_DOCS=$PWD/docs node <dir-with-playwright>/screenshots.mjs
import { chromium, devices } from "playwright";
import { readFileSync } from "fs";

const home = process.env.HOME;
const token = readFileSync(`${home}/.config/pc-remote/token`, "utf8").trim();
const base = process.env.PCR_URL;
const out = `${process.env.PCR_DOCS || "docs"}/`;
if (!base) throw new Error("set PCR_URL to the server's LAN URL");
const phone = { ...devices["iPhone 13"], viewport: { width: 390, height: 844 }, deviceScaleFactor: 3 };

const browser = await chromium.launch();
const page = await (await browser.newContext(phone)).newPage();
await page.routeWebSocket(/\/ws/, (ws) => {
  ws.onMessage((raw) => {
    const msg = JSON.parse(raw);
    if (msg.k === "ping") ws.send(JSON.stringify({ k: "pong", id: msg.id - 9 }));
  });
});

await page.goto(`${base}/?t=${token}`);
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(600);
await page.screenshot({ path: out + "keys.png" });

await page.evaluate(() => {
  document.querySelector("#type-input").value = "Olá, ção é à";
  document.querySelector("#pad").classList.add("is-used", "is-touching", "is-dragging");
  document.querySelector("#touch-dot").style.transform = "translate(230px, 210px) scale(1)";
});
await page.waitForTimeout(400);
await page.screenshot({ path: out + "drag.png" });
await page.evaluate(() => document.querySelector("#pad").classList.remove("is-touching", "is-dragging"));

for (const tab of ["apps", "media"]) {
  await page.click(`[data-tab="${tab}"]`);
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${out}${tab}.png` });
}

const unpaired = await (await browser.newContext(phone)).newPage();
await unpaired.goto(`${base}/`);
await unpaired.screenshot({ path: out + "unpaired.png" });
await browser.close();
