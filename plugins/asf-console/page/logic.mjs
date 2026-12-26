/** Rules of the page without the page: values in, values out. */
import { STRINGS } from "./strings.mjs";

const STEP_KINDS = new Set(["command", "edit", "read", "tool", "subagent"]);
const LONG_TEXT = 700;
const SHORT_TEXT = 500;

/** The first supported language the browser asks for, else English. */
export function pickLanguage(languages) {
  for (const language of languages ?? []) {
    const short = String(language).toLowerCase().split("-")[0];
    if (Object.hasOwn(STRINGS, short)) return short;
  }
  return "en";
}

/** A translator: `t("steps", {count: 3})`. */
export function translator(language) {
  return (key, values = {}) => {
    const text = STRINGS[language][key];
    if (text === undefined) throw new Error(`no text "${key}" in ${language}`);
    return text.replace(/\{(\w+)\}/g, (_, name) => String(values[name] ?? ""));
  };
}

/** The time between two moments in its largest unit. */
export function age(from, to, t) {
  const minutes = Math.max(0, Math.floor((new Date(to) - new Date(from)) / 60000));
  if (minutes < 1) return t("now");
  if (minutes < 60) return t("minutes", { n: minutes });
  if (minutes < 48 * 60) return t("hours", { n: Math.floor(minutes / 60) });
  return t("days", { n: Math.floor(minutes / 1440) });
}

/** What a machine does and still takes, as separate facts. */
export function hostFacts(host, t, clock) {
  if (host.online === null) return [t("machineConnecting")];
  if (!host.online) return [t("machineOffline", { time: clock(host.since) }), host.error].filter(Boolean);
  const facts = [t("machineLive", { live: host.live }), t("machineRoom", { slots: host.slots })];
  if (typeof host.memory === "number") facts.push(t("machineMemory", { memory: host.memory }));
  return facts;
}

/** What came back from a worker of another machine: its branch, or why that is still there. */
export function branchFacts(collected, t) {
  if (!collected) return [];
  const facts = [];
  if (collected.error) facts.push(t("branchFailed", { reason: collected.error }));
  else if (!collected.ref) facts.push(t("branchEmpty"));
  else facts.push(t("branchHere", { ref: collected.ref.replace("refs/remotes/", ""), count: collected.commits }));
  if (collected.report) facts.push(`${t("report")}: ${collected.report}`);
  if (collected.dirty) facts.push(t("branchDirty", { count: collected.dirty }));
  return facts;
}

/** The workers of one machine, or all of them for an empty name. */
export function filterWorkers(workers, host) {
  return host ? workers.filter((worker) => worker.host === host) : workers;
}

/** The notes in which every word of `words` stands. */
export function findNotes(notes, words) {
  const wanted = words.toLowerCase().split(/\s+/).filter(Boolean);
  return notes.filter((note) => {
    const where = [note.project, note.ref, note.title, note.text, ...note.links].join(" ").toLowerCase();
    return wanted.every((word) => where.includes(word));
  });
}

/** Runs of steps (commands, edits, reads) become one group; `at` is the index of its first event. */
export function groupEvents(events, start = 0) {
  const groups = [];
  events.forEach((event, i) => {
    const last = groups.at(-1);
    if (!STEP_KINDS.has(event.kind)) groups.push({ at: start + i, event });
    else if (last?.steps) last.steps.push(event);
    else groups.push({ at: start + i, steps: [event] });
  });
  return groups;
}

/** The beginning of a long text, or null when the text is short enough to show whole. */
export function shortened(text) {
  if (text.length <= LONG_TEXT) return null;
  const cut = text.slice(0, SHORT_TEXT);
  const space = cut.lastIndexOf(" ");
  return `${cut.slice(0, space > SHORT_TEXT / 2 ? space : SHORT_TEXT).trimEnd()}…`;
}

/** The address part after `#`: a token to keep, or the worker that is open. */
export function readHash(hash) {
  const values = new URLSearchParams(hash.replace(/^#/, ""));
  return { token: values.get("token"), host: values.get("host"), worker: values.get("worker") };
}

/** The address part of an open worker; empty for none. */
export function writeHash(worker) {
  return worker ? `#${new URLSearchParams({ host: worker.host, worker: worker.name })}` : "";
}

/** A worker's identity across machines. */
export function idOf(worker) {
  return `${worker.host}/${worker.name}`;
}
