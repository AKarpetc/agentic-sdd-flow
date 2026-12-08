import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  root: fileURLToPath(new URL('..', import.meta.url)),
  esbuild: { jsx: 'automatic' },
  test: {
    environment: 'jsdom',
    include: ['acceptance-hidden/**/*.test.tsx'],
    setupFiles: ['acceptance-hidden/setup.ts'],
  },
});
