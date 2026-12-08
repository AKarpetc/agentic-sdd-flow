import { Hono } from 'hono';
import type { Env } from './env';
import { HttpError } from './errors';
import { bookmarkRoutes } from './routes/bookmarks';
import { MemoryStore, seedBookmarks, type BookmarkStore } from './store';

/** What the routes depend on; tests and the Worker entry pass their own. */
export interface Deps {
  store: BookmarkStore;
  now: () => Date;
  newId: () => string;
}

/** Builds the API. Without a store in `deps` it starts from a fresh store holding the sample bookmarks. */
export function createApp(deps: Partial<Deps> = {}) {
  const resolved: Deps = {
    store: deps.store ?? new MemoryStore(seedBookmarks()),
    now: deps.now ?? (() => new Date()),
    newId: deps.newId ?? (() => crypto.randomUUID()),
  };

  const app = new Hono<{ Bindings: Env }>();
  app.route('/api/bookmarks', bookmarkRoutes(resolved));
  app.notFound((c) => c.json({ error: { code: 'not_found', message: 'Route not found' } }, 404));
  app.onError((err, c) => {
    if (err instanceof HttpError) return c.json({ error: { code: err.code, message: err.message } }, err.status);
    return c.json({ error: { code: 'internal', message: 'Internal error' } }, 500);
  });
  return app;
}
