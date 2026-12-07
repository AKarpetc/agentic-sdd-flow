import fs from 'node:fs';
import path from 'node:path';
import hljs from 'highlight.js';
import { renderFragment } from './markdown.mjs';

const RANGE = /^(.*?)(?:#L(\d+)(?:-L(\d+))?)?$/;

const escapeHtml = (text) =>
  String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

const isUnder = (abs, root) => {
  const rel = path.relative(root, abs);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
};

// A path from a drill tab: relative to the workspace root, never outside it.
export function resolveTabPath(rel, workspaceRoot) {
  const abs = path.resolve(workspaceRoot, rel);
  return isUnder(abs, workspaceRoot) ? abs : null;
}

const vscodeHref = (abs, line) => `vscode://file/${encodeURI(abs)}:${line}`;

function highlight(code, language) {
  return hljs.getLanguage(language) ? hljs.highlight(code, { language, ignoreIllegals: true }).value : escapeHtml(code);
}

function languageOf(file) {
  const ext = path.extname(file).slice(1).toLowerCase();
  const alias = { cs: 'csharp', mjs: 'javascript', js: 'javascript', ts: 'typescript', yml: 'yaml', md: 'markdown', sql: 'sql', py: 'python' };
  return alias[ext] ?? ext;
}

function readFile(rel, workspaceRoot, result) {
  const abs = resolveTabPath(rel, workspaceRoot);
  if (!abs) {
    result.errors.push(`${rel} is outside ${workspaceRoot}`);
    return null;
  }
  result.deps.push(abs);
  if (!fs.existsSync(abs) || !fs.statSync(abs).isFile()) {
    result.errors.push(`${rel} not found`);
    return null;
  }
  return { abs, text: fs.readFileSync(abs, 'utf8') };
}

function renderCode(value, workspaceRoot, result) {
  const [, rel, from, to] = RANGE.exec(value);
  const file = readFile(rel, workspaceRoot, result);
  if (!file) return null;
  const lines = file.text.replace(/\n$/, '').split('\n');
  const start = from ? Number(from) : 1;
  const end = to ? Number(to) : from ? start : lines.length;
  if (start < 1 || end < start || end > lines.length) {
    result.errors.push(`${value}: lines ${start}-${end} are outside the file (${lines.length} lines)`);
    return null;
  }
  const language = languageOf(rel);
  const range = lines.slice(start - 1, end);
  const indent = Math.min(...range.filter((l) => l.trim()).map((l) => /^[ \t]*/.exec(l)[0].length));
  const code = highlight(range.map((l) => l.slice(Number.isFinite(indent) ? indent : 0)).join('\n'), language);
  const numbers = range.map((_, i) => start + i).join('\n');
  return (
    `<p class="tab-source"><a href="${escapeHtml(vscodeHref(file.abs, start))}">${escapeHtml(rel)}:${start}</a></p>` +
    `<pre class="tab-code" data-start="${start}"><span class="line-numbers" aria-hidden="true">${numbers}</span>` +
    `<code class="hljs language-${escapeHtml(language)}">${code}</code></pre>`
  );
}

function renderJson(value, workspaceRoot, result) {
  const file = readFile(value, workspaceRoot, result);
  if (!file) return null;
  let parsed;
  try {
    parsed = JSON.parse(file.text);
  } catch (error) {
    result.errors.push(`${value}: invalid JSON: ${error.message}`);
    return null;
  }
  return (
    `<p class="tab-source"><a href="${escapeHtml(vscodeHref(file.abs, 1))}">${escapeHtml(value)}</a></p>` +
    `<pre class="tab-json"><code class="hljs language-json">${highlight(JSON.stringify(parsed, null, 2), 'json')}</code></pre>`
  );
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (c === '"') quoted = false;
      else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') {
      row.push(cell);
      cell = '';
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++;
      row.push(cell);
      rows.push(row);
      row = [];
      cell = '';
    } else cell += c;
  }
  if (cell !== '' || row.length) {
    row.push(cell);
    rows.push(row);
  }
  const [header = [], ...body] = rows.filter((r) => r.some((x) => x !== ''));
  return body.map((r) => Object.fromEntries(header.map((h, i) => [h, r[i] ?? ''])));
}

function tableHtml(rows) {
  const columns = [];
  for (const row of rows) for (const key of Object.keys(row)) if (!columns.includes(key)) columns.push(key);
  const cell = (v) => escapeHtml(v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : v);
  const head = columns.map((c) => `<th>${escapeHtml(c)}</th>`).join('');
  const body = rows.map((r) => `<tr>${columns.map((c) => `<td>${cell(r[c])}</td>`).join('')}</tr>`).join('');
  return `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function renderTable(value, workspaceRoot, result) {
  if (typeof value !== 'string') return tableHtml(value.rows);
  const file = readFile(value, workspaceRoot, result);
  if (!file) return null;
  if (value.toLowerCase().endsWith('.csv')) return tableHtml(parseCsv(file.text));
  let rows;
  try {
    rows = JSON.parse(file.text);
  } catch (error) {
    result.errors.push(`${value}: invalid JSON: ${error.message}`);
    return null;
  }
  if (!Array.isArray(rows) || !rows.every((r) => r && typeof r === 'object' && !Array.isArray(r))) {
    result.errors.push(`${value}: a table file holds an array of objects`);
    return null;
  }
  return tableHtml(rows);
}

export function renderTab(tab, { workspaceRoot, fragmentCtx }) {
  const result = { title: tab.title, html: null, diagram: null, deps: [], errors: [] };
  if (tab.kind === 'diagram') result.diagram = tab.value;
  else if (tab.kind === 'markdown') {
    const fragment = renderFragment(tab.value, fragmentCtx);
    result.html = fragment.html;
    result.errors.push(...fragment.errors);
  } else if (tab.kind === 'code') result.html = renderCode(tab.value, workspaceRoot, result);
  else if (tab.kind === 'json') result.html = renderJson(tab.value, workspaceRoot, result);
  else if (tab.kind === 'table') result.html = renderTable(tab.value, workspaceRoot, result);
  return result;
}
