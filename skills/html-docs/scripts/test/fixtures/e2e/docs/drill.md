# E2E

## Архитектура

```mermaid id=arch title="Архитектура"
flowchart LR
  I[Подписчики]:::component --> HW[Воркер холдера]:::service
  HW --> SA[(Server)]:::store
  EPS[EPS]:::external
```

```drill
for: arch
nodes:
  HW:
    hint: Собирает карточки холдера
    open: hw-components
  I:
    hint: Переводит сигнал в ключи работы
edges:
  "HW->SA":
    hint: gRPC batch, до 500 карточек
    tabs:
      - { title: Запрос, json: src/request.json }
```

```mermaid id=hw-components title="Воркер холдера" drill-only
flowchart TB
  P[Сборка карточки]:::component --> Q[Запись]:::component
```

```drill
for: hw-components
nodes:
  P:
    tabs:
      - title: Псевдокод
        markdown: |
          1. Взять холдер.
          2. **Собрать** карточки.
      - { title: Код, code: "src/worker.cs#L1-L3" }
      - { title: Алгоритм, diagram: hw-algo }
  Q:
    open: arch
```

```mermaid id=hw-algo title="Алгоритм" drill-only
flowchart LR
  R[Вычитка] --> S[Обработка] --> T[Отправка в Rabbit]
```

## Поток

```mermaid id=flow title="Поток"
sequenceDiagram
  autonumber
  participant S as Подписчик
  participant W as Воркер
  S->>W: ключ работы
  W->>W: сборка
  W-->>S: готово
```

```drill
for: flow
messages:
  3: { hint: Ответ подписчику }
steps:
  - { show: [1, 2], text: Ключ приходит и собирается }
  - { show: [3], text: Ответ уходит }
  - { show: [1], text: Повтор }
```

## Ёмкость

```chart id=cap
{"type":"bar","data":{"labels":["Mon","Tue"],"datasets":[{"label":"errors","data":[3,5]}]},
 "options":{"animation":false,"plugins":{"annotation":{"annotations":{"limit":{"type":"line","yMin":4,"yMax":4,"borderColor":"red"}}},"datalabels":{"anchor":"end","align":"top"},"zoom":{"zoom":{"wheel":{"enabled":true},"mode":"x"}}}},
 "drill":{"points":{"Mon":{"tabs":[{"title":"Схема","diagram":"hw-algo"}]},"Tue":{"hint":"Вторник","tabs":[{"title":"Строки","rows":[{"day":"Tue","count":5},{"day":"Tue","count":0}]}]}}}}
```

```chart id=plain
{"type":"line","data":{"labels":["a","b"],"datasets":[{"label":"x","data":[1,2]}]},"options":{"animation":false}}
```
