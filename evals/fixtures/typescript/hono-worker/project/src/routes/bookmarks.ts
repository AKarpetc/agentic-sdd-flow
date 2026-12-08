import { Hono } from 'hono';
import type { Deps } from '../app';
import type { Env } from '../env';
import { HttpError } from '../errors';
import { normalizeTag } from '../tags';

/** Routes under /api/bookmarks. */
export function bookmarkRoutes(deps: Deps) {
  const routes = new Hono<{ Bindings: Env }>();

  routes.get('/', async (c) => {
    const tag = c.req.query('tag');
    const all = await deps.store.list();
    const items = tag === undefined ? all : all.filter((bookmark) => bookmark.tags.includes(normalizeTag(tag)));
    return c.json({ items });
  });

  routes.get('/:id', async (c) => {
    const id = c.req.param('id');
    const bookmark = await deps.store.get(id);
    if (!bookmark) throw new HttpError(404, 'not_found', `Bookmark ${id} not found`);
    return c.json(bookmark);
  });

  return routes;
}
