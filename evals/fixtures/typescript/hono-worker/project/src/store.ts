import type { Bookmark } from './types';

/** Where bookmarks live; the routes only use these three operations. */
export interface BookmarkStore {
  get(id: string): Promise<Bookmark | undefined>;
  list(): Promise<Bookmark[]>;
  put(bookmark: Bookmark): Promise<void>;
}

/** Keeps bookmarks in insertion order for the life of the isolate. */
export class MemoryStore implements BookmarkStore {
  private readonly items = new Map<string, Bookmark>();

  constructor(seed: Bookmark[] = []) {
    for (const bookmark of seed) this.items.set(bookmark.id, bookmark);
  }

  async get(id: string): Promise<Bookmark | undefined> {
    return this.items.get(id);
  }

  async list(): Promise<Bookmark[]> {
    return [...this.items.values()];
  }

  async put(bookmark: Bookmark): Promise<void> {
    this.items.set(bookmark.id, bookmark);
  }
}

/** The sample bookmarks every new store starts with. */
export function seedBookmarks(): Bookmark[] {
  return [
    {
      id: 'b1',
      url: 'https://hono.dev/',
      title: 'Hono',
      tags: ['web-dev', 'framework'],
      createdAt: '2026-01-05T10:00:00.000Z',
    },
    {
      id: 'b2',
      url: 'https://developer.mozilla.org/en-US/docs/Web/API/fetch',
      title: 'fetch() on MDN',
      tags: ['web-dev', 'reference'],
      createdAt: '2026-01-06T09:30:00.000Z',
    },
    {
      id: 'b3',
      url: 'https://example.com/recipes/bread',
      title: 'Sourdough bread',
      tags: ['cooking'],
      createdAt: '2026-01-07T18:15:00.000Z',
    },
  ];
}
