/** The page of the worker console: machines, workers, one conversation and the owner's actions. */
import {
  age, filterWorkers, groupEvents, hostFacts, idOf, pickLanguage, readHash, shortened, translator, writeHash,
} from "./logic.mjs";

const POLL_MS = 3000;
const PAGE_EVENTS = 200;
const READ_TIMEOUT = 20000;
const ACTION_TIMEOUT = 180000; // a launch creates a worktree first
const TOKEN_KEY = "asf-console-token";
const LIVE = new Set(["waiting", "starting", "working"]);
const STATE_TEXT = {
  waiting: "stateWaiting", starting: "stateStarting", working: "stateWorking", done: "stateDone",
  failed: "stateFailed", stopped: "stateStopped", lost: "stateLost",
};
const KIND_TEXT = {
  task: "kindTask", prompt: "kindPrompt", message: "kindMessage", permission: "kindPermission",
  result: "kindResult", command: "kindCommand", edit: "kindEdit", read: "kindRead", tool: "kindTool",
  subagent: "kindSubagent",
};

const language = pickLanguage(navigator.languages);
const t = translator(language);
const $ = (id) => document.getElementById(id);
const drafts = new Map();

let hosts = [];
let workers = [];
let hidden = 0;
let showFinished = false;
let onlyHost = "";
let detail = null;
let asked = 0;
let timer = 0;
let loaded = false;

class NoAccess extends Error {}

/** An element with properties (`class`, `on…` handlers, `data-…`) and children; text is never read as HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name in node) node[name] = value;
    else node.setAttribute(name === "class" ? "class" : name, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

async function api(path, body) {
  const response = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: {
      Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY) ?? ""}`,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(body ? ACTION_TIMEOUT : READ_TIMEOUT),
  });
  if (response.status === 403) throw new NoAccess(t("reopen"));
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

function clock(iso) {
  if (!iso) return "";
  const at = new Date(iso);
  const time = { hour: "2-digit", minute: "2-digit" };
  const today = at.toDateString() === new Date().toDateString();
  return at.toLocaleString(language, today ? time : { day: "numeric", month: "short", ...time });
}

function notice(text) {
  if ($("notice").textContent !== text) $("notice").textContent = text;
  $("notice").hidden = !text;
}

const hostOf = (worker) => hosts.find((host) => host.name === worker?.host);
const opened = () => (detail ? workers.find((worker) => idOf(worker) === detail.id) : undefined);

// ---------- machines and the list ----------

function renderMachines() {
  const box = $("machines");
  const many = hosts.length > 1;
  const chips = hosts.map((host) => {
    const facts = hostFacts(host, t, clock).map((fact) => el("span", {}, fact));
    const props = { class: `machine${host.online ? "" : " offline"}`, title: host.error ?? "" };
    if (!many) return el("div", props, el("b", {}, host.name), ...facts);
    return el("button", {
      ...props, type: "button", "aria-pressed": String(onlyHost === host.name), "data-focus": `host ${host.name}`,
      onclick: () => { onlyHost = onlyHost === host.name ? "" : host.name; render(); },
    }, el("b", {}, host.name), ...facts);
  });
  replace(box, chips);
}

function workerRow(worker, now) {
  const small = [hosts.length > 1 ? worker.host : null, worker.project, worker.tool].filter(Boolean).join(" · ");
  const says = worker.state === "working" && worker.action && !worker.text
    ? `${t(KIND_TEXT[worker.action.kind] ?? "kindTool")} ${worker.action.text}` : worker.text;
  return el("li", {}, el("button", {
    type: "button", class: "worker", "aria-current": String(detail?.id === idOf(worker)),
    "data-focus": `worker ${idOf(worker)}`, onclick: () => { location.hash = writeHash(worker); },
  },
  el("span", { class: "key" }, worker.card || worker.name, el("small", {}, small)),
  el("time", { dateTime: worker.ended_at ?? worker.started_at }, age(worker.ended_at ?? worker.started_at, now, t)),
  el("span", { class: `state ${worker.state}` }, t(STATE_TEXT[worker.state] ?? "stateLost")),
  says ? el("span", { class: `says ${worker.state}` }, says) : null));
}

function renderList() {
  const now = new Date();
  const shown = filterWorkers(workers, onlyHost);
  const parts = [shown.length ? el("ul", {}, ...shown.map((worker) => workerRow(worker, now)))
    : el("p", {}, loaded ? t("empty") : t("loading"))];
  if (hidden || showFinished) {
    parts.push(el("button", {
      type: "button", class: "link", "data-focus": "finished",
      onclick: () => { showFinished = !showFinished; tick(); },
    }, showFinished ? t("hideFinished") : t("showFinished", { count: hidden })));
  }
  replace($("list"), parts);
}

/** Puts new children in, unless they look the same; focus stays on the element with the same `data-focus`. */
function replace(box, children) {
  const next = el("div", {}, ...children);
  if (box.innerHTML === next.innerHTML) return;
  const focus = box.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  box.replaceChildren(...next.childNodes);
  if (focus) [...box.querySelectorAll("[data-focus]")].find((node) => node.dataset.focus === focus)?.focus();
}

