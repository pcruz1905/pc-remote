// Drives the page at an iPhone viewport with a mocked WebSocket and checks what it sends to the PC.
// Needs the `playwright` package: PCR_URL=http://<lan-ip>:8765 node <dir-with-playwright>/ui.mjs
import { chromium, devices } from "playwright";
import { readFileSync } from "fs";

const token = readFileSync(`${process.env.HOME}/.config/pc-remote/token`, "utf8").trim();
const base = process.env.PCR_URL;
if (!base) throw new Error("set PCR_URL to the server's LAN URL");
const phone = { ...devices["iPhone 13"], viewport: { width: 390, height: 844 } };
const results = [];
const check = (name, ok) => { results.push(ok); console.log((ok ? "PASS " : "FAIL ") + name); };

const browser = await chromium.launch();
const page = await (await browser.newContext(phone)).newPage();
const sent = [];
await page.routeWebSocket(/\/ws/, (ws) => {
  ws.onMessage((raw) => {
    const msg = JSON.parse(raw);
    if (msg.k === "ping") ws.send(JSON.stringify({ k: "pong", id: msg.id - 3 }));
    else sent.push(msg);
  });
});
await page.goto(`${base}/?t=${token}`);
await page.evaluate(() => document.fonts.ready);
const take = () => sent.splice(0);
const pressed = () => page.getAttribute("#super", "aria-pressed");

check("the Ctrl row is gone", (await page.locator('[data-key^="ctrl"]').count()) === 0);
check("Super starts released", (await pressed()) === "false");

await page.click("#super");
check("tapping Super latches it", (await pressed()) === "true");
check("and nothing is sent yet", take().length === 0);
check("and the text box has the focus", await page.evaluate(() => document.activeElement.id === "type-input"));
await page.keyboard.type("t");
let out = take();
check("typing t sends Super+t and not text", JSON.stringify(out) === JSON.stringify([{ k: "super", n: "t" }]));
check("which releases Super", (await pressed()) === "false");
check("and empties the text box", (await page.inputValue("#type-input")) === "");

await page.keyboard.type("a");
out = take();
check("typing after that is plain text again", out.length === 1 && out[0].k === "type" && out[0].s === "a");
await page.fill("#type-input", "");
take();

await page.click("#super");
await page.click('[data-key="right"]');
check("Super then an arrow key sends Super+Right", JSON.stringify(take()) === JSON.stringify([{ k: "super", n: "right" }]));
check("which releases Super", (await pressed()) === "false");

await page.click("#super");
await page.keyboard.press("Enter");
check("Super then Return sends Super+Enter", JSON.stringify(take()) === JSON.stringify([{ k: "super", n: "enter" }]));

await page.click("#super");
await page.click("#super");
check("tapping Super twice releases it", (await pressed()) === "false");

await page.click("#super");
await page.click('[data-tab="media"]');
await page.click('[data-key="play"]');
out = take();
check("a media key is not taken by the Super latch", JSON.stringify(out) === JSON.stringify([{ k: "key", n: "play" }]));
check("and Super stays latched", (await pressed()) === "true");

await page.click('[data-tab="media"]');
await page.click(".sync-music");
check("Sync music sends the sync app message", JSON.stringify(take().filter((m) => m.k === "app")) === JSON.stringify([{ k: "app", n: "sync" }]));
check("and says so", (await page.textContent("#toast")) === "Syncing music");
await page.click('[data-tab="apps"]');
await page.click('[data-app="spotify"]');
check("the Spotify tile still toasts Spotify", (await page.textContent("#toast")) === "Spotify");

await browser.close();
process.exit(results.every(Boolean) ? 0 : 1);
