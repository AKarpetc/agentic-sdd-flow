---
name: html-docs
description: Use when writing or updating a project doc (task doc, spec, plan, analysis, test plan) in the docs folder or a plans folder, or when asked to turn Markdown docs into HTML — "сделай html", "собери доку", "открой доку по задаче", "html docs", "build the docs".
---

# html-docs

Markdown in the docs folder is the source; the build writes a self-contained `.html` next to it. Never edit the `.html` by hand: a rebuild overwrites it. A foreign `.html` without the generated marker is never overwritten. Diagrams need Google Chrome or Playwright Chromium; without either, the build reports `ERROR … Cannot start a browser…`.

## Steps

1. Write or update the `.md`; a change spec is created through OpenSpec first — see [Change specs](#change-specs--openspec). The page title is front matter `title`, else the first `# heading`, else the file name. The page language comes from the suffix (`foo.en.md`, `foo.ru.md`), else from `docsLang` in `.claude/agentic-sdd-flow.json` (default `ru`); a page whose other-language twin exists gets a link to it in its header. Open every structure or flow section with a diagram per the Diagram first rules in [references/diagrams.md](references/diagrams.md), detailed as far as the sources allow: every node and arrow clickable, filled with real examples or, when there are none, the planned contract; the text stays complete. Fix every `… is not clickable` WARN of a diagram you wrote. Pick diagrams from [references/diagrams.md](references/diagrams.md), charts from [references/charts.md](references/charts.md), prose rules from [references/no-slop.md](references/no-slop.md).
2. Run `lossless-doc-compress` in inline mode on the prose you wrote.
3. Build:
   ```
   (cd "${CLAUDE_PLUGIN_ROOT}/skills/html-docs/scripts" && test -d node_modules || npm ci) && HTML_DOCS_ROOT=<docs root> node "${CLAUDE_PLUGIN_ROOT}/skills/html-docs/scripts/build.mjs" <path>
   ```
   `<docs root>` is the absolute path of the project's docs folder; without `HTML_DOCS_ROOT` it is `docs` under the cwd. Paths in `drill` tabs are relative to its parent folder. `<path>` is a task dir, the docs root or a `.md` file, and must be absolute: relative paths resolve against the caller's cwd, not the repo. The install guard runs in a subshell so the cwd stays put. No path builds the docs root. Every build that touches a file under the docs root refreshes its `index.html`; a directory outside it (e.g. `plans`) gets its own `<dir>/index.html`.
4. Fix every `ERROR <file>:<line> <msg>`: a diagram you wrote does not render. Exit code is 1 only on ERROR. A page with diagram errors is rebuilt on every run until fixed. An ERROR without `:<line>` is a bad argument (missing path, not a `.md` file) or a browser that will not start. Fix `WARN` lines (bad chart JSON, broken link or image) too; they do not fail the build. Building the whole docs root also reports ERROR/WARN lines from older docs: fix only the ones in files you wrote.
5. Open: `open <file>.html`. `--watch` rebuilds while editing; `--force` rebuilds fresh pages — a page goes stale only when its `.md` changes, so use it after changing an embedded image or creating a missing link target.
6. A chart type, Chart.js option, diagram kind or drill pattern the doc uses and [references/charts.md](references/charts.md) or [references/diagrams.md](references/diagrams.md) does not describe goes into that reference: when to use it and a minimal example. Build the example as a scratch `.md` before saving it.

Report line: `built N, skipped M (fresh), skipped K (not ours)`.

## Change specs — OpenSpec

A spec of one change (why, requirements, design, tasks) is an OpenSpec change; analyses, reports and test plans stay plain Markdown. The CLI runs pinned through npx, written `$OS` below: `npx -y @fission-ai/openspec@2.0.0`. Run every command from the docs root.

1. No `openspec/config.yaml` under the docs root yet: `$OS init --tools none --no-animation .` — `--tools none` keeps OpenSpec's own skills out of the repo.
2. `$OS new change <name>`, the name is the task key in lowercase plus a slug: `proj-123-synonyms`.
3. Write the artifacts in order proposal → specs → design → tasks. `$OS instructions <artifact> --change <name>` prints the template, the rules and the target path for each. Headers stay as in the template (`## ADDED Requirements`, `### Requirement:`, `#### Scenario:`, `**WHEN**`/`**THEN**`); the text may be in another language, and a requirement without SHALL/MUST then only gives a WARNING. Diagrams go into `design.md` and follow step 1.
4. `$OS validate <name>` must print `Change '<name>' is valid`; `$OS status --change <name>` shows which artifacts are missing.
5. Run steps 2–5 above with `<path>` = `<docs root>/openspec/changes/<name>`.

When the change is shipped, `$OS archive <name>` merges its spec deltas into `openspec/specs/`; rebuild `<docs root>/openspec`.

## Page behaviour

- Layout: a top app bar and a left navigation drawer with a link to the docs index, the pages of the same folder (current one highlighted) and the page contents (h2/h3; the section on screen is highlighted). ☰ hides the drawer; below 900px it opens over the page. A page goes stale when a page in its folder is added, removed or retitled, so the next build rebuilds the folder; `--watch` rebuilds only the edited page.
- Theme: the app bar button cycles system → light → dark; the choice is kept per browser, system mode follows the OS live.
- Diagrams: Ctrl/⌘ + wheel or pinch zooms inline, plain wheel scrolls the page, drag pans, double-click resets, the fullscreen button (Esc exits) makes plain wheel zoom, download gives SVG.
- A Mermaid block with `%%{init` renders once, on a white stage.
- Hovering a node lights its edges and neighbours. A node, edge or sequence message with a `drill` entry shows its hint, drills into a child diagram or opens a side panel with tabs — from 900px up it covers the right 40% of the diagram, which keeps its size and zoom; crumbs, ←, browser back and the hash `#drill=<id>/<id>&step=<n>` keep the level; going back to a level brings back its open panel and tab, step, pan and zoom. Diagrams with `steps` get ◀ ▶ and a step caption; Esc closes the panel, then leaves steps or fullscreen.
- Element kinds get one palette in both themes and a legend under the diagram.
- Task lists (`- [ ]`, `- [x]`) render as checkboxes.
- `.md` links become `.html`. Web links (`http`, `https`) open in a new tab. Links to files outside the build roots open in VS Code (`vscode://file/…`; `#L98` becomes the line).
- Fenced ` ```chart ` takes Chart.js JSON; invalid JSON gives a WARN and an inline error box. Annotation, value-label and zoom plugins load when the config uses them; a `drill` key opens rows on click.
