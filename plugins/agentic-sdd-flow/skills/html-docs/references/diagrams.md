# Diagrams

One diagram answers one question. More than ~25 nodes: split, or move the depth into `drill`.

## Diagram first

- A section about structure or flow opens with the diagram that answers its question; the text follows it.
- The top diagram has up to ~25 nodes; deeper levels go into `drill`, not onto it.
- Every element has a kind from the visual language; an idea is marked `idea`.
- Arrows carry the protocol and what travels (`gRPC GetCards(ids)`, `RabbitMQ ProductChanged`); the diagram carries the known numbers: volumes, batch sizes, rates, latencies.
- A node whose role its name does not show gets a `hint`.
- A sequence uses `autonumber`; a scenario of more than five messages gets `steps`.
- The text stays complete: reasons, decisions and rejected options, invariants, edge cases, failures, numbers with their source. It does not list the arrows already drawn.
- Draw the whole picture: every service, store, queue, job, external system and every call or message the flow has, nothing left out as "and so on".
- Every node, arrow and sequence message is clickable — it has a `drill` entry. Fill it with real material when it exists: a request and response captured on a stand, a real event, golden test files, code by lines, ER from the schema. When it does not exist yet (an idea, a planned change), describe the contract as it is planned — fields with types, route or method, errors — in a `markdown:` tab, or a sample whose tab title ends with «(план)».
- In a diagram with an `id` the build warns about every node, arrow and message without an entry (`… is not clickable: add a drill entry`); a diagram without an `id` is a sketch and is not checked.
- Detail as far as the sources allow; depth goes into `drill` levels and tabs, the top diagram stays readable:
  - every arrow carries its protocol and what travels; an arrow a message crosses gets a `drill` entry with the message as it is on the wire (`json:`), the transport (library, exchange or route, envelope, serializer and naming, headers) and the contract code (`code:` by lines);
  - every REST or gRPC arrow gets a `drill` entry with a request and a response sample (`json:`) and the contract code — the route or service method, request and response types; a real call captured on a stand beats a sample built from the contract;
  - every store opens its ER, every component its pseudocode or code, every job its schedule and what it reads;
  - every number names its source.
- Samples are built from the contracts in code and live next to the doc (`docs/<task>/samples/*.json`); the tab says when values are invented, and anything unconfirmed is flagged, not guessed.
- Check before building: the section's question can be answered from the diagram alone.
- Draw ideas (services that do not exist yet) by hand.

## Element kinds

Set the kind with a class: `A[Catalog]:::service` or `class A,B service`. Two classes on one node take two `class` lines (`class B store` and `class B idea`); `class B store,idea` means nodes `B` and `idea`. The build colours kinds for both themes and draws the legend; an unknown class without a `classDef` fails the build.

| Kind | Flowchart shape | C4 |
|---|---|---|
| `service` | `A[Name]` | `System`, `Container` |
| `component` | `A[Name]` | `Component` |
| `store` | `A[(Name)]` | `ContainerDb`, `SystemDb` |
| `queue` | `A@{ shape: h-cyl, label: "Name" }` | `ContainerQueue`, `SystemQueue` |
| `event` | `A>Name]` | — |
| `external` | `A[Name]` | `System_Ext`, `Container_Ext` |
| `actor` | `A([Name])` | `Person` |
| `job` | `A[[Name]]` | — |

`idea` adds a dashed border to any kind. A synchronous call is `-->`, an asynchronous message `-.->`.

````
```mermaid id=arch title="Architecture"
flowchart LR
    U([Customer]):::actor --> S[storefront-api]:::service
    S -- gRPC Search --> P[search-service]:::service
    P --> D[(catalog)]:::store
    P -.->|Queue ProductChanged| N[recommendations]:::service
    class N idea
```
````

## Drill

The fence line gives a diagram an `id` (unique on the page) and a `title`; `drill-only` hides it from the page flow, so only a drill reaches it. A `drill` block (YAML, not shown on the page) describes one diagram:

