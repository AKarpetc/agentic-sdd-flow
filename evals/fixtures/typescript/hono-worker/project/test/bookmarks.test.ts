import { describe, expect, it } from 'vitest';
import { createApp } from '../src/app';

describe('GET /api/bookmarks', () => {
  it('lists the sample bookmarks', async () => {
    const res = await createApp().request('/api/bookmarks');
    expect(res.status).toBe(200);
    const body = (await res.json()) as { items: { id: string }[] };
    expect(body.items.map((item) => item.id)).toEqual(['b1', 'b2', 'b3']);
  });

  it('filters by tag', async () => {
    const res = await createApp().request('/api/bookmarks?tag=web-dev');
    const body = (await res.json()) as { items: { id: string }[] };
    expect(body.items.map((item) => item.id)).toEqual(['b1', 'b2']);
  });

  it('matches a tag in any case', async () => {
    const res = await createApp().request('/api/bookmarks?tag=Cooking');
    const body = (await res.json()) as { items: { id: string }[] };
    expect(body.items.map((item) => item.id)).toEqual(['b3']);
  });
});

describe('GET /api/bookmarks/:id', () => {
  it('returns one bookmark', async () => {
    const res = await createApp().request('/api/bookmarks/b1');
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ id: 'b1', title: 'Hono' });
  });

  it('answers an unknown id with 404 and the not_found code', async () => {
    const res = await createApp().request('/api/bookmarks/nope');
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ error: { code: 'not_found', message: 'Bookmark nope not found' } });
  });
});
