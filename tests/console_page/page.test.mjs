/** The console page in a real browser: what polls, slow answers and switching must not break. */
import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";
import { event, focused, gate, many, open, poll, startBrowser, stopBrowser, worker } from "./harness.mjs";

const AB = () => [worker("A"), worker("B")];
const TALKS = () => ({ A: many(3), B: many(3) });
const input = ".composer textarea";
const send = '.composer [type="submit"]';

before(startBrowser);
after(stopBrowser);

describe("answers that come late", { concurrency: true }, () => {
  it("keeps a slow stop of one worker away from another", async (t) => {
    const slow = gate();
    const { page, show } = await open(t, {
      workers: AB(), events: TALKS(), at: "A",
      answer: (path, body) => (path === "/api/stop" && body.worker === "A" ? slow.promise : undefined),
    });
    await page.click(".head .stop");
    await page.click("#ask-yes");
    await show("B");
    await page.click(".head .stop");
    assert.equal(await page.isEnabled("#ask-yes"), true);
    slow.open({ error: "A could not be stopped" });
    await page.waitForTimeout(150);
    assert.equal(await page.textContent("#ask-title"), "Stop B?");
    assert.equal(await page.isVisible("#ask-dialog"), true);
    assert.ok(!(await page.textContent("#ask-dialog")).includes("A could not"));
    await page.click("#ask-dialog .cancel");
    await show("A");
    assert.equal(await page.textContent(".composer .error"), "A could not be stopped");
  });

  it("does not send twice and keeps a newer draft when the pane is left and opened again", async (t) => {
    const slow = gate();
    const { page, service, show } = await open(t, {
      workers: AB(), events: TALKS(), at: "A", answer: (path) => (path === "/api/tell" ? slow.promise : undefined),
    });
    await page.fill(input, "first");
    await page.click(send);
    await show("B");
    await show("A");
    await page.click(send, { force: true });
    await page.fill(input, "second");
    slow.open({ how: "message" });
    await page.waitForTimeout(150);
    assert.equal(service.posts("/api/tell").length, 1);
    await show("B");
    await show("A");
    assert.equal(await page.inputValue(input), "second");
  });

  it("shows the reason of a failed send after switching away and back", async (t) => {
    const slow = gate();
    const { page, show } = await open(t, {
      workers: AB(), events: TALKS(), at: "A", answer: (path) => (path === "/api/tell" ? slow.promise : undefined),
    });
    await page.fill(input, "hello");
    await page.click(send);
    await show("B");
    slow.open({ error: "no room" });
    await page.waitForTimeout(150);
    assert.equal(await page.textContent(".composer .error"), "");
    await show("A");
    assert.equal(await page.textContent(".composer .error"), "no room");
    assert.equal(await page.inputValue(input), "hello");
  });

  it("does not let a late poll take back the earlier events, and asks for them once", async (t) => {
    const slow = gate();
    let held = false;
    const { page, service } = await open(t, {
      workers: AB(), events: { A: many(450) }, at: "A",
      answer: (path, _, query) => {
        if (path !== "/api/transcript" || !held || query.get("start") !== "250") return undefined;
        return slow.promise;
      },
    });
    held = true;
    service.events.A.push(event("message", "newest"));
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.waitForTimeout(100);
    await page.evaluate(() => { const b = document.querySelector(".talk button"); b.click(); b.click(); });
    await page.waitForFunction(() => document.querySelectorAll(".event").length > 400);
    slow.open({ version: "late", total: 451, start: 250, events: service.events.A.slice(250) });
    await page.waitForTimeout(150);
    assert.equal(await page.locator(".event").count(), 401);
    assert.equal(service.log.filter((one) => one.query.get("start") === "50" && !one.query.get("version")).length, 1);
  });

  it("does not leave the open worker when a launch ends after its dialog was closed", async (t) => {
    const slow = gate();
    const { page } = await open(t, {
      workers: AB(), events: TALKS(), at: "A", answer: (path) => (path === "/api/dispatch" ? slow.promise : undefined),
    });
    await page.click("#launch");
    await page.fill("[name=key]", "ABC-1");
    await page.fill("[name=brief]", "do it");
    await page.click("#launch-yes");
    await page.click("#launch-dialog .cancel");
    slow.open({ name: "B" });
    await page.waitForTimeout(150);
    assert.match(page.url(), /worker=A$/);
  });

  it("brings the launch dialog back with the reason when a launch fails", async (t) => {
    const slow = gate();
    const { page } = await open(t, {
      workers: AB(), events: TALKS(), answer: (path) => (path === "/api/dispatch" ? slow.promise : undefined),
    });
    await page.click("#launch");
    await page.fill("[name=key]", "ABC-1");
    await page.fill("[name=brief]", "do it");
    await page.click("#launch-yes");
    await page.click("#launch-dialog .cancel");
    slow.open({ error: "the ticket is taken" });
    await page.waitForSelector("#launch-dialog[open]");
    assert.equal(await page.textContent("#launch-dialog .error"), "the ticket is taken");
    assert.equal(await page.inputValue("[name=key]"), "ABC-1");
  });
});

