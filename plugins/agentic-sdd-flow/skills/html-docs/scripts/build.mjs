import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { splitFrontMatter } from './lib/frontmatter.mjs';
import { findMarkdown } from './lib/walk.mjs';
import { renderMarkdown, titleOf } from './lib/markdown.mjs';
import { createRenderer } from './lib/mermaid-renderer.mjs';
import { renderPage } from './lib/page.mjs';
import { renderIndex } from './lib/index-page.mjs';
import { builderVersion, readMarker, isFresh } from './lib/freshness.mjs';
import { parseDrill } from './lib/drill.mjs';
import { checkDrill, diagramIdsOf } from './lib/drill-check.mjs';
import { renderTab } from './lib/tabs.mjs';
import { collectDeps, depsHash } from './lib/deps.mjs';
import { checkKinds, renderLegend } from './lib/kinds.mjs';
import { langOf, counterpartOf, readDocsLang } from './lib/lang.mjs';

const scriptsDir = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_ROOT = path.resolve(process.env.HTML_DOCS_ROOT ?? path.join(process.cwd(), 'docs'));
const CACHE_DIR = path.join(scriptsDir, '.cache', 'mermaid');
const WORKSPACE_ROOT = path.resolve(DEFAULT_ROOT, '..');
const DOCS_LANG = readDocsLang(WORKSPACE_ROOT);

const htmlOf = (mdPath) => `${mdPath.slice(0, -3)}.html`;
const oneLine = (text) => String(text).replace(/\s+/g, ' ').trim();

const isUnder = (file, dir) => {
  const rel = path.relative(dir, file);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
};

// Anything under the default root refreshes its index; a directory outside it keeps an index of its own.
function indexRootsOf(dirs, files) {
  const indexRoots = new Set(dirs.filter((dir) => !isUnder(dir, DEFAULT_ROOT)));
  if ([...dirs, ...files].some((file) => isUnder(file, DEFAULT_ROOT))) indexRoots.add(DEFAULT_ROOT);
  return [...indexRoots];
}

function display(file) {
  const rel = path.relative(process.cwd(), file);
  return rel.startsWith('..') || path.isAbsolute(rel) ? file : rel;
}

