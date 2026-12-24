/** The page of the worker console: machines, workers, one conversation and the owner's actions. */
import { el, update } from "./dom.mjs";
import {
  age, branchFacts, filterWorkers, groupEvents, hostFacts, idOf, pickLanguage, readHash, shortened, translator, writeHash,
} from "./logic.mjs";

const POLL_MS = 3000;
const HIDDEN_POLL_MS = 30000; // the tab title keeps counting who waits
const AT_END = 48;
const KEPT_PANES = 20;
const PAGE_EVENTS = 200;
const READ_TIMEOUT = 20000;
const ACTION_TIMEOUT = 180000; // a launch creates a worktree first
const TOKEN_KEY = "asf-console-token";
const AUTO = "auto";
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
const panes = new Map();

let hosts = [];
let workers = [];
let hidden = 0;
let showFinished = false;
let onlyHost = "";
let pane = null;
let launching = false;
let asked = 0;
let timer = 0;
let loaded = false;

class NoAccess extends Error {}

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

/** The worker of the open pane; one that left the list keeps its last known facts. */
function opened() {
  if (pane) pane.worker = workers.find((worker) => idOf(worker) === pane.id) ?? pane.worker;
  return pane?.worker;
}

// ---------- machines and the list ----------

function renderMachines() {
  const box = $("machines");
  const many = hosts.length > 1;
  const chips = hosts.map((host) => {
    const facts = hostFacts(host, t, clock).map((fact) => el("span", {}, fact));
    const props = { class: `machine${host.online === false ? " offline" : ""}`, title: host.error ?? "" };
    if (!many) return el("div", props, el("b", {}, host.name), ...facts);
    return el("button", {
      ...props, type: "button", "aria-pressed": String(onlyHost === host.name), "data-key": `host ${host.name}`,
      onclick: () => { onlyHost = onlyHost === host.name ? "" : host.name; render(); },
    }, el("b", {}, host.name), ...facts);
  });
  update(box, chips);
}

function workerRow(worker, now) {
  const small = [hosts.length > 1 ? worker.host : null, worker.project, worker.tool].filter(Boolean).join(" · ");
  const says = worker.state === "working" && worker.action && !worker.text
    ? `${t(KIND_TEXT[worker.action.kind] ?? "kindTool")} ${worker.action.text}` : worker.text;
  return el("li", { "data-key": idOf(worker) }, el("button", {
    type: "button", class: "worker", "aria-current": String(pane?.id === idOf(worker)),
    "data-key": `worker ${idOf(worker)}`, onclick: () => { location.hash = writeHash(worker); },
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
      type: "button", class: "link", "data-key": "finished",
      onclick: () => { showFinished = !showFinished; tick(); },
    }, showFinished ? t("hideFinished") : t("showFinished", { count: hidden })));
  }
  update($("list"), parts);
}

// ---------- one conversation ----------

/** The pane of a worker. It outlives a visit to another one, with its draft and the action that still runs. */
function paneOf(id) {
  const kept = panes.get(id);
  panes.delete(id);
  const mine = kept ?? newPane(id);
  panes.set(id, mine);
  for (const [other, { busy, parts }] of panes) {
    if (panes.size <= KEPT_PANES) break;
    if (other !== id && !busy && !parts.text.value) panes.delete(other);
  }
  return mine;
}

function newPane(id) {
  const [host, ...rest] = id.split("/");
  const parts = {
    head: el("div", { class: "head" }),
    talk: el("div", { class: "talk", tabIndex: 0 }, el("p", {}, t("loading"))),
    permits: el("div", {}),
    text: el("textarea", { rows: 2 }),
    interrupt: el("input", { type: "checkbox" }),
    send: el("button", { type: "submit", class: "primary" }, t("send")),
    said: el("span", { class: "said", role: "status" }),
    error: el("p", { class: "error", role: "alert" }),
  };
  const mine = {
    id, host, name: rest.join("/"), parts, worker: null, sought: false, busy: false, following: true, scroll: 0,
    version: null, start: null, wanted: null, asked: 0, events: [], full: new Set(), openSteps: new Set(),
  };
  parts.interruptLabel = el("label", {}, parts.interrupt, t("interrupt"));
  parts.composer = el("form", {
    class: "composer", onsubmit: (event) => { event.preventDefault(); send(mine); },
  }, parts.text, parts.error, el("div", { class: "row" }, parts.said, parts.interruptLabel, parts.send));
  parts.text.addEventListener("input", () => { parts.said.textContent = ""; });
  parts.text.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); send(mine); }
  });
  parts.talk.addEventListener("scroll", () => notePlace(mine));
  new ResizeObserver(() => { if (mine === pane && mine.following) toEnd(mine); }).observe(parts.talk);
  return mine;
}

