import MarkdownIt from 'markdown-it';
import anchor from 'markdown-it-anchor';
import hljs from 'highlight.js';
import { rewriteHref } from './links.mjs';
import { inlineImage } from './images.mjs';
import { parseFenceInfo } from './fence-info.mjs';
import { parseEntry } from './drill.mjs';

export const slugify = (text) =>
  text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s-]/gu, '')
    .replace(/\s+/g, '-');

const md = new MarkdownIt({
  html: true,
  linkify: true,
  typographer: false,
  highlight: (code, lang) =>
    lang && hljs.getLanguage(lang) ? hljs.highlight(code, { language: lang, ignoreIllegals: true }).value : '',
});
md.use(anchor, { slugify });

const TASK = /^\[([ xX])\] /;
md.core.ruler.after('inline', 'task-lists', (state) => {
  const { tokens } = state;
  tokens.forEach((token, i) => {
    if (token.type !== 'list_item_open' || tokens[i + 1]?.type !== 'paragraph_open') return;
    const inline = tokens[i + 2];
    const first = inline.children[0];
    const match = first?.type === 'text' && TASK.exec(first.content);
    if (!match) return;

    first.content = first.content.slice(match[0].length);
    const checkbox = new state.Token('html_inline', '', 0);
    checkbox.content = `<input type="checkbox" disabled${match[1] === ' ' ? '' : ' checked'}> `;
    inline.children.unshift(checkbox);
    token.attrJoin('class', 'task-list-item');
  });
});

const escape = md.utils.escapeHtml;
const fenceLine = (token, env) => token.map[0] + 1 + env.lineOffset;

const defaultFence = md.renderer.rules.fence;
md.renderer.rules.fence = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  const info = parseFenceInfo(token.info);
  const { lang } = info;

  if (lang === 'mermaid') {
    const index = env.diagrams.length;
    env.diagrams.push({ index, source: token.content, line: fenceLine(token, env), id: info.id, title: info.title, drillOnly: info.drillOnly });
    return `<!--html-docs:diagram:${index}-->\n`;
  }

  if (lang === 'drill') {
    env.drills.push({ text: token.content, line: fenceLine(token, env) });
    return '';
  }

  if (lang === 'chart') {
    let config;
    try {
      config = JSON.parse(token.content);
    } catch (error) {
      env.warnings.push(`invalid chart JSON at line ${fenceLine(token, env)}: ${error.message}`);
      return `<div class="render-error"><p>${escape(error.message)}</p><pre>${escape(token.content)}</pre></div>\n`;
    }
    env.charts += 1;
    const line = fenceLine(token, env);
    const drill = config && typeof config === 'object' ? config.drill : undefined;
    if (drill !== undefined) delete config.drill;
    for (const name of ['annotation', 'zoom', 'datalabels']) if (config?.options?.plugins?.[name]) env.chartPlugins.add(name);
    let drillHtml = '';
    if (drill !== undefined) {
      const index = env.chartDrills.length;
      env.chartDrills.push({ index, line, points: chartPoints(drill, config, line, env.errors) });
      drillHtml = `<!--html-docs:chart-drill:${index}-->`;
    }
    const json = JSON.stringify(config).replace(/</g, '\\u003c');
    const id = info.id ? ` data-chart-id="${escape(info.id)}"` : '';
    return `<figure class="chart"${id}><canvas></canvas><script type="application/json">${json}</script>${drillHtml}</figure>\n`;
  }

  return defaultFence(tokens, idx, options, env, self);
};

// Drill points of a chart: "<label>" or "<dataset label>/<label>", each present in the data.
function chartPoints(drill, config, line, errors) {
  const points = {};
  const raw = drill && typeof drill === 'object' ? drill.points : undefined;
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    errors.push(`line ${line}: chart drill needs points: { "<label>": { … } }`);
    return points;
  }
  const labels = (config.data?.labels ?? []).map(String);
  const datasets = (config.data?.datasets ?? []).map((d) => String(d.label ?? ''));
  for (const [key, value] of Object.entries(raw)) {
    const slash = key.lastIndexOf('/');
    const known = labels.includes(key) || (slash > 0 && datasets.includes(key.slice(0, slash)) && labels.includes(key.slice(slash + 1)));
    if (!known) errors.push(`line ${line}: chart drill point "${key}" not in data`);
    const entryErrors = [];
    points[key] = parseEntry(value, `points.${key}`, entryErrors);
    errors.push(...entryErrors.map((e) => `line ${line}: ${e}`));
  }
  return points;
}

const WEB_LINK = /^https?:\/\//i;

const defaultLinkOpen = md.renderer.rules.link_open ?? ((tokens, idx, options, env, self) => self.renderToken(tokens, idx, options));
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  const { href, warning } = rewriteHref(token.attrGet('href'), env.ctx);
  if (warning) env.warnings.push(warning);
  token.attrSet('href', href);
  if (WEB_LINK.test(href)) {
    token.attrSet('target', '_blank');
    token.attrSet('rel', 'noopener noreferrer');
  }
  return defaultLinkOpen(tokens, idx, options, env, self);
};

const defaultImage = md.renderer.rules.image;
md.renderer.rules.image = (tokens, idx, options, env, self) => {
  const token = tokens[idx];
  const { src, warning } = inlineImage(token.attrGet('src'), env.ctx.fromFile);
  if (warning) env.warnings.push(warning);
  token.attrSet('src', src);
  return defaultImage(tokens, idx, options, env, self);
};

const inlineText = (inline) =>
  inline.children
    .filter((t) => t.type === 'text' || t.type === 'code_inline')
    .map((t) => t.content)
    .join('');

export function titleOf(body) {
  const tokens = md.parse(body, {});
  const i = tokens.findIndex((t) => t.type === 'heading_open' && t.tag === 'h1');
  return i < 0 ? null : inlineText(tokens[i + 1]);
}

export function renderMarkdown(body, ctx) {
  const env = { ctx, lineOffset: ctx.lineOffset ?? 0, diagrams: [], drills: [], charts: 0, chartDrills: [], chartPlugins: new Set(), warnings: [], errors: [] };
  const tokens = md.parse(body, env);

  let title = null;
  const headings = [];
  tokens.forEach((token, i) => {
    if (token.type !== 'heading_open') return;
    const level = Number(token.tag.slice(1));
    const text = inlineText(tokens[i + 1]);
    if (level === 1 && title === null) title = text;
    if (level === 2 || level === 3) headings.push({ level, id: token.attrGet('id'), text });
  });

  const html = md.renderer.render(tokens, md.options, env);
  return {
    html,
    title,
    headings,
    diagrams: env.diagrams,
    drills: env.drills,
    charts: env.charts,
    chartDrills: env.chartDrills,
    chartPlugins: env.chartPlugins,
    warnings: env.warnings,
    errors: env.errors,
  };
}

// Markdown for a drill tab: diagrams belong in a diagram: tab of their own.
export function renderFragment(markdown, ctx) {
  const { html, diagrams, warnings } = renderMarkdown(markdown, ctx);
  const errors = diagrams.length ? ['a tab cannot hold a mermaid block: use a diagram: tab'] : [];
  return { html: html.replace(/<!--html-docs:diagram:\d+-->\n?/g, ''), errors, warnings };
}
