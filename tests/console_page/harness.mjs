/** A fake console service with scripted answers and one shared headless browser. */
import http from "node:http";
import fs from "node:fs";
import { createRequire } from "node:module";

const PAGE = new URL("../../plugins/asf-console/page/", import.meta.url);
const TYPES = { html: "text/html", css: "text/css", mjs: "text/javascript" };
const { chromium } = createRequire(import.meta.url)(process.env.ASF_PLAYWRIGHT_CORE);
let browser;

export const startBrowser = async () => { browser = await chromium.launch({ channel: "chrome", headless: true }); };
export const stopBrowser = () => browser.close();

export const worker = (name, over = {}) => ({
  host: "mac", name, run: 1, tool: "claude", card: name, project: "acme", branch: `feature/${name}`,
  orchestrator: "orch", state: "working", text: `status of ${name}`, permits: [], action: null, report: "",
  started_at: new Date(Date.now() - 3600e3).toISOString(), ended_at: null, ...over,
});
export const event = (kind, text, over = {}) => ({ at: new Date().toISOString(), kind, text, tool: "", who: "", ...over });
export const many = (count, kind = "message") => Array.from({ length: count }, (_, i) => event(kind, `${kind} ${i}`));

/** A promise to be settled by hand: an answer that comes when the test says so. */
export function gate() {
  let open;
  const promise = new Promise((resolve) => { open = resolve; });
  return { promise, open };
}

/** Starts a service and a page on it; `answer(path, body, query)` may return a promise, an `{error}` or nothing. */
export async function open(t, { workers, notes = [], events = {}, hidden = [], others = [], width = 1200, height = 700, at = null, answer = () => {} }) {
  const service = {
    workers, notes, events, hidden, others, answer, log: [],
    host: { name: "mac", online: true, live: 1, slots: 1, memory: 50, projects: ["acme"], tools: ["claude"], error: "" },
    posts: (path) => service.log.filter((one) => one.path === path),
  };
  const server = http.createServer(async (request, response) => {
    const url = new URL(request.url, "http://x");
    const file = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    if (!url.pathname.startsWith("/api/")) {
      if (!fs.existsSync(new URL(file, PAGE))) return response.writeHead(404).end();
      response.writeHead(200, { "Content-Type": TYPES[file.split(".").pop()] });
      return response.end(fs.readFileSync(new URL(file, PAGE)));
    }
    let raw = "";
    for await (const chunk of request) raw += chunk;
    const body = raw ? JSON.parse(raw) : null;
    service.log.push({ path: url.pathname, body, query: url.searchParams });
    const given = await service.answer(url.pathname, body, url.searchParams);
    const out = given ?? ({ "/api/state": state, "/api/transcript": transcript, "/api/notes": () => ({ notes: service.notes, missing: [] }) }[url.pathname]?.(url.searchParams)
      ?? { how: "message", name: "NEW", host: "mac" });
    response.writeHead(out.error && !("commits" in out) ? 400 : 200, { "Content-Type": "application/json" });
    return response.end(JSON.stringify(out));
  });
  const state = (query) => {
    const all = query.get("finished") === "all";
    return { hosts: [service.host, ...service.others], workers: all ? [...service.workers, ...service.hidden] : service.workers,
      hidden: all ? 0 : service.hidden.length };
  };
  const transcript = (query) => {
    const list = service.events[query.get("worker")] ?? [];
    const start = query.has("start") ? Math.min(Number(query.get("start")), list.length) : Math.max(0, list.length - 200);
    const version = `${list.length}:${start}`;
    return query.get("version") === version ? { unchanged: true }
      : { version, total: list.length, start, events: list.slice(start) };
  };
  await new Promise((resolve) => { server.listen(0, "127.0.0.1", resolve); });
  const context = await browser.newContext({ viewport: { width, height }, locale: "en-US" });
  context.setDefaultTimeout(5000);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  t.after(async () => {
    await context.close();
    server.closeAllConnections();
    server.close();
    if (errors.length) throw new Error(`errors on the page: ${errors.join("; ")}`);
  });
  await page.goto(`http://127.0.0.1:${server.address().port}/#token=t`);
  await page.waitForSelector(".worker");
  const show = async (name) => {
    await page.evaluate((to) => { location.hash = `host=mac&worker=${to}`; }, name);
    await page.waitForFunction((to) => document.querySelector(".head h2")?.textContent === to, name);
    await page.waitForFunction(() => document.querySelector(".talk > :not(p)"));
  };
  if (at) await show(at);
  return { page, service, show };
}

/** Makes the page poll now and waits until it has drawn. */
export async function poll(page) {
  const answered = page.waitForResponse((response) => response.url().includes("/api/transcript"));
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await answered;
  await page.waitForTimeout(60);
}

/** What has the focus, by its tag and key. */
export const focused = (page) => page.evaluate(() => {
  const node = document.activeElement;
  return node.dataset?.key ?? node.closest?.("[data-key]")?.dataset.key ?? node.tagName;
});