describe("polls", { concurrency: true }, () => {
  const gap = (page) => page.evaluate(() => {
    const talk = document.querySelector(".talk");
    return Math.round(talk.scrollHeight - talk.scrollTop - talk.clientHeight);
  });

  it("follows the conversation when a permission request takes some of its room", async (t) => {
    const { page, service } = await open(t, { workers: AB(), events: { A: many(60) }, at: "A" });
    service.workers = [worker("A", { state: "waiting", permits: [{ id: 1, title: "rm -r build", reason: "outside" }] }), worker("B")];
    service.events.A.push(event("hub_out", "May I?", { tool: "question", who: "orch" }));
    await poll(page);
    assert.ok(await gap(page) < 5, `gap ${await gap(page)}`);
    await page.evaluate(() => { document.querySelector(".talk").scrollTop = 100; });
    await page.waitForTimeout(50);
    service.events.A.push(event("message", "more"));
    await poll(page);
    assert.equal(await page.evaluate(() => document.querySelector(".talk").scrollTop), 100);
  });

  it("goes on following when a scroll event comes while the conversation shrinks", async (t) => {
    const { page } = await open(t, { workers: AB(), events: { A: many(60) }, at: "A" });
    await page.evaluate(() => {
      const talk = document.querySelector(".talk");
      talk.style.maxHeight = `${talk.clientHeight - 135}px`;
      talk.dispatchEvent(new Event("scroll"));
    });
    await page.waitForFunction(() => {
      const talk = document.querySelector(".talk");
      return talk.scrollHeight - talk.scrollTop - talk.clientHeight < 5;
    });
  });

  it("keeps the place, the focus and a selection in the list when a row changes", async (t) => {
    const names = Array.from({ length: 30 }, (_, i) => `W${i}`);
    const { page, service } = await open(t, { workers: names.map((name) => worker(name)), events: { W0: many(2) }, at: "W0" });
    await page.focus(".worker");
    await page.evaluate(() => {
      const list = document.querySelector("#list");
      list.scrollTop = 900;
      getSelection().selectAllChildren(document.querySelectorAll(".worker .says")[15]);
    });
    service.workers[3] = worker("W3", { text: "new words" });
    await poll(page);
    const got = await page.evaluate(() => [document.querySelector("#list").scrollTop, String(getSelection())]);
    assert.deepEqual(got, [900, "status of W15"]);
    assert.equal(await focused(page), "worker mac/W0");
    service.workers.unshift(service.workers.pop());
    await poll(page);
    assert.equal(await page.textContent(".worker .key"), "W29acme · claude");
    assert.equal(await focused(page), "worker mac/W0");
  });

  it("keeps the focus and the open state of a group that grows", async (t) => {
    const { page, service } = await open(t, { workers: AB(), events: { A: [...many(1), ...many(3, "command")] }, at: "A" });
    await page.click(".steps summary");
    service.events.A.push(event("command", "one more"));
    await poll(page);
    assert.equal(await page.locator(".steps[open] li").count(), 4);
    assert.equal(await page.evaluate(() => document.activeElement.tagName), "SUMMARY");
  });

  it("keeps a group open when earlier steps join it", async (t) => {
    const { page } = await open(t, { workers: AB(), events: { A: many(250, "command") }, at: "A" });
    await page.click(".steps summary");
    await page.focus(".talk > button");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.querySelectorAll(".steps li").length === 250);
    assert.equal(await page.locator(".steps[open]").count(), 1);
    assert.notEqual(await page.evaluate(() => document.activeElement.tagName), "BODY");
  });

  it("hides older workers although one of them is open, and keeps its facts", async (t) => {
    const old = worker("OLD", { state: "done", ended_at: new Date().toISOString() });
    const { page } = await open(t, { workers: AB(), hidden: [old], events: { OLD: many(2) }, at: "OLD" });
    await page.waitForFunction(() => document.querySelectorAll(".worker").length === 3);
    await page.click('#list button:has-text("Hide older")');
    await page.waitForFunction(() => document.querySelectorAll(".worker").length === 2);
    await poll(page);
    assert.equal(await page.locator(".worker").count(), 2);
    assert.match(await page.textContent(".head"), /feature\/OLD/);
    assert.equal(await page.isEnabled(input), true);
  });
});

