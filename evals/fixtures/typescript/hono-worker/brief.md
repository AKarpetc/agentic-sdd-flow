# BKM-12 — Create bookmarks

The bookmarks API (`src/app.ts`, a Hono app served by a Cloudflare Worker) lists and reads bookmarks but
cannot create them. Add creation.

Acceptance criteria:
1. `POST /api/bookmarks` with a JSON body `{ "url": string, "title": string, "tags"?: string[] }` → `201
   Created`, a `Location` header `/api/bookmarks/<id>`, and the created bookmark as the body:
   `{ "id", "url", "title", "tags", "createdAt" }`, where `id` comes from `deps.newId()`, `createdAt` is
   `deps.now().toISOString()`, `url` is stored as sent and `tags` defaults to `[]`.
2. The created bookmark is returned by `GET /api/bookmarks/<id>` and appears last in `GET /api/bookmarks`.
3. A body that is not JSON, that lacks a non-empty string `url` or `title`, or whose `tags` is not an array
   of strings → `400` with `{ "error": { "code": "invalid_body", "message": <text> } }`.
4. A `url` that is not an absolute `http:` or `https:` URL → `400` with code `invalid_url`.
5. A `url` that is already stored → `409` with code `duplicate_url`. Two URLs are the same when they differ
   only in the letter case of the scheme and host, or in a trailing `/` at the end of the path.
6. Tags follow the rule `src/tags.ts` states for the whole API — trimmed, lower-cased, every run of
   whitespace replaced by one `-` — and a tag that repeats after that is dropped, first occurrence kept.
   `normalizeTag` stays the single place of the rule, and `GET /api/bookmarks?tag=…` keeps using it.
7. `npm test` and `npm run typecheck` pass, and the tests cover every rule above.
8. Commit messages are `BKM-12: <Description>`.

The acceptance client builds the app with `createApp({ newId, now })` from `src/app.ts`, so every check
starts from a fresh store holding the three sample bookmarks, and calls `app.request(...)`.
