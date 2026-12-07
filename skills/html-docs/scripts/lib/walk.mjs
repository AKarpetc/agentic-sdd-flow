import fs from 'node:fs/promises';
import path from 'node:path';

const isSkippedDir = (name) => name === 'node_modules' || name.startsWith('.');

export async function findMarkdown(root) {
  const found = [];
  async function visit(dir) {
    for (const entry of await fs.readdir(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (!isSkippedDir(entry.name)) await visit(full);
      } else if (entry.isFile() && entry.name.toLowerCase().endsWith('.md')) {
        found.push(full);
      }
    }
  }
  await visit(path.resolve(root));
  return found.sort();
}