/** Remembers where the reader is; at the end the conversation keeps following the worker. */
function notePlace(mine) {
  const { talk } = mine.parts;
  if (!talk.clientHeight) return;
  mine.scroll = talk.scrollTop;
  mine.following = talk.scrollHeight - talk.scrollTop - talk.clientHeight < AT_END;
}

function toEnd({ parts: { talk } }) {
  talk.scrollTop = talk.scrollHeight;
}

function showPane(id) {
  pane = id ? paneOf(id) : null;
  if (!pane) {
    $("detail").replaceChildren(el("p", {}, t("pick")));
    return;
  }
  const { parts, following, scroll } = pane;
  $("detail").replaceChildren(parts.head, parts.talk, parts.permits, parts.composer);
  if (following) toEnd(pane);
  else parts.talk.scrollTop = scroll;
}

function renderDetail() {
  document.body.classList.toggle("open", Boolean(pane));
  if (!pane) return;
  const { parts, busy } = pane;
  const worker = opened();
  const live = Boolean(worker) && LIVE.has(worker.state);
  const online = Boolean(hostOf(worker)?.online);
  const facts = worker ? [
    hosts.length > 1 ? worker.host : null, worker.project, worker.branch, worker.tool,
    age(worker.started_at, worker.ended_at ?? new Date(), t),
    worker.report ? `${t("report")}: ${worker.report}` : null,
  ] : [loaded ? t("gone") : t("loading")];
  const mine = pane;
  const away = Boolean(worker) && "collected" in worker;
  const headButton = (key, onclick) => el("button", {
    type: "button", class: "link", "data-key": key, "aria-disabled": String(busy), onclick,
  }, t(key));
  const kept = [update(parts.head, [
    el("button", { type: "button", class: "back", "data-key": "back", onclick: () => { location.hash = ""; } }, t("back")),
    el("h2", {}, worker?.card || pane.name),
    worker ? el("span", { class: `state ${worker.state}` }, t(STATE_TEXT[worker.state] ?? "stateLost")) : null,
    live ? el("button", {
      type: "button", class: "danger stop", disabled: !online, "data-key": "stop", onclick: askStop,
    }, t("stop")) : null,
    el("p", { class: "facts" }, facts.filter(Boolean).join(" · ")),
    away ? el("p", { class: "facts branch" }, ...branchFacts(worker.collected, t).map((fact) => el("span", {}, fact)),
      online ? headButton("collect", () => act(mine, "/api/collect", { worker: mine.name })) : null,
      !online && worker.locked ? headButton("unlock", askUnlock) : null) : null,
  ]), update(parts.permits, (worker?.permits ?? []).map((permit) => permitNode(pane, permit, online)))];
  const label = t(live || !worker ? "write" : "resume");
  parts.text.placeholder = label;
  parts.text.setAttribute("aria-label", label);
  parts.interruptLabel.hidden = !live;
  parts.text.disabled = !worker || !online;
  parts.send.disabled = !worker || !online;
  parts.send.setAttribute("aria-disabled", String(busy));
  if (kept.includes(false)) parts.talk.focus({ preventScroll: true });
}

/** A busy button is only `aria-disabled`: a disabled one would lose the focus. */
function permitNode(mine, permit, online) {
  return el("div", { class: "permit", "data-key": `permit ${permit.id}` },
    el("p", {}, t("asks", { title: permit.title }), permit.reason ? ` (${permit.reason})` : ""),
    ...[true, false].map((allow) => el("button", {
      type: "button", class: allow ? "primary" : "", disabled: !online, "aria-disabled": String(mine.busy),
      "data-key": `permit ${permit.id} ${allow}`,
      onclick: () => act(mine, "/api/permit", { id: permit.id, allow }),
    }, t(allow ? "allow" : "deny"))));
}

function eventTitle(event) {
  if (event.kind === "hub_in") return t("kindHubIn", { who: event.who === "owner" ? t("owner") : event.who });
  if (event.kind !== "hub_out") return t(KIND_TEXT[event.kind] ?? "kindMessage");
  const who = { owner: t("owner"), all: t("everyone") }[event.who] ?? event.who;
  return t("kindHubOut", { who });
}