describe("focus and width", { concurrency: true }, () => {
  it("keeps the focus on a button while its action runs and after it fails", async (t) => {
    const waiting = worker("A", { state: "waiting", permits: [{ id: 7, title: "push", reason: "" }] });
    const { page } = await open(t, {
      workers: [waiting], events: TALKS(), at: "A", answer: (path) => (path === "/api/permit" ? { error: "already denied" } : undefined),
    });
    await page.focus('.permit button:has-text("Allow")');
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.querySelector(".composer .error").textContent);
    assert.equal(await focused(page), "permit 7 true");
  });

  it("moves the focus into the conversation when the button it was on goes away", async (t) => {
    const { page, service } = await open(t, { workers: AB(), events: TALKS(), at: "A" });
    await page.focus(".head .stop");
    service.workers = [worker("A", { state: "done", ended_at: new Date().toISOString() }), worker("B")];
    await poll(page);
    assert.equal(await page.evaluate(() => document.activeElement.className), "talk");
  });

  it("carries the focus between the list and the conversation on a narrow screen", async (t) => {
    const { page } = await open(t, { workers: AB(), events: TALKS(), width: 390 });
    await page.focus('.worker:has-text("B")');
    await page.keyboard.press("Enter");
    await page.waitForSelector(".event");
    assert.equal(await page.evaluate(() => document.activeElement.className), "talk");
    await page.click(".back");
    await page.waitForFunction(() => !document.body.classList.contains("open"));
    assert.equal(await focused(page), "worker mac/B");
  });

  it("has no sideways scroll with a long unbroken name at 390 px", async (t) => {
    const name = "ACME_18380_catalog_refresh_hang_fix_v2_again";
    const { page } = await open(t, { workers: [worker(name)], events: { [name]: many(2) }, at: name, width: 390 });
    const over = (selector) => page.evaluate((s) => {
      const node = s ? document.querySelector(s) : document.documentElement;
      return node.scrollWidth - node.clientWidth;
    }, selector);
    assert.equal(await over(""), 0);
    await page.click(".head .stop");
    assert.equal(await over("#ask-dialog"), 0);
  });
});

