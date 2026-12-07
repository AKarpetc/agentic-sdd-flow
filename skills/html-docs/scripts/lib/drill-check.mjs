import fs from 'node:fs';
import MarkdownIt from 'markdown-it';
import { parseFenceInfo } from './fence-info.mjs';

const md = new MarkdownIt({ html: true });

export function diagramIdsOf(mdPath) {
  if (!fs.existsSync(mdPath)) return null;
  const ids = new Set();
  for (const token of md.parse(fs.readFileSync(mdPath, 'utf8'), {})) {
    if (token.type !== 'fence') continue;
    const info = parseFenceInfo(token.info);
    if (info.lang === 'mermaid' && info.id) ids.add(info.id);
  }
  return ids;
}

const OTHER_PAGE = /^(.+\.md)#(.+)$/;

export function checkDrill(spec, { model, diagramIds, idsOfPage }) {
  const errors = [];
  const warnings = [];
  const error = (m) => errors.push(`line ${spec.line}: ${m}`);
  if (!diagramIds.has(spec.for)) {
    error(`for: no diagram with id "${spec.for}" on this page`);
    return { errors, warnings };
  }
  const nodes = new Set(model.nodes.map((n) => n.key));
  const edges = new Set(model.edges.map((e) => e.key));
  const messages = new Set(model.messages.map((m) => m.n));
  const isSequence = model.type === 'sequence';

  const checkTarget = (id, where) => {
    const other = OTHER_PAGE.exec(id);
    if (other) {
      const ids = idsOfPage(other[1]);
      if (!ids || !ids.has(other[2])) warnings.push(`line ${spec.line}: open target ${id} not found`);
    } else if (!diagramIds.has(id)) error(`${where}: no diagram with id "${id}" on this page`);
  };
  const checkEntry = (entry, where) => {
    if (entry.open) checkTarget(entry.open, `${where} open`);
    for (const tab of entry.tabs) if (tab.kind === 'diagram' && !diagramIds.has(tab.value)) error(`${where} tab "${tab.title}": no diagram with id "${tab.value}" on this page`);
  };

  for (const [key, entry] of Object.entries(spec.nodes)) {
    if (!nodes.has(key)) error(`node "${key}" is not in diagram ${spec.for}`);
    checkEntry(entry, `node ${key}`);
  }
  for (const [key, entry] of Object.entries(spec.edges)) {
    if (!edges.has(key)) error(`edge "${key}" is not in diagram ${spec.for}`);
    checkEntry(entry, `edge ${key}`);
  }
  const messageKeys = Object.keys(spec.messages);
  if (messageKeys.length && !isSequence) error(`messages: only a sequence diagram has numbered messages`);
  else {
    for (const n of messageKeys) {
      if (!messages.has(Number(n))) error(`message ${n} is not in diagram ${spec.for}`);
      checkEntry(spec.messages[n], `message ${n}`);
    }
  }
  if (spec.steps === 'auto' && !isSequence) error('steps: auto works on a sequence diagram only');
  if (Array.isArray(spec.steps)) {
    spec.steps.forEach((step, i) => {
      for (const item of step.show) {
        const known = isSequence ? messages.has(Number(item)) : nodes.has(String(item)) || edges.has(String(item));
        if (!known) error(`step ${i + 1}: "${item}" is not in diagram ${spec.for}`);
      }
    });
  }
  return { errors, warnings };
}