function eventNode(mine, { at, event }) {
  const short = shortened(event.text);
  const full = mine.full.has(at);
  const asks = event.kind === "permission" || (event.kind === "hub_out" && event.tool === "question");
  return el("article", { class: `event ${event.kind}${asks ? " asks" : ""}`, "data-key": `event ${at}` },
    el("div", { class: "by" }, eventTitle(event), event.at ? el("time", { dateTime: event.at }, clock(event.at)) : null),
    el("div", { class: "text" }, short && !full ? short : event.text),
    short ? el("button", {
      type: "button", class: "link", "data-key": `full ${at}`,
      onclick: () => {
        if (!mine.full.delete(at)) mine.full.add(at);
        renderTalk(mine);
        notePlace(mine);
      },
    }, t(full ? "less" : "more")) : null);
}

/** Steps in a row. Earlier events may join in front, so any open step keeps the group open. */
function stepsNode(mine, { at, steps }) {
  const { openSteps } = mine;
  const inside = [...openSteps].filter((step) => step >= at && step < at + steps.length);
  return el("details", {
    class: "steps", open: inside.length > 0, "data-key": `steps ${at}`,
    ontoggle: ({ target }) => {
      const size = target.querySelectorAll("li").length;
      for (const step of [...openSteps]) if (step >= at && step < at + size) openSteps.delete(step);
      if (target.open) openSteps.add(at);
      if (mine === pane) notePlace(mine);
    },
  },
  el("summary", {}, t("steps", { count: steps.length }), el("code", {}, steps.at(-1).text)),
  el("ol", {}, ...steps.map((step) => el("li", {}, t(KIND_TEXT[step.kind]), el("code", {}, step.text)))));
}

function renderTalk(mine) {
  const { talk } = mine.parts;
  const kept = update(talk, [
    mine.start ? el("button", {
      type: "button", class: "link", "data-key": "earlier", onclick: () => loadEarlier(mine),
    }, t("earlier", { count: Math.min(PAGE_EVENTS, mine.start) })) : null,
    ...groupEvents(mine.events, mine.start ?? 0).map((group) => (group.steps ? stepsNode : eventNode)(mine, group)),
  ]);
  if (!kept) talk.focus({ preventScroll: true });
}

/** Reads the conversation from `mine.wanted`; an answer to an older question than the last one is dropped. */
async function loadTalk(mine) {
  mine.asked += 1;
  const { asked: number, wanted } = mine;
  const query = new URLSearchParams({ host: mine.host, worker: mine.name });
  if (wanted !== null) query.set("start", String(wanted));
  if (mine.version && wanted === mine.start) query.set("version", mine.version);
  const answer = await api(`/api/transcript?${query}`);
  if (number !== mine.asked || answer.unchanged) return;
  const { talk } = mine.parts;
  const { scrollTop } = talk;
  const fromEnd = talk.scrollHeight - scrollTop;
  const earlier = mine.start !== null && answer.start < mine.start;
  Object.assign(mine, { version: answer.version, start: answer.start, wanted: answer.start, events: answer.events });
  renderTalk(mine);
  if (mine !== pane) return;
  if (earlier) talk.scrollTop = talk.scrollHeight - fromEnd;
  else if (mine.following) toEnd(mine);
  else talk.scrollTop = scrollTop;
}

async function loadEarlier(mine) {
  if (mine.wanted !== mine.start) return;
  mine.wanted = Math.max(0, mine.start - PAGE_EVENTS);
  mine.following = false;
  try {
    await loadTalk(mine);
  } catch (error) {
    mine.wanted = mine.start;
    mine.parts.error.textContent = error.message;
  }
}

// ---------- actions ----------

/** Runs one action of a worker and reports in its own pane, open or not; meanwhile a second click does nothing. */
async function act(mine, path, body, done = () => {}) {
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
    renderDetail();
    await tick();
  }
}

function send(mine) {
  const { parts, name } = mine;
  const text = parts.text.value.trim();
  if (!text || parts.send.disabled) return;
  const now = parts.interrupt.checked && !parts.interruptLabel.hidden;
  act(mine, "/api/tell", { worker: name, text, now }, (answer) => {
    if (parts.text.value.trim() === text) parts.text.value = "";
    parts.interrupt.checked = false;
    parts.said.textContent = t(answer.how === "resume" ? "sentResume" : "sentMessage");
    mine.following = true;
    if (mine === pane) toEnd(mine);
  });
}

function askStop() {
  const mine = pane;
  const worker = opened();
  if (!worker) return;
  ask("stop", worker, () => act(mine, "/api/stop", { worker: mine.name }));
}