````
```mermaid id=ps-components title="search-service" drill-only
flowchart TB
    Q[Query parser]:::component --> I[(Index)]:::store
```

```mermaid id=ps-algo title="Search" drill-only
flowchart LR
    R[Read query] --> A[Ask index] --> M[Map ids]
```

```drill
for: arch
nodes:                    # flowchart id, C4 alias, sequence participant, ER entity name, state id
  P:
    hint: Search over the catalog
    open: ps-components   # a diagram id on this page, or other.md#id
    tabs:
      - title: Pseudocode
        markdown: |
          1. Read the query.
          2. Ask the index.
      - { title: Code, code: "src/search/README.md#L1-L5" }
      - { title: Algorithm, diagram: ps-algo }
      - { title: Rows, rows: [{ store: 1, items: 1200 }] }
edges:                    # "from->to"; the second parallel edge is "from->to#2"
  "S->P": { hint: "gRPC Search, ids only" }
```
````

- Tab kinds: `markdown`, `code` (`path#L10-L20`; no range shows the file), `json` (a file), `table` (`.csv`, a `.json` array of objects, or inline `rows:`), `diagram` (an id on this page).
- Paths are relative to the parent of the docs root.
- Quote a value that holds a comma inside `{ … }`: `{ hint: "gRPC, ids only" }`; unquoted, the part after the comma becomes a key and the build fails.
- An ER entity is keyed by its name: `CUSTOMER` in `CUSTOMER["sales.customer"]`.
- A sequence takes `messages:` keyed by the `autonumber` number and `steps:` — a list of `{ show: [1, 2], text: … }` or `steps: auto` (one step per message, text from its hint). Steps on other diagrams list node ids and edge keys.
- Clicking a node with only `open` drills in; tabs open the side panel. Crumbs, ←, browser back and the URL hash (`#drill=arch/ps-components&step=2`) keep the level.
- A wrong id, node, edge, message, step item or file fails the build at the block's line.

## Lanes

One `subgraph` per role, team or service. If `swimlane-beta` fails to render, fall back to `flowchart LR` with the same subgraphs.

````
```mermaid id=reconcile title="Reconciliation"
swimlane-beta LR
    subgraph Job[Reconciliation job]
        A[Pick stale records]:::job
    end
    subgraph Worker[Record worker]
        B[Rebuild views]:::component
    end
    A --> B
```
````

| Question | Diagram |
|---|---|
| In what order do services call each other? | `sequenceDiagram` |
| Who talks to whom? | `flowchart LR` |
| What is the data shape? | `erDiagram` |
| What states does a thing go through? | `stateDiagram-v2` |
| Who does what, in which lane? | `swimlane-beta` |
| What are the systems and containers? | `C4Context`, `C4Container` |

## Call order

Participants are service names. Use `autonumber`; `alt`/`opt` for branches.

````
```mermaid
sequenceDiagram
    autonumber
    participant Shop as storefront-api
    participant PS as search-service
    Shop->>PS: Search(query)
    alt cache hit
        PS-->>Shop: cached ids
    else miss
        PS->>PS: query index
        PS-->>Shop: ids
    end
```
````

## Who talks to whom

One `subgraph` per service or store; label edges with the protocol (gRPC, REST, RabbitMQ, SQL).

````
```mermaid
flowchart LR
    subgraph storefront-api
        S[Handler]
    end
    subgraph search-service
        P[Sync job]
    end
    subgraph orders-db
        D[(Products)]
    end
    S -- gRPC --> P
    P -- SQL --> D
```
````

## Data shape

Show keys and cardinalities.

````
```mermaid
erDiagram
    CUSTOMER ||--o{ ORDER : places
    ORDER {
        bigint Id PK
        bigint CustomerId FK
        string Status
    }
```
````

## Lifecycle

````
```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Published: publish
    Published --> Archived: archive
    Archived --> [*]
```
````