describe("other machines", () => {
  const pc = (over = {}) => ({
    name: "pc", online: true, live: 1, slots: 2, memory: 40, projects: ["acme", "shop"], tools: ["claude"], error: "", ...over,
  });
  const far = (over = {}) => worker("F", { host: "pc", collected: null, locked: "ticket:F", ...over });
  const openFar = async (page) => {
    await page.click('[data-key="worker pc/F"]');
    await page.waitForSelector(".head .branch", { state: "attached" });
  };

  it("fetches the branch of a worker there and shows what came", async (t) => {
    const { page, service } = await open(t, { workers: [far()], others: [pc()] });
    await openFar(page);
    await page.click('.head [data-key="collect"]');
    assert.deepEqual(service.posts("/api/collect")[0].body, { host: "pc", worker: "F" });
    service.workers = [far({ collected: { ref: "refs/remotes/pc/feature/F", commits: 3, dirty: 2, report: "/r.md", error: "" } })];
    await page.waitForSelector('.branch:has-text("pc/feature/F, commits: 3")');
    assert.match(await page.textContent(".branch"), /files left there: 2/);
  });

  it("offers to free a ticket only while the machine is away, after a question", async (t) => {
    const { page, service } = await open(t, { workers: [far()], others: [pc()] });
    await openFar(page);
    assert.equal(await page.locator('[data-key="unlock"]').count(), 0);
    service.others = [pc({ online: false, since: new Date().toISOString(), error: "no route" })];
    await page.click('[data-key="unlock"]');
    assert.equal(service.posts("/api/unlock").length, 0);
    assert.match(await page.textContent("#ask-text"), /pc does not answer/);
    await page.click("#ask-yes");
    await page.waitForFunction(() => !document.querySelector("#ask-dialog").open);
    assert.equal(service.posts("/api/unlock").length, 1);
    assert.equal(await page.isDisabled(send), true);
  });

  it("launches where there is room and opens the worker on the machine that took it", async (t) => {
    const { page, service } = await open(t, {
      workers: [worker("A"), far()], others: [pc()],
      answer: (path) => (path === "/api/dispatch" ? { host: "pc", name: "F" } : undefined),
    });
    await page.click("#launch");
    assert.equal(await page.inputValue('[name="host"]'), "auto");
    await page.selectOption('[name="project"]', "shop");
    await page.fill('[name="key"]', "F");
    await page.fill('[name="brief"]', "Do it");
    await page.click("#launch-yes");
    await page.waitForFunction(() => location.hash.includes("host=pc"));
    assert.equal(service.posts("/api/dispatch")[0].body.host, "auto");
  });

  it("shows a machine that is not reached yet without calling it lost", async (t) => {
    const { page } = await open(t, { workers: [worker("A")], others: [{ name: "pc2", online: null, since: null, error: "" }] });
    assert.match(await page.textContent('[data-key="host pc2"]'), /connecting/);
    assert.equal(await page.locator(".machine.offline").count(), 0);
  });

  const away = (over = {}) => pc({ online: false, since: new Date().toISOString(), error: "no route to pc", ...over });

  it("keeps the typed launch while machines come and go, and the project while it fits", async (t) => {
    const { page, service } = await open(t, { workers: [worker("A")], others: [pc()] });
    await page.click("#launch");
    await page.selectOption('[name="project"]', "shop");
    await page.selectOption('[name="host"]', "pc");
    assert.equal(await page.inputValue('[name="project"]'), "shop");
    await page.fill('[name="key"]', "F-1");
    await page.fill('[name="brief"]', "Do it");
    await page.click("#launch-dialog .cancel");
    service.others = [away()];
    await page.waitForSelector(".machine.offline");
    await page.click("#launch");
    assert.deepEqual([await page.inputValue('[name="key"]'), await page.inputValue('[name="brief"]')], ["F-1", "Do it"]);
    assert.equal(await page.locator('[name="host"] option[value="pc"]').count(), 0);
  });

  it("does not free a ticket of a machine that is connecting or has come back", async (t) => {
    const { page, service } = await open(t, { workers: [far()], others: [pc({ online: null })] });
    await openFar(page);
    assert.equal(await page.locator('[data-key="unlock"]').count(), 0);
    service.others = [away()];
    await page.click('[data-key="unlock"]');
    service.others = [pc()];
    await page.waitForFunction(() => !document.querySelector(".machine.offline"));
    await page.click("#ask-yes");
    await page.waitForFunction(() => document.querySelector(".composer .error").textContent.includes("pc"));
    assert.equal(service.posts("/api/unlock").length, 0);
  });

  it("stops a worker while its branch is being fetched", async (t) => {
    const slow = gate();
    const { page, service } = await open(t, {
      workers: [far()], others: [pc()], answer: (path) => (path === "/api/collect" ? slow.promise : undefined),
    });
    await openFar(page);
    await page.click('[data-key="collect"]');
    await page.click(".head .stop");
    await page.click("#ask-yes");
    await page.waitForFunction(() => !document.querySelector("#ask-dialog").open);
    await page.waitForTimeout(100);
    assert.equal(service.posts("/api/stop").length, 1);
    slow.open({ ref: "refs/remotes/pc/feature/F", commits: 1, dirty: 0, report: "", error: "" });
    await page.waitForSelector('.said:has-text("fetched")');
  });

  it("goes on polling while a conversation does not come, and says so in its pane", async (t) => {
    const never = gate();
    const { page, service } = await open(t, {
      workers: [worker("A"), far()], others: [pc()],
      answer: (path) => (path === "/api/transcript" ? never.promise : undefined),
    });
    await openFar(page);
    service.workers = [worker("A", { state: "waiting", text: "Which size?" }), far()];
    await page.waitForSelector('.worker:has-text("Which size?")');
    never.open({ error: "pc: no route" });
    await page.waitForSelector('.talk-error:has-text("no route")');
    assert.equal(await page.isHidden("#notice"), true);
  });

  it("keeps the typing and the focus over a short loss of connection", async (t) => {
    const { page, service } = await open(t, { workers: [far()], others: [pc()] });
    await openFar(page);
    await page.click(input);
    await page.keyboard.type("hello ");
    service.others = [away()];
    await page.waitForSelector(".machine.offline");
    await page.keyboard.type("dear ");
    await page.keyboard.press("Meta+Enter");
    service.others = [pc()];
    await page.waitForFunction(() => !document.querySelector(".machine.offline"));
    await page.keyboard.type("worker");
    assert.equal(await page.inputValue(input), "hello dear worker");
    assert.equal(service.posts("/api/tell").length, 0);
  });

  it("shows what was fetched from a worker that has left the list", async (t) => {
    const { page, service } = await open(t, {
      workers: [worker("A"), far()], others: [pc()],
      answer: (path) => (path === "/api/collect"
        ? { ref: "", commits: 0, dirty: 2, report: "/here/report-pc.md", error: "git fetch failed" } : undefined),
    });
    await openFar(page);
    service.workers = [worker("A")];
    await page.waitForFunction(() => document.querySelectorAll(".worker").length === 1);
    await page.click('[data-key="collect"]');
    await page.waitForSelector('.branch:has-text("git fetch failed")');
    const text = await page.textContent(".branch");
    assert.match(text, /report-pc\.md/);
    assert.match(text, /left there: 2/);
    assert.equal(await page.textContent(".composer .error"), "");
  });

  it("drops the filter of a machine that is gone and shows why another is away", async (t) => {
    const { page, service } = await open(t, { workers: [worker("A"), far()], others: [pc()] });
    await page.click('[data-key="host pc"]');
    await page.waitForFunction(() => document.querySelectorAll(".worker").length === 1);
    service.workers = [worker("A")];
    service.others = [];
    await page.waitForSelector('.worker:has-text("A")');
    service.others = [away({ name: "pc2", error: "update the plugins on both" })];
    await page.waitForSelector('[data-key="host pc2"]:has-text("update the plugins on both")');
  });

  it("keeps the conversation readable under a long reason at 390 px", async (t) => {
    const { page } = await open(t, {
      workers: [far({ collected: { ref: "", commits: 0, dirty: 0, report: "/r.md", error: "because ".repeat(150) } })],
      others: [pc()], width: 390,
    });
    await openFar(page);
    assert.ok(await page.evaluate(() => document.querySelector(".talk").clientHeight) > 200);
  });

  it("says that machines are away instead of that there are no projects", async (t) => {
    const { page, service } = await open(t, { workers: [worker("A")], others: [away()] });
    service.host.projects = [];
    await page.waitForTimeout(3200);
    await page.click("#launch");
    assert.match(await page.textContent("#no-projects"), /not connected/);
  });
});

