# Drill

```mermaid id=arch title="Архитектура"
flowchart LR
  HW[Воркер]:::service --> SA[(Server)]:::store
```

```drill
for: arch
nodes:
  HW:
    hint: Собирает карточки
    tabs:
      - { title: Код, code: "src/worker.cs#L1-L3" }
```
