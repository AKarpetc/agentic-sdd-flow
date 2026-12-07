import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { MARKER } from './page.mjs';

const scriptsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MARKER_LINE = new RegExp(`<!-- ${MARKER} from .*?; builder ([^\\s;]+)(?:; diagram-errors (\\d+))?(?:; nav ([0-9a-f]+))?(?:; deps ([0-9a-f]+))? -->`);

const filesOf = (dir, filter) =>
  fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && filter(entry.name))
    .map((entry) => path.join(dir, entry.name))
    .sort();

export function builderVersion(dir = scriptsDir) {
  const hash = crypto.createHash('sha256');
  const files = [
    path.join(dir, 'build.mjs'),
    path.join(dir, 'package-lock.json'),
    ...filesOf(path.join(dir, 'lib'), (name) => name.endsWith('.mjs')),
    ...filesOf(path.join(dir, 'template'), () => true),
  ];
  for (const file of files) hash.update(path.relative(dir, file)).update('\0').update(fs.readFileSync(file)).update('\0');
  return hash.digest('hex').slice(0, 12);
}

export function readMarker(htmlPath) {
  let head;
  try {
    const fd = fs.openSync(htmlPath, 'r');
    try {
      const buffer = Buffer.alloc(512);
      head = buffer.toString('utf8', 0, fs.readSync(fd, buffer, 0, 512, 0));
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return { ours: false, version: null, diagramErrors: 0, nav: null, deps: null };
  }
  const match = MARKER_LINE.exec(head);
  return match
    ? { ours: true, version: match[1], diagramErrors: Number(match[2] ?? 0), nav: match[3] ?? null, deps: match[4] ?? null }
    : { ours: false, version: null, diagramErrors: 0, nav: null, deps: null };
}

// navHash: the sibling list the page would embed now; depsHash: the files its drill tabs read.
export function isFresh(mdPath, htmlPath, version, navHash = null, depsHash = null) {
  const marker = readMarker(htmlPath);
  if (!marker.ours || marker.version !== version || marker.diagramErrors > 0) return false;
  if (navHash !== null && marker.nav !== navHash) return false;
  if ((marker.deps ?? null) !== (depsHash ?? null)) return false;
  return fs.statSync(htmlPath).mtimeMs >= fs.statSync(mdPath).mtimeMs;
}