describe("notes", () => {
  const note = (id, over) => ({ id, host: "mac", project: "acme", ref: "", title: `note ${id}`, text: "", links: [],
    updated_by: "a-claude", updated_at: new Date().toISOString(), ...over });

  it("lists them, finds by word and links only web addresses", async (t) => {
    const { page } = await open(t, { workers: AB(), notes: [
      note(1, { ref: "ABC-1", text: "Next: <b>CSV</b>", links: ["https://example.com/a", "/docs/handoff.md"] }), note(2)] });
    await page.click("#notes");
    await page.waitForSelector(".note");
    assert.equal(await page.locator(".note").count(), 2);
    assert.deepEqual(await page.locator(".note a").evaluateAll((all) => all.map((a) => a.href)), ["https://example.com/a"]);
    assert.equal(await page.textContent(".note code"), "/docs/handoff.md");
    assert.ok((await page.textContent(".note")).includes("Next: <b>CSV</b>"));
    await page.fill("#notes-find", "abc-1 csv");
    assert.equal(await page.locator(".note").count(), 1);
    await page.fill("#notes-find", "nothing");
    assert.equal(await page.textContent("#notes-list"), "No notes.");
    await page.click("#notes-dialog .cancel");
    assert.equal(await page.isVisible("#notes-dialog"), false);
  });

  it("says which machine did not answer and shows the others", async (t) => {
    const { page } = await open(t, { workers: AB(),
      answer: (path) => (path === "/api/notes" ? { notes: [note(1)], missing: ["pc: no connection"] } : undefined) });
    await page.click("#notes");
    await page.waitForSelector(".note");
    assert.equal(await page.textContent("#notes-dialog .error"), "pc: no connection");
  });

  it("drops an answer that comes after a newer one", async (t) => {
    const slow = gate();
    let asked = 0;
    const { page } = await open(t, { workers: AB(), answer: (path) => {
      if (path !== "/api/notes") return undefined;
      asked += 1;
      return asked === 1 ? slow.promise : { notes: [note(2)], missing: [] };
    } });
    await page.click("#notes");
    await page.click("#notes-dialog .cancel");
    await page.click("#notes");
    await page.waitForSelector(".note");
    slow.open({ notes: [note(1)], missing: ["old"] });
    await page.waitForTimeout(150);
    assert.equal(await page.textContent(".note h3"), "note 2");
    assert.equal(await page.textContent("#notes-dialog .error"), "");
  });
});
