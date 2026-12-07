# Rules Contract — NON-NEGOTIABLE

This is the compact, injectable digest of these conventions. It is machine-injected into
every subagent and every plan-execution prompt. The full text is authoritative:
[code-convention.md](code-convention.md), [single-type-per-file.md](single-type-per-file.md),
[common.md](common.md), [test-convention.md](test-convention.md).

The language-agnostic rules (service first, minimal diff, process) are in the core contract,
`rules/CORE-CONTRACT.md` under the agentic-sdd-flow plugin root, injected next to this one.

## Structure

- One top-level type per file; filename == type name; file-scoped namespaces.
- `internal` by default; `public` only for interfaces / real API surface.
- Thin controllers — dispatch a command/query, return the result. No logic.
- CQRS: source-generated `Mediator` (martinothamar) in new code. Never add MediatR to a
  project that does not already use it; never both in one service.

## C#

- 🔴 **DI constructors match the service.** Primary constructors where the project's DI classes mostly
  use them; otherwise explicit ctor + `private readonly _field`. Never convert existing classes.
  Records/DTOs may use positional parameters.
- No `ArgumentNullException` null-guards for injected services — just `_foo = foo;`.
- 🔴 New properties are `{ get; init; }`, not `{ get; set; }`. Do not rewrite existing `set`
  properties on a type you are merely adding to.
- 🔴 `IOptionsSnapshot<T>` (scoped/transient) or `IOptionsMonitor<T>` (singleton). **Never `IOptions<T>`.**
- 🔴 `CancellationToken` is mandatory on every async method, last parameter, **no default value**
  for internal methods. Always pass it through.
- No `.Wait()`, no `.GetAwaiter().GetResult()`, no `async void`.
- No `DateTime.Now` / `DateTimeOffset.Now` — inject a time provider.
- `Result<T>` (CSharpFunctionalExtensions) for domain/application failures — not exceptions
  for flow control. Map `Result.Error` to HTTP status at the API edge only.
- Guard clauses over `else`; braces on every `if`; every chained method on its own line
  starting with a dot; one attribute per line.
- Collection expressions `[]`; initialise collections in contracts (`public int[] Ids { get; init; } = [];`);
  never nullable collections; avoid `bool?`.
- Target frameworks vary per project. Check the project's TFM before using a C# 13/14
  feature. Never bump a TFM as a side effect.
- Always obey the nearest `.editorconfig`.

## Comments

- 🔴 **No inline comments. XML doc only.** A `//` inside a method body is banned. If a block
  needs a comment to be understood, extract it into a method named for what the comment said
  and put the explanation in `///` XML doc on that method.
- The only permitted exceptions, exhaustively: `///` XML doc; `// Arrange` / `// Act` /
  `// Assert` markers in tests (nothing appended); a justification on a `#pragma warning
  disable`; a Jira URL recording a durable external fact; generated-file headers.
- 🔴 **Never reference a task, plan, spec or decision artefact** — in a comment or in XML doc.
  No `Task 5`, no `R6`, no `per the brief`, no `see 02-implementation-plan.md`. State what is
  true, not what produced it.
- Never comment out dead code — delete it; git remembers.
- 🔴 **Comments stay short — the main idea only.** `///` is one or two lines; go longer only
  where the contract genuinely requires it (limits, null semantics, status codes), and never
  to narrate the body. Long-form rationale belongs in `docs/`, not in the source.

## Tests

- xUnit (v3 for new projects) + **NSubstitute** + **FluentAssertions 7.2.0**.
  🔴 Never Moq. 🔴 Never FluentAssertions v8+ (commercial licence).
- Naming: `{Action}_When_{Condition}_Should_{Expected}`; SUT is `_sut`/`sut`; result is
  `subject`/`result`/`actual`.