// ---------- one conversation ----------

/** Builds the pane of a worker once; later polls only change its parts, so a draft and the scroll stay. */
function openWorker(id) {
  const [host, ...rest] = id.split("/");
  const parts = {
    head: el("div", { class: "head" }),
    talk: el("div", { class: "talk", tabIndex: 0 }, el("p", {}, t("loading"))),
    permits: el("div", {}),
    text: el("textarea", { value: drafts.get(id) ?? "", rows: 2 }),
    interrupt: el("input", { type: "checkbox" }),
    send: el("button", { type: "submit", class: "primary" }, t("send")),
    said: el("span", { class: "said", role: "status" }),
    error: el("p", { class: "error", role: "alert" }),
  };
  parts.interruptLabel = el("label", {}, parts.interrupt, t("interrupt"));
  parts.composer = el("form", { class: "composer", onsubmit: (event) => { event.preventDefault(); send(); } },
    parts.text, parts.error, el("div", { class: "row" }, parts.said, parts.interruptLabel, parts.send));
  parts.text.addEventListener("input", () => { drafts.set(id, parts.text.value); parts.said.textContent = ""; });
  parts.text.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); send(); }
  });
  detail = {
    id, host, name: rest.join("/"), parts, nodes: [], start: null, version: null, total: 0, events: [],
    full: new Set(), openSteps: new Set(), busy: false,
  };
  $("detail").replaceChildren(parts.head, parts.talk, parts.permits, parts.composer);
}

function renderDetail() {
  document.body.classList.toggle("open", Boolean(detail));
  if (!detail) {
    replace($("detail"), [el("p", {}, t("pick"))]);
    return;
  }
  const { parts } = detail;
  const worker = opened();
  const live = Boolean(worker) && LIVE.has(worker.state);
  const online = Boolean(hostOf(worker)?.online);
  const facts = worker ? [
    hosts.length > 1 ? worker.host : null, worker.project, worker.branch, worker.tool,
    age(worker.started_at, worker.ended_at ?? new Date(), t),
    worker.report ? `${t("report")}: ${worker.report}` : null,
  ] : [loaded ? t("gone") : t("loading")];
  replace(parts.head, [
    el("button", { type: "button", class: "back", "data-focus": "back", onclick: () => { location.hash = ""; } }, t("back")),
    el("h2", {}, worker?.card || detail.name),
    worker ? el("span", { class: `state ${worker.state}` }, t(STATE_TEXT[worker.state] ?? "stateLost")) : null,
    live ? el("button", {
      type: "button", class: "danger stop", disabled: !online, "data-focus": "stop", onclick: askStop,
    }, t("stop")) : null,
    el("p", { class: "facts" }, facts.filter(Boolean).join(" · ")),
  ]);
  replace(parts.permits, (worker?.permits ?? []).map((permit) => el("div", { class: "permit" },
    el("p", {}, t("asks", { title: permit.title }), permit.reason ? ` (${permit.reason})` : ""),
    ...[true, false].map((allow) => el("button", {
      type: "button", class: allow ? "primary" : "", disabled: !online || detail.busy,
      "data-focus": `permit ${permit.id} ${allow}`, onclick: () => decide(permit.id, allow),
    }, t(allow ? "allow" : "deny"))))));
  const label = t(live || !worker ? "write" : "resume");
  parts.text.placeholder = label;
  parts.text.setAttribute("aria-label", label);
  parts.interruptLabel.hidden = !live;
  parts.text.disabled = !worker || !online;
  parts.send.disabled = !worker || !online || detail.busy;
}

