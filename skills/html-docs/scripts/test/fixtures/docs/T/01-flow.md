# Order flow

Next page: [second](02.md). Missing: [gone](missing.md).

![dot](dot.png)

## Sequence

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant S as Server
  C->>S: Place order
  alt in stock
    S-->>C: Confirmed
  else out of stock
    S-->>C: Rejected
  end
```

## Data

```mermaid
erDiagram
  ORDER ||--o{ LINE : contains
  ORDER {
    int id
    string status
  }
  LINE {
    int id
    int qty
  }
```

## Services

```mermaid
flowchart LR
  subgraph Shop
    A[Cart] -->|submit| B[Checkout]
  end
  subgraph Back
    C[Orders] -->|reserve| D[Stock]
  end
  B -->|create| C
```

## Volume

```chart
{"type":"bar","data":{"labels":["Mon","Tue"],"datasets":[{"label":"Orders","data":[3,5]}]}}
```
