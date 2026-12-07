import crypto from 'node:crypto';
import fs from 'node:fs';
import MarkdownIt from 'markdown-it';
import { parseFenceInfo } from './fence-info.mjs';
import { parseDrill, parseEntry } from './drill.mjs';
import { resolveTabPath } from './tabs.mjs';

const md = new MarkdownIt({ html: true });
const FILE_KINDS = new Set(['code', 'json', 'table']);

// Files a page reads through its drill tabs, found without rendering it.
export function collectDeps(mdBody, workspaceRoot) {
  const files = new Set();
  const add = (entries) => {
    for (const entry of entries) {
      for (const tab of entry.tabs) {
        if (!FILE_KINDS.has(tab.kind) || typeof tab.value !== 'string') continue;
        const abs = resolveTabPath(tab.value.replace(/#L\d+(?:-L\d+)?$/, ''), workspaceRoot);
        if (abs) files.add(abs);
      }
    }
  };
  for (const token of md.parse(mdBody, {})) {
    if (token.type !== 'fence') continue;
    const lang = parseFenceInfo(token.info).lang;
    if (lang === 'drill') {
      const { spec } = parseDrill(token.content, 0);
      if (spec) for (const group of [spec.nodes, spec.edges, spec.messages]) add(Object.values(group));
    } else if (lang === 'chart') {
      let points;
      try {
        points = JSON.parse(token.content)?.drill?.points;
      } catch {
        continue;
      }
      if (points && typeof points === 'object') add(Object.values(points).map((raw) => parseEntry(raw, '', [])));
    }
  }
  return [...files];
}

export function depsHash(files) {
  const hash = crypto.createHash('sha256');
  for (const file of files) {
    let stamp;
    try {
      stamp = String(fs.statSync(file).mtimeMs);
    } catch {
      stamp = 'missing';
    }
    hash.update(`${file}:${stamp}\0`);
  }
  return hash.digest('hex').slice(0, 12);
}