function eventTitle(event) {
  if (event.kind === "hub_in") return t("kindHubIn", { who: event.who === "owner" ? t("owner") : event.who });
  if (event.kind !== "hub_out") return t(KIND_TEXT[event.kind] ?? "kindMessage");
  const who = { owner: t("owner"), all: t("everyone") }[event.who] ?? event.who;
  return t("kindHubOut", { who });
}

function eventNode({ at, event }) {
  const short = shortened(event.text);
  const full = detail.full.has(at);
  const asks = event.kind === "permission" || (event.kind === "hub_out" && event.tool === "question");
  return el("article", { class: `event ${event.kind}${asks ? " asks" : ""}` },
    el("div", { class: "by" }, eventTitle(event), event.at ? el("time", { dateTime: event.at }, clock(event.at)) : null),
    el("div", { class: "text" }, short && !full ? short : event.text),
    short ? el("button", {
      type: "button", class: "link", "data-focus": `full ${at}`,
      onclick: () => { if (!detail.full.delete(at)) detail.full.add(at); renderTalk(); },
    }, t(full ? "less" : "more")) : null);
}

function stepsNode({ at, steps }) {
  const { openSteps } = detail;
  return el("details", {
    class: "steps", open: openSteps.has(at),
    ontoggle: (event) => { if (event.target.open) openSteps.add(at); else openSteps.delete(at); },
  },
  el("summary", {}, t("steps", { count: steps.length }), el("code", {}, steps.at(-1).text)),
  el("ol", {}, ...steps.map((step) => el("li", {}, t(KIND_TEXT[step.kind]), el("code", {}, step.text)))));
}

/** Draws the conversation, keeping the nodes that did not change: a selection in them survives. */
function renderTalk() {
  const { talk } = detail.parts;
  const wanted = groupEvents(detail.events, detail.start ?? 0).map((group) => ({
    mark: JSON.stringify([group, detail.full.has(group.at)]), group,
  }));
  if (detail.start) wanted.unshift({ mark: `earlier ${detail.start}`, earlier: detail.start });
  let same = 0;
  while (same < wanted.length && detail.nodes[same]?.mark === wanted[same].mark) same += 1;
  const focus = talk.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  if (!detail.nodes.length) talk.replaceChildren();
  detail.nodes.splice(same).forEach(({ node }) => node.remove());
  for (const { mark, group, earlier } of wanted.slice(same)) {
    let node;
    if (earlier) {
      node = el("button", { type: "button", class: "link", onclick: loadEarlier },
        t("earlier", { count: Math.min(PAGE_EVENTS, earlier) }));
    } else node = group.steps ? stepsNode(group) : eventNode(group);
    detail.nodes.push({ mark, node });
    talk.append(node);
  }
  if (focus) [...talk.querySelectorAll("[data-focus]")].find((node) => node.dataset.focus === focus)?.focus();
}