function askUnlock() {
  const mine = pane;
  const worker = opened();
  if (!worker) return;
  ask("unlock", worker, () => act(mine, "/api/unlock", { worker: mine.name }));
}

/** Asks before an action that cannot be taken back; `key` names its texts. */
function ask(key, worker, run) {
  $("ask-title").textContent = t(`${key}Title`, { card: worker.card || worker.name, host: worker.host });
  $("ask-text").textContent = t(`${key}Text`, { host: worker.host });
  $("ask-yes").textContent = t(key);
  $("ask-yes").onclick = () => {
    $("ask-dialog").close();
    run();
  };
  $("ask-dialog").showModal();
}

/** The launch form for the machines that have projects; what was typed stays when the dialog is closed. */
function openLaunch() {
  const dialog = $("launch-dialog");
  const ready = hosts.filter((host) => host.online && host.projects.length);
  const shape = JSON.stringify(ready.map(({ name, projects, tools }) => [name, projects, tools]));
  $("no-projects").hidden = ready.length > 0;
  $("launch-yes").hidden = !ready.length;
  if (!launching) dialog.querySelector(".error").textContent = "";
  if (dialog.dataset.shape !== shape) {
    dialog.dataset.shape = shape;
    $("launch-fields").replaceChildren(...(ready.length ? launchFields(ready) : []));
  }
  dialog.showModal();
}

function launchFields(ready) {
  const field = (key, input, wide = false) => el("label", { class: wide ? "wide" : "" }, t(key), input);
  const options = (names) => names.map((name) => el("option", { value: name }, name));
  const all = (key) => [...new Set(ready.flatMap((host) => host[key]))];
  const auto = { name: AUTO, projects: all("projects"), tools: all("tools") };
  const machine = el("select", { name: "host" }, el("option", { value: AUTO }, t("machineAuto")),
    ...options(ready.map((host) => host.name)));
  const project = el("select", { name: "project" });
  const tool = el("select", { name: "tool" });
  const fill = () => {
    const host = [auto, ...ready].find((one) => one.name === machine.value);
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

/** Launches a worker. The dialog may be closed meanwhile: a success then stays quiet, a failure opens it again. */
async function launch(event) {
  event.preventDefault();
  if (launching) return;
  const dialog = $("launch-dialog");
  const button = $("launch-yes");
  const body = Object.fromEntries(new FormData($("launch-form")));
  if (!body.model.trim()) delete body.model;
  launching = true;
  button.setAttribute("aria-disabled", "true");
  button.textContent = t("starting");
  dialog.querySelector(".error").textContent = "";
  try {
    const run = await api("/api/dispatch", body);
    delete dialog.dataset.shape;
    if (dialog.open) {
      dialog.close();
      location.hash = writeHash({ host: run.host, name: run.name });
    }
  } catch (error) {
    dialog.querySelector(".error").textContent = error.message;
    if (!dialog.open) {
      document.querySelector("dialog[open]")?.close();
      dialog.showModal();
    }
  } finally {
    launching = false;
    button.removeAttribute("aria-disabled");
    button.textContent = t("start");
    await tick();
  }
}

// ---------- the loop ----------

function render() {
  const waiting = workers.filter((worker) => worker.state === "waiting").length;
  document.title = waiting ? `(${waiting}) ${t("title")}` : t("title");
  $("launch").disabled = !loaded;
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
    if (pane && !opened() && !pane.sought && !showFinished && hidden) {
      pane.sought = true;
      showFinished = true;
      await tick();
      return;
    }
    render();
    if (pane) await loadTalk(pane);
    if (mine === asked) notice("");
  } catch (error) {
    if (mine !== asked) return;
    const lost = error instanceof TypeError || error.name === "TimeoutError";
    notice(lost ? t("noService") : error.message);
  } finally {
    if (mine === asked) timer = setTimeout(tick, document.hidden ? HIDDEN_POLL_MS : POLL_MS);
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
  const left = pane?.id;
  if (id !== (left ?? null) || !$("detail").firstChild) showPane(id);
  render();
  const hiddenPart = pane ? $("list") : $("detail");
  if (id !== (left ?? null) && !hiddenPart.offsetParent) {
    if (pane) pane.parts.talk.focus({ preventScroll: true });
    else document.querySelector(`[data-key="${CSS.escape(`worker ${left}`)}"]`)?.focus();
  }
  tick();
}

function start() {
  document.documentElement.lang = language;
  for (const [id, key] of Object.entries({
    title: "title", launch: "launch", "launch-title": "launch",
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
