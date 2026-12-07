import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { findMarkdown } from '../lib/walk.mjs';

test('finds markdown files, skipping node_modules, dot-folders and other extensions', async () => {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'html-docs-walk-'));
  try {
    const files = ['a.md', 'sub dir/б.md', 'node_modules/x.md', '.hidden/y.md', '.git/z.md', 'c.txt'];
    for (const f of files) {
      await fs.mkdir(path.dirname(path.join(tmp, f)), { recursive: true });
      await fs.writeFile(path.join(tmp, f), '# x');
    }
    assert.deepEqual(await findMarkdown(tmp), [path.join(tmp, 'a.md'), path.join(tmp, 'sub dir', 'б.md')]);
  } finally {
    await fs.rm(tmp, { recursive: true, force: true });
  }
});