async function loadTalk(start = detail.start) {
  const mine = detail;
  const query = new URLSearchParams({ host: mine.host, worker: mine.name });
  if (start !== null) query.set("start", String(start));
  if (mine.version && start === mine.start) query.set("version", mine.version);
  const answer = await api(`/api/transcript?${query}`);
  if (detail !== mine || answer.unchanged) return;
  const { talk } = mine.parts;
  const first = mine.version === null;
  const atEnd = first || talk.scrollHeight - talk.scrollTop - talk.clientHeight < 48;
  const fromEnd = talk.scrollHeight - talk.scrollTop;
  const earlier = !first && answer.start < mine.start;
  Object.assign(mine, { version: answer.version, start: answer.start, total: answer.total, events: answer.events });
  const { scrollTop } = talk;
  renderTalk();
  if (earlier) talk.scrollTop = talk.scrollHeight - fromEnd;
  else talk.scrollTop = atEnd ? talk.scrollHeight : scrollTop;
}

async function loadEarlier() {
  const mine = detail;
  try {
    await loadTalk(Math.max(0, mine.start - PAGE_EVENTS));
  } catch (error) {
    mine.parts.error.textContent = error.message;
  }
}

// ---------- actions ----------

/** Runs one action of the open worker; until it answers its buttons are off, so a second click does nothing. */
async function act(path, body, done) {
  const mine = detail;
  if (mine.busy) return;
  mine.busy = true;
  mine.parts.error.textContent = "";
  renderDetail();
  try {
    done(await api(path, { host: mine.host, ...body }));
  } catch (error) {
    mine.parts.error.textContent = error.message;
  } finally {
    mine.busy = false;
    await tick();
  }
}

function send() {
  const { parts, id, name } = detail;
  const text = parts.text.value.trim();
  if (!text || parts.send.disabled) return;
  act("/api/tell", { worker: name, text, now: parts.interrupt.checked && !parts.interruptLabel.hidden }, (answer) => {
    if (parts.text.value.trim() === text) {
      parts.text.value = "";
      drafts.delete(id);
    }
    parts.interrupt.checked = false;
    parts.said.textContent = t(answer.how === "resume" ? "sentResume" : "sentMessage");
    parts.talk.scrollTop = parts.talk.scrollHeight;
  });
}

function decide(id, allow) {
  act("/api/permit", { id, allow }, () => {});
}

function askStop() {
  const dialog = $("stop-dialog");
  const worker = opened();
  if (!worker) return;
  dialog.querySelector(".error").textContent = "";
  $("stop-title").textContent = t("stopTitle", { card: worker.card || worker.name });
  $("stop-yes").onclick = async () => {
    $("stop-yes").disabled = true;
    try {
      await api("/api/stop", { host: worker.host, worker: worker.name });
      dialog.close();
    } catch (error) {
      dialog.querySelector(".error").textContent = error.message;
    } finally {
      $("stop-yes").disabled = false;
      await tick();
    }
  };
  dialog.showModal();
}

/** The launch form for the machines that have projects; what was typed stays when the dialog is closed. */
function openLaunch() {
  const dialog = $("launch-dialog");
  const ready = hosts.filter((host) => host.online && host.projects.length);
  const shape = JSON.stringify(ready.map(({ name, projects, tools }) => [name, projects, tools]));
  $("no-projects").hidden = ready.length > 0;
  $("launch-yes").hidden = !ready.length;
  dialog.querySelector(".error").textContent = "";
  if (dialog.dataset.shape !== shape) {
    dialog.dataset.shape = shape;
    $("launch-fields").replaceChildren(...(ready.length ? launchFields(ready) : []));
  }
  dialog.showModal();
}

