import fs from 'node:fs';
import path from 'node:path';

const SCHEME = /^[a-z][a-z0-9+.-]*:/i;
const LINE_ANCHOR = /^L(\d+)(?:-L\d+)?$/;

export const isExternal = (url) => SCHEME.test(url);

function decode(part) {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

export function resolveLocal(url, fromFile) {
  return path.resolve(path.dirname(fromFile), decode(url));
}

const isUnder = (abs, root) => {
  const rel = path.relative(root, abs);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
};

export function rewriteHref(href, { fromFile, roots }) {
  if (!href || href.startsWith('#') || isExternal(href)) return { href };

  const hashAt = href.indexOf('#');
  const target = hashAt < 0 ? href : href.slice(0, hashAt);
  const anchor = hashAt < 0 ? '' : href.slice(hashAt + 1);
  const abs = resolveLocal(target, fromFile);

  if (!fs.existsSync(abs)) return { href, warning: `broken link ${href}` };

  if (!roots.some((root) => isUnder(abs, root))) {
    const line = LINE_ANCHOR.exec(anchor);
    return { href: `vscode://file/${encodeURI(abs)}${line ? `:${line[1]}` : ''}` };
  }

  if (target.toLowerCase().endsWith('.md') && fs.statSync(abs).isFile()) {
    return { href: `${target.slice(0, -3)}.html${hashAt < 0 ? '' : `#${anchor}`}` };
  }
  return { href };
}
