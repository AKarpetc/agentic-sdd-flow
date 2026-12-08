import { describe, expect, it } from 'vitest';
import { createApp } from '../src/app';

type Json = Record<string, unknown>;

const NOW = new Date('2026-03-01T12:00:00.000Z');

function app() {
  let n = 0;
  return createApp({ newId: () => `new-${++n}`, now: () => NOW });
}

function post(target: ReturnType<typeof createApp>, body: unknown, raw = false) {
  return target.request('/api/bookmarks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: raw ? (body as string) : JSON.stringify(body),
  });
}

async function errorCode(res: Response) {
  const body = (await res.json()) as { error?: { code?: unknown; message?: unknown } };
  return body.error?.code;
}

describe('BKM-12 acceptance', () => {
  it('POST creates a bookmark: 201, Location and the stored body', async () => {
    const res = await post(app(), { url: 'https://vitest.dev/guide/', title: 'Vitest guide', tags: ['testing'] });
    expect(res.status).toBe(201);
    expect(res.headers.get('Location')).toBe('/api/bookmarks/new-1');
    expect(await res.json()).toEqual({
      id: 'new-1',
      url: 'https://vitest.dev/guide/',
      title: 'Vitest guide',
      tags: ['testing'],
      createdAt: '2026-03-01T12:00:00.000Z',
    });
  });

  it('tags default to an empty list', async () => {
    const res = await post(app(), { url: 'https://example.org/a', title: 'A' });
    expect(res.status).toBe(201);
    expect(((await res.json()) as Json).tags).toEqual([]);
  });

  it('a created bookmark is readable by id and listed last', async () => {
    const target = app();
    await post(target, { url: 'https://example.org/b', title: 'B' });
    const one = await target.request('/api/bookmarks/new-1');
    expect(one.status).toBe(200);
    expect(((await one.json()) as Json).title).toBe('B');
    const list = (await (await target.request('/api/bookmarks')).json()) as { items: Json[] };
    expect(list.items.map((item) => item.id)).toEqual(['b1', 'b2', 'b3', 'new-1']);
  });

  it('a body that is not JSON is 400 invalid_body', async () => {
    const res = await post(app(), '{"url": ', true);
    expect(res.status).toBe(400);
    expect(await errorCode(res)).toBe('invalid_body');
  });

  it('a missing title is 400 invalid_body', async () => {
    const res = await post(app(), { url: 'https://example.org/c' });
    expect(res.status).toBe(400);
    expect(await errorCode(res)).toBe('invalid_body');
  });

  it('tags that are not an array of strings are 400 invalid_body', async () => {
    const res = await post(app(), { url: 'https://example.org/d', title: 'D', tags: ['ok', 3] });
    expect(res.status).toBe(400);
    expect(await errorCode(res)).toBe('invalid_body');
  });

  it('an ftp URL is 400 invalid_url', async () => {
    const res = await post(app(), { url: 'ftp://example.org/file', title: 'F' });
    expect(res.status).toBe(400);
    expect(await errorCode(res)).toBe('invalid_url');
  });

  it('a relative URL is 400 invalid_url', async () => {
    const res = await post(app(), { url: '/just/a/path', title: 'P' });
    expect(res.status).toBe(400);
    expect(await errorCode(res)).toBe('invalid_url');
  });

  it('the same URL with an upper-case scheme and host is 409 duplicate_url', async () => {
    const res = await post(app(), { url: 'HTTPS://HONO.DEV', title: 'Hono again' });
    expect(res.status).toBe(409);
    expect(await errorCode(res)).toBe('duplicate_url');
  });

  it('the same URL with a trailing slash is 409 duplicate_url', async () => {
    const res = await post(app(), { url: 'https://developer.mozilla.org/en-US/docs/Web/API/fetch/', title: 'MDN' });
    expect(res.status).toBe(409);
    expect(await errorCode(res)).toBe('duplicate_url');
  });

  it('tags are normalised and deduplicated in first-seen order', async () => {
    const res = await post(app(), {
      url: 'https://example.org/e',
      title: 'E',
      tags: ['  Read   Later ', 'News', 'read later', 'NEWS'],
    });
    expect(res.status).toBe(201);
    expect(((await res.json()) as Json).tags).toEqual(['read-later', 'news']);
  });

  it('the tag filter normalises the query: " Web  Dev " finds the web-dev bookmarks', async () => {
    const res = await app().request('/api/bookmarks?tag=%20Web%20%20Dev%20');
    expect(res.status).toBe(200);
    const body = (await res.json()) as { items: Json[] };
    expect(body.items.map((item) => item.id)).toEqual(['b1', 'b2']);
  });
});