const unescapeHtml = (text) =>
  text.replace(/&(amp|lt|gt|quot|#39);/g, (_, e) => ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" })[e]);

function readTitle(htmlPath) {
  const head = fs.readFileSync(htmlPath, 'utf8').slice(0, 4096);
  const match = /<title>([^<]*)<\/title>/.exec(head);
  return match ? unescapeHtml(match[1]) : null;
}

const pageTitle = (mdPath, data, body) =>
  (typeof data.title === 'string' && data.title) || titleOf(body) || path.basename(mdPath, path.extname(mdPath));

const href = (from, to) => path.relative(path.dirname(from), to).split(path.sep).map(encodeURIComponent).join('/');

// Pages of one folder that have a generated page or are built in this run.
function siblingsOf(dir, { cache, building }) {
  if (!cache.has(dir)) {
    const pages = fs
      .readdirSync(dir, { withFileTypes: true })
      .filter((e) => e.isFile() && e.name.toLowerCase().endsWith('.md'))
      .map((e) => path.join(dir, e.name))
      .filter((md) => (fs.existsSync(htmlOf(md)) ? readMarker(htmlOf(md)).ours : building.has(md)))
      .sort()
      .map((md) => {
        const { data, body } = splitFrontMatter(fs.readFileSync(md, 'utf8'));
        return { md, title: pageTitle(md, data, body) };
      });
    cache.set(dir, pages);
  }
  return cache.get(dir);
}

function navOf(mdPath, { indexRoots, siblings }) {
  const root = indexRoots.filter((r) => isUnder(mdPath, r)).sort((a, b) => b.length - a.length)[0];
  const nav = {
    indexHref: root ? href(mdPath, path.join(root, 'index.html')) : null,
    pages: siblingsOf(path.dirname(mdPath), siblings).map((p) => ({
      href: href(mdPath, htmlOf(p.md)),
      title: p.title,
      current: p.md === mdPath,
    })),
  };
  const twin = counterpartOf(mdPath, DOCS_LANG).find((p) => fs.existsSync(p));
  if (twin) nav.pair = { href: href(mdPath, htmlOf(twin)), lang: langOf(twin, DOCS_LANG) };
  nav.hash = crypto.createHash('sha256').update(JSON.stringify(nav)).digest('hex').slice(0, 12);
  return nav;
}

function newReport() {
  return { built: 0, fresh: 0, foreign: 0, errors: [], warnings: [] };
}

function printReport(report) {
  console.log(`built ${report.built}, skipped ${report.fresh} (fresh), skipped ${report.foreign} (not ours)`);
  for (const line of report.errors) console.log(`ERROR ${line}`);
  for (const line of report.warnings) console.log(`WARN ${line}`);
}

async function buildFile(mdPath, { force, version, roots, renderer, report, indexRoots, siblings }) {
  const htmlPath = htmlOf(mdPath);
  if (fs.existsSync(htmlPath) && !readMarker(htmlPath).ours) {
    report.foreign += 1;
    report.warnings.push(`${display(mdPath)} ${path.basename(htmlPath)} is not ours, left as is`);
    return;
  }
  const nav = navOf(mdPath, { indexRoots, siblings });
  const { data, body, bodyLineOffset } = splitFrontMatter(fs.readFileSync(mdPath, 'utf8'));
  const deps = collectDeps(body, WORKSPACE_ROOT);
  const depsKey = deps.length ? depsHash(deps) : null;
  if (!force && isFresh(mdPath, htmlPath, version, nav.hash, depsKey)) {
    report.fresh += 1;
    return;
  }

  const lang = langOf(mdPath, DOCS_LANG);
  const page = renderMarkdown(body, { fromFile: mdPath, roots, lineOffset: bodyLineOffset });

  const diagramsSvg = [];
  const diagramErrors = [];
  for (const diagram of page.diagrams) {
    const result = await renderer.render(diagram.source);
    if (result.error) {
      diagramErrors.push({ index: diagram.index, error: result.error, source: diagram.source });
      report.errors.push(`${display(mdPath)}:${diagram.line} ${oneLine(result.error)}`);
    } else {
      diagramsSvg[diagram.index] = result;
    }
  }

  const drillErrors = [];
  const at = (line, message) => {
    const located = /^line (\d+): ([^]*)$/.exec(message);
    drillErrors.push(located ? `${display(mdPath)}:${located[1]} ${oneLine(located[2])}` : `${display(mdPath)}:${line} ${oneLine(message)}`);
  };
  const warn = (m, line) => report.warnings.push(line ? `${display(mdPath)}:${line} ${m}` : `${display(mdPath)} ${m}`);
  const { figures, chartDrills } = assembleDrill(mdPath, page, diagramsSvg, { lang, roots, at, warn });
  for (const message of page.errors) at(0, message);
  report.errors.push(...drillErrors);

  const html = renderPage({
    title: pageTitle(mdPath, data, body),
    sourceName: path.basename(mdPath),
    builtAt: new Date(),
    version,
    bodyHtml: page.html,
    headings: page.headings,
    diagramsSvg,
    diagramErrors,
    hasCharts: page.charts > 0,
    lang,
    nav,
    figures,
    chartDrills,
    chartPlugins: page.chartPlugins,
    depsHash: depsKey,
    errorCount: diagramErrors.length + drillErrors.length,
  });
  fs.writeFileSync(htmlPath, html);
  report.built += 1;
  for (const warning of page.warnings) report.warnings.push(`${display(mdPath)} ${warning}`);
}

const EMPTY_MODEL = { type: 'other', nodes: [], edges: [], messages: [], definedClasses: [] };
const OTHER_PAGE = /^(.+\.md)#(.+)$/;
// An arrow labelled with one of these is a call or a message: it needs its request, response or contract.
const CALL = /\b(REST|gRPC|HTTP|RabbitMQ|CAP|Kafka)\b/i;

function renderEntry(entry, { mdPath, roots, line, at }) {
  const other = entry.open && OTHER_PAGE.exec(entry.open);
  const tabs = entry.tabs.map((tab) => {
    const r = renderTab(tab, { workspaceRoot: WORKSPACE_ROOT, fragmentCtx: { fromFile: mdPath, roots, lineOffset: 0 } });
    for (const message of r.errors) at(line, message);
    return r.diagram ? { title: r.title, diagram: r.diagram } : { title: r.title, html: r.html ?? '' };
  });
  return {
    hint: entry.hint,
    open: other ? null : entry.open,
    href: other ? `${other[1].slice(0, -3)}.html#drill=${encodeURIComponent(other[2])}` : null,
    tabs,
  };
}

const renderEntries = (group, ctx) => Object.fromEntries(Object.entries(group).map(([k, e]) => [k, renderEntry(e, ctx)]));

// Validates kinds and drill blocks and turns them into the data each figure embeds.
function assembleDrill(mdPath, page, diagramsSvg, { lang, roots, at, warn }) {
  const byId = new Map();
  const figures = page.diagrams.map((d) => {
    const model = diagramsSvg[d.index]?.model ?? EMPTY_MODEL;
    for (const message of checkKinds(model)) at(d.line, message);
    if (d.id && byId.has(d.id)) at(d.line, `diagram id "${d.id}" is used twice on this page`);
    const figure = {
      id: d.id,
      title: d.title,
      drillOnly: d.drillOnly,
      legend: renderLegend(model, lang),
      drill: { nodes: {}, edges: {}, messages: {}, steps: [], model, lang },
    };
    if (d.id && !byId.has(d.id)) byId.set(d.id, figure);
    return figure;
  });
  const diagramIds = new Set(byId.keys());
  const idsOfPage = (rel) => diagramIdsOf(path.resolve(path.dirname(mdPath), rel));
  const claimed = new Set();
  for (const block of page.drills) {
    const { spec, errors } = parseDrill(block.text, block.line);
    for (const message of errors) at(block.line, message);
    if (!spec) continue;
    const figure = byId.get(spec.for);
    const result = checkDrill(spec, { model: figure?.drill.model ?? EMPTY_MODEL, diagramIds, idsOfPage });
    for (const message of result.errors) at(block.line, message);
    for (const message of result.warnings) warn(message);
    if (!figure) continue;
    if (claimed.has(spec.for)) at(block.line, `a second drill block for "${spec.for}"`);
    claimed.add(spec.for);
    const ctx = { mdPath, roots, line: block.line, at };
    const messages = renderEntries(spec.messages, ctx);
    const steps =
      spec.steps === 'auto'
        ? figure.drill.model.messages.map((m) => ({ show: [m.n], text: spec.messages[m.n]?.hint ?? '' }))
        : spec.steps ?? [];
    figure.drill = { ...figure.drill, nodes: renderEntries(spec.nodes, ctx), edges: renderEntries(spec.edges, ctx), messages, steps };
  }
  const clickable = (entry) => Boolean(entry && (entry.hint || entry.open || entry.href || entry.tabs?.length));
  for (const [index, figure] of figures.entries()) {
    const line = page.diagrams[index].line;
    const { model, nodes, edges, messages } = figure.drill;
    for (const edge of model.edges) {
      if (CALL.test(edge.label ?? '') && !edges[edge.key]?.tabs?.length) {
        warn(`edge ${edge.key} "${edge.label}" has no request, response or contract tab`, line);
      } else if (figure.id && !clickable(edges[edge.key])) {
        warn(`edge ${edge.key} is not clickable: add a drill entry`, line);
      }
    }
    // A diagram with an id is meant to be explored: every node, arrow and message gets an entry.
    if (!figure.id) continue;
    for (const node of model.nodes) if (!clickable(nodes[node.key])) warn(`node ${node.key} is not clickable: add a drill entry`, line);
    for (const message of model.messages) if (!clickable(messages[message.n])) warn(`message ${message.n} is not clickable: add a drill entry`, line);
  }
  const chartDrills = page.chartDrills.map((c) => ({ points: renderEntries(c.points, { mdPath, roots, line: c.line, at }) }));
  return { figures, chartDrills };
}

async function writeIndex(root, { version, report }) {
  const indexPath = path.join(root, 'index.html');
  if (fs.existsSync(indexPath) && !readMarker(indexPath).ours) {
    report.warnings.push(`${display(indexPath)} is not ours, index not written`);
    return;
  }
  const entries = [];
  for (const mdPath of await findMarkdown(root)) {
    const htmlPath = htmlOf(mdPath);
    if (htmlPath === indexPath || !readMarker(htmlPath).ours) continue;
    entries.push({
      rel: path.relative(root, mdPath).split(path.sep).join('/'),
      title: readTitle(htmlPath) || path.basename(mdPath, path.extname(mdPath)),
      mtime: fs.statSync(mdPath).mtime,
      lang: langOf(mdPath, DOCS_LANG),
    });
  }
  fs.writeFileSync(indexPath, renderIndex(entries, { version }));
}

// dirs: the directory arguments behind files; they decide which indexes are written.
async function run(files, { dirs, force, roots }) {
  const version = builderVersion();
  const report = newReport();
  const renderer = await createRenderer({ cacheDir: CACHE_DIR });
  const indexRoots = indexRootsOf(dirs, files);
  const siblings = { cache: new Map(), building: new Set(files) };
  try {
    for (const mdPath of files) {
      try {
        await buildFile(mdPath, { force, version, roots, renderer, report, indexRoots, siblings });
      } catch (error) {
        report.errors.push(`${display(mdPath)} ${oneLine(error.message)}`);
      }
    }
  } finally {
    await renderer.close();
  }
  for (const root of indexRoots) {
    try {
      await writeIndex(root, { version, report });
    } catch (error) {
      report.errors.push(`${display(path.join(root, 'index.html'))} ${oneLine(error.message)}`);
    }
  }
  printReport(report);
  return report;
}

const isSkippedPath = (rel) => rel.split(/[\\/]/).some((part) => part === 'node_modules' || part.startsWith('.'));

function watch(targets, { roots }) {
  const pendingFiles = new Set();
  const pendingDirs = new Set();
  let timer = null;
  let chain = Promise.resolve();

  const flush = () => {
    const files = [...pendingFiles].filter((file) => fs.existsSync(file));
    const dirs = [...pendingDirs];
    pendingFiles.clear();
    pendingDirs.clear();
    chain = chain.then(async () => {
      const report = await run(files, { dirs, force: true, roots });
      process.exitCode = report.errors.length ? 1 : 0;
    });
  };

  const queue = (dir, file) => {
    if (dir) pendingDirs.add(dir);
    pendingFiles.add(file);
    clearTimeout(timer);
    timer = setTimeout(flush, 200);
  };

  for (const target of targets) {
    if (target.isDir) {
      fs.watch(target.path, { recursive: true }, (_, filename) => {
        if (!filename || !filename.toLowerCase().endsWith('.md') || isSkippedPath(filename)) return;
        queue(target.path, path.join(target.path, filename));
      });
    } else {
      fs.watch(target.path, () => queue(null, target.path));
    }
  }
  console.log(`watching ${targets.map((t) => display(t.path)).join(', ')}`);
}

async function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: { force: { type: 'boolean', default: false }, watch: { type: 'boolean', default: false } },
  });

  const targets = [];
  for (const arg of positionals.length ? positionals : [DEFAULT_ROOT]) {
    const full = path.resolve(arg);
    if (!fs.existsSync(full)) {
      console.log(`ERROR ${arg} does not exist`);
      process.exitCode = 1;
      return;
    }
    const isDir = fs.statSync(full).isDirectory();
    if (!isDir && !full.toLowerCase().endsWith('.md')) {
      console.log(`ERROR ${arg} is not a .md file`);
      process.exitCode = 1;
      return;
    }
    targets.push({ path: full, isDir });
  }

  const dirs = targets.filter((t) => t.isDir).map((t) => t.path);
  const roots = [...new Set([...dirs, DEFAULT_ROOT])];
  const files = [];
  for (const target of targets) files.push(...(target.isDir ? await findMarkdown(target.path) : [target.path]));

  const report = await run([...new Set(files)], { dirs, force: values.force, roots });
  process.exitCode = report.errors.length ? 1 : 0;
  if (values.watch) watch(targets, { roots });
}

await main();