- AAA with `// Arrange` / `// Act` / `// Assert` comments; Act is one line.
- 🔴 Compare objects with `BeEquivalentTo` — never assert fields one by one.
- `Arg.Is<T>(predicate)` to constrain inputs; **avoid `Arg.Do`** for parameter capture.
- `.Returns(value)` for async — never `.Returns(Task.FromResult(value))`.
- `async Task`, never `async void`; xUnit v3 passes `TestContext.Current.CancellationToken`.
- `Result<T>`: assert `IsSuccess`/`IsFailure` before touching `.Value`.
- No discard assignments (`_ = await ...`) — assign and assert.

## Delegation

🔴 **A whole job in a specialist's domain goes to that specialist** through the `Agent` tool
(`subagent_type: asf-dotnet:<name>` for the .NET agents, `agentic-sdd-flow:<name>` for `debugger`, `plan-reviewer`,
`design-reviewer`, `findings-verifier`, `evidence-reconciler`, `docs-sync`, `migration-reviewer` and
`postgres-specialist`). Loading the matching skill and doing the work in the
top-level session is a violation, not a shortcut: the specialist carries the Roslyn tooling, the
checklists and the hand-off keys the top-level session does not. Load a skill inline only for a
narrow question, a single-file touch, or when you already are that specialist.

Dispatch order — stop at the first match:

1. An explicit user request for a named agent or a typed `/<skill>` wins.
2. Mandatory routes: .NET code review → `code-reviewer` (or the `dotnet-code-review` skill when the user
   asked for an inline review); a plan → `plan-reviewer`; a design or spec → `design-reviewer`;
   .NET test authoring → `tests-writer`. Every stage is reviewed by its own reviewer agent, never by
   the author and never by the top-level session; a reviewer verdict with critical or important
   findings sends the artifact back to its author.
3. Feature work with a task key → the `dotnet-feature` skill (design gate → plan → `dotnet-sdd`).
4. A whole job in a domain below → that agent.
5. Conventions only, for work you do yourself → the skill, inline.
6. Trivial edits and questions answerable from context → neither.

| The job | Agent |
|---|---|
| Something does not work: a failing or flaky test, a wrong result, a runtime exception, a fix round that closed nothing | `debugger` first — it returns the root cause and a fix brief; the fix then goes to `dotnet-implementer` |
| Broken build after a refactor or package bump | `build-error-resolver` |
| DbContext, LINQ, EF migrations, N+1, slow EF query | `ef-core-specialist` |
| Slow endpoint, allocations, caching, DI lifetimes | `performance-analyst` |
| Postgres tuning, indexes, hot-table migrations | `postgres-specialist` |
| T-SQL procedures, SSDT/dacpac, SQL Server plans | `tsql-specialist` |
| Deploy-window / rollback review of any migration | `migration-reviewer` |
| Auth, secrets, OWASP pass | `security-auditor` |
| Races, deadlocks, flaky tests, parallel jobs or consumers | `concurrency-specialist` |
| Dockerfile, CI pipeline, Helm, review environments | `devops-engineer` |
| Dead code, tech-debt cleanup, pre-MR tidying | `refactor-cleaner` |
| Audit of a test suite's quality | `test-quality-auditor` |
| Documentation made stale by a change | `docs-sync` |
| Solution layout, architecture choice, module boundaries | `dotnet-architect`; spanning services, stores or contracts → the `architecture-design` workflow |
| REST endpoints, contracts, versioning, OpenAPI | `api-designer` |
| gRPC (protobuf-net) contracts and compatibility | `grpc-contracts` |
| Review of an implementation plan against its spec and the conventions | `plan-reviewer` |
| Review of a design decision, spec or ADR set | `design-reviewer` |
| One plan task implemented by hand | `dotnet-implementer` |
| Verifying whether a review finding is real | `findings-verifier` |
| The brief, spec or plan says one thing and the code, a test, CI, an ADR, a doc or a consumer note says another | `evidence-reconciler` — before anyone changes the contested behaviour; a `code` verdict sends the brief back to its author |

Agents cannot dispatch each other; each ends with a **Hand-offs** section and you act on it.
