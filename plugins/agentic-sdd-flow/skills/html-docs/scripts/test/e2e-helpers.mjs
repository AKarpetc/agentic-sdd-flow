import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { chromium } from 'playwright-core';

const scriptsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

// Copies the e2e fixture to a temp workspace root, builds it and opens the page in Chrome.
export async function buildE2e() {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-e2e-'));
  await fs.cp(path.join(scriptsDir, 'test', 'fixtures', 'e2e'), tmp, { recursive: true });
  const docs = path.join(tmp, 'docs');
  const stdout = await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path.join(scriptsDir, 'build.mjs'), path.join(docs, 'drill.md')], { cwd: tmp, env: { ...process.env, HTML_DOCS_ROOT: docs } });
    let out = '';
    child.stdout.on('data', (c) => (out += c));
    child.stderr.on('data', (c) => (out += c));
    child.on('error', reject);
    child.on('close', () => resolve(out));
  });
  if (/ERROR/.test(stdout)) throw new Error(`e2e fixture did not build:\n${stdout}`);
  let browser;
  try {
    browser = await chromium.launch({ channel: 'chrome' });
  } catch {
    browser = await chromium.launch();
  }
  const url = pathToFileURL(path.join(docs, 'drill.html')).href;
  return { tmp, browser, url, close: async () => { await browser.close(); await fs.rm(tmp, { recursive: true, force: true }); } };
}

export async function openPage(env, { hash = '', viewport = { width: 1280, height: 900 }, hasTouch = false } = {}) {
  const context = await env.browser.newContext({ viewport, hasTouch });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(env.url + hash);
  await page.waitForFunction(() => window.htmlDocs && window.htmlDocs.ready, null, { timeout: 5000 });
  return { page, errors, context };
}

export const visible = (page, figureSelector, attr) => page.locator(`${figureSelector} .diagram-stage [${attr}]:visible`).first();