function launchFields(ready) {
  const field = (key, input, wide = false) => el("label", { class: wide ? "wide" : "" }, t(key), input);
  const options = (names) => names.map((name) => el("option", { value: name }, name));
  const machine = el("select", { name: "host" }, ...options(ready.map((host) => host.name)));
  const project = el("select", { name: "project" });
  const tool = el("select", { name: "tool" });
  const fill = () => {
    const host = ready.find((one) => one.name === machine.value);
    project.replaceChildren(...options(host.projects));
    tool.replaceChildren(...options(host.tools));
  };
  machine.addEventListener("change", fill);
  fill();
  return [
    ready.length > 1 ? field("machine", machine) : null,
    field("project", project),
    field("ticket", el("input", {
      name: "key", required: true, maxLength: 40, pattern: "[A-Za-z0-9][A-Za-z0-9._\\-]*", placeholder: "ABC-123",
      autocomplete: "off",
    })),
    field("tool", tool),
    field("model", el("input", { name: "model", placeholder: t("modelHint"), autocomplete: "off" })),
    field("brief", el("textarea", { name: "brief", required: true, placeholder: t("briefHint") }), true),
    ready.length > 1 ? null : el("input", { type: "hidden", name: "host", value: ready[0].name }),
  ].filter(Boolean);
}

async function launch(event) {
  event.preventDefault();
  const dialog = $("launch-dialog");
  const button = $("launch-yes");
  if (button.disabled) return;
  const body = Object.fromEntries(new FormData($("launch-form")));
  if (!body.model.trim()) delete body.model;
  button.disabled = true;
  button.textContent = t("starting");
  dialog.querySelector(".error").textContent = "";
  try {
    const run = await api("/api/dispatch", body);
    delete dialog.dataset.shape;
    dialog.close();
    location.hash = writeHash({ host: body.host, name: run.name });
  } catch (error) {
    dialog.querySelector(".error").textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = t("start");
    await tick();
  }
}

// ---------- the loop ----------

function render() {
  const waiting = workers.filter((worker) => worker.state === "waiting").length;
  document.title = waiting ? `(${waiting}) ${t("title")}` : t("title");
  renderMachines();
  renderList();
  renderDetail();
}

/** Reads the state and the open conversation; only the latest call draws, and one timer follows it. */
async function tick() {
  asked += 1;
  const mine = asked;
  clearTimeout(timer);
  try {
    const state = await api(`/api/state${showFinished ? "?finished=all" : ""}`);
    if (mine !== asked) return;
    ({ hosts, workers, hidden } = state);
    loaded = true;
    if (detail && !opened() && !showFinished && hidden) {
      showFinished = true;
      await tick();
      return;
    }
    render();
    if (detail) await loadTalk();
    if (mine === asked) notice("");
  } catch (error) {
    if (mine !== asked) return;
    const lost = error instanceof TypeError || error.name === "TimeoutError";
    notice(lost ? t("noService") : error.message);
  } finally {
    if (mine === asked && !document.hidden) timer = setTimeout(tick, POLL_MS);
  }
}

/** Follows the address: keeps a token and takes it out of the address, or opens the worker it names. */
function route() {
  const { token, host, worker } = readHash(location.hash);
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
    history.replaceState(null, "", location.pathname);
  }
  const id = host && worker ? `${host}/${worker}` : null;
  if (id !== (detail?.id ?? null)) {
    if (id) openWorker(id);
    else detail = null;
  }
  render();
  tick();
}

function start() {
  document.documentElement.lang = language;
  for (const [id, key] of Object.entries({
    title: "title", launch: "launch", "stop-text": "stopText", "stop-yes": "stop", "launch-title": "launch",
    "launch-yes": "start", "no-projects": "noProjects",
  })) $(id).textContent = t(key);
  document.querySelectorAll("dialog .cancel").forEach((button) => {
    button.textContent = t("cancel");
    button.addEventListener("click", () => button.closest("dialog").close());
  });
  $("launch").addEventListener("click", openLaunch);
  $("launch-form").addEventListener("submit", launch);
  addEventListener("hashchange", route);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  route();
}

start();
