import fs from 'node:fs';
import path from 'node:path';
import { isExternal, resolveLocal } from './links.mjs';

const MIME = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
};

export function inlineImage(src, fromFile) {
  if (!src || isExternal(src)) return { src };

  const abs = resolveLocal(src.split(/[?#]/)[0], fromFile);
  const mime = MIME[path.extname(abs).toLowerCase()];
  if (!mime) return { src, warning: `unsupported image ${src}` };
  if (!fs.existsSync(abs) || !fs.statSync(abs).isFile()) return { src, warning: `broken image ${src}` };

  return { src: `data:${mime};base64,${fs.readFileSync(abs).toString('base64')}` };
}
