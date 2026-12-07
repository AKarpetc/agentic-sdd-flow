import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { chromium } from 'playwright-core';
import { MODEL_SCRIPT } from './diagram-model.mjs';

const require = createRequire(import.meta.url);
const mermaidDir = path.dirname(require.resolve('mermaid/package.json'));
const mermaidVersion = require('mermaid/package.json').version;

const sha256 = (text) => crypto.createHash('sha256').update(text).digest('hex');

const RENDER_CONFIG = { securityLevel: 'strict', maxTextSize: 200000, maxEdges: 2000 };
const THEMES = { light: 'default', dark: 'dark' };
// A cache entry is valid only for the config and the model script that stamped it.
export const configIdFor = (modelScript) => sha256(JSON.stringify({ ...RENDER_CONFIG, themes: THEMES, model: sha256(modelScript) })).slice(0, 12);
const CONFIG_ID = configIdFor(MODEL_SCRIPT);

async function launchChrome() {
  try {
    return await chromium.launch({ channel: 'chrome' });
  } catch (chromeError) {
    try {
      return await chromium.launch();
    } catch (chromiumError) {
      throw new Error(
        `Cannot start a browser for Mermaid: Google Chrome (channel 'chrome'): ${chromeError.message.split('\n')[0]}; ` +
          `Playwright Chromium: ${chromiumError.message.split('\n')[0]}`,
      );
    }
  }
}

async function renderInPage(page, source, theme) {
  const id = `mmd-${sha256(source + theme).slice(0, 12)}`;
  return page.evaluate(
    async ({ id, source, theme, config }) => {
      try {
        window.mermaid.initialize({ startOnLoad: false, theme, ...config });
        const { svg } = await window.mermaid.render(id, source);
        const holder = document.createElement('div');
        holder.innerHTML = svg;
        const element = holder.querySelector('svg');
        const model = await window.__htmlDocsModel(source, element);
        return { svg: element.outerHTML, model };
      } catch (error) {
        const message = String(error?.message ?? error ?? 'Mermaid render failed').trim();
        return { error: message.slice(0, 2000) || 'Mermaid render failed' };
      } finally {
        for (const leftover of [`d${id}`, `i${id}`, id]) document.getElementById(leftover)?.remove();
      }
    },
    { id, source, theme, config: RENDER_CONFIG },
  );
}

export async function createRenderer({ cacheDir, launch = launchChrome }) {
  let browser = null;
  let page = null;
  let queue = Promise.resolve();

  async function ensurePage() {
    if (page) return page;
    browser = await launch();
    try {
      const fresh = await browser.newPage();
      await fresh.setContent('<!doctype html><html><body></body></html>');
      await fresh.addScriptTag({ content: await fs.readFile(path.join(mermaidDir, 'dist', 'mermaid.min.js'), 'utf8') });
      await fresh.addScriptTag({ content: MODEL_SCRIPT });
      page = fresh;
      return page;
    } catch (error) {
      const failed = browser;
      browser = null;
      await failed.close().catch(() => {});
      throw error;
    }
  }

  async function readCache(file) {
    try {
      const cached = JSON.parse(await fs.readFile(file, 'utf8'));
      if (cached.mermaid !== mermaidVersion || cached.config !== CONFIG_ID) return null;
      const { mermaid, config, ...result } = cached;
      return result;
    } catch {
      return null;
    }
  }

  async function renderUncached(source) {
    const file = path.join(cacheDir, `${sha256(source)}.json`);
    const cached = await readCache(file);
    if (cached) return cached;

    const p = await ensurePage();
    let result;
    if (source.includes('%%{init')) {
      const once = await renderInPage(p, source, THEMES.light);
      result = once.error ? { error: once.error } : { light: once.svg, dark: null, model: once.model };
    } else {
      const light = await renderInPage(p, source, THEMES.light);
      const dark = light.error ? null : await renderInPage(p, source, THEMES.dark);
      const error = light.error ?? dark.error;
      result = error ? { error } : { light: light.svg, dark: dark.svg, model: light.model };
    }

    await fs.mkdir(cacheDir, { recursive: true });
    await fs.writeFile(file, JSON.stringify({ mermaid: mermaidVersion, config: CONFIG_ID, ...result }));
    return result;
  }

  return {
    render(source) {
      const run = queue.then(() => renderUncached(source));
      queue = run.catch(() => {});
      return run;
    },
    async close() {
      await queue;
      if (browser) await browser.close();
      browser = null;
      page = null;
    },
  };
}
