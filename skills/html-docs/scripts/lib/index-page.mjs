import fs from 'node:fs';
import { MARKER, escapeHtml, commentSafe, renderAppBar, themeScript } from './page.mjs';

const pageCss = fs.readFileSync(new URL('../template/page.css', import.meta.url), 'utf8');

const INDEX_CSS = `
[hidden] { display: none !important; }
.index { max-width: 960px; margin: 0 auto; padding: 8px 24px 96px; }
.index-filter { width: 100%; height: 56px; padding: 0 24px; font: inherit; color: var(--fg); background: var(--surface); border: 0; border-radius: 28px; outline: none; }
.index-filter:focus { box-shadow: 0 0 0 2px var(--primary); }
.index-group { margin-top: 24px; padding: 8px 0; background: var(--surface-low); border-radius: var(--radius); }
.index-group h2 { margin: 8px 20px; font-size: 1.25rem; font-weight: 500; }
.index-meta, .index-path, .index-date { color: var(--muted); font-size: 0.8125rem; font-weight: normal; }
.index-path { background: none; }
.index-group ul { list-style: none; padding: 0; margin: 0; }
.index-group li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; margin: 0 8px; padding: 10px 12px; border-radius: 12px; }
.index-group li:hover { background: color-mix(in srgb, var(--fg) 6%, transparent); }
.index-group li a { flex: 1 1 320px; font-weight: 500; text-decoration: none; }
.index-group li a:hover { text-decoration: underline; }
.lang { padding: 0 8px; border-radius: 8px; background: var(--primary-container); color: var(--on-primary-container); font-size: 0.6875rem; font-weight: 500; text-transform: uppercase; }
`;

const FILTER_SCRIPT = `
const input = document.querySelector('.index-filter');
input.addEventListener('input', () => {
  const words = input.value.toLowerCase().split(/\\s+/).filter(Boolean);
  let shown = 0;
  for (const group of document.querySelectorAll('.index-group')) {
    let visible = 0;
    for (const item of group.querySelectorAll('li')) {
      const match = words.every((word) => item.dataset.search.includes(word));
      item.hidden = !match;
      if (match) visible += 1;
    }
    group.hidden = visible === 0;
    shown += visible;
  }
  document.querySelector('.index-empty').hidden = shown > 0;
});
`;

const TOP_LEVEL = '(top level)';

const pad = (n) => String(n).padStart(2, '0');
const formatDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

const pageHref = (rel) => rel.replace(/\.md$/i, '.html').split('/').map(encodeURIComponent).join('/');
const baseOf = (rel) => rel.replace(/(\.en)?\.md$/i, '');

function renderEntry(entry, translated) {
  const lang = translated.has(baseOf(entry.rel)) ? ` <span class="lang">${entry.lang}</span>` : '';
  const search = `${entry.title} ${entry.rel}`.toLowerCase();
  return (
    `<li data-search="${escapeHtml(search)}"><a href="${pageHref(entry.rel)}">${escapeHtml(entry.title)}</a>${lang} ` +
    `<code class="index-path">${escapeHtml(entry.rel)}</code> ` +
    `<time class="index-date" datetime="${entry.mtime.toISOString()}">${formatDate(entry.mtime)}</time></li>`
  );
}

function renderGroup(name, entries, translated) {
  const latest = new Date(Math.max(...entries.map((e) => e.mtime.getTime())));
  const count = `${entries.length} ${entries.length === 1 ? 'page' : 'pages'}`;
  const items = entries.map((e) => renderEntry(e, translated)).join('\n');
  return (
    `<section class="index-group">\n<h2>${escapeHtml(name)} <span class="index-meta">${count} · ${formatDate(latest)}</span></h2>\n` +
    `<ul>\n${items}\n</ul>\n</section>`
  );
}

export function renderIndex(entries, { version = '' } = {}) {
  const sorted = [...entries].sort((a, b) => a.rel.localeCompare(b.rel));
  const langsByBase = new Map();
  for (const e of sorted) langsByBase.set(baseOf(e.rel), (langsByBase.get(baseOf(e.rel)) ?? new Set()).add(e.lang));
  const translated = new Set([...langsByBase].filter(([, langs]) => langs.size > 1 || langs.has('en')).map(([base]) => base));

  const groups = new Map();
  for (const e of sorted) {
    const name = e.rel.includes('/') ? e.rel.slice(0, e.rel.indexOf('/')) : TOP_LEVEL;
    groups.set(name, [...(groups.get(name) ?? []), e]);
  }
  const names = [...groups.keys()].sort((a, b) => (a === TOP_LEVEL ? -1 : b === TOP_LEVEL ? 1 : a.localeCompare(b)));

  return `<!doctype html>
<!-- ${MARKER} from index; builder ${commentSafe(version)} -->
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Docs</title>
${themeScript()}
<style>
${pageCss}
${INDEX_CSS}
</style>
</head>
<body>
${renderAppBar('Docs', { menu: false })}
<main class="index">
<header class="page-header">
<p class="page-meta">${entries.length} ${entries.length === 1 ? 'page' : 'pages'}</p>
</header>
<input type="search" class="index-filter" placeholder="Filter by title or path" aria-label="Filter by title or path">
${names.map((name) => renderGroup(name, groups.get(name), translated)).join('\n')}
<p class="index-empty" hidden>Nothing matches the filter.</p>
</main>
<script>${FILTER_SCRIPT}</script>
</body>
</html>
`;
}
