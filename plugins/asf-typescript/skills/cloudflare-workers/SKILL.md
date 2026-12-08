---
name: cloudflare-workers
description: >
  How to build, test and run a Cloudflare Worker locally and what the asf-typescript contract checks in one:
  the Env interface and wrangler config, secrets, D1 migrations, Durable Objects, waitUntil, Web Crypto,
  Hono routing, testing with app.request or the Workers Vitest pool. Use when a change touches a project
  with wrangler.jsonc / wrangler.toml, adds a binding, a route, a cron, a queue or a migration.
---

# Cloudflare Workers

## Find your way

- `wrangler.jsonc` / `wrangler.toml`: `main` (the entry), `compatibility_date`, bindings (`kv_namespaces`,
  `d1_databases`, `r2_buckets`, `durable_objects`, `queues`, `services`), `vars`, `triggers.crons`, `routes`.
- The `Env` interface (often `src/env.ts` or next to the entry) must list every binding and var the config
  declares, with secrets as optional properties.
- The entry's default export: `{ fetch, scheduled?, queue? }`, or a Hono app (`export default app`).

## Run and test locally

| Goal | Command |
|---|---|
| Type check | `npm run typecheck` (`tsc --noEmit`); regenerate binding types with `npx wrangler types` when the config changed |
| Unit and route tests | `npx vitest run`; a Hono app is tested in process with `await app.request('/path', init, env)` |
| Tests inside the Workers runtime | `@cloudflare/vitest-pool-workers` when the project uses it (`env`, `SELF.fetch`, real D1/KV in miniflare) |
| Dev server | `npx wrangler dev` (local, port 8787); stop it in the same command that started it |
| Local D1 | `npx wrangler d1 migrations apply <db> --local`; never `--remote` from a session |
| Secrets for local runs | `.dev.vars` (git-ignored); production secrets only through `wrangler secret put`, never in `vars` |

Never run `wrangler deploy`, `wrangler secret put` or a `--remote` command: they touch a real account.

## What the contract checks here

- A new binding, var, route, cron, queue or Durable Object class changes `wrangler.*` **and** `Env` in the
  same commit; a Durable Object class also needs its `migrations` entry (`new_sqlite_classes`/`new_classes`).
- D1 schema moves by a new numbered file (`migrations/NNNN_name.sql`); an applied file is never edited.
- Work after the response (logging, cache writes, webhooks) goes through `ctx.waitUntil(promise)`; a bare
  un-awaited promise is lost when the response is sent.
- Outbound `fetch(url, { signal: AbortSignal.timeout(ms) })`, then `if (!res.ok)` → a typed error that
  carries the provider status.
- `crypto.subtle` for HMAC and signatures; compare secrets in constant time (`crypto.subtle.timingSafeEqual`
  where available, else compare digests); no `node:crypto`, no `Buffer` unless `nodejs_compat` is on and the
  project already relies on it.
- Bound the request body on public routes (check `content-length` and stop reading past the limit).
- One error body shape and one error mapper (`app.onError` in Hono); never return the stack or a provider's
  message.

## Pitfalls

- Global state lives per isolate and is shared between requests: no per-request data in module scope.
- `Date.now()` does not advance during CPU work, only at I/O, so it cannot time code; tests fix time with
  `vi.useFakeTimers()`.
- KV is eventually consistent: a read right after a write in another location can be stale.
- The tests' `env` is a plain object: build fakes for KV/D1/R2 with the same method names the code calls, and
  type them with the project's `Env`.
