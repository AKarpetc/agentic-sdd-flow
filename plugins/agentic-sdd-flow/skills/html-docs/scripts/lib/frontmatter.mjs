import { load } from 'js-yaml';

const FENCE = /^---[ \t]*$/;

export function splitFrontMatter(src) {
  const lines = src.split(/\r?\n/);
  if (!FENCE.test(lines[0])) return { data: {}, body: src, bodyLineOffset: 0 };
  const close = lines.findIndex((line, i) => i > 0 && FENCE.test(line));
  if (close < 0) return { data: {}, body: src, bodyLineOffset: 0 };

  const bodyLineOffset = close + 1;
  const body = src.split(/(?<=\n)/).slice(bodyLineOffset).join('');
  return { data: toData(lines.slice(1, close).join('\n')), body, bodyLineOffset };
}

// Malformed or non-mapping YAML still counts as front matter, just without data.
function toData(block) {
  let parsed;
  try {
    parsed = load(block);
  } catch {
    return {};
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
  const data = {};
  for (const [key, value] of Object.entries(parsed)) {
    if (value === null || value === undefined) continue;
    data[key] = typeof value === 'object' ? value : String(value);
  }
  return data;
}
