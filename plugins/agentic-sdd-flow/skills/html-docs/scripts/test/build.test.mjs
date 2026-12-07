import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const fixture = path.join(scriptsDir, 'test', 'fixtures', 'docs');

let tmp;
let docs;

before(async () => {
  tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-build-'));
  docs = path.join(tmp, 'docs');
  await fs.cp(fixture, docs, { recursive: true });
});

after(() => fs.rm(tmp, { recursive: true, force: true }));

// HTML_DOCS_ROOT points the build's default root (normally the repo docs/) at the temp copy.
const spawnBuild = (args) =>
  spawn(process.execPath, [path.join(scriptsDir, 'build.mjs'), ...args], {
    cwd: tmp,
    env: { ...process.env, HTML_DOCS_ROOT: docs },
  });

function build(...args) {
  return new Promise((resolve, reject) => {
    const child = spawnBuild(args);
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => (stdout += chunk));
    child.stderr.on('data', (chunk) => (stderr += chunk));
    child.on('error', reject);
    child.on('close', (code) => resolve({ code, stdout, stderr }));
  });
}

const read = (rel) => fs.readFile(path.join(docs, rel), 'utf8');
const exists = (rel) =>
  fs.access(path.join(docs, rel)).then(
    () => true,
    () => false,
  );

