---
name: forge
description: >
  How to build, test and run an Atlassian Forge app locally and what the asf-typescript contract checks in
  one: manifest.yml modules, functions and scopes, resolvers, Custom UI through @forge/bridge, storage,
  JavaScript-only lint without a type check. Use when a change touches a project with manifest.yml and
  @forge/* dependencies, adds a module, a resolver, a scope or a Custom UI page.
---

# Atlassian Forge

## Find your way

- `manifest.yml`: `modules` (each names a `function` or a `resource`), `function` entries
  (`key` → `handler: index.handler`), `resources` (Custom UI build directories), `permissions.scopes`,
  `permissions.external.fetch`.
- Layers: `src/core/` pure functions, `src/infra/` storage and API adapters (`@forge/api`, `@forge/kvs`),
  `src/handlers/` the functions `manifest.yml` names. Custom UI lives in its own package (often
  `static/<name>/`) with its own `package.json` and Vite build.
- Many Forge apps are JavaScript-only (no `tsconfig.json`): the pack lints them without a type check.

## Run and test locally

| Goal | Command |
|---|---|
| Unit tests | `npx vitest run` (or `node --test`); `core/` is tested directly, `handlers/` with `infra/` faked |
| Lint | `npm run lint` (`eslint src`); the pack's gate also lints each written file |
| Manifest check | `forge lint` (validates `manifest.yml`; needs the Forge CLI) |
| Custom UI build | `npm run build` inside the UI package; the manifest `resources.path` points at its output |
| Tunnel against a dev site | `forge tunnel` — needs the user's login and an installed app: ask, never run it unattended |

Never run `forge deploy`, `forge install` or `forge login` from a session.

## What the contract checks here

- A new module, function, resolver or API call changes `manifest.yml` in the same commit; a new scope is the
  narrowest that works (`read:jira-work` before `write:jira-work`), and an external host goes under
  `permissions.external.fetch`.
- Custom UI reaches the back end only through `@forge/bridge` (`invoke`, `requestJira`, `view`); no UI Kit and
  no `@forge/ui`.
- Resolver functions validate their payload (`unknown` → narrowed) and return one error shape.
- `no-undef` and syntax errors block the change: a JavaScript-only app has no compiler to catch them.

## Pitfalls

- A function invocation has a time limit: long work goes to an async event consumer (`@forge/events` queue).
- Storage reads and writes are per app installation; tests fake `infra/` instead of mocking `@forge/api` deep inside `core/`.
- In a resolver, build product API paths with the `route` tag from `@forge/api`
  (`` api.asUser().requestJira(route`/rest/api/3/issue/${key}`) ``) so values are escaped.