test('builds a docs tree, reports errors and keeps freshness', { timeout: 120000 }, async (t) => {
  const first = await build(docs);

  await t.test('fails on a broken diagram and points at its fence line', () => {
    assert.equal(first.code, 1, first.stdout + first.stderr);
    assert.match(first.stdout, /^ERROR \S*broken\.md:5 /m);
    assert.match(first.stdout, /^built 4, skipped 0 \(fresh\), skipped 1 \(not ours\)$/m);
  });

  await t.test('writes a page next to every source and the index', async () => {
    for (const rel of ['T/01-flow.html', 'T/02.html', 'T/broken.html', 'space dir/ру.html', 'index.html']) {
      assert.ok(await exists(rel), rel);
    }
  });

  await t.test('leaves a hand-made page alone and says so', async () => {
    assert.equal(await read('T/manual.html'), await fs.readFile(path.join(fixture, 'T/manual.html'), 'utf8'));
    assert.match(first.stdout, /^WARN \S*manual\.md .*not ours/m);
  });

  await t.test('renders every diagram and inlines the image and chart', async () => {
    const page = await read('T/01-flow.html');
    assert.equal((page.match(/<figure class="diagram/g) ?? []).length, 3);
    assert.match(page, /src="data:image\/png;base64,/);
    assert.match(page, /<figure class="chart">/);
    assert.match(page, /href="02\.html"/);
    assert.match(first.stdout, /^WARN \S*01-flow\.md broken link missing\.md$/m);
  });

  await t.test('the drawer links the folder pages and the docs index', async () => {
    const page = await read('T/01-flow.html');
    assert.match(page, /<a class="drawer-item drawer-home" href="\.\.\/index\.html">/);
    assert.match(page, /<a class="drawer-item" href="01-flow\.html" aria-current="page">[^]*?Order flow<\/span>/);
    assert.match(page, /<a class="drawer-item" href="02\.html">[^]*?Second<\/span>/);
    assert.match(page, /<a class="drawer-item" href="broken\.html">/);
    assert.doesNotMatch(page, /drawer-item" href="manual\.html"/);
    const alone = await read('space dir/ру.html');
    assert.match(alone, /drawer-home" href="\.\.\/index\.html"/);
    assert.doesNotMatch(alone, /drawer-label">Pages/);
  });

  await t.test('takes the title from front matter', async () => {
    assert.match(await read('T/02.html'), /<title>Second<\/title>/);
  });

  await t.test('indexes the generated pages only', async () => {
    const index = await read('index.html');
    assert.match(index, />Second<\/a>/);
    assert.match(index, />Order flow<\/a>/);
    assert.match(index, /<h2>space dir </);
    assert.doesNotMatch(index, /manual/);
  });

  await t.test('rebuilds only the page with a broken diagram and keeps failing', async () => {
    const second = await build(docs);
    assert.equal(second.code, 1);
    assert.match(second.stdout, /^built 1, skipped 3 \(fresh\), skipped 1 \(not ours\)$/m);
    assert.match(second.stdout, /^ERROR \S*broken\.md:5 /m);
  });

  await t.test('a fixed diagram is built once and then stays fresh', async () => {
    await fs.writeFile(path.join(docs, 'T/broken.md'), '# Broken\n\n```mermaid\nflowchart LR\n  A --> B\n```\n');
    const fixed = await build(docs);
    assert.equal(fixed.code, 0, fixed.stdout);
    assert.match(fixed.stdout, /^built 1, skipped 3 \(fresh\)/m);
    const clean = await build(docs);
    assert.equal(clean.code, 0, clean.stdout);
    assert.match(clean.stdout, /^built 0, skipped 4 \(fresh\), skipped 1 \(not ours\)$/m);
  });

  await t.test('rebuilds a touched source', async () => {
    const later = new Date(Date.now() + 10000);
    await fs.utimes(path.join(docs, 'T/01-flow.md'), later, later);
    const third = await build(docs);
    assert.match(third.stdout, /^built 1, skipped 3 \(fresh\)/m);
  });

  await t.test('rebuilds everything with --force', async () => {
    const forced = await build(docs, '--force');
    assert.match(forced.stdout, /^built 4, skipped 0 \(fresh\), skipped 1 \(not ours\)$/m);
  });

  await t.test('a new page in a folder makes its siblings stale', async () => {
    await fs.writeFile(path.join(docs, 'T/03.md'), '# Third\n');
    const added = await build(docs);
    assert.match(added.stdout, /^built 4, skipped 1 \(fresh\), skipped 1 \(not ours\)$/m);
    assert.match(await read('T/02.html'), /href="03\.html">[^]*?Third<\/span>/);
  });

  const retitle = (title) =>
    fs.writeFile(path.join(docs, 'T/02.md'), `---\ntitle: ${title}\n---\n\nBack to [the flow](01-flow.md).\n`);

  await t.test('a single file under the root refreshes the root index', async () => {
    await retitle('Second single');
    const single = await build(path.join(docs, 'T/02.md'));
    assert.equal(single.code, 0, single.stdout + single.stderr);
    assert.match(single.stdout, /^built 1, skipped 0 \(fresh\), skipped 0 \(not ours\)$/m);
    assert.match(await read('index.html'), />Second single<\/a>/);
  });

  await t.test('a task dir under the root refreshes the root index and gets no index of its own', async () => {
    const past = new Date(Date.now() - 60000);
    await fs.utimes(path.join(docs, 'T/01-flow.md'), past, past);
    await retitle('Second task');
    const task = await build(path.join(docs, 'T'));
    assert.match(task.stdout, /^built 4, skipped 0 \(fresh\), skipped 1 \(not ours\)$/m);
    assert.match(await read('T/01-flow.html'), /href="02\.html">[^]*?Second task<\/span>/);
    assert.match(await read('index.html'), />Second task<\/a>/);
    assert.equal(await exists('T/index.html'), false);
  });

  await t.test('a directory outside the root gets its own index and leaves the root index alone', async () => {
    const plans = path.join(tmp, 'plans');
    await fs.mkdir(plans, { recursive: true });
    await fs.writeFile(path.join(plans, 'p.md'), '# Plan\n');
    const before = await read('index.html');
    const run = await build(plans);
    assert.equal(run.code, 0, run.stdout + run.stderr);
    assert.match(await fs.readFile(path.join(plans, 'index.html'), 'utf8'), />Plan<\/a>/);
    assert.match(await fs.readFile(path.join(plans, 'p.html'), 'utf8'), /drawer-home" href="index\.html"/);
    assert.equal(await read('index.html'), before);
  });

  await t.test('a single-file build links only siblings that have a page', async () => {
    const plans = path.join(tmp, 'plans');
    await fs.writeFile(path.join(plans, 'q.md'), '# Queued\n');
    await build(path.join(plans, 'p.md'), '--force');
    assert.doesNotMatch(await fs.readFile(path.join(plans, 'p.html'), 'utf8'), /href="q\.html"/);
    await build(plans);
    assert.match(await fs.readFile(path.join(plans, 'p.html'), 'utf8'), /href="q\.html"/);
  });

  await t.test('--watch on a task dir refreshes the root index', { timeout: 60000 }, async (st) => {
    const child = spawnBuild([path.join(docs, 'T'), '--watch']);
    st.signal.addEventListener('abort', () => child.kill());
    let stdout = '';
    const waitFor = (re) =>
      new Promise((resolve, reject) => {
        const check = () => re.test(stdout) && resolve();
        child.stdout.on('data', (chunk) => {
          stdout += chunk;
          check();
        });
        child.on('close', () => reject(new Error(`watch exited: ${stdout}`)));
        check();
      });
    try {
      await waitFor(/^watching /m);
      // A write right after the watcher starts can be missed under load; repeat it until a build shows up.
      const again = setInterval(() => retitle('Second watched').catch(() => {}), 2000);
      try {
        await retitle('Second watched');
        await waitFor(/watching [^]*^built 1, /m);
      } finally {
        clearInterval(again);
      }
      assert.match(await read('index.html'), />Second watched<\/a>/);
    } finally {
      child.kill();
    }
  });

  await t.test('never overwrites a hand-made index', async () => {
    await fs.writeFile(path.join(docs, 'index.html'), '<p>mine</p>\n');
    const run = await build(docs);
    assert.equal(await read('index.html'), '<p>mine</p>\n');
    assert.match(run.stdout, /^WARN \S*index\.html .*not ours/m);
  });
});

test('a language pair takes docsLang for the bare name and links both ways', { timeout: 120000 }, async () => {
  const repo = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-pair-'));
  const pairDocs = path.join(repo, 'docs');
  await fs.mkdir(path.join(repo, '.claude'), { recursive: true });
  await fs.mkdir(pairDocs);
  await fs.writeFile(path.join(repo, '.claude', 'agentic-sdd-flow.json'), JSON.stringify({ docsLang: 'en' }));
  await fs.writeFile(path.join(pairDocs, 'arch.md'), '# Architecture\n\nText.\n');
  await fs.writeFile(path.join(pairDocs, 'arch.ru.md'), '# Архитектура\n\nТекст.\n');
  const result = await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(scriptsDir, 'build.mjs'), pairDocs], {
      cwd: repo, env: { ...process.env, HTML_DOCS_ROOT: pairDocs },
    });
    let out = '';
    child.stdout.on('data', (c) => (out += c));
    child.stderr.on('data', (c) => (out += c));
    child.on('error', reject);
    child.on('close', (code) => resolve({ code, out }));
  });
  assert.equal(result.code, 0, result.out);
  const en = await fs.readFile(path.join(pairDocs, 'arch.html'), 'utf8');
  const ru = await fs.readFile(path.join(pairDocs, 'arch.ru.html'), 'utf8');
  assert.match(en, /<html lang="en">/);
  assert.match(ru, /<html lang="ru">/);
  assert.match(en, /<a class="lang-switch" href="arch\.ru\.html" hreflang="ru"/);
  assert.match(ru, /<a class="lang-switch" href="arch\.html" hreflang="en"/);
  await fs.rm(repo, { recursive: true, force: true });
});
